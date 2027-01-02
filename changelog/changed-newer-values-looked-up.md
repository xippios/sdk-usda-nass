- `count_data`, `get_data` and `list_param_values` with `filters` take a value that Quick Stats added
  to one of the ten packaged lists after the package was built, where they refused it: a value that
  the packaged list lacks is looked up in Quick Stats' own list, which the process keeps a day, and
  is sent as given where that list holds it. A value that Quick Stats' list lacks too, a mistyped one
  among them, is refused with `UnknownCode`, which names the day that list was read and its closest
  values, where it named the packaged list and sent nothing, while an empty list and a whole number
  for a packaged column are refused before the first look-up, and a refusal that follows a count
  names the values looked up and the lists that hold them. Each list read is one request more, so
  one call sends at most 11 requests in `count_data` and in `list_param_values`, where each sent 1,
  12 in `get_data`, where it sent 2, and with `split_by_year` 33 for 11 years, where it sent 23, and
  51 for 20, where it sent 41.
  (sdk-core ADR-0074, https://github.com/xippios/sdk-usda-nass/issues/169,
  https://github.com/xippios/sdk-usda-nass/issues/174)
