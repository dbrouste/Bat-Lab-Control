# AI quota engine — R1–R7 integration

Standalone Python 3.11+ standard-library policy and SQLite module. Run all
deterministic tests from repo root: `python -B scripts/run-control-tests.py`.
Tests mock telemetry/execution and never call Codex, a model or real corpus.

Provider adapter must supply a fresh Snapshot with named quota windows, remaining
percent and Unix UTC reset timestamps. Unknown, stale, malformed or elapsed windows
deny admission. The example window names and percentages are configuration, not
claims about Codex telemetry.

All projects sharing an account must use the same absolute path to a local SQLite
database outside git (not a network share) and the same policy. One active session
globally; default observation mode never grants a reservation. Use acquire with
necessary=True only after deterministic work identifies a real AI task. Invoke the
provider only if allowed and a reservation exists; finish only after it actually
stops, including on error. Never automatically clear a crashed session without
verifying the worker is stopped. Keep database and local telemetry private.

The 20% reserve is an admission threshold, not a guaranteed hard cap: session
consumption and interactive use are not controlled by this prototype. Pacing is
heuristic, based on remaining headroom and reset horizon, not a token forecast.
Priority filters routine/important/critical tasks; this version does not implement
a waiting queue or weighted fairness. Daily per-project limits count admitted
sessions, not tokens. Token history is optional and never equated with quota.
`provider.py` reads `account/rateLimits/read` through a bounded app-server stdio
handshake (no thread/turn). It identifies short/weekly windows by the declared
300/10080 minute durations, validates Unix UTC seconds and explicit backend usage
permission, and rejects ambiguous/malformed data. Collection has at most three
attempts with 1/2 second backoff and emits only whitelisted anonymous diagnostics.
`runtime.py` guards existing Python and PowerShell AI entry points; it defaults
to observation. `control_queue` provides a durable file-driven controller.
See [integration and operator guide](../docs/file-request-controller.md).
No automatic purchases, credits fallback, or guaranteed hard consumption ceiling.

For three consecutive real reads on the trusted runner, with no model session:
`python -B scripts/validate-quota-telemetry.py`. See the
[telemetry diagnosis and validation guide](../docs/quota-telemetry.md).
