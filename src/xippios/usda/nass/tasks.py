"""Task functions, the public API: the adapters serve ``__all__`` (conventions §2).

``/add-endpoint`` adds them. Core builds the server from this module, which declares what
the server holds beside its tools: ``MCP_INSTRUCTIONS``, ``MCP_CAPS`` and the two option
hooks (conventions §8, sdk-core ADR-0063, decision 7).

``meta.published_at`` stays empty: Quick Stats publishes no release time, and the
per-row ``load_time`` carries no zone. Reading one into it would be a guess; that
belongs to the normalisation layer, not here.

``get_data(split_by_year=True)`` splits one call into at most ``SPLIT.value`` years, a
core ``Ceiling`` (sdk-core ADR-0054): ``SPLIT_CEILING`` (20) in Python and over HTTP; the
MCP server starts with ``MCP_SPLIT_YEARS`` (11), and its ``--split-years`` sets another
ceiling from 1 to 20 through the ceiling's option hooks (``mcp_add_options``,
``mcp_apply_options``). The entry point ``xippios-usda-nass-mcp`` sets the MCP ceiling,
since core's ``main`` applies the option, and so does a host that serves
``xippios.usda.nass.mcp.build()`` and applies its hooks with the tool set's
``option_defaults()``; a host that serves ``xippios.usda.nass.mcp.server`` without them
keeps 20. The ceiling is process-wide: a Python or HTTP call made in the MCP server's
process meets the MCP ceiling too.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from xippios.core import (
    Answer,
    Ceiling,
    InvalidRequestError,
    PackagedList,
    Result,
    ResultCap,
    ResultMeta,
    fetch_counted,
    fetch_periods,
    sync,
)
from xippios.core import QueryTooLarge as CoreQueryTooLarge

from xippios.usda.nass import api
from xippios.usda.nass._client import SOURCE
from xippios.usda.nass.errors import (
    MCP_SPLIT_YEARS,
    NARROW,
    RECORD_LIMIT,
    SPLIT_CEILING,
    QueryTooLarge,
)
from xippios.usda.nass.models import (
    GLOSSARY_TITLE,
    VALUE_CODES,
    Column,
    Filters,
    QuickStatsRecord,
)
from xippios.usda.nass.params import (
    COLUMNS,
    PACKAGE,
    PACKAGED_PARAMS,
    check_column,
    columns,
    validate_filters,
)

__all__ = ["count_data", "get_data", "list_columns", "list_param_values"]

# A task named here is Python-only: no tool, no route; the adapters skip it (sdk-core ADR-0040,
# decision 4).
BULK_TASKS: frozenset[str] = frozenset()

MCP_INSTRUCTIONS = (
    "USDA NASS Quick Stats via xippios. "
    "Tools are read-only. "
    "Call usda_nass_list_columns first, for the columns and operators that a filter takes, "
    "then usda_nass_list_param_values for the values of a column, then usda_nass_count_data "
    "for the number of records that the filters match, then usda_nass_get_data for the "
    "records."
)
"""The read server's instructions for agents, which core's tool set reads from here."""

MCP_CAPS: Mapping[str, ResultCap] = {
    "get_data": ResultCap(
        note=(
            "narrow the filters to see the rest, e.g. by year, state_alpha, agg_level_desc, "
            "statisticcat_desc or short_desc"
        ),
    ),
    "list_param_values": ResultCap(
        max_rows=1000,
        note=(
            "narrow the list with filters, as usda_nass_count_data takes them; a value past "
            "the cap is still accepted as a filter value by usda_nass_count_data and "
            "usda_nass_get_data"
        ),
        paged=True,
    ),
}
"""MCP result caps of their own, by task function name (conventions §8, sdk-core ADR-0038).

