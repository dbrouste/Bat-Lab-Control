# P4.3d — read-only aggregation of P4.3b human V4 tracking assessments

## Goal

Prepare a reproducible summary of the 20 specifically paired **positive**
controls in the new P4.3b calibration-only scientific review, without
requiring additional handoff files or recomputing V4. The existing
`human_decisions.csv` stays the source of truth, and no data or existing
decision is modified.

The reporter accepts **only** the sealed project
`p43b-positive-paired-review-45084468299`. It checks 20 stable positive
IDs (055–074), five calibration WAVs, unique matched manual/V4 identifiers,
the frozen case index fingerprints, append-only contiguous decision
revisions, and optional structured P4.3c fields. It does NOT inspect P3,
refine thresholds, adjust any V4 trajectories, or relabel a manual truth.

Historical signal/manual decisions do not count as V4 quality
assessments. Until the user actively records P4.3c status
`correct`/`issues`/`undetermined`, each case is `not_reviewed`.
A partial report therefore remains useful before the entire review
is finished. No results are silently imputed.

## Outputs

A new run-specific directory:

`Python-data/lab-scientific-experiments/p43d-v4-review-readout-<RUN_ID>`

- `summary.json`: explicit reviewed/pending status, nonexclusive V4
  defect type counts, pairwise co-occurrences, manual-vs-V4 table,
  anonymized WAV clusters, special case 056, outstanding IDs, input CSV
  SHA-256 and interpretive limits
- `summary.md`: concise French readout, suitable for manual discussion

All raw files, annotations, WAV names and free-text human comments
remain on the local PC. Only aggregate counts and case IDs are printed
in runner logs. No scientific merge or model-selection gate is opened.

## Execution

The controller workflow `p43d-v4-review-report.yml` is triggered by
adding one new JSON file to `control/p43d-v4-review-report-requests/`
on `main`, of the form:

```json
{"schema_version": 1, "mode": "p43d-calibration-v4-paired-summary"}
```

A pre-review report may be run now to check all 20 cases load and
historical classifications are preserved; after the user finishes
all 20 cases, create a **new request file** for a fresh readout.
The report is append-only by output path and cannot overwrite a prior
report or the active review. Do not run the independent P3 test until
its separate sealed protocol allows it.

Interpretation: only a descriptive, curated positive calibration sample
with within-WAV clustering; **not** a false-positive rate, independent
test result, detection recall or permission to change V4.
