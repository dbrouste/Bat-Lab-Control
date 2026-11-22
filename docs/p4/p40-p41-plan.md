# P4.0/P4.1 — read-only scientific closure

Issue #35. P3.1 run 44999371210 is a consumed **one-shot** independent test.
P3.2 run 44999580207 produced the immutable aggregate; it cannot justify
scientific promotion with one recording group and zero explicitly reviewed
no_chirp WAVs. V4 remains reference.

The opt-in P4 workflow reads only the already computed P3.2 summary,
existing calibration P2/P2.5 report JSON and reviewed-positive/negative
calibration CSVs, and hashes the frozen manifest **as raw bytes only**.
It must never enumerate test membership, inspect held-out WAV/JSON, run a
detector, or retune candidate thresholds. It emits only aggregate counts
into a new immutable output directory and never lists original paths.

Existing P2 calibration contains 493 annotated reference chirps,
37 positive WAVs, 203 explicitly reviewed no_chirp WAVs and five grouping
sessions. This is calibration evidence, **not** a new independent
holdout. Incompletely annotated positive WAVs are never reclassified as
negative. There are zero verified new independent cohorts.

## Next steps

1. Review the P4 inventory and its provenance hashes.
2. Assemble *new* sessions with explicit human-reviewed negative WAVs.
3. Define session-level disjointness, leak checks and a separate,
   pre-registered decision rule before reserving a future test.
4. Continue exploratory detector research on calibration only, in isolated
   scientific branches, comparing to the unchanged V4 baseline.
5. No automatic scientific merge or re-use of the P3 test for selection.

Trigger manually by adding exactly one new file under
`control/p4-audit-requests/` to `main` after the audit PR has merged.
