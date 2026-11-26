# File request controller and shared quotas

The private main branch accepts JSON submissions in `control/requests/`.
The existing `chat-command.yml` workflow now drains this inbox on main pushes
and every ten minutes, without `workflow_dispatch` or dispatch API permissions.
It checks out current main and rescans the entire inbox: coalesced/cancelled pending
push events cannot lose an unprocessed request. Each tick handles at most eight
decisions. GitHub schedules are best effort, not a ten-minute execution guarantee.

## Submit a task

Add a new file, for example `control/requests/control-tests-20261126.json`:

```json
{
  "schema_version": 2,
  "request_id": "control-tests-20261126",
  "idempotency_key": "control-tests-20261126",
  "task": "control-tests",
  "parameters": {},
  "observation": false
}
```

Allowed tasks:

| Task | Parameters | Execution |
| --- | --- | --- |
| `control-tests` | `{}` | Quota/queue unit tests, telemetry and executors simulated |
| `lab-tests` | `{"suite":"smoke"}` (also `geometry`, `all`) | Existing `run-tests.ps1` suite mapping |
| `ai-review` | `{}` | One fixed, read-only controller review; quota admission required |

`observation: true` validates and records one terminal `OBSERVED` decision without
starting work. For AI it records whether quota policy would admit. An AI request
with `observation: false` still respects the trusted system observation setting.
Deterministic tasks with `observation: false` run even if quota is missing/exhausted
or system AI observation mode is enabled. There is no scientific campaign task,
development task, arbitrary test target, free-text prompt, command, ref, path or URL
parameter. P3, V4, annotations and the final partition are not task inputs.

`control/request.schema.json` is the machine-readable schema. The standard-library
validator enforces it with strict types, no additional fields, no duplicate JSON
keys or non-finite numbers, a 16 KiB limit, bounded identifiers and fixed task
parameters. File names are bounded lowercase identifiers; symlinks are refused.
All commands use fixed argv lists with `shell=False`; no JSON value is evaluated
or interpolated into PowerShell/shell source. AI instructions are fixed in code
and credentials are removed from child environments.

The 22 pre-existing v1 requests are archived only when their LF-normalized bytes match the
checked-in `control/legacy-requests.json` inventory. They are never replayed.
New/changed v1 files are rejected. Existing specialized scientific request folders
keep their original protections and do not enter this generic task registry.

## Identity, deduplication and concurrency

`request_id` identifies the submission and `idempotency_key` identifies the intended
effect. Reusing a key with identical normalized content is a duplicate; conflicting
content or reuse of an ID is rejected. JSON key order is irrelevant. An intentionally
new execution requires a new ID and key. Admitted payloads are immutable in SQLite;
edits to a previously scanned file are rejected and cannot replace the stored task.

SQLite `BEGIN IMMEDIATE`, unique keys and a unique `RUNNING` index protect the
queue across processes/restarts. Every started effect has at most one attempt;
nonzero exit/failure is terminal, without automatic replay. This is at-most-once
execution, not a claim of transactional exactly-once external side effects.

All ordinary/self-hosted execution workflows share
`batlab-autonomous-maintenance`, `cancel-in-progress: false`. The queue also has a
durable local lock; the quota manager serializes AI reservations across configured
projects sharing its database. Deterministic CI contracts can run independently;
they use synthetic data and do not start scientific campaigns. The deployment
assumes one persistent Windows runner/account (or a shared **local** state location
on the same host), not independently replicated state on multiple machines.

## Runner configuration and observation rollout

Python 3.11+ is required; the existing laboratory `.venv` is reused by the workflow.
Configure repository variables (or the same environment for local operators):

| Variable | Default / meaning |
| --- | --- |
| `BATLAB_REPO_PATH` | Existing laboratory clone, used for its interpreter/tests |
| `BATLAB_CONTROL_STATE_DIR` | Absolute persistent private directory outside checkout; defaults to `%LOCALAPPDATA%/BatLabControl` |
| `BATLAB_QUOTA_MODE` | `observation`; only the exact trusted value `active` permits AI reservations |

Every AI workflow receives the same variables. `BATLAB_QUOTA_POLICY` can select an
operator-owned TOML policy when set in the runner environment. All projects must
use the same account database, policy and state directory. Do not put SQLite on a
network share, inside Git, in `RUNNER_TEMP`, or in an ephemeral checkout. Back up
state: deleting/reinitializing it removes deduplication guarantees and may replay
still-present requests. The database must never be reset to resolve quota pressure.