``list_param_values`` is the reference lookup an agent needs whole to form valid filters,
and its lists run past the family's default of 200 rows, four of the ten packaged lists and
lists fetched live among them (``docs/upstream/OBSERVED.md``, "The lists' lengths" and
"Filters narrow a list of values").
Its cap keeps the default 64 KB, and its note names ``filters``, which narrow a list
(sdk-core ADR-0038, decision 3).

Its cap is paged (sdk-core ADR-0047): the tool takes core's ``offset``, the rows already
shown, the task runs again and the note of a cut answer ends with the call for the next
rows. A second run sends upstream nothing, since ten lists are packaged and the client
keeps every list it fetches, with ``filters`` or without, for a day (ADR-0061, decision 9).
``get_data`` stays unpaged: a continuation would send its count and its data again, and its
answer can pass the cache's bound. Its cap keeps the family's 200 rows or 64 KB, with a
note of its own that names the filters that narrow a query, since the default note
promises none (sdk-core ADR-0038, decision 3). ``count_data`` and ``list_columns``, whose
39 columns it holds whole, keep the default, 200 rows or 64 KB, with core's note.
"""

SPLIT = Ceiling(
    SPLIT_CEILING,
    unit="years",
    mcp=MCP_SPLIT_YEARS,
    option="--split-years",
    help=(
        f"usda_nass_get_data with split_by_year, up to two keyed calls a year, so "
        f"{MCP_SPLIT_YEARS} years take at most {2 * MCP_SPLIT_YEARS + 1} calls"
    ),
    source=SOURCE,
)
"""The most years one ``get_data(split_by_year=True)`` call splits into (conventions §4).

