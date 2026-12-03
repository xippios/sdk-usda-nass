"""``scripts/refresh_reference.py`` offline: its declaration to core's frame and its own code.

The frame, ``xippios.core.refresh``, fetches every list before it writes one, each request
sent once and counted, writes the packaged files and the provenance rows of
``reference/README.md``, and takes ``--only`` and ``--render-only``; core's own tests hold
each (sdk-core ADR-0062). What stays the package's is its one ``Lists`` of eleven
``Listed``, the fetch of the ten parameter lists, one request each, the column table, which
the script makes from the HTML table that the snapshot keeps in
``docs/upstream/param_define.md`` and no request (conventions §3), and the read timeout of
300 seconds. A full run's ten requests, its stop at the first that fails and the files it
then leaves are held here too, since the release cites the run. These tests read the committed
snapshot and files, write under ``tmp_path`` alone and send no request but to a route of
respx: a run of the frame, which writes into the package it names, runs on a copy of the
package's ``reference/`` there.
"""

import importlib.util
import json
import shutil
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import ModuleType

import httpx
import pytest
import respx
from xippios.core import ClientConfig, PackagedList, TransportError, UpstreamError
from xippios.core.refresh import Listed, Lists, run
from xippios.core.testing import ReplayFixture

from xippios.usda.nass import api
from xippios.usda.nass._client import BASE_URL, client
from xippios.usda.nass.params import PACKAGE, PACKAGED_PARAMS

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "refresh_reference.py"
REFERENCE = ROOT / "src" / "xippios" / "usda" / "nass" / "reference"
PARAM_DEFINE = "https://quickstats.nass.usda.gov/param_define"
"""The page that the column table is made from, in its snapshot."""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("refresh_reference", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load_script()


# --- the declaration: one Lists of the column table and the ten parameter lists, no enum ---


def test_the_script_declares_the_eleven_packaged_lists_in_one_lists() -> None:
    """The lists that the package declares it ships, the column table first, so that a table
    which does not read stops a full run before its first request, then the ten parameter
    lists, ``commodity_desc`` among them, each from ``get_param_values``. None makes an
    enum, so the frame leaves ``enums.py`` alone, and no hook writes a file beside the lists
    (sdk-core ADR-0062; https://github.com/xippios/sdk-core/issues/482)."""
    from xippios.usda.nass import params

    lists = script.LISTS
    assert isinstance(lists, Lists)
    assert (lists.package, lists.client, lists.quota_header) == (PACKAGE, client, None)
    assert tuple(lists.packaged) == params.PACKAGED_LISTS
    assert all(isinstance(listed, Listed) for listed in lists.lists)
    assert [listed.name for listed in lists.lists] == ["columns", *PACKAGED_PARAMS]
    assert len(lists.lists) == 11
    assert "commodity_desc" in PACKAGED_PARAMS
    table, *values = lists.lists
    assert (table.endpoint, table.enum) == (PARAM_DEFINE, None)
    for listed in values:
        assert (listed.endpoint, listed.enum) == ("get_param_values", None), listed.name
    assert (lists.before, lists.after) == (None, None)
    assert not (REFERENCE.parent / "enums.py").exists()


def test_each_origin_is_the_row_reference_readme_holds() -> None:
    """The frame writes the provenance rows from each list's origin, so the origins give
    the rows as committed: the operation and its parameter, or the snapshot's file and its
    page."""
    readme = (REFERENCE / "README.md").read_text(encoding="utf-8")
    rows = {
        line.split(" | ")[0].removeprefix("| `").removesuffix("`"): line.split(" | ")[1]
        for line in readme.splitlines()
        if line.startswith("| `")
    }
    for listed in script.LISTS.lists:
        assert listed.origin == rows[f"{listed.name}.json"], listed.name


# --- the fetch, through the wrapper ---


@pytest.mark.anyio
async def test_a_parameter_list_is_fetched_at_the_wrappers_retrieved_at(
    replay_fixture: ReplayFixture,
) -> None:
    """One ``get_param_values`` call through the layer-1 wrapper, never the task, which
    would answer from the package; the list is stamped with the answer's time, its values
    records of one field named by the parameter."""
    route = replay_fixture("get_param_values", "sector_desc")
    sector = next(listed for listed in script.LISTS.lists if listed.name == "sector_desc")
    packaged = await sector.fetch()
    assert isinstance(packaged, PackagedList)
    assert (packaged.param, packaged.endpoint) == ("sector_desc", "get_param_values")
    assert {"sector_desc": "CROPS"} in packaged.records
    assert route.call_count == 1


# --- the column table: made from the snapshot, with its time and no request ---


def snapshot_row() -> tuple[str, str]:
    """The page's URL and the time of its fetch, from its row in ``FETCHED.md``."""
    fetched = (ROOT / "docs" / "upstream" / "FETCHED.md").read_text(encoding="utf-8")
    (row,) = [line for line in fetched.splitlines() if line.startswith("| param_define.md |")]
    _, _, url, when, *_ = (cell.strip() for cell in row.split("|"))
    return url, when


def test_the_column_table_is_the_snapshots_with_the_snapshots_time() -> None:
    """The committed ``columns.json`` is what the script makes of the committed snapshot: the
    39 rows of its table, each cell as the page prints it, the search page's header after a
    name and the length as text included, the page's URL as the ``endpoint`` and the time
    that the snapshot records for the page, not the time of the run (conventions §3;
    sdk-core ADR-0041, decision 1; sdk-core ADR-0060, decision 7;
    https://github.com/xippios/sdk-usda-nass/issues/124). A refresh of the snapshot fails
    here until ``--only columns`` was run after it."""
    url, when = snapshot_row()
    made = script.read_columns()
    assert (made.param, made.endpoint, url) == ("columns", PARAM_DEFINE, PARAM_DEFINE)
    assert made.fetched == datetime.fromisoformat(when)
    assert len(made.records) == 39
    printed = {record["column"] for record in made.records}
    assert {"commodity_desc (Commodity)", "reference_period_ desc (Period)", "value"} <= printed
    assert "CV %" in printed
    assert made.records[0] == {
        "column": "source_desc (Program)",
        "dimension": 'The "WHAT" (or Commodity) dimension',
        "max_length": "60",
        "definition": (
            "Source of data (CENSUS or SURVEY). Census program includes the Census of Ag as "
            "well as follow up projects. Survey program includes national, state, and county "
            "surveys."
        ),
    }
    assert made == PackagedList.load(PACKAGE, "columns")


def copied_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lists:
    """The script's declaration on a package of its own under ``tmp_path``, with a copy of
    the committed ``reference/``, so that a run of the frame writes there alone."""
    shutil.copytree(REFERENCE, tmp_path / "copied_nass" / "reference")
    (tmp_path / "copied_nass" / "__init__.py").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    declared: Lists = script.LISTS
    return replace(declared, package="copied_nass")


def contents(reference: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in reference.iterdir()}


def test_a_run_for_the_columns_alone_sends_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--only columns`` writes the column table and its provenance row again, as committed,
    with no request: respx is active with no route mounted, and the frame counts none. It
    keeps every other list's file."""
    lists = copied_package(tmp_path, monkeypatch)
    reference = tmp_path / "copied_nass" / "reference"
    (reference / "columns.json").unlink()
    assert run(lists, ["--only", "columns"]) == 0
    assert not respx_mock.calls
    printed = capsys.readouterr().out
    assert "requests sent: 0; quota left: not reported" in printed
    assert f"columns.json: 39 records from {PARAM_DEFINE}" in printed
    assert contents(reference) == contents(REFERENCE)


@pytest.mark.parametrize(
    ("name", "page", "refusal"),
    [
        (
            "PARAM_DEFINE",
            "| Column or Header Name | Max Length | Definition |\n| --- | --- | --- |\n",
            "no HTML column table",
        ),
        (
            "PARAM_DEFINE",
            "<table><tr><td>Column or Header Name</td><td>Max Length</td><td>Definition</td></tr>"
            '<tr><td colspan="3">The Data Value</td></tr>'
            "<tr><td>value</td><td>long</td><td>Published data value.</td></tr></table>",
            "unexpected row in .*'value', 'long'",
        ),
        ("FETCHED", "# Upstream documentation snapshot\n", "no row for param_define.md"),
    ],
    ids=["no-table", "no-length", "no-row-in-fetched"],
)
def test_a_snapshot_that_does_not_read_stops_a_full_run_before_any_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    name: str,
    page: str,
    refusal: str,
) -> None:
    """Each page is an input of the test, not an answer from Quick Stats. A column table that
    the script cannot read, or a snapshot without the page's row, stops a full run before its
    first request, and the frame writes nothing."""
    lists = copied_package(tmp_path, monkeypatch)
    changed = tmp_path / getattr(script, name).name
    changed.write_text(page, encoding="utf-8")
    monkeypatch.setattr(script, name, changed)
    with pytest.raises(SystemExit, match=refusal):
        run(lists, [])
    assert not respx_mock.calls
    assert contents(tmp_path / "copied_nass" / "reference") == contents(REFERENCE)


