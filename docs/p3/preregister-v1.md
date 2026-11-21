# P3 — preregistered independent validation (draft, NOT FROZEN)

Status: **DRAFT / BLOCKED**. This document does not authorize running or reading the held-out test. Issue #22 tracks completion.

## Known provenance (from checked P2 workflow definitions)
- P2.4 controller run: 44945316237; experiment SHA `b26236c0d431c7c287e689c09ce95b6b2df83999`; reference detector SHA `db919efb8db0bca3692385383762b50e9cd3ae16`.
- P2.5 controller run: 44945648853; experiment SHA `73620647a45be031dc5e314f60ccbb0def3a68d4`; reference detector SHA `db919efb8db0bca3692385383762b50e9cd3ae16`; controller run head SHA `a58569811f9b7e4f6f3a0c39d12d241ba887d492`.
- Calibration cohorts from workflow assertions: 493 manual references, 203 explicitly reviewed `no_chirp` WAVs. These are **not** held-out counts.
- Local calibration outputs: `lab-scientific-experiments/p24-44945316237` and `lab-scientific-experiments/p25-44945648853` under runner Python-data. GitHub success alone is not evidence of numerical scientific validity.

## Required freeze manifest (complete before any P3.1 run)
- Exact SHA for each candidate implementation (V4, hybrid sweep >=8 kHz, hybrid + perpendicular contrast), reference detector, controller workflow, dataset/annotation manifest, dependency lock and script.
- Immutable hashes for reference lists and eligible negative WAV identifiers; no opening, listing or preview of held-out files during freeze.
- Candidate parameters, matching tolerance, one-to-one assignment and deduplication rules, evaluation code and reporting schema.
- Primary endpoint, predeclared success margin and multiplicity policy; specify in advance whether selection is based on sensitivity subject to a fixed false-proposal constraint, or a weighted composite. Do not choose after observing test results.
- Document independent grouping units (recording session/site/individual if known), and exact cluster bootstrap seed/replicates.
- Reproducibility check on calibration-only fixtures; immutable manifest reviewed and merged before test.

## Planned endpoints (definitions must be locked)
1. Matched manual references / eligible manual references (paired across candidates), with trajectory geometric transverse error and signed errors.
2. Number of tracked proposals on explicitly reviewed `no_chirp` WAVs, also normalized per recording duration when available.
3. SNR strata and geometry strata predeclared from calibration only; confidence intervals clustered by session, and paired differences against V4.
4. Per-session stability and failure categories; publish raw counts, denominators and uncertainty, not just percentage gains.

## Annotation safety
- Partially annotated positive WAVs must **never** contribute negatives. Unmatched proposals there are **unscored**, not false positives.
- Never alter WAV, JSON, manual decisions, labels or original dataset.
- No promotion/merge of scientific detector code or production thresholds without explicit human approval.

## Hard stop / P3.1 guard
Before any test access: verify manifest complete, all hashes resolvable, no active or duplicate P3 run, one-shot unique request, output destination new and immutable, code read-only, no scientific changes. If any check fails, stop. Once frozen, evaluate once without tuning; report deviations transparently. P3.2 is analysis-only; P3.3 is a human scientific decision.

## Outstanding scientific decisions
The primary endpoint, acceptable false-proposal budget, matching tolerance and candidate SHA mapping must be explicitly finalized before this status can change to FROZEN. No held-out evaluation is permitted while status is DRAFT.

## Calibration-only verification addendum (22 November 2026)
Source: successful P2.4/P2.5 GitHub job logs, not held-out data. Both jobs completed with five unit tests passing. GitHub Actions published **no artifacts** for these runs; numerical summaries below are extracted from logs, while complete report.json files remain on the Windows runner.

| Fixed candidate | Matched / 493 | Proposals on 203 no_chirp WAVs | Extra proposals vs V4 |
|---|---:|---:|---:|
| P2 hybrid all extras | 423 | 531 | +7 |
| Sweep >= 8 kHz | 423 | 528 | +4 |
| Sweep >= 8 kHz + normal contrast 8 kHz >= 6 dB | 421 | 524 | 0 |
| V4 reference (derived from reported delta) | **not independently verified** | 524 | 0 |

These are *proposals*, not a per-WAV false-positive rate. The negative-WAV cohort has a high background count (524 tracked proposals for V4), so the primary endpoint and acceptable false-proposal budget must be fixed carefully. Do not imply 0 false positives for the contrast gate: it only removes the four **additional** proposals compared with V4. P2.4 also reports 89 unscored candidates in incompletely annotated positive WAVs: do not count these as false positives.

P2.5 groups by `manifest_session` (five groups), uses seed 42 and 2,000 cluster bootstrap replicates. For sweep >= 8 kHz, the calibration weighted score delta versus P0 is 0.035321; percentile 95% interval [0.017014, 0.107262]. This interval describes *reused calibration* and is not evidence of independent generalization. Extra negative proposals per hour versus V4: 15.866 (bootstrap interval [0, 67.422]).

### Remaining blockers before FROZEN
1. Read and hash complete P2.4/P2.5 runner reports, plus candidate implementation and dataset manifests, without touching the held-out partition.
2. Resolve candidate SHA and exact parameter mappings, especially V4 baseline and matching tolerances.
3. Specify primary endpoint and acceptable tradeoff (gain in recall versus proposals/hour) *before* held-out evaluation.
4. Validate read-only runner script, unique request, deduplication and output immutability. The existing PR is documentation-only and does **not** enforce these guards at runtime.

## Proposed decision hierarchy (requires frozen implementation)
Primary comparison is paired matched-reference recall versus V4, constrained by the number of tracked proposals per hour on explicitly reviewed no_chirp WAVs. A candidate cannot be promoted based on a score alone if its negative-WAV proposal burden is worse. Report absolute counts, differences and session-clustered intervals. When superiority or non-inferiority is uncertain, retain V4 and label result inconclusive rather than optimize on held-out data.

Secondary: signed perpendicular trajectory error, SNR strata, session heterogeneity and weighted historical calibration score. No parameter selection on the held-out partition; no automatic promotion. The calibration-preferred conservative candidate is sweep >= 8 kHz plus normal contrast 8 kHz >= 6 dB (421 matched, 524 negative proposals), but this is a **candidate**, not a frozen decision or evidence of test performance.

Human input is **not needed** for documentation and reproducibility preparation. It **is needed** for any scientific promotion decision. P3.1 remains blocked until a verified immutable manifest and executable guard exist.
