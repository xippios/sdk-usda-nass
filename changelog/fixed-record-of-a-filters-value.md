- `meta.request` holds a filter's `datetime`, which a call from Python may give, as the text that was
  sent, `2016-01-01 00:00:00`, where its JSON printed a `T` for the space. A whole number of another
  library, such as `numpy.int64`, is recorded as an `int`, where the answer could not be written as
  JSON. A member of a `(str, Enum)` or `(int, Enum)` class is sent as its value, which was recorded,
  where it was sent as its name. (https://github.com/xippios/sdk-usda-nass/issues/160)
