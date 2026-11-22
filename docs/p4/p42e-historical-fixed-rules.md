# P4.2e — calibration-only historical fixed-rules screen

The ten diagnostic criteria were taken from the earlier P2.1/P2.3/P2.4
experiments and are explicitly fixed before running P4.2e. They are
not optimized against P4.2c/d distributions. The screen consumes
existing P4.2c `paired_v4_features.csv` and P2
`positive_trajectory_pairs.csv`, not audio, annotations or test data.

For **401 manually matched/tracked V4 chirps**, compare each rule's
retained/lost references, by P2 reference SNR (<=15, 15–35, >=35 dB).
For the **524 V4 tracked proposals** on 203 explicitly reviewed
no_chirp WAVs, report the number retained/suppressed on calibration.
No rule wins automatically; losing even one high-SNR reference is
scientifically important, but a zero-loss result in this development
set does not imply generalization.

Limitations: positive WAVs are incompletely annotated, so unmatched
candidates are unscored. The negative cohort consists of proposals,
not independently adjudicated final application alarms. Trajectories
within the same WAV are not independent. A prospective dataset with
multiple disjoint sessions and reviewed negatives will be required
for a new frozen validation; **P3 one-shot must not be reopened**.

No scientific detector change or merge. Trigger only after PR tests
pass and the code merges by adding exactly one new
`control/p42e-rules-requests/*.json` file to controller main.
