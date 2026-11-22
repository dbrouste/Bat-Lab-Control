# P4.2b — Negative acoustic review sampling (calibration only)

Refs #35 and P4.2 run #45002865108 (success).

- Input is existing P2 calibration per-WAV negative counts and immutable
  P2.4 primary additive-gate evidence, validated against P4.2 risk output.
- V4 had 524 *tracked proposals* across 203 reviewed no_chirp WAVs;
  102 of those WAVs produced at least one trajectory proposal.
- P2.4 primary additive candidate gate yielded 421 matched manual references
  vs V4's 401 *on calibration*, while negative tracked proposals remain 524.
  Additive gates cannot remove baseline V4 proposals.
- Generate a deterministic inspection queue of 20 highest-burden
  reviewed negative WAVs and 10 zero-proposal control WAVs. All records
  remain **no_chirp**; no new labels are applied.
- No WAV/JSON opened or copied; manifest raw SHA is verified without
  parsing any held-out IDs, and P3 results are not used for optimizing.
- Queue selection is *deliberately biased*: do not estimate population-wide
  false-positive rates from these 30 cases, or use them as an independent test.

## After reviewing acoustic causes

Develop an **isolated** post-tracking suppressor study on calibration with
paired per-track features for both: 1) manually annotated baseline-positive
chirps and 2) reviewed no_chirp baseline negative proposals. Candidate signals
might include slope/sweep, time-frequency continuity, normal spectral
contrast, harmonics or echo proximity. Study *losses on the exact annotated
positive references*; do not treat unannotated calls on positive WAVs as
negatives. Keep V4 intact and do not promote without a **new**, separately
frozen independent validation.

The one-shot trigger is a new JSON file added under
`control/p42b-review-requests/` on main after the PR merges.
