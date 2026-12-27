"""Refresh the upstream documentation snapshot in ``docs/upstream/`` (``/refresh-upstream``).

USDA NASS documents Quick Stats on two server-rendered HTML pages and a PDF, and this script
keeps all three as Markdown: the API page, https://quickstats.nass.usda.gov/api, as
``api.md``, its four tabs (Introduction, Terms of Service, Usage, Request API Key) and the
pop-ups of its Usage tab (an example request, the column definitions, the operators) all in
the page as served; the column definitions, https://quickstats.nass.usda.gov/param_define,
as ``param_define.md``; and the Quick Stats Glossary,
https://quickstats.nass.usda.gov/src/glossary.pdf, whose Abbreviations define the codes
that a record prints in place of a figure, as ``glossary.md``. ``reduce`` converts each HTML
page's ``div#indexbody`` with markdownify, the page's chrome cut (``CHROME``) and the
column-definitions table, whose dimension rows span all three columns, kept as HTML
(conventions §3), and reads the glossary's text with pypdf (``read_glossary``). Quick Stats
publishes no OpenAPI document, and no page is JSON, so nothing is read with the frame's
``read_json``.

The script declares its snapshot, ``SNAPSHOT``, to core's frame, ``xippios.core.refresh``,
which fetches every page before it writes anything, checks the attribution, writes the
files and ``FETCHED.md`` and compares them in ``--check`` (conventions §3; sdk-core
ADR-0062). Every request goes through a client of the package's own configuration,
``xippios.usda.nass._client.config``, so the documentation's host, the API's own, takes the
API's pace, and the client holds no key, since no page is a keyed sample. The script's own
code is ``reduce``, the client's ``RequestBudget`` and its declaration: the pages, the
pages that these cite and a run does not request (``NOT_FETCHED``), the attribution, the
words the attribution check reads past (``VOCABULARY``) and how the pages are captured.
``reduce`` converts with ``markdownify`` and ``pypdf``, the source's own dependencies,
pinned in the dev group of ``pyproject.toml``, since the script runs in the project's
environment. No key is needed or read.

A run sends 3 requests, one a page, and 6 at most, ``MOST``: the frame asks a page once
more after a network error, a 5xx or a 429, and follows a redirect on a page's host, up to
10 for one request, each a request, so the client refuses the seventh request before it is
sent, and the run stops with nothing written. ``--check`` sends as many and writes nothing.
Run from the repository root::

    uv run python scripts/refresh_upstream.py            # fetch, then write the snapshot
    uv run python scripts/refresh_upstream.py --check    # fetch and compare; write nothing
"""

import html
from dataclasses import replace
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from markdownify import ATX, MarkdownConverter
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from xippios.core import AsyncClient, InvalidRequestError
from xippios.core.refresh import (
    NotFetched,
    Page,
    Response,
    Snapshot,
    Statement,
    changed,
    decode,
    run,
)

from xippios.usda.nass._client import SOURCE, config

ROOT = Path(__file__).resolve().parents[1]
DOCS_URL = "https://quickstats.nass.usda.gov/api"
"""Where the documentation lives: ``upstream_docs_url`` in ``.copier-answers.yml``."""

GLOSSARY_URL = "https://quickstats.nass.usda.gov/src/glossary.pdf"
"""NASS's Quick Stats Glossary, a PDF, whose Abbreviations define the codes of ``Value``."""

_NOTE = "converted to Markdown; the column-definitions table has merged cells and is kept as HTML"
PAGES: tuple[Page, ...] = (
    Page(DOCS_URL, "api.md", note=_NOTE),
    Page("https://quickstats.nass.usda.gov/param_define", "param_define.md", note=_NOTE),
    Page(GLOSSARY_URL, "glossary.md", note="the PDF's text read by pypdf, a fenced block a page"),
)
"""Every page the snapshot records, in the order of ``FETCHED.md``'s rows."""

