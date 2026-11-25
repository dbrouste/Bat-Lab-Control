# P4.3q â€” source-only benchmark proposal

Issue: https://github.com/dbrouste/Bat-Lab-Control/issues/93

## Blocker and repair

The veto from run `45569897105` was correct: generated P4.3q called
`core.validate_sources()` and required a frozen P4.3b project, reading human
decisions and review metadata. That rejected implementation was never merged.
The controller's initial prompt already prohibited this access, but its repair
prompt still required P4.3b for every task. Repair now reuses the task-specific
input requirements. The independent veto, bounded repairs and protected-file
gates remain in force.

P4.3q now depends only on the Python standard library. `synthetic_manifest()`
constructs four fictional WAV-group records and six fictional reference chirps
in memory, without a loader, external helper, seed-dependent state, input path
or discovery. `--project` is rejected. The CLI accepts only `--output`, creates
a new directory exclusively and emits `summary.json`, `protocol_cases.csv`,
`protocol_example.json` and `protocol_template.json`.

The eleven fixed cases include one accepted proposal and ten refused proposals:
P3 partition, source-label edits, evaluation, human provenance, filesystem path,
cross-partition WAV leakage, conflicting coverage, implicit negative labels,
exhaustive-positive misrepresentation and changed missingness metrics. Each
case has a manifest SHA-256; the CSV and valid example are also hashed.

## Scientific scope and metrics

This preserves the predeclared P4.3q objective in `TASKS`: validate a future
controlled calibration proposal, distinguish partial positive coverage from
reviewed no_chirp negatives, prohibit WAV-group leakage/P3/label edits and
demonstrate refusals. It performs no scientific evaluation.

* Partial positives: matched-reference recall uses available reference chirps
  as denominator. Unmatched detections remain unknown, never automatic FPs;
  neither exhaustive WAV recall nor precision is claimed.
* Exhaustively reviewed no_chirp negatives: future false positives per reviewed
  negative WAV use only that negative denominator. Missing annotations cannot
  create negatives.
* Missing observations stay unknown, zero denominators are undefined/null,
  matching must be preregistered one-to-one, and group dependence/uncertainty
  must be reported before future evaluation.

Acceptance validates fictional schema consistency, not real provenance or
review completeness. No thresholds, production scores or V4 promotion are
authorized. The report retains status
`p43q_benchmark_protocol_descriptive_only` and false protection flags.

## Validation on 2026-11-25

* `python -B -m unittest tests.test_p4_cadence tests.test_p43q_benchmark_protocol -v`:
  28 passing tests.
* `python -B -m unittest discover -s tests -v`: 382 tests, OK, two existing
  optional real-project integration tests skipped (380 passed). No real-project
  integration was enabled. This includes the new synthetic subprocess integration.
* Direct invocation of the existing cadence `tests()` helper for P4.3q succeeds:
  seven P4.3q tests, 25 existing f/g/h/i-j regression tests, actual CLI report,
  status/protection/case-count checks. Report: 11 cases, one accepted, ten refused.
* Pure analysis runs with file opens, metadata reads and directory discovery
  patched to fail. A fresh interpreter runs imports and the complete CLI under
  an audit guard restricting reads to Python source/stdlib, writes to the new
  report directory, and rejecting network/process escape. Negative controls
  prove denial of decisions CSV, review metadata, WAV and annotation JSON reads.
* Existing output directories cannot be overwritten; external project arguments,
  duplicate IDs/groups, path-like IDs, boolean-as-count and unsafe schemas fail.
* `git diff --check` passes. P3, V4 and human annotations are absent from the patch.

The repository's supported runner is unittest discovery. A stock pytest
discovery also collects old helper functions named `test_pair` as tests and
fails on missing fixtures. Initial broad local checks additionally exposed
Windows inherited empty `GIT_CONFIG_VALUE_*` restoration and CRLF byte-size
artifacts in historical tests. The successful unittest run used a workspace
TEMP directory, `GIT_CONFIG_COUNT=0` (no network/auth required), and historical
files read from their unchanged Git blobs with LF. No historical source changes
are included in the repair.

## Independent review and resumption

An independent read-only scientific reviewer approved the four implementation
and test files after running 28 targeted tests and 25 regressions. Reviewed
SHA-256 values:

| File | SHA-256 |
| --- | --- |
| scripts/p43q_benchmark_protocol.py | e7e729f70a7edae8541f8a408c7eef53a2867eb545ca5ee82a62d7143c3a0eef |
| tests/test_p43q_benchmark_protocol.py | ca68db47d2b35315798249fa4e626b1e29d44dbddda00d20eac484ec5779c8a0 |
| scripts/run-p4-cadence.py | a3ef434a3d519db9452b93222e34b58ba963878143eaf01b0ada8e43b0caeca0 |
| tests/test_p4_cadence.py | d63a5def8753e6e1a9876126550665b39a4f80502baab27c1bad45e64fcc9729 |

After merge and resolution of #93, a new request under the existing
`control/p4-cadence-requests/` push trigger resumes the cadence. When all tasks
are present, the controller now replays P4.3q with its normal tests and a fresh
read-only scientific review before printing `P4_AUTONOMY_VERIFIED: p43q`, the
GitHub run ID and reviewer verdict. A veto still fails closed. On successful
completion, the existing finite-backlog stop requests a separate human decision
before any new experiment or detector variant; this is not the resolved #93 veto.
PR, merge and cadence run identifiers are recorded in the issue/PR discussion
after they exist.
