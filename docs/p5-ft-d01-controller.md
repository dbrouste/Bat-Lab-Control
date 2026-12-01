# FT-D01 source development controller

FT-D01 adds a fixed source-only cycle to Bat-Lab-Control. It implements the
authorization in issue 130 for the selected-chirp exact V4 evidence feature in
Bat-Acoustic-Analyser issue 25. Both issues must stay open under dbrouste with
their pinned body digests. The schedule runs hourly, and the input-free
workflow dispatch runs one cycle. The entry point is
`python -I -B scripts/run-p5-ft-d01.py` in the deployed workflow environment.

## Activation

Merge the controller through the protected Control main workflow. Enable
`BATLAB_P5_FTD01_ENABLED` and use the existing shared
`BATLAB_CONTROL_STATE_DIR`, `BATLAB_QUOTA_MODE=active` and, when authorized,
`BATLAB_QUOTA_OVERDRIVE_UNTIL`. The runner must be NUCBOX_K8 (ID 21), with the
existing Windows self-hosted labels and MXC support. Before enabling P5, the
operator must provision a stable dedicated Python runtime outside the runner's
checkouts and set the trusted Control repository variable `BATLAB_P5_PYTHON`
to its existing `python.exe` on an absolute local drive path. Both P5 steps
validate and use that interpreter. Install the controller and target DSP and
Qt dependencies in that runtime so they are importable with `-I`, including
PySide6, pyqtgraph, sounddevice, soundfile, colorama, python-dateutil and
packaging. MXC must be able to run the same interpreter for the observation
children. The job uses the existing Control token, administration-read
credential and separate BATLAB_PUSH_TOKEN target credential.

Control main must have strict controller-safety and workflow-security checks
pinned to the GitHub Actions app and the other protections enforced by the
existing policy validator. Source identities are checked against Control main.

## Scope and receipts

The shared development queue and maintenance lock cover source acquisition,
generation, test, review, publication and supervision. Source snapshots use
immutable GitHub objects from target develop and the upstream default branch.
They contain the fixed Python source scope, requirements and existing tests
identified as synthetic. MXC grants the pinned upstream sibling read access
and probes that creating or opening files for writing there is denied before a
model can run. The controller verifies upstream and target digests across stages.
The source-only worker starts Codex without requiring Git metadata.

After generation, the controller stages a fixed observation driver and uses
the read-only MXC profile. A reference child imports only pinned upstream
source and captures the weighted matrix at the real DP score update. Other
children run the candidate diagnostic API and operate the real MainWindow
with a synthetic WAV, native selection and an isolated Qt settings file. The
parent requires successful OS process exits and validates bounded artifacts
containing matrix values, axes, trajectory, native image and view state. The
parent creates the receipt and binds it to the tested source snapshot.

The native cache check fills eleven distinct keys in fresh windows and probes
one key per fill, so a probe miss cannot evict a later key before it is checked.
The driver also replaces the synthetic WAV in place, changes the effective
`n_fft` option via the isolated Qt settings, and refreshes the
same branch with a new synthetic revision SHA. Each change must trigger a
tracker call, display the expected evidence, and allow immediate reuse. The
revision fixture keeps the pinned tracker source intact.

Synthetic detections have valid off-midpoint peaks. With explicit bounds, the
evidence matrix can stay identical when the DP anchor changes. The driver
therefore records the actual pinned tracker call's anchor and the parent checks
it alongside the displayed evidence. The native zoom
check waits for the Qt timer and the matching spectrogram worker result with
the switch off and on. It verifies that the enabled image and view state
survive the refresh and that switching off restores the refreshed ordinary tile.

The driver selects automatic drafts behind a retained manual draft, then uses
the native delete action to leave a draft whose selector index and ID differ
from those of its detector call. The parent checks both images against the
pinned evidence for the selected drafts. Selecting the manual draft while
evidence is visible must clear the image or restore the ordinary tile. An
ambiguous match must also report unavailable. The parent checks both selections
against the switch-off view, annotations and curves and requires zero tracker
calls for either unavailable case.

