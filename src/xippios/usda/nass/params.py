"""Packaged Quick Stats parameter lists and column definitions (conventions §3).

Ten parameter lists ship inside the package so the common lookups need no network
call and a filter's value that they hold costs none, and the column table from
``docs/upstream/param_define.md`` ships beside them as the list ``columns``, its cells as the
page prints them. ``validate_filters`` makes every check that sends nothing. A text that its
packaged list lacks passes it, and the tasks look it up in Quick Stats' own list
(``tasks._look_up_values``; conventions §5; sdk-core ADR-0074); this module holds what the
refusal of a value says, ``REASON`` and ``listed_by``.
``check_column`` and ``validate_filters`` check a name against each column's name as Quick
Stats takes it, the ``column_label`` that a ``Column`` reads beside the page's text. Files
are produced by ``scripts/refresh_reference.py`` (``/refresh-reference-data``), never by
hand, and a list is read with ``PackagedList.load(PACKAGE, name)`` and a parameter's values
are checked through their declaration, ``codes(name)``; ``reference/README.md`` carries the
provenance.
"""

import functools
from collections.abc import Mapping, Sequence
from datetime import date
from numbers import Integral

from xippios.core import InvalidRequestError, PackagedCodes, PackagedList, closest

from xippios.usda.nass._client import SOURCE
from xippios.usda.nass.models import Column, Filters

__all__ = [
    "COLUMNS",
    "OPERATORS",
    "PACKAGED_LISTS",
    "PACKAGED_PARAMS",
    "REASON",
    "check_column",
    "codes",
    "columns",
    "listed_by",
    "unknown_column",
    "validate_filters",
]

OPERATORS: tuple[str, ...] = ("LE", "LT", "GT", "GE", "LIKE", "NOT_LIKE", "NE")
"""Suffixes a filter key may carry after ``__``, as ``docs/upstream/api.md`` lists them."""

PACKAGE = "xippios.usda.nass"

PACKAGED_PARAMS: tuple[str, ...] = (
    "source_desc",
    "sector_desc",
    "group_desc",
    "commodity_desc",
    "agg_level_desc",
    "freq_desc",
    "state_alpha",
    "statisticcat_desc",
    "unit_desc",
    "domain_desc",
)
"""Parameters whose value lists ship inside the package.

``commodity_desc``, the tenth, stands after ``group_desc``, as in the column table, and is
packaged so that the check of a commodity that it holds costs no request and the nightly run
reports a commodity new upstream (https://github.com/xippios/sdk-usda-nass/issues/49)."""

COLUMNS = "columns"
"""The list of the columns themselves, the table of ``docs/upstream/param_define.md``."""

PACKAGED_LISTS: tuple[str, ...] = (COLUMNS, *PACKAGED_PARAMS)
"""Every list that the package ships, which the reference script hands core's frame."""


def columns() -> list[Column]:
    """Every Quick Stats column, from the packaged list ``columns``."""
    return PackagedList.load(PACKAGE, COLUMNS).parse(Column, source=SOURCE)


@functools.cache
def _column_names() -> dict[str, str]:
    """Each column's name as Quick Stats takes it to itself, as core's ``closest`` takes a list.

    The name is ``column_label``; the page's text of ``column`` is no such name.
    """
    return {column.column_label: column.column_label for column in columns()}


def unknown_column(given: str, sent: str) -> InvalidRequestError:
    """The refusal of a name whose column the packaged table lacks (conventions §5).

    Args:
        given: The name as the caller gave it, e.g. ``"comodity_desc"``, or a filter's key
            with its operator, ``"yeer__GE"``, whose column is refused.
        sent: The sentence that says what was sent, e.g. ``"Nothing was sent."``.

    Returns:
        The error, which names the closest columns of the table, compared without regard to
        case, and the task that lists them all, with its MCP tool.
    """
    close = closest(given.partition("__")[0], _column_names())
    hint = f"; did you mean {', '.join(name for name, _ in close)}?" if close else "."
    return InvalidRequestError(
        f"{given!r} is not a Quick Stats column{hint} {sent} list_columns() lists the columns "
        "(over MCP, the tool usda_nass_list_columns).",
        source=SOURCE,
    )


def check_column(param: str) -> None:
    """Refuse a ``param`` that the packaged column table lacks, before any request.

    Quick Stats refused the three unknown names that were sent, ``not_a_column``,
    ``COMMODITY_DESC``, a column in another case, and ``value``, a column as upstream's page
    spells it, each with HTTP 400 ``no value`` (``docs/upstream/OBSERVED.md``, "An unknown
    parameter of get_param_values: HTTP 400"), so the check is the package's own and raises
    the class of that refusal, no ``UnknownCode`` (conventions §5; sdk-core ADR-0041, decision
    8). ``CV %``, the page's spelling of ``CV (%)``, is refused too, without its answer being
    known.

    Args:
        param: A column's name, e.g. ``"county_name"``.

    Raises:
        InvalidRequestError: No column of the table has the name; it names the closest
            columns and says that nothing was sent.
    """
    if param not in _column_names():
        raise unknown_column(param, "Nothing was sent.")


