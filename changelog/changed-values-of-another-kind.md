- A filter's value that is no text, no whole number and no date, such as `None`, a float, a bool or
  a set, is refused with `InvalidRequestError` before a request, in the same words on every column
  but `year`, with an operator or without, alone or in a list. Only a call from Python could give
  one, and where the package refused it for no other reason it was sent as its text, `None` as an
  empty parameter that `meta.request` left out. The kind of every value, a `year` that is no whole
  year and a list that its key does not take are checked before the packaged lists, so a call that
  holds one of them behind an unknown code raises `InvalidRequestError`, over MCP and HTTP too,
  where it raised `UnknownCode`. (https://github.com/xippios/sdk-usda-nass/issues/160)
