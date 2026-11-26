# OVERDRIVE CI validation — issues #107 and #108

## Scope and diagnosis

The source baseline is `fix/quota-overdrive-107` at
`9e883402e0d7eb843906d5a1db244cbe593946b6`, compared with main
`918add5f71cafaeb834fec9d91ef94b7cc4ce2bb`. No scientific development,
model call, P3/V4/annotation access or quota activation is needed for these checks.

The actual workflow is `.github/workflows/quota-queue-contracts.yml`, named
**Quota and request queue contracts**. It has one job, `deterministic`, with no
`needs` dependencies. Neither `Deterministic window lattice` nor
`Strategy configuration` exists in this revision. All current steps use
PowerShell and standard-library Python 3.11+ tests; no bash, apt, Unix paths,
Linux services or intrinsically Linux tests were found in this workflow.

The hosted OS matrix existed at `901dbd9adcdf6d020c8e550696d23bc146c91724`.
It was already replaced by `[self-hosted, windows, x64, batlab]` on this branch's
baseline. The actual remaining defect is that the push filter and trusted-branch
job condition omit `fix/quota-overdrive-107`. This change adds that branch,
manual dispatch, and explicit validation of the configured laboratory Python.
The fork/same-repository guard, read-only token, detached checkout credentials,
10-minute job timeout, laboratory concurrency group and all existing test
commands remain. No other workflow is modified.

The tests retain all existing assertions, but Windows execution does not prove
cross-platform equivalence with Linux. No test is removed, skipped or disabled.
Manual dispatch becomes available through GitHub once the default branch contains
the dispatch declaration; the initial branch validation is triggered by push/PR.
Push and PR events may each create a finite test run; they share the existing
laboratory concurrency group. Do not repeatedly dispatch or re-run queued jobs.

## Runner and historical evidence

- [Run 45786958033](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/45786958033),
  job `139796037967`, completed successfully on 2026-11-26 at 08:54 UTC.
  The GitHub jobs API identifies runner `NUCBOX_K8`, ID `21`, and requested
  labels `self-hosted`, `windows`, `x64`, `batlab`. Local `.runner` metadata
  independently confirms the same runner ID/name and repository registration.
- [Run 45775953069](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/45775953069)
  had hosted jobs `139759530273` (Ubuntu, cancelled) and `139759530533`
  (Windows, failure). Neither has test steps. The Windows log endpoint returns
  404/BlobNotFound. These are startup failures, not evidence of failed assertions.
  The billing restriction is reported by the operator; its exact annotation could
  not be independently retrieved with the connector's available endpoints.
- Historical success is not current availability. Runner administration endpoints
  are unavailable through this connector. Browser access was denied by automatic
  approval review, and no Desktop Commander device is connected. No listener or
  worker was visible through the permitted process query; CIM/service queries
  were denied. Consequently current Online/Idle status is **unconfirmed**.
  The configured laboratory `.venv/Scripts/python.exe` does exist locally.

## Deterministic OVERDRIVE contracts

`ai_quota.test_overdrive` adds 18 tests, included in
`scripts/run-control-tests.py`. All quota observations and worker effects are
synthetic; SQLite databases and TOML policies are temporary. Session tests reject
any attempt to call the live telemetry collector.

| Condition | Normal policy | Explicit, unexpired OVERDRIVE |
| --- | --- | --- |
| 100% short / 25% weekly | CRITICAL; priority 1 refused, finite reset retry | Candidate admitted |
| 19% remaining | Refused: personal 20% reserve | Candidate admitted |
| 1% remaining | Refused: personal 20% reserve | Candidate admitted |
| 0% in either provider window | Refused | Refused: provider exhausted |
| Missing/stale/future/malformed telemetry or elapsed reset | Refused UNKNOWN | Refused UNKNOWN |
| At/after explicit expiry | Normal reserve restored | No override, including within an existing session |