@functools.cache
def codes(param: str) -> PackagedCodes:
    """The packaged list of ``param``, declared once per process with core's check (§5).

    Each value stands for itself, so the list has no name field, and its values are
    compared without regard to case, as Quick Stats compares them
    (``docs/upstream/OBSERVED.md``, "A value's case is ignored"). Core keeps the list that a
    look-up read for a day with this declaration (sdk-core ADR-0074, decision 1).

    Args:
        param: One of ``PACKAGED_PARAMS``, e.g. ``"state_alpha"``.
    """
    return PackagedList.load(PACKAGE, param).codes(param, fold_case=True, source=SOURCE)


REASON = (
    "Quick Stats ignores case but counts no records for a value it does not know, the "
    "answer a query without data gets, so the package refuses it."
)
"""Why a value of a packaged parameter is refused, in the refusal before a request and in the
one after a look-up alike (conventions §5)."""


def listed_by(param: str) -> str:
    """The sentence that ends the refusal of a value of ``param`` to which none comes close."""
    return (
        f"list_param_values({param!r}) lists the known values (over MCP, the tool "
        "usda_nass_list_param_values)."
    )


_YEAR = "year"
"""The column whose value, bare or with a comparison, is a whole year."""

_COMPARISONS = frozenset({"", "LE", "LT", "GT", "GE", "NE"})
"""The operators of a ``year`` filter whose value is a year, the bare key among them; a
pattern of ``__LIKE`` or ``__NOT_LIKE`` is no year and goes unchecked."""

_ONE_OF_TWO = (
    "Quick Stats keeps one of two bounds on year and one of two on week_ending, and the "
    "package, by a rule of its own, sends no two filters on one column."
)
"""Why two filters on one column are refused: what the recordings show of ``year`` and of
``week_ending`` (``docs/upstream/OBSERVED.md``, "One bound on year a query" and "Two bounds
on week_ending"), and on every other column the package's rule alone, since no two different
keys on one column were sent but those on ``year`` and ``week_ending``, and the two columns
given twice, ``state_alpha`` and ``commodity_desc``, were each given under one key ("A column
given twice")."""

_A_RANGE_OF_YEARS = (
    "For a range of years, call get_data with split_by_year=True (over MCP, the tool "
    "usda_nass_get_data), or make one call for each year with year alone."
)

_SEVERAL_YEARS = (
    "Make one call for each year whose records you want, with year alone, or for a range "
    "of years give get_data year__GE, year__LE and split_by_year=True (over MCP, the tool "
    "usda_nass_get_data)."
)
"""What the refusal of a list on ``year`` names in its place: the years wanted, since a list
under ``year__NE`` names the others, and the split's own filters, since the call it refuses
may ask for the split already."""


def _check_key(key: str, known: Mapping[str, str]) -> None:
    """Refuse a key whose column the table lacks, or whose ``__`` no known operator follows."""
    column, underscores, operator = key.partition("__")
    if column not in known:
        raise unknown_column(key, "Nothing was sent.")
    if underscores and operator not in OPERATORS:
        allowed = ", ".join(f"__{op}" for op in OPERATORS)
        problem = f"unknown operator {operator!r}" if operator else "no operator after '__'"
        raise InvalidRequestError(
            f"{key!r}: {problem}; use one of {allowed}. Nothing was sent.", source=SOURCE
        )


def _check_one_a_column(filters: Filters, *, split_by_year: bool) -> None:
    """Refuse a second filter on a column, the first such pair in the caller's order.

    Quick Stats keeps one of two bounds on ``year`` and on ``week_ending``
    (``docs/upstream/OBSERVED.md``, "One bound on year a query" and "Two bounds on
    week_ending"), so it answers for another range than the one asked for. No two different
    keys on one column were sent but those on ``year`` and ``week_ending``, and the two columns
    given twice, ``state_alpha`` and ``commodity_desc``, were each given under one key ("Two
    bounds on week_ending", "A column given twice"). A pair on another column is refused
    alike, whatever its operators, by the package's rule alone, since an answer that cannot be
    told from a true one is the one this check keeps from the caller.
    ``split_by_year`` leaves the filters on ``year`` to ``get_data``'s split, which reads its
    three forms itself.
    """
    first: dict[str, str] = {}
    for key in filters:
        column = key.partition("__")[0]
        if split_by_year and column == _YEAR:
            continue
        if column not in first:
            first[column] = key
            continue
        advice = _A_RANGE_OF_YEARS if column == _YEAR else f"Give one filter on {column!r}."
        raise InvalidRequestError(
            f"{first[column]!r} and {key!r} are two filters on the column {column!r}. Nothing "
            f"was sent. {_ONE_OF_TWO} {advice}",
            source=SOURCE,
        )


