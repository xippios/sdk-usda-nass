- `list_param_values` refuses a `param` that is no column before a request and says so, where
  Quick Stats refused it after one. The class stays `InvalidRequestError`, and the refusal
  names the closest columns. (sdk-core ADR-0041,
  https://github.com/xippios/sdk-usda-nass/issues/47)
