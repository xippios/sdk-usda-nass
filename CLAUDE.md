# sdk-usda-nass — instructions for Claude Code

`xippios-usda-nass` wraps USDA NASS Quick Stats as a typed Python client, an MCP server
and FastAPI routes, built on `xippios-core`. This file holds what an agent needs to work on
the package: what it wraps, its layout, its commands and what only it knows. The documents it
follows, sdk-core's conventions among them, are listed under
[`## Documents` in the README](README.md#documents); read them before you change a file. The
rules that no change breaks stand in `.claude/rules/never.md`, which Claude Code loads with
this file.

## What this package wraps

| | |
| --- | --- |
| Upstream | USDA NASS Quick Stats, https://quickstats.nass.usda.gov |
| API base URL | `https://quickstats.nass.usda.gov/api` |
| Documentation | https://quickstats.nass.usda.gov/api, snapshotted in `docs/upstream/` with the column definitions and the Quick Stats Glossary, a PDF whose text pypdf reads |
| Credentials | `NASS_API_KEY` from the environment, sent as the `key` query parameter |
| Rate limit | 30 requests per minute, burst 1; a self-imposed pace, upstream documents none (sdk-core ADR-0033, decision 1); enforced client-side in `_client.py` |
| Write tools | no, this package is read-only |

The snapshot listed in `docs/upstream/FETCHED.md` is the reference for names, parameters and
semantics; a wrapper is never written from memory of the API.

## Layout

What this package adds to the family's tree, and its import path, stand in `docs/layout.md`,
imported here:

@docs/layout.md

## Commands

```bash
uv sync --all-extras
uv run pytest                      # offline, replays the fixtures
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pre-commit run --all-files
python3 -I scripts/adr_index.py --check   # the index matches the records in docs/adr/
uv run pytest -m live --tb=short --assert=plain   # needs XIPPIOS_LIVE_TESTS=1, NASS_API_KEY

uv run xippios-usda-nass-mcp   # stdio; add --http for streamable HTTP, and
                               # --split-years YEARS for the split ceiling on the MCP
                               # server (11 years by default, 1 to 20)
```

`.github/workflows/live.yml` runs the live tests nightly at 01:51 UTC, a time derived from
the slug so that sources sharing a key never start together, and on demand; a pull request never runs them.
Only its `uv run pytest -m live --tb=short --assert=plain` step sees the key, from the org secret `NASS_API_KEY`.
Every live run takes `--tb=short --assert=plain`, since the log of `live.yml` is public:
the first keeps a failing test's frame arguments out of it, a raw upstream payload among
them, and the second the values a failed `assert` compares. A live test asserts on shapes
and counts, never on a raw payload.

## Template updates

This repository is generated from sdk-template, at the tag `.copier-answers.yml` records. A
template release reaches it in a pull request of its own, with
`uvx --from 'copier>=9.19' copier update --defaults --vcs-ref=<tag>` (conventions §15). The
update never overwrites a file this package fills, those that `_skip_if_exists` lists in
sdk-template's [`copier.yml`](https://github.com/xippios/sdk-template/blob/main/copier.yml),
and sdk-template's
[CHANGELOG](https://github.com/xippios/sdk-template/blob/main/CHANGELOG.md) says, per
release, what to port into those by hand in the same pull request.

The update writes every other file it renders again, since they are the template's,
`.claude/rules/never.md` among them. This package keeps no text of its own in them, the
docstring of `mcp.py` included: its own words go into a file it fills. A line it has to
add to one, such as a dependency in `pyproject.toml`, the update carries into the new
render, silently where the release leaves the lines around it alone and as a conflict
where it changes them.

## USDA NASS Quick Stats specifics

What Quick Stats does that `docs/upstream/` does not state stands in
`docs/upstream/OBSERVED.md` once, each note with the probe that showed it: its date, its
operation and its recording under `tests/fixtures/`. This section holds what the package
does with it and cites a note by its heading.

- `validate_filters` checks every key against the names of `columns.json`, the column
  table that `list_columns` answers, and the value of each of the ten packaged parameters,
  `commodity_desc` among them, against its list before a request, since Quick Stats ignores
  a column it does not know and counts no record for a value it does not know ("An unknown
  column is ignored", "An unknown value counts 0"). It compares a value without regard to
  case, as Quick Stats does ("A value's case is ignored"), and sends it as given. The value
  of a packaged parameter given with an operator, such as `commodity_desc__LIKE`, is not
  checked against its list, the way to a value newer than the list; its key is still
  checked, a `year__GE` still takes a whole year, and a second key on its column is still
  refused.
- `validate_filters` refuses before a request two keys on one column, whatever their
  operators, those on `year` only where `get_data` does not split, as the README's
  `## Scope` says (https://github.com/xippios/sdk-usda-nass/issues/45): the recordings show
  Quick Stats keeping one of two bounds on `year` and on `week_ending` ("One bound on year a
  query", "Two bounds on week_ending"), and every other pair, such as two bounds on
  `load_time` or `__LIKE` with `__NOT_LIKE`, is refused by the package's rule alone. It
  refuses a `year`, bare or with a comparison, that is no whole year, since Quick Stats
  answers `year=20x2` with the page of an outage ("A malformed year: HTTP 500"), and a key
  with `__` and no operator after it.
- `filters` takes a list of values under a key without an operator, `year` apart, in
  `count_data`, `get_data` and `list_param_values`, and `validate_filters` checks each
  value of a list as it checks a single one, since Quick Stats reads a column given twice
  as alternatives ("A column given twice"). The recordings give `state_alpha` and
  `commodity_desc` two values each, so a list on another column, of more values or beside
  the `param` of `get_param_values` stands on that reading alone. `validate_filters`
  refuses before a request a list under a key with an operator, a list on `year`, an empty
  list, which would send no filter on its column, and a value that is a sequence but no
  text, a list or a tuple, `bytes` or a `range` say, alone or inside a list.
- `list_param_values` refuses a `param` that `columns.json` lacks before a request, naming
  the closest columns. No refusal and no tool's text names a file under `docs/`, which the
  wheel does not hold: a refusal of an unknown column names `list_columns` and its tool.
- `classify` maps three of the error answers once ("Error answers"): HTTP 413 to
  `QueryTooLarge`, HTTP 400 `bad request - invalid query` to `NotFoundError`, since
  `get_counts` counts 0 for its filters ("Filters that match no record"), and HTTP 400
  `no value` of `get_param_values` by the name it answers: a name that `columns.json` lacks
  to `InvalidRequestError`, upstream's refusal of the call as given, and a column of the
  table to `NotFoundError`. The others keep the class that core gives their status: HTTP
  500 with the page of an outage stays `UpstreamError`, since it cannot be told from an
  outage, and HTTP 401 to a call without a key and the HTTP 403 of the gateway in front of
  Quick Stats stay `AuthError` ("A call without a key: HTTP 401, or the gateway's HTTP
  403"). So an `AuthError` whose `status` is 403 does not say that the key was refused, and
  a task without `NASS_API_KEY` raises `ConfigError` before a request.
- `count_data` and `get_data` without the split refuse two filters on `year` before a
  request, and `get_data(split_by_year=True)` splits a two-sided year range by year and
  never counts it whole, since Quick Stats counts `year__GE` with `year__LE` as `year__GE`
  alone ("One bound on year a query"); the docstrings of `count_data` and `get_data` say so
  to a caller.
- The packaged lists are declared in `params.py`: `PACKAGED_PARAMS`, the ten parameters
  that `get_param_values` lists, and `PACKAGED_LISTS`, those ten after `columns`, the column
  table that `list_columns` answers, which the reference script makes from
  `docs/upstream/param_define.md` without a request and hands core's frame with the ten as
  `packaged`. It holds each cell as the page prints it, `commodity_desc (Commodity)` and
  `"80"`, and `Column` reads beside them `column_label`, the name that a filter takes, which
  every check of a name reads, and `max_length_number` (conventions §3). No list declares
  an enum, so the frame leaves `enums.py` alone and the package ships none. After a refresh
  of the snapshot, `scripts/refresh_reference.py --only columns` writes the column table
  again with the snapshot's time and sends nothing.
- `models.VALUE_CODES` holds the eight codes of the Quick Stats Glossary,
  `docs/upstream/glossary.md`, that a record may print in `Value` and `CV (%)` in place of
  a figure, with the glossary's words, and a test holds it against that page (sdk-core
  ADR-0061, decision 12). The recordings print `(D)` alone, in the Census ("A code in
  Value is padded with spaces"), and the other seven stand by the glossary; the docstrings
  of `value`, `value_number`, `cv_percent` and `cv_percent_number` give `(D)` with its
  meaning. An answer of `get_data`, split or not, says in `meta.notes` what each code that
  its records print means, one note a code with the records that print it, and names a
  code that the glossary lacks (sdk-core ADR-0067, decision 1). The note stands where the
  MCP cap cuts the records, as it cuts the three withheld counties of the recorded Census
  answer.
- The snapshot script reads the glossary's PDF with pypdf, the source's own dependency,
  pinned in the dev group beside markdownify, and keeps each page's text in a fenced block;
  a glossary with no section Abbreviations stops the run before anything is written. A run
  sends 3 requests, one a page, and 6 at most: core's frame asks a page once more after a
  network error, a 5xx or a 429, and follows a redirect on a page's host, up to 10 for one
  request, each a request, so the script's client, a `budgeted` one of the package's
  configuration, refuses the seventh before it is sent and the run stops with nothing
  written.
- `get_data(split_by_year=True)` splits one call into at most `tasks.SPLIT.value` years,
  core's `Ceiling`: 20 in Python and over HTTP, 11 on the MCP server by default, whose
  `--split-years` sets 1 to 20. One year costs two keyed requests, its count and its data,
  and `year__GE` alone a first count more, so 11 years send at most 23 requests.
- The client keeps the `get_param_values` lookups for a day and the counts and the data for
  300 seconds in core's cache, by the maintainer's decision of 2026-11-26. An answer over
  core's 8 MiB passes unstored, as one of about 9,000 records or more does ("A record is
  about 900 bytes"), so `get_data` stays unpaged over MCP.
- The reference script waits 300 seconds for an answer, where the client waits 60 ("A list
  can take more than a minute").