def _check_takes_a_list(key: str, column: str, operator: str) -> None:
    """Refuse a list of values under ``key`` where it is no bare column, or is ``year``.

    Quick Stats takes the values of a column given twice as alternatives
    (``docs/upstream/OBSERVED.md``, "A column given twice"). Neither ``year`` nor a key with
    an operator was sent so, and Quick Stats keeps one of two bounds on ``year`` ("One bound
    on year a query"), so what it would make of such a list is not known. The advice names
    the values wanted, which holds under every operator: the list of ``state_alpha__NE``,
    given to ``state_alpha``, would ask for the very states it leaves out.
    """
    if column == _YEAR:
        takes, advice = "a filter on 'year'", _SEVERAL_YEARS
    elif operator:
        takes = "a key with an operator"
        advice = (
            f"Give one value, or give {column!r} without an operator the list of the values "
            "whose records you want."
        )
    else:
        return
    raise InvalidRequestError(
        f"{key!r} is given a list, and {takes} takes one value. Nothing was sent. {advice}",
        source=SOURCE,
    )


def _one_value(key: str, value: object) -> str | int:
    """``value`` as it is sent, or the refusal of a kind that is no text, whole number or date.

    Another kind would go out as its Python text, a set as ``{'ADAMS'}`` say, and ``None`` as
    an empty parameter that ``meta.request`` leaves out, so the answer's record would not show
    what was asked (https://github.com/xippios/sdk-usda-nass/issues/160). A bool is an integer
    to Python, so it is named first.

    What passes is handed on as a plain text or an ``int``, which the query and the JSON of
    ``meta.request`` print alike (conventions §4). ``Integral`` holds the whole numbers of
    other libraries beside ``int``, and a member of an enum of texts or of whole numbers is
    its value, as core's check reads it, where its ``str()`` may be its name. A date, outside
    the type of ``Filters``, is its text, ``YYYY-MM-DD``, the form in which Quick Stats was
    seen to read a bound on ``load_time`` (``docs/upstream/OBSERVED.md``, "A bound on
    load_time holds"). A ``datetime`` is a date to Python and the type of a record's
    ``load_time``, and is its text too, with a time of day, which no recording shows Quick
    Stats reading. Several values are a list or a tuple, which ``_values`` takes apart.
    """
    if isinstance(value, bool) or not isinstance(value, str | Integral | date):
        raise InvalidRequestError(
            f"{key}={value!r} is not a text or a whole number. Nothing was sent. Give a text "
            "or a whole number, or for a column without an operator, year apart, a list of "
            "them.",
            source=SOURCE,
        )
    if isinstance(value, str):
        return str.__str__(value)  # the text itself, where str() of an enum's member is its name
    return str(value) if isinstance(value, date) else int(value)


def _check_year(key: str, value: object) -> None:
    """Refuse a ``year``, bare or with a comparison, whose value is no whole year.

    Quick Stats answered ``year=20x2`` with HTTP 500 and the page of an outage
    (``docs/upstream/OBSERVED.md``, "A malformed year: HTTP 500"), which a caller cannot tell
    from an outage and the client sends four times, and no other malformed value was sent,
    so the check is the package's own. A whole year is an integer or a text of digits alone,
    ``2012`` or ``"2012"``, sent as given.
    """
    text = str(value)
    if isinstance(value, bool) or not (text.isascii() and text.isdigit()):
        raise InvalidRequestError(
            f"{key}={value!r} is not a whole year. Nothing was sent. Give the year in digits, "
            f"e.g. {key}=2012.",
            source=SOURCE,
        )


def _check_is_a_code(key: str, values: Sequence[str | int]) -> None:
    """Refuse an empty list and a whole number for a packaged parameter, in core's words.

    Every packaged list holds text, so neither can name a value of one, and both are refused
    here, before the first look-up (https://github.com/xippios/sdk-usda-nass/issues/174). An
    empty list holds no value to look up, so no later check would meet it, and the query would
    go out without a filter on its column. A whole number would be refused before the first
    look-up too, where ``tasks._newer`` compares it with the packaged list, but without the
    pointer to ``list_param_values`` and the reason that it is given here. A text that the
    packaged list lacks is left to the look-up.
    """
    if key not in PACKAGED_PARAMS:
        return
    numbers = [one for one in values if not isinstance(one, str)]
    if numbers or not values:
        codes(key).check(key, numbers, otherwise=listed_by(key), reason=REASON)


