- `docs/upstream/OBSERVED.md` notes from recordings, with no task changed, what Quick Stats
  does with filters that its documentation leaves open, each note with what it leaves open.
  The data reads `year__GE` with `year__LE` as the count does, answers two bounds on
  `week_ending` with the weeks of the lower one and narrows a list of values by filters. A
  `state_alpha` given twice, `VA` and `IA`, counts 14, read as the two states taken as
  alternatives though 14 also fits a query that keeps `VA` and drops `IA`, and the one
  malformed `year` sent, `20x2`, was answered with HTTP 500, which the recordings do not
  tell from an outage. (https://github.com/xippios/sdk-usda-nass/issues/52)
