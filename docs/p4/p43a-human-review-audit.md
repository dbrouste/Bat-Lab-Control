# P4.3a — Audit of completed P4.2h human calibration reviews

Never revise original 94 human decisions, WAV files, annotation JSON, or V4 code.
The one-shot controller job reads only pre-existing **calibration** P4.2h
native review metadata, immutable provenance fingerprints and append-only
`human_decisions.csv`; it computes case-level and WAV-level descriptive
counts, and flags disagreement `p42g_056`.

Expected existing project:
`Python-data/lab-scientific-experiments/p42h-duration-review-45011988126`

Human classification is independent from whether an annotation *exists*;
do not reinterpret a human artifact decision as automatic deletion of a
manual reference. In particular:
- Review `p42g_056` was a manually matched reference control, but marked
  artifact. The exporter did **not** draw the selected predicted V4
  trajectory for positive controls; the visibly erratic neighbouring curve
  may have been a different object. Visual paired inspection is required.
- 54 suppressed proposals annotated artifact among negative reviewed WAVs
  support a descriptive finding, not statistical efficacy on new sessions.
- 20 retained-negative controls marked artifact are NOT matched positive
  false alarms, and no conclusions about unlabeled positive WAV proposals
  can be made.
- WAV-level counts are shown separately to expose dependence; no naïve
  binomial independence claim.
- Detecting note text for "missing annotation" or "different trajectory"
  is not a geometric measurement.

Output is a new immutable directory
`p43a-human-review-audit-<run id>/summary.json`. No raw human note or
private WAV identity is printed into logs. No test split or P3 replay.
For reproducibility, the summary contains the SHA-256 of the decision CSV
(not the raw decisions). Run only by creating one new JSON request on main,
mode `p43a-calibration-human-review-summary`.
