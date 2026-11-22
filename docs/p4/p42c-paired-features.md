# P4.2c — Exploratory V4 trajectory features, calibration only

Issue #35. Prior P4.2b run #45003861016 succeeded, producing 20
high-proposal calibration negative WAVs containing 216 baseline tracks
and 10 zero-proposal WAV controls. These are inspection targets only.

## Scope

- Use original P2 frozen calibration identities: 493 annotated chirps in
  37 positive WAVs, plus 203 explicitly reviewed **no_chirp** WAVs.
- Import frozen Git SHA `b26236c0d431c7c287e689c09ce95b6b2df83999`
  (experimental laboratory functions), original V4 SHA
  `db919efb8db0bca3692385383762b50e9cd3ae16`.
- Validate *existing* P2 baseline associations. Extract predicted-track
  morphology and fixed-STFT transverse profiles for **baseline tracked
  manually matched positive references** and **all 524 baseline tracked
  proposals on explicitly reviewed negative WAVs**.
- Unmatched positive-WAV candidates are *unscored* — never negative.
- All fields come from the predicted trajectory and source audio, not
  annotation geometry. Labels only define the class for descriptive comparison.
- Frozen dataset manifest is **hashed as opaque bytes**, never parsed to
  enumerate the previously consumed independent test.
- Read source WAV/JSON only under `dataset-v1/calibration/`. Historical
  original files and independent test recordings are never opened.
- Store an immutable new CSV with track features, a JSON report of per-cohort
  medians and missingness. Both are **diagnostic outputs**, not training labels
  or independent estimates of specificity.
- No new detector threshold, postfilter, scientific merge or P3 replay.
- Explicitly admit limits: negative tracks are proposals, not adjudicated
  final false alarms; positive annotations are incomplete; sessions cannot
  be inferred from frozen test-containing manifest.

## Next stage

After reviewing descriptive distributions and data quality, *separately*
predeclare post-tracking suppressor hypotheses on calibration. Require
preservation of high-SNR manually tracked V4 chirps and paired negative
proposal reduction; do not claim independent benefit until new disjoint
sessions and a new frozen protocol are available.

Trigger after merge via **one new** file at
`control/p42c-feature-requests/*.json`; the workflow then pins source
commits and writes a new local report. No independent data is re-run.
