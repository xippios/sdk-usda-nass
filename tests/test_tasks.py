"""Replay tests on recorded fixtures, at least one per task (conventions §10).

``/add-endpoint`` and ``/record-fixture`` add them. Where a value is looked up, ``serve_lists``
serves each packaged list as Quick Stats' own, with the newer values that a test names behind
it: no recording shows Quick Stats listing one that the package lacks.
"""

import argparse
import ast
import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from numbers import Integral
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import respx
from xippios.core import (
    Answer,
    InvalidRequestError,
    MemoryCache,
    NotFoundError,
    PackagedCodes,
    PackagedList,
    Result,
    UnknownCode,
    UpstreamError,
    ValidationError,
    load_json,
    parse_decimal,
)
from xippios.core.client import cache_key
from xippios.core.http import status_for
from xippios.core.mcp import build_parser, main
from xippios.core.redaction import scrub_url
from xippios.core.testing import (
    REDACTED,
    ReplayFixture,
    assert_time_between,
    load_fixture,
    mcp_call,
    mcp_call_text,
    recorded_query,
    sent_query,
    sent_urls,
)

from xippios.usda.nass import api, tasks
from xippios.usda.nass._client import BASE_URL, client, config
from xippios.usda.nass.errors import MCP_SPLIT_YEARS, SPLIT_CEILING, QueryTooLarge
from xippios.usda.nass.mcp import run, server
from xippios.usda.nass.models import ApiGetResponse, Filters, GetCountsResponse, QuickStatsRecord
from xippios.usda.nass.params import (
    OPERATORS,
    PACKAGE,
    PACKAGED_PARAMS,
    columns,
    validate_filters,
)

NO_MATCH = (
    "no Quick Stats record matches the filters of GET /api/api_GET/ (upstream: bad request "
    "- invalid query)"
)
"""What ``classify`` maps Quick Stats' HTTP 400 for filters without a record to."""

EXAMPLE_FILTERS: dict[str, str | int] = {
    "commodity_desc": "CORN",
    "year__GE": 2012,
    "state_alpha": "VA",
}


def serve_lists(
    respx_mock: respx.MockRouter, newer: Mapping[str, Sequence[str]] | None = None
) -> respx.Route:
    """Serve Quick Stats' own list of a packaged parameter, for the look-up of a value.

    NOT RECORDED: each list's answer holds the values of its packaged file, which the reference
    script fetched from Quick Stats, served in memory for the request of its own list
    (conventions §10, kind 3). The values of ``newer`` stand behind them, by their parameter,
    and Quick Stats was not seen to list one (conventions §10, kind 4).
    """

    def answer(request: httpx.Request) -> httpx.Response:
        param = request.url.params["param"]
        values = [record[param] for record in PackagedList.load(PACKAGE, param).records]
        return httpx.Response(200, json={param: [*values, *(newer or {}).get(param, ())]})

    return respx_mock.get(f"{BASE_URL}/get_param_values/").mock(side_effect=answer)


def lists_read(route: respx.Route) -> list[str]:
    """The ``param`` of each list that the route of ``serve_lists`` answered, oldest first."""
    return [httpx.URL(url).params["param"] for url in sent_urls(route)]


