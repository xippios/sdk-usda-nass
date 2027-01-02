"""Pydantic models mirroring upstream's payloads, one ``UpstreamModel`` per object.

Conventions §3 and ``/add-endpoint`` give the rules.

Quick Stats sends every value of a record as a string but ``year``, an integer
(``docs/upstream/OBSERVED.md``, "A record's fields"); the models coerce the numeric and
temporal ones and keep the rest verbatim, empty strings included. ``value`` stays the published
string, because a suppression code such as ``"(D)"`` is information; ``value_number``
is its parsed form and travels as a JSON number, and ``cv_percent`` and
``cv_percent_number`` stand so too (conventions §3). What each code means stands in
``VALUE_CODES`` in the words of NASS's Quick Stats Glossary, ``docs/upstream/glossary.md``,
and an answer of ``get_data`` says it in ``meta.notes``. Each code field declares by
``NamedBy`` the field beside it in which Quick Stats sends the code's name (conventions
§4; sdk-core ADR-0067, decision 6). Column meanings are those that ``list_columns`` answers,
each a ``Column``, the row of ``docs/upstream/param_define.md`` as printed with the name
that a filter takes beside it, ``column_label``; the response shapes are in
``api.md`` and the recorded fixtures. None of those columns is a personal identifier, so
``QuickStatsRecord`` keeps every one.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import Field, computed_field, field_validator
from xippios.core import NamedBy, UpstreamModel, parse_decimal

__all__ = [
    "GLOSSARY_TITLE",
    "VALUE_CODES",
    "ApiGetResponse",
    "Column",
    "Filters",
    "GetCountsResponse",
    "QuickStatsRecord",
]

GLOSSARY_TITLE = "Quick Stats Glossary (January 2015)"
"""The title of NASS's glossary, https://quickstats.nass.usda.gov/src/glossary.pdf, as the
PDF prints it, by which a note on a code names it."""

VALUE_CODES: Mapping[str, str] = {
    "D": "Withheld to avoid disclosing data for individual operations.",
    "DU": (
        "Beginning January 2015, NASS no longer publish preliminary prices. NASS continues to "
        "publish full-month prices. For a detailed explanation of this change, see "
        "http://www.nass.usda.gov/Surveys/Guide_to_NASS_Surveys/Prices/updates.pdf."
    ),
    "H": (
        "Coefficient of variation or generalized coefficient of variation is greater than or "
        "equal to 99.95 percent or the standard error is greater than or equal to 99.95 "
        "percent of the mean."
    ),
    "L": (
        "Coefficient of variation or generalized coefficient of variation is less than 0.05 "
        "percent or the standard error is less than 0.05 percent of the mean."
    ),
    "NA": "Not available.",
    "S": "Insufficient number of reports to establish an estimate.",
    "X": "Not applicable.",
    "Z": "Less than half the rounding unit.",
}
"""The codes of the glossary's Abbreviations that a record may print in ``Value`` and
``CV (%)`` in place of a figure, in parentheses as ``(D)``, each with the glossary's words,
in its order.

Written by hand from the glossary and held against it by an offline test (sdk-core
ADR-0061, decision 12). The recordings print ``(D)`` alone, in ``Value`` and in ``CV (%)``
of the Census (``docs/upstream/OBSERVED.md``, "A code in Value is padded with spaces"),
and the other seven stand by the glossary, which does not say which column prints which
code, so each stands for both. The glossary lists them beside ``CV``, the column itself,
and ``GE``, ``GT``, ``LE`` and ``LT``, four of the operators, none of them a code in place
of a figure. ``DU`` stands among the codes, since the glossary lists it so, though its
words speak of preliminary prices.
"""

Filters = Mapping[str, str | int | Sequence[str | int]]
"""Quick Stats query parameters, as upstream names them.

