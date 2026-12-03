- `list_param_values` takes `filters`, checked as `count_data` checks them, and lists the
  values that Quick Stats gives beside them, such as the 48 classes of `CATTLE` for
  `class_desc`, and the empty list where no record matches. A list with filters is fetched
  live, a packaged one too, and kept for a day, and the cap's note of
  `usda_nass_list_param_values` names `filters`.
  (https://github.com/xippios/sdk-usda-nass/issues/48)
