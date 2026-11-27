# P4.5a — frozen V4 reference benchmark

Scope: [human decision #112](https://github.com/dbrouste/Bat-Lab-Control/issues/112).
Only existing V4 on explicitly authorized calibration/validation recordings.
No variant, tuning, scientific promotion or P4.5b–d execution. P3 is embargoed:
no discovery, reads, hashing, scoring or membership inspection. This tool never
opens the dataset-wide `manifest.csv` or discovers files.

## Technical delivery and activation

Keep the controller change (`run-p4-cadence.py`, its tests and workflow variables)
in a separate technical PR from the benchmark implementation, tests and this
protocol documentation. The controller refuses to generate benchmark code or
execute until that implementation is installed. Existing P4.3/P4.4 allowlists
and their synthetic-only execution paths remain bounded to their original tasks.

Keep #111 open until technical checks and independent review are complete and
the actual scoped inputs are ready. Source presence alone never counts as a
completed benchmark. After verification, close #111 and add exactly one cadence
request under `control/p4-cadence-requests/`; do not create a request as a
substitute for supplying the authorized scope.

The controller runs synthetic tests, then an independent source-only Codex
review through the existing quota admission boundary. Unknown/insufficient
quota starts no Codex process and reserves no benchmark attempt. A reviewer
veto prevents data access. Successful review precedes an exclusive persistent
`p45a/started.json` reservation. Failures/crashes leave the reservation in place:
the operator must investigate; there is no automatic replay or repair of real
scientific inputs. On success, `p45a/completed.json` binds the protocol and
result hashes. The controller then stops for a new human decision before b–d.

## Required local scope

An operator must supply an independently reviewed `p45a_protocol.json`, outside
the dataset, with its approved SHA-256. This is a **scoped roster**, containing
only approved calibration/validation members, never an export of P3 membership.
The hash binds a declaration; it does not authenticate the reviewer or prove
that a session log or exhaustive review is truthful. Authenticate those before
configuring the trusted repository variables. Do not invent validation by
renaming calibration recordings or copy sessions across partitions.

At implementation time the local `dataset-v1` had a calibration directory and
no validation directory. No real roster, validation membership, session
attestation, approval identity or scientific result was fabricated. Synthetic
fixtures in tests are deliberately fictional and must never be used as the real
approved protocol.

Top-level schema (closed; no additional fields):

| Field | Required value |
| --- | --- |
| `schema_version` | Integer `1` |
| `authorization` | Object with `issue: 112`, `approved_by`, `approved_utc`, `session_provenance_ref` |
| `baseline` | `detector_sha`, `geometry_sha`, `options`, exactly as below |
| `records` | Nonempty list, containing both `calibration` and `validation` |

Baseline detector SHA: `db919efb8db0bca3692385383762b50e9cd3ae16`.
Geometry/laboratory SHA: `b26236c0d431c7c287e689c09ce95b6b2df83999`.
Both must be clean source checkouts. Execution requires a fresh interpreter:
any preloaded `bat_analysis`, `benchmark` or `chirp_geometry` module, including
namespace packages and transitive modules, is rejected before imports. The
current checkout and a module's `__file__` cannot authenticate cached code from
an older revision. Fresh production/geometry imports and their transitive
modules must all resolve inside the pinned checkouts; no reload fallback exists.
A dedicated scientific import finder compiles the exact Python blobs from the
pinned Git revisions, bypassing existing bytecode caches entirely. It remains
active for lazy scientific imports throughout the run; sourceless/native files
inside these scientific namespaces are refused. Existing sources and caches
are never rewritten or deleted. External dependency versions are still reported.

Fixed options:

```json
{
  "slope_filter_mode": "adaptive_v4",
  "n_fft": null,
  "hop": null,
  "use_broad_seed": true,
  "complete_ends": true,
  "trim_echo_rebound": true,
  "geometry_mode": "square_normals_v1",
  "time_slack_ms": 1.5,
  "max_seed_error_khz": 18.0
}
```

Each record has exactly these fields:

| Field | Meaning |
| --- | --- |
| `record_id` | Unique opaque ID, 1–100 ASCII letters/digits/underscore/hyphen |
| `partition` | Exactly `calibration` or `validation` |
| `session_id` | Authenticated acquisition session ID; case-insensitive grouping |
| `recording_group` | Unique recording identity, including any aliases/windows |
| `session_evidence_ref` | Reference to authenticated session provenance |
| `wav` | Relative `PARTITION/wav/.../NAME.wav` |
| `wav_sha256` | Approved lowercase SHA-256 of the complete WAV |
| `annotation` | Relative `PARTITION/annotations/.../FILE.json` |
| `annotation_sha256` | Approved lowercase SHA-256 of annotation bytes |
| `annotation_key` | Exact key in annotation JSON `files`; basename must match WAV |
| `coverage` | `partial_positive`, `exhaustive_no_chirp`, or `unknown` |
| `exhaustive_review` | Boolean true only for exhaustive no_chirp |
| `review_ref` | Reference to the authenticated coverage/review decision |
| `duration_s` | Approved positive duration, verified within one sample |

Session IDs cannot cross partitions. Recording IDs, groups, paths and actual
WAV hashes cannot repeat. Annotation bytes cannot cross partitions. Reusing an
annotation record is forbidden. Links/junctions, traversal, alternate streams,
reserved partition names and out-of-scope paths are rejected before file
resolution. All roster entries validate before any recording is inspected;
all hashes verify before detector import/audio decoding and again after scoring.

Annotations use the existing `{ "files": { "KEY": { "chirps": [...] } } }`
format. Only `source: manual`, `status: validated` chirps become references.
Manual points must be finite, strictly time-ordered and within the declared WAV
duration; silent filtering by the pinned scorer is rejected. A positive needs
at least one reference and must not have `review_status: no_chirp`. A reliable
negative requires explicit exhaustive review and `review_status: no_chirp`.
Its chirp list may be empty or retain only `source: automatic`, `status: draft`
proposals with `edited` absent or strictly boolean false. Stored drafts are
ignored as references; they neither establish negative coverage nor supply
detector events. Manual entries (including pending or excluded ones), validated
proposals, edited entries, unknown states/sources and malformed items remain
contradictions and are rejected. This matches the historical laboratory
`docs/REVIEWED_NEGATIVES.md` distinction between full-record human review and
unvalidated automatic proposals, without changing any annotation bytes.
Unknown coverage is excluded, never relabeled negative.

## Running

Trusted runner variables:

- `BATLAB_P45A_PROTOCOL`: absolute path to approved `p45a_protocol.json`.
- `BATLAB_P45A_PROTOCOL_SHA256`: its independently approved SHA-256.
- `BATLAB_P45A_DATASET`: root containing only the accessed approved partition paths.
- `BATLAB_P45A_PROCESSING`: clean checkout at the frozen detector SHA.
- `BATLAB_P45A_GEOMETRY`: clean checkout at the frozen geometry SHA.
- `BATLAB_CONTROL_STATE_DIR`: existing persistent state parent outside source/data.

The workflow uses its existing shared maintenance concurrency group and quota
policy. It writes local results under `BATLAB_CONTROL_STATE_DIR/p45a/report`.
No WAVs, annotations, per-reference results or local paths are uploaded.

For an explicitly authorized operator-run benchmark (outside cadence), use:

```powershell
python -B -m scripts.p45a_v4_reference_benchmark `
  --protocol C:\approved-scope\p45a_protocol.json `
  --protocol-sha256 APPROVED_SHA256 `
  --dataset C:\approved-dataset `
  --processing C:\pinned-v4 `
  --geometry C:\pinned-laboratory `
  --output C:\new-local-reports\p45a
```

The CLI itself does not implement the cadence review/quota/attempt reservation;
use the controller for the reviewed one-attempt workflow. Output must be new,
have an existing parent, and be disjoint from inputs and source. Original files
are opened read-only; annotations/manifests are never rewritten or copied into
a mutable benchmark workspace.

## Measurements and limits

The actual frozen `detect_candidates_snr_blobs(..., slope_filter_mode="adaptive_v4")`
provides candidates. The frozen one-to-one matcher uses square geometry, 1.5 ms
slack and 18 kHz-equivalent seed distance. The actual reassignment tracker runs
on every candidate, with no annotation-derived seed or candidate selection.
The frozen `compare_trajectory` scorer provides geometric/frequency/temporal
diagnostics, using the fixed reference SNR and square-normal geometry.

`summary.json` and `records.csv` report partition and session counts, recall on
available references, candidate events per reviewed negative recording/hour,
conditional track errors/coverage, missing tracks, tracker exceptions and
record exclusions. Available-reference denominators on excluded positive
recordings remain visible separately. Detector execution errors exclude a
record; tracker errors remain unknown, distinct from a known absent track or
missed detection. Each partition needs an observed outcome to complete.

Precision, specificity and full-record recall are not estimated. Unmatched
events on partially annotated positives have unknown attribution. Historical
vertical frequency error extrapolates endpoints; square-normal error conditions
on covered normals, so coverage is reported alongside error. These are
descriptive diagnostics, not calibrated superiority or causal failure claims.

Intervals resample whole observed sessions (1,000 replicates, seed 45001),
recomputing pooled ratios/means, separately for each partition and metric.
Fewer than two eligible sessions yields null interval bounds. Sessions with
missing outcomes are listed but cannot remove missingness bias; the bootstrap
does not establish independence, population coverage or generalization.
No P3 split-isolation claim is made by inspecting embargoed membership.

### Verified byte consumption

The protocol and each annotation are parsed from the exact bounded byte buffer
whose approved SHA-256 was verified. Audio is decoded only from a verified
in-memory buffer, never by reopening its path after a separate hash pass.
All input hashes still pass before production imports; per-record verification
precedes parsing/decoding again. A consumed-byte SHA mismatch stops execution,
rather than becoming a measurement exclusion. Final path/hash checks remain.
Regular files without hardlinks or redirected ancestors are required.
Metadata is bounded to 32 MiB per file and WAV buffers to 1 GiB per recording;
oversized approved inputs are refused before runtime import, not truncated.
Input roots must remain trusted and stable; these checks do not provide OS
isolation against a hostile actor concurrently changing filesystem namespaces.

Run deterministic source-only checks:

```powershell
python -B -m unittest discover -s tests -p test_p45a_v4_reference_benchmark.py -v
python -B -m unittest discover -s tests -p test_p4_cadence.py -v
```

These use generated WAV/JSON fixtures and mocked production interfaces. They
verify safety, arithmetic and wiring, and do not constitute a real V4 performance
measurement or an independent review of this implementation.

## Preparing a candidate from existing approved membership

`scripts/p45a_prepare_protocol.py` is a deterministic preparation step only.
It can run without Codex or the production detector and does not execute the
benchmark. It must not be used to invent or rediscover cohort membership.

Supply a separate `p45a_membership.json` from an authenticated source that
contains **only** the explicitly authorized calibration/validation recording
identities. Use the exact schema above, including authorization and baseline,
but omit `wav_sha256` and `annotation_sha256` from every record. All other
fields, including session/review evidence references, coverage, exhaustive
review flag and duration, are mandatory declarations supplied by that source.
The roster must not contain P3 membership, even as excluded rows. Never
derive it by reading the global dataset manifest or recursing the corpus.

Both physical partition paths must already exist and correspond to the
authorized logical cohorts. If a logical validation cohort has no separate
physical path, stop: prepare a separately reviewed scoped staging procedure
from its explicit existing membership. Do not rename calibration as validation,
discover data, create a new scientific split, or access P3 to solve this.

Run from the controller checkout (paths below are illustrative):

```powershell
python -B -m scripts.p45a_prepare_protocol `
  --roster C:\approved-scope\p45a_membership.json `
  --roster-sha256 AUTHENTICATED_ROSTER_SHA256 `
  --dataset C:\approved-dataset `
  --output C:\approved-scope\candidate-run-001
```

The roster hash must come from the authenticated roster provenance; computing
a hash locally does not establish approval. The preparation validates the
entire roster schema and lexical paths before hashing any recording, reads
only explicitly enumerated scoped files, rejects links, hardlinks, reserved
device/alias paths, mismatched identities and duplicate content, and rechecks
hashes before writing a fresh external output. It never interprets annotations,
decodes audio, validates actual duration, verifies scientific checkout pins,
or authenticates declarations. It does not establish P3 split isolation
by inspecting P3. The input and output roots must be trusted and stable;
this is not an OS-level isolation boundary against concurrent hostile changes.

Outputs: `p45a_protocol.candidate.json` and `preflight_summary.json`.
The candidate filename deliberately differs from the executable protocol
filename. The summary explicitly denies activation and independent approval.
Review the exact candidate bytes and their digest, verify the declarations,
source pins and all remaining readiness requirements independently, then
publish the approved bytes under the required `p45a_protocol.json` filename
and configure trusted variables **only** after genuine approval. This tool
does not set variables, close #111, dispatch a run, or authorize P4.5b–d.

The existing P4.5a synthetic contract suite also exercises the preparation
using fictional file bytes; it does not measure real detector performance.