NOT_FETCHED: tuple[NotFetched, ...] = (
    NotFetched(
        "https://www.nass.usda.gov/datasets/",
        "the Data Set Download, which the api page and param_define link: tab-delimited files "
        "of the Quick Stats data, no API documentation",
    ),
    NotFetched(
        "https://quickstats.nass.usda.gov/",
        "the Quick Stats search page, which the api page and param_define link: the web "
        "application over the same data, no API documentation",
    ),
    NotFetched(
        "https://www.usda.gov/wps/portal/usda/usdahome?navtype=FT&navid=PRIVACY_POLICY",
        "the USDA Web Privacy Policy, which the NASS API Terms of Service on the api page link "
        "and whose relevant sections they take in: a policy, no API documentation",
    ),
    NotFetched(
        "http://www.nass.usda.gov/Surveys/Guide_to_NASS_Surveys/Prices/updates.pdf",
        "the PDF in which NASS explains the end of its preliminary prices in January 2015, "
        "which the glossary cites under `DU`: a note on the data, no API documentation",
    ),
    NotFetched(
        "http://www.census.gov/geo/www/ansi/",
        "the Census Bureau's page on the ANSI codes, which the glossary cites under `ANSI`: "
        "another agency's page, no API documentation",
    ),
    NotFetched(
        "http://www.census.gov/eos/www/naics/",
        "the Census Bureau's page on the industry classification NAICS, which the glossary "
        "cites under `NAICS`: another agency's page, no API documentation",
    ),
    NotFetched(
        "http://water.usgs.gov/GIS/huc.html",
        "the U.S. Geological Survey's page on the hydrologic unit codes, which the glossary "
        "cites under `Watershed`: another agency's page, no API documentation",
    ),
)
"""Every page that a recorded page cites and a run does not request, with its reason: those
that the api page links, two of them linked by param_define too, then those whose URL the
glossary's PDF prints as text. Conventions §3 leave open which linked pages take a row
(https://github.com/xippios/sdk-core/issues/638), so each one is listed. The api page's
example calls are no pages: each prints the words ``api key`` where a caller's key goes."""

MOST = 2 * len(PAGES)
"""The most requests a run sends, 6: each page and the one retry that core's frame asks of it
after a network error, a 5xx or a 429. A redirect on a page's host, which the frame follows
and counts, spends one of them too, so a run that would send a seventh request stops before
it is sent, with nothing written."""


class RequestBudget:
    """The ``before_request`` of the script's client: ``most`` requests, then no more.

    The client calls it once a call, before the call's request is sent, and core's frame
    sends each request of a run as a call of its own, which the client never repeats, a
    redirect that the frame follows and its retry each one, so ``sent`` counts the run's
    requests. Past ``most`` it raises an ``InvalidRequestError`` before the request is sent,
    the class that core's taxonomy gives a refusal that a package makes itself before a
    request, and no ``RateLimitError``, which it keeps for a 429 or a source's documented
    answer to a spent limit (conventions §5). The frame stops the run on an error of the
    client's hooks, before anything is written, and prints the requests sent.
    """

    def __init__(self, most: int) -> None:
        self.most = most
        self.sent = 0

    def __call__(self, request: httpx.Request) -> None:
        """Count ``request``, or refuse it where ``most`` requests were sent.

        The refusal names the refused request's method and path, a retry's or a redirect's
        target, beside the page that the frame names, and says ``Nothing was sent.`` after its
        first sentence, as a source's own refusal before a request does (conventions §5;
        sdk-core ADR-0030, decision 4).
        """
        if self.sent >= self.most:
            raise InvalidRequestError(
                f"{request.method} {request.url.path} is refused: the script sends at most "
                f"{self.most} requests a run, each page once and once more after a failure, a "
                "redirect counted. Nothing was sent.",
                source=SOURCE,
            )
        self.sent += 1


def budgeted(most: int = MOST) -> AsyncClient:
    """A client for one run: the package's configuration with a ``RequestBudget`` of ``most``.

    It keeps the package's pace and error mapping, and holds no key, since no page is a keyed
    sample. The budget counts every request of the client's life, so each run takes a client
    of its own: the command line runs once, and a test builds one for each run.
    """
    return AsyncClient(replace(config, before_request=RequestBudget(most)))


_TERMS = "the Terms of Service tab of the api page, and a copy in its key request form"
ATTRIBUTION: tuple[Statement, ...] = (
    Statement("NASS API Terms of Service", DOCS_URL, where=_TERMS),
    Statement(
        "This product uses the NASS API but is not endorsed or certified by NASS.",
        DOCS_URL,
        where="the notice the Attribution section of those terms asks every service to display",
    ),
)
"""Every copyright line, licence or terms of use the documentation states, as printed.

The api page prints the NASS API Terms of Service on its Terms of Service tab, and a copy
in its key request form, with the notice their Attribution section asks every service that
uses the API to display; param_define states none, and neither does the glossary, read by
hand, since the frame's check reads no PDF.
"""

VOCABULARY: tuple[str, ...] = (
    "Introduction Terms of Service Usage",
    "agree to the NASS Terms of Service",
    "Do you agree with Terms of Service?",
    "subject to your acceptance of the terms and conditions contained herein",
    "subject to the terms and conditions of this Agreement",
)
"""What the api page prints in which "Terms of Service" or "terms and conditions" states
nothing new, each in its context, as the frame's search reads the page's visible text.

The first three are its references to the recorded terms: the label of the Terms of
Service tab between the Introduction and Usage tabs of its tab menu, read from the tab's
markup, ``<div class="menu" ...> Terms of Service <br clear="all"> <br clear="all">
</div>``, which the frame's search reads as declared, since the capture on core's frame
that wrote ``FETCHED.md`` ran through with it; the Introduction's "agree to the NASS Terms
of Service"; and the key form's question "Do you agree with Terms of Service?". The last
two are sentences of the terms themselves, which the frame's search reads where the
script's own check did not.
"""

