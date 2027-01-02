# Layout

The files that every source of the family holds are laid out once, in the tree of
sdk-template's README,
[What gets generated](https://github.com/xippios/sdk-template/blob/main/README.md#what-gets-generated).
This file holds what `xippios-usda-nass` adds to that tree, a module, a task file, a
script or a test of its own, each with what it holds, and the change that adds one updates it.

The import path is `xippios.usda.nass` (sdk-core ADR-0006); `src/xippios/` is a
namespace package, and so is `src/xippios/usda/`, the provider level.
Where the API's operation ids repeat across its services, `api/` keeps one module per service
instead, named after the service, and this file says so (conventions §2).

```
src/xippios/usda/nass/
  _client.py         the client's cache, core's MemoryCache, keeps the get_param_values
                     lookups for a day and the counts and the data for 300 seconds
  errors.py          QueryTooLarge, core's with the year, NARROW, RECORD_LIMIT,
                     SPLIT_CEILING (20) and MCP_SPLIT_YEARS (11), and what a refusal after
                     a count says was sent
  models.py          ApiGetResponse, GetCountsResponse and QuickStatsRecord, the records of
                     the three operations, and Column, the record of the column table;
                     VALUE_CODES, the codes printed in place of a figure in the glossary's
                     words, the one value set written by hand, and GLOSSARY_TITLE
  api/api_get.py     api_GET, the records for a set of filters, core's Answer
  api/get_counts.py  get_counts, the count of a set of filters, core's Answer
  api/get_param_values.py  get_param_values, the values of one parameter, beside the
                     filters where given, core's Answer
  tasks.py           count_data, get_data, list_columns and list_param_values; SPLIT,
                     core's Ceiling of the split by year, with its two option hooks for
                     --split-years; the notes on the codes that an answer's records print;
                     the look-up of the filters' values that a packaged list lacks, by core's
                     look_up
  params.py          PACKAGED_LISTS, the eleven packaged lists, the column table, COLUMNS,
                     and the ten lists of a parameter's values, PACKAGED_PARAMS; codes() with
                     core's check, columns(), check_column() and validate_filters(), every
                     check of the filters that sends nothing; REASON and listed_by(), what the
                     refusal of a value says
  reference/         the ten parameter lists, <param>.json, and columns.json, the column
                     table of docs/upstream/param_define.md; no enums.py, since no list
                     declares an enum
tests/
  fixtures/          recorded responses, <wrapper>/<case>.json, never hand-written
  test_refresh_reference.py  the reference script offline: its one Lists, its fetch, the
                     column table made from the snapshot without a request, the read
                     timeout of 300 seconds, a full run's ten requests and its stop
  test_refresh_upstream.py   the snapshot script's declaration: its three pages, the
                     seven that these cite and a run does not request, the converters,
                     the glossary's text read from its PDF and its stop, the attribution,
                     the client of the package's configuration, and a run's three
                     requests, six at most, the seventh refused before it is sent, and
                     its stop
  test_observed.py   docs/upstream/OBSERVED.md: each note's probe and the dates of its
                     samples, and no date of an answer in the package's own text
docs/upstream/       api.md and param_define.md, the two HTML pages converted to Markdown,
                     glossary.md, the Quick Stats Glossary's text read from its PDF, and
                     OBSERVED.md, the notes written by hand on what no page states
```
