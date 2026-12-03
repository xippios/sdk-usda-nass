- A filter key with `__` and no operator after it, such as `year__` or `state_alpha__`, is
  refused before a request with `InvalidRequestError`, as an unknown operator is, where it was
  sent as given and its value went unchecked.
  (https://github.com/xippios/sdk-usda-nass/issues/117)
