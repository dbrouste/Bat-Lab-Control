"""Parent-side acceptance of bounded observations from isolated Python children."""
import json
import math
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from scripts.p4_source_worker import WorkerCommandFailed
from scripts.p5_ft_d01_driver import CHIRPS, MAX_CACHE_ENTRIES, CACHE_KEYS, MANUAL_POINTS, ZOOM_RANGE
from scripts.p5_ft_d01_scope import HARNESS, check_directory, checked_stat, sha


HARNESS_SOURCE = Path(__file__).with_name("p5_ft_d01_driver.py").read_bytes()
MAX_ARTIFACT = 8 * 1024 * 1024
RECEIPT_VERSION = 5


CASE_CONTRACT = """Add substantive unskipped unittest regressions named
test_exact_short_192, test_exact_long_512, test_trajectory_identity, test_no_mutation
in test_tracker_evidence.py and test_switch_and_restore, test_selection_and_cache,
test_no_extra_detection in test_tracker_evidence_ui.py. Test configuration, version
and WAV invalidation. These suites supplement independent controller acceptance.

Fixed diagnostic API: bat_analyser.tracker_evidence.capture_evidence(y, sr,
**track_reassigned_ridge_kwargs) returns ((evidence[freq,time], absolute_times_s,
frequencies_hz, n_fft, hop), unchanged_tracker_return). Preserve the input and
trace/profile state. The controller uses full 80 ms WAV arrays and real tracker
kwargs at 192 kHz, with 0.8 ms and 3 ms candidates and no forced FFT/hop.
The verified upstream is the read-only sibling ../upstream. For native acceptance
the controller mounts MainWindow with WavSource, detected_calls, detection_path
and corresponding automatic draft editable_chirps, using the same WavSource data
and native select_detected_chirp. The selected index addresses editable_chirps.
Resolve that draft to a unique V4 call using native identity or bounds with
WAV and detection-branch provenance. Deleting a draft leaves detected_calls
in place, and retained manual drafts can offset automatic IDs. Neither list
position nor chirp_id alone identifies a call. A missing or ambiguous match
must report unavailable and clear stale evidence while preserving the view,
selection, annotations and curves without rerunning detection.
The controller exercises three transitions from visible exact evidence with
the switch still enabled: selecting an unmatched manual draft, removing the
current automatic draft's unique detector match, and adding a second match for
the current automatic draft. Unavailable transitions must make zero tracker calls.
For bounds-aware V4, pass the valid detected peak time as
time_mid, including when it differs from the midpoint, and use
peak_anchored_window=True. Use the actual window.image in the ViewBox,
with native col-major storage (time, frequency) and pixel edges half a bin from
the actual time/frequency centers (seconds and kHz in the view). Keep the evidence
image and current selection and view state after the native deferred zoom render.
Switching off must restore the ordinary tile for the refreshed view. Supply checkbox
ft_d01_tracker_evidence and label ft_d01_tracker_evidence_status. Negative
selection while enabled reports unavailable and clears stale evidence. Keep the
cache bounded to at most eight entries with reuse of the current key. For
configuration invalidation, read the optional window.settings integer
ft_d01_reassignment_n_fft (default 0 for adaptive sizing) as the real
tracker option n_fft. For version invalidation, use the selected detection
branch's revision SHA in the native branch metadata when available, alongside
the identity of the executed tracker. Recompute from current inputs after a
configuration, revision or WAV change. The controller independently reviews
identity and native behavior against the diff."""


def digest(value):
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def refuse_unless(condition, reason):
    if not condition:
        raise WorkerCommandFailed(reason)


def _pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate artifact key")
    return result


def finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite artifact number")
    return number


def reject_constant(value):
    raise ValueError("nonfinite artifact constant")


def observe(worker, source, mode):
    root = getattr(worker, "artifacts", source / ".worker-temp")
    if root not in {source / ".worker-temp", source.parent / "observations"}:
        raise WorkerCommandFailed("invalid private observation root")
    anchor = source.parent
    temp = check_directory(root, anchor=anchor)
    directory = Path(tempfile.mkdtemp(prefix="observe-", dir=temp))
    output = directory / "observation.json"
    uncertain = False
    failed = False
    try:
        # This returns only after the MXC command exits successfully at OS level.
        guard = getattr(worker, "before_observation", None)
        if guard is not None:
            guard()
        worker.run_observation([sys.executable, "-I", "-B", source / HARNESS,
                                mode, source, source.parent / "upstream", output])
        check_directory(directory, anchor=anchor)
        info = checked_stat(output)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_ARTIFACT:
            raise ValueError("invalid artifact size or type")
        with output.open("rb") as stream:
            data = stream.read(MAX_ARTIFACT + 1)
        if len(data) != info.st_size:
            raise ValueError("artifact changed during read")
        return json.loads(data, object_pairs_hook=_pairs,
                          parse_float=finite_float, parse_constant=reject_constant)
    except (subprocess.TimeoutExpired, KeyboardInterrupt, SystemExit):
        uncertain = True
        failed = True
        raise
    except (OSError, ValueError, RecursionError) as exc:
        failed = True
        raise WorkerCommandFailed("missing or invalid FT-D01 " + mode + " artifact") from exc
    except BaseException:
        failed = True
        raise
    finally:
        if not uncertain:
            try:
                check_directory(temp, anchor=anchor)
                # rmtree on Windows removes junctions without following them.
                if directory.is_symlink():
                    directory.unlink()
                else:
                    shutil.rmtree(directory, ignore_errors=False)
            except Exception:
                if not failed:
                    raise