CONTENT_ID = "indexbody"
"""The ``div`` each page keeps its documentation in; the masthead, the menu bar, the scripts
and the analytics tags sit outside it."""

CHROME: tuple[tuple[str, dict[str, str]], ...] = (
    ("div", {"class": "nav"}),
    ("div", {"id": "close"}),
    ("form", {}),
    ("head", {}),
)
"""What ``reduce`` cuts inside ``CONTENT_ID``, as a tag and its attributes.

The api page's tab menu (Introduction, Terms of Service, Usage, Request API Key), the
Close(X) control of every pop-up, the key request form (its fields, its agreement question
and a copy of the terms, which ``reduce`` first checks against the Terms of Service tab)
and the head of the Word document both pages embed, its styles and metadata.
"""

HTML_TABLES = {"api.md": 1, "param_define.md": 1}
"""How many tables each file keeps as HTML, the ones with merged cells (conventions §3).

``reduce`` stops the run on any other count, so the rows' notes stay true.
"""


def _text(element: Any) -> str:
    """The text of a BeautifulSoup element, its whitespace collapsed."""
    return " ".join(element.get_text("").split())


def _merged(table: Any) -> bool:
    """Whether a table has a merged cell or a table nested in it, which a pipe table loses."""
    cells = table.find_all(["td", "th"])
    spans = any(cell.get(name, "1") != "1" for cell in cells for name in ("colspan", "rowspan"))
    return spans or table.find("table") is not None


