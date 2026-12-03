- `docs/upstream/OBSERVED.md` says from recordings what Quick Stats does with more filters,
  which its documentation does not state: it keeps one bound on `week_ending` a query as on
  `year`, in the data as in the count, adds the records of a column given twice, narrows a
  list of values by filters and answers a malformed year with HTTP 500. No task changed.
  (https://github.com/xippios/sdk-usda-nass/issues/46, https://github.com/xippios/sdk-usda-nass/issues/52)
