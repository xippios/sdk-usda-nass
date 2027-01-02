- The package depends on `xippios-core~=0.5.6`, its extras likewise, where it took `~=0.5.0`:
  `count_data`, `get_data` and `list_param_values` look a newer value up by a method that core has
  since 0.5.6, so an environment that holds an older core 0.5 does not resolve with this version.
  It is updated to sdk-template v0.5.1, from v0.5.0, and applies conventions 1.35.
  (https://github.com/xippios/sdk-template/releases/tag/v0.5.1,
  https://github.com/xippios/sdk-usda-nass/issues/163)
