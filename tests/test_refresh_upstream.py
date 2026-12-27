"""``scripts/refresh_upstream.py``'s declaration to core's snapshot frame, offline.

The frame, ``xippios.core.refresh``, fetches through the client it is given, checks the
attribution, writes ``FETCHED.md``, its row of ``OBSERVED.md`` among them, and the files,
and compares them in ``--check``; core's own tests hold each of those (sdk-core ADR-0062).
What stays the package's is what its ``Snapshot`` declares, the seven pages among it that
its pages cite and it does not request, and its hook ``reduce``, the glossary's text read
from its PDF among it. A run's three requests, the one retry a page
that the frame allows, its stop at a page that fails twice and the script's client, which
sends six requests a run at most and refuses the seventh before it is sent, are held here
too, since the snapshot's capture is a networked run with a count. Nothing here sends a
request but to a route of respx, and a run writes under ``tmp_path`` alone.
"""

import importlib.util
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import replace
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from types import ModuleType
from urllib.parse import urldefrag, urljoin

import httpx
import pytest
import respx
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DictionaryObject, NameObject
from xippios.core import InvalidRequestError, RateLimitError
from xippios.core.refresh import Page, Response, Snapshot, run, upstream

from xippios.usda.nass._client import config

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "refresh_upstream.py"
API = "https://quickstats.nass.usda.gov/api"
PARAM_DEFINE = "https://quickstats.nass.usda.gov/param_define"
GLOSSARY = "https://quickstats.nass.usda.gov/src/glossary.pdf"
NOT_REQUESTED = [
    "https://www.nass.usda.gov/datasets/",
    "https://quickstats.nass.usda.gov/",
    "https://www.usda.gov/wps/portal/usda/usdahome?navtype=FT&navid=PRIVACY_POLICY",
    "http://www.nass.usda.gov/Surveys/Guide_to_NASS_Surveys/Prices/updates.pdf",
    "http://www.census.gov/geo/www/ansi/",
    "http://www.census.gov/eos/www/naics/",
    "http://water.usgs.gov/GIS/huc.html",
]
"""The seven pages that the snapshot's pages cite and a run does not request: the three that
the api page links, two of them linked by param_define too, then the four that the
glossary's PDF prints as text."""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("refresh_upstream", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load_script()


def test_the_snapshot_declares_the_three_pages_with_their_converters() -> None:
    """The api page, the column definitions and the Quick Stats Glossary, which defines the
    codes that a record prints in place of a figure, each kept as Markdown by ``reduce``,
    the snapshot written under ``docs/upstream/`` of the repository and fetched through a
    client of the package's own configuration, its pace and its error mapping, which sends
    no key, since no page is a keyed sample: a run sends 3 requests, and the client's
    ``before_request``, a ``RequestBudget``, lets 6 through at most, each page and its one
    retry (https://github.com/xippios/sdk-usda-nass/issues/53)."""
    snapshot = script.SNAPSHOT
    assert isinstance(snapshot, Snapshot)
    assert (snapshot.name, snapshot.slug) == ("USDA NASS Quick Stats", "usda-nass")
    assert [(page.url, page.file, page.status) for page in snapshot.pages] == [
        (API, "api.md", 200),
        (PARAM_DEFINE, "param_define.md", 200),
        (GLOSSARY, "glossary.md", 200),
    ]
    assert snapshot.reduce is script.reduce
    assert snapshot.out == ROOT / "docs/upstream"
    assert snapshot.client is not None
    budget = snapshot.client.config.before_request
    assert isinstance(budget, script.RequestBudget)
    assert (budget.most, budget.sent) == (script.MOST, 0) == (6, 0)
    assert replace(snapshot.client.config, before_request=None) == config
    assert snapshot.variables == ()
    assert not any(page.keyed for page in snapshot.pages)


def test_the_snapshot_names_the_seven_pages_it_cites_and_does_not_request() -> None:
    """Each page that the snapshot's pages cite and a run does not request is declared with its
    reason, which ``FETCHED.md`` prints under "Not fetched" (conventions §3;
    https://github.com/xippios/sdk-usda-nass/issues/129)."""
    declared = script.SNAPSHOT.not_fetched
    assert [page.url for page in declared] == NOT_REQUESTED
    assert all(page.reason for page in declared)


LINKED = re.compile(r"\]\(([^)\s]+)")
"""The target of a Markdown link in a kept page, relative or absolute."""
PRINTED = re.compile(r"https?://[^\s)]+")
"""A URL in a kept page as printed; the full stop that ends its sentence is no part of it."""


def cited_pages(url: str, text: str) -> set[str]:
    """The pages that ``text``, the kept page of ``url``, cites: each link's target, read
    against ``url`` with its anchor dropped, and each URL printed as text. The api page's
    example calls are no pages: each prints the words ``api key`` where a caller's key goes,
    ``?key=api key&...``."""
    printed = (found.rstrip(".") for found in PRINTED.findall(text))
    targets = {urldefrag(urljoin(url, found)).url for found in (*LINKED.findall(text), *printed)}
    return {target for target in targets if "?key=api" not in target}


def test_every_page_that_a_kept_page_cites_is_requested_or_named() -> None:
    """Each page that the three kept files cite, by a link, a relative one among them, or by
    a URL printed as text, is one that a run requests or one that the declaration names, and
    the declaration names none that they do not cite. So a refresh which brings a new link,
    or loses one, fails here until the declaration follows."""
    snapshot = script.SNAPSHOT
    cited = {
        target
        for page in snapshot.pages
        for target in cited_pages(page.url, (snapshot.out / page.file).read_text(encoding="utf-8"))
    }
    requested = {page.url for page in snapshot.pages}
    assert cited - requested == {page.url for page in snapshot.not_fetched}


def test_the_attribution_and_the_words_that_state_nothing() -> None:
    """The api page prints the NASS API Terms of Service and the notice its Attribution
    section asks for; param_define states none. The check reads past the api page's own
    references to those terms and two phrases of the terms themselves, each in its context,
    since core's search reads "terms and conditions" too (sdk-core ADR-0062)."""
    snapshot = script.SNAPSHOT
    assert [(item.text, item.source) for item in snapshot.attribution] == [
        ("NASS API Terms of Service", API),
        ("This product uses the NASS API but is not endorsed or certified by NASS.", API),
    ]
    for words in snapshot.vocabulary:
        assert words.casefold() not in {"terms of service", "terms and conditions"}, words
    assert "agree to the NASS Terms of Service" in snapshot.vocabulary
    assert "subject to the terms and conditions of this Agreement" in snapshot.vocabulary


def test_pypdf_is_pinned_in_the_dev_group_and_named_in_the_capture() -> None:
    """The glossary's text is read by pypdf, the source's own dependency and never core's,
    pinned in the dev group beside markdownify, so that a refresh reads the PDF alike, and
    ``FETCHED.md``'s "How this is captured" names its version (conventions §3; sdk-core
    ADR-0062, decision 1)."""
    from importlib.metadata import version

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = project["dependency-groups"]["dev"]
    assert f"pypdf=={version('pypdf')}" in dev
    assert "pypdf" not in " ".join(project["project"]["dependencies"])
    assert f"pypdf {version('pypdf')}" in " ".join(script.CAPTURE.split())


def test_the_capture_names_the_two_html_pages_beside_the_pdf() -> None:
    """``FETCHED.md``'s "How this is captured" names the two HTML pages that markdownify
    converts and the glossary that pypdf reads, and no sentence of it counts two pages of
    the three (https://github.com/xippios/sdk-core/blob/v0.5.1/docs/review-checklist.md,
    item 14)."""
    capture = " ".join(script.CAPTURE.split())
    assert capture.startswith("The api page and param_define are server-rendered HTML;")
    assert "The `div#indexbody` of each is converted to Markdown with markdownify" in capture
    assert "The Quick Stats Glossary is a PDF" in capture
    for counted in ("Both pages", "both pages", "Each page's"):
        assert counted not in capture


def pdf_of(*pages: list[str]) -> bytes:
    """A PDF of one page a list of lines, in Helvetica, as pypdf writes one in memory: the
    lines that NASS's glossary prints, its title, its heading Abbreviations and its lines of
    ``D`` and ``Z``, in the shape that the script reads, a PDF with a text layer."""
    writer = PdfWriter()
    helvetica = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        fonts = DictionaryObject({NameObject("/F1"): helvetica})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        escaped = (
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines
        )
        shown = "".join(f"({line}) Tj T* " for line in escaped)
        content = ContentStream(None, writer)
        content.set_data(f"BT /F1 12 Tf 14 TL 72 720 Td {shown}ET".encode("latin-1"))
        page.replace_contents(content)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


TITLE = "Quick Stats Glossary (January 2015)"
WITHHELD = "D Withheld to avoid disclosing data for individual operations."
ROUNDING = "Z Less than half the rounding unit."


def glossary_answer(body: bytes) -> Response:
    """The glossary's answer that ``reduce`` reads, ``body`` with the PDF's type.

    The answer built here is an input of the test, not an answer from Quick Stats."""
    return Response(GLOSSARY, 200, body, "application/pdf", None, None, ())


GLOSSARY_PAGE = Page(GLOSSARY, "glossary.md")


def test_the_glossary_is_its_pdfs_text_page_by_page() -> None:
    """``reduce`` reads the glossary's PDF with pypdf and keeps each page's text in a fenced
    block under its number, so that its lines, an abbreviation and the words beside it,
    stand as the PDF prints them and no Markdown joins them; white space at the end of a
    line and around a page goes, and a run of blank lines becomes one."""
    body = pdf_of([f"  {TITLE}", " ", " ", "Abbreviations   ", f"{WITHHELD}  "], [ROUNDING, " "])
    written = script.reduce(GLOSSARY_PAGE, glossary_answer(body)).decode("utf-8")
    assert written == (
        f"## Page 1\n\n```text\n{TITLE}\n\nAbbreviations\n{WITHHELD}\n```\n\n"
        f"## Page 2\n\n```text\n{ROUNDING}\n```\n"
    )


@pytest.mark.parametrize(
    ("body", "refusal"),
    [
        (b"<html><body>Not Found</body></html>", "pypdf reads no PDF in its body"),
        (b"", "pypdf reads no PDF in its body"),
        (pdf_of([TITLE, ROUNDING]), "it has no section Abbreviations"),
        (pdf_of([]), "it has no section Abbreviations"),
    ],
    ids=["html", "empty", "no-abbreviations", "no-text"],
)
def test_a_glossary_that_defines_no_code_stops_the_run_before_anything_is_written(
    body: bytes, refusal: str
) -> None:
    """Where the glossary defines no code, the script stops the run: an HTML page, an empty
    body and two PDFs, one without the heading Abbreviations and one without text, each
    handed to ``reduce`` by ``glossary_answer``. ``reduce`` raises the frame's ``changed``,
    which says that nothing was written, so the snapshot keeps no glossary without its
    codes (https://github.com/xippios/sdk-usda-nass/issues/53)."""
    with pytest.raises(SystemExit, match=refusal) as stopped:
        script.reduce(GLOSSARY_PAGE, glossary_answer(body))
    assert str(stopped.value).startswith(f"{GLOSSARY} changed: ")
    assert "Nothing was written." in str(stopped.value)


# --- a run: one request a page, each page asked once more at most, a stop writes nothing ---


TABLE = (
    '<table><tr><td colspan="3">The Data Value</td></tr><tr><td>value</td><td>24</td>'
    "<td>Published data value or suppression reason code.</td></tr></table>"
)


def composed_pages() -> dict[str, httpx.Response]:
    """NOT RECORDED: the three pages composed in memory from what the snapshot documents,
    the api page's two statements of the attribution, a row of the column table that spans
    its three columns and the glossary's title, heading and line of ``D``, in the shapes the
    script reads, the pages' ``div#indexbody`` and a PDF with a text layer (conventions §10,
    kind 2). The tests assert what is sent and written, not what NASS serves."""
    terms = (
        "<p>NASS API Terms of Service</p><p>This product uses the NASS API but is not "
        "endorsed or certified by NASS.</p>"
    )
    html = "text/html; charset=utf-8"
    return {
        API: httpx.Response(
            200,
            content=f'<html><body><div id="indexbody">{terms}{TABLE}</div></body></html>',
            headers={"Content-Type": html},
        ),
        PARAM_DEFINE: httpx.Response(
            200,
            content=f'<html><body><div id="indexbody">{TABLE}</div></body></html>',
            headers={"Content-Type": html},
        ),
        GLOSSARY: httpx.Response(
            200,
            content=pdf_of([TITLE, "Abbreviations", WITHHELD, ROUNDING]),
            headers={"Content-Type": "application/pdf"},
        ),
    }


def serve(
    respx_mock: respx.MockRouter, failures: dict[str, int] | None = None, status: int = 503
) -> dict[str, respx.Route]:
    """Each page's route, which answers ``status``, HTTP 503 or HTTP 429 with a
    ``Retry-After`` of 0, as often as ``failures`` gives for it, then its composed page.

    NOT RECORDED: the 503 and the 429 are bodies of no shape that NASS was seen to send, to
    show that the frame of core retries a page once and stops at its second failure
    (conventions §10, kind 5)."""
    pages = composed_pages()
    left = dict(failures or {})
    headers = {"Retry-After": "0"} if status == 429 else {}

    def answer(url: str) -> Callable[[httpx.Request], httpx.Response]:
        def respond(request: httpx.Request) -> httpx.Response:
            if left.get(url, 0) > 0:
                left[url] -= 1
                return httpx.Response(status, headers=headers)
            page = pages[url]
            return httpx.Response(page.status_code, content=page.content, headers=page.headers)

        return respond

    return {url: respx_mock.get(url).mock(side_effect=answer(url)) for url in pages}


def calls(routes: dict[str, respx.Route]) -> list[int]:
    return [route.call_count for route in routes.values()]


@pytest.fixture
def snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Snapshot:
    """The script's snapshot written under ``tmp_path``, with no pause and no wait before a
    retry, so that a run takes no time, and a client of its own, ``budgeted``, as each run
    takes one; the requests stay those the frame sends."""
    monkeypatch.setattr(upstream, "RETRY_PAUSE", 0.0)
    declared: Snapshot = script.SNAPSHOT
    return replace(declared, out=tmp_path, pause=0.0, client=script.budgeted())


def test_a_run_sends_one_request_a_page_and_a_check_as_many(
    snapshot: Snapshot, respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    """The capture of the plan's networked run: one request for each of the three pages,
    which the frame counts and prints, the three files and ``FETCHED.md`` written with the
    glossary's row; then ``--check``, three requests more, which writes nothing and finds
    the snapshot current."""
    routes = serve(respx_mock)
    assert run(snapshot, []) == 0
    assert calls(routes) == [1, 1, 1]
    printed = capsys.readouterr().out
    assert "3 requests sent, each redirect and retry counted" in printed
    out = snapshot.out
    assert sorted(path.name for path in out.iterdir()) == [
        "FETCHED.md",
        "api.md",
        "glossary.md",
        "param_define.md",
    ]
    assert WITHHELD in (out / "glossary.md").read_text(encoding="utf-8")
    assert f"| glossary.md | {GLOSSARY} |" in (out / "FETCHED.md").read_text(encoding="utf-8")
    written = {path.name: path.read_bytes() for path in out.iterdir()}
    assert run(replace(snapshot, client=script.budgeted()), ["--check"]) == 0
    assert calls(routes) == [2, 2, 2]
    printed = capsys.readouterr().out
    assert "3 requests sent, each redirect and retry counted" in printed
    assert "The snapshot is current" in printed
    assert {path.name: path.read_bytes() for path in out.iterdir()} == written


def test_a_run_lists_the_pages_it_cites_and_requests_none_of_them(
    snapshot: Snapshot, respx_mock: respx.MockRouter
) -> None:
    """``FETCHED.md`` as a run writes it: under "Not fetched" a row for each of the seven
    cited pages, "(not requested)" in place of a status, and the run's three requests are
    those of its pages. No cited page has a route, so a request for one would fail loudly."""
    routes = serve(respx_mock)
    assert run(snapshot, []) == 0
    assert calls(routes) == [1, 1, 1]
    assert len(respx_mock.calls) == 3
    written = (snapshot.out / "FETCHED.md").read_text(encoding="utf-8")
    _, table = written.split("\n## Not fetched\n", 1)
    rows = [line.split(" | ") for line in table.splitlines() if line.startswith("| http")]
    assert [row[:3] for row in rows] == [
        [f"| {url}", "(not requested)", "-"] for url in NOT_REQUESTED
    ]


@pytest.mark.parametrize("status", [503, 429])
def test_a_run_asks_each_page_once_more_at_most(
    status: int,
    snapshot: Snapshot,
    respx_mock: respx.MockRouter,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run's most: each page fails once with HTTP 503, or HTTP 429, which the frame
    retries after the wait that the client's retry policy gives it, and is asked once more,
    so a run sends 6 requests, and a ``--check`` as many, and still writes every file. The
    frame's waits are not slept, so that the run takes no time."""
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    routes = serve(respx_mock, failures={API: 1, PARAM_DEFINE: 1, GLOSSARY: 1}, status=status)
    assert run(snapshot, []) == 0
    assert calls(routes) == [2, 2, 2]
    assert "6 requests sent, each redirect and retry counted" in capsys.readouterr().out
    assert (snapshot.out / "glossary.md").is_file()


def test_a_page_that_fails_twice_stops_the_run_and_nothing_is_written(
    snapshot: Snapshot, respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    """The glossary, the last page, fails twice: the frame stops after its one retry, with
    the two pages before it fetched and nothing written, and prints the 4 requests sent."""
    routes = serve(respx_mock, failures={GLOSSARY: 2})
    with pytest.raises(SystemExit, match="after one retry"):
        run(snapshot, [])
    assert calls(routes) == [1, 1, 2]
    assert "4 requests sent, each redirect and retry counted" in capsys.readouterr().out
    assert list(snapshot.out.iterdir()) == []


MOVED = "https://quickstats.nass.usda.gov/src/glossary-{}.pdf"
"""A copy of the glossary on its host, which no page names, for a redirect to point at."""


def test_a_redirect_on_the_host_is_a_request_more(
    snapshot: Snapshot, respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    """NOT RECORDED: the glossary's address answers HTTP 302 to a copy on its host, a
    redirect that NASS was not seen to send (conventions §10, kind 5). The frame of core
    follows it and counts it, so the run sends 4 of its 6 requests and writes the glossary
    from the copy."""
    pages = composed_pages()
    respx_mock.get(API).mock(return_value=pages[API])
    respx_mock.get(PARAM_DEFINE).mock(return_value=pages[PARAM_DEFINE])
    moved = MOVED.format(1)
    hop = respx_mock.get(GLOSSARY).mock(
        return_value=httpx.Response(302, headers={"Location": moved})
    )
    copy = respx_mock.get(moved).mock(return_value=pages[GLOSSARY])
    assert run(snapshot, []) == 0
    assert (hop.call_count, copy.call_count) == (1, 1)
    assert "4 requests sent, each redirect and retry counted" in capsys.readouterr().out
    assert WITHHELD in (snapshot.out / "glossary.md").read_text(encoding="utf-8")


def test_a_run_sends_six_requests_at_most_and_refuses_the_seventh(
    snapshot: Snapshot, respx_mock: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    """NOT RECORDED: the glossary's address answers HTTP 302 to a copy on its host, and each
    copy to the next, a redirect that NASS was not seen to send, to show where the script's
    client stops a run (conventions §10, kind 5). The frame of core follows a redirect on a
    page's host, up to 10 for one request, and counts each as a request: the api page and
    param_define send 2, the glossary and three of its redirects 4, and the client refuses
    the seventh before it is sent, naming its method and path, so the last copy is never
    asked, the run stops and nothing is written (conventions §5; sdk-core ADR-0030, decision
    4)."""
    pages = composed_pages()
    respx_mock.get(API).mock(return_value=pages[API])
    respx_mock.get(PARAM_DEFINE).mock(return_value=pages[PARAM_DEFINE])
    chain = [GLOSSARY, *(MOVED.format(number) for number in range(1, 5))]
    hops = [
        respx_mock.get(at).mock(return_value=httpx.Response(302, headers={"Location": to}))
        for at, to in pairwise(chain)
    ]
    last = respx_mock.get(chain[-1]).mock(return_value=pages[GLOSSARY])
    with pytest.raises(SystemExit, match="sends at most 6 requests a run") as stopped:
        run(snapshot, [])
    assert str(stopped.value).startswith(f"GET {GLOSSARY}: ")
    assert str(stopped.value).endswith(
        "GET /src/glossary-4.pdf is refused: the script sends at most 6 requests a run, each "
        "page once and once more after a failure, a redirect counted. Nothing was sent. "
        "Nothing was written."
    )
    assert [hop.call_count for hop in hops] == [1, 1, 1, 1]
    assert last.call_count == 0
    assert "6 requests sent, each redirect and retry counted" in capsys.readouterr().out
    assert list(snapshot.out.iterdir()) == []


def test_the_budget_refuses_as_a_refusal_before_a_request() -> None:
    """Past ``most`` the budget raises ``InvalidRequestError``, the class that core's
    taxonomy gives a refusal that a package makes itself before a request, and no
    ``RateLimitError``, which it keeps for a 429 or a source's documented answer to a spent
    limit. The message names the refused request's method and path, a retry's or a
    redirect's target, ends its first sentence and then says ``Nothing was sent.``, as a
    source's own refusal before a request does (conventions §5; sdk-core ADR-0030, decision
    4; https://github.com/xippios/sdk-usda-nass/issues/126). The requests are built, never
    sent."""
    budget = script.RequestBudget(2)
    budget(httpx.Request("GET", API))
    budget(httpx.Request("GET", PARAM_DEFINE))
    with pytest.raises(InvalidRequestError) as refused:
        budget(httpx.Request("GET", GLOSSARY))
    assert not isinstance(refused.value, RateLimitError)
    assert str(refused.value) == (
        "GET /src/glossary.pdf is refused: the script sends at most 2 requests a run, each "
        "page once and once more after a failure, a redirect counted. Nothing was sent."
    )
    assert budget.sent == 2
