"""Live smoke tests, one per task, the real paths of a query, and the nightly comparison of the
packaged lists.

Skipped unless XIPPIOS_LIVE_TESTS=1 (conventions §10); ``/add-endpoint`` adds the smoke
tests. Core's ``test_packaged_list_is_current`` runs once for each entry of ``LIVE_LISTS``,
the ten packaged parameter lists, by the star import below (sdk-core ADR-0055). The run
sends 25 requests: one for each of the ten lists, the count of ``count_data``, the count and
the data of ``get_data``, the counties of Texas of ``list_param_values``, the two counts and
the two fetches of a split over two years, the two counts of one bound on ``year`` through
the wrapper, the count and the data of a ``load_time__GE`` query, the count of a list of two
values and of each of them, and none for ``list_columns``, which answers from the package.
Each test's docstring counts its own, and no two tests send the same query, which the client
would answer from its cache. They stand in the line that core's plugin prints at its end,
``requests sent by the live run``, with each host and its count
(https://github.com/xippios/sdk-usda-nass/issues/51).
"""

from datetime import datetime
from functools import partial

import pytest
from xippios.core.testing.live import *  # noqa: F403

from xippios.usda.nass import api, params, tasks
from xippios.usda.nass.params import PACKAGED_PARAMS

pytestmark = [pytest.mark.live, pytest.mark.anyio]

LIVE_LISTS = {
    param: (params.codes(param), partial(api.get_param_values, param)) for param in PACKAGED_PARAMS
}
"""The ten packaged parameter lists, each compared with the list upstream serves now by one
keyed ``get_param_values`` call through the wrapper the refresh script fetches it with
(https://github.com/xippios/sdk-usda-nass/issues/58)."""

NO_LIVE_LIST: dict[str, str] = {
    "columns": (
        "No operation serves the column table: the reference script reads it from the snapshot "
        "of https://quickstats.nass.usda.gov/param_define, docs/upstream/param_define.md, "
        "which scripts/refresh_upstream.py --check compares with the page."
    ),
}
"""The column table, not compared: upstream prints it on a page of its documentation alone."""


async def test_count_data_live() -> None:
    """One count: 1 request."""
    result = await tasks.count_data_async(
        {"commodity_desc": "CORN", "year__GE": 2012, "state_alpha": "VA"}
    )
    assert result.data > 0
    assert result.meta.request["commodity_desc"] == "CORN"


SMALL: dict[str, str | int] = {
    "commodity_desc": "CORN",
    "year": 2012,
    "state_alpha": "VA",
    "statisticcat_desc": "AREA PLANTED",
    "agg_level_desc": "STATE",
}
"""Virginia's corn area planted of 2012, as ``api_get/corn_VA_2012_area_planted`` holds it."""

PRICES: dict[str, str | int] = {
    "commodity_desc": "CORN",
    "statisticcat_desc": "PRICE RECEIVED",
    "domain_desc": "TOTAL",
    "agg_level_desc": "STATE",
    "state_alpha": "IA",
}
"""Iowa's corn prices received without a year, as ``api_get/corn_price_received_IA_2023``
holds them: a small slice, 13 records a year when recorded."""


async def test_get_data_live() -> None:
    """A count and the data: 2 requests."""
    result = await tasks.get_data_async(SMALL)
    assert result.data
    commodity = result.data[0].commodity_desc  # bound first, so a failure prints no record
    assert commodity == "CORN"
    figure = result.data[0].value_number
    assert figure is not None


async def test_list_columns_live() -> None:
    """Answered from the packaged list, no request; the snapshot's ``--check`` compares it."""
    result = await tasks.list_columns_async()
    assert len(result.data) == 39
    assert any(column.column_label == "commodity_desc" for column in result.data)


async def test_list_param_values_live() -> None:
    """The counties of Texas, a column that the package does not ship, with the filters of
    ``get_param_values/county_name_TX``, so the call reaches upstream: 1 request."""
    assert "county_name" not in PACKAGED_PARAMS
    result = await tasks.list_param_values_async("county_name", filters={"state_alpha": "TX"})
    assert result.meta.endpoint == "get_param_values"
    assert result.meta.request == {"param": "county_name", "state_alpha": "TX"}
    count = len(result.data)  # bound first, so a failure prints a number, not the list
    assert count >= 254
    has_harris = "HARRIS" in result.data
    assert has_harris


async def test_get_data_split_by_year_live() -> None:
    """Two years of Iowa's corn prices, split: each year's count, then each year's data, 4
    requests, the records in year order and no count of the range."""
    result = await tasks.get_data_async(
        {**PRICES, "year__GE": 2023, "year__LE": 2024}, split_by_year=True
    )
    years = [record.year for record in result.data]
    assert sorted(set(years)) == [2023, 2024]
    assert years == sorted(years)
    assert all(record.state_alpha == "IA" for record in result.data)
    assert result.meta.total is None
    assert result.meta.request["split_by_year"] is True


async def test_upstream_keeps_one_bound_on_year_live() -> None:
    """Quick Stats counts ``year__GE`` with ``year__LE`` as ``year__GE`` alone
    (``docs/upstream/OBSERVED.md``, "One bound on year a query"), the reason the tasks refuse
    two filters on ``year``, so the pair goes through the wrapper: 2 requests. Two counts
    that differ say that Quick Stats reads both bounds now, and the refusal is to be looked
    at again."""
    pair = await api.get_counts({**PRICES, "year__GE": 2023, "year__LE": 2023})
    lower = await api.get_counts({**PRICES, "year__GE": 2023})
    counted, alone = pair.payload.count, lower.payload.count
    assert alone > 0
    assert counted == alone


async def test_get_data_by_load_time_live() -> None:
    """Virginia's corn area planted of 2012 loaded from 2016 on, the "changed since" that
    Quick Stats offers (``docs/upstream/OBSERVED.md``, "A bound on load_time holds"): a count
    and the data, 2 requests, each record loaded on or after the bound."""
    bound = datetime(2016, 1, 1)
    result = await tasks.get_data_async({**SMALL, "load_time__GE": "2016-01-01"})
    loads = [record.load_time for record in result.data]
    assert loads
    assert all(load >= bound for load in loads)
    assert result.meta.total == len(loads)


async def test_a_list_of_values_counts_the_sum_of_its_values_live() -> None:
    """The area planted to soybeans and to corn in Iowa in 2012: the list of the two counts the
    sum of their single counts, 3 requests. No page of Quick Stats documents that a parameter
    given twice is read as alternatives (``docs/upstream/OBSERVED.md``, "A column given
    twice"), and ``filters`` takes a list of values on the recordings alone, so a count that
    is not the sum says that Quick Stats reads it otherwise now, and the list is to be looked
    at again. Soybeans stand first, the order of ``commodity_desc`` that no recording holds."""
    area = {**SMALL, "state_alpha": "IA"}
    both = await tasks.count_data_async({**area, "commodity_desc": ["SOYBEANS", "CORN"]})
    soybeans = await tasks.count_data_async({**area, "commodity_desc": "SOYBEANS"})
    corn = await tasks.count_data_async({**area, "commodity_desc": "CORN"})
    counted, singles = both.data, (soybeans.data, corn.data)
    assert min(singles) > 0
    assert counted == sum(singles)