Keys are the column names that ``list_columns`` answers (``commodity_desc``,
``state_alpha``, ``year``, ...), optionally suffixed with an operator: ``__LE``, ``__LT``,
``__GT``, ``__GE``, ``__LIKE``, ``__NOT_LIKE``, ``__NE``. Example:
``{"commodity_desc": "CORN", "year__GE": 2012, "state_alpha": "VA"}``. Upstream ignores
unknown column names rather than rejecting them; the tasks validate keys first.

A list holds several values of one column, ``{"state_alpha": ["VA", "IA"]}``, and is sent as
the parameter given once for each. Recordings of two values show Quick Stats reading them as
alternatives for ``state_alpha`` and for ``commodity_desc``, and a list on another column or of
more values rests on the same reading (``docs/upstream/OBSERVED.md``, "A column given twice").
The tasks take a list for a column without an operator, ``year`` apart, a tuple as a list, and
no other sequence. They refuse a value of a kind that this type does not declare before a
request, ``None``, a float, a bool or a set say, but for a date and a ``datetime``, which are
sent as their text, ``YYYY-MM-DD`` and ``YYYY-MM-DD HH:MM:SS``.
"""


_PRINTED_OTHERWISE: Mapping[str, str] = {
    "reference_period_ desc": "reference_period_desc",
    "value": "Value",
    "CV %": "CV (%)",
}
"""The three names that the page of column definitions prints otherwise than Quick Stats
names the column, each to that name: the stray space of one name, and the two data value
columns as a record of ``api_GET`` names them (``docs/upstream/api.md``;
``docs/upstream/OBSERVED.md``, "A record's fields")."""


class Column(UpstreamModel):
    """One row of Quick Stats' page of column definitions, its cells as the page prints them.

    The fields under the page's headers hold its text, and the readings stand beside them,
    ``column_label`` and ``max_length_number`` (conventions §3; sdk-core ADR-0060, decision
    7). The packaged ``columns.json`` holds the cells alone, which ``dump_upstream`` gives
    back.

    Attributes:
        column: The cell under "Column or Header Name" as printed: the column's name and,
            in parentheses, the search page's header where the page gives one, e.g.
            ``"commodity_desc (Commodity)"``, ``"class_desc"``, ``"value"``, ``"CV %"``.
        dimension: The heading that the page sets the column under, as printed: the What,
            Where or When dimension or the data value.
        max_length: The cell under "Max Length" as printed, e.g. ``"80"``.
        definition: The cell under "Definition", the page's definition of the column.
    """

    column: str
    dimension: str
    max_length: str
    definition: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def column_label(self) -> str:
        """``column`` as Quick Stats names the column, the name that a filter's key takes.

        ``param`` of ``list_param_values`` takes it too: ``"commodity_desc"`` for
        ``"commodity_desc (Commodity)"``, the search page's header left out, and ``"Value"``
        and ``"CV (%)"`` for ``"value"`` and ``"CV %"``, as a record of ``api_GET`` names them.
        """
        name = re.sub(r"\s*\(.*\)$", "", self.column)
        return _PRINTED_OTHERWISE.get(name, name)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_length_number(self) -> int:
        """``max_length`` as a number, e.g. ``80``.

        Every row of the page prints a whole number, which the reference script checks before
        it writes ``columns.json``.
        """
        return int(self.max_length)


class GetCountsResponse(UpstreamModel):
    """Payload of ``GET /api/get_counts``: ``{"count": 22345}``.

    Attributes:
        count: Number of records the same filters would return from ``api_GET``.
    """

    count: int


class _Published(UpstreamModel):
    """The published figure as Quick Stats sends it, plus its parsed form."""

    value: str = Field(validation_alias="Value")
    """The published figure as Quick Stats prints it in ``Value``, ``"510,000"``, or a code
    in its place, such as ``"(D)"``, which the Census prints behind spaces and the Quick
    Stats Glossary defines as "Withheld to avoid disclosing data for individual
    operations." ``VALUE_CODES`` holds the glossary's eight codes with its words, and an
    answer of ``get_data`` says in ``meta.notes`` what each code that its records print
    means."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def value_number(self) -> Decimal | None:
        """``value`` as a number, or ``None`` for a code in its place, such as ``"(D)"``.

        The Quick Stats Glossary defines ``"(D)"`` as "Withheld to avoid disclosing data for
        individual operations." ``VALUE_CODES`` holds the glossary's eight codes with its
        words, and an answer of ``get_data`` says in ``meta.notes`` what each code that its
        records print means.
        """
        return parse_decimal(self.value)