def validate_reference(rows):
    refuse_unless(type(rows) is list and len(rows) == 5, "missing reference cases")
    for index, row in enumerate(rows):
        t, f, evidence, curve = (row[key] for key in ("times", "frequencies", "evidence", "curve"))
        bounds = CHIRPS[index % 2]
        fft, hop = ((192, 16), (512, 24), (192, 16), (512, 24), (256, 16))[index]
        refuse_unless(row["fft"] == fft and row["hop"] == hop and row["calls"] == 1
                      and t[0] > 0 and t[0] < bounds[0] / 1000 < bounds[1] / 1000 < t[-1]
                      and t[-1] < .08 and all(a < b for a, b in zip(t, t[1:]))
                      and all(a < b for a, b in zip(f, f[1:]))
                      and len(evidence) == len(f) and all(len(line) == len(t) for line in evidence)
                      and all(0 <= value <= 1 for line in evidence for value in line)
                      and max(max(line) for line in evidence) > min(min(line) for line in evidence)
                      and len(curve) > 1 and all(len(point) == 3 for point in curve),
                      "pinned V4 reference failed the fixed synthetic contract")


def ui_state(snapshot):
    return {name: snapshot[name] for name in
            ("selected", "ranges", "cursor", "region", "annotations", "curves")}


def validate_evidence(snapshot, row, expected_state, name):
    t, f = row["times"], row["frequencies"]
    dy = (f[1] - f[0]) / 1000
    dx = t[1] - t[0]
    geometry = (t[0] - dx / 2, f[0] / 1000 - dy / 2, dx, dy)
    refuse_unless(snapshot["checked"] is True and snapshot["pixels"] == row["evidence"]
                  and len(snapshot["geometry"]) == 4
                  and all(math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12)
                          for actual, expected in zip(snapshot["geometry"], geometry))
                  and ui_state(snapshot) == expected_state,
                  "native evidence image, coverage or selection state differs: " + name)


def validate_drafts(drafts, reference, off):
    shifted_off = drafts["shifted_off"]
    deleted_off = drafts["deleted_off"]
    manual, first, second = shifted_off["annotations"]
    refuse_unless(manual["source"] == "manual" and manual["chirp_id"] == 10
                  and manual["points"] == [{"t_ms": t, "f_khz": f} for t, f in MANUAL_POINTS]
                  and shifted_off["selected"] == 1 and deleted_off["selected"] == 0
                  and deleted_off["annotations"] == [second],
                  "native offset or deleted draft selection differs")
    for draft, expected_id, (start, stop, high, _) in zip((first, second), (11, 12), CHIRPS):
        refuse_unless(draft["chirp_id"] == expected_id and draft["source"] == "automatic"
                      and draft["status"] == "draft"
                      and draft["points"] == [{"t_ms": t, "f_khz": (high - 12000) / 1000}
                                              for t in (start, stop)],
                      "native draft bounds or provenance differs")
    for name, baseline, row in (("shifted", shifted_off, reference[0]),
                                ("deleted", deleted_off, reference[1]),
                                ("ambiguous_before", deleted_off, reference[1])):
        validate_evidence(drafts[name], row, ui_state(baseline), name)
    manual_off = drafts["manual_off"]
    refuse_unless(manual_off["selected"] == 0
                  and manual_off["annotations"] == [manual, first, second]
                  and manual_off["checked"] is False and manual_off["pixels"] == off["pixels"],
                  "native manual draft baseline differs")
    for name, baseline in (("unmatched", manual_off),
                           ("automatic_unmatched", drafts["deleted"]),
                           ("ambiguous", drafts["ambiguous_before"])):
        current = drafts[name]
        refuse_unless(current["checked"] is True and "unavailable" in current["status"].lower()
                      and (current["pixels"] is None or
                           (current["pixels"], current["geometry"]) == (off["pixels"], off["geometry"]))
                      and ui_state(current) == ui_state(baseline) and drafts[name + "_calls"] == 0,
                      "native " + name + " selection did not clear evidence or preserve state")
    for name in ("automatic_unmatched", "ambiguous"):
        refuse_unless(drafts[name + "_detections"] == 0,
                      "native " + name + " selection reran detection")


