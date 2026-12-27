# Reference data for USDA NASS Quick Stats

Code lists and column definitions ship here, versioned with the package, and load through
`xippios.core.PackagedList` and `xippios.usda.nass.params` (built on `xippios.core.reference`):

```python
from xippios.core import PackagedList
from xippios.usda.nass.params import PACKAGE, columns

states = PackagedList.load(PACKAGE, "state_alpha")
[record["state_alpha"] for record in states.records]  # ['AK', 'AL', ...], no network call
[c.column_label for c in columns()]  # every Quick Stats column, the name a filter takes
```

Each `reference/<name>.json` holds `{"param", "endpoint", "fetched", "records"}`:
upstream's records under upstream's field names, a value list as records of one field named
by its Quick Stats parameter, written by `/refresh-reference-data`'s script on core's frame
with `PackagedList.write`, never by hand, and read with `PackagedList.load`. `columns.json`
is the column table of the snapshot `docs/upstream/param_define.md`, each cell as the page
prints it, from which `Column` reads `column_label`, the name a filter takes, and its
`endpoint` the page's URL, since no operation serves it: the same script makes it without a request, with
`--only columns` after each refresh of the snapshot. One row per file: Origin is the
endpoint it was fetched from, or the `docs/upstream/` file it was made from; Fetched is the
UTC time of that fetch, or the snapshot's `Fetched` time for the file made from it.

| File | Origin | Fetched |
| --- | --- | --- |
| `source_desc.json` | `GET /api/get_param_values?param=source_desc` | 2026-12-27T04:54:34Z |
| `sector_desc.json` | `GET /api/get_param_values?param=sector_desc` | 2026-12-27T04:54:36Z |
| `group_desc.json` | `GET /api/get_param_values?param=group_desc` | 2026-12-27T04:54:38Z |
| `agg_level_desc.json` | `GET /api/get_param_values?param=agg_level_desc` | 2026-12-27T04:54:42Z |
| `freq_desc.json` | `GET /api/get_param_values?param=freq_desc` | 2026-12-27T04:54:44Z |
| `state_alpha.json` | `GET /api/get_param_values?param=state_alpha` | 2026-12-27T04:54:46Z |
| `statisticcat_desc.json` | `GET /api/get_param_values?param=statisticcat_desc` | 2026-12-27T04:54:48Z |
| `unit_desc.json` | `GET /api/get_param_values?param=unit_desc` | 2026-12-27T04:54:50Z |
| `domain_desc.json` | `GET /api/get_param_values?param=domain_desc` | 2026-12-27T04:54:55Z |
| `columns.json` | `docs/upstream/param_define.md` (snapshot of https://quickstats.nass.usda.gov/param_define) | 2026-12-27T08:37:05Z |
| `commodity_desc.json` | `GET /api/get_param_values?param=commodity_desc` | 2026-12-27T04:54:40Z |