Start with observation. Inspect private `report.json` and the Actions summary.
Only set `BATLAB_QUOTA_MODE=active` after the real runner interface and simulated
contracts pass. This implementation does not set that variable or start an AI
session/campaign. A JSON file cannot activate system AI mode or increase budgets.

## R1–R7 behavior and evidence

* R1: Codex CLI **0.172.0** was inspected on 26 November 2026. Its generated local
  protocol schemas expose `account/rateLimits/read`, `rateLimitsByLimitId`,
  `usedPercent`, `resetsAt`, backend permission and spend controls. A real read-only
  handshake/usage read succeeded without `thread/start` or `turn/start`. The adapter
  is tested against simulated valid, exhausted, missing and malformed responses.
  Unsupported/auth/network failures yield explicit unknown telemetry and deny AI.
* R2: `observations` stores only normalized timestamps, window names, remaining
  percentages and renewals (90 days). No account ID, auth token, raw RPC or prompt
  is persisted there. Reported token counts remain a separate optional session field.
* R3: The independent engine retains TOML reserve (20% default), project budgets,
  configurable project priority, adaptive cadence and atomic global reservations.
  Priority affects admission eligibility, not weighted queue fairness. Reserve is an
  admission threshold, not a hard ceiling on unpredictable session consumption.
* R4: Admission guards `run-p4-cadence.py`, `run-autonomous.py`, the review/development
  PowerShell adapters and generic AI review. Existing deterministic preflights remain
  ahead of AI; local tests need neither telemetry nor a reservation. AI starts only
  with both an allowed decision and a reservation. Default mode is observation.
* R5: Denied AI requests remain `WAITING_FOR_QUOTA` (or `OBSERVING`) with at least
  600 seconds backoff and the policy renewal/cadence deadline. Passing a reset
  timestamp alone never authorizes work: a new valid read with future reset windows
  and sufficient remaining quota is required. Unchanged errors are coalesced in
  the request journal. Failed started effects are terminal and require a new
  deliberate submission, avoiding duplicate effects or endless AI repair loops.
* R6: Generic review has a fixed minimal prompt and one attempt. Existing AI entry
  points enforce a 12,000-character context bound, preserve their existing bounded
  repair loops and bypass them entirely on quota deferral. `avoided_ai_calls` counts
  denied admission opportunities separately from coalesced log events; it is not a
  claim about saved tokens or measured provider consumption.
  Python controllers lazily reserve one session for a bounded invocation (at most
  eight calls), retaining the reservation through development, repair and independent
  review. They recheck live quota before every call; cadence applies between sessions.
  A caught/translated timeout latches the session lock and prevents any repair call
  until worker termination is verified. Merely catching a timeout cannot unlock it.
* R7: `requests.sqlite3` journals request receipts, deduplication/rejection,
  observation/admission decisions, run identity (`run_id:attempt`), state and exit
  result. `quota.sqlite3` records normalized quota history, reservations, outcomes
  and admission counts across projects. `report.json` joins their summaries;
  Actions prints `REQUEST_QUEUE_RESULT` and a compact job summary without artifact
  uploads (independent of artifact storage quota). Per-run process logs and review
  output stay in private `reports/` outside Git. No automatic credit purchases.

## Interrupted-worker recovery

`RUNNING` requests and active quota reservations never expire automatically.
An interrupted process can leave a child alive. Do not unlock based on elapsed
time, runner timeout, or a passing quota reset timestamp. First verify the worker
and descendants are stopped, and inspect its private report/logs and actual effects.
Back up both databases, mark the request terminal `FAILED` through a local SQLite
transaction with a recovery journal entry, and call `Manager.finish(reservation,
"recovered")` for the associated active reservation only after that verification.
Do not set it back to `PENDING`. A quota reservation acquired just before a crash
can exist without a `RUNNING` row; inspect both databases. These intentional locks
prefer a visible operator blockage over duplicate/concurrent execution.

## Verification without consuming AI quota

```powershell
python -B scripts/run-control-tests.py
python -B -m unittest discover -s tests -p test_p4_cadence.py -v
python -B -m unittest discover -s tests -p test_autonomy_controller.py -v
```

The dedicated CI workflow uses the existing Windows runner, read-only repository
permissions, the shared execution concurrency group, simulated telemetry/executors
and no model/provider credentials. It is restricted to this explicitly trusted
private implementation branch; fork PR code is excluded. Hosted Linux/Windows
jobs were attempted but GitHub rejected them before startup due to account billing.
The existing runner provides the validation without any spending-limit change.
Original scientific safety contracts remain in place. Merging is gated on successful
checks of the exact proposed commit; no scientific campaign is part of validation.
