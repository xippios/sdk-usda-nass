- `count_data` and `get_data` refuse two filters on one column, such as `year__GE` with
  `year__LE`, before a request with `InvalidRequestError`, where they were sent: a pair of
  bounds on `year` or on `week_ending` was answered for another range, since Quick Stats keeps
  one of the two, and the other pairs, such as two bounds on `load_time`, are refused by the
  package's rule alone. A pair on `year` over 50,000 records raised `QueryTooLarge` from `get_data`
  after its count, which an `except QueryTooLarge` no longer catches. On `year` the refusal
  names `get_data` with `split_by_year=True`, which still takes `year__GE` with `year__LE`, and
  one call for each year. (https://github.com/xippios/sdk-usda-nass/issues/45)