Admission is not a provider call and does not guarantee a session's eventual
consumption fits within the remaining quota. Provider enforcement remains final;
the existing telemetry/provider suites also remain enabled. The new tests verify
atomic account-wide reservation across projects, fresh reads after sessions,
minimum 600-second spacing, daily session budgets, observation/local-only behavior,
the eight-turn session bound, and retention of locks after uncertain timeouts.
Request JSON cannot set expiry/reserve or activate OVERDRIVE.

The runtime accepts a trusted TOML Unix expiry or an offset-aware ISO timestamp
in environment variable `BATLAB_QUOTA_OVERDRIVE_UNTIL`. The environment takes
precedence. An explicitly empty/whitespace value now disables OVERDRIVE instead
of raising an exception; this also clears a TOML override. Invalid nonempty
values fail closed before a state database is created. No variable was activated
or repository setting changed during validation.

## Local results

Executed on Windows with Python 3.13, `-B`, `PYTHONUTF8=1`,
`PYTHONNOUSERSITE=1`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`:

| Command/suite | Result |
| --- | --- |
| `python -B scripts/run-control-tests.py`: quota/provider/telemetry/runtime/OVERDRIVE | 61 passed |
| Same command: request queue | 22 passed |
| `python -B -m unittest discover -s tests -p test_p4_cadence.py -v` | 23 passed |
| `python -B -m unittest discover -s tests -p test_autonomy_controller.py -v` | 34 passed, with test-process Git configuration isolation below |
| `python -B -m unittest discover -s tests -p test_autonomy_timeout_recovery.py -v` | 4 passed |
| Total | **144 passed, zero skipped** |

The initial autonomy-controller invocation had 7 setup errors, all from Git:
`missing config value GIT_CONFIG_VALUE_0`. The application injects Git configuration
using empty environment values; Windows mock environment restoration drops these
values while retaining `GIT_CONFIG_COUNT`. Re-running that unchanged suite with
`GIT_CONFIG_COUNT=0` for the offline test process produced 34/34 passes. This did
not change persistent Git configuration, tests, credentials or any network access.
Both the original failure logs and successful rerun are retained locally in
the workspace's `.validation-108` directory, outside the repository checkout.

The YAML and both embedded PowerShell blocks parse successfully; `git diff
--check` is clean. These syntax checks do not replace execution by GitHub Actions.

## Remaining integration and merge gates

**Not ready for merge until the exact PR revision has successful runner logs.**
Verify runner Online/Idle using repository Settings → Actions → Runners or an
authorized runner-administration API. Once available, let the already-triggered
test run proceed and inspect every step; do not start scientific controllers.
Do not restart the runner from this restricted workspace: its service/log state
lives outside the writable project boundary.

There is a separate integration gap in the existing OVERDRIVE implementation:
GitHub repository variables are not automatically process environment variables.
None of the current production controller workflows forwards
`vars.BATLAB_QUOTA_OVERDRIVE_UNTIL` to its AI admission process. The deterministic
tests prove the environment-variable path, not end-to-end repository-variable
activation. A proposed follow-up on this same branch is to add the following env
mapping specifically to controller steps that call `ai_quota.runtime` and test
that mapping before claiming the repository-variable activation requirement:

```yaml
BATLAB_QUOTA_OVERDRIVE_UNTIL: ${{ vars.BATLAB_QUOTA_OVERDRIVE_UNTIL }}
```

That controller-workflow change is intentionally not bundled into this CI-only
issue. Adding the mapping must not set a future value, enable AI, trigger P4.4e,
weaken quota checks or change scheduling. An absent variable remains off with the
empty-value fix above. The controllers currently running on main would require
the merged runtime as well as this mapping.

Main's branch metadata reports `protected: false` and no required status contexts.
Ruleset inspection returned 403 (feature unavailable for this private repository).
This is not permission to merge without the requested technical validation.
No automatic merge or autonomous scientific continuation is configured by this change.
