- An answer of `get_data` says in `meta.notes` what each code that its records print in
  place of a figure means, such as `(D)` in `value` and `cv_percent`, in the words of NASS's
  Quick Stats Glossary, one note a code with the records that print it, and names a code
  that the glossary does not define. The note stands where the MCP server's cap cuts the
  records. `models.VALUE_CODES` holds the glossary's eight codes, and the documentation's
  snapshot keeps its text as `docs/upstream/glossary.md`. (sdk-core ADR-0067,
  https://github.com/xippios/sdk-usda-nass/issues/53)
