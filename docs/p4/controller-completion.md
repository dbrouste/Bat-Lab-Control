# Controller completion ledger

Scope: #124 / PR #125, starting at 55a7d970. Technical work only until the
preflight, isolation, independent review and Windows runner are verified.

- [x] Inspect actual PR, #123, #124 and known Windows run 46103194288.
- [x] Preserve existing checkout (fetch fails with a missing Git object).
- [x] Clean copy of the PR branch; deterministic Graphify extraction, no LLM.
- [ ] Durable task selection, atomic reservation, retries and recovery tests.
- [ ] Trusted issue authorization in controller, refusal and revocation tests.
- [ ] Enforced source-only worker and synthetic isolation probe.
- [ ] Pure P4.5b preflight and trusted regression tests.
- [ ] Workflow integration, deterministic tests and independent review.
- [ ] Publish exact tested revision; Windows CI; merge only after validation.
- [ ] Close #123 only after replacement safety gates are demonstrated.
- [ ] Real autonomous cycles and calibration diagnostic (no P4.5a replay).

All supervisors must use the `batlab-autonomous-maintenance` Actions concurrency
group and the same `BATLAB_CONTROL_STATE_DIR/p4-development.lock` kernel lock.
Quota state remains shared with the existing quota manager. No automatic
overdrive, no fabricated quota and no model session when no task is eligible.