class QuickStatsRecord(_Published):
    """One published estimate from ``api_GET``, every column Quick Stats returns.

    Columns keep their upstream names; ``Value`` and ``CV (%)`` are read under the
    upstream spelling and carried as ``value`` and ``cv_percent``. ``value`` stays a
    string because it carries either a number with thousands separators (``"510,000"``)
    or a suppression code such as ``"(D)"``; ``value_number`` parses the numeric case.
    ``cv_percent`` stays the printed coefficient of variation, a number, a code such as
    ``"(D)"`` or empty, and ``cv_percent_number`` parses the numeric case
    (https://github.com/xippios/sdk-usda-nass/issues/36). An answer of ``get_data`` says
    in ``meta.notes`` what each code that its records print means, in the words of the
    Quick Stats Glossary that ``VALUE_CODES`` holds. The state, district, county,
    watershed and country codes each name the field beside them that holds their name;
    ``congr_district_code``, ``begin_code``, ``end_code`` and ``zip_5`` have none.
    """

    source_desc: str
    sector_desc: str
    group_desc: str
    commodity_desc: str
    class_desc: str
    prodn_practice_desc: str
    util_practice_desc: str
    statisticcat_desc: str
    unit_desc: str
    short_desc: str
    domain_desc: str
    domaincat_desc: str
    agg_level_desc: str
    state_ansi: Annotated[str, NamedBy("state_name")]
    state_fips_code: Annotated[str, NamedBy("state_name")]
    state_alpha: Annotated[str, NamedBy("state_name")]
    state_name: str
    asd_code: Annotated[str, NamedBy("asd_desc")]
    asd_desc: str
    county_ansi: Annotated[str, NamedBy("county_name")]
    county_code: Annotated[str, NamedBy("county_name")]
    county_name: str
    region_desc: str
    zip_5: str
    watershed_code: Annotated[str, NamedBy("watershed_desc")]
    watershed_desc: str
    congr_district_code: str
    country_code: Annotated[str, NamedBy("country_name")]
    country_name: str
    location_desc: str
    year: int
    freq_desc: str
    begin_code: str
    end_code: str
    reference_period_desc: str
    week_ending: date | None
    load_time: datetime
    cv_percent: str = Field(validation_alias="CV (%)")
    """The coefficient of variation as Quick Stats prints it in ``CV (%)``: a number, empty,
    or a code in its place, such as ``"(D)"``, which the Quick Stats Glossary defines as
    "Withheld to avoid disclosing data for individual operations." ``VALUE_CODES`` holds the
    glossary's eight codes with its words, and an answer of ``get_data`` says in
    ``meta.notes`` what each code that its records print means."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cv_percent_number(self) -> Decimal | None:
        """``cv_percent`` as a number, or ``None`` for a code such as ``"(D)"`` or none.

        The Quick Stats Glossary defines ``"(D)"`` as "Withheld to avoid disclosing data for
        individual operations." ``VALUE_CODES`` holds the glossary's eight codes with its
        words, and an answer of ``get_data`` says in ``meta.notes`` what each code that its
        records print means.
        """
        return parse_decimal(self.cv_percent)

    @field_validator("week_ending", mode="before")
    @classmethod
    def _empty_is_none(cls, raw: object) -> object:
        return None if raw == "" else raw


class ApiGetResponse(UpstreamModel):
    """Payload of ``GET /api/api_GET`` with ``format=JSON``: ``{"data": [...]}``."""

    data: list[QuickStatsRecord]
