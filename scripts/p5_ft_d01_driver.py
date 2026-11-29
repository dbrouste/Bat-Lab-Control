"""Fixed FT-D01 child driver. The parent validates its observations."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
import time


TRACKER_HASH = "8c9a32f98cdbce6f04628299939f7bd20f8ac9b3cea4ec5f26f29fd2aee644a3"
RATE = 192000
CHIRPS = ((37, 37.8, 62000, 37.12), (53, 56, 56000, 55.5))
ZOOM_RANGE = (.025, .065)
MAX_CACHE_ENTRIES = 8
CACHE_KEYS = MAX_CACHE_ENTRIES + 3
MANUAL_POINTS = ((44., 60.), (46., 48.))


def fixtures():
    import numpy as np

    for seed, noise in ((130, .002), (131, .014)):
        y = np.random.default_rng(seed).normal(0, noise, round(.080 * RATE)).astype("float32")
        ts = np.arange(y.size) / RATE
        cases = []
        for start_ms, stop_ms, high, peak_ms in CHIRPS:
            start, stop = start_ms / 1000, stop_ms / 1000
            duration = (stop_ms - start_ms) / 1000
            relative = ts - start
            inside = (ts >= start) & (ts < stop)
            t = relative[inside]
            y[inside] += .75 * np.sin(np.pi * t / duration)**2 * np.sin(
                2 * np.pi * (high * t - 12000 * t**2 / duration))
            cases.append(dict(time_mid=peak_ms / 1000,
                              duration=duration, seed_freq_hz=high - 12000,
                              time_bounds_s=(start, stop), peak_anchored_window=True))
        yield y, cases


def tracker_operand(upstream):
    source = (upstream / "bat_analysis/reassignment_tracking.py").read_bytes()
    if hashlib.sha256(source).hexdigest() != TRACKER_HASH:
        raise ValueError("unrecognized pinned V4 tracker")
    tree = ast.parse(source)
    tracker = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == "track_reassigned_ridge")
    follow = next(node for node in tracker.body if isinstance(node, ast.FunctionDef)
                  and node.name == "follow")
    score = next(node for node in ast.walk(follow) if isinstance(node, ast.Assign)
                 and ast.unparse(node.targets[0]) == "new"
                 and ast.unparse(node.value)
                 == "best_transition + 2.5 * evidence[:, col, None] - gap_penalty")
    weighting = next(node for node in tracker.body if isinstance(node, ast.AugAssign)
                     and ast.unparse(node.target) == "evidence[snr < 2]")
    if not weighting.lineno < follow.lineno < score.lineno:
        raise ValueError("unrecognized tracker DP dataflow")
    return score.lineno


def reference_capture(tracker, line, y, kwargs):
    snapshot = []
    code = tracker.__code__
    previous = sys.gettrace()

    def trace(frame, event, value):
        if (event == "line" and frame.f_lineno == line and not snapshot
                and frame.f_back is not None and frame.f_back.f_code is code):
            local = frame.f_back.f_locals
            snapshot.extend([local[key].copy() for key in ("evidence", "t", "freqs")])
            snapshot.extend(local[key] for key in ("n_fft", "hop"))
        return trace

    def dispatch(frame, event, value):
        if (event == "call" and frame.f_code.co_name == "follow"
                and frame.f_code.co_filename == code.co_filename):
            return trace
        return None

    sys.settrace(dispatch)
    try:
        result = tracker(y, RATE, **kwargs)
    finally:
        sys.settrace(previous)
    return snapshot, result


def observe_calls(tracker, operation, *, anchors=None):
    calls = []
    previous = sys.getprofile()
    trace = sys.gettrace()
    code = tracker.__code__

    def profiler(frame, event, value):
        if event == "call" and frame.f_code is code:
            calls.append(1)
            if anchors is not None:
                anchors.append(float(frame.f_locals["time_mid"]))

    sys.setprofile(profiler)
    try:
        value = operation()
        if sys.getprofile() is not profiler or sys.gettrace() is not trace:
            raise ValueError("profiling or tracing leaked")
        return value, len(calls)
    finally:
        sys.setprofile(previous)


def array(value, dimensions):
    import numpy as np

    data = np.asarray(value)
    if (data.ndim != dimensions or not 0 < data.size <= 100000
            or data.dtype.kind not in "fiu" or not np.isfinite(data).all()):
        raise ValueError("invalid diagnostic array")
    return data.tolist()


def dsp(tracker, capture):
    rows = []
    for seed_index, (samples, cases) in enumerate(fixtures()):
        if seed_index == 1:
            cases.append(dict(cases[0], n_fft=256))
        for kwargs in cases:
            y = samples.copy()
            original = y.tobytes()
            y.flags.writeable = False
            (diagnostic, curve), calls = observe_calls(tracker, lambda: capture(y, kwargs))
            evidence, times, frequencies, fft, hop = diagnostic
            if y.tobytes() != original or y.flags.writeable:
                raise ValueError("tracker mutated synthetic samples")
            if type(fft) is not int or type(hop) is not int:
                raise ValueError("invalid FFT parameters")
            rows.append(dict(evidence=array(evidence, 2), times=array(times, 1),
                             frequencies=array(frequencies, 1), fft=fft, hop=hop,
                             curve=array(curve, 2), calls=calls))
    return rows


def native_ui(tracker, upstream, scratch):
    import numpy as np
    import soundfile as sf
    from PySide6 import QtPrintSupport  # Initialize before pyqtgraph.
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel
    import pyqtgraph as pg
    from types import SimpleNamespace
    from unittest.mock import patch

    from bat_analyser import window as native
    from bat_analyser.chirp_session import new_candidates, replace_automatic_chirps
    from bat_analyser.spectrogram_engine import SpectrogramResult
    from bat_analyser.wav_source import WavSource

    settings_path = str(scratch / "ui.ini")

    def isolated_settings(*args):
        return QSettings(settings_path, QSettings.Format.IniFormat)

    settings = isolated_settings()
    settings.setValue("analysis_repo", str(upstream))
    settings.setValue("prefetch_count", 0)
    settings.setValue("reassignment_percent", 0)
    # Keep the native zoom tile within the existing artifact array bound.
    settings.setValue("fft_size", 256)
    settings.setValue("overlap_mode", "50")
    settings.setValue("ft_d01_reassignment_n_fft", 0)
    settings.sync()

    (samples, _), (replacement, _) = fixtures()
    wav = scratch / "synthetic.wav"
    sf.write(str(wav), samples, RATE, subtype="FLOAT")
    app = QApplication([])
    attempts = []
    revision = "1" * 40
    waiting_for_zoom = False
    start_auto_detection = native.MainWindow._start_auto_detection

    def local_branch_metadata(repo):
        return "synthetic-v4", {"synthetic-v4": dict(sha=revision, ref="HEAD", dirty=False)}

    def detection(*args, **kwargs):
        attempts.append(1)
        raise ValueError("unexpected detection")

    def disabled(*args, **kwargs):
        return None

    def auto_detection(window):
        # The native scheduler completion checks for a pending detector.
        # This synthetic mount has none. Toggle/selection calls still fail.
        if waiting_for_zoom and sys._getframe(1).f_code.co_name == "_spectrogram_ready":
            return start_auto_detection(window)
        return detection()

    # Isolate peripheral services only. Native rendering, selection, signals
    # and the feature handlers run without patches.
    with (patch.object(native, "QSettings", isolated_settings),
          patch.object(native, "branch_commits", local_branch_metadata),
          patch.object(native.MainWindow, "_queue_next_chirp_prefetch", disabled),
          patch.object(native.MainWindow, "_prefetch_next", disabled),
          patch.object(native.MainWindow, "play", disabled),
          patch.object(native.MainWindow, "detect_chirps", detection),
          patch.object(native.MainWindow, "_prefetch_detections", detection),
          patch.object(native.MainWindow, "_start_auto_detection", auto_detection)):
        def exercise(probe=None):
            window = native.MainWindow()
            try:
                return mounted(window, probe)
            finally:
                window.close()
                window.deleteLater()
                app.processEvents()

        def mounted(window, probe):
            nonlocal revision, waiting_for_zoom
            checkbox = window.findChild(QCheckBox, "ft_d01_tracker_evidence")
            status = window.findChild(QLabel, "ft_d01_tracker_evidence_status")
            if checkbox is None or status is None:
                raise ValueError("native FT-D01 controls not present")
            window.show()
            app.processEvents()
            window.auto_notch.setChecked(False)

            def snapshot(*, pump_events=True):
                if pump_events:
                    app.processEvents()
                image = window.image
                if not isinstance(image, pg.ImageItem) or image.getViewBox() is not window.plot.plotItem.vb:
                    raise ValueError("expected the native spectrogram image")
                transform = image.transform()
                return dict(pixels=array(image.image.T, 2) if image.isVisible() else None,
                            geometry=[transform.dx(), transform.dy(), transform.m11(), transform.m22()],
                            checked=checkbox.isChecked(), enabled=checkbox.isEnabled(),
                            status=status.text()[:256], selected=window._selected_chirp_index,
                            ranges=window.plot.plotItem.vb.viewRange(),
                            cursor=float(window.playhead.value()),
                            region=[window.region.isVisible(), *window.region.getRegion()],
                            annotations=json.loads(json.dumps(window.editable_chirps)),
                            curves=[[array(axis, 1) for axis in item.getData()]
                                    + [item.zValue()] for item in window.chirp_curves])

            window.source = WavSource(wav)
            window.sample_rate = RATE
            window.detection_path = str(wav)
            branch = window._selected_detection_branch()
            window._loaded_primary_branch = branch
            window.detected_calls = [
                SimpleNamespace(t_start_ms=start, t_end_ms=stop, peak_freq_khz=(high - 12000) / 1000,
                                peak_time_ms=peak)
                for start, stop, high, peak in CHIRPS
            ]
            window.editable_chirps = [
                dict(chirp_id=i+1, source="automatic", status="draft",
                     analysis_branch=branch, analysis_commit=revision,
                     ridge_model="synthetic", points=[
                         dict(t_ms=start, f_khz=high / 1000),
                         dict(t_ms=stop, f_khz=(high - 24000) / 1000)])
                for i, (start, stop, high, _) in enumerate(CHIRPS)
            ]
            # Exercise the actual display/selection state with a fixed STFT tile.
            times = np.linspace(.025, .065, 5)
            ordinary = np.arange(30, dtype=float).reshape(6, 5) - 90
            window._render_spectrogram(SpectrogramResult(np.linspace(0, 96000, 6), times, ordinary),
                                       .020, .070)
            window.plot.setYRange(20, 80, padding=0)
            window.playhead.setValue(.041)
            window.select_detected_chirp(1)
            off_second = snapshot()
            window.select_detected_chirp(0)
            off = snapshot()
            if probe == "zoom":
                timeouts, ready = [], []
                window.zoom_timer.timeout.connect(lambda: timeouts.append(1))
                window.scheduler.ready.connect(lambda generation, path, _: ready.append(
                    (generation, str(path))))

                def zoom():
                    nonlocal waiting_for_zoom
                    window.spectrogram_cache.clear()
                    generation = window.scheduler.generation
                    timeouts.clear()
                    ready.clear()
                    window.plot.setXRange(*ZOOM_RANGE, padding=0)
                    if not window.zoom_timer.isActive():
                        raise ValueError("native zoom timer was not armed")
                    before = snapshot(pump_events=False)
                    waiting_for_zoom = True
                    try:
                        deadline = time.monotonic() + 5
                        while not ready and time.monotonic() < deadline:
                            app.processEvents()
                            time.sleep(.01)
                    finally:
                        waiting_for_zoom = False
                    if (timeouts != [1] or ready != [(generation + 1, str(wav))]
                            or window.scheduler.generation != generation + 1
                            or window.zoom_timer.isActive()
                            or window._visible_request_range != ZOOM_RANGE):
                        raise ValueError("native zoom refresh did not complete")
                    return before, snapshot()

                _, zoom_off = zoom()
                window.plot.setXRange(.020, .070, padding=0)
                checkbox.click()
                zoom_before, zoom_on = zoom()
                checkbox.click()
                return dict(zoom_off=zoom_off, zoom_before=zoom_before, zoom_on=zoom_on,
                            zoom_restored=snapshot())

            def click_and_read():
                checkbox.click()
                return snapshot()

            def select(index=0):
                window.select_detected_chirp(index)
                return snapshot()

            if probe == "drafts":
                manual = dict(chirp_id=10, status="draft", source="manual", points=[
                    dict(t_ms=t, f_khz=f) for t, f in MANUAL_POINTS])
                window.editable_chirps, _ = replace_automatic_chirps(
                    [manual], new_candidates(window.detected_calls), branch, revision)
                window._refresh_chirp_selector()
                manual_off = select(0)
                shifted_off = select(1)
                shifted = click_and_read()
                unmatched, unmatched_calls = observe_calls(tracker, lambda: select(0))
                checkbox.click()
                # Delete through the native selector and editor. Both detector
                # calls remain, while the second draft moves to index zero.
                # Saving also refreshes the WAV browser and schedules its
                # background prefetch. Isolate that peripheral callback.
                with patch.object(window, "_refresh_wav_browser", disabled):
                    for _ in range(2):
                        window.detect_choice.setCurrentIndex(0)
                        window.delete_selected_chirp()
                deleted_off = select(0)
                deleted = click_and_read()
                selected_index = window.detect_choice.currentIndex()
                if selected_index != deleted["selected"]:
                    raise ValueError("native selector differs from the selected draft")

                def refresh_selection():
                    window.detect_choice.currentIndexChanged.emit(selected_index)
                    return snapshot()

                def observe_unavailable():
                    previous_attempts = len(attempts)
                    state, calls = observe_calls(tracker, refresh_selection)
                    return state, calls, len(attempts) - previous_attempts

                # Change detector metadata without touching the selected draft
                # or switching off the visible evidence.
                candidate = window.detected_calls.pop(1)
                automatic_unmatched, automatic_unmatched_calls, automatic_unmatched_detections = (
                    observe_unavailable())
                window.detected_calls.insert(1, candidate)
                ambiguous_before = refresh_selection()
                window.detected_calls.append(SimpleNamespace(
                    **dict(vars(candidate), peak_time_ms=54.5)))
                ambiguous, ambiguous_calls, ambiguous_detections = observe_unavailable()
                return dict(manual_off=manual_off, shifted_off=shifted_off, shifted=shifted,
                            unmatched=unmatched, unmatched_calls=unmatched_calls,
                            deleted_off=deleted_off, deleted=deleted,
                            automatic_unmatched=automatic_unmatched,
                            automatic_unmatched_calls=automatic_unmatched_calls,
                            automatic_unmatched_detections=automatic_unmatched_detections,
                            ambiguous_before=ambiguous_before, ambiguous=ambiguous,
                            ambiguous_calls=ambiguous_calls,
                            ambiguous_detections=ambiguous_detections)

            first_anchors, second_anchors = [], []
            first, _ = observe_calls(tracker, click_and_read, anchors=first_anchors)
            checkbox.click()
            restored = snapshot()

            cached, cache_calls = observe_calls(tracker, click_and_read)
            second, _ = observe_calls(tracker, lambda: select(1), anchors=second_anchors)
            window.select_detected_chirp(0)
            again = snapshot()

            # Force more distinct keys on this same WAV than the contract permits.
            def vary_candidates():
                for i in range(CACHE_KEYS - 2):
                    window.detected_calls[1].peak_freq_khz = 42 + i / 8
                    window.select_detected_chirp(1)
                    app.processEvents()

            _, varied_calls = observe_calls(tracker, vary_candidates)

            if probe is not None:
                if probe != 0:
                    window.detected_calls[1].peak_freq_khz = (
                        44 if probe == 1 else 42 + (probe - 2) / 8)
                _, calls = observe_calls(tracker, lambda: select(int(probe != 0)))
                return calls

            evicted, eviction_calls = observe_calls(tracker, select)
            invalidations = {}

            def measure(name, change):
                def changed():
                    change()
                    return select()

                invalidations[name], invalidations[name + "_calls"] = observe_calls(tracker, changed)
                _, invalidations[name + "_reuse"] = observe_calls(tracker, select)

            def replace_wav():
                # Replace the synthetic WAV in place with the same length.
                prior_mtime = wav.stat().st_mtime_ns
                sf.write(str(wav), replacement, RATE, subtype="FLOAT")
                os.utime(wav, ns=(prior_mtime, prior_mtime + 2_000_000_000))
                window.source = WavSource(wav)

            def refresh_revision():
                nonlocal revision
                # Refresh the same branch name with new local revision metadata.
                revision = "2" * 40
                window._refresh_analysis_branch_choices()

            measure("wav", replace_wav)
            measure("config", lambda: window.settings.setValue("ft_d01_reassignment_n_fft", 256))
            measure("version", refresh_revision)
            window.select_detected_chirp(-1)
            unavailable = snapshot()
            return dict(off=off, off_second=off_second, first=first, restored=restored, cached=cached,
                        second=second, again=again, evicted=evicted, unavailable=unavailable,
                        anchors=[first_anchors, second_anchors],
                        cache_calls=cache_calls, varied_calls=varied_calls,
                        eviction_calls=eviction_calls, **invalidations)

        # Each probe gets an identical fill in a fresh window, so misses
        # cannot evict keys before their own probes.
        probes = [exercise(key) for key in range(CACHE_KEYS)]
        zoom_result = exercise("zoom")
        draft_result = exercise("drafts")
        result = exercise()
        return dict(result, **zoom_result, drafts=draft_result,
                    cache_probes=probes, detections=len(attempts))


def main():
    mode, root, upstream, output = sys.argv[1:]
    root, upstream, output = (Path(value).resolve() for value in (root, upstream, output))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(upstream))
    from bat_analysis.reassignment_tracking import track_reassigned_ridge as tracker
    if Path(tracker.__code__.co_filename).resolve() != upstream / "bat_analysis/reassignment_tracking.py":
        raise ValueError("tracker did not load from pinned upstream")
    if mode == "reference":
        line = tracker_operand(upstream)
        result = dsp(tracker, lambda y, kwargs: reference_capture(tracker, line, y, kwargs))
    else:
        sys.path.insert(0, str(root))
        if mode == "candidate":
            from bat_analyser.tracker_evidence import capture_evidence
            result = dsp(tracker, lambda y, kwargs: capture_evidence(y, RATE, **kwargs))
        elif mode == "native":
            result = native_ui(tracker, upstream, output.parent)
        else:
            raise ValueError("unknown observation mode")
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