def test_count_data_replays_the_documented_example(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``count_data`` sends upstream's ``get_counts`` and answers its count, ``meta.endpoint``
    naming the operation as upstream does."""
    route = replay_fixture("get_counts", "corn_VA_since_2012")
    result = tasks.count_data(EXAMPLE_FILTERS)
    assert result.data == 22345
    assert result.meta.total == 22345
    assert result.meta.source == "usda-nass"
    assert result.meta.endpoint == "get_counts"
    assert result.meta.request == EXAMPLE_FILTERS
    sent = sent_query(route)
    assert sent["commodity_desc"] == "CORN"
    assert sent["year__GE"] == "2012"
    assert sent["state_alpha"] == "VA"
    assert "key" in sent


@pytest.mark.anyio
async def test_unknown_columns_are_ignored_upstream(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Characterisation at layer 1: Quick Stats drops unknown columns and counts everything."""
    replay_fixture("get_counts", "unknown_column")
    assert (await api.get_counts({"not_a_column": "x"})).payload.count == 57873464


COLUMNS_LISTED = "list_columns() lists the columns (over MCP, the tool usda_nass_list_columns)."
"""What a refusal of an unknown column ends with: the task that lists them, and its tool
(conventions §8), where it named a file of the repository that the package does not ship
(https://github.com/xippios/sdk-usda-nass/issues/47)."""
UNKNOWN_COLUMN = (
    "'comodity_desc' is not a Quick Stats column; did you mean commodity_desc, domaincat_desc, "
    f"domain_desc? Nothing was sent. {COLUMNS_LISTED}"
)
UNKNOWN_OPERATOR = (
    "'year__GTE': unknown operator 'GTE'; use one of __LE, __LT, __GT, __GE, __LIKE, "
    "__NOT_LIKE, __NE. Nothing was sent."
)


@pytest.mark.parametrize(
    ("filters", "refusal"),
    [
        ({"comodity_desc": "CORN", "year__GTE": 2012, "state_alpha": "XX"}, UNKNOWN_COLUMN),
        ({"year__GTE": 2012, "comodity_desc": "CORN", "state_alpha": "XX"}, UNKNOWN_OPERATOR),
        ({"commodity_desc": "CORN", "year__GTE": 2012}, UNKNOWN_OPERATOR),
    ],
    ids=["column-first", "operator-first", "operator-alone"],
)
def test_unknown_filter_keys_are_rejected_before_any_call(
    respx_mock: respx.MockRouter, filters: dict[str, str | int], refusal: str
) -> None:
    """A refusal of the call as given names the first problem that it finds, the first
    unknown column or operator in the caller's order, and gathers no list of every problem
    (conventions §5, sdk-core ADR-0061, decision 7). The keys are checked before the values,
    so ``state_alpha=XX`` is not reached, and the refusal comes before any request and says
    so (sdk-core ADR-0045)."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data(filters)
    assert not isinstance(info.value, UnknownCode)
    assert str(info.value) == refusal
    assert not respx_mock.calls


def test_a_column_in_another_case_is_refused_with_the_column_named(
    respx_mock: respx.MockRouter,
) -> None:
    """The closest columns are found without regard to case, as core's ``closest`` reads a
    name, so a filter key and a ``param`` in upper case are led to the column."""
    with pytest.raises(InvalidRequestError, match=r"did you mean commodity_desc[,?]"):
        tasks.count_data({"COMMODITY_DESC": "CORN"})
    with pytest.raises(InvalidRequestError, match=r"did you mean commodity_desc[,?]"):
        tasks.list_param_values("COMMODITY_DESC")
    assert not respx_mock.calls


def test_every_documented_operator_passes_validation(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    # One recorded count answers each operator's query: the test asserts that the key
    # is sent and the count read, as upstream counts alike (conventions §10, kind 3). A
    # comparison on year takes a whole year (https://github.com/xippios/sdk-usda-nass/issues/45).
    replay_fixture("get_counts", "corn_VA_since_2012")
    for key in ["year__LE", "year__LT", "year__GT", "year__GE", "commodity_desc__LIKE",
                "commodity_desc__NOT_LIKE", "state_alpha__NE", "Value"]:  # fmt: skip
        value = 2012 if key.startswith("year__") else "x"
        assert tasks.count_data({key: value}).data == 22345


def documented_operators() -> dict[str, str]:
    """Each operator of the snapshot's section ``Operators`` in ``docs/upstream/api.md`` with
    its sign, in the document's order: ``{"LE": "<=", ..., "NE": "not equal"}``."""
    snapshot = Path(__file__).parents[1] / "docs" / "upstream" / "api.md"
    section = snapshot.read_text(encoding="utf-8").partition("\n### Operators\n")[2]
    assert section, "the snapshot has a section Operators"
    return dict(re.findall(r"^__([A-Z_]+) = (.+?)\s*$", section, flags=re.MULTILINE))


def test_the_operators_are_those_the_snapshot_lists() -> None:
    """``OPERATORS``, written by hand, holds the operators of the snapshot's section
    ``Operators`` in ``docs/upstream/api.md``, in its order, so an operator that the
    document adds or drops fails here (conventions §10; sdk-core ADR-0061, decision 12)."""
    from xippios.usda.nass.params import OPERATORS

    documented = tuple(documented_operators())
    assert documented == OPERATORS == ("LE", "LT", "GT", "GE", "LIKE", "NOT_LIKE", "NE")


@pytest.mark.anyio
async def test_the_columns_tool_gives_each_operator_with_the_snapshots_sign() -> None:
    """``usda_nass_list_columns`` says in its description how a column takes an operator,
    each of the seven with the sign that the snapshot gives it, so an agent that lists the
    columns can write a filter's key (conventions §10; sdk-core ADR-0061, decision 12;
    https://github.com/xippios/sdk-usda-nass/issues/47)."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    description = " ".join((tools["usda_nass_list_columns"].description or "").split())
    signs = documented_operators()
    assert (len(signs), signs["LE"], signs["NE"]) == (7, "<=", "not equal")
    listed = ", ".join(f"``__{operator}`` ({sign})" for operator, sign in signs.items())
    assert listed in description
    assert len(description) < 1000


def test_query_too_large_is_an_invalid_request_for_http_too() -> None:
    """The package's ``QueryTooLarge`` is core's, kept as a subclass for ``year``, so a
    caller catches either (https://github.com/xippios/sdk-core/issues/317)."""
    from xippios.core import QueryTooLarge as CoreQueryTooLarge

    assert issubclass(QueryTooLarge, CoreQueryTooLarge)
    assert issubclass(QueryTooLarge, InvalidRequestError)
    assert status_for(QueryTooLarge(70_000)) == 422
    refused = QueryTooLarge(70_000, year=2021)
    assert (refused.count, refused.limit, refused.year, refused.request) == (
        70_000, 50_000, 2021, None,
    )  # fmt: skip


def fetched_as_written(name: str) -> datetime:
    """A packaged file's ``fetched``, read from its text: UTC to the second, with ``Z``.

    ``PackagedList.write`` writes it so (``"2026-10-28T15:01:38Z"``); a bare date, as the
    files carried before the refresh of 2026-10-28, fails here rather than read as midnight.
    """
    text = load_json(PACKAGE, f"{name}.json")["fetched"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", text), (name, text)
    when = datetime.fromisoformat(text)
    assert when.utcoffset() == timedelta(0), (name, text)
    return when


def test_the_package_ships_no_enum_of_its_lists() -> None:
    """A filter takes upstream's text, which the tasks compare with the packaged list, or
    Quick Stats' own, without regard to case, so no enum of a list ships beside it: the
    eleven generated in ``xippios.usda.nass.enums`` left in 0.4.0, since nothing in the
    package read them once the slices left
    (https://github.com/xippios/sdk-usda-nass/issues/89)."""
    import importlib.util

    assert importlib.util.find_spec("xippios.usda.nass.enums") is None


@pytest.mark.anyio
async def test_upstream_counts_no_records_for_an_unknown_packaged_value(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """The refusal's premise, recorded at layer 1 on 2026-10-28: Quick Stats answers a
    ``state_alpha`` it does not know with HTTP 200 and a count of 0, the answer a query
    without data gets."""
    route = replay_fixture("get_counts", "unknown_state_alpha")
    assert (await api.get_counts({"state_alpha": "XX"})).payload.count == 0
    assert sent_query(route)["state_alpha"] == "XX"


def test_a_packaged_value_in_lower_case_passes_and_is_sent_as_given(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Quick Stats folds case, recorded on 2026-10-28: ``state_alpha=va`` with the filters
    of ``EXAMPLE_FILTERS`` counts 22,347, where ``VA`` counted 22,345 on 2026-10-22, so
    the packaged-list check accepts ``va`` and sends it unchanged."""
    route = replay_fixture("get_counts", "corn_VA_since_2012_lowercase")
    filters = {**EXAMPLE_FILTERS, "state_alpha": "va"}
    result = tasks.count_data(filters)
    assert (result.data, result.meta.total) == (22347, 22347)
    assert result.meta.request == filters
    assert sent_query(route)["state_alpha"] == "va"


WHY_REFUSED = (
    "Quick Stats ignores case but counts no records for a value it does not know, the answer a "
    "query without data gets, so the package refuses it."
)
"""Why a value is refused, the sentence that ends its refusal (conventions §5)."""


@pytest.mark.parametrize("task", [tasks.count_data, tasks.get_data])
def test_a_value_that_quick_stats_list_lacks_too_is_refused_once_it_was_read(
    respx_mock: respx.MockRouter, task: Callable[..., object]
) -> None:
    """Quick Stats counts no records for a value it does not know, the answer a query
    without data gets, so the package refuses it with core's ``UnknownCode`` once Quick Stats'
    own list lacks it too (§5; sdk-core ADR-0074, decision 2): the refusal names the day that
    list was read, says what was sent and, no value being close, points at the task that lists
    them. It says nothing of a packaged list out of date."""
    lists = serve_lists(respx_mock)
    before = datetime.now(UTC)
    with pytest.raises(UnknownCode) as info:
        task({"commodity_desc": "CORN", "state_alpha": "XX"})
    assert_time_between(cast(datetime, info.value.fetched), before, datetime.now(UTC))
    assert str(info.value) == (
        "'XX' is not a state_alpha in the state_alpha list as upstream serves it (read "
        f"{info.value.fetched:%Y-%m-%d}). The list was read and nothing else was sent. "
        "list_param_values('state_alpha') lists the known values (over MCP, the tool "
        f"usda_nass_list_param_values). {WHY_REFUSED}"
    )
    assert (info.value.param, info.value.value, info.value.list_name) == (
        "state_alpha", "XX", "state_alpha",
    )  # fmt: skip
    assert info.value.closest == ()  # no two-letter code is close enough to "XX"
    assert isinstance(info.value, InvalidRequestError)
    assert status_for(info.value) == 422
    assert lists_read(lists) == ["state_alpha"]
    assert len(respx_mock.calls) == 1, "the list's request and no other"


@pytest.mark.parametrize(
    ("param", "value", "known"),
    [
        ("state_alpha", "vaa", "VA"),
        ("sector_desc", "crop", "CROPS"),
        ("freq_desc", "WEEK", "WEEKLY"),
    ],
)
def test_unknown_packaged_value_names_the_closest_known_ones(
    respx_mock: respx.MockRouter, param: str, value: str, known: str
) -> None:
    """The hint names the closest known values in their canonical spelling, upper case
    as upstream writes them, whatever the case given, each once, as core words it from
    ``closest`` (https://github.com/xippios/sdk-core/issues/111)."""
    lists = serve_lists(respx_mock)
    with pytest.raises(UnknownCode) as info:
        tasks.get_data({"commodity_desc": "CORN", param: value})
    assert info.value.closest[0][0] == known
    named = ", ".join(str(code) for code, _ in info.value.closest)
    assert f"Did you mean {named}?" in str(info.value)
    assert "list_param_values" not in str(info.value)
    assert f"the {param} list as upstream serves it (read " in str(info.value)
    assert lists_read(lists) == [param]
    assert len(respx_mock.calls) == 1, "the list's request and no other"


@pytest.mark.parametrize("task", [tasks.count_data, tasks.get_data])
def test_an_integer_for_a_packaged_list_of_text_is_refused_before_any_call(
    respx_mock: respx.MockRouter, task: Callable[..., object]
) -> None:
    """Every packaged list holds text, so core's check refuses an integer for one with
    ``InvalidRequestError``, naming the text to pass, where the package's own check
    refused it as an unknown value (https://github.com/xippios/sdk-core/issues/313)."""
    with pytest.raises(InvalidRequestError) as info:
        task({"commodity_desc": "CORN", "state_alpha": 51})
    assert not isinstance(info.value, UnknownCode)
    assert "state_alpha" in str(info.value)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


def test_each_packaged_list_is_declared_once_with_cores_check() -> None:
    """``params.codes`` declares a packaged list once per process, its values compared
    without regard to case, as Quick Stats compares them."""
    from xippios.usda.nass import params

    declared = params.codes("state_alpha")
    assert isinstance(declared, PackagedCodes)
    assert declared is params.codes("state_alpha")
    assert declared.check("state_alpha", "va") == "va"


def test_every_packaged_parameter_is_checked(respx_mock: respx.MockRouter) -> None:
    """Each of the ten is looked up in its own list of Quick Stats', by one request."""
    lists = serve_lists(respx_mock)
    for param in PACKAGED_PARAMS:
        with pytest.raises(UnknownCode) as info:
            tasks.count_data({param: "NOT A VALUE"})
        assert (info.value.param, info.value.list_name) == (param, param)
    assert lists_read(lists) == list(PACKAGED_PARAMS)
    assert len(respx_mock.calls) == 10


@pytest.mark.parametrize("value", ["SALES TO INSTITUTIONS", "SALES TO INTERMEDIATE MARKETS"])
def test_a_domain_that_the_list_of_0_5_0_lacked_is_listed_and_sent(
    replay_fixture: Callable[[str, str], respx.Route], value: str
) -> None:
    """Quick Stats serves two values of ``domain_desc`` that the packaged list of 0.5.0
    lacked, so that version refused each with ``UnknownCode`` before a request
    (https://github.com/xippios/sdk-usda-nass/issues/140). The packaged list holds them now, so
    the count is the one request."""
    assert value in tasks.list_param_values("domain_desc").data
    # get_counts/no_match, a count of 0 recorded for year=1800, answers the query: the test
    # asserts only what was sent (conventions §10, kind 3).
    route = replay_fixture("get_counts", "no_match")
    tasks.count_data({"domain_desc": value})
    assert route.call_count == 1
    assert sent_query(route)["domain_desc"] == value


def test_operator_keys_of_packaged_parameters_are_sent_as_given(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    # get_counts/no_match, a count of 0 recorded for year=1800, answers the operator
    # keys: the test asserts only what was sent and the empty count
    # (conventions §10, kind 3).
    route = replay_fixture("get_counts", "no_match")
    result = tasks.count_data({"state_alpha__LIKE": "X", "sector_desc__NE": "NOT A SECTOR"})
    assert route.called
    # (0, 0) is the no_match fixture's count, recorded for year=1800, not for this query.
    assert (result.data, result.meta.total) == (0, 0)
    sent = sent_query(route)
    assert (sent["state_alpha__LIKE"], sent["sector_desc__NE"]) == ("X", "NOT A SECTOR")


# --- commodity_desc, the tenth packaged list ---
# https://github.com/xippios/sdk-usda-nass/issues/49


@pytest.mark.anyio
@pytest.mark.parametrize("task", ["count_data", "get_data"])
async def test_a_misspelled_commodity_is_refused_with_the_commodity_named_and_not_counted(
    respx_mock: respx.MockRouter, task: str
) -> None:
    """``commodity_desc`` is checked as the nine other packaged parameters are, so ``CORNN``
    is refused with core's ``UnknownCode``, ``CORN`` the closest value, and Quick Stats
    counts no records for a value it does not know (``docs/upstream/OBSERVED.md``, "An unknown
    value counts 0"). A Python caller gets the error, an agent its text and an HTTP caller
    status 422 with it. The first of the three reads the list, which the process keeps a day,
    so the two after it send nothing and say so. The filters are inputs of the test, not
    answers from Quick Stats."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    lists = serve_lists(respx_mock)
    arguments = {"filters": {"commodity_desc": "CORNN", "state_alpha": "IA"}}
    with pytest.raises(UnknownCode) as info:
        getattr(tasks, task)(**arguments)
    refusal = str(info.value)
    read = "The list was read and nothing else was sent."
    assert refusal.startswith(
        "'CORNN' is not a commodity_desc in the commodity_desc list as upstream serves it (read "
        f"{info.value.fetched:%Y-%m-%d}). {read} Did you mean CORN"
    )
    assert refusal.endswith(WHY_REFUSED)
    assert (info.value.param, info.value.value, info.value.list_name) == (
        "commodity_desc", "CORNN", "commodity_desc",
    )  # fmt: skip
    assert info.value.closest[0][0] == "CORN"
    kept = refusal.replace(read, "Nothing was sent.")
    text = await mcp_call_text(server, f"usda_nass_{task}", arguments)
    assert text == f"error: UnknownCode: {kept}"
    app = FastAPI()
    app.include_router(router)
    refused = TestClient(app).post(f"/usda-nass/{task}", json=arguments)
    assert refused.status_code == 422
    assert refused.json()["detail"] == kept
    assert lists_read(lists) == ["commodity_desc"]
    assert len(respx_mock.calls) == 1, "the list's request and no other"


def test_a_commodity_with_an_operator_is_sent_unchecked(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """A key with an operator is checked as a key only, so a value under
    ``commodity_desc__LIKE`` that no list holds is sent as given and looked up in none."""
    # get_counts/no_match, a count of 0 recorded for year=1800, answers the query: the test
    # asserts only what was sent (conventions §10, kind 3).
    route = replay_fixture("get_counts", "no_match")
    tasks.count_data({"commodity_desc__LIKE": "CORNN"})
    assert route.call_count == 1
    assert sent_query(route)["commodity_desc__LIKE"] == "CORNN"


@pytest.mark.anyio
async def test_the_text_of_filters_names_the_key_whose_value_no_list_is_read_for() -> None:
    """An agent reads in the text of ``filters`` that ``commodity_desc`` is checked and that
    its value under an operator is not, and a reader of the README the same. Each says what
    holds and no more: the value of a packaged parameter given with an operator is not checked
    against its list, while its key still is, and ``year__GE`` takes a whole year, as
    ``validate_filters`` says (https://github.com/xippios/sdk-usda-nass/pull/121, finding 1)."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    texts = {
        name: " ".join(tools[name].input_schema["properties"]["filters"]["description"].split())
        for name in ("usda_nass_count_data", "usda_nass_get_data")
    }
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    texts["README.md"] = " ".join(readme.split())
    for name, text in texts.items():
        assert "commodity_desc``" in text or "`commodity_desc`" in text, name
        assert "commodity_desc__LIKE" in text, name
        assert "given with an operator" in text, name
        assert "is not checked against its list" in text, name
        assert "sent unchecked" not in text, name
        assert "checked as a key only" not in text, name


SMALL_FILTERS: dict[str, str | int] = {
    "commodity_desc": "CORN",
    "year": 2012,
    "state_alpha": "VA",
    "statisticcat_desc": "AREA PLANTED",
    "agg_level_desc": "STATE",
}


def test_get_data_parses_every_column(replay_fixture: Callable[[str, str], respx.Route]) -> None:
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_VA_since_2012")
    fetched = replay_fixture("api_get", "corn_VA_2012_area_planted")
    result = tasks.get_data(SMALL_FILTERS)
    assert fetched.called
    assert result.meta.endpoint == "api_GET"
    assert result.meta.request == SMALL_FILTERS
    assert len(result.data) == 2
    # The count count_data reported, as recorded for EXAMPLE_FILTERS: upstream's statement,
    # never len(data) (conventions §4, sdk-core ADR-0034).
    assert result.meta.total == 22345
    record = result.data[0]
    assert record.commodity_desc == "CORN"
    assert record.year == 2012
    assert record.value == "510,000"
    assert record.value_number == Decimal("510000")
    assert record.cv_percent == ""
    assert record.week_ending is None
    assert record.load_time == datetime(2015, 6, 3, 15, 8, 31)
    assert record.short_desc == "CORN - ACRES PLANTED"
    assert sent_query(fetched)["format"] == "JSON"
    assert result.meta.notes == []  # an answer with records says nothing of a year without


def test_get_data_refuses_before_fetching_when_over_the_limit(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    # get_counts/unknown_column, the whole database's count, answers the corn query,
    # over the limit alike (conventions §10, kind 3).
    replay_fixture("get_counts", "unknown_column")
    fetched = replay_fixture("api_get", "exceeds_limit")
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data({"commodity_desc": "CORN"})
    assert info.value.count == 57873464
    assert "57,873,464" in str(info.value)
    assert "narrow" in str(info.value).lower()
    assert not fetched.called


def test_get_data_returns_empty_without_fetching_when_nothing_matches(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    result = tasks.get_data({"commodity_desc": "CORN", "year": 1800, "state_alpha": "VA"})
    assert result.data == []
    assert result.meta.total == 0
    # One year without records says so in its note, since a year Quick Stats has not
    # published counts 0 too and it names no release
    # (https://github.com/xippios/sdk-usda-esr/issues/88).
    assert result.meta.notes == [one_year_note(1800)]
    assert not fetched.called


def test_get_data_without_a_year_answers_no_records_without_a_note(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """A query that names no one ``year`` and counts 0 answers the empty list alone: the
    note speaks of one year. ``get_counts/no_match`` answers the query, a count of 0 that
    upstream gives alike to every query without records (conventions §10, kind 3)."""
    replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    result = tasks.get_data({"commodity_desc": "CORN", "year__GE": 2030})
    assert (result.data, result.meta.total, result.meta.notes) == ([], 0, [])
    assert not fetched.called


@pytest.mark.anyio
async def test_api_get_maps_upstream_errors(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    replay_fixture("api_get", "exceeds_limit")
    with pytest.raises(QueryTooLarge) as info:
        await api.api_get({"commodity_desc": "CORN"})
    assert info.value.count is None
    # Core words the refusal and names the request upstream refused (conventions §5).
    assert info.value.request == "GET /api/api_GET/"
    assert str(info.value).startswith(
        "upstream refused GET /api/api_GET/ as too large; it serves at most 50,000 records "
        "per call."
    )


@pytest.mark.anyio
async def test_api_get_maps_no_match_to_not_found(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    # api_get/no_match answers the query without its state, an answer that upstream
    # gives alike to every query that matches nothing (conventions §10, kind 3).
    replay_fixture("api_get", "no_match")
    with pytest.raises(NotFoundError) as info:
        await api.api_get({"commodity_desc": "CORN", "year": 1800})
    # classify names the request by core's request_description, never its host or query
    # (conventions §5; https://github.com/xippios/sdk-usda-nass/issues/83).
    assert str(info.value) == NO_MATCH


@pytest.mark.anyio
async def test_the_wrappers_return_cores_answer_with_its_time(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``api_get`` and ``get_counts`` read through ``get_answer`` and return core's
    ``Answer``, the parsed payload with the time it arrived (sdk-core ADR-0037;
    https://github.com/xippios/sdk-core/issues/479)."""
    replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    before = datetime.now(UTC)
    counted = await api.get_counts(EXAMPLE_FILTERS)
    fetched = await api.api_get(SMALL_FILTERS)
    after = datetime.now(UTC)
    assert isinstance(counted, Answer)
    assert isinstance(counted.payload, GetCountsResponse)
    assert counted.payload.count == 22345
    assert isinstance(fetched, Answer)
    assert isinstance(fetched.payload, ApiGetResponse)
    assert len(fetched.payload.data) == 2
    for answer in (counted, fetched):
        assert_time_between(answer.retrieved_at, before, after)
    assert counted.retrieved_at <= fetched.retrieved_at


def test_a_task_is_retrieved_at_the_oldest_of_its_answers(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``get_data`` reads a count and then the data, and its ``meta.retrieved_at`` is the
    count's time, the older, as conventions §4 has a task date what it assembles; a count
    alone is retrieved at its own answer's time."""
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    before = datetime.now(UTC)
    counted = tasks.count_data(EXAMPLE_FILTERS)
    between = datetime.now(UTC)
    result = tasks.get_data(SMALL_FILTERS)
    after = datetime.now(UTC)
    assert_time_between(counted.meta.retrieved_at, before, between)
    assert_time_between(result.meta.retrieved_at, between, after)


def test_value_number_handles_suppression_codes() -> None:
    """``EXAMPLE_RECORD`` with a suppression code is an input of the test, not an answer
    from Quick Stats."""
    record = QuickStatsRecord.model_validate(
        {**EXAMPLE_RECORD, "Value": "(D)"},
    )
    assert record.value == "(D)"
    assert record.value_number is None


@pytest.mark.parametrize(
    ("printed", "number"),
    [("(L)", None), ("(H)", None), ("", None), ("1.9", Decimal("1.9"))],
)
def test_cv_percent_keeps_its_text_beside_its_number(printed: str, number: Decimal | None) -> None:
    """``EXAMPLE_RECORD`` with each ``CV (%)`` is an input of the test, not an answer from
    Quick Stats. Quick Stats prints a coefficient of variation or a code such as ``(L)`` in
    the column, so ``cv_percent`` keeps the text as printed and ``cv_percent_number`` stands
    beside it, the number or ``None``, as ``value_number`` beside ``value`` (conventions §3;
    sdk-core ADR-0060, decision 8; https://github.com/xippios/sdk-usda-nass/issues/36)."""
    record = QuickStatsRecord.model_validate({**EXAMPLE_RECORD, "CV (%)": printed})
    assert record.cv_percent == printed
    assert record.cv_percent_number == number
    dumped = record.model_dump(mode="json")
    assert (dumped["cv_percent"], dumped["cv_percent_number"]) == (
        printed,
        None if number is None else float(number),
    )


CODE_LABELS = {
    "state_alpha": "state_name",
    "state_ansi": "state_name",
    "state_fips_code": "state_name",
    "asd_code": "asd_desc",
    "county_ansi": "county_name",
    "county_code": "county_name",
    "watershed_code": "watershed_desc",
    "country_code": "country_name",
}
"""Each code field of the record and the field beside it in which Quick Stats sends its
name, as ``docs/upstream/param_define.md`` defines them."""


def test_each_code_field_declares_the_label_beside_it() -> None:
    """A record's code field names its codes by ``NamedBy``, here the field of the same
    record in which Quick Stats sends the name, since the ten packaged lists hold values
    that are their own names (conventions §4; sdk-core ADR-0067, decision 6). A code that
    no field names, ``congr_district_code``, ``begin_code`` and ``end_code``, and the ZIP
    code carry none."""
    from xippios.core import NamedBy

    marked = {
        field: [mark.by for mark in info.metadata if isinstance(mark, NamedBy)]
        for field, info in QuickStatsRecord.model_fields.items()
    }
    assert {field: by for field, by in marked.items() if by} == {
        field: [label] for field, label in CODE_LABELS.items()
    }


def test_a_replayed_record_names_its_codes_beside_them(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """The recorded Virginia answer carries each code beside its name, so ``meta.names``
    takes nothing for them, and ``cv_percent`` keeps the empty text that Quick Stats sent,
    with ``cv_percent_number`` ``None`` beside it."""
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    result = tasks.get_data(SMALL_FILTERS)
    record = result.data[0]
    assert (record.state_alpha, record.state_ansi, record.state_name) == ("VA", "51", "VIRGINIA")
    assert (record.cv_percent, record.cv_percent_number) == ("", None)
    assert result.meta.names == {}


EXAMPLE_RECORD = {
    "CV (%)": "", "Value": "1,234.5", "agg_level_desc": "STATE", "asd_code": "",
    "asd_desc": "", "begin_code": "00", "class_desc": "ALL CLASSES",
    "commodity_desc": "CORN", "congr_district_code": "", "country_code": "9000",
    "country_name": "UNITED STATES", "county_ansi": "", "county_code": "",
    "county_name": "", "domain_desc": "TOTAL", "domaincat_desc": "NOT SPECIFIED",
    "end_code": "00", "freq_desc": "ANNUAL", "group_desc": "FIELD CROPS",
    "load_time": "2015-06-03 15:08:31.000", "location_desc": "VIRGINIA",
    "prodn_practice_desc": "ALL PRODUCTION PRACTICES", "reference_period_desc": "YEAR",
    "region_desc": "", "sector_desc": "CROPS", "short_desc": "CORN - ACRES PLANTED",
    "source_desc": "SURVEY", "state_alpha": "VA", "state_ansi": "51",
    "state_fips_code": "51", "state_name": "VIRGINIA", "statisticcat_desc": "AREA PLANTED",
    "unit_desc": "ACRES", "util_practice_desc": "ALL UTILIZATION PRACTICES",
    "watershed_code": "00000000", "watershed_desc": "", "week_ending": "", "year": "2012",
    "zip_5": "",
}  # fmt: skip


@pytest.mark.anyio
async def test_get_param_values_replays_the_documented_example(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Layer 1 is unaffected by packaging: the wrapper asks upstream, through the cache,
    and returns core's ``Answer`` of the values (https://github.com/xippios/sdk-core/issues/123)."""
    route = replay_fixture("get_param_values", "sector_desc")
    before = datetime.now(UTC)
    answer = await api.get_param_values("sector_desc")
    after = datetime.now(UTC)
    assert isinstance(answer, Answer)
    assert answer.payload == [
        "ANIMALS & PRODUCTS", "CROPS", "DEMOGRAPHICS", "ECONOMICS", "ENVIRONMENTAL",
    ]  # fmt: skip
    assert sent_query(route)["param"] == "sector_desc"
    assert_time_between(answer.retrieved_at, before, after)
    assert not hasattr(api, "ParamValues"), "core's Answer replaces the package's own pair"


TEXAS: dict[str, str | int] = {"state_alpha": "TX"}
"""The filters of ``get_param_values/county_name_TX``, beside ``param`` ``county_name``: the
list fetched live that the tests of one read, since ``commodity_desc`` is packaged."""


def test_list_param_values_goes_live_for_an_unpackaged_parameter(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """``county_name``, a column without a packaged list, is asked of Quick Stats without
    filters too, and the answer carries the time it arrived."""
    assert "county_name" not in PACKAGED_PARAMS
    # get_param_values/county_name_TX, recorded with state_alpha=TX beside param, answers
    # the lookup without filters: the test asserts only what was sent and the envelope,
    # not what Quick Stats lists for it (conventions §10, kind 3).
    route = replay_fixture("get_param_values", "county_name_TX")
    before = datetime.now(UTC)
    result = tasks.list_param_values("county_name")
    after = datetime.now(UTC)
    assert route.call_count == 1
    assert sent_query(route) == {"param": "county_name", "key": REDACTED}
    assert result.meta.endpoint == "get_param_values"
    assert result.meta.request == {"param": "county_name"}
    assert_time_between(result.meta.retrieved_at, before, after)


def stored_at(param: str, filters: dict[str, str | int] | None = None) -> datetime:
    """When the client's cache stored the ``get_param_values`` answer for ``param``."""
    assert config.cache is not None
    url = httpx.URL(f"{BASE_URL}/get_param_values/", params={"param": param, **(filters or {})})
    entry = config.cache.get(cache_key("GET", url))
    assert entry is not None
    return datetime.fromtimestamp(entry.stored_at, UTC)


def test_a_list_fetched_live_is_cached_and_carries_its_stored_time(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """A second lookup sends nothing and carries the time the cache stored the first
    answer, not a clock reading of its own (sdk-core ADR-0037, decision 5; conventions §4).

    The plugin empties every ``MemoryCache`` around each test (sdk-core ADR-0035), so the
    hit is proved inside this one. The first call, a miss, carries the time its answer
    arrived, the one reading of the clock that the cache stores with it, so the miss and
    the hit report one time (https://github.com/xippios/sdk-core/issues/79).
    """
    assert isinstance(config.cache, MemoryCache)
    assert config.cache.lifetimes == LIFETIMES
    route = replay_fixture("get_param_values", "county_name_TX")
    before = datetime.now(UTC)
    first = tasks.list_param_values("county_name", filters=TEXAS)
    after = datetime.now(UTC)
    second = tasks.list_param_values("county_name", filters=TEXAS)
    assert route.call_count == 1
    assert second.data == first.data
    assert len(second.data) == 256
    stored = stored_at("county_name", TEXAS)
    assert second.meta.retrieved_at == stored == first.meta.retrieved_at
    assert_time_between(stored, before, after)
    assert second.meta == first.meta
    assert second.meta.published_at is None


def test_a_live_list_that_does_not_parse_is_not_cached(
    respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """NOT RECORDED: the recorded ``county_name_TX`` answer, changed in memory so that
    the parameter's list is a text, a form upstream was not seen to send (conventions
    §10, kind 4). The lookup raises ``ValidationError`` and the cache keeps nothing, so the
    next lookup asks upstream again rather than answering the failure for a day: core's
    cache stores an answer only once ``get_answer`` parsed it
    (https://github.com/xippios/sdk-core/issues/122)."""
    recorded = load_fixture(fixtures_dir / "get_param_values" / "county_name_TX.json")
    body = json.loads(recorded.response.body)
    body["county_name"] = "HARRIS"
    route = respx_mock.get(f"{BASE_URL}/get_param_values/").mock(
        return_value=httpx.Response(recorded.response.status, json=body)
    )
    for _ in range(2):
        with pytest.raises(ValidationError, match="get_param_values"):
            tasks.list_param_values("county_name", filters=TEXAS)
    assert route.call_count == 2
    assert isinstance(config.cache, MemoryCache)
    assert len(config.cache) == 0


LIFETIMES = {
    "/api/get_param_values/": 24 * 60 * 60,
    "/api/get_counts/": 300,
    "/api/api_GET/": 300,
}
"""The client's cache: a list for a day, a count and the data for 300 seconds, by path
prefix (conventions §6; sdk-core ADR-0061, decision 11), by the maintainer's decision of
2026-11-26."""


def stored_count_at(filters: dict[str, str | int]) -> datetime:
    """When the client's cache stored the ``get_counts`` answer for ``filters``."""
    assert config.cache is not None
    url = httpx.URL(f"{BASE_URL}/get_counts/", params=filters)
    entry = config.cache.get(cache_key("GET", url))
    assert entry is not None
    return datetime.fromtimestamp(entry.stored_at, UTC)


def test_the_client_keeps_the_lists_a_day_and_counts_and_data_300_seconds() -> None:
    """Quick Stats serves public data to a read-only client, so its answers go through
    core's response cache: the lists for a day, the counts and the data for 300 seconds.
    A body over ``cache_max_bytes``, 8 MiB, passes unstored, and a year of data can run past
    it, which is why ``get_data`` takes no paged cap (sdk-core ADR-0061, decision 9)."""
    assert isinstance(config.cache, MemoryCache)
    assert config.cache.lifetimes == LIFETIMES
    assert config.cache_max_bytes == 8 * 1024 * 1024
    assert "get_data" not in tasks.MCP_CAPS or not tasks.MCP_CAPS["get_data"].paged


def test_a_repeated_count_within_its_lifetime_sends_nothing(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """The second count is the cache's answer and carries the time the first was stored
    (sdk-core ADR-0037, decision 5)."""
    route = replay_fixture("get_counts", "corn_VA_since_2012")
    before = datetime.now(UTC)
    first = tasks.count_data(EXAMPLE_FILTERS)
    after = datetime.now(UTC)
    second = tasks.count_data(EXAMPLE_FILTERS)
    assert route.call_count == 1
    assert (first.data, second.data) == (22345, 22345)
    stored = stored_count_at(EXAMPLE_FILTERS)
    assert second.meta.retrieved_at == stored == first.meta.retrieved_at
    assert_time_between(stored, before, after)


def test_a_repeated_query_within_its_lifetime_sends_nothing(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """A count that ``count_data`` sent answers the count of ``get_data`` with the same
    filters, and a second ``get_data`` sends neither its count nor its data."""
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    counted = replay_fixture("get_counts", "corn_VA_since_2012")
    fetched = replay_fixture("api_get", "corn_VA_2012_area_planted")
    tasks.count_data(SMALL_FILTERS)
    first = tasks.get_data(SMALL_FILTERS)
    second = tasks.get_data(SMALL_FILTERS)
    assert (counted.call_count, fetched.call_count) == (1, 1)
    assert second.data == first.data
    assert len(second.data) == 2
    assert second.meta == first.meta
    assert isinstance(config.cache, MemoryCache)
    assert len(config.cache) == 2


def test_a_repeated_split_within_its_lifetime_sends_nothing(
    replay_fixture: ReplayFixture,
) -> None:
    """Every yearly count and every year's data of a split is kept, so the same split
    again is answered whole from the cache."""
    routes = mount_real_split(replay_fixture)
    first = tasks.get_data(PRICES_FILTERS, split_by_year=True)
    second = tasks.get_data(PRICES_FILTERS, split_by_year=True)
    assert [route.call_count for route in routes.values()] == [1, 1, 1, 1]
    assert second.data == first.data
    assert len(second.data) == 26


@pytest.mark.anyio
async def test_list_param_values_over_mcp_is_whole_past_the_default_cap(
    respx_mock: respx.MockRouter,
) -> None:
    """``statisticcat_desc``, past the default cap of 200 rows, answered from the package
    with no upstream call: the tool's own cap, ``tasks.MCP_CAPS`` (sdk-core ADR-0038), lets
    every one through, so no note is added."""
    payload = await mcp_call(server, "usda_nass_list_param_values", {"param": "statisticcat_desc"})
    assert not respx_mock.calls
    assert len(payload["data"]) == len(PackagedList.load(PACKAGE, "statisticcat_desc").records)
    assert len(payload["data"]) > 200
    assert "note" not in payload
    assert tasks.MCP_CAPS["list_param_values"].max_rows == 1000


@pytest.mark.anyio
async def test_list_param_values_over_mcp_is_whole_for_a_live_list(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """A list fetched live, the counties of Texas, past the default cap too, is whole."""
    route = replay_fixture("get_param_values", "county_name_TX")
    arguments = {"param": "county_name", "filters": TEXAS}
    payload = await mcp_call(server, "usda_nass_list_param_values", arguments)
    assert route.called
    assert len(payload["data"]) == 256
    assert "HARRIS" in payload["data"]
    assert "note" not in payload


@pytest.mark.anyio
async def test_list_param_values_over_mcp_continues_by_offset_without_a_request(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """The list tool's cap is paged: it takes core's ``offset``, the values already shown,
    and its task runs again, answered from the package or the client's cache, so a
    continuation sends upstream nothing (https://github.com/xippios/sdk-usda-nass/issues/55;
    sdk-core ADR-0047). ``get_data`` takes no ``offset``, since its continuation would send
    its count and its data again."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    assert set(tools["usda_nass_list_param_values"].input_schema["properties"]) == {
        "param",
        "filters",
        "offset",
    }
    assert "offset" not in tools["usda_nass_get_data"].input_schema["properties"]
    assert tasks.MCP_CAPS["list_param_values"].paged
    route = replay_fixture("get_param_values", "county_name_TX")
    arguments: dict[str, object] = {"param": "county_name", "filters": TEXAS}
    whole = await mcp_call(server, "usda_nass_list_param_values", arguments)
    rest = await mcp_call(server, "usda_nass_list_param_values", {**arguments, "offset": 200})
    assert rest["data"] == whole["data"][200:]
    assert route.call_count == 1, "the continuation is answered from the cache"
    domains = [
        record["domain_desc"] for record in PackagedList.load(PACKAGE, "domain_desc").records
    ]
    packaged = await mcp_call(
        server, "usda_nass_list_param_values", {"param": "domain_desc", "offset": 600}
    )
    assert packaged["data"] == domains[600:]
    assert route.call_count == 1


@pytest.mark.anyio
async def test_a_cut_list_answer_names_its_offset_and_the_calls_after_it_return_the_rest(
    replay_fixture: Callable[[str, str], respx.Route], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recorded counties of Texas, 256 values, through the package's paged cap with its
    rows lowered to 100 for this test alone, since no recorded list passes the cap's 1,000:
    the first call returns 100 values and a note that names the ``offset`` to continue with,
    and the calls that follow return the rest, the client's cache answering them
    (https://github.com/xippios/sdk-usda-nass/issues/55)."""
    from xippios.core import ResultCap
    from xippios.core.mcp import ToolSet, build_server

    own = tasks.MCP_CAPS["list_param_values"]
    lowered = ResultCap(max_rows=100, note=own.note, paged=own.paged)
    monkeypatch.setattr(tasks, "MCP_CAPS", {"list_param_values": lowered})
    hosted = build_server(ToolSet.from_tasks("usda-nass", tasks))
    route = replay_fixture("get_param_values", "county_name_TX")
    whole = tasks.list_param_values("county_name", filters=TEXAS).data
    assert len(whole) == 256
    pages = []
    for offset in (0, 100, 200):
        arguments: dict[str, object] = {"param": "county_name", "filters": TEXAS, "offset": offset}
        pages.append(await mcp_call(hosted, "usda_nass_list_param_values", arguments))
    assert [len(page["data"]) for page in pages] == [100, 100, 56]
    assert [value for page in pages for value in page["data"]] == whole
    assert "narrow the list with filters" in pages[0]["note"]
    assert "offset=100" in pages[0]["note"]
    assert "offset=200" in pages[1]["note"]
    assert "offset=" not in pages[2].get("note", "")
    assert route.call_count == 1


@pytest.mark.parametrize(
    ("param", "refusal"),
    [
        ("comodity_desc", UNKNOWN_COLUMN),
        (
            "not_a_column",
            f"'not_a_column' is not a Quick Stats column. Nothing was sent. {COLUMNS_LISTED}",
        ),
    ],
    ids=["near-a-column", "near-none"],
)
def test_list_param_values_of_a_name_the_column_table_lacks_is_refused_before_any_call(
    respx_mock: respx.MockRouter, param: str, refusal: str
) -> None:
    """A name that no column of the packaged table holds is refused before a request, in the
    words of the refusal of the same name as a filter's key. Quick Stats refused the three
    unknown names that were sent, ``not_a_column`` first, with HTTP 400, so the class stays that
    refusal's, ``InvalidRequestError``, and is no ``UnknownCode`` (conventions §5; sdk-core
    ADR-0041, decision 8; https://github.com/xippios/sdk-usda-nass/issues/47). No route is
    mounted, so a request would fail loudly."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.list_param_values(param)
    assert not isinstance(info.value, UnknownCode)
    assert str(info.value) == refusal
    with pytest.raises(InvalidRequestError) as as_a_key:
        tasks.count_data({param: "CORN"})
    assert str(as_a_key.value) == refusal
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_an_unknown_param_is_refused_over_mcp_and_http_before_any_call(
    respx_mock: respx.MockRouter,
) -> None:
    """The refusal reaches an agent and an HTTP caller with the column named, and nothing is
    sent: no route is mounted."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    text = await mcp_call_text(server, "usda_nass_list_param_values", {"param": "comodity_desc"})
    assert text == f"error: InvalidRequestError: {UNKNOWN_COLUMN}"
    app = FastAPI()
    app.include_router(router)
    refused = TestClient(app).post("/usda-nass/list_param_values", json={"param": "comodity_desc"})
    assert refused.status_code == 422
    assert refused.json()["title"] == "InvalidRequestError"
    assert refused.json()["detail"] == UNKNOWN_COLUMN
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_the_wrapper_maps_upstreams_refusal_of_a_name_the_column_table_lacks(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    """Characterisation at layer 1, which the task's check keeps a caller from reaching:
    Quick Stats answers ``get_param_values`` of ``not_a_column``, a name that no column of
    the packaged table holds, with HTTP 400 ``no value``: upstream's refusal of the call as
    given, an ``InvalidRequestError`` that names the parameter and the request (conventions
    §5; sdk-core ADR-0007, amendment 2026-11-18, point b;
    https://github.com/xippios/sdk-usda-nass/issues/99)."""
    assert "not_a_column" not in {column.column_label for column in columns()}
    replay_fixture("get_param_values", "unknown_param")
    with pytest.raises(InvalidRequestError) as info:
        await api.get_param_values("not_a_column")
    # The request by core's request_description (https://github.com/xippios/sdk-usda-nass/issues/83);
    # no column is close to the name, so the refusal points to the task that lists them.
    assert str(info.value) == (
        "'not_a_column' is not a Quick Stats column. GET /api/get_param_values/ answered "
        f'HTTP 400 with "no value". {COLUMNS_LISTED}'
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("param", "near"),
    [("COMMODITY_DESC", "commodity_desc, domaincat_desc, domain_desc"), ("value", "Value")],
    ids=["in-another-case", "as-the-page-prints-it"],
)
async def test_the_wrapper_maps_upstreams_refusal_of_a_columns_other_spelling(
    replay_fixture: Callable[[str, str], respx.Route], param: str, near: str
) -> None:
    """Characterisation at layer 1, as for ``not_a_column``: Quick Stats answers
    ``COMMODITY_DESC``, a column's name in another case, and ``value``, as its page of column
    definitions prints ``Value``, with HTTP 400 ``no value`` under the name as sent. Each is
    upstream's refusal of the call as given, an ``InvalidRequestError`` that names the column
    to send in its place (conventions §5; https://github.com/xippios/sdk-usda-nass/issues/123)."""
    route = replay_fixture("get_param_values", f"unknown_param_{param}")
    with pytest.raises(InvalidRequestError) as info:
        await api.get_param_values(param)
    assert sent_query(route) == {"param": param, "key": REDACTED}
    assert str(info.value) == (
        f"{param!r} is not a Quick Stats column; did you mean {near}? GET "
        f'/api/get_param_values/ answered HTTP 400 with "no value". {COLUMNS_LISTED}'
    )


def serve_no_value(respx_mock: respx.MockRouter, fixtures_dir: Path, name: str) -> respx.Route:
    """NOT RECORDED: the recorded ``unknown_param`` answer, its key changed in memory from
    ``not_a_column`` to ``name``, a form upstream was not seen to send for that name
    (conventions §10, kind 4)."""
    recorded = load_fixture(fixtures_dir / "get_param_values" / "unknown_param.json")
    body = json.loads(recorded.response.body)
    body = {name: body.pop("not_a_column")}
    return respx_mock.get(f"{BASE_URL}/get_param_values/").mock(
        return_value=httpx.Response(recorded.response.status, json=body)
    )


@pytest.mark.anyio
async def test_the_wrappers_refusal_of_a_name_near_a_column_names_the_closest_columns(
    respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """``comodity_desc``, a name that the packaged table lacks, answered with ``no value`` by
    ``serve_no_value``: the refusal names the closest columns that the caller can send in
    its place, as the task's refusal of the same name does before a request (conventions §5;
    https://github.com/xippios/sdk-usda-nass/pull/101)."""
    serve_no_value(respx_mock, fixtures_dir, "comodity_desc")
    with pytest.raises(InvalidRequestError) as info:
        await api.get_param_values("comodity_desc")
    assert str(info.value) == (
        "'comodity_desc' is not a Quick Stats column; did you mean commodity_desc, "
        'domaincat_desc, domain_desc? GET /api/get_param_values/ answered HTTP 400 with "no '
        f'value". {COLUMNS_LISTED}'
    )


def test_list_param_values_of_a_column_answered_with_no_value_is_not_found(
    respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """``class_desc``, a column of the packaged table, answered with ``no value`` by
    ``serve_no_value``. Such an answer would be a code that the packaged table holds and
    upstream's live answer lacks, a ``NotFoundError`` naming the column and the operation
    (conventions §5; https://github.com/xippios/sdk-usda-nass/issues/99)."""
    assert "class_desc" in {column.column_label for column in columns()}
    route = serve_no_value(respx_mock, fixtures_dir, "class_desc")
    with pytest.raises(NotFoundError) as info:
        tasks.list_param_values("class_desc")
    assert str(info.value) == (
        "Quick Stats lists no values of the column 'class_desc': GET /api/get_param_values/ "
        'answered HTTP 400 with "no value"'
    )
    assert sent_query(route)["param"] == "class_desc"


@pytest.mark.parametrize("param", PACKAGED_PARAMS)
def test_packaged_parameters_are_answered_without_a_network_call(
    param: str, respx_mock: respx.MockRouter
) -> None:
    """respx is active with no routes mounted, so any upstream call would fail loudly."""
    packaged = PackagedList.load(PACKAGE, param)
    result = tasks.list_param_values(param)
    assert result.data == [record[param] for record in packaged.records]
    assert result.data
    assert result.meta.endpoint == "get_param_values"
    assert result.meta.retrieved_at == fetched_as_written(param)
    assert result.meta.vintage is None
    assert result.meta.published_at is None
    assert result.meta.total is None
    assert result.meta.request == {"param": param}
    assert not respx_mock.calls


# --- list_columns: the columns that a filter can name, from the package ---

PARAM_DEFINE = "https://quickstats.nass.usda.gov/param_define"
"""The page that defines the columns, the ``endpoint`` of the list made from it."""


def test_list_columns_answers_the_39_columns_from_the_package(
    respx_mock: respx.MockRouter,
) -> None:
    """The 39 columns that a filter can name, each with its name, its dimension, its maximum
    length and its definition as the page ``param_define`` prints them, in its order, and
    beside them the name that a filter takes and the length as a number, answered from the
    package: no route is mounted, so a request would fail loudly. ``meta`` is core's of a
    packaged list, the page's URL for the operation that the list lacks and the snapshot's
    time (conventions §3 and §4; sdk-core ADR-0041, decision 1; sdk-core ADR-0060, decision
    7; https://github.com/xippios/sdk-usda-nass/issues/47,
    https://github.com/xippios/sdk-usda-nass/issues/124)."""
    result = tasks.list_columns()
    assert len(result.data) == 39
    named = {column.column_label: column for column in result.data}
    assert len(named) == 39
    commodity = named["commodity_desc"]
    assert commodity.column == "commodity_desc (Commodity)"
    assert commodity.dimension == 'The "WHAT" (or Commodity) dimension'
    assert (commodity.max_length, commodity.max_length_number) == ("80", 80)
    assert commodity.definition == (
        "The primary subject of interest (e.g., CORN, CATTLE, LABOR, TRACTORS, OPERATORS)."
    )
    first, last = result.data[0], result.data[-1]
    assert (first.column, last.column) == ("source_desc (Program)", "CV %")
    assert (first.column_label, last.column_label) == ("source_desc", "CV (%)")
    assert result.meta.source == "usda-nass"
    assert result.meta.endpoint == PARAM_DEFINE
    assert result.meta.retrieved_at == fetched_as_written("columns")
    assert (result.meta.vintage, result.meta.published_at, result.meta.total) == (None,) * 3
    assert result.meta.request == {}
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_list_columns_over_mcp_and_http_answers_the_39_columns(
    respx_mock: respx.MockRouter,
) -> None:
    """The tool and the route answer the 39 columns whole, under the tool's default cap and
    with no key, and send nothing: no route is mounted."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    rows = [column.model_dump(mode="json") for column in tasks.list_columns().data]
    over_mcp = await mcp_call(server, "usda_nass_list_columns", {})
    assert "note" not in over_mcp
    app = FastAPI()
    app.include_router(router)
    over_http = TestClient(app).get("/usda-nass/list_columns")
    assert over_http.status_code == 200, over_http.text
    for payload in (over_mcp, over_http.json()):
        assert payload["data"] == rows
        assert len(payload["data"]) == 39
        (commodity,) = [row for row in payload["data"] if row["column_label"] == "commodity_desc"]
        assert commodity["column"] == "commodity_desc (Commodity)"
        assert commodity["dimension"] == 'The "WHAT" (or Commodity) dimension'
        assert (commodity["max_length"], commodity["max_length_number"]) == ("80", 80)
        assert payload["meta"]["endpoint"] == PARAM_DEFINE
    assert not respx_mock.calls


def test_the_column_table_is_a_packaged_list_beside_the_parameter_lists() -> None:
    """``PACKAGED_LISTS`` names every list that the package ships, the column table and the
    ten lists of a parameter's values, and the table is read with core's ``PackagedList``
    alone: the CSV reader that the package had carried for its one CSV file is gone
    (https://github.com/xippios/sdk-core/issues/473). The file holds the page's cells alone,
    and each record gives them back with core's ``dump_upstream``, which leaves out the
    readings beside them (conventions §3;
    https://github.com/xippios/sdk-usda-nass/issues/124)."""
    from xippios.usda.nass import params

    assert list(params.PACKAGED_LISTS) == ["columns", *PACKAGED_PARAMS]
    packaged = PackagedList.load(PACKAGE, "columns")
    assert [column.dump_upstream() for column in columns()] == packaged.records
    assert {tuple(record) for record in packaged.records} == {
        ("column", "dimension", "max_length", "definition")
    }
    assert not hasattr(params, "load_csv")
    assert not hasattr(params, "load_table")


@pytest.mark.anyio
async def test_the_instructions_give_the_order_of_the_calls() -> None:
    """The server's instructions name the four tools in the order in which an agent needs
    them: the columns, the values of one, the count and the data."""
    tools = {tool.name for tool in await server.list_tools()}
    named = re.findall(r"usda_nass_\w+", tasks.MCP_INSTRUCTIONS)
    assert named == [
        "usda_nass_list_columns",
        "usda_nass_list_param_values",
        "usda_nass_count_data",
        "usda_nass_get_data",
    ]
    assert set(named) == tools


@pytest.mark.anyio
async def test_no_tools_text_names_a_file_that_the_package_does_not_ship() -> None:
    """An agent of the installed package holds no file under ``docs/``, so the tools' texts
    send it to ``list_columns`` by its tool for a column's definition
    (https://github.com/xippios/sdk-usda-nass/issues/47)."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    for name, tool in tools.items():
        assert "docs/" not in f"{tool.description} {json.dumps(tool.input_schema)}", name
    assert "docs/" not in tasks.MCP_INSTRUCTIONS
    for name, argument in (
        ("usda_nass_count_data", "filters"),
        ("usda_nass_list_param_values", "param"),
    ):
        schema = tools[name].input_schema["properties"][argument]
        assert "usda_nass_list_columns" in schema["description"], name


@pytest.mark.parametrize("name", ["usda_nass_count_data", "usda_nass_get_data"])
@pytest.mark.anyio
async def test_the_text_of_filters_says_how_an_integer_for_a_packaged_list_is_refused(
    name: str,
) -> None:
    """The text of ``filters`` names both refusals of a value: ``UnknownCode`` for one that
    Quick Stats' own list lacks and ``InvalidRequestError`` for an integer, which
    ``test_an_integer_for_a_packaged_list_of_text_is_refused_before_any_call`` holds
    (https://github.com/xippios/sdk-usda-nass/issues/106)."""
    tools = {tool.name: tool for tool in await server.list_tools()}
    text = " ".join(tools[name].input_schema["properties"]["filters"]["description"].split())
    assert "``UnknownCode``" in text
    assert "an integer for one raises ``InvalidRequestError``" in text


def test_the_package_ships_the_ten_lists_and_the_column_table() -> None:
    """``reference/`` holds a file for each of the ten parameters that upstream lists by
    ``get_param_values``, ``commodity_desc`` the tenth
    (https://github.com/xippios/sdk-usda-nass/issues/49), ``columns.json`` and its README,
    and no list of the package's own
    (https://github.com/xippios/sdk-core/issues/474): the progress stages and condition
    categories, which it derived from one year of data, left in 0.4.0, and the packaged
    ``unit_desc`` holds their values, among them the four named here."""
    from importlib.resources import files

    from xippios.usda.nass import params

    shipped = sorted(entry.name for entry in files(PACKAGE).joinpath("reference").iterdir())
    assert PACKAGED_PARAMS == (
        "source_desc", "sector_desc", "group_desc", "commodity_desc", "agg_level_desc",
        "freq_desc", "state_alpha", "statisticcat_desc", "unit_desc", "domain_desc",
    )  # fmt: skip
    lists = [f"{param}.json" for param in PACKAGED_PARAMS]
    assert shipped == sorted(["README.md", "columns.json", *lists])
    assert not hasattr(params, "DERIVED_LISTS")
    units = set(tasks.list_param_values("unit_desc").data)
    assert {"PCT PLANTED", "PCT HARVESTED", "PCT EXCELLENT", "PCT VERY POOR"} <= units


def test_packaged_answers_hold_known_values(respx_mock: respx.MockRouter) -> None:
    assert "CROPS" in tasks.list_param_values("sector_desc").data
    assert "VA" in tasks.list_param_values("state_alpha").data
    assert "AREA PLANTED" in tasks.list_param_values("statisticcat_desc").data
    assert {"ACRES", "$ / BU"} <= set(tasks.list_param_values("unit_desc").data)
    assert "TOTAL" in tasks.list_param_values("domain_desc").data
    assert {"CORN", "CATTLE"} <= set(tasks.list_param_values("commodity_desc").data)
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("printed", "label", "max_length"),
    [
        ("commodity_desc (Commodity)", "commodity_desc", "80"),
        ("class_desc", "class_desc", "180"),
        ("reference_period_ desc (Period)", "reference_period_desc", "40"),
        ("value", "Value", "24"),
        ("CV %", "CV (%)", "7"),
    ],
    ids=["header-after-the-name", "name-alone", "stray-space", "value", "cv"],
)
def test_a_column_keeps_the_pages_text_with_its_readings_beside_it(
    printed: str, label: str, max_length: str
) -> None:
    """``column`` and ``max_length`` hold the cells as the page ``param_define`` prints them,
    and the readings stand beside them under the family's suffixes: ``column_label``, the
    name that a filter's key and ``param`` take, the search page's header in parentheses
    left out, the stray space of one name too, and the two data value columns as a record of
    ``api_GET`` names them (``docs/upstream/api.md``; ``docs/upstream/OBSERVED.md``, "A
    record's fields"), and ``max_length_number``, the length as a number (conventions §3;
    sdk-core ADR-0060, decision 7; https://github.com/xippios/sdk-usda-nass/issues/124)."""
    (column,) = [column for column in columns() if column.column == printed]
    assert (column.column_label, column.max_length) == (label, max_length)
    assert column.max_length_number == int(max_length)


@pytest.mark.parametrize(
    ("printed", "named"),
    [("commodity_desc (Commodity)", "commodity_desc"), ("CV %", "CV (%)")],
    ids=["header-after-the-name", "cv"],
)
def test_a_columns_printed_name_is_refused_with_the_name_a_filter_takes(
    respx_mock: respx.MockRouter, printed: str, named: str
) -> None:
    """The checks read ``column_label``, the name that Quick Stats takes, so the page's text
    of ``column`` is refused as ``param`` and as a filter's key before a request, the name
    to send in its place named first (https://github.com/xippios/sdk-usda-nass/issues/124).
    No route is mounted, so a request would fail loudly."""
    first = rf"did you mean {re.escape(named)}[,?]"
    with pytest.raises(InvalidRequestError, match=first):
        tasks.list_param_values(printed)
    with pytest.raises(InvalidRequestError, match=first):
        tasks.count_data({printed: "CORN"})
    assert not respx_mock.calls


def test_columns_cover_every_record_field() -> None:
    names = {column.column_label for column in columns()}
    assert names >= {
        "commodity_desc",
        "state_alpha",
        "year",
        "Value",
        "CV (%)",
        "reference_period_desc",
    }
    record_fields = {
        (str(field.validation_alias) if field.validation_alias else name)
        for name, field in QuickStatsRecord.model_fields.items()
    }
    assert record_fields <= names
    assert {column.dimension for column in columns()} == {
        'The "WHAT" (or Commodity) dimension',
        'The "WHERE" (or Location) dimension',
        'The "WHEN" (or Time) dimension',
        "The Data Value",
    }


def test_get_data_keeps_the_count_and_leaves_published_at_empty(
    replay_fixture: Callable[[str, str], respx.Route],
) -> None:
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    counted = replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    result = tasks.get_data(SMALL_FILTERS)
    assert counted.called
    assert result.meta.total == 22345
    assert result.meta.published_at is None


@pytest.mark.anyio
async def test_mcp_tool_call_end_to_end(
    replay_fixture: Callable[[str, str], respx.Route], respx_mock: respx.MockRouter
) -> None:
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    payload = await mcp_call(server, "usda_nass_get_data", {"filters": SMALL_FILTERS})
    assert len(payload["data"]) == 2
    first = payload["data"][0]
    assert (first["value"], first["value_number"], first["week_ending"]) == (
        "510,000",
        510000,
        None,
    )
    assert (first["cv_percent"], first["cv_percent_number"]) == ("", None)
    assert payload["meta"]["published_at"] is None
    with pytest.raises(AssertionError, match=r"InvalidRequestError.*comodity_desc"):
        await mcp_call(server, "usda_nass_count_data", {"filters": {"comodity_desc": "CORN"}})
    serve_lists(respx_mock)
    text = await mcp_call_text(server, "usda_nass_get_data", {"filters": {"state_alpha": "XX"}})
    assert text.startswith(
        "error: UnknownCode: 'XX' is not a state_alpha in the state_alpha list as upstream serves "
    )


def test_http_route_end_to_end(
    replay_fixture: Callable[[str, str], respx.Route], respx_mock: respx.MockRouter
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    # get_counts/corn_VA_since_2012, recorded for EXAMPLE_FILTERS, answers the count of
    # SMALL_FILTERS too, a count within the limit that upstream gives alike for the narrower
    # query (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_VA_since_2012")
    replay_fixture("api_get", "corn_VA_2012_area_planted")
    response = client.post("/usda-nass/get_data", json={"filters": SMALL_FILTERS})
    assert response.status_code == 200, response.text
    assert response.json()["data"][0]["value_number"] == 510000
    # A decimal without fractional digits is a JSON integer (https://github.com/xippios/sdk-core/issues/478).
    assert '"value_number":510000' in response.text
    assert '"value_number":510000.0' not in response.text
    listed = client.post("/usda-nass/list_param_values", json={"param": "sector_desc"})
    assert listed.status_code == 200, listed.text
    assert "CROPS" in listed.json()["data"]
    rejected = client.post("/usda-nass/count_data", json={"filters": {"comodity_desc": "CORN"}})
    assert rejected.status_code == 422
    assert rejected.json()["title"] == "InvalidRequestError"
    serve_lists(respx_mock)
    unknown = client.post("/usda-nass/count_data", json={"filters": {"state_alpha": "XX"}})
    assert unknown.status_code == 422
    assert unknown.json()["title"] == "UnknownCode"
    assert "state_alpha list as upstream serves it" in unknown.json()["detail"]


def test_the_package_contract_for_a_host() -> None:
    """``mcp.build()`` carries what ``tasks.py`` declares for the server: the caps, the
    instructions and the ``--split-years`` hooks, which core's tool set reads from the
    module (conventions §8; sdk-core ADR-0063, decision 7). Core's family check holds the
    rest of the contract, the tasks served and ``ENV_VARS`` among it (decision 8)."""
    from xippios.usda.nass import mcp as entry

    tools = entry.build()
    assert dict(tools.caps) == dict(tasks.MCP_CAPS)
    assert tools.instructions == tasks.MCP_INSTRUCTIONS
    assert not hasattr(entry, "INSTRUCTIONS")
    assert tools.read_only
    assert not tools.loopback_only
    assert tools.option_defaults().split_years == MCP_SPLIT_YEARS


@pytest.mark.anyio
async def test_the_package_serves_its_four_tasks_and_no_slice_of_them() -> None:
    """The package wraps the three operations of Quick Stats and lists its columns
    (https://github.com/xippios/sdk-usda-nass/issues/47), and it adds no task that fixes
    filters for the caller (https://github.com/xippios/sdk-core/issues/474): the slices
    over ``api_GET`` left in 0.4.0 with their projections and value sets, and the query of
    each is one ``get_data`` call with the same filters. The package, its MCP server and
    its router serve the same four tasks, and ``models`` holds the records of the three
    operations and the column, and beside them the glossary's codes that a record prints in
    place of a figure, which no task takes as a filter
    (https://github.com/xippios/sdk-usda-nass/issues/53)."""
    import xippios.usda.nass as package
    from xippios.usda.nass import models
    from xippios.usda.nass.http import router

    assert tasks.__all__ == ["count_data", "get_data", "list_columns", "list_param_values"]
    assert package.__all__ == ["__version__", *tasks.__all__]
    defined = {name.removesuffix("_async") for name in dir(tasks) if name.endswith("_async")}
    assert defined == set(tasks.__all__)
    tools = {tool.name for tool in await server.list_tools()}
    assert tools == {f"usda_nass_{name}" for name in tasks.__all__}
    assert {getattr(route, "path", None) for route in router.routes} == {
        f"/usda-nass/{name}" for name in tasks.__all__
    }
    classes = {
        name
        for name, value in vars(models).items()
        if isinstance(value, type) and value.__module__ == models.__name__
    }
    records = {"ApiGetResponse", "Column", "GetCountsResponse", "QuickStatsRecord"}
    assert classes == {*records, "_Published"}
    assert set(models.__all__) == {*records, "Filters", "GLOSSARY_TITLE", "VALUE_CODES"}


ISSUE = "https://github.com/xippios/sdk-usda-nass/issues/"
"""The package's public issues, which a documented choice a caller cannot make cites."""


def _scope() -> tuple[list[str], str]:
    """The bullets of the README's ``## Scope``, each on one line, and the text beside them."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    assert "\n## Scope\n" in readme
    scope = readme.split("\n## Scope\n", 1)[1].split("\n## ", 1)[0]
    blocks = scope.strip().split("\n\n")
    (listed,) = [block for block in blocks if block.startswith("- ")]
    bullets = [" ".join(item.split()) for item in f"\n{listed}".split("\n- ")[1:]]
    beside = " ".join(" ".join(block for block in blocks if block is not listed).split())
    return bullets, beside


def test_the_readme_scope_names_what_no_caller_reaches() -> None:
    """The README's ``## Scope`` names the three operations of Quick Stats and each
    documented choice that a caller cannot make in a bullet of its own with its public
    issue (https://github.com/xippios/sdk-faostat/issues/58, part 2): ``format`` and
    ``callback`` of ``api_GET``, whose issue is the decision that the other formats are
    not offered, the Data Set Download files that the documentation names past 50,000
    records, and a second filter on one column. A query of a task that left stays one
    ``get_data`` call."""
    bullets, beside = _scope()
    text = " ".join([beside, *bullets])
    for operation in ("`api_GET`", "`get_counts`", "`get_param_values`"):
        assert operation in text, operation
    choices = (
        (("`format`", "`callback`"), 142),
        (("Data Set Download",), 66),
        (("second filter on one column",), 45),
    )
    for names, number in choices:
        (bullet,) = [item for item in bullets if all(name in item for name in names)]
        assert bullet.removesuffix(".").endswith(f"({ISSUE}{number})"), names
    assert "one `get_data` call with the same filters" in beside


def test_the_scope_and_validate_filters_say_which_pairs_were_recorded() -> None:
    """The refusal of two filters on one column stands in the Scope's list with its public
    issue, and the docstring of ``validate_filters`` says the same: the recordings show
    Quick Stats keeping one of two bounds on ``year`` and on ``week_ending``, and the other
    pairs, two bounds on ``load_time`` or ``__LIKE`` with ``__NOT_LIKE`` say, are refused
    by the package's rule alone (https://github.com/xippios/sdk-usda-nass/issues/135,
    https://github.com/xippios/sdk-usda-nass/pull/131, the range check's finding 3). The
    text beside the list no longer carries the rule."""
    bullets, beside = _scope()
    (bullet,) = [item for item in bullets if "second filter on one column" in item]
    docstring = " ".join((validate_filters.__doc__ or "").replace("``", "`").split())
    for name, text in (("README.md", bullet), ("validate_filters", docstring)):
        for words in (
            f"{ISSUE}45",
            "`docs/upstream/OBSERVED.md`",
            '"One bound on year a query"',
            '"Two bounds on week_ending"',
            "`year`",
            "`week_ending`",
            "`load_time`",
            "`__LIKE` with `__NOT_LIKE`",
            "the package's rule alone",
        ):
            assert words in text, (name, words)
    assert "one column" not in beside
    assert "own rule" not in beside


def test_no_text_gives_the_two_recorded_columns_as_the_reason_for_every_pair() -> None:
    """A sentence of the package that says that Quick Stats keeps one of two bounds, on
    ``year`` and on ``week_ending``, beside the rule of one filter a column, says that the
    rule is the package's own for every other pair, and no sentence says that no other pair
    was sent, since ``state_alpha`` and ``commodity_desc`` were each sent twice under one key
    ("A column given twice"; https://github.com/xippios/sdk-usda-nass/pull/137, findings 1
    and 2). The README, ``CLAUDE.md``, ``docs/``, the fragments and the modules' texts are
    read, a module's string constants, the refusals' texts and the docstrings that the tools
    give among them, a sentence at a full stop before a capital."""
    root = Path(__file__).resolve().parents[1]
    documents = [
        root / "README.md",
        root / "CLAUDE.md",
        *sorted((root / "docs").rglob("*.md")),
        *sorted((root / "changelog").glob("*.md")),
    ]
    texts = [(path, path.read_text(encoding="utf-8")) for path in documents]
    for path in sorted((root / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        texts += [
            (path, node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
    stale = []
    for path, written in texts:
        text = " ".join(written.replace("`", "").split())
        for sentence in re.split(r"(?<=\.) (?=[A-Z])", text):
            said = sentence.lower()
            own = "rule alone" in said or "rule of its own" in said
            if "no other pair was sent" in said or (
                "one of two" in said and "one column" in said and not own
            ):
                stale.append(f"{path.relative_to(root)}: {sentence[:120]}")
    assert stale == []


def test_the_count_task_is_count_data_with_no_alias() -> None:
    """The task of upstream's count operation takes the verb ``count_``, ``count_data``,
    and ``get_counts`` stands neither as a task nor as an alias of it (conventions §1,
    sdk-core ADR-0061, decision 3, by the maintainer's decision of 2026-11-26). The wrapper
    ``api.get_counts`` keeps upstream's name of the operation."""
    import xippios.usda.nass as package

    for module in (tasks, package):
        assert not hasattr(module, "get_counts")
        assert not hasattr(module, "get_counts_async")
    assert package.count_data is tasks.count_data
    assert api.get_counts.__name__ == "get_counts"


@pytest.mark.usefixtures("restore_the_ceiling")
def test_a_host_applies_the_options_as_the_entry_point_does() -> None:
    """A host applies the defaults of the tool set's hooks, under core's signature, the
    parsed options alone, so its server splits into 11 years at most, as
    ``xippios-usda-nass-mcp`` does (sdk-core ADR-0063, decision 7)."""
    from xippios.usda.nass import mcp as entry

    tools = entry.build()
    assert tools.apply_options is not None
    tools.apply_options(tools.option_defaults())
    assert tasks.SPLIT.value == MCP_SPLIT_YEARS


# --- get_data(split_by_year=True) (https://github.com/xippios/sdk-usda-nass/pull/27) ---

IA_FILTERS: dict[str, str | int] = {"state_alpha": "IA", "year__GE": 2023, "year__LE": 2024}
IA_SINCE_FILTERS: dict[str, str | int] = {"state_alpha": "IA", "year__GE": 2023}
IA_COUNTS = {2023: 8635, 2024: 12799}  # get_counts/IA_2023_2024_<year>, recorded 2026-10-28
IA_CHUNKS = {2023: "corn_price_received_IA_2023", 2024: "corn_progress_planted_IA_2024"}
PRICES_FILTERS: dict[str, str | int] = {  # the filters of api_get/corn_price_received_IA_2023
    "commodity_desc": "CORN",
    "statisticcat_desc": "PRICE RECEIVED",
    "domain_desc": "TOTAL",
    "agg_level_desc": "STATE",
    "state_alpha": "IA",
    "year__GE": 2023,
    "year__LE": 2024,
}
PRICES_COUNTS = {2023: 13, 2024: 13}  # get_counts/corn_price_received_IA_<year>, 2026-10-28
CORN_COUNTY_FILTERS: dict[str, str | int] = {
    "commodity_desc": "CORN",
    "agg_level_desc": "COUNTY",
    "year__GE": 2020,
    "year__LE": 2021,
}

COUNT_SENT = "The count was sent, and no record was asked for."
"""What a refusal after the count of a whole query says was sent (conventions §5)."""
COUNTS_SENT = "Only counts were sent, and no record was asked for."
"""What a refusal of a year over the limit says was sent: its count, after any before it."""

THROUGH_THE_LIMIT = (  # QueryTooLarge's hint for a whole query (conventions §8)
    "Narrow the filters, for example by year, state_alpha, agg_level_desc or "
    "statisticcat_desc, or call get_data with split_by_year=True (over MCP, the tool "
    "usda_nass_get_data) on a bounded year range of at most 20 years in Python and over "
    "HTTP, 11 by default on the MCP server (--split-years)."
)


def one_year_note(year: int) -> str:
    """The note of ``get_data`` for one ``year`` that Quick Stats counted 0 for
    (https://github.com/xippios/sdk-usda-esr/issues/88)."""
    return (
        f"Quick Stats counted no record for year {year}, the count it also gives a year not "
        "yet published."
    )


def passed_over_note(years: Iterable[int]) -> str:
    """The note of a split that passed over ``years``, each counted 0 (conventions §4)."""
    named = [str(year) for year in years]
    joined = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"
    return (
        f"split_by_year passed over {joined}, for which Quick Stats counted no record, the "
        "count it also gives a year not yet published."
    )


def sent_in_order(router: respx.MockRouter) -> list[tuple[str, str | None]]:
    """``(path, year)`` of every request the router answered, oldest first.

    Read from the URLs with credentials scrubbed, as ``sent_urls`` reads one route's, so
    that the order across routes shows and no request stays in the test's frame.
    """
    urls = [httpx.URL(scrub_url(call.request.url)) for call in router.calls]
    return [(url.path, url.params.get("year")) for url in urls]


def recorded_chunk(fixtures_dir: Path, case: str) -> list[QuickStatsRecord]:
    """The records an ``api_get`` fixture replays, parsed as the wrapper parses them."""
    fixture = load_fixture(fixtures_dir / "api_get" / f"{case}.json")
    return ApiGetResponse.model_validate_json(fixture.response.content).data


def mount_ia_split(replay_fixture: ReplayFixture) -> dict[str, respx.Route]:
    """Mount the Iowa split of ``IA_FILTERS``: the yearly counts and chunks, no range count.

    ``year__GE`` with ``year__LE`` is split without a count of the range, which Quick Stats
    would count as ``year__GE`` alone (the characterisation tests below). The yearly counts
    are Quick Stats' own for the queries the split sends (``state_alpha=IA&year=<y>``). The
    chunks replay a real Iowa answer of each year (``api_get/corn_price_received_IA_2023``,
    ``api_get/corn_progress_planted_IA_2024``), a slice of that year's records: a whole
    year's answer runs to megabytes, and the recorder cuts no JSON object (``max_bytes=``,
    sdk-core ADR-0040, decision 5). The slices answer the Iowa queries of their year, as
    upstream answers alike within one operation (conventions §10, kind 3).
    """
    routes = {
        f"count_{year}": replay_fixture("get_counts", f"IA_2023_2024_{year}", match_params=["year"])
        for year in IA_COUNTS
    }
    routes |= {
        f"fetch_{year}": replay_fixture("api_get", case, match_params=["year"])
        for year, case in IA_CHUNKS.items()
    }
    return routes


def mount_real_split(replay_fixture: ReplayFixture) -> dict[str, respx.Route]:
    """Mount the real split of ``PRICES_FILTERS``: each year's count and answer, recorded
    for the very query the split sends (``get_counts/corn_price_received_IA_<year>`` and
    ``api_get/corn_price_received_IA_2024``, recorded 2026-10-28;
    ``api_get/corn_price_received_IA_2023``, recorded 2026-10-22), whole, not sliced."""
    routes: dict[str, respx.Route] = {}
    for year in PRICES_COUNTS:
        case = f"corn_price_received_IA_{year}"
        routes[f"count_{year}"] = replay_fixture("get_counts", case, match_params=["year"])
        routes[f"fetch_{year}"] = replay_fixture("api_get", case, match_params=["year"])
    return routes


def test_split_by_year_is_real_end_to_end(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """The split's data path on recorded answers only: every query it sends is the one
    recorded, and the result is the two years' answers whole, in year order."""
    routes = mount_real_split(replay_fixture)
    result = tasks.get_data(PRICES_FILTERS, split_by_year=True)
    assert sent_in_order(respx_mock) == [
        ("/api/get_counts/", "2023"),
        ("/api/get_counts/", "2024"),
        ("/api/api_GET/", "2023"),
        ("/api/api_GET/", "2024"),
    ]
    for year in PRICES_COUNTS:
        for kind, endpoint in (("count", "get_counts"), ("fetch", "api_get")):
            fixture = load_fixture(fixtures_dir / endpoint / f"corn_price_received_IA_{year}.json")
            assert sent_query(routes[f"{kind}_{year}"]) == recorded_query(fixture)
    chunks = {
        year: recorded_chunk(fixtures_dir, f"corn_price_received_IA_{year}")
        for year in PRICES_COUNTS
    }
    assert len(result.data) == sum(PRICES_COUNTS.values()) == 26
    # Quick Stats counts no two-sided range whole, so the split sums no counts into total
    # (conventions §4, sdk-core ADR-0060, decision 8), and no year was passed over.
    assert (result.meta.total, result.meta.notes) == (None, [])
    assert result.data == chunks[2023] + chunks[2024]  # year order, each in upstream's order
    assert [row.year for row in result.data] == [2023] * 13 + [2024] * 13
    assert result.meta.endpoint == "api_GET"
    assert result.meta.request == {**PRICES_FILTERS, "split_by_year": True}


def test_get_data_splits_a_two_sided_year_range_by_year(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """Every year counted first, then fetched in year order; no count of the range."""
    routes = mount_ia_split(replay_fixture)
    result = tasks.get_data(IA_FILTERS, split_by_year=True)
    chunks = {year: recorded_chunk(fixtures_dir, case) for year, case in IA_CHUNKS.items()}
    # No count of the range stands, and the yearly counts are not summed (conventions §4).
    assert result.meta.total is None
    assert len(result.data) == len(chunks[2023]) + len(chunks[2024]) == 24
    assert [row.year for row in result.data] == [2023] * 13 + [2024] * 11
    keys = [(row.year, row.reference_period_desc, row.week_ending) for row in result.data]
    assert keys == [
        (row.year, row.reference_period_desc, row.week_ending)
        for row in chunks[2023] + chunks[2024]
    ]  # each year's records in upstream's order
    assert result.meta.endpoint == "api_GET"
    assert result.meta.request == {**IA_FILTERS, "split_by_year": True}
    assert sent_in_order(respx_mock) == [
        ("/api/get_counts/", "2023"),
        ("/api/get_counts/", "2024"),
        ("/api/api_GET/", "2023"),
        ("/api/api_GET/", "2024"),
    ]
    for year in IA_COUNTS:
        sent = {"state_alpha": "IA", "year": str(year), "key": REDACTED}
        assert sent_query(routes[f"count_{year}"]) == sent
        assert sent_query(routes[f"fetch_{year}"]) == {**sent, "format": "JSON"}


def test_a_split_whose_later_fetch_fails_returns_nothing_and_names_the_years_answered(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """NOT RECORDED for 2024: ``api_get/no_match``, recorded for a query that matched
    nothing, answers the Iowa fetch of 2024, the answer upstream gives alike for any query
    without records (conventions §10, kind 3), so the second year's fetch fails after the
    first returned its records. Core's ``fetch_periods`` raises the error, its class
    ``NotFoundError`` kept, naming the years answered before it, and the call returns
    nothing: the records of 2023 are not handed back on their own
    (https://github.com/xippios/sdk-usda-nass/issues/56)."""
    for year in IA_COUNTS:
        replay_fixture("get_counts", f"IA_2023_2024_{year}", match_params=["year"])
    replay_fixture("api_get", IA_CHUNKS[2023], match_params=["year"])
    failed = replay_fixture(
        "api_get",
        "no_match",
        url=f"{BASE_URL}/api_GET/?state_alpha=IA&year=2024",
        match_params=["year"],
    )
    with pytest.raises(NotFoundError) as info:
        tasks.get_data(IA_FILTERS, split_by_year=True)
    assert str(info.value) == (
        f"{NO_MATCH}. The series stopped at 2024 after 1 period answered, 2023, and returns "
        "nothing."
    )
    assert failed.call_count == 1
    assert sent_in_order(respx_mock) == [
        ("/api/get_counts/", "2023"),
        ("/api/get_counts/", "2024"),
        ("/api/api_GET/", "2023"),
        ("/api/api_GET/", "2024"),
    ]


def test_split_of_year_ge_alone_keeps_the_first_count(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``year__GE`` alone is an open range upstream serves whole, so it is counted first and
    split only over the limit. ``get_counts/corn_county_2020_2021``, which upstream counted
    as ``year__GE=2020`` alone (85,535), stands in for Iowa's count from 2023 on (31,461,
    within the limit) to drive the split; ``get_counts/no_match`` (a count of 0) answers
    the years from 2025 to the current one, whose counts are not recorded: recorded
    counts served at other filters of their operation (conventions §10, kind 3)."""
    routes = mount_ia_split(replay_fixture)
    first = replay_fixture(
        "get_counts",
        "corn_county_2020_2021",
        url=f"{BASE_URL}/get_counts/?state_alpha=IA&year__GE=2023",
        match_params=["year__GE"],
    )
    later = replay_fixture("get_counts", "no_match")
    result = tasks.get_data(IA_SINCE_FILTERS, split_by_year=True)
    years = range(2023, datetime.now(UTC).year + 1)
    assert sent_in_order(respx_mock) == [
        ("/api/get_counts/", None),
        *(("/api/get_counts/", str(year)) for year in years),
        ("/api/api_GET/", "2023"),
        ("/api/api_GET/", "2024"),
    ]
    assert sent_query(first) == {"state_alpha": "IA", "year__GE": "2023", "key": REDACTED}
    sent_later = [httpx.URL(url).params.get("year") for url in sent_urls(later)]
    assert sent_later == [str(year) for year in years if year not in IA_COUNTS]
    assert (routes["fetch_2023"].call_count, routes["fetch_2024"].call_count) == (1, 1)
    assert [row.year for row in result.data] == [2023] * 13 + [2024] * 11
    # Quick Stats' own count of the open range, the first count, which the split kept; the
    # years after 2024 counted 0 and are named in the note (conventions §4).
    assert result.meta.total == 85535
    assert result.meta.notes == [passed_over_note(year for year in years if year not in IA_COUNTS)]
    assert result.meta.request == {**IA_SINCE_FILTERS, "split_by_year": True}


def test_get_data_without_split_refuses_the_two_year_query_before_any_call(
    respx_mock: respx.MockRouter,
) -> None:
    """Quick Stats counted 2020 and 2021 as ``year__GE=2020`` alone, 85,535, and answered
    ``QueryTooLarge`` for another range than the one asked for. The query is refused before
    its count now, naming the split (https://github.com/xippios/sdk-usda-nass/issues/45). No
    route is mounted, so a request would fail loudly."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data(CORN_COUNTY_FILTERS)
    assert not isinstance(info.value, QueryTooLarge)
    assert str(info.value) == two_filters("year__GE", "year__LE", "year")
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_query_too_large_names_the_way_through_the_limit(
    replay_fixture: ReplayFixture,
) -> None:
    """Narrower filters, or ``get_data`` with ``split_by_year`` on at most 20 years
    (conventions §8); a year over the limit on its own names narrower filters only. A
    refusal from a count says that the count was sent and no record asked for, and
    upstream's HTTP 413, which refused the data request itself, says nothing of a count
    (conventions §5)."""
    assert SPLIT_CEILING == 20
    assert str(QueryTooLarge(85_535)).endswith(f"{COUNT_SENT} {THROUGH_THE_LIMIT}")
    assert str(QueryTooLarge(None)).endswith(THROUGH_THE_LIMIT)  # upstream's HTTP 413
    assert str(QueryTooLarge(None)).startswith("upstream refused the query as too large")
    assert "count" not in str(QueryTooLarge(None)).partition(". ")[2]
    alone = str(QueryTooLarge(57_873_464, year=2021))
    assert (
        f"split_by_year cannot fetch it. {COUNTS_SENT} Narrow the filters, for example by "
        "state_alpha"
    ) in alone
    assert "split_by_year=True" not in alone
    # get_counts/corn_county_2020_2021, recorded for year__GE=2020 with year__LE=2021, which
    # Quick Stats counts as year__GE=2020 alone, answers year__GE=2020 alone, the count it
    # gives alike for both (conventions §10, kind 3).
    replay_fixture("get_counts", "corn_county_2020_2021")
    since_2020 = {name: CORN_COUNTY_FILTERS[name] for name in CORN_COUNTY_FILTERS}
    del since_2020["year__LE"]
    text = await mcp_call_text(server, "usda_nass_get_data", {"filters": since_2020})
    assert text.startswith("error: QueryTooLarge: query would return 85,535 records")
    assert text.endswith(THROUGH_THE_LIMIT)


def test_split_refuses_a_year_over_the_limit_before_fetching(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """2020 counts 7,727 (recorded 2026-10-28); the whole database's count,
    ``get_counts/unknown_column``, stands in for a 2021 over the limit on its own, a
    recorded count served at another year of its operation (conventions §10, kind 3)."""
    count_2020 = replay_fixture("get_counts", "corn_county_2020_2021_2020", match_params=["year"])
    count_2021 = replay_fixture(
        "get_counts",
        "unknown_column",
        url=f"{BASE_URL}/get_counts/?year=2021",
        match_params=["year"],
    )
    fetched = replay_fixture("api_get", "exceeds_limit")
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data(CORN_COUNTY_FILTERS, split_by_year=True)
    assert (info.value.count, info.value.year) == (57873464, 2021)
    assert str(info.value) == (
        "query would return 57,873,464 records; upstream serves at most 50,000 per call. "
        f"Year 2021 alone is over the limit, so split_by_year cannot fetch it. {COUNTS_SENT} "
        "Narrow the filters, for example by state_alpha, agg_level_desc or statisticcat_desc. "
        "The series stopped at 2021 after 1 period answered, 2020, and returns nothing."
    )  # core's fetch_periods names the years answered before the refusal
    assert (count_2020.call_count, count_2021.call_count) == (1, 1)
    # No count of the range, and nothing fetched before every year is counted, though 2020 fits.
    assert sent_in_order(respx_mock) == [("/api/get_counts/", "2020"), ("/api/get_counts/", "2021")]
    assert not fetched.called


def test_split_of_one_year_over_the_limit_refuses_after_the_first_count(
    replay_fixture: ReplayFixture,
) -> None:
    # get_counts/unknown_column, the whole database's count, answers the count of
    # 2021, over the limit alike (conventions §10, kind 3).
    counted = replay_fixture("get_counts", "unknown_column")
    fetched = replay_fixture("api_get", "exceeds_limit")
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data({"commodity_desc": "CORN", "year": 2021}, split_by_year=True)
    assert (info.value.count, info.value.year) == (57873464, 2021)
    assert str(info.value) == (
        "query would return 57,873,464 records; upstream serves at most 50,000 per call. "
        f"Year 2021 alone is over the limit, so split_by_year cannot fetch it. {COUNTS_SENT} "
        "Narrow the filters, for example by state_alpha, agg_level_desc or statisticcat_desc."
    )
    assert counted.call_count == 1  # the year's count is the first count
    assert not fetched.called


def test_split_counts_a_year_past_the_current_one_without_refusing_it(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """The ``year`` form keeps no future-year refusal: with the flag, next year is counted
    as without it (https://github.com/xippios/sdk-usda-nass/pull/27). A count of 0
    (``get_counts/no_match``, recorded for ``year=1800``) answers it at ``url=``, an empty
    answer at another year (conventions §10, kind 3): no fetch."""
    next_year = datetime.now(UTC).year + 1
    counted = replay_fixture(
        "get_counts",
        "no_match",
        url=f"{BASE_URL}/get_counts/?year={next_year}",
        match_params=["year"],
    )
    fetched = replay_fixture("api_get", "no_match")
    filters: dict[str, str | int] = {
        "commodity_desc": "CORN",
        "state_alpha": "VA",
        "year": next_year,
    }
    result = tasks.get_data(filters, split_by_year=True)
    assert (result.data, result.meta.total) == ([], 0)
    assert result.meta.notes == [one_year_note(next_year)]
    assert result.meta.request == {**filters, "split_by_year": True}
    assert sent_query(counted) == {
        "commodity_desc": "CORN",
        "state_alpha": "VA",
        "year": str(next_year),
        "key": REDACTED,
    }
    assert counted.call_count == len(respx_mock.calls) == 1  # one count, no fetch
    assert not fetched.called


@pytest.mark.parametrize(
    "years",
    [
        {},
        {"year__LE": 2021},
        {"year__LT": 2021},
        {"year__GT": 2020},
        {"year__NE": 2020},
        {"year__LIKE": "202"},
        {"year": 2021, "year__GE": 2020},
        {"year__GE": 2019, "year__LE": 2021, "year__NE": 2020},
    ],
)
def test_split_refuses_an_unbounded_year_range_before_any_call(
    respx_mock: respx.MockRouter, years: dict[str, str | int]
) -> None:
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"commodity_desc": "CORN", **years}, split_by_year=True)
    assert not isinstance(info.value, QueryTooLarge | UnknownCode)
    assert str(info.value).startswith(
        "split_by_year needs the years bounded in one of three forms: year (one year, "
        "e.g. 2022), year__GE with year__LE (e.g. 2020 and 2023, neither past the current "
        "UTC year), or year__GE alone (up to the current UTC year); year filters given: "
    )
    assert str(info.value).endswith(
        f"given: {', '.join(sorted(years)) or 'none'}. Nothing was sent."
    )
    assert status_for(info.value) == 422
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("years", "text"),
    [
        ({"year__GE": 2024, "year__LE": 2023}, "the years run from 2024 to 2023"),
        ({"year": "2O22"}, "year='2O22' is not a whole year"),
    ],
)
def test_split_refuses_a_range_without_a_year_before_any_call(
    respx_mock: respx.MockRouter, years: dict[str, str | int], text: str
) -> None:
    with pytest.raises(InvalidRequestError, match=text) as info:
        tasks.get_data({"commodity_desc": "CORN", **years}, split_by_year=True)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("first", "last", "named"),
    [
        (-1, 1, "year__LE"),  # ends past the current year
        (1, 2, "year__LE"),  # wholly past it: the end is named
        (1, -1, "year__GE"),  # starts past it, and past its end
        (1, None, "year__GE"),  # year__GE alone, past the current year
    ],
)
def test_split_refuses_a_bound_past_the_current_utc_year_before_any_call(
    respx_mock: respx.MockRouter, first: int, last: int | None, named: str
) -> None:
    """A year Quick Stats has not published counts 0, as a year without records does, so
    the range must end by the current UTC year (https://github.com/xippios/sdk-usda-nass/pull/27).
    Offsets from the current year, read at call time."""
    now = datetime.now(UTC).year
    years: dict[str, str | int] = {"year__GE": now + first}
    if last is not None:
        years["year__LE"] = now + last
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"commodity_desc": "CORN", **years}, split_by_year=True)
    assert not isinstance(info.value, QueryTooLarge | UnknownCode)
    assert str(info.value) == (
        f"split_by_year: {named}={years[named]} is past the current UTC year, {now}. Nothing "
        f"was sent. The range must end by {now}."
    )
    assert status_for(info.value) == 422
    assert not respx_mock.calls


def test_split_bounds_year_ge_alone_at_the_current_utc_year(
    replay_fixture: ReplayFixture,
) -> None:
    """``get_counts/no_match`` (a count of 0, recorded for year=1800) answers every year, so
    the range runs to the current year without a fetch, and
    ``get_counts/corn_county_2020_2021`` stands in for the first count: recorded counts
    served at other years of their operation (conventions §10, kind 3)."""
    start = datetime.now(UTC).year - 1
    first = replay_fixture(
        "get_counts",
        "corn_county_2020_2021",
        url=f"{BASE_URL}/get_counts/?year__GE={start}",
        match_params=["year__GE"],
    )
    yearly = replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    result = tasks.get_data({"state_alpha": "IA", "year__GE": start}, split_by_year=True)
    assert first.call_count == 1
    sent = [httpx.URL(url).params.get("year") for url in sent_urls(yearly)]
    assert sent == [str(start), str(start + 1)]
    assert sent[-1] == str(datetime.now(UTC).year)
    assert (result.data, result.meta.total) == ([], 85535)  # the first count, kept
    assert result.meta.notes == [passed_over_note([start, start + 1])]
    assert not fetched.called


def ceiling_message(first: int, last: int) -> str:
    """The refusal of ``year__GE`` alone over the ceiling, which the package words after
    its count, so without core's ``Nothing was sent.`` and with what was sent: the count of
    the range, and no yearly count or fetch (conventions §4 and §5)."""
    return (
        f"split_by_year covers at most 20 years per call; the years run from {first} to "
        f"{last}, {last - first + 1} years. The count of year__GE={first} was sent, and no "
        f"year was counted or fetched. Give a shorter range, e.g. year__GE={last - 19} with "
        f"year__LE={last}."
    )


def test_split_refuses_a_two_sided_range_of_more_than_twenty_years_before_any_call(
    respx_mock: respx.MockRouter,
) -> None:
    """The ceiling of conventions §4, the most years one call splits into: a two-sided
    range always splits, so 21 years, one too many, are refused before any call, in the
    words of core's ``Ceiling`` (https://github.com/xippios/sdk-core/issues/315)."""
    filters: dict[str, str | int] = {"commodity_desc": "CORN", "year__GE": 2000, "year__LE": 2020}
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data(filters, split_by_year=True)
    assert not isinstance(info.value, QueryTooLarge | UnknownCode)
    assert str(info.value) == (
        "split_by_year from 2000 to 2020 is 21 years; one call fetches at most 20 years. "
        "Nothing was sent. Give a shorter range, e.g. year__GE=2001 with year__LE=2020."
    )
    assert status_for(info.value) == 422
    assert not respx_mock.calls


def test_split_fetches_a_fitting_year_ge_range_whole_however_far_back(
    replay_fixture: ReplayFixture,
) -> None:
    """The ceiling binds a split, not the filters: ``year__GE`` 25 years back with a count
    within the limit is fetched whole. ``get_counts/corn_VA_since_2012`` (22,345) stands
    in for the count, and ``api_get/corn_VA_2012_area_planted`` replays a slice: recorded
    answers served at another year of their operation (conventions §10, kind 3)."""
    start = datetime.now(UTC).year - 25
    counted = replay_fixture(
        "get_counts",
        "corn_VA_since_2012",
        url=f"{BASE_URL}/get_counts/?year__GE={start}",
        match_params=["year__GE"],
    )
    fetched = replay_fixture(
        "api_get",
        "corn_VA_2012_area_planted",
        url=f"{BASE_URL}/api_GET/?year__GE={start}",
        match_params=["year__GE"],
    )
    filters: dict[str, str | int] = {
        "commodity_desc": "CORN",
        "state_alpha": "VA",
        "year__GE": start,
    }
    result = tasks.get_data(filters, split_by_year=True)
    assert (counted.call_count, fetched.call_count) == (1, 1)
    assert sent_query(fetched) == {
        **{key: str(value) for key, value in filters.items()},
        "format": "JSON",
        "key": REDACTED,
    }
    assert result.meta.total == 22345
    assert len(result.data) == 2
    assert result.meta.request == {**filters, "split_by_year": True}


@pytest.mark.parametrize("back", [20, 25])
def test_split_of_year_ge_alone_refuses_more_than_twenty_years_after_the_first_count(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, back: int
) -> None:
    """Over the limit, ``year__GE`` alone 21 or 26 years back would split into more years
    than the ceiling: refused after the first count, before any yearly count or fetch.
    ``get_counts/corn_county_2020_2021`` (85,535) stands in for the count, a recorded
    count served at another year (conventions §10, kind 3)."""
    now = datetime.now(UTC).year
    start = now - back
    counted = replay_fixture(
        "get_counts",
        "corn_county_2020_2021",
        url=f"{BASE_URL}/get_counts/?year__GE={start}",
        match_params=["year__GE"],
    )
    fetched = replay_fixture("api_get", "exceeds_limit")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"commodity_desc": "CORN", "year__GE": start}, split_by_year=True)
    assert not isinstance(info.value, QueryTooLarge | UnknownCode)
    assert str(info.value) == ceiling_message(start, now)
    assert counted.call_count == 1
    assert sent_in_order(respx_mock) == [("/api/get_counts/", None)]
    assert not fetched.called


def test_split_accepts_twenty_years_of_a_two_sided_range(
    replay_fixture: ReplayFixture,
) -> None:
    """``get_counts/no_match`` (a count of 0) answers every year: twenty counts, no fetch."""
    # get_counts/no_match, a count of 0 recorded for year=1800, answers every year, as
    # upstream answers a year without records (conventions §10, kind 3).
    yearly = replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    filters: dict[str, str | int] = {"commodity_desc": "CORN", "year__GE": 2001, "year__LE": 2020}
    result = tasks.get_data(filters, split_by_year=True)
    sent = [httpx.URL(url).params.get("year") for url in sent_urls(yearly)]
    assert sent == [str(year) for year in range(2001, 2021)]
    assert (result.data, result.meta.total) == ([], None)
    assert result.meta.notes == [passed_over_note(range(2001, 2021))]
    assert not fetched.called


def test_split_accepts_twenty_years_from_year_ge_on(
    replay_fixture: ReplayFixture,
) -> None:
    """Over the limit, ``year__GE`` alone 19 years back splits into 20 years: the first
    count, ``get_counts/corn_county_2020_2021`` moved, then ``get_counts/no_match`` (a
    count of 0) for every year, and nothing fetched: recorded counts served at other
    years (conventions §10, kind 3)."""
    now = datetime.now(UTC).year
    start = now - 19
    first = replay_fixture(
        "get_counts",
        "corn_county_2020_2021",
        url=f"{BASE_URL}/get_counts/?year__GE={start}",
        match_params=["year__GE"],
    )
    yearly = replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    result = tasks.get_data({"commodity_desc": "CORN", "year__GE": start}, split_by_year=True)
    assert first.call_count == 1
    sent = [httpx.URL(url).params.get("year") for url in sent_urls(yearly)]
    assert sent == [str(year) for year in range(start, now + 1)]
    assert len(sent) == 20
    assert (result.data, result.meta.total) == ([], 85535)
    assert result.meta.notes == [passed_over_note(range(start, now + 1))]
    assert not fetched.called


@pytest.mark.parametrize(
    ("filters", "count_case", "fetch_case", "total"),
    [
        (IA_SINCE_FILTERS, "IA_since_2023", "corn_price_received_IA_2023", 31461),
        (SMALL_FILTERS, "corn_VA_since_2012", "corn_VA_2012_area_planted", 22345),
    ],
)
def test_split_by_year_fetches_once_when_the_count_fits(
    replay_fixture: ReplayFixture,
    filters: dict[str, str | int],
    count_case: str,
    fetch_case: str,
    total: int,
) -> None:
    """``year__GE`` alone and ``year``: a count within the limit is fetched in one call
    with the filters as given; the fetch replays a slice of the answer (``mount_ia_split``
    says why)."""
    # Each count, and each slice it fetches, is served for the filters given, a count
    # within the limit that upstream gives alike for them (conventions §10, kind 3).
    counted = replay_fixture("get_counts", count_case)
    fetched = replay_fixture("api_get", fetch_case)
    result = tasks.get_data(filters, split_by_year=True)
    assert (counted.call_count, fetched.call_count) == (1, 1)
    assert sent_query(fetched) == {
        **{key: str(value) for key, value in filters.items()},
        "format": "JSON",
        "key": REDACTED,
    }
    assert result.meta.total == total
    assert result.meta.request == {**filters, "split_by_year": True}


@pytest.mark.anyio
async def test_upstream_counts_year_ge_with_year_le_as_year_ge_alone(
    replay_fixture: ReplayFixture,
) -> None:
    """Characterisation at layer 1, recorded 2026-10-28: Quick Stats counts
    ``year__GE=2023&year__LE=2024`` for Iowa as ``year__GE=2023`` alone, 31,461, more
    than 2023 and 2024 count together; ``split_by_year``'s docstring says so."""
    ranged = replay_fixture("get_counts", "IA_2023_2024", match_params=["year__LE"])
    replay_fixture("get_counts", "IA_since_2023", match_params=["year__GE"])
    for year in IA_COUNTS:
        replay_fixture("get_counts", f"IA_2023_2024_{year}", match_params=["year"])
    counted = (await api.get_counts(IA_FILTERS)).payload.count
    since = (await api.get_counts({"state_alpha": "IA", "year__GE": 2023})).payload.count
    yearly = [
        (await api.get_counts({"state_alpha": "IA", "year": year})).payload.count
        for year in IA_COUNTS
    ]
    assert sent_urls(ranged) == [
        f"{BASE_URL}/get_counts/?state_alpha=IA&year__GE=2023&year__LE=2024&key={REDACTED}"
    ]
    assert counted == since == 31461
    assert yearly == [IA_COUNTS[2023], IA_COUNTS[2024]]
    assert sum(yearly) < counted


@pytest.mark.anyio
async def test_upstream_counts_year_le_sent_before_year_ge_as_year_ge_alone(
    replay_fixture: ReplayFixture,
) -> None:
    """Characterisation at layer 1, recorded 2026-10-28: with ``year__LE=2024`` sent
    before ``year__GE=2023``, a caller gets the count of ``year__GE=2023`` alone for Iowa,
    31,461, as in the other order. The proxy in front marked this answer as one from its
    cache, so it does not show that Quick Stats read that order."""
    ranged = replay_fixture("get_counts", "IA_2023_2024_le_first", match_params=["year__LE"])
    replay_fixture("get_counts", "IA_since_2023", match_params=["year__GE"])
    filters: dict[str, str | int] = {"state_alpha": "IA", "year__LE": 2024, "year__GE": 2023}
    counted = (await api.get_counts(filters)).payload.count
    since = (await api.get_counts({"state_alpha": "IA", "year__GE": 2023})).payload.count
    assert sent_urls(ranged) == [
        f"{BASE_URL}/get_counts/?state_alpha=IA&year__LE=2024&year__GE=2023&key={REDACTED}"
    ]
    assert counted == since == 31461
    assert counted > sum(IA_COUNTS.values())


@pytest.mark.anyio
async def test_upstream_counts_year_ge_with_year_lt_as_more_than_year_ge_alone(
    replay_fixture: ReplayFixture,
) -> None:
    """Characterisation at layer 1, recorded 2026-10-28: Quick Stats counts Iowa for
    ``year__GE=2023&year__LT=2025`` as 1,425,389, neither 2023 and 2024 together (21,434)
    nor ``year__GE=2023`` alone (31,461): beside ``year__LT`` the lower bound does not
    narrow the count."""
    ranged = replay_fixture("get_counts", "IA_2023_lt_2025", match_params=["year__LT"])
    replay_fixture("get_counts", "IA_since_2023", match_params=["year__GE"])
    filters: dict[str, str | int] = {"state_alpha": "IA", "year__GE": 2023, "year__LT": 2025}
    counted = (await api.get_counts(filters)).payload.count
    since = (await api.get_counts({"state_alpha": "IA", "year__GE": 2023})).payload.count
    assert sent_urls(ranged) == [
        f"{BASE_URL}/get_counts/?state_alpha=IA&year__GE=2023&year__LT=2025&key={REDACTED}"
    ]
    assert counted == 1425389
    assert counted > since > sum(IA_COUNTS.values())


@pytest.mark.anyio
async def test_split_by_year_over_mcp(replay_fixture: ReplayFixture) -> None:
    mount_real_split(replay_fixture)
    payload = await mcp_call(
        server, "usda_nass_get_data", {"filters": PRICES_FILTERS, "split_by_year": True}
    )
    assert [row["year"] for row in payload["data"]] == [2023] * 13 + [2024] * 13
    assert payload["meta"].get("total") is None
    assert payload["meta"]["request"] == {**PRICES_FILTERS, "split_by_year": True}
    assert "note" not in payload  # 26 rows, under the default cap
    text = await mcp_call_text(
        server, "usda_nass_get_data", {"filters": {"year__GT": 2020}, "split_by_year": True}
    )
    assert text.startswith("error: InvalidRequestError: split_by_year needs the years bounded")


def test_split_by_year_over_http(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    mount_real_split(replay_fixture)
    response = client.post(
        "/usda-nass/get_data", json={"filters": PRICES_FILTERS, "split_by_year": True}
    )
    assert response.status_code == 200
    body = response.json()
    assert [row["year"] for row in body["data"]] == [2023] * 13 + [2024] * 13
    assert body["meta"].get("total") is None
    assert body["meta"]["request"] == {**PRICES_FILTERS, "split_by_year": True}
    refused = client.post(
        "/usda-nass/get_data", json={"filters": {"year__LE": 2021}, "split_by_year": True}
    )
    assert refused.status_code == 422
    assert refused.json()["title"] == "InvalidRequestError"
    assert "year__GE with year__LE" in refused.json()["detail"]


# --- the MCP server's --split-years (https://github.com/xippios/sdk-usda-nass/pull/27) ---

SPLIT_REFUSAL = (
    "the series ceiling, --split-years on the MCP server, must be a whole number of years "
    "from 1 to 20, got {!r}."
)
"""Core's ``Ceiling`` words the refusal of a ceiling outside 1 to 20 (sdk-core ADR-0054)."""


@pytest.fixture
def restore_the_ceiling() -> Iterator[None]:
    """The split ceiling is process-wide: a test that sets it leaves the Python API's,
    ``SPLIT_CEILING``, for the tests after it."""
    yield
    tasks.SPLIT.set(SPLIT_CEILING)


def test_the_ceilings_of_the_split_and_the_option(plain_terminal: None) -> None:
    """20 years for the Python API and the HTTP router, the ceiling in force while no MCP
    server applied its options; ``--split-years`` on core's parser, 11 by default, the most
    years whose split itself stays within the about two dozen requests that conventions §8
    allow one tool call, 22 for a two-sided range and 23 for ``year__GE`` alone, and 33 with a
    look-up in each of the ten lists, which the maintainer decided
    (https://github.com/xippios/sdk-usda-nass/issues/164). The ceiling is
    core's ``Ceiling``, whose two hooks the module declares, where the package's own two
    functions of the ceiling stood (https://github.com/xippios/sdk-core/issues/315): no
    function of ``tasks`` reads or sets a ceiling of its own."""
    from xippios.core import Ceiling

    assert (SPLIT_CEILING, MCP_SPLIT_YEARS) == (20, 11)
    assert isinstance(tasks.SPLIT, Ceiling)
    assert (tasks.SPLIT.most, tasks.SPLIT.mcp, tasks.SPLIT.option) == (20, 11, "--split-years")
    assert tasks.mcp_add_options == tasks.SPLIT.add_options
    assert tasks.mcp_apply_options == tasks.SPLIT.apply_options
    assert [name for name in vars(tasks) if name.islower() and "ceiling" in name] == []
    assert tasks.SPLIT.value == 20
    parser = build_parser(server.name, add_options=tasks.mcp_add_options)
    assert parser.parse_args([]).split_years == 11
    assert parser.parse_args(["--split-years", "3"]).split_years == 3
    assert parser.parse_args(["--split-years", "25"]).split_years == 25, (
        "the range is checked when the option is applied, then exit status 2"
    )
    assert (
        "--split-years YEARS most years one tool call fetches, 1 to 20 (default 11); "
        "usda_nass_get_data with split_by_year, up to two keyed calls a year, one for the count "
        "of an open range and one for each of 10 lists that a value is looked up in, so 11 "
        "years take at most 33 calls"
    ) in " ".join(parser.format_help().split())


@pytest.mark.usefixtures("restore_the_ceiling")
@pytest.mark.parametrize("years", [1, 5, 20])
def test_the_ceiling_takes_1_to_20(years: int) -> None:
    tasks.SPLIT.set(years)
    assert tasks.SPLIT.value == years


@pytest.mark.usefixtures("restore_the_ceiling")
@pytest.mark.parametrize("years", [0, 21, -5, True, "5", 5.0, None])
def test_the_ceiling_refuses_anything_else(years: object) -> None:
    """Never above 20, never below 1, never a bool, a text or a float; the ceiling in
    force stays."""
    tasks.SPLIT.set(10)
    with pytest.raises(InvalidRequestError) as info:
        tasks.SPLIT.set(years)  # type: ignore[arg-type]
    assert str(info.value) == SPLIT_REFUSAL.format(years)
    assert tasks.SPLIT.value == 10


@pytest.mark.usefixtures("restore_the_ceiling")
def test_the_hooks_apply_the_option_through_cores_parser() -> None:
    """``--split-years 3`` applies 3, no option applies the default 11, and 25 is refused
    with the ceiling unchanged; ``mcp_apply_options`` takes the parsed options alone and
    returns nothing, core's signature (sdk-core ADR-0063, decision 7)."""
    parser = build_parser(server.name, add_options=tasks.mcp_add_options)
    for argv, expected in ((["--split-years", "3"], 3), ([], 11)):
        tasks.mcp_apply_options(parser.parse_args(argv))
        assert tasks.SPLIT.value == expected
    with pytest.raises(InvalidRequestError) as info:
        tasks.mcp_apply_options(parser.parse_args(["--split-years", "25"]))
    assert str(info.value) == SPLIT_REFUSAL.format(25)
    assert tasks.SPLIT.value == 11


@pytest.mark.usefixtures("restore_the_ceiling", "plain_terminal")
def test_the_entry_point_applies_split_years_or_exits_with_status_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``mcp.run`` hands the tool set to core's ``main``, which builds the server it runs:
    without the option the MCP server starts with 11, ``--split-years 3`` sets 3 before
    the server runs, on stdio; 25 or 0 ends the process with exit status 2 and the refusal
    on stderr, before anything is served, the ceiling unchanged. ``MCPServer.run`` is
    replaced on the class, so nothing is served. The direct call to ``main`` lets mypy
    check the entry against its signature."""
    from mcp.server.mcpserver import MCPServer

    from xippios.usda.nass.mcp import build

    served: list[dict[str, object]] = []
    monkeypatch.setattr(MCPServer, "run", lambda self, **kwargs: served.append(kwargs))
    monkeypatch.setattr(sys, "argv", ["xippios-usda-nass-mcp"])
    run()
    assert tasks.SPLIT.value == 11
    monkeypatch.setattr(sys, "argv", ["xippios-usda-nass-mcp", "--split-years", "3"])
    run()
    assert tasks.SPLIT.value == 3
    assert served == [{"transport": "stdio"}, {"transport": "stdio"}]
    for value in ("25", "0"):
        monkeypatch.setattr(sys, "argv", ["xippios-usda-nass-mcp", "--split-years", value])
        with pytest.raises(SystemExit) as exit_info:
            run()
        assert exit_info.value.code == 2
        assert capsys.readouterr().err.endswith(f"error: {SPLIT_REFUSAL.format(int(value))}\n")
    with pytest.raises(SystemExit) as direct:
        main(build, argv=["--split-years", "21"])
    assert direct.value.code == 2
    assert capsys.readouterr().err.endswith(f"error: {SPLIT_REFUSAL.format(21)}\n")
    assert len(served) == 2, "nothing served after a refusal"
    assert tasks.SPLIT.value == 3


@pytest.mark.anyio
@pytest.mark.usefixtures("restore_the_ceiling")
async def test_the_mcp_server_refuses_a_split_beyond_its_ceiling_before_any_call(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """With the MCP server's default, 11, a two-sided range of twelve years is refused
    before any call (respx is active with no route mounted), in core's words naming the
    ceiling set for this process; the ceiling is process-wide, so a Python call meets it
    too. Eleven years pass: ``get_counts/no_match`` (a count of 0) answers each year, a
    recorded count served at other years (conventions §10, kind 3), and nothing is fetched."""
    tasks.mcp_apply_options(argparse.Namespace(split_years=MCP_SPLIT_YEARS))
    six: dict[str, str | int] = {"commodity_desc": "CORN", "year__GE": 2009, "year__LE": 2020}
    refusal = (
        "split_by_year from 2009 to 2020 is 12 years; one call fetches at most 11 years, the "
        "ceiling set for this process (the MCP server starts with 11 by default; "
        "--split-years raises it, up to 20). Nothing was sent. Give a shorter range, e.g. "
        "year__GE=2010 with year__LE=2020."
    )
    text = await mcp_call_text(
        server, "usda_nass_get_data", {"filters": six, "split_by_year": True}
    )
    assert text == f"error: InvalidRequestError: {refusal}"
    with pytest.raises(InvalidRequestError) as python:
        await tasks.get_data_async(six, split_by_year=True)
    assert str(python.value) == refusal
    assert not respx_mock.calls, "refused before any call"
    yearly = replay_fixture("get_counts", "no_match")
    fetched = replay_fixture("api_get", "no_match")
    payload = await mcp_call(
        server,
        "usda_nass_get_data",
        {"filters": {**six, "year__GE": 2010}, "split_by_year": True},
    )
    assert (payload["data"], payload["meta"].get("total")) == ([], None)
    assert payload["meta"]["notes"] == [passed_over_note(range(2010, 2021))]
    sent = [httpx.URL(url).params.get("year") for url in sent_urls(yearly)]
    assert sent == [str(year) for year in range(2010, 2021)]
    assert not fetched.called


# --- the terminal that argparse's text is compared in ---

PLAIN = {"PYTHON_COLORS": "0", "COLUMNS": "100"}
"""No colors, which Python 3.14's argparse adds under ``FORCE_COLOR``, and a width that
keeps the usage line whole (https://github.com/xippios/sdk-usda-nass/issues/73)."""


@pytest.fixture
def plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin ``PLAIN`` for a test that compares argparse's text, whatever terminal the suite
    runs in; argparse reads both when it prints."""
    for name, value in PLAIN.items():
        monkeypatch.setenv(name, value)


# --- get_data of one year: a count of 0 may be a year not yet published ---


UNPUBLISHED_COUNT = (
    "For one ``year``, a zero may be a year without records or one not yet published: "
    "Quick Stats names no release."
)
"""What ``get_data`` says of a count of 0 for one ``year``, which returns an empty result
without the flag and in ``split_by_year``'s ``year`` form, as a year that Quick Stats has
not published counts (https://github.com/xippios/sdk-usda-nass/pull/27)."""


@pytest.mark.anyio
async def test_get_data_says_a_zero_for_one_year_may_be_a_year_not_yet_published() -> None:
    """``get_data`` fetches one period when its filters name one ``year``: its lead, the
    paragraph before ``Args``, and its MCP tool's description name both readings of a
    count of 0 (conventions §4; https://github.com/xippios/sdk-usda-nass/issues/42)."""
    import inspect

    doc = inspect.getdoc(tasks.get_data) or ""
    lead = doc.partition("\n\nArgs:")[0]
    assert UNPUBLISHED_COUNT in " ".join(lead.split())
    tools = {tool.name: tool for tool in await server.list_tools()}
    description = tools["usda_nass_get_data"].description or ""
    assert UNPUBLISHED_COUNT in " ".join(description.split())


# --- what one call spends, and the note of a cut answer of get_data ---


@pytest.mark.anyio
async def test_each_task_with_filters_states_the_most_requests_one_call_spends() -> None:
    """A task that spends more than one request states in its tool's description, the
    docstring before ``Args:``, the most that one call spends, retries counted (conventions
    §8; sdk-core ADR-0061, decision 8), at the client's four attempts a request: one request
    for each of the ten packaged lists that lacks a value (sdk-core ADR-0074, decision 1), then
    the count, the lookup, or the count and the data, and for a split the first count of
    ``year__GE`` alone and two requests a year. The tests
    ``test_a_call_spends_the_requests_that_its_text_states`` and
    ``test_a_split_spends_the_requests_that_its_text_states`` send them."""
    attempts = config.retry.max_attempts
    assert attempts == 4
    lists = len(PACKAGED_PARAMS)
    at_mcp, at_most = (lists + 1 + 2 * years for years in (MCP_SPLIT_YEARS, SPLIT_CEILING))
    assert (lists + 1, lists + 2, at_mcp, at_most) == (11, 12, 33, 51)
    tools = {tool.name: tool for tool in await server.list_tools()}
    for name, bounds in {
        "count_data": [f"{lists + 1} requests in {(lists + 1) * attempts} attempts"],
        "list_param_values": [f"{lists + 1} requests in {(lists + 1) * attempts} attempts"],
        "get_data": [
            f"{lists + 2} requests in {(lists + 2) * attempts} attempts",
            f"{at_mcp} in {at_mcp * attempts} at the MCP server's {MCP_SPLIT_YEARS} years",
            f"{at_most} in {at_most * attempts} at the {SPLIT_CEILING} years",
        ],
    }.items():
        description = " ".join((tools[f"usda_nass_{name}"].description or "").split())
        for bound in bounds:
            assert f"at most {bound}" in description or f"and {bound}" in description, name


CENSUS_FILTERS: dict[str, str | int] = {  # those of api_get/corn_production_census_KY_2012
    "source_desc": "CENSUS",
    "commodity_desc": "CORN",
    "util_practice_desc": "GRAIN",
    "statisticcat_desc": "PRODUCTION",
    "unit_desc": "BU",
    "agg_level_desc": "COUNTY",
    "state_alpha": "KY",
    "year": 2012,
    "domain_desc": "TOTAL",
}


@pytest.mark.anyio
async def test_a_cut_answer_of_get_data_names_the_filters_that_narrow_it(
    replay_fixture: ReplayFixture,
) -> None:
    """``usda_nass_get_data`` keeps the family's bounds and a note of its own that names the
    filters that narrow a query, since the default note promises none (conventions §8;
    sdk-core ADR-0038, decision 3). The tool stays unpaged: a continuation would send its
    count and its data again once the cache's bound is passed, which a year of data can
    pass (sdk-core ADR-0061, decision 9). The server cuts the recorded 117 records of one
    query, fewer than its 200 rows, by its 64 KB, with ``MCP_CAPS`` as the package ships it
    (https://github.com/xippios/sdk-usda-nass/issues/46)."""
    own = tasks.MCP_CAPS["get_data"]
    assert (own.max_rows, own.max_bytes, own.paged) == (200, 65_536, False)
    assert own.note is not None
    for name in ("year", "state_alpha", "agg_level_desc", "statisticcat_desc"):
        assert name in own.note
    counted = replay_fixture("get_counts", "corn_production_census_KY_2012")
    fetched = replay_fixture("api_get", "corn_production_census_KY_2012")
    payload = await mcp_call(server, "usda_nass_get_data", {"filters": CENSUS_FILTERS})
    assert (counted.call_count, fetched.call_count) == (1, 1)
    assert payload["meta"]["total"] == 117
    kept = len(payload["data"])
    assert 0 < kept < 117
    assert payload["note"].startswith(f"showing {kept} of 117 rows")
    assert payload["note"].endswith(own.note)
    assert "offset" not in payload["note"]


# --- what Quick Stats does with filters, each behavior from its recordings of 2026-12-03 or
# 2026-12-27, with a note in docs/upstream/OBSERVED.md
# (https://github.com/xippios/sdk-usda-nass/issues/52) ---


WEEKS_FILTERS: dict[str, str | int] = {  # those of api_get/corn_progress_planted_IA_2024
    "commodity_desc": "CORN",
    "year": 2024,
    "freq_desc": "WEEKLY",
    "statisticcat_desc": "PROGRESS",
    "agg_level_desc": "STATE",
    "state_alpha": "IA",
    "unit_desc": "PCT PLANTED",
}


@pytest.mark.anyio
async def test_upstream_answers_the_data_of_year_ge_with_year_le_as_year_ge_alone(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Characterisation at layer 1: ``api_GET`` reads the pair as ``get_counts`` does. Iowa's
    corn prices from 2023 to 2023 come with those of every year since, 49 records in place of
    the 13 that 2023 holds. The data got the pair in this order alone and no ``year__LT``."""
    route = replay_fixture("api_get", "corn_price_received_IA_year_ge_2023_le_2023")
    records = (await api.api_get({**PRICES_FILTERS, "year__LE": 2023})).payload.data
    assert sent_urls(route)[0].endswith(f"&year__GE=2023&year__LE=2023&format=JSON&key={REDACTED}")
    assert len(records) == 49
    assert {record.year for record in records} == {2023, 2024, 2025, 2026}
    asked_for = [record for record in records if record.year == 2023]
    assert asked_for == recorded_chunk(fixtures_dir, "corn_price_received_IA_2023")


@pytest.mark.anyio
async def test_upstream_holds_the_lower_of_two_bounds_on_week_ending_alone(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Characterisation at layer 1: of two bounds on ``week_ending`` the data holds the lower
    alone, on ``week_ending`` as on ``year``; neither bound was sent alone, so whether
    ``week_ending__LE`` is read at all stays open. Of the eleven recorded weeks, 3 lie
    between the bounds, 6 under the upper alone and 8 over the lower alone, and the answer is
    those 8."""
    replay_fixture("api_get", "corn_progress_planted_IA_2024_week_ending")
    bounds = {"week_ending__GE": "2024-04-20", "week_ending__LE": "2024-05-10"}
    answered = (await api.api_get({**WEEKS_FILTERS, **bounds})).payload.data
    weeks = recorded_chunk(fixtures_dir, "corn_progress_planted_IA_2024")
    dated = [(record, str(record.week_ending)) for record in weeks]
    since = [record for record, day in dated if day >= "2024-04-20"]
    until = [record for record, day in dated if day <= "2024-05-10"]
    both = [record for record in since if record in until]
    assert (len(weeks), len(since), len(until), len(both)) == (11, 8, 6, 3)
    assert answered == since


PRICES_2023: dict[str, str | int] = {  # those of get_counts/corn_price_received_VA_2023, no state
    "commodity_desc": "CORN",
    "statisticcat_desc": "PRICE RECEIVED",
    "domain_desc": "TOTAL",
    "agg_level_desc": "STATE",
    "year": 2023,
}
VIRGINIA_2012: dict[str, str | int] = {  # those of get_counts/corn_VA_2012_state, no commodity
    "agg_level_desc": "STATE",
    "state_alpha": "VA",
    "year": 2012,
}
VA_PRICES, IA_PRICES = "corn_price_received_VA_2023", "corn_price_received_IA_2023"
CORN_VA, SOYBEANS_VA = "corn_VA_2012_state", "soybeans_VA_2012_state"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("filters", "column", "singles", "counts", "given_twice"),
    [
        (
            PRICES_2023,
            "state_alpha",
            {"VA": VA_PRICES, "IA": IA_PRICES},
            [1, 13],
            "corn_price_received_VA_IA_2023",
        ),
        (
            PRICES_2023,
            "state_alpha",
            {"IA": IA_PRICES, "VA": VA_PRICES},
            [13, 1],
            "corn_price_received_IA_VA_2023",
        ),
        (
            VIRGINIA_2012,
            "commodity_desc",
            {"CORN": CORN_VA, "SOYBEANS": SOYBEANS_VA},
            [1972, 1558],
            "corn_soybeans_VA_2012_state",
        ),
    ],
    ids=["VA-IA", "IA-VA", "CORN-SOYBEANS"],
)
async def test_upstream_counts_a_column_given_twice_as_the_sum_of_its_values(
    replay_fixture: ReplayFixture,
    filters: dict[str, str | int],
    column: str,
    singles: dict[str, str],
    counts: list[int],
    given_twice: str,
) -> None:
    """Characterisation at layer 1: a column given twice counts the records of the one value
    and of the other, as alternatives, for ``state_alpha`` and for ``commodity_desc``
    (https://github.com/xippios/sdk-usda-nass/issues/119). Iowa before Virginia counts as
    Virginia before Iowa, an answer that the proxy in front marked as one from its cache, so
    it shows what a caller gets and not that Quick Stats read that order. Each order is a
    case of its own, since core's cache sorts the parameters and would answer the second
    from the first."""
    alone = []
    for value, case in singles.items():
        replay_fixture("get_counts", case, match_params=[column])
        alone.append((await api.get_counts({**filters, column: value})).payload.count)
    route = replay_fixture("get_counts", given_twice, match_params=[column])
    answer = await api.get_counts({**filters, column: list(singles)})
    repeated = "&".join(f"{column}={value}" for value in singles)
    assert f"&{repeated}&" in sent_urls(route)[0]
    assert alone == counts
    assert answer.payload.count == sum(counts)


@pytest.mark.anyio
async def test_upstream_answers_the_records_of_both_values_of_a_column_given_twice(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Characterisation at layer 1: ``api_GET`` reads a column given twice as ``get_counts``
    does. The corn prices of 2023 with Virginia and Iowa are 14 records, as many as the pair
    counts: Virginia's one and Iowa's 13 as they were answered for Iowa alone."""
    route = replay_fixture("api_get", "corn_price_received_VA_IA_2023")
    records = (await api.api_get({**PRICES_2023, "state_alpha": ["VA", "IA"]})).payload.data
    assert "&state_alpha=VA&state_alpha=IA&" in sent_urls(route)[0]
    assert Counter(record.state_alpha for record in records) == {"VA": 1, "IA": 13}
    iowa = [record for record in records if record.state_alpha == "IA"]
    assert iowa == recorded_chunk(fixtures_dir, "corn_price_received_IA_2023")


@pytest.mark.anyio
async def test_upstream_counts_no_corn_yield_of_a_county_outside_the_domain_total(
    replay_fixture: ReplayFixture,
) -> None:
    """Characterisation at layer 1: corn yields by county count 0 under a ``domain_desc``
    other than ``TOTAL``, in any year or state. The reading is that each stands under
    ``TOTAL``; the same filters without ``domain_desc__NE`` were not counted."""
    replay_fixture("get_counts", "corn_yield_county_domain_not_total")
    yields: dict[str, str | int] = {
        "commodity_desc": "CORN",
        "statisticcat_desc": "YIELD",
        "agg_level_desc": "COUNTY",
        "domain_desc__NE": "TOTAL",
    }
    assert (await api.get_counts(yields)).payload.count == 0


@pytest.mark.anyio
async def test_upstream_holds_a_bound_on_load_time(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Characterisation at layer 1: ``load_time__GE=2016-01-01`` keeps, of Virginia's two corn
    areas of 2012, the one loaded in 2018 and not the one loaded in 2015."""
    replay_fixture("api_get", "corn_VA_2012_area_planted_load_time_ge_2016")
    answered = (await api.api_get({**SMALL_FILTERS, "load_time__GE": "2016-01-01"})).payload.data
    without = recorded_chunk(fixtures_dir, "corn_VA_2012_area_planted")
    assert [record.load_time.year for record in without] == [2015, 2018]
    assert answered == without[1:]


@pytest.mark.anyio
@pytest.mark.parametrize("wrapper", ["get_counts", "api_get"])
async def test_upstream_answers_a_malformed_year_with_http_500(
    replay_fixture: ReplayFixture, monkeypatch: pytest.MonkeyPatch, wrapper: str
) -> None:
    """Characterisation at layer 1: ``year=20x2`` is answered with HTTP 500 and a page of HTML
    that says to come back later, by the count and by the data, and not with the count of 0 or
    the HTTP 400 of filters without a record. So the client takes it for an outage and sends
    the request four times before it raises."""

    async def no_wait(seconds: float) -> None:
        """The client's backoff, without its time."""

    monkeypatch.setattr(client, "_sleep", no_wait)
    route = replay_fixture(wrapper, "corn_VA_area_planted_year_20x2")
    with pytest.raises(UpstreamError) as info:
        await getattr(api, wrapper)({**SMALL_FILTERS, "year": "20x2"})
    assert info.value.status == 500
    assert "Please come back later" in (info.value.body or "")
    assert route.call_count == config.retry.max_attempts == 4


async def listed(param: str, filters: dict[str, str | int]) -> list[str]:
    """``get_param_values`` with ``filters`` beside its ``param``, through the wrapper, which
    sends them after ``param``, as the recordings hold them."""
    return (await api.get_param_values(param, filters)).payload


@pytest.mark.anyio
async def test_upstream_narrows_a_list_of_values_by_filters(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Characterisation at layer 1: ``get_param_values``, documented with ``param`` alone,
    reads filters too. ``county_name`` with ``state_alpha=TX`` lists 256 names, those of
    Texas's 254 counties and two for other counties, and not the counties that Kentucky's
    recorded records name and Texas lacks; ``class_desc`` with ``commodity_desc=CATTLE`` lists
    cattle's 48 classes."""
    replay_fixture("get_param_values", "county_name_TX", match_params=["param"])
    replay_fixture("get_param_values", "class_desc_cattle", match_params=["param"])
    texas = await listed("county_name", {"state_alpha": "TX"})
    assert len(texas) == 256
    assert {"HARRIS", "OTHER COUNTIES", "OTHER (COMBINED) COUNTIES"} <= set(texas)
    kentucky = recorded_chunk(fixtures_dir, "corn_production_census_KY_2012")
    assert "BALLARD" in {record.county_name for record in kentucky}
    assert "BALLARD" not in texas
    classes = await listed("class_desc", {"commodity_desc": "CATTLE"})
    assert len(classes) == 48
    assert {"INCL CALVES", "COWS, BEEF"} <= set(classes)


@pytest.mark.anyio
async def test_upstream_lists_no_value_for_filters_that_match_no_record(
    replay_fixture: ReplayFixture,
) -> None:
    """Characterisation at layer 1: for filters that count 0, ``get_param_values`` answers
    HTTP 200 and the empty list under the parameter, and not the HTTP 400 ``no value`` of a
    parameter that it does not know."""
    replay_fixture("get_param_values", "class_desc_no_match")
    replay_fixture("get_counts", "no_match")
    nothing: dict[str, str | int] = {"commodity_desc": "CORN", "year": 1800, "state_alpha": "VA"}
    assert (await api.get_counts(nothing)).payload.count == 0
    assert await listed("class_desc", nothing) == []


@pytest.mark.anyio
async def test_upstream_pads_a_code_in_value_with_spaces(replay_fixture: ReplayFixture) -> None:
    """Characterisation at layer 1: of the 117 counties of the Census answer three are
    withheld, printed ``(D)`` behind 17 spaces in ``Value`` and without a space in ``CV (%)``.
    ``value`` keeps what upstream printed, and neither text reads as a number."""
    replay_fixture("api_get", "corn_production_census_KY_2012")
    records = (await api.api_get(CENSUS_FILTERS)).payload.data
    assert len(records) == 117
    unread = [record for record in records if record.value_number is None]
    assert [(record.value, record.cv_percent) for record in unread] == [(f"{'(D)':>20}", "(D)")] * 3
    assert all(record.cv_percent_number is None for record in unread)
    read = [record for record in records if record.value_number is not None]
    assert all(record.cv_percent_number is not None for record in read)


# --- What the printed codes mean (https://github.com/xippios/sdk-usda-nass/issues/53) ---

GLOSSARY_PAGE = Path(__file__).parents[1] / "docs" / "upstream" / "glossary.md"
"""NASS's Quick Stats Glossary in the snapshot, its PDF's text page by page."""
NOT_PRINTED = ("CV", "GE", "GT", "LE", "LT")
"""The glossary's abbreviations that no record prints in place of a figure: ``CV``, the
column ``CV (%)`` itself, and ``GE``, ``GT``, ``LE`` and ``LT``, four of the operators."""


def glossary_abbreviations() -> dict[str, str]:
    """Each abbreviation of the section Abbreviations of ``docs/upstream/glossary.md`` with
    its words, its lines joined by one space, in the glossary's order:
    ``{"CV": "Coefficient of variation. ...", "D": "Withheld to avoid ...", ...}``."""
    text = GLOSSARY_PAGE.read_text(encoding="utf-8")
    section = text.partition("\nAbbreviations\n")[2].partition("\nAcronyms\n")[0]
    assert section, "the glossary has a section Abbreviations before its Acronyms"
    entries: dict[str, list[str]] = {}
    for line in section.splitlines():
        if entry := re.fullmatch(r"([A-Z]{1,3}) (\S.*)", line.strip()):
            entries[entry[1]] = [entry[2]]
        elif line.strip() and entries:
            entries[list(entries)[-1]].append(line.strip())
    return {code: " ".join(" ".join(words).split()) for code, words in entries.items()}


def test_the_codes_are_the_glossarys_in_its_own_words() -> None:
    """``VALUE_CODES``, written by hand, holds each code of the glossary's Abbreviations that
    a record prints in place of a figure, with the glossary's words, in its order, and the
    glossary lists no other abbreviation but ``NOT_PRINTED``, so a code that the glossary
    adds, drops or rewords fails here (conventions §10; sdk-core ADR-0061, decision 12). The
    notes name the glossary by the title that the page prints."""
    from xippios.usda.nass.models import GLOSSARY_TITLE, VALUE_CODES

    abbreviations = glossary_abbreviations()
    assert list(VALUE_CODES) == ["D", "DU", "H", "L", "NA", "S", "X", "Z"]
    assert {code: abbreviations.get(code) for code in VALUE_CODES} == dict(VALUE_CODES)
    assert [code for code in abbreviations if code not in VALUE_CODES] == list(NOT_PRINTED)
    assert [code for code in abbreviations if code in VALUE_CODES] == list(VALUE_CODES)
    assert VALUE_CODES["D"] == "Withheld to avoid disclosing data for individual operations."
    assert GLOSSARY_TITLE == "Quick Stats Glossary (January 2015)"
    assert f"\n{GLOSSARY_TITLE}\n" in GLOSSARY_PAGE.read_text(encoding="utf-8")


WITHHELD_NOTE = (
    "The Quick Stats Glossary (January 2015) defines (D), printed in value in 3 records and in "
    'cv_percent in 3, as "Withheld to avoid disclosing data for individual operations."'
)
"""The note of the recorded Census answer, whose three withheld counties print ``(D)`` in
``Value`` and in ``CV (%)`` (``docs/upstream/OBSERVED.md``, "A code in Value is padded with
spaces")."""


def test_the_census_answer_says_what_its_code_means(replay_fixture: ReplayFixture) -> None:
    """``get_data`` says in ``meta.notes`` what each code that its records print means, one
    note a code with the fields and the records that print it, in the glossary's words: the
    Census answer prints ``(D)``, behind 17 spaces in ``value`` and alone in ``cv_percent``,
    and the note names it once, unpadded (sdk-core ADR-0067, decision 1). The records keep
    what Quick Stats printed."""
    replay_fixture("get_counts", "corn_production_census_KY_2012")
    replay_fixture("api_get", "corn_production_census_KY_2012")
    result = tasks.get_data(CENSUS_FILTERS)
    assert (len(result.data), result.meta.total) == (117, 117)
    assert result.meta.notes == [WITHHELD_NOTE]
    withheld = [record for record in result.data if record.value_number is None]
    assert [(record.value, record.cv_percent) for record in withheld] == [
        (f"{'(D)':>20}", "(D)")
    ] * 3


@pytest.mark.anyio
async def test_the_note_on_a_code_stands_where_the_tool_cuts_the_records(
    replay_fixture: ReplayFixture,
) -> None:
    """Over MCP the cap of ``usda_nass_get_data`` keeps the records within its 64 KB, fewer
    than the 117 recorded, and the three withheld counties lie past them, while
    ``meta.notes`` keeps the note on ``(D)``: an agent learns that its filters hold a
    withheld figure and what it means, though no record that it is shown prints one."""
    replay_fixture("get_counts", "corn_production_census_KY_2012")
    replay_fixture("api_get", "corn_production_census_KY_2012")
    payload = await mcp_call(server, "usda_nass_get_data", {"filters": CENSUS_FILTERS})
    assert payload["meta"]["notes"] == [WITHHELD_NOTE]
    assert 0 < len(payload["data"]) < 117
    assert all(row["value_number"] is not None for row in payload["data"])


def test_an_answer_without_a_code_carries_no_note(replay_fixture: ReplayFixture) -> None:
    """Iowa's 13 corn prices of 2023 print a number in every ``value`` and nothing in
    ``cv_percent``, and the answer carries no note: an empty ``cv_percent`` is no code, and
    an answer without a code dumps without ``notes``, as before (sdk-core ADR-0067,
    decision 1)."""
    replay_fixture("get_counts", "corn_price_received_IA_2023")
    replay_fixture("api_get", "corn_price_received_IA_2023")
    rest = {key: value for key, value in PRICES_FILTERS.items() if not key.startswith("year")}
    result = tasks.get_data({**rest, "year": 2023})
    assert len(result.data) == 13
    assert all(record.value_number is not None for record in result.data)
    assert {record.cv_percent for record in result.data} == {""}
    assert result.meta.notes == []
    assert "notes" not in result.model_dump(mode="json")["meta"]


def test_a_code_that_the_glossary_lacks_is_named(
    respx_mock: respx.MockRouter, replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """NOT RECORDED: the recorded Census answer changed in memory, the first county's
    ``Value`` printing ``(Q)``, a code that no recording shows and the glossary does not
    define, a form upstream was not seen to send (conventions §10, kind 4). Its note names
    the code and the records that print it and says that the glossary does not define it,
    before the note on ``(D)``, in the order that the records first print them, and the
    answer is not withheld (sdk-core ADR-0067, decision 1)."""
    replay_fixture("get_counts", "corn_production_census_KY_2012")
    recorded = load_fixture(fixtures_dir / "api_get" / "corn_production_census_KY_2012.json")
    body = json.loads(recorded.response.body)
    body["data"][0]["Value"] = "(Q)"
    respx_mock.get(f"{BASE_URL}/api_GET/").mock(
        return_value=httpx.Response(recorded.response.status, json=body)
    )
    result = tasks.get_data(CENSUS_FILTERS)
    assert (len(result.data), result.data[0].value) == (117, "(Q)")
    assert result.meta.notes == [
        "The Quick Stats Glossary (January 2015) does not define (Q), printed in value in 1 "
        "record.",
        WITHHELD_NOTE,
    ]


def test_a_split_says_what_the_codes_of_its_years_mean(replay_fixture: ReplayFixture) -> None:
    """``split_by_year`` over the one year 2012, as ``year__GE`` with ``year__LE``, counts and
    fetches it with ``year=2012``, the query of the Census recordings, and its answer says
    what ``(D)`` means as one call's does (sdk-core ADR-0067, decision 1)."""
    replay_fixture("get_counts", "corn_production_census_KY_2012")
    replay_fixture("api_get", "corn_production_census_KY_2012")
    rest = {key: value for key, value in CENSUS_FILTERS.items() if key != "year"}
    result = tasks.get_data({**rest, "year__GE": 2012, "year__LE": 2012}, split_by_year=True)
    assert (len(result.data), result.meta.total) == (117, None)
    assert result.meta.notes == [WITHHELD_NOTE]


def field_docstrings() -> dict[str, str]:
    """Each field of the classes of ``models.py`` with the string below it, its docstring."""
    from xippios.usda.nass import models

    tree = ast.parse(Path(models.__file__).read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for cls in (node for node in tree.body if isinstance(node, ast.ClassDef)):
        for field, after in zip(cls.body, cls.body[1:], strict=False):
            if (
                isinstance(field, ast.AnnAssign)
                and isinstance(field.target, ast.Name)
                and isinstance(after, ast.Expr)
                and isinstance(after.value, ast.Constant)
                and isinstance(after.value.value, str)
            ):
                found[field.target.id] = after.value.value
    return found


def recorded_codes() -> set[str]:
    """Each code that a recorded answer of ``api_GET`` prints in ``Value`` or ``CV (%)`` in
    place of a figure, its white space stripped, read from the recordings under
    ``tests/fixtures/api_get/`` that answered HTTP 200: ``{"(D)"}``."""
    codes: set[str] = set()
    for path in sorted((Path(__file__).parent / "fixtures" / "api_get").glob("*.json")):
        recorded = load_fixture(path)
        if recorded.response.status != 200:
            continue
        for row in json.loads(recorded.response.body)["data"]:
            for printed in (row["Value"], row["CV (%)"]):
                if printed.strip() and parse_decimal(printed) is None:
                    codes.add(printed.strip())
    return codes


def test_the_printed_fields_say_what_the_recorded_code_means() -> None:
    """The docstrings of ``value``, ``value_number``, ``cv_percent`` and
    ``cv_percent_number`` name each code that the recordings print in place of a figure,
    ``(D)`` alone, with what it means in the words of the Quick Stats Glossary that
    ``VALUE_CODES`` holds, and say that ``VALUE_CODES`` holds the glossary's codes and that
    an answer of ``get_data`` says in ``meta.notes`` what each code that its records print
    means (https://github.com/xippios/sdk-usda-nass/issues/53). A code that these docstrings
    or the record's give is one that the recordings print, so that none says more than was
    recorded."""
    from xippios.usda.nass.models import VALUE_CODES

    recorded = recorded_codes()
    assert recorded == {"(D)"}
    fields = field_docstrings()
    computed = QuickStatsRecord.model_computed_fields
    docstrings = {
        "value": fields.get("value"),
        "value_number": computed["value_number"].description,
        "cv_percent": fields.get("cv_percent"),
        "cv_percent_number": computed["cv_percent_number"].description,
    }
    for name, docstring in docstrings.items():
        flat = " ".join((docstring or "").replace("``", "").split())
        for code in sorted(recorded):
            assert code in flat, (name, code)
            assert VALUE_CODES[code.strip("()")] in flat, (name, code)
        for words in ("VALUE_CODES", "Quick Stats Glossary", "get_data", "meta.notes"):
            assert words in flat, (name, words)
    given = [*docstrings.values(), QuickStatsRecord.__doc__]
    named = {code for text in given for code in re.findall(r"\([A-Z]{1,2}\)", text or "")}
    assert named <= recorded


# --- One filter a column and a whole year (https://github.com/xippios/sdk-usda-nass/issues/45) ---

ONE_OF_TWO = (
    "Quick Stats keeps one of two bounds on year and one of two on week_ending, and the "
    "package, by a rule of its own, sends no two filters on one column."
)
"""Why two filters on one column are refused: what the recordings show of ``year`` and of
``week_ending`` (``docs/upstream/OBSERVED.md``, "One bound on year a query" and "Two bounds
on week_ending"), and on every other column the package's rule alone, since no two different
keys on one column were sent but those on ``year`` and ``week_ending``, and the two columns
given twice, ``state_alpha`` and ``commodity_desc``, were each given under one key ("A column
given twice")."""
A_RANGE_OF_YEARS = (
    "For a range of years, call get_data with split_by_year=True (over MCP, the tool "
    "usda_nass_get_data), or make one call for each year with year alone."
)
"""What the refusal of two filters on ``year`` names in their place."""
OPERATORS_LISTED = "use one of __LE, __LT, __GT, __GE, __LIKE, __NOT_LIKE, __NE"


def two_filters(first: str, second: str, column: str) -> str:
    """The refusal of ``first`` and ``second``, two filters on ``column``, before a request."""
    advice = A_RANGE_OF_YEARS if column == "year" else f"Give one filter on {column!r}."
    return (
        f"{first!r} and {second!r} are two filters on the column {column!r}. Nothing was "
        f"sent. {ONE_OF_TWO} {advice}"
    )


def not_a_year(key: str, value: object) -> str:
    """The refusal of a ``year`` filter whose value is no whole year, before a request."""
    return (
        f"{key}={value!r} is not a whole year. Nothing was sent. Give the year in digits, "
        f"e.g. {key}=2012."
    )


def a_list_on_an_operator(key: str, column: str) -> str:
    """The refusal of a list of values under ``key``, ``column`` with an operator. Its advice
    holds under every operator, ``__NE`` among them, whose list names the values not wanted."""
    return (
        f"{key!r} is given a list, and a key with an operator takes one value. Nothing was "
        f"sent. Give one value, or give {column!r} without an operator the list of the values "
        "whose records you want."
    )


def a_list_of_years(key: str) -> str:
    """The refusal of a list of values under ``key``, a filter on ``year``. Its advice names
    the years wanted, since the list under ``year__NE`` names the others."""
    return (
        f"{key!r} is given a list, and a filter on 'year' takes one value. Nothing was sent. "
        "Make one call for each year whose records you want, with year alone, or for a range "
        "of years give get_data year__GE, year__LE and split_by_year=True (over MCP, the tool "
        "usda_nass_get_data)."
    )


def no_value_at_all(key: str) -> str:
    """The refusal of an empty list under ``key``, which names no value, before a request."""
    return (
        f"{key!r} is given an empty list, which names no value. Nothing was sent. Give one "
        f"value or more, or leave {key!r} out to get every value of the column."
    )


TWO_ON_A_COLUMN: list[tuple[dict[str, str | int], tuple[str, str, str]]] = [
    ({"year__GE": 2023, "year__LE": 2024}, ("year__GE", "year__LE", "year")),
    ({"year__LE": 2024, "year__GE": 2023}, ("year__LE", "year__GE", "year")),
    ({"year__GE": 2023, "year__LT": 2025}, ("year__GE", "year__LT", "year")),
    ({"year": 2023, "year__NE": 2020}, ("year", "year__NE", "year")),
    (
        {"week_ending__GE": "2024-04-20", "week_ending__LE": "2024-05-10"},
        ("week_ending__GE", "week_ending__LE", "week_ending"),
    ),
    (
        {"short_desc__LIKE": "CORN%", "short_desc__NOT_LIKE": "%GRAIN%"},
        ("short_desc__LIKE", "short_desc__NOT_LIKE", "short_desc"),
    ),
]
"""Two filters on one column, each pair the inputs of the test, not answers from Quick Stats:
the two bounds on ``year`` and on ``week_ending`` that the recordings show one of kept, in
either order, and pairs that no recording shows, a bare key beside a comparison and the two
patterns of ``short_desc``."""


@pytest.mark.parametrize(("pair", "named"), TWO_ON_A_COLUMN)
@pytest.mark.parametrize("task", [tasks.count_data, tasks.get_data], ids=["count", "data"])
def test_two_filters_on_one_column_are_refused_before_any_call(
    respx_mock: respx.MockRouter,
    task: Callable[[dict[str, str | int]], object],
    pair: dict[str, str | int],
    named: tuple[str, str, str],
) -> None:
    """Quick Stats keeps one of two bounds on ``year`` and on ``week_ending``, so the count
    and the data, without ``split_by_year``, answered for another range than the one asked
    for. Two keys on one column are refused before a request, whatever their operators, and
    the refusal says what was recorded and no more; on ``year`` it names the split and one
    call for each year (https://github.com/xippios/sdk-usda-nass/issues/45). No route is
    mounted, so a request would fail loudly."""
    with pytest.raises(InvalidRequestError) as info:
        task({"commodity_desc": "CORN", "state_alpha": "IA", **pair})
    assert not isinstance(info.value, QueryTooLarge | UnknownCode)
    assert str(info.value) == two_filters(*named)
    assert status_for(info.value) == 422
    assert not respx_mock.calls


def test_split_by_year_reads_its_year_filters_and_refuses_two_on_another_column(
    respx_mock: respx.MockRouter,
) -> None:
    """``split_by_year`` takes ``year__GE`` with ``year__LE`` and reads them itself, so they
    are not refused as two filters, while two bounds on ``week_ending`` beside them still
    are, since each year's query would carry them both. No route is mounted."""
    weeks = {name: WEEKS_FILTERS[name] for name in WEEKS_FILTERS if name != "year"}
    filters: dict[str, str | int] = {
        **weeks,
        "year__GE": 2023,
        "year__LE": 2024,
        "week_ending__GE": "2024-04-20",
        "week_ending__LE": "2024-05-10",
    }
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data(filters, split_by_year=True)
    assert str(info.value) == two_filters("week_ending__GE", "week_ending__LE", "week_ending")
    assert not respx_mock.calls


def test_the_keys_are_checked_before_the_columns_and_the_columns_before_the_values(
    respx_mock: respx.MockRouter,
) -> None:
    """One refusal names the first problem it finds (conventions §5): an unknown column
    before two filters on one column, and two filters on one column before an unknown value
    of a packaged list or a year that is no whole year."""
    bounds: dict[str, str | int] = {
        "week_ending__GE": "2024-04-20",
        "week_ending__LE": "2024-05-10",
    }
    with pytest.raises(InvalidRequestError) as unknown:
        tasks.count_data({**bounds, "comodity_desc": "CORN"})
    assert str(unknown.value) == UNKNOWN_COLUMN
    for value in ({"state_alpha": "XX"}, {"year": "20x2"}):
        with pytest.raises(InvalidRequestError) as two:
            tasks.count_data({**value, **bounds})
        assert not isinstance(two.value, UnknownCode)
        assert str(two.value) == two_filters("week_ending__GE", "week_ending__LE", "week_ending")
    assert not respx_mock.calls


NOT_WHOLE_YEARS: list[tuple[str, str | int]] = [
    ("year", "20x2"),
    ("year__GE", "2O22"),
    ("year__LE", "2012.0"),
    ("year__NE", " 2012"),
    ("year__GT", -2012),
    ("year__LT", ""),
]
"""A ``year`` that is no whole year, bare or with each of the five comparisons; each value is
an input of the test, not an answer from Quick Stats. Quick Stats answered ``year=20x2`` with
HTTP 500 and the page of an outage (``docs/upstream/OBSERVED.md``, "A malformed year: HTTP
500"), which a caller cannot tell from an outage."""


@pytest.mark.parametrize(("key", "value"), NOT_WHOLE_YEARS)
@pytest.mark.parametrize("task", [tasks.count_data, tasks.get_data], ids=["count", "data"])
def test_a_year_that_is_no_whole_year_is_refused_before_any_call(
    respx_mock: respx.MockRouter,
    task: Callable[[dict[str, str | int]], object],
    key: str,
    value: str | int,
) -> None:
    """``year=20x2`` was sent four times and raised ``UpstreamError`` with a page of HTML; a
    ``year``, bare or with a comparison, that is no whole year is refused before a request
    now (https://github.com/xippios/sdk-usda-nass/issues/45). No route is mounted."""
    with pytest.raises(InvalidRequestError) as info:
        task(
            {**SMALL_FILTERS, key: value}
            if key == "year"
            else {"commodity_desc": "CORN", key: value}
        )
    assert str(info.value) == not_a_year(key, value)
    assert status_for(info.value) == 422
    assert not respx_mock.calls


@pytest.mark.parametrize("key", ["year", "year__GE"])
def test_split_by_year_refuses_a_bound_that_is_no_whole_year_before_any_call(
    respx_mock: respx.MockRouter, key: str
) -> None:
    """The split reads its bounds as years, so it meets the same refusal first."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"commodity_desc": "CORN", key: "20x2"}, split_by_year=True)
    assert str(info.value) == not_a_year(key, "20x2")
    assert not respx_mock.calls


def test_a_year_in_digits_and_a_pattern_on_year_are_sent_as_given(
    replay_fixture: ReplayFixture,
) -> None:
    """A whole year as text and a pattern of ``__LIKE`` pass the check and are sent as the
    caller gave them; a pattern is no comparison, so it is not read as a year."""
    # get_counts/corn_VA_since_2012 answers each query: the test asserts what is sent and
    # that the count is read, not what Quick Stats counts for it (conventions §10, kind 3).
    route = replay_fixture("get_counts", "corn_VA_since_2012")
    for key, value in (("year", "2012"), ("year__LIKE", "201%"), ("year__NOT_LIKE", "19%")):
        assert tasks.count_data({"commodity_desc": "CORN", key: value}).data == 22345
        assert sent_query(route)[key] == value


@pytest.mark.parametrize("key", ["year__", "state_alpha__"])
def test_a_key_with_no_operator_after_its_underscores_is_refused_before_any_call(
    respx_mock: respx.MockRouter, key: str
) -> None:
    """``year__`` and ``state_alpha__`` were sent as given, and ``state_alpha__=XX`` passed
    the check of its packaged list: a key with ``__`` and no operator after it is refused
    like an unknown operator (https://github.com/xippios/sdk-usda-nass/issues/117)."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data({"commodity_desc": "CORN", key: "XX" if key == "state_alpha__" else 2012})
    assert not isinstance(info.value, UnknownCode)
    assert (
        str(info.value) == f"{key!r}: no operator after '__'; {OPERATORS_LISTED}. Nothing was sent."
    )
    assert not respx_mock.calls


REFUSED_EVERYWHERE: list[tuple[str, dict[str, object], str]] = [
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "year__GE": 2023, "year__LE": 2024}},
        two_filters("year__GE", "year__LE", "year"),
    ),
    (
        "get_data",
        {"filters": {"commodity_desc": "CORN", "year__LE": 2024, "year__GE": 2023}},
        two_filters("year__LE", "year__GE", "year"),
    ),
    (
        "get_data",
        {
            "filters": {
                "commodity_desc": "CORN",
                "year": 2024,
                "week_ending__GE": "2024-04-20",
                "week_ending__LE": "2024-05-10",
            },
            "split_by_year": True,
        },
        two_filters("week_ending__GE", "week_ending__LE", "week_ending"),
    ),
    ("count_data", {"filters": {**SMALL_FILTERS, "year": "20x2"}}, not_a_year("year", "20x2")),
    ("get_data", {"filters": {**SMALL_FILTERS, "year": "20x2"}}, not_a_year("year", "20x2")),
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "year__": 2012}},
        f"'year__': no operator after '__'; {OPERATORS_LISTED}. Nothing was sent.",
    ),
    (
        "list_param_values",
        {"param": "class_desc", "filters": {"year__GE": 2023, "year__LE": 2024}},
        two_filters("year__GE", "year__LE", "year"),
    ),
    (
        "list_param_values",
        {"param": "class_desc", "filters": {"commodity_desc": "CATTLE", "year": "20x2"}},
        not_a_year("year", "20x2"),
    ),
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "state_alpha__NE": ["VA", "IA"]}},
        a_list_on_an_operator("state_alpha__NE", "state_alpha"),
    ),
    (
        "get_data",
        {"filters": {"commodity_desc": "CORN", "county_name__LIKE": ["A%"]}},
        a_list_on_an_operator("county_name__LIKE", "county_name"),
    ),
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "year": [2012, 2013]}},
        a_list_of_years("year"),
    ),
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "year__NE": [2012, 2013]}},
        a_list_of_years("year__NE"),
    ),
    (
        "get_data",
        {"filters": {"commodity_desc": "CORN", "year__GE": [2012]}, "split_by_year": True},
        a_list_of_years("year__GE"),
    ),
    (
        "list_param_values",
        {"param": "class_desc", "filters": {"year__LIKE": ["201%", "202%"]}},
        a_list_of_years("year__LIKE"),
    ),
    (
        "count_data",
        {"filters": {"commodity_desc": "CORN", "county_name": []}},
        no_value_at_all("county_name"),
    ),
]
"""Each refusal of two filters on one column, of a year that is no whole year, of a key with
no operator after its ``__`` and of a list of values that no recording shows Quick Stats
reading or that names none, as each adapter takes its arguments, with its message; the
filters are inputs of the test, not answers from Quick Stats."""


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("task", "arguments", "refusal"),
    REFUSED_EVERYWHERE,
    ids=[
        "count-two-years",
        "data-two-years",
        "split-two-weeks",
        "count-not-a-year",
        "data-not-a-year",
        "count-no-operator",
        "list-two-years",
        "list-not-a-year",
        "count-several-under-an-operator",
        "data-several-under-an-operator",
        "count-several-years",
        "count-several-years-left-out",
        "split-several-years",
        "list-several-years",
        "count-no-value",
    ],
)
async def test_each_refusal_reaches_python_mcp_and_http_with_nothing_sent(
    respx_mock: respx.MockRouter, task: str, arguments: dict[str, object], refusal: str
) -> None:
    """A Python caller gets ``InvalidRequestError``, an agent its text and an HTTP caller
    status 422 with it, and none of them sends a request: no route is mounted. The route of
    ``list_param_values`` is a ``POST`` now, since it takes ``filters``."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**arguments)
    assert str(info.value) == refusal
    text = await mcp_call_text(server, f"usda_nass_{task}", arguments)
    assert text == f"error: InvalidRequestError: {refusal}"
    app = FastAPI()
    app.include_router(router)
    refused = TestClient(app).post(f"/usda-nass/{task}", json=arguments)
    assert refused.status_code == 422
    assert refused.json()["title"] == "InvalidRequestError"
    assert refused.json()["detail"] == refusal
    assert not respx_mock.calls


# --- A list of values for one column (https://github.com/xippios/sdk-usda-nass/issues/119) ---

TWO_STATES: Filters = {**PRICES_2023, "state_alpha": ["VA", "IA"]}
"""The filters of ``corn_price_received_VA_IA_2023``, of ``get_counts`` and of ``api_get``."""


@pytest.mark.anyio
async def test_a_list_of_values_counts_the_sum_of_its_values_from_python_mcp_and_http(
    replay_fixture: ReplayFixture,
) -> None:
    """Corn prices of 2023 count 1 for Virginia, 13 for Iowa and 14 for the list of the two,
    each count from its recording. The list is sent as Quick Stats' parameter repeated, its
    values in the caller's order, and ``meta.request`` holds it as given. The client keeps
    the count, so the tool and the route read it with no further request."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    singles = []
    for state, case in (("VA", VA_PRICES), ("IA", IA_PRICES)):
        replay_fixture("get_counts", case, match_params=["state_alpha"])
        singles.append(tasks.count_data({**PRICES_2023, "state_alpha": state}).data)
    route = replay_fixture(
        "get_counts", "corn_price_received_VA_IA_2023", match_params=["state_alpha"]
    )
    result = tasks.count_data(TWO_STATES)
    assert singles == [1, 13]
    assert result.data == result.meta.total == sum(singles)
    assert result.meta.request == TWO_STATES
    assert "&state_alpha=VA&state_alpha=IA&" in sent_urls(route)[0]
    over_mcp = await mcp_call(server, "usda_nass_count_data", {"filters": TWO_STATES})
    app = FastAPI()
    app.include_router(router)
    over_http = TestClient(app).post("/usda-nass/count_data", json={"filters": TWO_STATES})
    assert over_http.status_code == 200, over_http.text
    for payload in (over_mcp, over_http.json()):
        assert payload["data"] == 14
        assert payload["meta"]["request"] == TWO_STATES
    assert route.call_count == 1


@pytest.mark.anyio
async def test_a_list_of_values_answers_the_records_of_each_from_python_and_mcp(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """The records of the list of Virginia and Iowa are Virginia's one and Iowa's 13, the
    count and the data each from its recording for the two."""
    counted = replay_fixture("get_counts", "corn_price_received_VA_IA_2023")
    fetched = replay_fixture("api_get", "corn_price_received_VA_IA_2023")
    result = tasks.get_data(TWO_STATES)
    assert Counter(record.state_alpha for record in result.data) == {"VA": 1, "IA": 13}
    iowa = [record for record in result.data if record.state_alpha == "IA"]
    assert iowa == recorded_chunk(fixtures_dir, "corn_price_received_IA_2023")
    assert result.meta.total == 14
    assert result.meta.request == TWO_STATES
    payload = await mcp_call(server, "usda_nass_get_data", {"filters": TWO_STATES})
    assert Counter(row["state_alpha"] for row in payload["data"]) == {"VA": 1, "IA": 13}
    assert (counted.call_count, fetched.call_count) == (1, 1)


@pytest.mark.anyio
async def test_a_split_by_year_sends_the_list_with_each_year(
    replay_fixture: ReplayFixture,
) -> None:
    """A split replaces the filters on ``year`` alone, so every yearly count and fetch
    carries both states. The answers were recorded for Iowa: the test asserts only what was
    sent (conventions §10, kind 3)."""
    routes = mount_ia_split(replay_fixture)
    filters = {**IA_FILTERS, "state_alpha": ["VA", "IA"]}
    arguments = {"filters": filters, "split_by_year": True}
    payload = await mcp_call(server, "usda_nass_get_data", arguments)
    assert payload["meta"]["request"] == {**filters, "split_by_year": True}
    for name, route in routes.items():
        assert route.call_count == 1, name
        assert "state_alpha=VA&state_alpha=IA&year=" in sent_urls(route)[0], name


@pytest.mark.anyio
async def test_list_param_values_sends_a_list_of_values_beside_param(
    replay_fixture: ReplayFixture,
) -> None:
    """``filters`` of the lookup takes what ``count_data`` takes. No recording shows what
    Quick Stats lists beside a column given twice: ``get_param_values/class_desc_cattle``,
    recorded for cattle alone, answers, and the test asserts only what was sent
    (conventions §10, kind 3)."""
    route = replay_fixture("get_param_values", "class_desc_cattle")
    filters = {"commodity_desc": ["CATTLE", "HOGS"]}
    arguments = {"param": "class_desc", "filters": filters}
    payload = await mcp_call(server, "usda_nass_list_param_values", arguments)
    assert payload["meta"]["request"] == {"param": "class_desc", **filters}
    assert "?param=class_desc&commodity_desc=CATTLE&commodity_desc=HOGS&" in sent_urls(route)[0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("column", "values", "refused"),
    [
        ("state_alpha", ["VA", "XX"], "XX"),
        ("commodity_desc", ["CORNN", "SOYBEANS"], "CORNN"),
        ("state_alpha", ["VA", 51], 51),
    ],
    ids=["unknown", "misspelled", "integer"],
)
async def test_each_value_of_a_list_is_checked_as_a_single_one_is(
    respx_mock: respx.MockRouter, column: str, values: list[str | int], refused: str | int
) -> None:
    """A list for a packaged parameter is refused for its first value that Quick Stats' own
    list lacks too, word for word as that value alone is, to a Python caller and to an agent.
    The list is read once, by the first call, and a whole number reads none. Each value is an
    input of the test, not an answer from Quick Stats."""
    lists = serve_lists(respx_mock)
    with pytest.raises(InvalidRequestError):  # reads the list, which the calls below find kept
        tasks.count_data({column: refused})
    assert lists_read(lists) == ([column] if isinstance(refused, str) else [])
    sent = len(respx_mock.calls)
    with pytest.raises(InvalidRequestError) as in_a_list:
        tasks.count_data({column: values})
    with pytest.raises(InvalidRequestError) as alone:
        tasks.count_data({column: refused})
    assert type(in_a_list.value) is type(alone.value)
    assert str(in_a_list.value) == str(alone.value)
    texts = [
        await mcp_call_text(server, "usda_nass_get_data", {"filters": {column: given}})
        for given in (values, refused)
    ]
    assert texts[0] == texts[1]
    assert len(respx_mock.calls) == sent


def test_an_empty_list_for_a_packaged_parameter_is_refused_by_cores_check(
    respx_mock: respx.MockRouter,
) -> None:
    """An empty list sends no parameter, so it would count what no filter on the column
    counts. Core's check refuses it for a packaged parameter, naming what the list holds."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data({"commodity_desc": "CORN", "state_alpha": []})
    assert not isinstance(info.value, UnknownCode)
    assert str(info.value).startswith("state_alpha lists no code: ")
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


def test_several_values_are_checked_and_sent_as_a_list_of_the_packages_own() -> None:
    """A tuple is several values as a list is, and what the caller does to a list after the
    call changes no ``meta.request``."""
    given = ["VA", "ia"]
    checked = validate_filters({"state_alpha": given, "county_name": ("ADAMS", "ALLEN")})
    given.append("XX")
    assert checked == {"state_alpha": ["VA", "ia"], "county_name": ["ADAMS", "ALLEN"]}


def no_value(key: str, value: object) -> str:
    """The refusal of ``value``, no text and no whole number, as one value of ``key``."""
    return (
        f"{key}={value!r} is not a text or a whole number. Nothing was sent. Give a text or a "
        "whole number, or for a column without an operator, year apart, a list of them."
    )


def no_code(param: str, number: int | None = None) -> str:
    """The refusal of ``number`` for a packaged parameter, or of an empty list for none, before a
    request: core's words, then the pointer to the list and, for a number, the reason."""
    packaged = PackagedList.load(PACKAGE, param)
    takes = (
        f"text codes of the packaged {param} list (fetched {packaged.fetched:%Y-%m-%d}), such as "
        f"{packaged.records[0][param]}. Nothing was sent. list_param_values({param!r}) lists the "
        "known values (over MCP, the tool usda_nass_list_param_values)."
    )
    if number is None:
        return f"{param} lists no code: it takes one or more {takes}"
    return f"{number} is not a text code: {param} takes the {takes} {WHY_REFUSED}"


@pytest.mark.parametrize(
    ("key", "value", "refusal"),
    [
        ("county_name", b"ADAMS", no_value("county_name", b"ADAMS")),
        ("county_name__LIKE", b"ADAMS%", no_value("county_name__LIKE", b"ADAMS%")),
        ("county_name", bytearray(b"ADAMS"), no_value("county_name", bytearray(b"ADAMS"))),
        ("county_code", range(1, 4), no_value("county_code", range(1, 4))),
        ("county_name", ["ADAMS", b"ALLEN"], no_value("county_name", b"ALLEN")),
        ("county_name", [["ADAMS", "ALLEN"]], no_value("county_name", ["ADAMS", "ALLEN"])),
        ("state_alpha", b"VA", no_value("state_alpha", b"VA")),
        ("year", b"2012", not_a_year("year", b"2012")),
    ],
    ids=[
        "bytes",
        "bytes-under-an-operator",
        "bytearray",
        "range",
        "bytes-in-a-list",
        "list-in-a-list",
        "bytes-for-a-packaged-parameter",
        "bytes-for-a-year",
    ],
)
def test_a_sequence_that_is_no_list_is_refused_and_never_read_as_several_values(
    respx_mock: respx.MockRouter, key: str, value: Any, refusal: str
) -> None:
    """Python counts ``bytes`` and a ``range`` among the sequences of integers, so ``b"ADAMS"``
    would be asked for as the five codes of its letters. Several values are a list or a tuple,
    each a text or a whole number, and another sequence is one value of the wrong kind, which
    ``year`` alone refuses in words of its own. JSON holds no such value, so the refusal is a
    Python caller's alone, and no route is mounted."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data({key: value})
    assert str(info.value) == refusal
    assert not respx_mock.calls


# --- The kinds of a value (https://github.com/xippios/sdk-usda-nass/issues/160) ---

OTHER_KINDS: dict[str, Any] = {
    "none": None,
    "float": 1.5,
    "whole-float": 2012.0,
    "bool": True,
    "set": {"ADAMS"},
    "frozenset": frozenset({"ADAMS"}),
    "mapping": {"ADAMS": 1},
    "decimal": Decimal("1.5"),
    "time": time(15, 8),
}
"""Values of the kinds that ``Filters`` does not declare, each an input of the test, not an
answer from Quick Stats. A call from Python alone can give one. ``None`` went out as an empty
parameter, while ``meta.request`` left the filter out, a bool as ``true`` and each of the others
as Python prints it."""


@pytest.mark.parametrize("value", OTHER_KINDS.values(), ids=OTHER_KINDS)
@pytest.mark.parametrize(
    ("key", "in_a_list"),
    [
        ("county_name", False),
        ("county_name", True),
        ("state_alpha", False),
        ("state_alpha", True),
        ("county_name__LIKE", False),
    ],
    ids=["column", "column-list", "packaged", "packaged-list", "operator"],
)
def test_a_value_of_another_kind_is_refused_before_any_call(
    respx_mock: respx.MockRouter, key: str, in_a_list: bool, value: Any
) -> None:
    """Each of the three tasks refuses a value that is no text, no whole number and no date, in
    the same words on a column of a packaged list as on another, alone and behind a good value
    of a list. No route is mounted."""
    filters = {"commodity_desc": "CORN", key: ["VA", value] if in_a_list else value}
    for call in (
        lambda: tasks.count_data(filters),
        lambda: tasks.get_data(filters),
        lambda: tasks.list_param_values("class_desc", filters=filters),
    ):
        with pytest.raises(InvalidRequestError) as info:
            call()
        assert not isinstance(info.value, UnknownCode)
        assert str(info.value) == no_value(key, value)
        assert status_for(info.value) == 422
    assert not respx_mock.calls


@pytest.mark.parametrize("value", OTHER_KINDS.values(), ids=OTHER_KINDS)
def test_a_value_of_another_kind_is_refused_on_every_column_with_every_operator(
    value: Any,
) -> None:
    """Each of the 39 columns, bare and with each of the seven operators, refuses the kind
    alike. ``year``, bare or with a comparison, keeps its own words, which name the one form
    that it takes."""
    for column in columns():
        for operator in ("", *OPERATORS):
            key = f"{column.column_label}__{operator}" if operator else column.column_label
            a_year = column.column_label == "year" and "LIKE" not in operator
            with pytest.raises(InvalidRequestError) as info:
                validate_filters({key: value})
            assert str(info.value) == (not_a_year if a_year else no_value)(key, value)


def test_a_decimal_whose_text_is_a_year_is_refused_as_no_whole_number(
    respx_mock: respx.MockRouter,
) -> None:
    """``Decimal("2012")`` was sent for ``year``, since its text holds digits alone. It is
    neither a text nor a whole number, as on every other column. No route is mounted."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data({"commodity_desc": "CORN", "year": cast(Any, Decimal("2012"))})
    assert str(info.value) == no_value("year", Decimal("2012"))
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("filters", "refusal"),
    [
        ({"county_name": None}, no_value("county_name", None)),
        ({"commodity_desc": ["CORN", None]}, no_value("commodity_desc", None)),
        ({"year": "20x2"}, not_a_year("year", "20x2")),
        ({"year__GE": [2012]}, a_list_of_years("year__GE")),
        ({"county_name__LIKE": ["A%"]}, a_list_on_an_operator("county_name__LIKE", "county_name")),
        ({"county_name": []}, no_value_at_all("county_name")),
        ({"commodity_desc": []}, no_code("commodity_desc")),
        ({"commodity_desc": 11}, no_code("commodity_desc", 11)),
        ({"commodity_desc": ["CORNN", 11]}, no_code("commodity_desc", 11)),
        ({"comodity_desc": "CORN"}, UNKNOWN_COLUMN),
        ({"state_alpha__IS": "VA"}, "'state_alpha__IS': unknown operator 'IS'; "),
        ({"state_alpha__NE": "VA"}, two_filters("state_alpha", "state_alpha__NE", "state_alpha")),
    ],
    ids=[
        "kind",
        "kind-in-a-list",
        "year",
        "years",
        "several-under-an-operator",
        "no-value",
        "no-value-of-a-packaged-list",
        "integer",
        "integer-in-a-list",
        "column",
        "operator",
        "two-filters",
    ],
)
@pytest.mark.parametrize("task", ["count_data", "get_data", "list_param_values"])
def test_a_refusal_that_needs_no_list_comes_before_the_first_look_up(
    respx_mock: respx.MockRouter, task: str, filters: dict[str, Any], refusal: str
) -> None:
    """``state_alpha=XX``, which stands first in the call, would be looked up by a request for
    its list. A refusal that needs no list of Quick Stats' comes before it in each of the three
    tasks, an empty list and a whole number for a second packaged parameter among them
    (https://github.com/xippios/sdk-usda-nass/issues/174), so that ``Nothing was sent.`` is
    true. These two are held to their last words, since the comparison with the packaged list
    would refuse the number too, without the pointer to the list and the reason. No route is
    mounted, so a request would fail loudly."""
    with pytest.raises(InvalidRequestError) as info:
        with_filters(task, {"state_alpha": "XX", **filters})
    assert not isinstance(info.value, UnknownCode)
    assert str(info.value).startswith(refusal)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("years", "named"),
    [
        ({"year__LE": 2012}, "year filters given: year__LE"),
        ({"year__GE": 2023, "year__LE": 2020}, "a range without a year"),
        ({"year__GE": 9998, "year__LE": 9999}, "is past the current UTC year"),
        ({"year__GE": 2000, "year__LE": 2020}, "is 21 years; one call fetches at most 20"),
    ],
    ids=["unbounded", "no-year", "future", "ceiling"],
)
def test_a_split_is_refused_for_its_years_before_the_first_look_up(
    respx_mock: respx.MockRouter, years: dict[str, str | int], named: str
) -> None:
    """The four refusals of a split that need no count come before ``state_alpha=XX`` is looked
    up, so that ``Nothing was sent.`` is true. No route is mounted."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"state_alpha": "XX", **years}, split_by_year=True)
    assert not isinstance(info.value, UnknownCode)
    assert named in str(info.value)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


def test_a_date_under_load_time_is_answered_as_its_text_is(replay_fixture: ReplayFixture) -> None:
    """A date passes beside the texts and the whole numbers: ``load_time__GE`` is asked for from
    the day on, and the same call with the text sends nothing more, since it is the same
    request, kept by the client. ``meta.request`` prints the day as it was sent."""
    # get_counts/corn_VA_since_2012 answers the count, within the limit as the narrower query's
    # is (conventions §10, kind 3); the data is the recording of this very query.
    replay_fixture("get_counts", "corn_VA_since_2012")
    route = replay_fixture("api_get", "corn_VA_2012_area_planted_load_time_ge_2016")
    day = cast(Any, date(2016, 1, 1))
    by_date = tasks.get_data({**SMALL_FILTERS, "load_time__GE": day})
    by_text = tasks.get_data({**SMALL_FILTERS, "load_time__GE": "2016-01-01"})
    assert sent_query(route)["load_time__GE"] == "2016-01-01"
    assert route.call_count == 1
    assert [record.load_time.year for record in by_date.data] == [2018]
    assert by_date.data == by_text.data
    printed = by_date.model_dump(mode="json")["meta"]["request"]
    assert printed == {**SMALL_FILTERS, "load_time__GE": "2016-01-01"}


class WholeNumber:
    """A whole number that is no ``int``, as another library's is, ``numpy.int64`` say, which
    registers its type with ``numbers.Integral``, prints its digits and converts to ``int``."""

    def __str__(self) -> str:
        return "51"

    def __int__(self) -> int:
        return 51


Integral.register(WholeNumber)


class StateText(str, Enum):  # noqa: UP042 - a StrEnum prints its value, and the name is the case
    """A text whose ``str()`` is its member's name, ``StateText.VA``."""

    VA = "VA"


class StateCode(int, Enum):
    """A whole number whose ``str()`` is its member's name, ``StateCode.VA``."""

    VA = 51


@pytest.mark.parametrize(
    ("key", "value", "as_sent"),
    [
        ("load_time__GE", date(2016, 1, 1), "2016-01-01"),
        ("load_time__GE", datetime(2016, 1, 1), "2016-01-01 00:00:00"),
        ("load_time__GE", datetime(2016, 1, 1, 15, 8, tzinfo=UTC), "2016-01-01 15:08:00+00:00"),
        ("state_ansi", WholeNumber(), 51),
        ("state_ansi", StateCode.VA, 51),
        ("state_alpha", StateText.VA, "VA"),
        ("state_alpha__NE", StateText.VA, "VA"),
        ("state_ansi", ["19", WholeNumber(), StateCode.VA], ["19", 51, 51]),
        (
            "load_time",
            [date(2016, 1, 1), datetime(2016, 1, 1)],
            ["2016-01-01", "2016-01-01 00:00:00"],
        ),
    ],
    ids=[
        "date",
        "datetime",
        "datetime-with-a-zone",
        "whole-number",
        "enum-of-whole-numbers",
        "enum-of-texts",
        "enum-of-texts-under-an-operator",
        "whole-numbers-in-a-list",
        "dates-in-a-list",
    ],
)
def test_the_record_of_a_request_holds_each_value_as_it_was_sent(
    replay_fixture: ReplayFixture, key: str, value: Any, as_sent: object
) -> None:
    """Each kind that passes and is neither a plain text nor an ``int`` is handed on as one of
    the two, so the query and the answer's ``meta.request``, in Python and read back from its
    JSON, say the same. A ``datetime`` was recorded with a ``T`` where a space was sent, a
    whole number of another library could not be written as JSON, and an enum's member was sent
    as its name, ``StateText.VA``, and recorded as its value. Each value is an input of the
    test."""
    # None of the three recordings is of this query: the test asserts what is sent and what is
    # recorded of it, not what Quick Stats answers for it (conventions §10, kind 3).
    counted = replay_fixture("get_counts", "corn_VA_since_2012")
    fetched = replay_fixture("api_get", "corn_VA_2012_area_planted")
    listed = replay_fixture("get_param_values", "class_desc_cattle")
    filters = {"commodity_desc": "CORN", key: value}
    answers: list[tuple[respx.Route, Result[Any]]] = [
        (counted, tasks.count_data(filters)),
        (fetched, tasks.get_data(filters)),
        (listed, tasks.list_param_values("class_desc", filters=filters)),
    ]
    for route, answer in answers:
        printed = json.loads(answer.model_dump_json())["meta"]["request"]
        assert printed[key] == as_sent
        assert answer.meta.request[key] == as_sent
        several = as_sent if isinstance(as_sent, list) else [as_sent]
        sent = httpx.URL(sent_urls(route)[-1]).params.get_list(key)
        assert sent == [str(one) for one in several]


@pytest.mark.anyio
async def test_the_text_of_filters_shows_a_list_of_values() -> None:
    """An agent reads in the text of each tool's ``filters`` how several values are given, and
    a reader of the README the same."""
    shown = '{"state_alpha": ["VA", "IA"]}'
    tools = {tool.name: tool for tool in await server.list_tools()}
    for name in ("count_data", "get_data", "list_param_values"):
        text = tools[f"usda_nass_{name}"].input_schema["properties"]["filters"]["description"]
        assert f"``{shown}``" in " ".join(text.split()), name
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert f"`{shown}`" in " ".join(readme.split())


# --- list_param_values with filters (https://github.com/xippios/sdk-usda-nass/issues/48) ---

CATTLE: dict[str, str | int] = {"commodity_desc": "CATTLE"}
"""The filters of ``get_param_values/class_desc_cattle``."""
NOTHING: dict[str, str | int] = {"commodity_desc": "CORN", "year": 1800, "state_alpha": "VA"}
"""The filters of ``get_param_values/class_desc_no_match``, which match no record."""


@pytest.mark.anyio
async def test_list_param_values_narrows_by_filters_from_python_mcp_and_http(
    replay_fixture: ReplayFixture,
) -> None:
    """The classes of cattle, from the recording: 48 values, ``INCL CALVES`` among them,
    asked for with ``filters`` beside ``param`` and recorded as sent. The client keeps the
    answer a day, so the tool and the route read it with no further request
    (https://github.com/xippios/sdk-usda-nass/issues/48)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.usda.nass.http import router

    route = replay_fixture("get_param_values", "class_desc_cattle")
    before = datetime.now(UTC)
    result = tasks.list_param_values("class_desc", filters=CATTLE)
    after = datetime.now(UTC)
    assert len(result.data) == 48
    assert {"INCL CALVES", "COWS, BEEF"} <= set(result.data)
    assert sent_query(route) == {"param": "class_desc", **CATTLE, "key": REDACTED}
    assert result.meta.endpoint == "get_param_values"
    assert result.meta.request == {"param": "class_desc", **CATTLE}
    assert_time_between(result.meta.retrieved_at, before, after)
    arguments = {"param": "class_desc", "filters": CATTLE}
    over_mcp = await mcp_call(server, "usda_nass_list_param_values", arguments)
    app = FastAPI()
    app.include_router(router)
    over_http = TestClient(app).post("/usda-nass/list_param_values", json=arguments)
    assert over_http.status_code == 200, over_http.text
    for payload in (over_mcp, over_http.json()):
        assert payload["data"] == result.data
        assert payload["meta"]["request"] == {"param": "class_desc", **CATTLE}
    assert route.call_count == 1


def test_list_param_values_of_a_column_beside_a_state(replay_fixture: ReplayFixture) -> None:
    """The counties of Texas, from the recording: 256 names, and none of Kentucky's."""
    replay_fixture("get_param_values", "county_name_TX")
    texas = tasks.list_param_values("county_name", filters={"state_alpha": "TX"}).data
    assert len(texas) == 256
    assert {"HARRIS", "OTHER COUNTIES"} <= set(texas)
    assert "BALLARD" not in texas


def test_list_param_values_of_filters_that_match_nothing_is_the_empty_list(
    replay_fixture: ReplayFixture,
) -> None:
    """Quick Stats answers HTTP 200 and the empty list for filters that match no record, and
    the task answers it as it came, with no note: no value is listed for them."""
    route = replay_fixture("get_param_values", "class_desc_no_match")
    result = tasks.list_param_values("class_desc", filters=NOTHING)
    assert result.data == []
    assert result.meta.notes == []
    sent = {name: str(value) for name, value in NOTHING.items()}
    assert sent_query(route) == {"param": "class_desc", **sent, "key": REDACTED}


def test_list_param_values_asks_quick_stats_for_a_packaged_list_beside_filters(
    replay_fixture: ReplayFixture,
) -> None:
    """A packaged list holds every value, so with ``filters`` its parameter is asked of Quick
    Stats as every other is, and the answer carries the time it arrived, not the list's."""
    assert "sector_desc" in PACKAGED_PARAMS
    # get_param_values/sector_desc, recorded for param alone, answers the query with
    # commodity_desc beside it: the test asserts what is sent and that the answer is
    # upstream's, not what Quick Stats lists for it (conventions §10, kind 3).
    route = replay_fixture("get_param_values", "sector_desc")
    before = datetime.now(UTC)
    result = tasks.list_param_values("sector_desc", filters={"commodity_desc": "CORN"})
    after = datetime.now(UTC)
    assert route.call_count == 1
    assert sent_query(route) == {"param": "sector_desc", "commodity_desc": "CORN", "key": REDACTED}
    assert_time_between(result.meta.retrieved_at, before, after)
    assert result.meta.retrieved_at != fetched_as_written("sector_desc")


def test_list_param_values_with_no_filters_answers_as_before(respx_mock: respx.MockRouter) -> None:
    """``filters`` left out, ``None`` or empty: a packaged list from the package, no request."""
    packaged = tasks.list_param_values("sector_desc")
    assert tasks.list_param_values("sector_desc", filters=None) == packaged
    assert tasks.list_param_values("sector_desc", filters={}) == packaged
    assert packaged.meta.request == {"param": "sector_desc"}
    assert not respx_mock.calls


def test_a_filtered_list_is_kept_a_day(replay_fixture: ReplayFixture) -> None:
    """A filtered list is a ``get_param_values`` answer, kept a day as every list is, so the
    same lookup again sends nothing and carries the time the first was stored."""
    route = replay_fixture("get_param_values", "class_desc_cattle")
    first = tasks.list_param_values("class_desc", filters=CATTLE)
    second = tasks.list_param_values("class_desc", filters=CATTLE)
    assert route.call_count == 1
    assert second == first
    assert config.cache is not None
    url = httpx.URL(f"{BASE_URL}/get_param_values/", params={"param": "class_desc", **CATTLE})
    entry = config.cache.get(cache_key("GET", url))
    assert entry is not None
    assert datetime.fromtimestamp(entry.stored_at, UTC) == first.meta.retrieved_at
    assert LIFETIMES["/api/get_param_values/"] == 24 * 60 * 60


@pytest.mark.parametrize(
    ("filters", "refused"),
    [
        ({"comodity_desc": "CATTLE"}, InvalidRequestError),
        ({"state_alpha": "XX"}, UnknownCode),
        ({"state_alpha": 51}, InvalidRequestError),
    ],
    ids=["unknown-column", "unknown-value", "integer"],
)
def test_the_filters_of_a_list_are_checked_as_count_data_checks_them(
    respx_mock: respx.MockRouter, filters: dict[str, str | int], refused: type[Exception]
) -> None:
    """The filters of a list meet the refusals of the count's, word for word, before the
    list's own request. The first call reads the list of the unknown value, which the two after
    it find kept, and the other two refusals read none. Each value is an input of the test, not
    an answer from Quick Stats."""
    lists = serve_lists(respx_mock)
    with pytest.raises(refused):
        tasks.count_data(filters)
    assert lists_read(lists) == (["state_alpha"] if refused is UnknownCode else [])
    sent = len(respx_mock.calls)
    with pytest.raises(refused) as as_a_list:
        tasks.list_param_values("class_desc", filters=filters)
    with pytest.raises(refused) as as_a_count:
        tasks.count_data(filters)
    assert str(as_a_list.value) == str(as_a_count.value)
    assert len(respx_mock.calls) == sent


@pytest.mark.anyio
async def test_the_list_tool_takes_filters_and_its_route_is_a_post() -> None:
    """The tool's schema takes ``filters`` beside ``param`` and ``offset``, its cap's note
    names them, as a tool with filters does (conventions §8), and the route of the task is a
    ``POST`` with a JSON body, since ``filters`` is a mapping (conventions §9)."""
    from xippios.usda.nass.http import router

    tools = {tool.name: tool for tool in await server.list_tools()}
    schema = tools["usda_nass_list_param_values"].input_schema
    assert "filters" in schema["properties"]
    assert "filters" not in schema.get("required", [])
    note = tasks.MCP_CAPS["list_param_values"].note
    assert note is not None
    assert note.startswith("narrow the list with filters, as usda_nass_count_data takes them")
    methods = {
        getattr(route, "path", None): getattr(route, "methods", None) for route in router.routes
    }
    assert methods["/usda-nass/list_param_values"] == {"POST"}


# --- a value that Quick Stats added later (https://github.com/xippios/sdk-usda-nass/issues/169) ---

NEWER = {"commodity_desc": ["QUINOA", "TEFF"], "state_alpha": ["ZZ"]}
"""Values that the packaged lists lack, each an input of the test, not an answer from Quick
Stats, which ``serve_lists`` puts behind the packaged ones."""


def with_filters(task: str, filters: Mapping[str, Any]) -> Result[Any]:
    """Call the one of the three tasks that take ``filters`` that ``task`` names."""
    if task == "list_param_values":
        return tasks.list_param_values("class_desc", filters=filters)
    call: Callable[[Mapping[str, Any]], Result[Any]] = getattr(tasks, task)
    return call(filters)


def mount_the_answers(replay_fixture: ReplayFixture) -> dict[str, list[respx.Route]]:
    """The answers of each task's own requests, recorded for filters without a newer value: a
    test that mounts them asserts what was sent and no figure (conventions §10, kind 3). The
    lookup's route stands before that of ``serve_lists``, on whose path it is."""
    counted = replay_fixture("get_counts", "corn_VA_since_2012")
    fetched = replay_fixture("api_get", "corn_VA_2012_area_planted")
    listed = replay_fixture("get_param_values", "class_desc_cattle", match_params=["param"])
    return {
        "count_data": [counted],
        "get_data": [counted, fetched],
        "list_param_values": [listed],
    }


@pytest.mark.parametrize("task", ["count_data", "get_data", "list_param_values"])
def test_a_value_that_quick_stats_added_later_is_looked_up_and_sent_as_given(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, task: str
) -> None:
    """A commodity that the packaged list lacks and Quick Stats' own list holds goes on, in
    the caller's case, which Quick Stats ignores: the list is read first, by one request, and
    the task's own requests and ``meta.request`` carry the value as given, where it was refused
    with ``UnknownCode`` (sdk-core ADR-0074, decision 1)."""
    own = mount_the_answers(replay_fixture)[task]
    lists = serve_lists(respx_mock, NEWER)
    filters = {"commodity_desc": "Quinoa", "state_alpha": "VA"}
    result = with_filters(task, filters)
    assert lists_read(lists) == ["commodity_desc"]
    first, _ = sent_in_order(respx_mock)[0]
    assert first == "/api/get_param_values/"
    assert [route.call_count for route in own] == [1] * len(own)
    assert len(respx_mock.calls) == 1 + len(own)
    for route in own:
        assert filters.items() <= sent_query(route).items()
    assert filters.items() <= result.meta.request.items()


def test_a_second_call_within_the_day_reads_the_list_no_second_time(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Two counts of one newer commodity in two states send two counts and read its list once:
    the process keeps it a day (sdk-core ADR-0074, decision 1)."""
    (counted,) = mount_the_answers(replay_fixture)["count_data"]
    lists = serve_lists(respx_mock, NEWER)
    for state in ("VA", "IA"):
        tasks.count_data({"commodity_desc": "QUINOA", "state_alpha": state})
    assert counted.call_count == 2
    assert lists_read(lists) == ["commodity_desc"]


def test_two_newer_values_of_one_column_read_its_list_once(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """However many values of a list are new, the list is one request, and the parameter is sent
    once for each value, in the caller's order."""
    (counted,) = mount_the_answers(replay_fixture)["count_data"]
    lists = serve_lists(respx_mock, NEWER)
    commodities = ["TEFF", "CORN", "QUINOA"]
    result = tasks.count_data({"commodity_desc": commodities})
    assert lists_read(lists) == ["commodity_desc"]
    (sent,) = sent_urls(counted)
    assert httpx.URL(sent).params.get_list("commodity_desc") == commodities
    assert result.meta.request == {"commodity_desc": commodities}


def test_the_closest_values_are_those_of_quick_stats_own_list(
    respx_mock: respx.MockRouter,
) -> None:
    """A misspelled newer commodity is refused with the newer one named, which the packaged list
    lacks (sdk-core ADR-0074, decision 2)."""
    serve_lists(respx_mock, NEWER)
    with pytest.raises(UnknownCode) as info:
        tasks.count_data({"commodity_desc": ["QUINOA", "QUINOAA"]})
    assert (info.value.value, info.value.closest[0][0]) == ("QUINOAA", "QUINOA")
    assert "Did you mean QUINOA" in str(info.value)


@pytest.mark.parametrize("task", ["count_data", "get_data", "list_param_values"])
def test_the_refusal_of_a_second_list_names_the_first_as_read(
    respx_mock: respx.MockRouter, task: str
) -> None:
    """The look-ups of one call are told as one. ``ZZ`` is admitted from its list and ``CORNN``
    refused by the second, so the refusal names both lists, where a look-up that stands for
    itself would say that nothing but its own list was read
    (https://github.com/xippios/sdk-core/issues/641). The lists are read in the caller's order."""
    lists = serve_lists(respx_mock, NEWER)
    with pytest.raises(UnknownCode) as info:
        with_filters(task, {"state_alpha": "ZZ", "commodity_desc": "CORNN"})
    assert info.value.param == "commodity_desc"
    assert (
        "Upstream's state_alpha and commodity_desc lists were read and nothing else was sent."
    ) in str(info.value)
    assert lists_read(lists) == ["state_alpha", "commodity_desc"]
    assert len(respx_mock.calls) == 2


LOOKED_UP = (
    "The call looked up state_alpha 'ZZ' in Quick Stats' own list of state_alpha values "
    "(get_param_values), which holds it."
)
"""What a refusal after the look-up of ``ZZ`` says of it, whether this call read the list or an
earlier one did (https://github.com/xippios/sdk-usda-esr/issues/132)."""


def test_a_whole_query_over_the_limit_names_the_lists_of_the_values_looked_up(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``QueryTooLarge`` after a look-up names each value looked up and the lists that hold
    them, then the count. Two lists and two values of one are one sentence. The second call
    finds the lists kept, and the sentence, which claims no request, is true of it too."""
    # get_counts/unknown_column, the whole database's count, answers the queries, over the
    # limit alike (conventions §10, kind 3).
    counted = replay_fixture("get_counts", "unknown_column")
    lists = serve_lists(respx_mock, NEWER)
    both = (
        "The call looked up state_alpha 'ZZ', commodity_desc 'QUINOA' and commodity_desc 'TEFF' "
        "in Quick Stats' own lists of state_alpha and commodity_desc values (get_param_values), "
        "which hold them."
    )
    for filters, looked_up in (
        ({"state_alpha": "ZZ", "commodity_desc": ["QUINOA", "CORN", "TEFF"]}, both),
        ({"state_alpha": "ZZ"}, LOOKED_UP),
    ):
        with pytest.raises(QueryTooLarge) as info:
            tasks.get_data(filters)
        assert str(info.value) == (
            "query would return 57,873,464 records; upstream serves at most 50,000 per call. "
            f"{looked_up} {COUNT_SENT} {THROUGH_THE_LIMIT}"
        )
    assert counted.call_count == 2
    assert lists_read(lists) == ["state_alpha", "commodity_desc"]


@pytest.mark.parametrize(
    "years", [{"year": 2021}, {"year__GE": 2021, "year__LE": 2022}], ids=["one-year", "range"]
)
def test_a_year_over_the_limit_names_the_list_of_the_value_looked_up(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, years: dict[str, str | int]
) -> None:
    """A year over the limit on its own after a look-up: the refusal does not say that only
    counts were sent, since the call may have read the list."""
    # get_counts/unknown_column, the whole database's count, answers the count of 2021,
    # over the limit alike (conventions §10, kind 3).
    replay_fixture("get_counts", "unknown_column")
    serve_lists(respx_mock, NEWER)
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data({"state_alpha": "ZZ", **years}, split_by_year=True)
    assert info.value.year == 2021
    assert str(info.value) == (
        "query would return 57,873,464 records; upstream serves at most 50,000 per call. Year "
        f"2021 alone is over the limit, so split_by_year cannot fetch it. {LOOKED_UP} Apart from "
        "that, only counts were sent, and no record was asked for. Narrow the filters, for "
        "example by state_alpha, agg_level_desc or statisticcat_desc."
    )
    assert COUNTS_SENT not in str(info.value)
    assert [path for path, _ in sent_in_order(respx_mock)] == [
        "/api/get_param_values/",
        "/api/get_counts/",
    ]


def test_an_open_range_over_the_ceiling_names_the_list_of_the_value_looked_up(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``year__GE`` alone is refused over the ceiling after its count, and the refusal names
    the list of the value looked up before the count."""
    now = datetime.now(UTC).year
    start = now - 20
    # get_counts/unknown_column, the whole database's count, answers the count of the range,
    # over the limit alike (conventions §10, kind 3).
    replay_fixture("get_counts", "unknown_column")
    serve_lists(respx_mock, NEWER)
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data({"state_alpha": "ZZ", "year__GE": start}, split_by_year=True)
    sent = "The count of year__GE="
    assert str(info.value) == ceiling_message(start, now).replace(sent, f"{LOOKED_UP} {sent}")
    assert [path for path, _ in sent_in_order(respx_mock)] == [
        "/api/get_param_values/",
        "/api/get_counts/",
    ]


@pytest.mark.parametrize(
    ("task", "requests"), [("count_data", 11), ("get_data", 12), ("list_param_values", 11)]
)
def test_a_call_spends_the_requests_that_its_text_states(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, task: str, requests: int
) -> None:
    """A value newer than the package in each of the ten packaged columns: ten lists, then the
    task's own requests, the most that one call of it sends."""
    mount_the_answers(replay_fixture)
    lists = serve_lists(respx_mock, {param: ["NEWER VALUE"] for param in PACKAGED_PARAMS})
    with_filters(task, dict.fromkeys(PACKAGED_PARAMS, "NEWER VALUE"))
    assert lists_read(lists) == list(PACKAGED_PARAMS)
    assert len(respx_mock.calls) == requests


@pytest.mark.parametrize(("years", "requests"), [(MCP_SPLIT_YEARS, 33), (SPLIT_CEILING, 51)])
def test_a_split_spends_the_requests_that_its_text_states(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, years: int, requests: int
) -> None:
    """The most that a split sends at the ceiling of the MCP server and at that of Python: the
    ten lists once, the count of the open range, and a count and the data for each year."""
    start = datetime.now(UTC).year - years + 1
    # get_counts/corn_county_2020_2021 (85,535), over the limit, answers the open range, as
    # Quick Stats counts a range from another year, and the answers of other years each year:
    # the test asserts only what was sent (conventions §10, kind 3).
    counted = replay_fixture(
        "get_counts",
        "corn_county_2020_2021",
        url=f"{BASE_URL}/get_counts/?year__GE={start}",
        match_params=["year__GE"],
    )
    yearly = mount_the_answers(replay_fixture)["get_data"]
    lists = serve_lists(respx_mock, {param: ["NEWER VALUE"] for param in PACKAGED_PARAMS})
    filters: dict[str, str | int] = dict.fromkeys(PACKAGED_PARAMS, "NEWER VALUE")
    tasks.get_data({**filters, "year__GE": start}, split_by_year=True)
    assert lists_read(lists) == list(PACKAGED_PARAMS)
    assert counted.call_count == 1
    assert [route.call_count for route in yearly] == [years, years]
    assert len(respx_mock.calls) == requests
