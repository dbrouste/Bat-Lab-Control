# P4.5b calibration-only false-positive diagnosis

Authorization: issue #124. The owner explicitly authorized reading the previous
P4.5a protocol and report on 28 November solely to project calibration metadata.
The prior protocol SHA-256 is `77b17059177d8a67e129b1b80b5c4210598c19996291b10483bee3932693e615`;
reference run `46079218969`, result `bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0`.
No validation-partition input or P3 input, inventory, hash or global manifest may
be consulted. The old benchmark is never replayed.

## Acquisition and admission

`p45b_scope` authenticates the bounded prior metadata artifacts and projects only
the known calibration records: 184 exhaustively negative WAVs and eight positive
WAVs supplying 153 matched references. It retains all 89 zero-event negative
WAVs. Other calibration records and unmatched positive candidates are excluded.
The pure preflight checks all 653 negative event and 153 matched reference IDs,
counts and per-record provenance; it does not grant execution by itself.

The supervisor requires live unchanged human issue authorization, a closed #123,
strict server-side protection and independent approval of exact source bytes.
It holds the shared kernel lock and checks real, fresh quota strictly above the
20% reserve, with no overdrive, before setup and again after bootstrap. Unknown,
stale, pre-previous-session, future or depleted telemetry and any active/uncertain
AI reservation refuse execution. The durable scientific reservation is distinct
from a provider session: this deterministic process never starts a model and
does not create an AI session or change AI budgets, pacing or reservations.
After a native synthetic isolation probe, an exclusive started receipt prevents
replay following a crash or partial execution. A completed receipt makes future
cycles idle. No other task is selected by the production science entrypoint.

The scientific process receives read permission for the exact listed calibration
WAV and annotation files, a source-only snapshot exported from the pinned Python
package Git blobs, the runtime, and the projected evidence. The snapshot's sealed
code index is verified per module; no Git executable or source-repository metadata
is required inside the scientific sandbox. A complete source/dependency/figure
bootstrap must pass before started.json, with no WAV decoding or detector call.
It has no network, model, credential copy, or dataset-root read permission. Every
allowlisted input hash passes before audio decoding or detector import, and all
are rechecked before result publication. The source remains read-only. Reports
are generated in MXC's private temporary filesystem and returned through a bounded
flat ZIP protocol; the trusted supervisor validates paths, sizes and file types
before persisting them. The scientific child cannot write host outputs. No
generated test or model is permitted to read the corpus.

## Fixed extraction and descriptive measurements

The detector and geometry commits and options are unchanged from the reference.
The diagnostic independently extracts the calibration events using the frozen
V4 candidate API and final tracker; it never invokes P4.5a `execute` or `measure`.
Candidate counts and exact positive pairings must reproduce the reference.
Negative recordings contribute every candidate; positive recordings contribute
only matched candidates. Tracking exceptions/no-track outcomes remain explicit.

Features use final trajectories for duration, bandwidth, endpoint slope, median
absolute finite-difference curvature, and maximum temporal gap. The bounded
event waveform provides peak amplitude, RMS and integrated squared amplitude.
Amplitude SNR compares event RMS with the concatenated neighboring five-ms
regions (at least 512 samples of context on each side when available); it can
include other calls and is not a calibrated reference SNR.

A fixed 512-sample Hann STFT, hop 64, measures power around the final curve with
no extrapolation. Spectral contrast uses a robust same-frame median in 20–150
kHz below Nyquist, excluding three bins around the crest. Ridge width is the
contiguous half-power bin width, missing at a spectral boundary. The supported
frame fraction counts measured crest power above its background median. The
second-harmonic power ratio is missing beyond Nyquist; it does not identify a
fundamental. Spectral flatness and normalized entropy describe local noise.
Native echo-tail diagnostics are retained when available; echo identity is
explicitly unmeasured. Wall-clock profiling is excluded from event identities.
None of these measurements modifies a detector threshold or tracking option.

## Outputs and limits

The local report includes per-event CSV/JSON, per-record CSV (including empty
negatives), global and per-session distributions with explicit missing counts,
and measured final-trajectory figures for representative negative events.
Representatives are deterministic minima/medians/maxima of measured duration,
amplitude SNR and ridge width. Cohort-relative duration quartile groups are
exploratory descriptions, never ground-truth labels or detector rules.

There is no global precision/specificity estimate, label invention, parameter
tuning, variant comparison, scientific promotion or P4.5c/d. Case interpretation
remains for human review. A failed/partial one-shot attempt requires explicit
reconciliation; the ten-minute cadence cannot replay it.
