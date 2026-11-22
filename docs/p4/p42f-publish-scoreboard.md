# P4.2f — publication du tableau numérique des règles fixes

The P4.2e calibration-only screen run `45006641819` completed
successfully. Its exact per-rule counts are stored locally on the runner,
not uploaded as a public artifact. P4.2f publishes **only aggregate totals**
in the GitHub Actions job log: losses of V4-matched manual trajectories,
split by fixed P2 SNR strata, and retained vs suppressed V4 tracked
proposals on explicitly reviewed no_chirp WAVs.

P4.2f reads one `screen.json` from the immutable P4.2e run. It verifies
all 10 historical rules, denominators 401/524, provenance safety flags
and P3 one-shot lock. It opens no WAV/JSON annotation or held-out data,
publishes no individual chirp/WAV identity, selects no rule and does not
change the detector. All numbers remain exploratory calibration estimates.
