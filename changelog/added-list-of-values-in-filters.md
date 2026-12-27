- `filters` of `count_data`, `get_data` and `list_param_values` takes a list of values for a column
  without an operator, `year` apart: `{"state_alpha": ["VA", "IA"]}` asks for the records of
  either, and each value is checked as a single one is. A list on `year` or under a key with an
  operator, and an empty list, are refused with `InvalidRequestError` before a request. The MCP
  tools and the routes of 0.5.0 refused every list, while a Python call took two forms that are
  refused now: a list under an operator, comparisons on `year` apart, and an empty list without an
  operator on a column other than `year` and the ten packaged parameters.
  (https://github.com/xippios/sdk-usda-nass/issues/119)
