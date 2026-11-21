# P3.0b — Calibration provenance and independent-test lock (2026-11-22)

**Status: INVENTORY ONLY; NOT FROZEN. P3.1 is NOT authorized.** This file extends
[preregister-v1.md](preregister-v1.md), without replacing its hard stops.
It is a predeclared scientific plan, not an observed test result.

## Scientific implementations and fixed choices

All three branches share a pinned V4 detector SHA:
\`db919efb8db0bca3692385383762b50e9cd3ae16\`
(from \`dbrouste/bat_full_spectrum_processing\`).

- V4 reference: existing original detector seeds, existing tracking and matching,
  no replacement or removal of V4 candidates.
- **Primary experimental candidate**: hybrid seed union from P2 (commit
  \`0f15f11973b5e9c17444a8805a37152a0cfce197\`), accept only *additional*
  tracked seeds with full tracked frequency sweep \`>= 8.0 kHz\` **and**
  median fixed-STFT perpendicular normal contrast \`+/- 8 kHz >= 6.0 dB\`.
  Exact gate name \`sweep8_and_normal_contrast8_ge6\` in P2.4 implementation
  \`b26236c0d431c7c287e689c09ce95b6b2df83999\`. Keep all V4 seeds.
- **Secondary diagnostic candidate**: same hybrid seeds with the *additional*
  tracked sweep gate \`>= 8.0 kHz\`, without the contrast gate.
  Exact name \`sweep_ge_8khz\` at the same P2.4 SHA.
- Grouped descriptive method: P2.5 SHA
  \`73620647a45be031dc5e314f60ccbb0def3a68d4\`.
  Calibration: \`manifest_session\`, 5 groups, deterministic seed 42,
  2,000 cluster-bootstrap resamples.
- Frozen corpus manifest **raw-file SHA-256**:
  \`de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31\`.
  Do not parse/preview the independent test entries in this inventory.
- Candidate code SHA is shared for both gates. A separate P3.1 evaluator
  SHA, exact matching thresholds and runtime package versions remain to be
  pinned and tested on *calibration* before final FROZEN status.

## Calibration evidence and limitations

P2.4 reports 493 manually annotated references, 37 positive WAVs and 203
explicitly reviewed \`no_chirp\` WAVs. The reference V4 baseline is 401
matched references and **524 tracked proposals** on the reviewed negative WAVs.
The primary gated hybrid gives 421 matches / 524 negative proposals;
the secondary gives 423 / 528. These values are calibration-only; they do
not support a claim of improved independent generalization. The primary
variant is selected *before* evaluating the held-out test, and the
secondary variant must not supplant it based on test results.

Tracked proposals are not necessarily final species-level event alarms.
Unannotated additional detections in partially annotated positive WAVs
are unscored — NEVER false positives. No WAV/JSON/manual labels/decisions
or original records may be modified. No experimental science code merges.

## Planned P3.1 endpoints — still subject to executable verification

Primary paired endpoint: additional uniquely matched manually annotated
chirps over unchanged V4, divided by the same denominator of eligible
manual references. Keep exact matching, one-to-one assignment,
deduplication, transverse-error metric and SNR thresholds fixed to the
verified calibration replay; these settings require SHA-level confirmation
before locking P3.1.

**Predeclared negative constraint:** the primary candidate must not increase
the count/rate of tracked proposals on WAVs explicitly labelled
\`no_chirp\` compared with V4, evaluating exactly the same negative cohort.
Normalize to observed recording hours. Never count unmatched proposals on
partially annotated positive WAVs as negatives.

**Interpretation rule:** call the primary improvement independently supported
only if its paired recall difference is strictly positive, the
predeclared 95% uncertainty lower bound is >0, and the negative-proposal
rate is not increased. Any missing denominator, tie, increased proposal
rate, insufficient independent groups, inconclusive interval, or integrity
error leaves V4 as production reference and forbids scientific promotion.
This is intentionally conservative, not an optimization loop.

Secondary metrics: signed perpendicular geometric error, trajectory
completeness, SNR strata (<=15 dB, 15–35 dB, >=35 dB), per-session
heterogeneity, failure classes and the secondary sweep candidate.
The secondary candidate is descriptive only; no post-hoc winner choice.
Report effect sizes, raw counts, denominators, bootstrap method and all
uncertainty. Grouped inference must use independent sessions if available;
**one test session cannot support a session-clustered confidence interval**.
A test split with no reviewed negative WAVs cannot validate the negative
constraint. In either case, report the limitation and do not promote.

## Hard gate and remaining tasks

\`scripts/p30_freeze_inventory.py\` is a calibration **inventory** tool:
it reads only pre-existing P2/P2.4/P2.5 calibration outputs, hashes
\`dataset-v1/manifest.csv\` **as raw bytes**, and hashes its own code and
protocol. It checks counts, fixed gate names, exact scores, session bootstrap
parameters, reference/negative disjointness and no-test/no-merge flags.
The only emitted identity information is input-file SHA-256.
No test file enumeration or WAV/JSON opening is performed.

P3.1 MUST stay closed until:

1. The inventory one-shot run succeeds on the Windows runner and its local
   JSON is reviewed against hashes and calibration evidence.
2. The independent evaluator implementation, environment, candidate
   parameters, exact one-to-one matching/deduplication/tolerance and
   geometry rules are pinned and re-run reproducibly on calibration.
3. A **separate** one-shot workflow has been reviewed for immutable
   output, no duplicate requests, no tuning and strict split validation.
4. The final protocol is explicitly marked FROZEN in a reviewed PR
   **before** the independent run; any inconsistency is a stop, not an
   invitation to retry or tune.

P3.2 is analysis only. P3.3 is a human scientific decision; even clear
performance differences cannot auto-merge the detector or production thresholds.
