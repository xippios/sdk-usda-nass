- `count_data` and `get_data` refuse a `year`, bare or with `__LE`, `__LT`, `__GT`, `__GE` or
  `__NE`, that is no whole year before a request with `InvalidRequestError`. `year=20x2` was
  sent four times and raised `UpstreamError` with the page of an outage, which an
  `except UpstreamError` no longer catches. A whole year is an integer or a text of digits,
  and a pattern of `__LIKE` or `__NOT_LIKE` stays unchecked.
  (https://github.com/xippios/sdk-usda-nass/issues/45)
