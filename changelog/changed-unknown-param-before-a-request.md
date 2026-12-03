- `list_param_values` refuses a `param` that is no column before a request, says so and names
  the closest columns. Quick Stats refused the one unknown name that was sent, `not_a_column`,
  after a request, and the class stays `InvalidRequestError`. A column in another case,
  `COMMODITY_DESC`, or as upstream's page spells it, `value` and `CV %`, is refused without its
  answer being known. (sdk-core ADR-0041, https://github.com/xippios/sdk-usda-nass/issues/47)
