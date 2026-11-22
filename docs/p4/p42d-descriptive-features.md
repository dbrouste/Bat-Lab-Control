# P4.2d — comparison of previously extracted V4 trajectory features

Issue #35. The completed **P4.2c run 45005233703** generated exactly
401 manually matched and tracked calibration chirps and 524 V4 tracked
proposals on explicitly reviewed calibration no_chirp recordings.

This step reads ONLY that run's `report.json` and `paired_v4_features.csv`,
never original WAV, annotation JSON, manifest or independent test.
All input files are unchanged. Its output is created in a new run-specific
directory.

P4.2d produces P10/P25/median/P75/P90 plus per-WAV-median distributions,
measurement availability/missingness and a side-by-side Markdown comparison
for geometric and transverse spectral features. It **does not** fit a
classifier, optimize cutoffs, select a filter, use P3 test scores or
authorize scientific promotion.

Interpretation:
- V4 chirps from annotated positive WAVs: 401 tracked reference trajectories.
  The other manual references and unannotated proposals are NOT negatives.
- Only 102 of the 203 reviewed no_chirp WAVs contributed tracked negative
  proposals; 101 had none. These proposals are not automatically validated
  application-level false alarms.
- Individual tracks within a WAV are dependent. Feature percentiles and
  median-of-WAV-medians are *descriptive*, not independent confidence intervals.
- The existing calibration remains development evidence, not prospective
  independent validation.
- Next: inspect whether the features and their missingness are appropriate
  to pre-register a conservative post-tracking suppressor *on calibration only*,
  with explicit high-SNR recall and grouped nonregression checks. No automatic
  merge of scientific detector code.

The one-shot execution request is one new JSON file in
`control/p42d-compare-requests/` on controller `main` after PR tests pass.
