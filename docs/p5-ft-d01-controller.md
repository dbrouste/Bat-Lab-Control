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
existing Windows self-hosted labels and MXC support. Its configured interpreter
must have the synthetic test runtime dependencies, including the target DSP and
Qt dependencies. The lab repository path is used solely to locate that
interpreter. The job uses the existing Control token, administration-read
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

The controller stages its acceptance suite after generation and runs it in a
separate read-only MXC process. Controller-generated chirps drive the pinned
tracker. The suite reads its DP operand in the tracker frame and compares the
matrix, axes, FFT, hop and trajectory with the feature output. It clicks the
native checkbox and reads the attached image to check switching, restoration,
selection and unavailable evidence. The reviewer verifies the tracker source
coordinates and the synthetic window wiring against the full patch.

The candidate implements an initially disabled native Qt switch for the exact
V4 DP evidence. The fixed allowlist permits annotation/bridge, window and
spectrogram state/cache source, an evidence module and two synthetic test
files. If exact evidence is unavailable within that scope, the task stops for
human review. The queue records base/version identities, source and patch
hashes, test counts, review outcome and the exact publication identities.

The reserved branch is `autonomy/ft-d01-exact-evidence-v1` and the PR targets
`develop`. The controller dispatches the existing `tests.yml` workflow and
requires the complete DSP and UI job matrix declared by that workflow at the
published head. It also supervises check runs and commit statuses. Target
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
