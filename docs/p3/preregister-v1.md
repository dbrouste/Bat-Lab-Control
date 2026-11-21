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
