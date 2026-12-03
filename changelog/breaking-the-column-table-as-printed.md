- `columns.json` and the `Column` records of `params.columns()` hold the page of column
  definitions as printed, `column` such as `commodity_desc (Commodity)` and `max_length` as
  text such as `"80"`, where `column` held the name that a filter takes and `max_length` an
  integer, and `column_label` and `max_length_number` stand beside them with those readings.
  The table ships as the packaged list `reference/columns.json`, read with core's
  `PackagedList`, in place of `reference/columns.csv`, and carries the time of the
  documentation's snapshot that it is made from. (sdk-core ADR-0060,
  https://github.com/xippios/sdk-usda-nass/issues/47,
  https://github.com/xippios/sdk-usda-nass/issues/124)