``SPLIT_CEILING`` (20) in Python and over HTTP, ``SPLIT.value`` the ceiling in force: the
entry point ``xippios-usda-nass-mcp`` starts the MCP server with ``MCP_SPLIT_YEARS`` (11),
and its ``--split-years`` sets another from 1 to 20 through the tool set's two hooks below
(sdk-core ADR-0054). The setting is process-wide, so every split in the process meets the
same ceiling, from Python, over HTTP or over MCP: one MCP server per process.
"""

mcp_add_options = SPLIT.add_options
"""Add ``--split-years YEARS`` to the MCP server's command line, a hook of core's ``main``."""

mcp_apply_options = SPLIT.apply_options
"""Set the split ceiling from ``--split-years``, a hook of core's ``main`` under its signature,
``mcp_apply_options(namespace) -> None``; a value outside 1 to 20 raises
``InvalidRequestError``, which ``main`` turns into exit status 2."""


def _meta(
    endpoint: str,
    request: dict[str, Any],
    retrieved: Sequence[datetime],
    *,
    total: int | None = None,
    notes: Sequence[str] = (),
) -> ResultMeta:
    """The envelope, retrieved at the oldest of the call's answers (conventions §4).

    ``retrieved`` holds the ``retrieved_at`` of each answer the call read; empty for none,
    where core stamps the time the result is built. ``notes`` holds what the task says of
    its answer that no record states (sdk-core ADR-0067, decision 1).
    """
    if not retrieved:
        return ResultMeta(
            source=SOURCE, endpoint=endpoint, request=request, total=total, notes=list(notes)
        )
    return ResultMeta(
        source=SOURCE,
        endpoint=endpoint,
        request=request,
        total=total,
        retrieved_at=min(retrieved),
        notes=list(notes),
    )


_NOT_YET_PUBLISHED = "the count it also gives a year not yet published"
"""Why a count of 0 says no more than that: Quick Stats names no release, so a year it has
not published counts 0 as a year without records does (conventions §4;
https://github.com/xippios/sdk-usda-esr/issues/88)."""


def _one_year_note(year: object) -> str:
    """The note of an answer of one ``year`` that Quick Stats counted no record for."""
    return f"Quick Stats counted no record for year {year}, {_NOT_YET_PUBLISHED}."


def _passed_over_note(years: Sequence[int]) -> str:
    """The note of a split that passed over ``years``, each counted 0, in year order."""
    named = [str(year) for year in years]
    joined = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
    return (
        f"split_by_year passed over {joined}, for which Quick Stats counted no record, "
        f"{_NOT_YET_PUBLISHED}."
    )


_CODE = re.compile(r"\((\w+)\)")
"""A code as Quick Stats prints it in place of a figure, its letters in parentheses: ``(D)``."""


def _code_note(code: str, printed: Mapping[str, int]) -> str:
    """The note on one code: where the records print it and what the glossary says it means.

    ``printed`` counts the records that print ``code`` in each field, ``value`` before
    ``cv_percent``: ``{"value": 3, "cv_percent": 3}``.
    """
    places = [f"in {field} in {count}" for field, count in printed.items()]
    places[0] += " record" if next(iter(printed.values())) == 1 else " records"
    where = " and ".join(places)
    letters = _CODE.fullmatch(code)
    words = VALUE_CODES.get(letters[1]) if letters else None
    if words is None:
        return f"The {GLOSSARY_TITLE} does not define {code}, printed {where}."
    return f'The {GLOSSARY_TITLE} defines {code}, printed {where}, as "{words}"'


def _code_notes(records: Sequence[QuickStatsRecord]) -> list[str]:
    """One note a code that ``records`` print in ``value`` or ``cv_percent``, in print order.

    Each note gives the code's meaning in the glossary's words, ``VALUE_CODES``, or names a
    code that the glossary lacks, the codes in the order that the records first print them
    (sdk-core ADR-0067, decision 1). A code is the printed text, white space stripped, of a
    field that holds text and no number, so the Census's ``(D)`` behind 17 spaces is
    ``(D)``, and an empty ``cv_percent`` is none (``docs/upstream/OBSERVED.md``, "A code in
    Value is padded with spaces"). The records keep what Quick Stats printed.
    """
    printed: dict[str, dict[str, int]] = {}
    for record in records:
        for field, text, number in (
            ("value", record.value, record.value_number),
            ("cv_percent", record.cv_percent, record.cv_percent_number),
        ):
            code = text.strip()
            if code and number is None:
                counts = printed.setdefault(code, {})
                counts[field] = counts.get(field, 0) + 1
    return [_code_note(code, counts) for code, counts in printed.items()]


async def count_data_async(filters: Filters) -> Result[int]:
    """Count the Quick Stats records a set of filters would return, before fetching them.

    ``api_GET`` returns at most 50,000 records; check the count first and narrow the
    filters when it is higher. ``data`` is the count, and ``meta.total`` carries the
    same number. The client keeps a count for 300 seconds, so the same count within them
    sends nothing, and ``get_data`` with the same filters reads it.

    Args:
        filters: Quick Stats columns, optionally suffixed with an operator, mapped to
            values. Keys are checked against the column table before anything is sent;
            an unknown column or operator raises ``InvalidRequestError`` naming it. A
            parameter ``list_param_values`` answers from packaged data (``commodity_desc``,
            ``state_alpha``, ``sector_desc``, ...), given without an operator, takes a
            value of its list only, in any case, since Quick Stats ignores case
            (``"va"`` counts what ``"VA"`` counts), and is sent as given; another raises
            ``UnknownCode`` before anything is sent, naming the list, its fetch date and
            the closest known values (``"CORNN"``: ``"CORN"``), or pointing at
            ``list_param_values`` (the tool ``usda_nass_list_param_values``) when none is
            close, and an integer for one raises ``InvalidRequestError`` before anything is
            sent, since its list holds text. The value of a packaged parameter given with an
            operator, ``commodity_desc__LIKE`` say, is not checked against its list, the way
            to a value newer than the list. ``list_columns`` (the tool
            ``usda_nass_list_columns``) lists every column with its definition. Columns are
            the What, Where and When dimensions, for example
            ``commodity_desc`` (``"CORN"``), ``statisticcat_desc`` (``"AREA PLANTED"``),
            ``agg_level_desc`` (``"STATE"``, ``"COUNTY"``), ``state_alpha`` (``"VA"``),
            ``year`` (``2012``), ``freq_desc`` (``"ANNUAL"``). Operators are suffixes:
            ``__LE``, ``__LT``, ``__GT``, ``__GE``, ``__LIKE``, ``__NOT_LIKE``, ``__NE``,
            so ``{"commodity_desc": "CORN", "year__GE": 2012, "state_alpha": "VA"}``
            counts corn records for Virginia from 2012 on. A column without an operator,
            ``year`` apart, takes a list of values too, ``{"state_alpha": ["VA", "IA"]}``
            for the records of either. Quick Stats does not document this: recordings of two
            values show it for ``state_alpha`` and for ``commodity_desc``, and a list on
            another column or of more values rests on the same reading. Each value is
            checked as a single one is. A list under a key with an operator or on ``year``,
            and an empty list, raise ``InvalidRequestError`` before anything is sent, and so
            does a value from Python, alone or in a list, that is no text, no whole number
            and no date: ``None``, a float, a bool or a set say. One column takes one filter:
            two, such as ``year__GE`` with ``year__LE``, raise ``InvalidRequestError`` before
            anything is sent; ``get_data`` with ``split_by_year`` fetches a range of years year
            by year, or count each year with ``year`` alone. Quick Stats keeps one of two bounds
            on ``year`` and on ``week_ending`` and would count another range, and every other
            pair is refused by the package's rule alone. ``year``, bare or with ``__LE``,
            ``__LT``, ``__GT``, ``__GE`` or ``__NE``, takes a whole year, ``2012`` or
            ``"2012"``, and another value raises ``InvalidRequestError`` before anything is
            sent.
    """
    checked = validate_filters(filters)
    answer = await api.get_counts(checked)
    count = answer.payload.count
    return Result(data=count, meta=_meta("get_counts", checked, [answer.retrieved_at], total=count))


_BOUNDED_FORMS = (
    "year (one year, e.g. 2022), year__GE with year__LE (e.g. 2020 and 2023, neither past "
    "the current UTC year), or year__GE alone (up to the current UTC year)"
)


def _is_year(key: str) -> bool:
    return key.partition("__")[0] == "year"


def _year(filters: Filters, key: str) -> int:
    """The year of ``year``, ``year__GE`` or ``year__LE``, a whole year by ``validate_filters``."""
    return int(str(filters[key]))


def _years(filters: Filters) -> range:
    """The years ``split_by_year`` queries one by one, read from the year filters.

    Each is a whole year, which ``validate_filters`` checked before.

    Raises:
        InvalidRequestError: The year filters are none of the three bounded forms, a
            ``year__GE`` or ``year__LE`` is past the current UTC year, or the range holds
            no year; before any request, so each refusal says that nothing was sent.
    """
    now = datetime.now(UTC).year
    keys = sorted(key for key in filters if _is_year(key))
    if keys == ["year"]:
        first = last = _year(filters, "year")
    elif keys == ["year__GE", "year__LE"]:
        first, last = _year(filters, "year__GE"), _year(filters, "year__LE")
    elif keys == ["year__GE"]:
        first, last = _year(filters, "year__GE"), now
    else:
        given = ", ".join(keys) if keys else "none"
        raise InvalidRequestError(
            f"split_by_year needs the years bounded in one of three forms: {_BOUNDED_FORMS}; "
            f"year filters given: {given}. Nothing was sent.",
            source=SOURCE,
        )
    for key in ("year__LE", "year__GE"):
        if key in keys and (bound := _year(filters, key)) > now:
            raise InvalidRequestError(
                f"split_by_year: {key}={bound} is past the current UTC year, {now}. Nothing "
                f"was sent. The range must end by {now}.",
                source=SOURCE,
            )
    if first > last:
        raise InvalidRequestError(
            f"split_by_year: the years run from {first} to {last}, a range without a year. "
            "Nothing was sent.",
            source=SOURCE,
        )
    return range(first, last + 1)


def _refuse_after_the_count(years: range) -> None:
    """Refuse a split of ``year__GE`` alone over the ceiling, after its count of the range.

    Core's ``SPLIT.check`` says that nothing was sent, which holds before any request of the
    call, as for a two-sided range; ``year__GE`` alone is counted first and split only over
    the limit, so its refusal is worded here and says what was sent in place of that
    sentence: the count of the range, and no yearly count or fetch (conventions §4 and §5;
    sdk-core ADR-0054, amendment 2026-11-22).

    Raises:
        InvalidRequestError: ``years`` holds more than ``SPLIT.value`` years.
    """
    ceiling = SPLIT.value
    if len(years) <= ceiling:
        return
    first, last = years[0], years[-1]
    bound = f"split_by_year covers at most {ceiling} years per call"
    if ceiling < SPLIT.most:
        bound += (
            f", the ceiling set for this process (the MCP server starts with {SPLIT.mcp} by "
            f"default; {SPLIT.option} raises it, up to {SPLIT.most})"
        )
    raise InvalidRequestError(
        f"{bound}; the years run from {first} to {last}, {len(years)} years. The count of "
        f"year__GE={first} was sent, and no year was counted or fetched. Give a shorter "
        f"range, e.g. year__GE={last - ceiling + 1} with year__LE={last}.",
        source=SOURCE,
    )


async def _split_by_year(
    filters: Filters,
    years: range,
    request: dict[str, Any],
    *,
    first_count: int | None = None,
    retrieved: Sequence[datetime] = (),
) -> Result[list[QuickStatsRecord]]:
    """Count every year of ``years``, then fetch the years that hold records, in year order.

    Each year's query is ``filters`` with ``year=<y>`` in place of the year filters. Both
    passes go through core's ``fetch_periods``: every year is counted before the first
    fetch, so a year over the limit raises ``QueryTooLarge`` naming it before anything is
    fetched; a year counting 0 is passed over, and one note of ``meta.notes`` names the
    years passed over. A request after the first that fails raises its error, its message
    naming the years answered before it, and returns nothing. The yearly counts are not
    summed into ``meta.total`` (conventions §4): it is ``first_count``, upstream's count of
    the open range, or ``None`` for a two-sided range, which Quick Stats counts as
    ``year__GE`` alone. ``meta.retrieved_at`` is the oldest answer's time.

    Args:
        filters: The checked filters, their year filters among them.
        years: The years to split into, from ``_years``.
        request: What ``meta.request`` records.
        first_count: Upstream's count of ``year__GE`` alone, where the range was counted
            first and is over the limit, so its refusal over the ceiling comes after that
            count; ``None`` for a two-sided range, refused by core's check before any
            request.
        retrieved: The ``retrieved_at`` of the answers read before the split, the first
            count's.

    Raises:
        InvalidRequestError: ``years`` holds more than ``SPLIT.value`` years, the most one
            call splits into (conventions §4); raised before the first yearly count.
            Below ``SPLIT_CEILING`` the refusal calls it the ceiling set for this process
            and names the MCP server's default and ``--split-years``.
        QueryTooLarge: A year alone is over the limit.
    """
    if first_count is not None:
        _refuse_after_the_count(years)
    else:
        first, last = years[0], years[-1]
        start = last - min(len(years), SPLIT.value) + 1
        SPLIT.check(
            len(years),
            asked=f"split_by_year from {first} to {last}",
            advice=f"Give a shorter range, e.g. year__GE={start} with year__LE={last}.",
        )
    rest = {key: value for key, value in filters.items() if not _is_year(key)}
    answered = list(retrieved)

    def chunk(year: int) -> Filters:
        return {**rest, "year": year}

    async def count(year: int) -> int:
        answer = await api.get_counts(chunk(year))
        answered.append(answer.retrieved_at)
        if answer.payload.count > RECORD_LIMIT:
            raise QueryTooLarge(answer.payload.count, year=year)
        return answer.payload.count

    async def fetch(year: int) -> list[QuickStatsRecord]:
        answer = await api.api_get(chunk(year))
        answered.append(answer.retrieved_at)
        return answer.payload.data

    counts = await fetch_periods(years, count)
    fetched = await fetch_periods([year for year, number in counts if number], fetch)
    data = [record for _, records in fetched for record in records]
    passed = [year for year, number in counts if not number]
    notes = [_passed_over_note(passed)] if passed else []
    meta = _meta(
        "api_GET", request, answered, total=first_count, notes=[*notes, *_code_notes(data)]
    )
    return Result(data=data, meta=meta)


async def get_data_async(
    filters: Filters, *, split_by_year: bool = False
) -> Result[list[QuickStatsRecord]]:
    """Fetch published Quick Stats estimates for a set of filters, up to 50,000 records a call.

    Counts the records first: a count of 0 returns an empty result without a second call,
    and a count above 50,000 raises ``QueryTooLarge`` with the count and a hint before
    anything is fetched. For one ``year``, a zero may be a year without records or one not
    yet published: Quick Stats names no release. ``meta.notes`` says so. ``meta.total`` is
    the count ``count_data`` reported; a split sums no yearly counts into it and notes the
    years it passed over. Each record carries every Quick Stats column, ``value`` as printed
    (``"510,000"`` or a code such as ``"(D)"``) beside ``value_number``, and ``meta.notes``
    says what each code means. One call sends at most 2 requests in 8 attempts, retries
    counted; ``split_by_year``, which fetches a range year by year, at most 23 requests in 92
    attempts at the MCP server's 11 years and 41 requests in 164 attempts at the 20 years of
    Python and HTTP.

    Args:
        filters: Quick Stats columns, optionally suffixed with an operator, mapped to
            values; the same shape and the same checks as for ``count_data``: an
            unknown value of a packaged parameter, ``commodity_desc`` among them, raises
            ``UnknownCode`` naming the list, its fetch date and the closest known values,
            or pointing at ``list_param_values`` (the tool ``usda_nass_list_param_values``)
            when none is close, and an integer for one raises ``InvalidRequestError``,
            since its list holds text; the value of a packaged parameter given with an
            operator, ``commodity_desc__LIKE`` say, is not checked against its list, the
            way to a value newer than the list. A column without an operator, ``year``
            apart, takes a list of values too, ``{"state_alpha": ["VA", "IA"]}`` for the
            records of either. Quick Stats does not document this: recordings of two values
            show it for ``state_alpha`` and for ``commodity_desc``, and a list on another
            column or of more values rests on the same reading. A query that stays well
            under the limit names the commodity, the statistic, the level and the time, e.g.
            ``{"commodity_desc": "CORN", "statisticcat_desc": "AREA PLANTED",
            "agg_level_desc": "STATE", "state_alpha": "VA", "year": 2012}``. Two filters on
            one column raise ``InvalidRequestError`` before anything is sent, as for
            ``count_data``, those on ``year`` only without ``split_by_year``, which reads
            them itself, so a two-sided year range is served only by ``split_by_year``.
            Quick Stats keeps one of two bounds on ``year`` and on ``week_ending``, and
            every other pair is refused by the package's rule alone. A ``year`` that is no
            whole year raises it too, and so does a value from Python that is no text, no
            whole number and no date.
        split_by_year: ``True`` fetches the years one at a time where one call cannot serve
            them, splitting one call into at most 20 years in Python and over HTTP and 11
            by default on the MCP server, whose ``--split-years`` sets 1 to 20. The filters
            bound the years in one of three forms, checked before any call: ``year``
            (``2022``), ``year__GE`` with ``year__LE`` (``2020`` and ``2023``), or
            ``year__GE`` alone, up to the current UTC year. Another year filter
            (``year__LE`` alone, ``year__GT``, ``year__NE``, ...), a mix or none raises
            ``InvalidRequestError`` naming the three forms, and a ``year__GE`` or
            ``year__LE`` past the current UTC year raises it naming that year. ``year`` is
            counted and fetched once, as without the flag; over the limit it raises
            ``QueryTooLarge`` naming the year. ``year__GE`` with ``year__LE`` is always
            split, without a count of the range, which Quick Stats would count as
            ``year__GE`` alone; more years than the ceiling raise ``InvalidRequestError``
            naming it before any call. ``year__GE`` alone is counted first and fetched once
            when the count is within the limit, however far back it starts; over the limit
            it is split, and more years than the ceiling raise ``InvalidRequestError``
            naming it after that count, before the split. A split counts each year with
            ``year=<y>`` in place of the year filters, every year before the first fetch, so
            a year over 50,000 on its own raises ``QueryTooLarge`` naming it before anything
            is fetched; it then fetches each year holding records, the records in year
            order, each year's in upstream's order. A request after the first that fails
            raises its error naming the years answered before it, and the call returns
            nothing. A year counting 0 is passed over: it has no records, or none published
            yet, which Quick Stats does not tell apart, and one note of ``meta.notes`` names
            the years passed over; ``meta.vintage`` stays ``None``, since Quick Stats names
            no release. ``meta.total`` is ``None`` for a two-sided range, which Quick Stats
            counts as ``year__GE`` alone, and upstream's count of the range for
            ``year__GE`` alone. Cost: up to two keyed requests per year, plus the first
            count for ``year__GE`` alone, paced at 30 a minute, so 20 years take about 80
            seconds. ``meta.request`` carries ``split_by_year`` beside the filters.
            ``False``, the default, never splits.
    """
    checked = validate_filters(filters, split_by_year=split_by_year)
    years = _years(checked) if split_by_year else None
    request: dict[str, Any] = {**checked, "split_by_year": True} if split_by_year else checked
    if years is not None and "year__LE" in checked:
        # Two-sided: Quick Stats keeps one bound on year per query and would count the
        # range as year__GE alone (docs/upstream/OBSERVED.md, "One bound on year a query"),
        # so it is split without that count.
        return await _split_by_year(checked, years, request)
    retrieved: list[datetime] = []

    async def count() -> int:
        answer = await api.get_counts(checked)
        retrieved.append(answer.retrieved_at)
        return answer.payload.count

    async def fetch() -> list[QuickStatsRecord]:
        answer = await api.api_get(checked)
        retrieved.append(answer.retrieved_at)
        return answer.payload.data

    try:
        data, total = await fetch_counted(
            count, fetch, limit=RECORD_LIMIT, empty=[], narrow=NARROW, source=SOURCE
        )
    except CoreQueryTooLarge as refused:
        if refused.count is None:  # upstream's HTTP 413 from the data request, as raised
            raise
        if years is None:
            raise QueryTooLarge(refused.count) from None
        if "year" in checked:  # one year, already counted: alone over the limit
            raise QueryTooLarge(refused.count, year=years[0]) from None
        return await _split_by_year(
            checked, years, request, first_count=refused.count, retrieved=retrieved
        )
    # One year without records: Quick Stats names no release, so the note says what its
    # count of 0 may also mean (https://github.com/xippios/sdk-usda-esr/issues/88).
    notes = [_one_year_note(checked["year"])] if total == 0 and "year" in checked else []
    notes += _code_notes(data)
    return Result(data=data, meta=_meta("api_GET", request, retrieved, total=total, notes=notes))


async def list_columns_async() -> Result[list[Column]]:
    """List the 39 columns of Quick Stats that a filter can name, with their definitions.

    Answered from data packaged with this version, with no upstream call. ``column``,
    ``dimension``, ``max_length`` and ``definition`` hold upstream's page as printed, such
    as ``commodity_desc (Commodity)``; beside them ``column_label`` is the name that
    ``filters`` of ``count_data`` and ``get_data`` and ``param`` of ``list_param_values``
    take, ``commodity_desc``, and ``max_length_number`` the length as a number. A filter's
    key is a ``column_label`` alone, for an equal value, or one with one of seven operators
    as its suffix, as in ``year__GE``: ``__LE`` (<=), ``__LT`` (<),
    ``__GT`` (>), ``__GE`` (>=), ``__LIKE`` (like), ``__NOT_LIKE`` (not like), ``__NE`` (not
    equal). ``meta.endpoint`` is the URL of upstream's page of column definitions and
    ``meta.retrieved_at`` the time that page was fetched.
    """
    return Result(data=columns(), meta=PackagedList.load(PACKAGE, COLUMNS).meta(SOURCE))


def _list_meta(request: dict[str, Any], answer: Answer[list[str]]) -> ResultMeta:
    """The envelope of a list fetched live, at the time its answer was retrieved."""
    return ResultMeta(
        source=SOURCE,
        endpoint="get_param_values",
        request=request,
        retrieved_at=answer.retrieved_at,
    )


async def list_param_values_async(
    param: str, *, filters: Filters | None = None
) -> Result[list[str]]:
    """List every value a Quick Stats filter parameter can take, to form valid queries.

    Without ``filters`` ten lists are answered from data packaged with this version, with
    no upstream call (``meta.endpoint`` is ``"get_param_values"``, the operation they were
    fetched from, and ``meta.retrieved_at`` the time they were fetched): ``source_desc``,
    ``sector_desc``, ``group_desc``, ``commodity_desc``, ``agg_level_desc``,
    ``freq_desc``, ``state_alpha``, ``statisticcat_desc``, ``unit_desc``, ``domain_desc``.
    Every other parameter, and every one with ``filters``, is fetched live and kept for a day
    in this process, so a repeated lookup sends nothing; ``meta.retrieved_at`` is the time
    the cached answer was fetched.

    Args:
        param: A Quick Stats column name, e.g. ``"commodity_desc"`` or ``"unit_desc"``
            (packaged), or ``"short_desc"``, ``"county_name"``, ``"year"`` (fetched
            live). ``list_columns`` (the tool ``usda_nass_list_columns``) lists every column
            with its definition; a name it lacks raises ``InvalidRequestError`` before
            anything is sent, naming the closest columns.
        filters: Quick Stats columns, optionally suffixed with an operator, mapped to
            values, as ``count_data`` (the tool ``usda_nass_count_data``) takes them and
            checked as it checks them before anything is sent, e.g.
            ``{"commodity_desc": "CATTLE"}`` with ``param`` ``"class_desc"`` for the classes
            of cattle, or ``{"state_alpha": "TX"}`` with ``"county_name"`` for the counties
            of Texas. The answer lists the values that Quick Stats gives beside them, the
            empty list where no record matches, and ``meta.request`` holds them beside
            ``param``. A column takes a list of values as for ``count_data``,
            ``{"state_alpha": ["VA", "IA"]}``, though no recording shows what Quick Stats
            lists beside one, and a value from Python that is no text, no whole number and
            no date raises ``InvalidRequestError`` as there. ``None``, the default, or an
            empty mapping lists every value.
    """
    check_column(param)
    if filters:
        checked = validate_filters(filters)
        answer = await api.get_param_values(param, checked)
        return Result(data=answer.payload, meta=_list_meta({"param": param, **checked}, answer))
    if param in PACKAGED_PARAMS:
        packaged = PackagedList.load(PACKAGE, param)
        meta = packaged.meta(SOURCE, request={"param": param})
        return Result(data=[record[param] for record in packaged.records], meta=meta)
    answer = await api.get_param_values(param)
    return Result(data=answer.payload, meta=_list_meta({"param": param}, answer))


count_data = sync(count_data_async)
get_data = sync(get_data_async)
list_columns = sync(list_columns_async)
list_param_values = sync(list_param_values_async)