def _values(key: str, value: str | int | Sequence[str | int]) -> str | int | list[str | int]:
    """What ``key`` is given, each value as it is sent and several a list of the package's own.

    Every refusal of a value that no list of Quick Stats' is read for is raised here: a list
    that the key does not take or that holds no value, a ``year`` that is no whole year, a
    value of another kind and a whole number for a packaged parameter.
    """
    column, _, operator = key.partition("__")
    if isinstance(value, list | tuple):
        _check_takes_a_list(key, column, operator)
        if not value and key not in PACKAGED_PARAMS:
            raise InvalidRequestError(
                f"{key!r} is given an empty list, which names no value. Nothing was sent. Give "
                f"one value or more, or leave {key!r} out to get every value of the column.",
                source=SOURCE,
            )
        several = [_one_value(key, one) for one in value]
        _check_is_a_code(key, several)
        return several
    if column == _YEAR and operator in _COMPARISONS:
        _check_year(key, value)
    one = _one_value(key, value)
    _check_is_a_code(key, [one])
    return one


def validate_filters(
    filters: Filters, *, split_by_year: bool = False
) -> dict[str, str | int | list[str | int]]:
    """Make every check of the filters that sends nothing, before any request of the call.

    Quick Stats ignores unknown column names, so a misspelt key would silently query the
    whole database, keeps one of two bounds on ``year`` and on ``week_ending``, and answers
    ``year=20x2`` with HTTP 500, the answer of an outage (``docs/upstream/OBSERVED.md``, "An
    unknown column is ignored", "One bound on year a query", "Two bounds on week_ending" and
    "A malformed year: HTTP 500"). A key is ``<column>`` or ``<column>__<OPERATOR>``, and
    one column takes one key, which the README's ``## Scope`` names among the documented
    choices that a caller cannot make (https://github.com/xippios/sdk-usda-nass/issues/45):
    the recordings show Quick Stats mishandling a pair on ``year`` and on ``week_ending``
    alone, as above, and the other pairs, such as two bounds on ``load_time`` or ``__LIKE``
    with ``__NOT_LIKE`` on ``short_desc``, are refused by the package's rule alone, since no
    recording shows what Quick Stats does with them.
    The value of a bare key that names a packaged parameter (``PACKAGED_PARAMS``) is a text,
    since every packaged list holds text. Whether its list holds it is no check of this
    function: one that the packaged list lacks may be newer than the package, so the tasks
    look it up once every check here has passed (``tasks._look_up_values``). The value of
    ``year``, bare or with a comparison, must be a whole year, and the value under a key
    with another operator is checked for its kind and against no list. A bare key but
    ``year`` takes a list of values, each checked as a single one is, since Quick Stats
    reads a parameter given twice as alternatives ("A column given twice"); the recordings
    give ``state_alpha`` and ``commodity_desc`` two values each, so a list on another column
    or of more values rests on the same reading. A list under a key with an operator, one on
    ``year`` and an empty one, which would send no filter on its column, are refused. A
    tuple is taken as a list is. A value, alone or in a list, is a text or a whole number:
    ``None``, a float, a bool, a set and every other kind, ``bytes`` and a ``range`` among
    them, are refused, and beside the two only a date passes, a ``datetime`` among them,
    sent as its text, such as a bound on ``load_time``. A text and a whole number are sent
    as given. The keys are checked first, then the columns, and then what each key is given,
    each in the caller's order.

    Args:
        filters: The query parameters as the caller gave them.
        split_by_year: ``True`` leaves the filters on ``year`` to ``get_data``'s split, which
            takes ``year__GE`` with ``year__LE`` and refuses the other pairs itself.

    Returns:
        The filters as a plain dict, which a task sends and records in ``meta.request``: each
        value a text or an ``int``, as it is sent, and several values a list.

    Raises:
        InvalidRequestError: Naming the first key, in the caller's order, whose column is
            unknown, with the closest valid names, or whose operator is unknown or missing
            after ``__``, with the operators to use, then that nothing was sent: one refusal
            names the first problem (conventions §5); when the keys are known, for the first
            key on a column that an earlier key names, with what Quick Stats does with two
            bounds and, for ``year``, ``split_by_year``; when the columns are, for a list
            that the key does not take or that holds no value, a value that is no text, no
            whole number and no date, a ``year`` that is no whole year, or a whole number for
            a packaged parameter, since every packaged list holds text: core's check names
            the text codes to pass.
    """
    known = _column_names()
    for key in filters:
        _check_key(key, known)
    _check_one_a_column(filters, split_by_year=split_by_year)
    return {key: _values(key, value) for key, value in filters.items()}
