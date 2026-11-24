# Recovery of autonomous run 45324523730 — remaining 2 cycles

The original requested five-cycle autonomous maintenance run merged exactly
three narrow regression-tested patches to `Bat-Chirp-Laboratory/develop`
via PRs #47, #48, #49, then its *read-only* Codex planner timed out after
240 seconds on cycle 4. That is not a scientific failure. Cycle 5 was not
executed. The original run correctly failed closed; it must not be
reclassified as successful.

This change:
- Allows at most **three** bounded 240-second retries of transient
  *read-only planning* timeouts, with no new task invented, no relaxed
  JSON schema, no publishing on timeout and no change to original guardrails
- Adds a **single fixed recovery identity**: `BATLAB_RESUME_TWO=45324523730:3`
  requires `BATLAB_BATCH=resume-2`; both must match. It sets `cycles=2`
  without modifying `control/autonomy-policy.json` or normal five-cycle jobs
- Before starting, verifies the three original maintenance PRs are
  merged into `develop`. Their goals are included as previously completed
  so planner does not repeat the same work
- Executes isolated fresh-clone baseline + Codex read-only plan +
  narrowly scoped code/test changes + full tests + independent review
  for the two missing cycles, merging only passing changes to `develop`
- Never touches V4, review decisions, scientific thresholds, WAV/JSON,
  frozen P3 or `main` in the laboratory

This is intentionally not an unconditional rerun of the five-cycle job.
The one-shot request folder `control/autonomy-resume-two-requests/`
requires a unique JSON file on controller `main` with exactly:

```json
{"schema_version": 1, "mode": "resume-exact-two-cycles-after-45324523730"}
```

Do not trigger before P4.3d and root-selection validation have finished;
all workflows share one autonomous runner concurrency group.