Candidate code can fabricate observations within its own Python process.
Independent source-only review of the exact patch remains mandatory. Generated
unittest suites run through SourceWorker and contribute supplemental results.
Their counts or stdout cannot establish acceptance.

The candidate implements an initially disabled native Qt switch for the exact
V4 DP evidence. The fixed allowlist permits annotation/bridge, window and
spectrogram state/cache source, an evidence module and two synthetic test
files. If exact evidence is unavailable within that scope, the task stops for
human review. The queue records base/version identities, source and patch
hashes, test counts, review outcome and the exact publication identities.

The reserved branch is `autonomy/ft-d01-exact-evidence-v1` and the PR targets
`develop`. The controller dispatches the existing `tests.yml` workflow and
verifies the immutable workflow at the published head. For the exact run
attempt, both `test (3.11)` and `test (3.12)` must complete successfully, and
each must report one successful `Run tests` step and one successful
`Run UI tests in isolation` step. It also supervises check runs and commit statuses. Target
protection proof is required for merge and completion. If the target protection
API is unavailable, the reviewed PR remains available for owner validation
after CI. GitHub approval and server protection decisions apply at merge.

## Retry and reconciliation

Runner or quota deferrals have at least a ten-minute retry delay. Each cycle
uses the common quota reservation and live turn checks. The task permits one
initial generation and two code repairs in total, with independent review after
successful tests. CI supervision has a one-day deadline and the task has a
seven-day deadline. CI polling uses no AI calls.

Interrupted stages, disputed source or policy evidence and ambiguous remote
writes stop the task. Inspect the FT-D01 row and its journal in the shared
`development.sqlite3` while coordinating with the existing controller. For a
timeout, reconcile descendants and the existing account reservation before
marking it recovered. For a remote ambiguity, verify the fixed branch, PR,
expected commit and exact recorded patch before taking action. A changed
base or head requires renewed tests and independent review. Terminal records
stay terminal across workflow invocations. Leave other development tasks and
quota reservations alone during FT-D01 reconciliation.

### Explicit single recovery of the legacy FT-D01 generation