def validate_ui(ui, reference):
    off, restored = ui["off"], ui["restored"]
    ordinary = [[float(row * 5 + col - 90) for col in range(5)] for row in range(6)]
    refuse_unless(off["pixels"] == ordinary and off["checked"] is False
                  and off["enabled"] is True and off["selected"] == 0
                  and len(off["curves"]) == len(off["annotations"]) == 2
                  and off["ranges"] == [[.020, .070], [20., 80.]]
                  and off["cursor"] == .041 and off["region"][0] is False
                  and restored["pixels"] == ordinary and restored["checked"] is False
                  and restored["geometry"] == off["geometry"]
                  and ui_state(restored) == ui_state(off), "native off/restore or initial view differs")
    for annotation, curve, (start, stop, high, _) in zip(off["annotations"], off["curves"], CHIRPS):
        points = [{"t_ms": start, "f_khz": high / 1000},
                  {"t_ms": stop, "f_khz": (high - 24000) / 1000}]
        refuse_unless(annotation["points"] == points
                      and [curve[0][0], curve[0][-1]] == [start / 1000, stop / 1000]
                      and [curve[1][0], curve[1][-1]] == [high / 1000, (high - 24000) / 1000],
                      "native annotation or trajectory differs from fixture")
    zoom_off, zoom_restored = ui["zoom_off"], ui["zoom_restored"]
    zoom_state = dict(ui_state(off), ranges=[list(ZOOM_RANGE), [20., 80.]])
    for name, index in (("first", 0), ("cached", 0), ("again", 0), ("evicted", 0),
                        ("second", 1), ("wav", 2), ("config", 4), ("version", 4),
                        ("zoom_before", 0), ("zoom_on", 0)):
        snapshot = ui[name]
        selected = int(name == "second")
        expected_state = (zoom_state if name.startswith("zoom_")
                          else ui_state(ui["off_second"] if selected else off))
        refuse_unless(snapshot["selected"] == selected,
                      "native evidence image, coverage or selection state differs: " + name)
        validate_evidence(snapshot, reference[index], expected_state, name)
    refuse_unless(zoom_off["checked"] is False and zoom_restored["checked"] is False
                  and zoom_off["pixels"] is not None and zoom_off["pixels"] != ordinary
                  and zoom_restored["pixels"] == zoom_off["pixels"]
                  and zoom_restored["geometry"] == zoom_off["geometry"]
                  and ui_state(zoom_off) == ui_state(zoom_restored) == zoom_state,
                  "native zoom off/restore differs")
    refuse_unless(ui["anchors"] == [[peak / 1000] for _, _, _, peak in CHIRPS],
                  "native tracker did not use the detected peak times")
    missing = ui["unavailable"]
    refuse_unless(missing["selected"] == -1 and "unavailable" in missing["status"].lower()
                  and missing["pixels"] in (None, ordinary)
                  and ui["detections"] == 0 and ui["cache_calls"] == 0
                  and ui["varied_calls"] == MAX_CACHE_ENTRIES + 1
                  and 0 <= ui["eviction_calls"] <= 1, "native unavailable, detection or cache check failed")
    probes = ui["cache_probes"]
    refuse_unless(type(probes) is list and len(probes) == CACHE_KEYS
                  and all(type(count) is int and count in (0, 1) for count in probes)
                  and probes.count(0) <= MAX_CACHE_ENTRIES,
                  "native evidence cache exceeded the bound")
    for name in ("wav", "config", "version"):
        refuse_unless(ui[name + "_calls"] == 1 and ui[name + "_reuse"] == 0,
                      "native cache invalidation or reuse failed: " + name)
    validate_drafts(ui["drafts"], reference, off)


def accept(worker, source, snapshot, *, authorize):
    authorize()
    reference = observe(worker, source, "reference")
    validate_reference(reference)
    authorize()
    actual = observe(worker, source, "candidate")
    refuse_unless(digest(actual) == digest(reference), "V4 evidence, axes, FFT/hop or trajectory differs")
    authorize()
    ui = observe(worker, source, "native")
    try:
        validate_ui(ui, reference)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError, ValueError) as exc:
        raise WorkerCommandFailed("invalid native UI observations") from exc
    # Generated code executes only in the isolated children. Its observations
    # can be fabricated in-process. This receipt depends on independent
    # comparisons and is paired with mandatory source-only review.
    return {"version": RECEIPT_VERSION, "snapshot": digest(snapshot),
            "reference": digest(reference), "native": digest(ui)}


def receipt_matches(tests, snapshot):
    if not isinstance(tests, dict):
        return False
    receipt = tests.get("acceptance")
    return (isinstance(receipt, dict) and receipt.get("version") == RECEIPT_VERSION
            and receipt.get("snapshot") == digest(snapshot)
            and all(isinstance(receipt.get(key), str) and len(receipt[key]) == 64
                    for key in ("reference", "native")))
