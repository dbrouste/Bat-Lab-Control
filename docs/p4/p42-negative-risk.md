# P4.2 — Baseline proposal risk, calibration only

Related to issue #35. P4.0/P4.1 audit succeeded (#45000869630).

Before changing any scientific threshold, this pilot describes the
distribution and recording concentration of the **524 baseline V4
tracked proposals** over **203 explicitly reviewed no_chirp WAVs**,
using only the pinned P2 calibration CSV, P2/P2.5 reports and existing
P3.2 aggregate to confirm the test lock. They are *proposals*, not
confirmed false alarms, and this screen does not measure complete
end-to-end specificity. No candidate ranking or threshold optimization
is performed.

After the post-merge one-shot read-only report, a separate prospective
calibration-only experiment may assess whether morphology and normal
spectral contrast reduce the noisy-recording concentration with
**no loss on high-SNR annotated chirps** and strict V4 paired controls.
Do not open P3 independent test audio again. Do not optimize on P3
results or promote automatically.
