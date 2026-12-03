"""Packaged Quick Stats parameter lists and column definitions (conventions §3).

Nine parameter lists ship inside the package so the common lookups need no network
call and ``validate_filters`` refuses a value they lack before one, and the column table
from ``docs/upstream/param_define.md`` ships beside them as the list ``columns``, against
which ``check_column`` and ``validate_filters`` check a name. Files are produced by
``scripts/refresh_reference.py`` (``/refresh-reference-data``), never by hand, and a list
is read with ``PackagedList.load(PACKAGE, name)`` and a parameter's values are checked
through their declaration, ``codes(name)``; ``reference/README.md`` carries the provenance.
"""

import functools

from xippios.core import InvalidRequestError, PackagedCodes, PackagedList, closest

from xippios.usda.nass._client import SOURCE
from xippios.usda.nass.models import Column, Filters

__all__ = [
    "COLUMNS",
    "OPERATORS",
    "PACKAGED_LISTS",
    "PACKAGED_PARAMS",
    "check_column",
    "codes",
    "columns",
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
    "agg_level_desc",
    "freq_desc",
    "state_alpha",
    "statisticcat_desc",
    "unit_desc",
    "domain_desc",
)
"""Parameters whose value lists ship inside the package."""

COLUMNS = "columns"
"""The list of the columns themselves, the table of ``docs/upstream/param_define.md``."""

PACKAGED_LISTS: tuple[str, ...] = (COLUMNS, *PACKAGED_PARAMS)
"""Every list that the package ships, which the reference script hands core's frame."""


def columns() -> list[Column]:
    """Every Quick Stats column, from the packaged list ``columns``."""
    return PackagedList.load(PACKAGE, COLUMNS).parse(Column, source=SOURCE)


@functools.cache
def _column_names() -> dict[str, str]:
    """Each column's name to itself, the form in which core's ``closest`` takes a list."""
    return {column.column: column.column for column in columns()}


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

    Quick Stats refused the one unknown name that was sent, ``not_a_column``, with HTTP 400
    ``no value`` (``docs/upstream/OBSERVED.md``, "An unknown parameter of get_param_values:
    HTTP 400"), so the check is the package's own and raises the class of that refusal, no
    ``UnknownCode`` (conventions §5; sdk-core ADR-0041, decision 8). A column in another case,
    ``COMMODITY_DESC``, or as upstream's page spells it, ``value`` and ``CV %``, is refused
    too, without its answer being known.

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
    (``docs/upstream/OBSERVED.md``, "A value's case is ignored").

    Args:
        param: One of ``PACKAGED_PARAMS``, e.g. ``"state_alpha"``.
    """
    return PackagedList.load(PACKAGE, param).codes(param, fold_case=True, source=SOURCE)


_REASON = (
    "Quick Stats ignores case but counts no records for a value it does not know, the "
    "answer a query without data gets, so the package refuses it before the call."
)


def validate_filters(filters: Filters) -> dict[str, str | int]:
    """Check the filters against the packaged column table and lists before calling upstream.

    Quick Stats ignores unknown column names, so a misspelt key would silently query the
    whole database, and counts no records for an unknown value, the answer a query
    without data gets (``docs/upstream/OBSERVED.md``, "An unknown column is ignored" and
    "An unknown value counts 0"). A key is ``<column>`` or ``<column>__<OPERATOR>``. The value of a
    bare key that names a packaged parameter (``PACKAGED_PARAMS``) must be in its
    packaged list, compared without regard to case as Quick Stats compares it; a key
    with an operator is checked as a key only. Every value is sent as given.

    Args:
        filters: The query parameters as the caller gave them.

    Returns:
        The filters as a plain dict, unchanged.

    Raises:
        InvalidRequestError: Naming the first key, in the caller's order, whose column is
            unknown, with the closest valid names, or whose operator is, with the operators
            to use, then that nothing was sent: one refusal names the first problem
            (conventions §5); or, when the keys are known, for a packaged parameter given an
            integer, since every packaged list holds text: core's check names the text
            codes to pass.
        UnknownCode: When the keys are known, for the first packaged parameter whose
            value its packaged list lacks, naming the list, its fetch date, that nothing
            was sent and the closest known values, or pointing at ``list_param_values``
            (the MCP tool ``usda_nass_list_param_values``) when none is close.
    """
    known = _column_names()
    for key in filters:
        column, _, operator = key.partition("__")
        if column not in known:
            raise unknown_column(key, "Nothing was sent.")
        if operator and operator not in OPERATORS:
            allowed = ", ".join(f"__{op}" for op in OPERATORS)
            raise InvalidRequestError(
                f"{key!r}: unknown operator {operator!r}; use one of {allowed}. Nothing was sent.",
                source=SOURCE,
            )
    for key, value in filters.items():
        if key in PACKAGED_PARAMS:
            # The caller's spelling is sent; the refusal names the closest known values in
            # their canonical spelling, or points at the list's lookup when none is close.
            codes(key).check(
                key,
                value,
                otherwise=(
                    f"list_param_values({key!r}) lists the known values (over MCP, the tool "
                    "usda_nass_list_param_values)."
                ),
                reason=_REASON,
            )
    return dict(filters)
