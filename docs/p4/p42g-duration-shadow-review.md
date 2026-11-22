# P4.2g — isolated post-tracking ≥1 ms shadow filter

Related to issue #35; P4.2e/f complete.

**Do not modify or activate V4.** This optional controller-only shadow prototype
applies the *already frozen* P2.1 duration >=1.0 ms rule to existing V4 tracked
trajectory features. This is equivalent to a hypothetical subtractive filter
*after* tracking, not an implementation of the production pipeline.

Historical calibration evidence:
- 401 manually matched + V4 tracked chirps, all retained.
- 524 tracked proposals on 203 explicitly reviewed no_chirp WAVs,
  54 suppressed and 470 retained. These are not adjudicated final alarms.
- The remaining 92 annotated chirps are outside this specific postfilter
  conditional recall denominator, **not automatically evidence of retention**.
- Score is descriptive only; neither a session-independent performance
  statement nor a production specificity measurement.

## Local output

New immutable run-specific `summary.json`, `summary.md`, and
`calibration_duration_review_queue.csv` with:
- All 54 suppressed negative proposals (unreviewed);
- Up to 20 shortest retained manually annotated tracks for boundary safety;
- Up to 20 shortest retained negative proposals for controls.

Queue includes calibration-only relative WAV path, original V4 candidate index,
predicted duration, and original matched manual chirp ID when known.
It has no acoustic timestamps: an inspection import utility must reproduce
the original candidate indexing before navigating to a specific waveform.
Never treat this CSV as a direct, already verified Bat Acoustic Analyser import.
Human decisions are initially `pending`; don't modify frozen annotations.

This control-only step reads **existing** P4.2c CSV and P4.2e aggregated
JSON, never new audio or original annotation files or the consumed P3 test.
It will not select thresholds or merge scientific detector code.

## Next step

A separate pre-registered, pinned-calibration audio-inspection exporter can
resolve the 54 selected candidate positions using exact V4 candidate identity;
it must verify full reproducibility and print only aggregate statistics.
Manual inspection of echoes, artifacts, interference and real-chirp label
conflicts is required before any scientific filter validation. New genuinely
independent recording groups + explicitly reviewed negatives are required
for independent confirmation.

To trigger on controller main, add one new JSON under
`control/p42g-shadow-requests/` using mode
`p42g-fixed-1ms-posttrack-shadow-review`.
