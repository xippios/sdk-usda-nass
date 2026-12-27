# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) (pre-1.0: breaking changes bump the minor).

## [0.5.1] - 2026-12-27

### Added

- `filters` of `count_data`, `get_data` and `list_param_values` takes a list of values for a column
  without an operator, `year` apart: `{"state_alpha": ["VA", "IA"]}` asks for the records of
  either, and each value is checked as a single one is. A list on `year` or under a key with an
  operator, an empty list, and a sequence that is neither a list nor a tuple, such as `bytes`, are
  refused with `InvalidRequestError` before a request. The MCP tools and the routes of 0.5.0
  refused every list, while a Python call was answered for each of these three but on `year`, bare
  or with a comparison, and on the ten packaged parameters without an operator.
  (https://github.com/xippios/sdk-usda-nass/issues/119)
- `docs/upstream/OBSERVED.md` notes, with no task changed, that Quick Stats answers a call
  without a key with HTTP 401, and that the gateway in front of it refused one network with HTTP
  403, with a key and without one. No task sends a call without a key, since the package raises
  `ConfigError` before the request where `NASS_API_KEY` is not set. The gateway's 403 does reach
  a task's caller, as an `AuthError` that does not say that the key was refused.
  (https://github.com/xippios/sdk-usda-nass/issues/154)
- `docs/upstream/OBSERVED.md` notes from seven recordings that Quick Stats takes the values of a
  column given twice as alternatives, for `state_alpha` and for `commodity_desc`: the count of the
  two is the sum of their single counts, and the records of Virginia and Iowa given together are
  those of both. (https://github.com/xippios/sdk-usda-nass/issues/119)
- `docs/upstream/OBSERVED.md` notes from two recordings, with no task changed, that Quick Stats
  refuses `COMMODITY_DESC` and `value` as the `param` of `get_param_values` with HTTP 400, as it
  refuses `not_a_column`. `list_param_values` refuses both before a request, as it did, and
  `CV %` too, whose answer from Quick Stats stays unknown.
  (https://github.com/xippios/sdk-usda-nass/issues/123)

### Changed

- The README's `## Scope` says why the CSV, XML and JSONP formats of `api_GET` are not offered:
  they carry the records of the JSON answer, which the package reads already, as the maintainer
  decided on 2026-12-26. (https://github.com/xippios/sdk-usda-nass/issues/142)

### Fixed

- `docs/upstream/FETCHED.md` lists under `Not fetched` the seven pages that the documentation's
  snapshot cites and does not request, each with its reason, where it listed none. The snapshot
  was captured again on 2026-12-27 and its three pages came back as they stood, so
  `list_columns` answers the same 39 columns with that capture's time in `meta.retrieved_at`.
  (https://github.com/xippios/sdk-usda-nass/issues/129)
- The packaged list of `domain_desc` holds two values that Quick Stats serves and that 0.5.0
  refused with `UnknownCode` before a request, `SALES TO INSTITUTIONS` and
  `SALES TO INTERMEDIATE MARKETS`. All ten lists of a parameter's values were fetched again
  on 2026-12-27, and no other record changed.
  (https://github.com/xippios/sdk-usda-nass/issues/140)

## [0.5.0] - 2026-12-04

### Added

- An answer of `get_data` says in `meta.notes` what each code that its records print in
  place of a figure means, such as `(D)` in `value` and `cv_percent`, in the words of NASS's
  Quick Stats Glossary, one note a code with the records that print it, and names a code
  that the glossary does not define. The note stands where the MCP server's cap cuts the
  records. `models.VALUE_CODES` holds the glossary's eight codes, and the documentation's
  snapshot keeps its text as `docs/upstream/glossary.md`. (sdk-core ADR-0067,
  https://github.com/xippios/sdk-usda-nass/issues/53)
- `list_param_values` takes `filters`, checked as `count_data` checks them, and lists the
  values that Quick Stats gives beside them, such as the 48 classes of `CATTLE` for
  `class_desc`, and the empty list where no record matches. A list with filters is fetched
  live, a packaged one too, and kept for a day, and the cap's note of
  `usda_nass_list_param_values` names `filters`.
  (https://github.com/xippios/sdk-usda-nass/issues/48)
- `docs/upstream/OBSERVED.md` notes from recordings, with no task changed, what Quick Stats
  does with filters that its documentation leaves open, each note with what it leaves open.
  The data reads `year__GE` with `year__LE` as the count does, answers two bounds on
  `week_ending` with the weeks of the lower one and narrows a list of values by filters. A
  `state_alpha` given twice, `VA` and `IA`, counts 14, read as the two states taken as
  alternatives though 14 also fits a query that keeps `VA` and drops `IA`, and the one
  malformed `year` sent, `20x2`, was answered with HTTP 500, which the recordings do not
  tell from an outage. (https://github.com/xippios/sdk-usda-nass/issues/52)
- `list_columns`, over MCP `usda_nass_list_columns`, lists the 39 columns that a filter can
  name, each with its name, dimension, maximum length and definition as upstream's page
  prints them, and beside them `column_label`, the name that a filter takes, and
  `max_length_number`. Its description gives the seven operators with their signs. It answers
  from the package, with no request and no key, and the MCP server's instructions name it
  first, before the values, the count and the data.
  (https://github.com/xippios/sdk-usda-nass/issues/47,
  https://github.com/xippios/sdk-usda-nass/issues/124)

### Changed

- The refusal of an unknown column, as a filter's key or as `param`, ends with `list_columns`
  and its MCP tool, where it named `docs/upstream/param_define.md`, a file that the package
  does not hold, and so do the tools' texts. It finds the closest columns without regard to
  case, so `COMMODITY_DESC` is led to `commodity_desc`.
  (https://github.com/xippios/sdk-usda-nass/issues/47)
- `list_param_values` refuses a `param` that is no column before a request, says so and names
  the closest columns. Quick Stats refused the one unknown name that was sent, `not_a_column`,
  after a request, and the class stays `InvalidRequestError`. A column in another case,
  `COMMODITY_DESC`, or as upstream's page spells it, `value` and `CV %`, is refused without its
  answer being known. (sdk-core ADR-0041, https://github.com/xippios/sdk-usda-nass/issues/47)

### Fixed

- The text of `filters` of `count_data` and `get_data`, in the tools' input schemas too, says
  that an integer for a parameter with a packaged list raises `InvalidRequestError`, where it
  named `UnknownCode` alone. (https://github.com/xippios/sdk-usda-nass/issues/106)

### Breaking

- `xippios.usda.nass.params` no longer exports `Column` and `column_hint`, which it exported
  in 0.4.0. `Column` lives in `xippios.usda.nass.models`, imported as
  `from xippios.usda.nass.models import Column`. `column_hint(name)`, which gave the text that
  named the closest columns, is replaced by `unknown_column(given, sent)`, imported as
  `from xippios.usda.nass.params import unknown_column`, which gives the whole
  `InvalidRequestError` with the closest columns and `list_columns` named and takes in `sent`
  what the refusal says was sent. (https://github.com/xippios/sdk-usda-nass/issues/133)
- `columns.json` and the `Column` records of `params.columns()` hold the page of column
  definitions as printed, `column` such as `commodity_desc (Commodity)` and `max_length` as
  text such as `"80"`, where `column` held the name that a filter takes and `max_length` an
  integer, and `column_label` and `max_length_number` stand beside them with those readings.
  The table ships as the packaged list `reference/columns.json`, read with core's
  `PackagedList`, in place of `reference/columns.csv`, and carries the time of the
  documentation's snapshot that it is made from. (sdk-core ADR-0060,
  https://github.com/xippios/sdk-usda-nass/issues/47,
  https://github.com/xippios/sdk-usda-nass/issues/124)
- `count_data`, `get_data` and `list_param_values` with `filters` refuse a `commodity_desc`
  that the packaged list lacks before a request with `UnknownCode`, naming the closest
  commodities, `CORN` for `CORNN`, where it was sent as given. `commodity_desc` is the tenth
  packaged list, so `list_param_values("commodity_desc")` answers from the package without a
  request, and a value given with an operator, such as `commodity_desc__LIKE`, is not checked
  against the list, the way to a commodity newer than it.
  (https://github.com/xippios/sdk-usda-nass/issues/49)
- A filter key with `__` and no operator after it, such as `year__` or `state_alpha__`, is
  refused before a request with `InvalidRequestError`, as an unknown operator is, where it was
  sent as given and its value went unchecked.
  (https://github.com/xippios/sdk-usda-nass/issues/117)
- `count_data` and `get_data` refuse a `year`, bare or with `__LE`, `__LT`, `__GT`, `__GE` or
  `__NE`, that is no whole year before a request with `InvalidRequestError`. `year=20x2` was
  sent four times and raised `UpstreamError` with the page of an outage, which an
  `except UpstreamError` no longer catches. A whole year is an integer or a text of digits,
  and a pattern of `__LIKE` or `__NOT_LIKE` stays unchecked.
  (https://github.com/xippios/sdk-usda-nass/issues/45)
- The HTTP route of `list_param_values`, `/usda-nass/list_param_values`, is a `POST` whose
  JSON body holds `param` and `filters`, where it was a `GET` with `param` as a query
  parameter, since `filters` is a mapping. (https://github.com/xippios/sdk-usda-nass/issues/48)
- `count_data` and `get_data` refuse two filters on one column, such as `year__GE` with
  `year__LE`, before a request with `InvalidRequestError`, where they were sent: a pair of
  bounds on `year` or on `week_ending` was answered for another range, since Quick Stats keeps
  one of the two, and the other pairs, such as two bounds on `load_time`, are refused by the
  package's rule alone. A pair on `year` over 50,000 records raised `QueryTooLarge` from `get_data`
  after its count, which an `except QueryTooLarge` no longer catches. On `year` the refusal
  names `get_data` with `split_by_year=True`, which still takes `year__GE` with `year__LE`, and
  one call for each year. (https://github.com/xippios/sdk-usda-nass/issues/45)

## [0.4.0] - 2026-12-02

### Added

- `QuickStatsRecord` carries `cv_percent_number` beside `cv_percent`, the coefficient of
  variation parsed into a number, or `None` where Quick Stats prints a code such as `(L)`
  or nothing, as `value_number` stands beside `value`. `cv_percent` keeps the text as
  printed. (https://github.com/xippios/sdk-usda-nass/issues/36,
  https://github.com/xippios/sdk-usda-nass/issues/67)
- `get_data` says in `meta.notes` what a count of 0 may mean: a split names the years it
  passed over for counting no record, and an answer of one `year` without records says
  that Quick Stats counted none, the count it also gives a year not yet published, since
  Quick Stats names no release. An answer with records carries no such note.
  (https://github.com/xippios/sdk-core/issues/478,
  https://github.com/xippios/sdk-usda-esr/issues/88)
- `usda_nass_list_param_values` takes `offset`, the values already shown, and answers the
  values after them by running its task again, from the package or the client's cache,
  with no request. The note of every page but the last names the `offset` to continue
  with, and no note says any more that the tool takes no filter to reach the rest.
  (https://github.com/xippios/sdk-usda-nass/issues/55)

### Changed

- The README's `## Scope` states what of Quick Stats the package wraps and what it leaves
  out: the three operations of the API, `api_GET` read as JSON, and `format`, `callback` and
  the Data Set Download files as the documented choices that a caller cannot make. The
  notes on what Quick Stats does but never documents stand in `docs/upstream/OBSERVED.md`,
  each with its probe, and the tools' descriptions date none of them.
  (https://github.com/xippios/sdk-usda-nass/issues/52, https://github.com/xippios/sdk-usda-nass/issues/89)
- The refusal of filters with an unknown column or operator names the first such key, in
  the order given, where it named every one. Its class `InvalidRequestError` is unchanged,
  and the refusal of an unknown operator names the operators to use and ends with
  `Nothing was sent.`. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- Each code field of `QuickStatsRecord` declares by core's `NamedBy` the field beside it
  that holds its name, `state_alpha`, `state_ansi` and `state_fips_code` by `state_name`,
  `county_ansi` and `county_code` by `county_name`, `asd_code` by `asd_desc`,
  `watershed_code` by `watershed_desc` and `country_code` by `country_name`. The answers
  are unchanged, and `meta.names` takes no entry for a code whose name stands on its
  record. (https://github.com/xippios/sdk-core/issues/478,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- The client keeps the answers of `get_counts` and `api_GET` for 300 seconds in core's
  response cache, beside the lists it keeps for a day, so a count, a query or a split
  repeated within that time sends nothing and carries the time its answer was stored. A
  body over the cache's bound of 8 MiB, a year of data among them, passes unstored.
  (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- A cut answer of `usda_nass_get_data` names the filters that narrow the query in its note,
  `year`, `state_alpha`, `agg_level_desc`, `statisticcat_desc` and `short_desc`, where it
  said to narrow the query. The tool keeps 200 rows or 64 KB and takes no `offset`.
  (https://github.com/xippios/sdk-usda-nass/issues/46)
- The description of `usda_nass_get_data` states the most requests that one call spends,
  retries counted: 2 requests in 8 attempts, and with `split_by_year` 23 requests in 92
  attempts at the MCP server's 11 years and 41 requests in 164 attempts at the 20 years of
  Python and HTTP. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- The two errors that the package maps from Quick Stats' HTTP 400 name the request by its
  method and path, `GET /api/api_GET/` for filters without a record and
  `GET /api/get_param_values/` for a parameter answered with `no value`, and never its host
  or its query. (https://github.com/xippios/sdk-usda-nass/issues/83)
- A refusal of `get_data` after a count says what was sent: `QueryTooLarge` over the limit
  says `The count was sent, and no record was asked for.` and, for a year of
  `split_by_year`, `Only counts were sent, and no record was asked for.`, and the refusal of
  `year__GE` alone over the split's ceiling says that the count of the range was sent and
  no year was counted or fetched. The classes are unchanged, and upstream's own refusal of
  a query as too large names the data request it refused, as before.
  (https://github.com/xippios/sdk-core/issues/481,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- A decimal without fractional digits is a JSON integer in the answers, `value_number`
  `510000` where it read `510000.0`. (https://github.com/xippios/sdk-core/issues/478)
- The description of `usda_nass_get_data` is its task's docstring before `Args:`, under
  1,000 characters, and the text of each of its arguments stands in its input schema.
  (https://github.com/xippios/sdk-core/issues/485)
- The MCP server splits one `usda_nass_get_data` call into at most 11 years by default,
  where it split 5, the most whose split stays within the about two dozen requests that one
  tool call may spend, at most 23. `--split-years` still sets 1 to 20, and Python and HTTP
  keep 20. (https://github.com/xippios/sdk-usda-nass/issues/89)
- Every refusal of a call as given says `Nothing was sent.` after its first sentence, the
  refusals of an unknown column, an unknown value of a packaged list and a year range of
  `split_by_year` among them, and so does the MCP adapter's refusal of an argument. The
  refusals' classes are unchanged. (https://github.com/xippios/sdk-core/issues/481)
- `meta.retrieved_at` of `count_data` and `get_data` is the client's time of the answer,
  the oldest where `get_data` assembles a count and its data, where it read the time the
  result was built. (https://github.com/xippios/sdk-core/issues/479)
- `get_data(split_by_year=True)` refuses a two-sided range over its ceiling in core's words,
  naming the range, its years and the ceiling, and that nothing was sent, its class
  `InvalidRequestError` unchanged. A request after the first that fails raises its error
  naming the years answered before it, and the call returns nothing.
  (https://github.com/xippios/sdk-core/issues/315,
  https://github.com/xippios/sdk-usda-nass/issues/56)

### Breaking

- A packaged parameter's value is checked by core's check of a list: an integer given for
  one of the nine packaged lists, whose values are text, is refused with
  `InvalidRequestError` naming the text to pass, where it was an `UnknownCode`. A value
  that the list lacks is refused as before. (https://github.com/xippios/sdk-core/issues/313)
- `list_param_values` and `api.get_param_values` raise `InvalidRequestError`, 422 over HTTP,
  for a parameter that no column of the packaged table holds, where they raised
  `NotFoundError`. Quick Stats refuses such a call with HTTP 400 `no value`, and the error
  names the parameter, the closest columns, as an unknown filter key's refusal does, and
  the request. A column of the table that Quick Stats answered so would keep
  `NotFoundError`, naming the column.
  (https://github.com/xippios/sdk-usda-nass/issues/99)
- The task `get_counts` is `count_data`, its MCP tool `usda_nass_count_data` and its route
  `/usda-nass/count_data`, with no alias, so a call of `tasks.get_counts` or of the tool
  `usda_nass_get_counts` fails. The verb `count_` names upstream's own count operation in
  the family, and the wrapper `api.get_counts` keeps upstream's name of it.
  (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- `get_data(split_by_year=True)` sums no yearly counts into `meta.total`: a two-sided range,
  which Quick Stats counts as `year__GE` alone, answers with `meta.total` `None`, and
  `year__GE` alone over the limit keeps upstream's count of the range, where both read the
  yearly counts summed. A caller who needs the records' number reads `len(data)`.
  (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- The package depends on `xippios-core~=0.5.0`, its extras likewise, is updated to
  sdk-template v0.5.0 and applies conventions 1.30.
  (https://github.com/xippios/sdk-usda-nass/issues/89)
- `tasks.mcp_apply_options` takes the parsed options alone and returns nothing, the
  signature of core's tool set, where it took the server too and returned it. A host that
  applies the hooks of `mcp.build()` with the tool set's `option_defaults()` serves the
  MCP server's ceiling as the entry point does.
  (https://github.com/xippios/sdk-core/issues/476)
- `QueryTooLarge` is a subclass of core's `xippios.core.QueryTooLarge`, which words its
  message from the count and upstream's limit of 50,000 records a call, then what narrows
  the query, while upstream's HTTP 413 names the request it refused, `GET /api/api_GET/`.
  It takes `count`, `year` and `request` and no `limit`, and `errors.NARROW` holds the
  advice for a whole query. (https://github.com/xippios/sdk-core/issues/317)
- `tasks.split_ceiling()` and `tasks.set_split_ceiling(years)` are removed, so a call of
  either fails, and core's `Ceiling` `tasks.SPLIT` holds the split's ceiling of 20 years in
  their place, read as `tasks.SPLIT.value` and set with `tasks.SPLIT.set(years)`. Its
  refusal of a ceiling outside 1 to 20 reads `the series ceiling, --split-years on the MCP
  server, ...` in core's words, its class `InvalidRequestError` unchanged.
  (https://github.com/xippios/sdk-core/issues/315,
  https://github.com/xippios/sdk-usda-nass/issues/56)
- `api.api_get` and `api.get_counts` return core's `Answer`, the parsed response as
  `payload` beside `retrieved_at`, the time it arrived, where they returned the response
  itself. They read through the client's `get_answer`, as `api.get_param_values` does.
  (https://github.com/xippios/sdk-core/issues/479)
- The two lists that the package derived from one year of national weekly rows leave,
  `progress_stages` and `condition_categories` under `reference/` with
  `params.DERIVED_LISTS`, since a package builds no list of its own. The packaged
  `unit_desc` list holds each of their 16 stages and 5 categories, such as `PCT PLANTED`
  and `PCT GOOD`, which `list_param_values("unit_desc")` lists. The reference refresh sends
  9 requests where it sent 11. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- `scripts/refresh_reference.py` writes the packaged lists, their provenance rows and
  `columns.csv` and renders no module, so the names it set for the enums' classes and
  members leave. Its options are those of core's frame, `--only <list> [<list> ...]` and
  `--render-only`, which writes the provenance rows alone.
  (https://github.com/xippios/sdk-core/issues/482,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- `xippios.usda.nass.enums` leaves with its eleven `StrEnum` classes, nine of the packaged
  lists and two of the derived ones, `StateAlpha`, `UnitDesc`, `ProgressStage` and the
  rest, so an import of it fails. A filter takes upstream's text, which the tasks check
  against the packaged lists without regard to case before a request:
  `{"state_alpha": "IA", "unit_desc": "PCT PLANTED"}` in place of
  `{"state_alpha": StateAlpha.IA, "unit_desc": ProgressStage.PCT_PLANTED}`, and
  `list_param_values` lists the values. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- The thirteen tasks that fixed filters over `api_GET` for the caller leave with their MCP
  tools and their routes, by the boundary of a source package: `get_crop_progress`,
  `get_crop_condition`, `get_county_yield`, `get_county_production`, `get_acreage`,
  `get_acreage_forecasts`, `get_production_forecasts`, `get_production`,
  `get_prices_received`, `get_census_farms`, `get_livestock_inventory`,
  `get_milk_production` and `get_grain_stocks`. The query of each is one `get_data` call
  with the same filters, which counts the records first and fills `meta.total`. Its records
  come in upstream's order, where a slice sorted them, so a caller who needs an order sorts
  them itself. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)
- The nine projections that the slices returned leave `xippios.usda.nass.models`,
  `CropProgressRecord`, `CountyEstimateRecord`, `AcreageRecord`, `CensusFarmsRecord`,
  `ProductionRecord`, `PriceReceivedRecord`, `LivestockInventoryRecord`,
  `MilkProductionRecord` and `GrainStocksRecord`, and so do the four value sets written for
  the slices' arguments, `AreaStatistic`, `FarmStatistic`, `ProductionStatistic` and
  `LivestockCommodity`. `QuickStatsRecord`, which `get_data` returns, carries every column
  that a projection kept, with `cv_percent` as upstream prints it where a projection parsed
  it into a number. A filter takes a statistic or a commodity as upstream's text, such as
  `{"statisticcat_desc": "AREA PLANTED"}`. (https://github.com/xippios/sdk-core/issues/474,
  https://github.com/xippios/sdk-usda-nass/issues/89)

## [0.3.0] - 2026-11-20

### Added

- `xippios.usda.nass.mcp` exports `build()`, the tool set of xippios-core's package
  contract with the tools' caps and the `--split-years` option, `server`, built from it,
  and `ENV_VARS`, the variables the package reads, `NASS_API_KEY` alone, so a host serves
  the package as `xippios-usda-nass-mcp` does.
  (https://github.com/xippios/sdk-core/issues/245)

### Changed

- The reference refresh, `scripts/refresh_reference.py`, which a maintainer runs before a
  release, waits up to 300 seconds for each list's answer, where it gave up after the
  client's 60, and still sends each request once. Two runs had stopped at
  `agg_level_desc`, which Quick Stats did not answer within 60 seconds.
  (https://github.com/xippios/sdk-usda-nass/issues/78)
- The thirteen tasks that take a `year`, `get_production` and `get_crop_progress` among
  them, say under `year`, and so in their MCP tools' descriptions, that an empty answer may
  be a year not yet published: Quick Stats names no release and answers such a year as one
  without records, so `NotFoundError` may mean either. `get_data` says the same of a count
  of 0 for one `year`, which returns an empty result, as its `split_by_year` said already of
  a year counting 0; sdk-core's conventions §4 ask it of every task that fetches one period.
  (https://github.com/xippios/sdk-usda-nass/issues/42)
- `xippios-usda-nass-mcp` names itself in its usage line and its errors, a refused
  `--split-years 25` ending `xippios-usda-nass-mcp: error: the split ceiling, ...`, where
  they named the server, `xippios-usda-nass`. Its help says that `--allow-remote` changes
  nothing on this read server, which is not held to loopback.
  (https://github.com/xippios/sdk-core/issues/167)
- A tool's error answer sets `isError` on its result beside the text
  `error: <ErrorClass>: <message>`, a filter key that is no Quick Stats column or a value
  that a packaged list lacks among them, so a client tells a refusal from data without
  reading the text. (https://github.com/xippios/sdk-core/issues/168)
- A route answers an argument that its schema refuses, a `stage` that is no
  `ProgressStage` say, as problem details before the task runs: HTTP 422, the title
  `InvalidRequestError` and the detail `<argument>: <message>`, without the value given,
  where FastAPI's own 422 listed its error details with the input.
  (https://github.com/xippios/sdk-core/issues/66)
- A refusal of a value that a packaged list lacks, `state_alpha` `XX` say, ends with
  `If upstream added it since, the packaged list is out of date.`, where it named the
  maintainers' `/refresh-reference-data`, which an agent cannot run.
  (https://github.com/xippios/sdk-core/issues/111)
- Adopts sdk-template v0.3.4, from v0.3.1, with conventions 1.27 and no new core minor: the
  floor stays `xippios-core~=0.3.0`, and no module or test changes. The README lists the
  documents a change follows under `## Documents`, and `CLAUDE.md` takes the place of
  `.claude/family.md`, which the update deletes, and cites sdk-core's records as
  `sdk-core ADR-NNNN`. (https://github.com/xippios/sdk-template/releases/tag/v0.3.4,
  https://github.com/xippios/sdk-usda-nass/issues/39)
- Adopted sdk-template v0.3.1 (conventions §15), with no new core minor: the floor stays
  `xippios-core~=0.3.0`. `.github/CODEOWNERS` is rendered from the template's answers
  and names the code owner whose review a change to each of its paths needs;
  `.gitignore` leaves copier's `*.rej` and `*.orig` out; `.claude/family.md`,
  `/adopt-release`, `/release-prep` and the PR template no longer have the author of a
  pull request merge it.

### Fixed

- A list that `list_param_values` fetches live is kept for 24 hours only once its answer
  parsed, so an answer that does not parse is asked again on the next lookup, where it was
  kept and failed every lookup until its entry expired. The lookup that fetched a list and
  every lookup the cache answers report one `meta.retrieved_at`.
  (https://github.com/xippios/sdk-core/issues/122,
  https://github.com/xippios/sdk-core/issues/79)

### Breaking

- `api.get_param_values` returns xippios-core's `Answer[list[str]]`, its `payload` the
  values and its `retrieved_at` the time, and `ParamValues`, the pair it returned, is gone
  from `xippios.usda.nass.api`. A caller that unpacked the pair, as `values, retrieved_at =
  await api.get_param_values("sector_desc")`, reads `answer.payload` and
  `answer.retrieved_at`. (https://github.com/xippios/sdk-core/issues/123)
- A tool refuses an argument that it does not declare before it runs, whatever its value,
  where the argument was dropped and the tool ran without it. `usda_nass_list_param_values`
  called with `parameter` answers `error: InvalidRequestError: parameter: Not an argument
  of this tool`, then names `param`, the one argument it takes.
  (https://github.com/xippios/sdk-core/issues/84)
- Adopts sdk-template v0.4.0, from v0.3.4, with `core_version=0.4.0`. The package depends
  on `xippios-core~=0.4.0`, its extras likewise, and follows conventions 1.28.
  (https://github.com/xippios/sdk-template/releases/tag/v0.4.0,
  https://github.com/xippios/sdk-usda-nass/issues/71)

## [0.2.0] - 2026-10-28

0.2.0 ships on xippios-core 0.3.0 and sdk-template v0.3.0 as its floor, under
conventions 1.22. It adds six task-shaped functions (`get_production_forecasts`,
`get_production`, `get_livestock_inventory`, `get_milk_production`, `get_census_farms`
and `get_grain_stocks`), a split by year for `get_data` (`split_by_year`), three more
packaged lists (`statisticcat_desc`, `unit_desc` and `domain_desc`), a 24-hour memory
cache for the lists `list_param_values` fetches live, and a refreshed upstream snapshot.
The entries marked **BREAKING** change what 0.1.0 offered.

### Added

- `get_census_farms(year, statistic, state=, by_county=)`, the MCP tool
  `usda_nass_get_census_farms` and its HTTP route: the Census of Agriculture's farm
  counts (`FarmStatistic.OPERATIONS`) or land in farms (`FarmStatistic.AREA_OPERATED`)
  for a Census year (2022, 2017), national, for one state, or by county, of one state
  or of the whole country. Fixed filters, read from upstream with `get_counts` on
  2026-10-28: `source_desc` `CENSUS`, `group_desc` `FARMS & LAND & ASSETS`,
  `commodity_desc` `FARM OPERATIONS`, `class_desc` `ALL CLASSES`,
  `prodn_practice_desc` `ALL PRODUCTION PRACTICES` and `domain_desc` `TOTAL`, so the
  breakdowns by farm size, sales class, typology, organization and the like are left
  out (of the 4,114 national rows the 2022 Census has for `FARM OPERATIONS` in that
  group, 7 remain: 2 for `OPERATIONS`, 5 for `AREA OPERATED`). `unit_desc` tells the
  rows apart (`OPERATIONS`, `PCT OF FARM OPERATIONS`; `ACRES`, `ACRES / OPERATION`,
  `ACRES / OPERATION, MEDIAN`, `PCT OF AG LAND`, `PCT OF TOTAL LAND`); rows are sorted
  by state, county and unit and come as `CensusFarmsRecord`, a projection under
  upstream column names with `cv_percent` parsed. Like the other slices it skips the
  count (`meta.total` `None`) and leaves `published_at` empty.
- `get_livestock_inventory(commodity, year, state=, class_desc=)` and
  `get_milk_production(year, state=, frequency=)`, two task-shaped slices of `api_GET`,
  with the MCP tools `usda_nass_get_livestock_inventory` and
  `usda_nass_get_milk_production` and their HTTP routes. `get_livestock_inventory`
  returns the survey head counts of cattle, hogs or sheep (`LivestockCommodity`, a
  `StrEnum` of the three upstream `commodity_desc` values, in `models.py`) on the survey
  days of a year, state or national, one row per survey day, class and `short_desc`
  (`statisticcat_desc` `INVENTORY`, `unit_desc` `HEAD`, `domain_desc` `TOTAL`,
  `freq_desc` `POINT IN TIME`, `source_desc` `SURVEY`; cattle on feed carry
  `ALL CLASSES` with `prodn_practice_desc` `ON FEED`), sorted by the day (`begin_code`),
  then `reference_period_desc`, `class_desc` and `short_desc`;
  `class_desc` keeps one class, `None` returns every class. `get_milk_production` returns
  the milk production series in pounds, the year and the months and quarters, state or
  national (`commodity_desc` `MILK`, `class_desc` `ALL CLASSES`, `statisticcat_desc`
  `PRODUCTION`, `unit_desc` `LB`, `domain_desc` `TOTAL`, `source_desc` `SURVEY`), sorted
  by frequency, then period; `frequency` keeps `MONTHLY` or `ANNUAL`, `None` returns
  both. `class_desc` `ALL CLASSES` leaves out the ten manufactured dairy products (dry and
  condensed milk) that upstream files nationally under the same statistic and unit
  (recorded 2026-10-28: 147 national records for 2024 without it, 17 with it). Both
  return projections under upstream column names, `LivestockInventoryRecord` and
  `MilkProductionRecord`, skip the count and leave `published_at` empty, as the other
  slices do. Fixtures recorded 2026-10-28: national cattle and Iowa hogs 2024, national
  and Wisconsin monthly milk 2024, and the two national milk counts. Live smoke tests
  `test_livestock_inventory_live` and `test_milk_production_live`; the older live
  assertions on a record's field or on `len(result.data)` bind the value to a local
  first, so a failure prints the figure or the count, not the records.
- `get_production_forecasts(commodity, year, statistic, *, state=None)` and
  `get_production(commodity, year, statistic, *, state=None)`, the MCP tools
  `usda_nass_get_production_forecasts` and `usda_nass_get_production` and their HTTP
  routes: a crop's in-season production or yield forecasts, oldest first, and its final
  figure, state or national, as rows of the new projection `ProductionRecord`.
  `statistic` is the new `ProductionStatistic` (`PRODUCTION`, `YIELD`), a
  `statisticcat_desc` value; both send `domain_desc` `TOTAL`, `prodn_practice_desc`
  `ALL PRODUCTION PRACTICES` and `freq_desc` `ANNUAL`, the forecasts
  `reference_period_desc__LIKE` `FORECAST` (upstream's `__LIKE` counts what
  `reference_period_desc__NE` `YEAR` counts on these filters, recorded 2026-10-28), the
  final figure `reference_period_desc` `YEAR`. Utilisations, classes and units are rows
  under upstream's columns: grain and silage, wheat's classes, and the value of
  production in `$` beside the quantity. The forecasts are sorted by `load_time`, then
  utilisation, class and unit, the final figure by state, utilisation, class, unit and
  source. Like the other task-shaped functions they skip the count (`meta.total` is
  `None`) and leave `published_at` empty.
- `get_grain_stocks(commodity, year, state=)`, with the MCP tool
  `usda_nass_get_grain_stocks` and its HTTP route: the NASS Grain Stocks estimates of a
  commodity in a year, in bushels, state or national (`statisticcat_desc` `STOCKS`,
  `unit_desc` `BU`, `domain_desc` `TOTAL`, `freq_desc` `POINT IN TIME`, `source_desc`
  `SURVEY`), every stocks day (`FIRST OF MAR`, `FIRST OF JUN`, `FIRST OF SEP`,
  `FIRST OF DEC`) with the on-farm, off-farm and total rows together, sorted by day
  (`begin_code`, then `reference_period_desc`), then `util_practice_desc`, then
  `class_desc`. The position comes as upstream spells it for the commodity, in
  `util_practice_desc`: for corn `GRAIN` (the total), `ON FARM, GRAIN` and
  `OFF FARM, GRAIN`; for soybeans and wheat `ALL UTILIZATION PRACTICES` (the total),
  `ON FARM` and `OFF FARM`; wheat's durum comes as rows of its own (`class_desc`
  `SPRING, DURUM`). Nothing is mapped and there is no position parameter (ADR-0003). It
  returns `GrainStocksRecord`, a projection of `QuickStatsRecord` under upstream column
  names, without `cv_percent`, which the stocks rows leave empty; like the other
  task-shaped functions it skips the count (`meta.total` `None`) and leaves
  `meta.published_at` empty.
- Live smoke tests for `get_crop_condition`, `get_county_production` and
  `get_acreage_forecasts` (`test_crop_condition_live`, `test_county_production_live`,
  `test_acreage_forecasts_live`), so every task has one (conventions §10);
  `test_list_param_values_live` asks for `commodity_desc`, a list fetched live, where it
  asked for the packaged `sector_desc`, which spent no call.
- `get_data(filters, split_by_year=True)`, and `split_by_year` on the MCP tool
  `usda_nass_get_data` and the HTTP route: the years are fetched one at a time where one
  call cannot serve them. The filters bound the years as `year`, `year__GE` with
  `year__LE`, or `year__GE` alone up to the current UTC year, checked before any call;
  another year filter, or none, raises `InvalidRequestError` naming the three forms, and
  a `year__GE` or `year__LE` past the current UTC year raises it naming that year. One
  call splits into at most 20 years in Python and over HTTP (`errors.SPLIT_CEILING`,
  conventions §4) and 5 by default on the MCP server (`errors.MCP_SPLIT_YEARS`), whose
  `xippios-usda-nass-mcp --split-years` sets 1 to 20 through core's option hooks,
  process-wide (`tasks.split_ceiling`, `tasks.set_split_ceiling`): a longer split raises
  `InvalidRequestError` naming the ceiling, for a two-sided range before any call, for
  `year__GE` alone after its count, while an open range within the limit is fetched
  whole however far back it starts. Quick Stats keeps one bound on `year` per query
  (recorded 2026-10-28: `year__GE` with `year__LE` counts as `year__GE` alone, in either
  order, and beside `year__LT` the lower bound is dropped), which the `get_counts` and
  `get_data` docstrings state (ADR-0003), so `year__GE` with `year__LE` is always split,
  without a count of the range. `year` is counted and fetched once, as without the flag;
  `year__GE` alone is counted first and fetched once when the count is within the limit,
  else split. A split counts every year with `year=<y>` in place of the year filters
  before anything is fetched; a year over the limit on its own raises `QueryTooLarge`
  naming it, which now carries `year`; a year counting 0 is skipped, since it has no
  records, or none published yet, which Quick Stats does not tell apart (`meta.vintage`
  stays `None`: Quick Stats names no release); the records come in year order, each
  year's in upstream's order. `meta.total` is the yearly counts summed and
  `meta.request` carries `split_by_year` beside the filters (conventions §4). Cost: up
  to two keyed calls per year, plus the first count for `year__GE` alone.
- `meta.total` on `get_data`: the count `get_counts` reported for the filters, `0` on
  the empty result it returns without a second call, never `len(data)`; `get_counts`
  carries its count there too, beside `data` (conventions §4, ADR-0012). The task-shaped
  functions skip the count and leave `total` `None`.
- `statisticcat_desc` (278 values), `unit_desc` (373) and `domain_desc` (616) ship as
  packaged lists (fetched 2026-10-28), with the `StrEnum` classes `StatisticcatDesc`,
  `UnitDesc` and `DomainDesc` in `xippios.usda.nass.enums`; `list_param_values` answers
  nine parameters from the package, with no upstream call. The refresh script names some
  members itself, where the renderer would derive none, one name for two values, or a
  name that reads as a unit, not a price: in `UnitDesc`, every value with `$` (61) reads
  `$` as `DOLLARS` and `/` as `PER`, so `"$"` is `DOLLARS`, `"$ / BU"` is
  `DOLLARS_PER_BU` beside `BU`, `"$ / ACRE"` is `DOLLARS_PER_ACRE` and
  `"$, CHERRY BASIS"` is `DOLLARS_CHERRY_BASIS`; in `DomainDesc`, a `_SPELLED_OUT` suffix
  marks the two landlord domains upstream also spells with `AND` in place of `&`.
- A list `list_param_values` fetches live (`commodity_desc`, `short_desc`, ...) is cached
  in memory for 24 hours in the process, so a repeated lookup sends nothing; its
  `meta.retrieved_at` is the time the cached answer was fetched (ADR-0015, decision 5).
  `get_counts`, `get_data` and the tasks built on `api_GET` always ask upstream.

### Changed

- **BREAKING**: `get_counts` and `get_data` refuse an unknown value of a packaged
  parameter (`params.PACKAGED_PARAMS`, the lists `list_param_values` answers without a
  call, such as `state_alpha` and `sector_desc`) given as a bare key, before any call,
  with core's `UnknownCode`, an `InvalidRequestError` (HTTP 422), naming the packaged
  list, its fetch date and the closest known values, or, when none is close, pointing at
  the task `list_param_values('state_alpha')` and the MCP tool
  `usda_nass_list_param_values` (conventions §5, ADR-0022), where 0.1.0 sent it and
  answered a count of 0 or an empty result, which cannot be told from a query without
  data. The comparison ignores case, as Quick Stats does (`state_alpha=va` counts what
  `VA` counts, recorded 2026-10-28), so a value upstream serves is never refused, and the
  value is sent as given; an enum member is read by its value, and the hint names the
  canonical spelling. A key with an operator (`state_alpha__LIKE`, `sector_desc__NE`) is
  checked against the columns and operators and its value sent as given. Unknown columns
  and operators still raise `InvalidRequestError` first, with the same text.
- The packaged lists are refreshed, all eleven fetched 2026-10-28T21:37:56Z to
  21:38:24Z: no value was added, removed or moved since 0.1.0's lists of 2026-10-25, in
  the six lists packaged before and the two derived ones. Each file's `fetched` is the
  full UTC time of its fetch, so `meta.retrieved_at` of a packaged answer is that time;
  the `enums.py` docstrings name 2026-10-28. `reference/README.md` lists each list with
  its fetch time, and `columns.csv`, unchanged, with the upstream snapshot it is rebuilt
  from, 2026-10-28T13:44:34Z, where its row named the snapshot of 2026-10-22.
- `list_param_values` answers `statisticcat_desc`, `unit_desc` and `domain_desc` from
  the package, no longer live. The live path's replay test uses a new
  `get_param_values/commodity_desc` fixture (recorded 2026-10-28); the
  `statisticcat_desc` fixture, which no test replays any more, is removed.
- `QueryTooLarge`'s hint for a whole query names the way through the limit: narrower
  filters, or `get_data` with `split_by_year=True` (the MCP tool `usda_nass_get_data`)
  on a bounded year range of at most 20 years in Python and over HTTP, 5 by default on
  the MCP server (`--split-years`) (conventions §8), where it said to split the query
  into several. A year over the limit on its own names narrower filters only.
- Adopted xippios-core 0.3.0, sdk-template v0.3.0 and conventions 1.22 (conventions §15).
- **BREAKING**: depends on `xippios-core~=0.3.0`, its `mcp`, `http` and `testing` extras
  likewise, from PyPI; a core minor keeps no compatibility with the one before it while
  core is 0.x (conventions §12).
- **BREAKING**: `list_param_values` answers a packaged parameter with `meta.endpoint`
  `"get_param_values"`, the operation the list was fetched from, `meta.retrieved_at` the
  list's `fetched` and `meta.vintage` `None` (ADR-0022, rule 1), where 0.1.0 wrote
  `"reference"` and the fetch date as `vintage`. The packaged files are core's
  packaged-list files, `{"param", "endpoint", "fetched", "records"}` with an optional
  `"note"`, converted without a request: values and order unchanged, the derived lists'
  query under `note`.
- **BREAKING**: the endpoint wrapper `api.get_param_values` returns
  `ParamValues(values, retrieved_at)`, read through `AsyncClient.get_answer`, where it
  returned the list alone: `retrieved_at` is a cached answer's stored time, else the time
  the answer arrived. The refresh script writes that time as a packaged list's `fetched`.
- **BREAKING**: the endpoint wrapper `api_GET` is `api_get`, imported from
  `xippios.usda.nass.api.api_get`, its fixtures under `tests/fixtures/api_get/`
  (conventions 1.22 §2 and §10). A wrapper's module and function carry the upstream
  operation name in snake case, here from the path: `/api/api_GET/` is `api_get`. The
  request URL and `meta.endpoint` (`"api_GET"`) are unchanged, and so are the tasks.
- The upstream snapshot is refreshed (2026-10-28) through `scripts/refresh_upstream.py`,
  the template's capture script filled for the api and param_define pages, with
  `markdownify==1.2.3` pinned in it and in the dev group; `docs/upstream/FETCHED.md`
  follows conventions §3 (the UTC time with `Z`, the attribution, one row per page with
  status, size and sha256), and the column-definitions table, which has merged cells, is
  kept as HTML. Upstream's content is unchanged since the snapshot of 2026-10-22.
  `scripts/refresh_reference.py` reads that HTML table before it writes any file, and
  reproduces `columns.csv` from it byte for byte; the refresh of the packaged lists
  rebuilt it from this snapshot, so its provenance row in the reference README names
  this snapshot's time.
- The README's "Upstream terms and attribution" displays the notice the NASS API Terms of
  Service ask every service that uses the API to display.

### Removed

- **BREAKING**: `params.PackagedValues`, `params.packaged_values` and
  `params.derived_values`: a packaged list is read with
  `xippios.core.PackagedList.load("xippios.usda.nass", name)` (ADR-0022).

## [0.1.0] - 2026-10-25

### Added

- `MCP_CAPS` in `tasks.py`: over MCP, `usda_nass_list_param_values` returns up to 1,000
  values (`ResultCap(max_rows=1000)`, the default 64 KB), since lists fetched live run past
  the default 200 rows (`statisticcat_desc` has 278); its note says the tool takes no
  filter and that a value past the cap is still accepted as a filter value by
  `get_counts` and `get_data` (conventions §8, ADR-0016).
- `scripts/refresh_reference.py --render-only` regenerates `enums.py` from the packaged
  lists, packaged and derived, without a request or a key.
- `get_acreage_forecasts`: the in-season acreage reports (March prospective plantings,
  June acreage, monthly forecasts), oldest first; `get_acreage` keeps the final figure.
- `get_prices_received`: monthly and marketing-year prices received for a commodity,
  state or national, as `PriceReceivedRecord` (projection with the period codes kept).
  Fixtures recorded 2026-10-22 for Iowa and national corn 2023.
- `get_acreage`: annual planted or harvested acreage totals of a crop, state or national,
  as `AcreageRecord` (projection; breakdowns and forecasts excluded by fixed filters).
  `AreaStatistic` names the two statistics. Fixtures recorded 2026-10-22 for Iowa and
  national corn 2023.
- `get_county_yield` and `get_county_production`: annual final county estimates
  (`agg_level_desc` COUNTY, `reference_period_desc` YEAR) for a crop and year, one or
  all states, as `CountyEstimateRecord` (projection with `value` and `cv_percent`
  parsed; utilisation and production practice kept apart). Fixtures recorded
  2026-10-22 for Delaware corn 2023.
- `ProgressStage` and `ConditionCategory` enums, derived by the refresh script from one
  national year of weekly rows (`reference/progress_stages.json`,
  `reference/condition_categories.json`, with the query recorded). `get_crop_progress`
  and `get_crop_condition` take them instead of strings.
- `get_crop_progress` and `get_crop_condition`: weekly state or national series from the
  Crop Progress survey (`statisticcat_desc` PROGRESS / CONDITION), as
  `CropProgressRecord`, a projection of `QuickStatsRecord` under upstream column names
  with `value` parsed. Fixtures recorded 2026-10-22.
- Filter-key validation (`params.validate_filters`): `get_counts` and `get_data` reject
  unknown columns and operators with `InvalidRequestError` before calling upstream,
  naming the closest valid column names.
- `xippios.usda.nass.enums`: `StrEnum` classes for the six packaged parameter lists,
  generated by `scripts/refresh_reference.py`.
- `get_counts` task and `api.get_counts` wrapper for `GET /api/get_counts`: the number of
  records a set of Quick Stats filters would return. Fixtures recorded 2026-10-22.
- `get_data` task and `api.api_GET` wrapper for `GET /api/api_GET`: published estimates
  as `QuickStatsRecord` (every column, `year` and `load_time` typed, `value_number`
  parsed). `get_data` checks the count first; `QueryTooLarge` above 50,000 records.
  Upstream's HTTP 413 maps to `QueryTooLarge`, its HTTP 400 "invalid query" for filters
  that match nothing maps to `NotFoundError`. Fixtures recorded 2026-10-22.
- `list_param_values` task and `api.get_param_values` wrapper for
  `GET /api/get_param_values`: the values a filter parameter can take. An unknown
  parameter (upstream: HTTP 400 `{"<param>": ["no value"]}`) maps to `NotFoundError`.
  Fixtures recorded 2026-10-22.
- Packaged reference data (`xippios.usda.nass.params`): the value lists of
  `source_desc`, `sector_desc`, `group_desc`, `agg_level_desc`, `freq_desc` and
  `state_alpha` (fetched 2026-10-22) and `columns.csv` from `param_define.md`.
  `list_param_values` answers those six from the package, with `meta.endpoint`
  `"reference"` and `meta.vintage` the fetch date; everything else stays live.
  `scripts/refresh_reference.py` rebuilds the files.
- Scaffold from [sdk-template](https://github.com/xippios/sdk-template): configured
  client for USDA NASS Quick Stats, empty task layer, MCP server and FastAPI router
  wired to it, test harness, CI and publishing.

### Changed

- The packaged lists are refreshed (fetched 2026-10-25): no row changed in any of the
  eight and no code disappeared, so only the fetch date moved, in `meta.vintage` of a
  packaged answer and in the `enums.py` docstrings; `reference/README.md` names 2025 as
  the year the two derived lists come from.
- Adopted xippios-core 0.2.0, sdk-template v0.2.0 and conventions 1.13 (conventions §15).
  `xippios-core~=0.2.0`, its extras likewise, from PyPI; CI runs pre-commit; the nightly
  `live.yml` runs the live tests at 01:51 UTC; mypy checks `scripts/`; the sdist ships no
  tests; `enums.py` is re-rendered by core's renderer (its first line only).
- `RATE_LIMIT` is `RateLimit(per_minute=30, burst=1)`, a self-imposed pace since Quick
  Stats documents no limit; it allowed a burst of 30 (ADR-0010).
- Replay tests read what was sent through `xippios.core.testing.sent_urls(route)` instead
  of `route.calls`, so no request carrying the key sits in a test's frame (ADR-0013).
- `test_upstream_answers` is a keyless reachability probe, a plain GET to `BASE_URL`
  through `httpx`, so it spends no keyed call.
- Updated to sdk-template v0.1.5: `.gitattributes` keeps `docs/upstream/` byte-exact,
  `.gitignore` covers `.env.*` and `.envrc.*`, the detect-secrets baseline skips
  `.copier-answers.yml`, `_client` exports `auth`, the MCP instructions and three commands
  are reworded.
- Projections keep `value` as the published string and expose `value_number` as a
  computed field that travels as a JSON number; `QuickStatsRecord.value_number` likewise.
  Projections are built with `UpstreamModel.project` (ADR-0008).
- Task-shaped functions skip the count check; their fixed filters keep results small and
  an over-limit answer still raises `QueryTooLarge`.
- Upstream's error shapes are mapped once in `_client.classify`; the wrappers use
  `get_json` and no longer inspect status codes. `scripts/refresh_reference.py` renders
  enums through `xippios.core.reference.render_str_enums`.
- `QueryTooLarge` is an `InvalidRequestError` (HTTP 422 through the adapter).

### Removed

- The `placeholder_api_key` fixture and `PLACEHOLDER_KEY` in `tests/conftest.py`, and
  `test_replay_tests_send_the_placeholder_key`: core 0.2.0's test plugin pins the
  placeholder key in every test not marked live and sets `NASS_API_KEY`, named under
  `xippios_placeholder_key_envs`, to it (ADR-0013).
- The `get_counts` mounts of eleven slice tests, whose tasks skip the count, and the
  fifteen fixtures no test replays.

### Security

- `virtualenv` bumped to 21.14.13 in `uv.lock` (GHSA-cx6f-vjhg-g3cc, CVE-2026-115586):
  the dev group's `pre-commit` dependency; the published wheel never carried it.
