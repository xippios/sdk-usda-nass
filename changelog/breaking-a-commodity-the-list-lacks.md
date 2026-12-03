- `count_data`, `get_data` and `list_param_values` with `filters` refuse a `commodity_desc`
  that the packaged list lacks before a request with `UnknownCode`, naming the closest
  commodities, `CORN` for `CORNN`, where it was sent as given. `commodity_desc` is the tenth
  packaged list, so `list_param_values("commodity_desc")` answers from the package without a
  request, and a value given with an operator, such as `commodity_desc__LIKE`, is not checked
  against the list, the way to a commodity newer than it.
  (https://github.com/xippios/sdk-usda-nass/issues/49)