# --- the read timeout around the frame's run ---


@pytest.mark.anyio
async def test_the_run_waits_300_seconds_for_an_answer_and_restores_the_client(
    replay_fixture: ReplayFixture,
) -> None:
    """Around the frame's run the client waits up to 300 seconds for an answer, where its
    own configuration waits 60: two runs stopped at a list that Quick Stats answered late
    (https://github.com/xippios/sdk-usda-nass/issues/78). Its connect, write and pool
    timeouts and its retry stay the client's, the frame sending each request once. Core
    builds the client's pool, and with it the timeouts every request carries, at the first
    request in an event loop, so the request sent shows the run's. After the block the
    client's configuration is its own again."""
    route = replay_fixture("get_param_values", "sector_desc")
    configured = client.config
    assert configured.read_timeout == 60.0
    inside: list[ClientConfig] = []
    with script.read_timeout(client):
        inside.append(client.config)
        await api.get_param_values("sector_desc")
    assert [(config.read_timeout, config.retry) for config in inside] == [(300.0, configured.retry)]
    assert route.call_count == 1
    assert route.calls.last.request.extensions["timeout"] == {
        "connect": 10.0,
        "read": 300.0,
        "write": 10.0,
        "pool": 10.0,
    }
    assert client.config is configured


# --- the command line, the frame's ---


