- `docs/upstream/OBSERVED.md` notes from two recordings, with no task changed, that Quick Stats
  refuses `COMMODITY_DESC` and `value` as the `param` of `get_param_values` with HTTP 400, as it
  refuses `not_a_column`. `list_param_values` refuses both before a request, as it did, and
  `CV %` too, whose answer from Quick Stats stays unknown.
  (https://github.com/xippios/sdk-usda-nass/issues/123)
