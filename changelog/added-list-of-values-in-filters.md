- `filters` of `count_data`, `get_data` and `list_param_values` takes a list of values for a column
  without an operator, `year` apart: `{"state_alpha": ["VA", "IA"]}` asks for the records of
  either, and each value is checked as a single one is. A list on `year` or under a key with an
  operator, an empty list, and a sequence that is neither a list nor a tuple, such as `bytes`, are
  refused with `InvalidRequestError` before a request. The MCP tools and the routes of 0.5.0
  refused every list, while a Python call was answered for each of these three but on `year`, bare
  or with a comparison, and on the ten packaged parameters without an operator.
  (https://github.com/xippios/sdk-usda-nass/issues/119)
