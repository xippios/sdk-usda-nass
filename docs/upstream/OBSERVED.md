# What Quick Stats does but never documents

Notes, written by hand, on what USDA NASS Quick Stats' API does that no page of this
snapshot states (sdk-core's conventions §3, sdk-core ADR-0028). `api.md` documents the three
resources, `api_GET`, `get_param_values` and `get_counts`, their parameters, the operators
and four error messages, `param_define.md` the columns, and `glossary.md` the codes printed
in place of a figure, but not in which field. The status of each error answer,
the shapes of the answers, what a filter that Quick Stats does not know does and the sizes
below come from the wire, and `models.py`, `_client.classify`, `params.validate_filters` and
`tests/fixtures/` follow it. `scripts/refresh_upstream.py` neither writes nor checks this
file, and `FETCHED.md` lists it in a row of its own.

Each note ends with its probe: the date, the operation by its resource's name and the
sample. A sample recorded as a fixture is named by its path under `tests/fixtures/`, whose
`recorded_at` gives the time of the request, and a packaged list by its file, whose
`fetched` gives the time of its fetch. A probe that kept no answer names its request. The
first notes moved here on 2026-11-26 from the README, `CLAUDE.md`, `_client.py`, `params.py`,
`tasks.py` and the reference script, and no request was sent for them. The probes of
2026-12-03 were sent for this file (https://github.com/xippios/sdk-usda-nass/issues/52).

## Error answers

### A query over the limit: HTTP 413

A query that matches more than 50,000 records answers HTTP 413 with
`{"error":["exceeds limit=50000"]}`: the documented message, without its spaces around `=`,
in a list under `error`. The documentation names the message and no status. Corn alone,
`commodity_desc=CORN`, is over the limit.

Probe: 2026-10-22, `api_GET`; sample `tests/fixtures/api_get/exceeds_limit.json`.

### Filters that match no record: HTTP 400 from api_GET

`api_GET` of corn in Virginia in 1800 answers HTTP 400 with
`{"error":["bad request - invalid query"]}`, the message that the documentation gives to an
error in the query string, such as a wrong parameter name or value. `get_counts` of the same
filters answers HTTP 200 with `{"count":0}`.

Probe: 2026-10-22, `api_GET` and `get_counts`; samples `tests/fixtures/api_get/no_match.json`
and `tests/fixtures/get_counts/no_match.json`.

### An unknown parameter of get_param_values: HTTP 400

`get_param_values` of `param=not_a_column` answers HTTP 400 with
`{"not_a_column":["no value"]}`, keyed by the parameter as a list's answer is. A column's name
in another case and one as the documentation's table prints it are answered alike:
`param=COMMODITY_DESC` with HTTP 400 and `{"COMMODITY_DESC":["no value"]}`, where
`param=commodity_desc` lists the commodities, and `param=value` with HTTP 400 and
`{"value":["no value"]}`. The reading is that the case of a parameter's name counts, where a
value's does not ("A value's case is ignored"), and it stands on this one name. The table's
`CV %` was not sent, nor were `Value` and `CV (%)`, as a record of `api_GET` names the two
columns, so the refusal of `value` is not shown to come from its spelling.

Probe: 2026-10-22 and 2026-12-27, `get_param_values`; samples
`tests/fixtures/get_param_values/unknown_param.json`, recorded 2026-10-22,
`tests/fixtures/get_param_values/unknown_param_COMMODITY_DESC.json` and
`tests/fixtures/get_param_values/unknown_param_value.json`, recorded 2026-12-27, and
`tests/fixtures/get_param_values/commodity_desc.json`, recorded 2026-10-28.

### A malformed year: HTTP 500

Virginia's corn area planted with `year=20x2` answers HTTP 500 from `get_counts` and from
`api_GET`, each with a page of HTML that says "Please come back later". It is neither the
count of 0 of an unknown value nor the "bad request - invalid query" that the documentation
gives to a wrong parameter value. The page is the one of an outage, and the two recordings do
not tell the value from an outage as its cause. The ten requests sent in the 18 seconds before
it were answered with HTTP 200, which speaks for the value, the last of them a second before
it, to the same filters with `year=2012` and a bound on `load_time`. No other malformed value
was sent.

Probe: 2026-12-03, `get_counts` and `api_GET`; samples
`tests/fixtures/get_counts/corn_VA_area_planted_year_20x2.json` and
`tests/fixtures/api_get/corn_VA_area_planted_year_20x2.json`.

### A call without a key: HTTP 401, or the gateway's HTTP 403

`get_param_values` of `param=source_desc` without a key answers HTTP 401 with
`{"error":["unauthorized"]}`, the message that the documentation gives to a missing or an
invalid key, without a status. The answer names the server `Kestrel` and carries no
`content-type`: its status, these two headers and its body were read. No invalid key was
sent.

On another network the gateway in front of Quick Stats answered the same request with HTTP
403 and a page of HTML titled `403 Forbidden`, which names
`Microsoft-Azure-Application-Gateway/v2`, as the header `server` does. That network had got
the same page with a key two minutes before, so this 403 says nothing about the key. The
network that got the HTTP 401 is in the United States, and which rule of the gateway refuses
the other one is not known.

Observed: 2026-12-27, `get_param_values`; the request
`GET /api/get_param_values/?param=source_desc` of 2026-12-27, which kept no answer, sent at
03:20 UTC with a key and at 03:22 UTC without one from the refused network, and at 04:54 UTC
without one from the network in the United States
(https://github.com/xippios/sdk-usda-nass/issues/151).

## Filters

### One bound on year a query

Quick Stats keeps one bound on `year` in a query. Iowa with `year__GE=2023` and
`year__LE=2024` counts 31,461, and so does `year__GE=2023` alone, where 2023 counts 8,635 and
2024 counts 12,799. Iowa with `year__GE=2023` and `year__LT=2025` counts 1,425,389, far more
than `year__GE=2023` alone: the lower bound is dropped.

With `year__LE=2024` before `year__GE=2023` Iowa counts 31,461 as well, but that answer carries
`x-cache: Hit`, where the answer to the other order carries `Miss`. By the reading of "A column
given twice" it came from the cache of the proxy in front, so Quick Stats itself is not shown to
have read this order.

`api_GET` reads the pair as `get_counts` does. Iowa's corn prices with `year__GE=2023` and
`year__LE=2023` are 49 records, of the years 2023 to 2026, the current one, where `year=2023`
answers 13: the upper bound is not read. `api_GET` got the pair in this order alone and no
`year__LT`, and the count of the same filters was not sent, so the lower bound dropped beside
`year__LT` is shown for the count alone, and the other order by the cached count alone.

Probe: 2026-10-28, `get_counts`; samples `tests/fixtures/get_counts/IA_2023_2024.json`,
`tests/fixtures/get_counts/IA_2023_2024_le_first.json`,
`tests/fixtures/get_counts/IA_since_2023.json`,
`tests/fixtures/get_counts/IA_2023_2024_2023.json`,
`tests/fixtures/get_counts/IA_2023_2024_2024.json` and
`tests/fixtures/get_counts/IA_2023_lt_2025.json`. 2026-12-03, `api_GET`; samples
`tests/fixtures/api_get/corn_price_received_IA_year_ge_2023_le_2023.json` and, recorded
2026-10-22, `tests/fixtures/api_get/corn_price_received_IA_2023.json`.

### Two bounds on week_ending

Iowa's corn planted in 2024 is eleven weeks, of which 3 end from 2024-04-20 to 2024-05-10.
With `week_ending__GE=2024-04-20` and `week_ending__LE=2024-05-10` `api_GET` answers the 8
weeks that the lower bound gives: the upper bound does not hold beside the lower, on
`week_ending` as on `year`. Neither bound was sent alone, so the answer does not tell an upper
bound dropped beside a lower one from a `week_ending__LE` that Quick Stats never reads. Two
bounds were sent on no third column, and on `week_ending` neither in the other order nor to
`get_counts`.

Probe: 2026-12-03, `api_GET`; samples
`tests/fixtures/api_get/corn_progress_planted_IA_2024_week_ending.json` and, recorded
2026-10-22, `tests/fixtures/api_get/corn_progress_planted_IA_2024.json`.

### A bound on load_time holds

Virginia's corn area planted of 2012 is two records, loaded on 2015-06-03 and 2018-01-23.
With `load_time__GE=2016-01-01` `api_GET` answers the second alone: Quick Stats reads a date
as a bound on the column, which prints a date and a time. Neither a time of day nor another
operator was sent.

Probe: 2026-12-03, `api_GET`; samples
`tests/fixtures/api_get/corn_VA_2012_area_planted_load_time_ge_2016.json` and, recorded
2026-10-22, `tests/fixtures/api_get/corn_VA_2012_area_planted.json`.

### A column given twice

A column given twice counts the records of either value: on the two columns sent, Quick Stats
takes the values as alternatives, which its documentation does not state. Corn prices of 2023
count 1 for Virginia alone, 13 for Iowa alone and 14 with `state_alpha=VA&state_alpha=IA`, and
`api_GET` answers the two with 14 records, Virginia's one and the 13 that it answered for Iowa
alone. Virginia's records of 2012 at the state level count 1,972 with `commodity_desc=CORN`,
1,558 with `commodity_desc=SOYBEANS` and 3,530, their sum, with the two.

`state_alpha=IA&state_alpha=VA` counts 14 as well, but its answer, recorded within five seconds
of that of the other order, carries `x-cache: Hit`, where the other six of the run carry
`Miss`. The reading is that the proxy in front takes the two orders for one query and answered
from its cache, so Quick Stats itself is not shown to have read this order. `commodity_desc` was
recorded in one order, corn first. In the other order, soybeans first, the area planted in Iowa
in 2012 counted 21, the sum of 7 for soybeans and 14 for corn. The three answers carried
`x-cache: Miss`, so Quick Stats itself read that order, and none was kept.

No third column was given twice, no column three times or with the same value twice, and neither
`year` nor a key with an operator was. `get_param_values` got no column twice.

On this reading `filters` takes a list of values for every column but `year`, and for none
under a key with an operator. On a third column, for more than two values and beside the
`param` of `get_param_values` the list stands on the reading alone.

Probe: 2026-12-27, `get_counts` and `api_GET`; samples
`tests/fixtures/get_counts/corn_price_received_VA_2023.json`,
`tests/fixtures/get_counts/corn_price_received_VA_IA_2023.json`,
`tests/fixtures/get_counts/corn_price_received_IA_VA_2023.json`,
`tests/fixtures/api_get/corn_price_received_VA_IA_2023.json`,
`tests/fixtures/get_counts/corn_soybeans_VA_2012_state.json`,
`tests/fixtures/get_counts/corn_VA_2012_state.json` and
`tests/fixtures/get_counts/soybeans_VA_2012_state.json`, and of Iowa alone
`tests/fixtures/get_counts/corn_price_received_IA_2023.json`, recorded 2026-10-28, and
`tests/fixtures/api_get/corn_price_received_IA_2023.json`, recorded 2026-10-22. The live test of
2026-12-27 kept no answer of its three requests,
`GET /api/get_counts/?commodity_desc=SOYBEANS&commodity_desc=CORN&year=2012&state_alpha=IA&statisticcat_desc=AREA+PLANTED&agg_level_desc=STATE`
and the same with each commodity alone.

### No corn yield of a county outside the domain TOTAL

Corn yields by county with `domain_desc__NE=TOTAL` count 0 over every state and year. The
reading is that each stands under the `domain_desc` `TOTAL`. The same filters without
`domain_desc__NE` were not counted, so the 0 is not shown to come from the domain, the count
was sent for corn alone, and no recording shows an `__NE` that keeps records.

Probe: 2026-12-03, `get_counts`; sample
`tests/fixtures/get_counts/corn_yield_county_domain_not_total.json`.

### Filters narrow a list of values

`get_param_values` is documented with `param` alone and reads filters beside it.
`param=county_name` with `state_alpha=TX` lists 256 names, the 254 counties of Texas with
`OTHER COUNTIES` and `OTHER (COMBINED) COUNTIES`, and `param=class_desc` with
`commodity_desc=CATTLE` lists 48 classes. For filters that match no record, corn in Virginia
in 1800, it answers HTTP 200 and the empty list, `{"class_desc":[]}`, and not the HTTP 400 of
an unknown parameter. No filter with an operator was sent, and neither list was fetched whole.

Probe: 2026-12-03, `get_param_values`; samples
`tests/fixtures/get_param_values/county_name_TX.json`,
`tests/fixtures/get_param_values/class_desc_cattle.json` and
`tests/fixtures/get_param_values/class_desc_no_match.json`.

### A value's case is ignored

Corn in Virginia from 2012 counts 22,347 with `state_alpha=va`, where it counted 22,345 with
`state_alpha=VA` six days before: Quick Stats compares a value without regard to case.

Probe: 2026-10-22 and 2026-10-28, `get_counts`; samples
`tests/fixtures/get_counts/corn_VA_since_2012.json`, recorded 2026-10-22, and
`tests/fixtures/get_counts/corn_VA_since_2012_lowercase.json`, recorded 2026-10-28.

### An unknown column is ignored

`not_a_column=x` alone counts 57,873,464 records and is not refused: Quick Stats ignores a
column that it does not know, where the documentation gives "bad request - invalid query"
to a wrong parameter name.

Probe: 2026-10-22, `get_counts`; sample `tests/fixtures/get_counts/unknown_column.json`.

### An unknown value counts 0

`state_alpha=XX` counts 0 and is not refused, the answer of filters without data.

Probe: 2026-10-28, `get_counts`; sample `tests/fixtures/get_counts/unknown_state_alpha.json`.

## Answers

### A count is a JSON integer

`get_counts` answers `{"count":22345}`, the count a JSON integer, where the documentation's
example prints `{"count":"27"}`, a string.

Probe: 2026-10-22, `get_counts`; sample `tests/fixtures/get_counts/corn_VA_since_2012.json`.

### A record's fields

A record of `api_GET` holds 39 fields, every value a JSON string but `year`, a JSON integer
(`2012`), which the documentation's example prints as a string. Beside the fields of that
example it holds `state_fips_code`, `county_code`, `location_desc` and `CV (%)`, and it
spells `class_desc` in lower case, where the example prints `Class_desc`.
`Value` prints thousands with commas (`510,000`), `week_ending` is empty outside a weekly
series, and `load_time` prints a date and a time with three decimals and no zone
(`2018-01-23 08:13:26.000`).

Probe: 2026-10-22, `api_GET`; samples `tests/fixtures/api_get/corn_VA_2012_area_planted.json`
and `tests/fixtures/api_get/corn_progress_planted_IA_2024.json`.

### A code in Value is padded with spaces

A withheld figure of the Census prints `(D)` behind 17 spaces in `Value`, 20 characters in
all, and `(D)` without a space in `CV (%)`. Of the 117 counties of Kentucky's corn grain
production of 2012 three are withheld, and the others print a number in both fields. No other
code and no code of a survey is recorded.

Probe: 2026-12-03, `api_GET`; sample
`tests/fixtures/api_get/corn_production_census_KY_2012.json`.

### A record is about 900 bytes

A record of `api_GET` takes 920 to 970 bytes of JSON: 13 records of corn prices in Iowa take
11,992 bytes, 11 of corn planted in Iowa 10,391, 2 of corn planted in Virginia 1,866 and 117
of corn by county in Kentucky, as many as `get_counts` counts, 113,292. At that size 50,000
records are 46 to 48 MB, and an answer passes core's cache bound of 8 MiB from about 9,000
records, an estimate.

Probe: 2026-10-22, `api_GET`; samples
`tests/fixtures/api_get/corn_price_received_IA_2023.json`,
`tests/fixtures/api_get/corn_progress_planted_IA_2024.json` and
`tests/fixtures/api_get/corn_VA_2012_area_planted.json`. 2026-12-03, `api_GET` and
`get_counts`; samples `tests/fixtures/api_get/corn_production_census_KY_2012.json` and
`tests/fixtures/get_counts/corn_production_census_KY_2012.json`.

### The lists' lengths

Of the ten packaged parameter lists `domain_desc` is the longest, 618 values in 22,250
bytes of compact JSON, then `commodity_desc` with 467 values in 6,773 bytes, `unit_desc` with
373 and `statisticcat_desc` with 278, and the other six hold fewer than 60.

Probe: 2026-12-27, `get_param_values`; samples
`src/xippios/usda/nass/reference/domain_desc.json`,
`src/xippios/usda/nass/reference/commodity_desc.json`,
`src/xippios/usda/nass/reference/unit_desc.json` and
`src/xippios/usda/nass/reference/statisticcat_desc.json`.

### A list can take more than a minute

Two runs of the reference script on 2026-11-20 got the first three lists and no answer for
the fourth, `agg_level_desc`, within the client's read timeout of 60 seconds. One request
for it with a read timeout of 300 seconds was answered in 7.5 seconds with 11 values, so
Quick Stats answers the list and was slow at times
(https://github.com/xippios/sdk-usda-nass/issues/78).

Observed: 2026-11-20, `get_param_values`; the request
`GET /api/get_param_values/?param=agg_level_desc`, sent three times on 2026-11-20, kept no
answer.

### No header of a quota

No answer carries a header of a quota or of the requests left: each recording holds `date`,
`server` (`Kestrel`), `strict-transport-security`, `x-content-type-options`, `content-type`
on all but the HTTP 400 and the HTTP 413 of `api_GET`, and four headers of the proxy in front,
`x-author`, `x-proxyversion`, `x-cache` and `x-handler-apgw-05-12`. The documentation
states no rate limit.

Probe: 2026-10-22 and 2026-10-28, `api_GET`, `get_counts` and `get_param_values`; samples
`tests/fixtures/api_get/exceeds_limit.json`, recorded 2026-10-22,
`tests/fixtures/get_counts/IA_since_2023.json` and
`tests/fixtures/get_param_values/commodity_desc.json`, recorded 2026-10-28.
