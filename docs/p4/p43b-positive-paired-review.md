# P4.3b — Paired V4/manual reinspection of positive calibration controls

This is a **new, isolated native scientific review project** containing
only the 20 positive controls from the original P4.2h 94-case review.
It does **not** reopen P3, change pinned V4, modify the original
94-case review, or rewrite any original manual annotation.

- Requires unchanged original P4.2h sealed review fingerprints, all
  94 complete human decision histories, and the P4.3a audited decision
  SHA256. If annotations or decisions have changed since the audit,
  **fails closed** instead of silently resetting results.
- Replays the **exact original candidate ordinal** for each of the 20
  positive references from the pinned V4 detector using only five copied
  frozen calibration WAVs, not guessed nearest spectral coordinates.
- Rechecks P4.2g duration, peak, original manual ID, and geometric match.
- Adds a separate **automatic/draft, review-only** curve into a new
  copied JSON for each matched manual reference, records both stable
  chirp IDs in the case annex, and exports their fingerprints.
- Copies every original decision revision for these 20 controls
  (including p42g_056 original artifact decision) into the new
  project. Existing decisions never become prefilled machine labels.
  Subsequent edits create append-only revisions in the NEW project.
- Prioritizes p42g_056 as the first displayed case. The other 19
  are controls and **do not need to be reviewed again**.
- The GUI's paired mode shows **only the matched manual + V4 curves**,
  each in its existing annotation-class color, with both curves framed
  in the zoom. No nearby unrelated annotation is shown. The unchanged
  underlying spectrogram remains visible.
- Compare three independent issues: genuine signal existence,
  **manual** reference accuracy, and V4 automatic tracking error;
  only the manual assessment belongs in the 'Annotation MANUELLE' field.
  Describe any automatic errors in the comment.

Use the *new* project's
`duration_p42g.analyser.csv`, which is generated under
`Python-data/lab-scientific-experiments/p43b-positive-paired-review-<RUN_ID>`.
Launch after upgrading Bat Acoustic Analyser main:

```powershell
python main.py --review-csv "C:\Users\damien\Documents\Python\Python-data\lab-scientific-experiments\p43b-positive-paired-review-<RUN_ID>\duration_p42g.analyser.csv"
```

No scientific promotion or independent validation is authorized.
