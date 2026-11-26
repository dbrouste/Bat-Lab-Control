# Quota telemetry diagnosis and validation — issue #102

## Cause of the refusal in run 45778775308

[The run](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/45778775308)
completed successfully at main `1409fcc`. Its 07:54:35 UTC summary reported
`missing, future or stale quota telemetry`, one observation, zero sessions and
zero active reservations. That summary alone does not prove an RPC/auth failure.

`Queue.process_one` captured `now` before `snapshot()` performed the usage RPC.
`collect` correctly timestamped the observation **after** the reply. Admission
then compared that newer observation to the older queue-scan time. The strict
freshness condition `0 <= now - observed_at` rejected the valid snapshot as
future telemetry. `record_snapshot`, which uses the current clock independently,
could still record it. This explains the apparently inconsistent summary.

A real read on installed Codex CLI 0.172.0 reproduced the distinction: the same
parsed response yielded UNKNOWN with the pre-read clock and an admission candidate
with the post-read clock. The backend explicitly allowed ordinary usage; its
Codex bucket declared 300-minute and 10080-minute windows. No model was started.
The fix refreshes the live admission clock after collection. Explicit test clocks
remain deterministic; the engine's future/stale check is not relaxed.

## Response validation and anonymous diagnostics

The local CLI-generated `GetAccountRateLimitsResponse` schema was inspected.
The sanitized fixture in `ai_quota/fixtures/codex-0.172-rate-limits.json` is a
projection of the real Codex response; account identity, plan, model, balance,
credit and banner metadata are omitted. Tests also cover synthetic variants.

* `rateLimitsByLimitId.codex` is authoritative when the map exists. A null/absent
  map uses the documented single `rateLimits` view. An empty/malformed map or
  missing Codex bucket never falls back to unrelated budgets.
* `ordinaryUsageAllowed` must explicitly be true. Backend usage/spend restrictions
  still deny admission. Credits never enlarge the included quota. An individual
  spend limit, when present, adds a constraint rather than extra budget.
* Both windows must declare distinct durations of 300 and 10080 minutes. Their
  primary/secondary positions may be reversed. Missing/unknown/duplicate durations
  are unknown telemetry, with no positional inference.
* Percentages are integers in [0,100]. Reset values must be Unix seconds within
  2000–2100, strictly after receipt and no more than one declared window plus
  60 seconds ahead. Booleans, non-finite numbers, milliseconds, strings and elapsed
  resets are rejected. Numeric state is UTC epoch seconds; reports use explicit
  ISO 8601 `Z`. No local-time parsing or automatic renewal is assumed.
* Receipt time is sampled after the RPC. Wall-clock elapsed time is compared with
  monotonic elapsed time; a discrepancy over two seconds makes the read unknown.
  The policy still rejects future snapshots and snapshots older than its configured
  maximum age (120 seconds by default).

`QUOTA_TELEMETRY` exposes fixed status/reason codes, phase, numeric RPC ID/error
code, attempt count, elapsed milliseconds, next delay and normalized quota windows.
It distinguishes launch, authentication, unsupported RPC, timeout, EOF, malformed
JSON/envelope, unexpected ID, size/count limits, backend restriction, invalid
windows/timestamps and clock changes. Raw responses, stderr, backend error text,
arbitrary keys, identifiers, paths, account details and credentials are never logged.
The transport removes publisher/secret environment variables from its child.

Each transport has a 10-second handshake/read deadline (configurable up to 20),
256-line and 64-KiB line limits, bounded process cleanup, and no shell. Collection
tries at most three times, sleeping one then two seconds; permanent permission,
authentication, unsupported-method and missing-CLI failures stop immediately.
Exhaustion returns None; no previous snapshot is substituted. The queue's existing
600-second wait/backoff remains separate from these short transport retries.

## Runner validation and rollout

`scripts/run-control-tests.py` runs simulated quota/queue contracts, including the
real sanitized shape, swapped/null-map responses, invalid/expired data, stale and
future snapshots, RPC failures, diagnostic redaction, retries and the queue clock
regression. The dedicated workflow also runs the existing 23 P4, 34 maintenance
and four timeout contracts without invoking AI or accessing the corpus.

The trusted private `fix/quota-telemetry` PR runs
`scripts/validate-quota-telemetry.py` after those tests, on the existing Windows
runner under `batlab-autonomous-maintenance`. It requires three consecutive real
samples with **one attempt each**, checks increasing receipt times and current
policy freshness, and passes each sample through the real queue in observation.
It reports the pre-read-clock reproduction, UTC windows, queue decisions and zero
sessions/reservations. All validation databases/inbox files are temporary and
isolated from persistent controller state. Logs and the Actions summary carry the
evidence; no artifact upload is required. Any failed read makes the check fail.

Merge only after the proposed head passes all contracts and this real validation.
Retain `BATLAB_QUOTA_MODE=observation` and issue #101's existing autonomy lock;
telemetry validation does not authorize scientific resumption. P3, V4, annotations,
final partitions and scientific controllers are outside this change. Final run
links, observed values and merge outcome are recorded in issue #102.