def _html_table(url: str, table: Any) -> str:
    """A table with merged cells as HTML: its rows, its cells with their spans and text."""
    lines = ["<table>"]
    for row in table.find_all("tr"):
        cells = []
        for cell in row.find_all(["td", "th"], recursive=False):
            if cell.find(["a", "img", "table", "ul", "ol"]) is not None:
                raise changed(url, "a cell of the table with merged cells holds more than text")
            spans = "".join(
                f' {name}="{html.escape(cell[name])}"'
                for name in ("colspan", "rowspan")
                if cell.get(name, "1") != "1"
            )
            text = html.escape(_text(cell), quote=False)
            cells.append(f"<{cell.name}{spans}>{text}</{cell.name}>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    return "\n".join([*lines, "</table>"])


class _Converter(MarkdownConverter):
    """markdownify, the chrome cut and a table with merged cells kept as HTML.

    The stub markdownify ships declares ``convert`` and ``convert_soup``; the elements it
    hands to a ``convert_<tag>`` hook are BeautifulSoup's, typed ``Any`` here, and so is its
    own ``convert_table``, reached through ``super()``.
    """

    def __init__(self, url: str) -> None:
        super().__init__(heading_style=ATX, bullets="-", escape_underscores=False)
        self.url = url
        self.html_tables = 0

    def convert_soup(self, soup: Any) -> str:
        """Convert the page's ``CONTENT_ID`` without ``CHROME``."""
        root = soup.find("div", id=CONTENT_ID)
        if root is None:
            raise changed(self.url, f"there is no div#{CONTENT_ID}")
        copy, terms = root.find("div", id="tos"), root.find("div", id="disclaim")
        if copy is not None and (
            terms is None or _text(copy).removeprefix("Close(X)").strip() != _text(terms)
        ):
            raise changed(self.url, "the key form's copy of the terms is not the terms tab's")
        for name, attrs in CHROME:
            for element in root.find_all(name, attrs=attrs):
                element.decompose()
        return super().convert_soup(root)

    def convert_table(self, el: Any, text: str, parent_tags: set[str]) -> str:
        """A pipe table, as markdownify makes it, or HTML where a cell is merged."""
        if not _merged(el):
            base: Any = super()
            pipe: str = base.convert_table(el, text, parent_tags)
            return pipe
        self.html_tables += 1
        return "\n\n" + _html_table(self.url, el) + "\n\n"


def _tidy(markdown: str) -> str:
    """Outside fenced code: no trailing whitespace, no run of blank lines; one final newline.

    markdownify marks a line break (``<br>``) with two trailing spaces, so a break becomes a
    plain newline, and the pages' runs of breaks become one blank line.
    """
    lines: list[str] = []
    fenced = False
    for line in markdown.strip().split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced:
            line = line.rstrip()
            if not line and (not lines or not lines[-1]):
                continue
        lines.append(line)
    return "\n".join(lines) + "\n"


GLOSSARY_SECTION = "Abbreviations"
"""The heading of the glossary's section that defines the codes: a glossary without it
defines no code, and the run stops before anything is written."""


def read_glossary(page: Page, response: Response) -> bytes:
    """The glossary's PDF as Markdown: each page's text, as pypdf reads it, in a fenced block.

    Each page stands under ``## Page <n>`` in a fenced block of its text as pypdf's default
    extraction gives it, so that an abbreviation and the words beside it keep their line and
    no Markdown joins the lines; white space at the end of a line and around a page goes, and
    a run of blank lines becomes one (``_tidy``). The run stops with ``changed``, before
    anything is written, when pypdf reads no PDF in the body, when a page's text holds a
    fence of its own, or when no line reads ``GLOSSARY_SECTION``, the section of the codes.
    """
    try:
        texts = [one.extract_text() for one in PdfReader(BytesIO(response.body)).pages]
    except PyPdfError as error:
        raise changed(page.url, f"pypdf reads no PDF in its body ({error})") from None
    if any("```" in text for text in texts):
        raise changed(page.url, "a page's text holds a fence of Markdown, ```")
    if not any(line.strip() == GLOSSARY_SECTION for text in texts for line in text.splitlines()):
        raise changed(page.url, f"it has no section {GLOSSARY_SECTION}, which defines the codes")
    pages = [
        f"## Page {number}\n\n```text\n{_tidy(text)}```\n" for number, text in enumerate(texts, 1)
    ]
    return "\n".join(pages).encode("utf-8")


def reduce(page: Page, response: Response) -> bytes:
    """``page`` as Markdown, an HTML page through markdownify, the glossary through pypdf.

    An HTML page's ``CONTENT_ID`` is converted by ``_Converter``, and the glossary's PDF is
    read by ``read_glossary``. The run stops with ``changed``, before anything is written,
    when an HTML page has no ``CONTENT_ID``, when the key form's copy of the terms is not the
    Terms of Service tab's, or when the file would keep another number of HTML tables than
    ``HTML_TABLES`` says, and where ``read_glossary`` stops it.
    """
    if page.url == GLOSSARY_URL:
        return read_glossary(page, response)
    converter = _Converter(page.url)
    markdown = converter.convert(decode(response))
    expected = HTML_TABLES.get(page.file or "", 0)
    if converter.html_tables != expected:
        found = converter.html_tables
        raise changed(page.url, f"{found} tables with merged cells, where {expected} were known")
    return _tidy(markdown).encode("utf-8")


CAPTURE = (
    "The api page and param_define are server-rendered HTML; the api page's four tabs and "
    "the pop-ups of its Usage tab are all in the page as served and shown by script. The "
    f"`div#indexbody` of each is converted to Markdown with markdownify {version('markdownify')} "
    f"(Beautiful Soup {version('beautifulsoup4')}, html.parser), headings, lists, code and "
    "tables kept and underscores left unescaped, so that names read as upstream writes "
    "them. The masthead, the menu bar and the scripts outside it are left out, and so are, "
    "inside it, the api page's tab menu, the pop-ups' Close(X) controls, the key request "
    "form (its fields, its agreement question and a copy of the terms, which the script "
    "checks against the Terms of Service tab) and the head of the Word document that both "
    "HTML pages embed. The column-definitions table, which the api page embeds whole from "
    "param_define, has merged cells, its four dimension rows spanning all three columns, so "
    "api.md and param_define.md keep it as HTML (conventions §3): its rows, and its cells "
    "with their colspan and their text, whitespace collapsed and Word's styling left out."
    "\n\n"
    "The attribution check reads a page's visible text, so the 2008 copyright footer that "
    "both HTML pages keep commented out is not recorded as stated. It reads past the api page's "
    "three references to the recorded terms, its tab menu's label, the Introduction's "
    "agreement and the key form's question, and past two sentences of the terms that say "
    "terms and conditions, none of which states anything new.\n\n"
    "The Quick Stats Glossary is a PDF, whose text is read with pypdf "
    f"{version('pypdf')} as its default extraction gives it, page by page. Each page stands "
    "under its number in a fenced block, so that an abbreviation and the words beside it keep "
    "their line, its lines as read but for white space at their ends and around the page, a "
    "run of blank lines kept as one. The attribution check reads no PDF, and the glossary, "
    "read by hand, states no copyright, licence or terms of use."
)
"""``FETCHED.md``'s "How this is captured": what is converted, cut or left out, and why."""

SNAPSHOT = Snapshot(
    name="USDA NASS Quick Stats",
    slug="usda-nass",
    pages=PAGES,
    attribution=ATTRIBUTION,
    not_fetched=NOT_FETCHED,
    vocabulary=VOCABULARY,
    capture=CAPTURE,
    out=ROOT / "docs/upstream",
    reduce=reduce,
    client=budgeted(),
)
"""The snapshot, as core's frame runs it through a client of the package's configuration
that sends ``MOST`` requests at most (sdk-core ADR-0062)."""


if __name__ == "__main__":
    raise SystemExit(run(SNAPSHOT))