For the legacy `BLOCKED_HUMAN` failure before any candidate, the trusted operator
may set repository variable `BATLAB_P5_FTD01_RESUME` to a JSON object with three
fields: `expected` (the complete queue record's `resume_fingerprint`), `attempt`
(the original 32-hex directory identity), and `source` (the `digest` of the
partial staged source hashes). Dispatch the existing workflow on protected main
after the fix is deployed. No command, path or prompt can be supplied.

Under the shared lock, the controller verifies unchanged state and source,
baseline integrity, unchanged target base, absent reserved branch/PR, closed
failed reservation, no active reservation, runner availability and stopped
workers. A compare-and-swap transition preserves all counters, receipts and
journal entries and adds a durable `resume_once` marker. It is limited to the
first legacy generation with the original generic failure and no candidate or
publication. Any mismatch refuses the transition. Clear the repository variable
after observing the result; stale requests cannot authorize another generation.

The recovery cycle performs at most one generation with normal admission,
`ai_session` and MXC isolation. It stops in `BLOCKED_HUMAN` immediately after
registering a candidate, or on failure/deferral, without tests, review, repair or
publication of that candidate. Subsequent workflow invocations remain terminal.
An explicit later authorization is required to process the saved candidate.

### Explicit test and review gate

After owner authorization, set trusted repository variable `BATLAB_P5_FTD01_TEST`
to the complete terminal record's `resume_fingerprint` and dispatch the existing
workflow on protected main. It is mutually exclusive with the legacy resume
request. The gate accepts only the candidate checkpoint produced by that
recovery: two generations, no candidate tests/reviews/publication yet, and the
exact expected terminal reason. It verifies immutable baseline/candidate hashes,
unchanged target base, absent reserved branch/PR, deadline, runner, active quota
mode, closed failed/successful generation reservations and stopped descendants.
The shared lock covers reconciliation and an atomic claim; all counters and
receipts remain intact. Changed state, replay or concurrent claim is refused.

This gate calls only `test_and_review`: one independent synthetic acceptance
harness for DSP/UI/cache, supplemental suites, then a fresh read-only review
under normal quota admission and `ai_session`. It never enters the generation,
repair or publication loop. Independent review feedback is a bounded structured
private queue field and is never printed to Actions. Child observation failures
retain a numeric exit code in the bounded failure receipt. On approval or any
failure/deferral, the record returns to `BLOCKED_HUMAN` with the candidate and
its receipts preserved. An interrupted gate terminalizes before replay checks,
even if receipt storage fails. Remove the consumed repository variable after
observing the result. A correction or publication requires a separate explicit
transition and reconciliation; this test gate grants neither.

### Isolated observation outputs — owner-approved scope

The reference computation completed but writing its synthetic JSON output under
the denied temporary directory raised PermissionError. Removing the `:tmpdir`
denial was rejected by automatic approval review and was not executed.

The proposed alternative retains `:root`, `:tmpdir`, `:slash_tmp`, credential
denials and disabled network, and leaves the shared P4 SourceWorker unchanged.
Only the P5 EvidenceWorker grants write access to its fresh private sibling
`<worker>/observations`, containing synthetic artifacts and fixtures. Source
and pinned upstream remain read-only during acceptance/review. TEMP/TMP and all
environment aliases remain unchanged. A trusted Python bootstrap sets only
`tempfile.tempdir` to the explicitly granted enclave for Python fixture code,
preserving arguments; it does not rebind the sandbox's denied temporary path.

Before use, the mandatory probes must prove artifact write/read success,
continued denial of the old temporary canary, source writes, upstream writes,
credential reads and the existing outside canary. Failure revokes verification;
there is no fallback to a broader sandbox. Parent artifact reads remain bounded
and confined to per-observation children, with normal exit/uncertain-worker
cleanup rules. The owner explicitly approved this one private write enclave on 1 December
2026. A native diagnostic passed all canaries and completed the reference
computation and artifact output; task state and source counters stayed unchanged.
Deployment still requires independent review and protected CI.

After the infrastructure fix is proven, one explicit CAS may retry only the
first reference-child exit-1 failure, before any candidate tests/review. It
archives the prior claim and failure receipt, preserves the same candidate and
all generation/review counters, and appends TEST_REFERENCE_RETRY. A second such
retry is refused. This grants no generation, repair loop or publication.

Local `failure.json` receipts contain only the fixed operation/stage, exception
type, generation count, numeric exit/OS error codes and recognized diagnostic
categories. The queue stores their directory and the same bounded metadata.
They never contain exception messages, command lines, prompts or raw streams.
The isolated worker's stderr is classified in memory and discarded. A timeout
continues to preserve the uncertain quota reservation for reconciliation.


### Last bounded correction after source review

After the unique reference retry, FT-D01-TEST may require its one remaining
correction. Trusted operator variable `BATLAB_P5_FTD01_REPAIR` carries the exact
record fingerprint and is mutually exclusive with RESUME and TEST. This is
not an automatic retry. Its CAS accepts only BLOCKED_HUMAN after completed,
matching acceptance receipts and a structured rejected first review, generation
2, with no failure, publication intent, or prior correction claim. Admission,
shared lock, native descendant/reservation reconciliation, source hashes,
remote refs and original seven-day deadline are checked before use.

REPAIR_ONCE archives the rejected candidate identity/hashes, test checkpoint,
review decision, previous claim and counters. Counters and baseline are never
reset. One existing SourceWorker generation receives the bounded review reason,
then a changed complete candidate must pass acceptance and source review once.
The original candidate is rehashed before tests and after review. Generation or
validation failure stops with receipts; timeout/interruption keeps existing
uncertainty protections. No repair loop or publication is permitted, and a
second correction claim is refused even with a fresh fingerprint.
