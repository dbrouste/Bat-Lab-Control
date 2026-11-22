# P3.1 — Frozen scientific evaluation protocol (2026-11-22)

**Status: FROZEN. Authorizes one controlled independent test only.**
**This is not scientific promotion authorization and not an authorization to retune.**
Signed-off scope was confirmed in the project conversation on 2026-11-22
with the user's affirmative instruction to proceed. This is an operational
record, **not a cryptographic signature**. The immutable exact certificate
used by the runtime is `control/p31-freeze/freeze-20261122.json`.

The release is valid only while the certificate, script, workflow, exact
SHA and P3.0g readiness proof all agree. Pre-freeze documents
`preregister-v1.md`, `calibration-inventory-v2.md`, and
`p30e-final-pre-freeze.md` are historical evidence and remain unchanged.

## Frozen code, dataset and evidence

| Object | Immutable identifier |
|---|---|
| Corpus manifest raw SHA-256 | `de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31` |
| Reference V4 Git SHA | `db919efb8db0bca3692385383762b50e9cd3ae16` |
| P2.4 gate implementation Git SHA | `b26236c0d431c7c287e689c09ce95b6b2df83999` |
| Evaluator Git SHA | `6e2ad6126dfa3a27989ccf15b81732d0e018912f` |
| Evaluator file SHA-256 | `02abfa792ebda03e31c0100e03ecbd0c246f1b59b5028a4db7197b66ffd7750f` |
| P3.0c matching evidence SHA-256 | `34ac3b730620fefb3e63231d2a56ce77c4401c7991bae3b62ab411e0c36b2aa8` |
| P3.0e final calibration report SHA-256 | `4ab559b5de688f328ecb15116cd45ff4b2bdfa455096d69df74d8d5af4f31ce9` |
| P3.0f readiness evidence SHA-256 | `0f00dd11a3494665e201b20b8cebe84049d7e42807e7133b42209360e2a4dfd7` |
| P3.0g preflight run | `44999022572`, completed success; no test accessed |

The controller guard source, its synthetic tests and workflow are
committed before the single triggering request. The workflow checks the
exact freeze certificate and raw evidence; the pinned scientific Git
commits, dataset manifest and outputs must not change. No package or
parameter retuning between P3.0e and P3.1. Use the previously validated
runner Python environment.

## Predeclared comparison, fixed before independent access

- Retain all original V4 candidates. **Primary**:
  `sweep8_and_normal_contrast8_ge6`, additional hybrid candidates
  only after full tracked frequency sweep >=8 kHz and fixed-STFT
  perpendicular normal contrast at +/-8 kHz >=6 dB.
- **Secondary**: `sweep_ge_8khz`, strictly descriptive; never select
  it instead of the primary after seeing the test.
- Original one-to-one Hungarian assignment; geometry
  `square_normals_v1`, seed slack **1.5 ms** and normalized frequency
  limit **18 kHz equivalent**. Detector/reference/trackers unchanged.
- Main paired endpoint: (primary chirps matched **and tracked**
  minus V4 chirps matched **and tracked**) / same number of eligible
  **human-annotated** chirps. Record absolute counts and denominators.
- Independently reviewed `no_chirp` WAVs only: tracked proposal
  count and proposals/hour for primary and V4, based on exactly the same
  observed negative duration. **No increase allowed**; this is a
  proposal non-regression criterion, not an end-to-end alarm FP rate.
- The many unannotated chirps in partially annotated positive WAVs
  are *unscored*; never penalize unmatched candidates on these WAVs.
- Inferential check: paired session-cluster bootstrap with seed 42
  and **2,000** resamples; require strictly positive point gain and
  strictly positive lower bound of 95% interval. Need at least **3
  independent recording groups**, reviewed negatives and positive
  negative-duration denominator. Missing support, negative increase,
  tie or CI crossing 0 => **not demonstrated**, no promotion.
- Descriptive-only: SNR strata <=15, 15-35, >=35 dB, per-session
  differences, absolute perpendicular geometric error `kHz_eq`,
  historical vertical error `kHz`, secondary candidate. Signed
  perpendicular error **is not available in this pinned evaluator**;
  no unsupported signed claim.
- **Decision:** baseline V4 remains production reference unless the
  predeclared criteria pass AND a human makes a separate P3.3
  scientific promotion decision. No automatic merge/deployment.

## Execution uniqueness and frozen interpretation

Only `control/p31-one-shot-requests/p31_once_20261122.json` can trigger
P3.1 on main. Only request nonce
`p31-frozen-once-20261122-01` is valid.
The guard must verify the certificate and all P3.0e/f/g evidence
*without opening independent recordings*, then create exclusively:
`Python-data/lab-scientific-experiments/p31-independent-test-one-shot-20261122.lock`.
The existence of that file irrevocably consumes the attempt. A duplicate
job, GitHub rerun, crash or partial failure **must never automatically
delete the lock, read the test again or trigger tuning**.

After successful consumption, the original pinned evaluator may open
the test partition exactly once, and write new results under
`lab-scientific-experiments/p31-independent-<GITHUB_RUN_ID>`. It must
not change source WAV, JSON or manifest.

Interpret the test data as found, including if there are **zero**
reviewed `no_chirp` WAVs or too few independent sessions. No re-splitting,
substituting secondary gates, new thresholds, repeated passes or
opportunistic tests based on independent outcomes.

**Even if the run succeeds, scientific code promotion is not approved.**
