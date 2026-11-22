# P3.0e — Final calibration replay and proposed scientific freeze

**State: PRE-FREEZE DRAFT. Not FROZEN. P3.1 HELD-OUT TEST NOT AUTHORIZED.**
This document does not authorize a test run, request a freeze certificate, or
promote code. It supersedes no existing safety barrier in
[`preregister-v1.md`](preregister-v1.md) or
[`calibration-inventory-v2.md`](calibration-inventory-v2.md).

## Immutable candidate definitions (fixed before independent evaluation)

- Original V4 detector, unchanged:
  `dbrouste/bat_full_spectrum_processing@db919efb8db0bca3692385383762b50e9cd3ae16`.
- P2.4 fixed gate library:
  `dbrouste/Bat-Chirp-Laboratory@b26236c0d431c7c287e689c09ce95b6b2df83999`.
- **Final P3 evaluator under calibration verification**:
  `dbrouste/Bat-Chirp-Laboratory@6e2ad6126dfa3a27989ccf15b81732d0e018912f`,
  `experiments/p31_independent_eval.py` (on isolated experimental branch).
- **Primary** (only predeclared candidate for superiority):
  `sweep8_and_normal_contrast8_ge6` = original V4 retained +
  additional fully tracked hybrids with complete track sweep at least 8 kHz,
  fixed STFT normal contrast at ±8 kHz at least 6 dB.
- **Secondary, descriptive ONLY**: `sweep_ge_8khz`.
  No choice between primary/secondary after held-out results.
- Exact original matching: one-to-one Hungarian assignment,
  `square_normals_v1`, seed time slack 1.5 ms,
  seed frequency-distance bound 18 kHz equivalent.
  Tracking n_fft, hop and search_margin unchanged/None;
  trim_echo_rebound=True.
- Frozen dataset manifest raw SHA-256:
  `de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31`.
  Do not modify WAV, JSON, manual review decisions or corpus membership.

## Predeclared success and report rules

1. **Primary paired effect:** difference in fraction of *manually annotated*
   chirps that are matched and tracked by the primary candidate vs V4 on
   the same recording cohort. No unmatched candidate from a partially annotated
   positive WAV is counted as a false positive.
2. **Negative nonregression:** proposal count and rate per reviewed negative
   recording hour must not increase in WAVs explicitly labelled `no_chirp`.
   Tracked proposals are **not** application-level biologically confirmed alarms.
3. **Session uncertainty:** paired cluster-bootstrap at recording-session
   level, seed=42, 2,000 draws. Support a gain only when the primary point
   difference is positive and the 95% cluster-bootstrap lower bound is >0
   with at least three recording groups, and a nonempty reviewed-negative
   denominator with no increased proposals.
4. **Inconclusive is a valid outcome:** missing reviewed negatives, fewer
   than three independent groups, unclear session provenance, a tie,
   confidence interval touching zero, integrity check failure, or increased
   negative proposals => **no promotion**.
5. Report V4, primary and secondary matched/tracked reference counts,
   negative tracked proposals, observed negative hours, paired improvement,
   uncertainty, SNR strata (<=15, between 15 and 35, >=35 dB),
   per-session breakdown, and *absolute* perpendicular geometric error in
   `kHz_eq` separately from historical vertical error in `kHz`.
   **Signed perpendicular error is not available in this pinned evaluator**
   and must not be represented as measured. All secondary measurements
   are descriptive and do not change the promotion rule.
6. Human review is required for any scientific promotion. Never auto-merge
   experimental detector code or change production thresholds.

## Verified historical calibration and P3.0e replay target

- P3.0d completed **success** in GitHub Actions run `44975031160`,
  testing original evaluator SHA `201d72477159f975b2e113e82fad1f78196b2892`.
- Previously checked calibration: 493 eligible manual references,
  203 reviewed-negative WAVs, five recording groups.
  V4 matched/tracked 401; primary 421; secondary 423.
  On reviewed negatives: V4 524 tracked proposals, primary 524,
  secondary 528.
- P3.0b inventory: `44964032037`. P3.0c synthetic matching:
  `44974751398`.
- **P3.0e new SHA** must replay the **same** full calibration and
  fully populate SNR, session, perpendicular diagnostics. If P3.0e
  fails, do not freeze, tune to test or open held-out files.
- P3.0e workflow is opt-in, one-shot, read-only against frozen dataset,
  with fresh output under `lab-scientific-experiments/p30e-evaluator-<run-id>`.
  It does **not** accept a test partition input.

## Remaining gates BEFORE ANY independent test

- Verify P3.0e run success on fixed code SHA, exact expected calibration
  counts and complete diagnostic cohorts; preserve its report SHA-256.
- Audit complete P3 evaluator and lock its exact Git SHA and file hashes.
  Replaying calibration cannot by itself establish independent performance.
- Confirm the final one-shot controller enforces signed-off FROZEN protocol,
  exact evaluator and P3.0c/P3.0e report hashes, nonce uniqueness, and
  no test execution during these checks. A JSON file marked `FROZEN`
  is **not** itself proof that human/scientific freeze conditions were met.
- Independent test availability is not yet inspected: it may contain too
  few `no_chirp` WAVs or independent sessions. In that case report the
  unsupported endpoints as **inconclusive**; do not re-split/tune the holdout.
- Only after the frozen protocol and executable safety guard are checked
  should exactly one P3.1 test run occur. P3.2 statistical reporting follows,
  then P3.3 human decision. No scientific deployment without approval.

**No action on the held-out test is authorized by this draft.**