def test_the_command_line_is_the_frames(capsys: pytest.CaptureFixture[str]) -> None:
    """``--only`` and ``--render-only`` are the frame's, and the script defines no ``main``
    and no option of its own, its entry core's ``run`` of ``LISTS`` inside the read timeout
    (https://github.com/xippios/sdk-usda-nass/issues/60); ``--help`` sends nothing and
    leaves the client as it was."""
    assert not hasattr(script, "main")
    assert not hasattr(script, "render")
    configured = client.config
    with pytest.raises(SystemExit) as info:
        run(script.LISTS, ["--help"])
    assert info.value.code == 0
    usage = " ".join(capsys.readouterr().out.split())
    assert "--render-only" in usage
    assert "--only LIST [LIST ...]" in usage
    assert client.config is configured


def test_only_refuses_a_list_it_does_not_package_before_any_request(
    respx_mock: respx.MockRouter,
) -> None:
    """The frame checks ``--only`` before its first request and writes nothing: respx is
    active with no route mounted, so a request would fail loudly."""
    before = {path.name: path.read_bytes() for path in REFERENCE.iterdir()}
    with pytest.raises(SystemExit, match="--only: no list state_alfa, county_name in "):
        run(script.LISTS, ["--only", "state_alfa", "unit_desc", "county_name"])
    assert not respx_mock.calls
    assert {path.name: path.read_bytes() for path in REFERENCE.iterdir()} == before


