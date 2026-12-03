- `docs/upstream/OBSERVED.md` notes from recordings what Quick Stats does with filters that
  its documentation leaves open, each note with what it leaves open. The data reads
  `year__GE` with `year__LE` as the count does and holds only the lower of two bounds on
  `week_ending`, one count reads a `state_alpha` given twice as alternatives, a list of values
  narrows by filters, and a malformed `year` is answered with HTTP 500. No task changed.
  (https://github.com/xippios/sdk-usda-nass/issues/52)