# --- a full run: ten requests, each sent once, and nothing written after a failure ---


def serve_the_lists(respx_mock: respx.MockRouter, failing: str | None = None) -> respx.Route:
    """NOT RECORDED: each list's answer holds the values of its committed file, which the
    reference script fetched from Quick Stats, served in memory for the request of its own
    list; the tests assert what is sent and what is written, not what Quick Stats lists
    (conventions §10, kind 3). The list named ``failing`` answers HTTP 500 without a body,
    no shape that Quick Stats was seen to send, which the frame leaves to core (conventions
    §10, kind 5)."""

    def answer(request: httpx.Request) -> httpx.Response:
        param = request.url.params["param"]
        if param == failing:
            return httpx.Response(500)
        records = PackagedList.load(PACKAGE, param).records
        return httpx.Response(200, json={param: [record[param] for record in records]})

    return respx_mock.get(f"{BASE_URL}/get_param_values/").mock(side_effect=answer)


def sent_params(route: respx.Route) -> list[str]:
    """The ``param`` of each request the route answered, in the order sent."""
    return [call.request.url.params["param"] for call in route.calls]


def test_a_full_run_sends_one_request_for_each_of_the_ten_lists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The run of the release: the column table from the snapshot with no request, then one
    ``get_param_values`` for each of the ten lists, in their order, each sent once, which the
    frame counts and prints, and every file written."""
    lists = copied_package(tmp_path, monkeypatch)
    reference = tmp_path / "copied_nass" / "reference"
    route = serve_the_lists(respx_mock)
    assert run(lists, []) == 0
    assert sent_params(route) == list(PACKAGED_PARAMS)
    assert len(PACKAGED_PARAMS) == 10
    printed = capsys.readouterr().out
    assert "requests sent: 10; quota left: not reported" in printed
    for param in PACKAGED_PARAMS:
        # Read as a file: an import of the copied package would stand for the next test's copy.
        written = json.loads((reference / f"{param}.json").read_text(encoding="utf-8"))
        assert written["records"] == PackagedList.load(PACKAGE, param).records, param
        assert f"{param}.json: {len(written['records'])} records from get_param_values" in printed
    assert (reference / "columns.json").read_bytes() == (REFERENCE / "columns.json").read_bytes()


def test_a_full_run_stops_at_the_first_list_that_fails_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``agg_level_desc``, the fifth list, the one that went unanswered on 2026-11-20
    (``docs/upstream/OBSERVED.md``, "A list can take more than a minute"), fails here with
    HTTP 500: the run sends it once, with no retry, sends no list after it, raises the error
    after printing the five requests sent, and leaves every file as it was."""
    lists = copied_package(tmp_path, monkeypatch)
    reference = tmp_path / "copied_nass" / "reference"
    route = serve_the_lists(respx_mock, failing="agg_level_desc")
    with pytest.raises(UpstreamError):
        run(lists, [])
    assert sent_params(route) == list(PACKAGED_PARAMS[:5])
    assert PACKAGED_PARAMS[4] == "agg_level_desc"
    assert "requests sent: 5; quota left: not reported" in capsys.readouterr().out
    assert contents(reference) == contents(REFERENCE)


def test_a_full_run_against_a_silent_host_sends_one_request_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A host that never answers: the first list's request ends in a timeout, counted as sent,
    since it may have reached Quick Stats, and the run stops there and writes nothing."""
    lists = copied_package(tmp_path, monkeypatch)
    reference = tmp_path / "copied_nass" / "reference"
    route = respx_mock.get(f"{BASE_URL}/get_param_values/").mock(
        side_effect=httpx.ConnectTimeout("no answer")
    )
    with pytest.raises(TransportError):
        run(lists, [])
    assert sent_params(route) == [PACKAGED_PARAMS[0]]
    printed = capsys.readouterr().out
    assert "requests sent: 1 (1 ended in a transport error, counted as sent)" in printed
    assert contents(reference) == contents(REFERENCE)
