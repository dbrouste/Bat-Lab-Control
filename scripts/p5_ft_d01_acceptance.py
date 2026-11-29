"""Controller-owned numerical and native-widget acceptance, staged after generation."""

HARNESS_SOURCE = r'''import ast
from contextlib import contextmanager
import importlib
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT.parent / "upstream"
sys.path.insert(0, str(UPSTREAM))


def signal(duration, shift=0, start=0.037):
    rate = 192000
    t = np.arange(round(rate * duration), dtype=np.float64) / rate
    samples = .6 * np.sin(2 * np.pi * ((62000 + shift) * t - 150000 * t*t))
    samples += .17 * np.sin(2 * np.pi * (28000 * t + 20000 * t*t))
    return samples, rate, start


class ControllerAcceptance(unittest.TestCase):
    def setUp(self):
        module = importlib.import_module("bat_analysis.reassignment_tracking")
        self.tracker = module.track_reassigned_ridge
        path = UPSTREAM / "bat_analysis" / "reassignment_tracking.py"
        self.assertEqual(Path(self.tracker.__code__.co_filename).resolve(), path)
        tree = ast.parse(path.read_bytes())
        self.function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                             and node.name == "track_reassigned_ridge")
        self.adapter = importlib.import_module("test_tracker_evidence")
        self.capture = importlib.import_module("bat_analyser.tracker_evidence").capture_evidence

    @contextmanager
    def tracker_calls(self):
        previous = sys.getprofile()
        calls = []

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is self.tracker.__code__:
                calls.append(1)

        sys.setprofile(observe)
        try:
            yield calls
            self.assertIs(sys.getprofile(), observe)
        finally:
            sys.setprofile(previous)

    def oracle(self, args, kwargs, fft, start):
        # The adapter supplies source coordinates, never expected array values.
        # Read the operand at its use in pinned upstream, before the DP updates.
        (line, matrix, times, frequencies, fft_name, hop_name,
         time_is_relative, time_is_first_axis) = self.adapter.DP_OPERAND
        self.assertIs(type(time_is_relative), bool)
        self.assertIs(type(time_is_first_axis), bool)
        self.assertTrue(any(isinstance(node, ast.Subscript) and node.lineno == line
                            and isinstance(node.value, ast.Name) and node.value.id == matrix
                            for node in ast.walk(self.function)))
        snapshots = []

        def trace(frame, event, arg):
            if event == "line" and frame.f_lineno == line and not snapshots:
                local = frame.f_locals
                snapshots.append((*(np.array(local[key], copy=True)
                                    for key in (matrix, times, frequencies)),
                                  int(local[fft_name]), int(local[hop_name])))
            return trace

        def dispatch(frame, event, arg):
            if event == "call" and frame.f_code is self.tracker.__code__:
                return trace
            return None

        previous = sys.gettrace()
        sys.settrace(dispatch)
        try:
            trajectory = self.tracker(*args, **kwargs)
        finally:
            sys.settrace(previous)
        self.assertEqual(len(snapshots), 1)
        evidence, t, f, captured_fft, hop = snapshots[0]
        if time_is_relative:
            t = t + start
        if time_is_first_axis:
            evidence = evidence.T
        self.assertEqual(captured_fft, fft)
        self.assertGreater(hop, 0)
        self.assertEqual(evidence.shape, (len(f), len(t)))
        self.assertTrue(np.isfinite(evidence).all())
        self.assertGreater(np.ptp(evidence), 0)
        self.assertGreaterEqual(evidence.min(), 0)
        self.assertLessEqual(evidence.max(), 1)
        self.assertTrue((np.diff(t) > 0).all() and (np.diff(f) > 0).all())
        return (evidence, t, f, captured_fft, hop), trajectory

    def check_case(self, duration, fft, shift=0, start=0.037):
        samples, rate, start = signal(duration, shift, start)
        original = samples.copy()
        samples.flags.writeable = False
        args, kwargs = self.adapter.tracker_inputs(samples, rate, start)
        self.assertTrue(any(isinstance(value, np.ndarray) and np.shares_memory(value, samples)
                            for value in (*args, *kwargs.values())))
        expected, trajectory = self.oracle(args, kwargs, fft, start)
        previous = sys.gettrace()
        with self.tracker_calls() as calls:
            actual, traced_trajectory = self.capture(*args, **kwargs)
        self.assertEqual(calls, [1])
        self.assertIs(sys.gettrace(), previous)
        self.assertEqual(len(actual), 5)
        for observed, wanted in zip(actual, expected):
            np.testing.assert_array_equal(observed, wanted)
        np.testing.assert_equal(traced_trajectory, trajectory)
        np.testing.assert_array_equal(samples, original)
        t = expected[1]
        self.assertGreaterEqual(t[0], start)
        self.assertLessEqual(t[-1], start + duration)
        return expected

    def test_short(self):
        self.check_case(.009, 192)
        self.check_case(.009, 192, -5000, .111)

    def test_long(self):
        self.check_case(.048, 512)
        self.check_case(.048, 512, -5000, .111)

    def test_native_toggle_selection_and_unavailable(self):
        ui = importlib.import_module("test_tracker_evidence_ui")
        window_module = importlib.import_module("bat_analyser.window")
        candidates = [signal(.009), signal(.048, -5000, .111)]
        expected = [self.check_case(.009, 192), self.check_case(.048, 512, -5000, .111)]
        # The fixture mounts the real window with synthetic selected-candidate state.
        # No fixture method performs the toggle or supplies expected renderer values.
        with ui.mount_window(candidates) as (app, window, select, artist, state, detections):
            self.assertEqual(type(window).__module__, window_module.__name__)
            qt = next(base.__module__.split(".")[0] for base in type(window).__mro__
                      if base.__module__.startswith(("PyQt", "PySide")))
            widgets = importlib.import_module(qt + ".QtWidgets")
            checkbox = window.findChild(widgets.QCheckBox, "ft_d01_tracker_evidence")
            self.assertIsNotNone(checkbox)
            self.assertFalse(checkbox.isChecked())
            self.assertTrue(checkbox.isEnabled())

            def displayed():
                image = artist()
                self.assertTrue(type(image).__module__.startswith(("matplotlib.", "pyqtgraph.")))
                owner = image.figure.canvas if hasattr(image, "figure") else image.getViewWidget()
                self.assertTrue(window.isAncestorOf(owner))
                pixels = image.get_array() if hasattr(image, "get_array") else image.image
                return np.array(pixels, copy=True)

            select(0)
            app.processEvents()
            before, state_before, count = displayed(), state(), detections()
            checkbox.click()
            app.processEvents()
            self.assertTrue(checkbox.isChecked())
            first = displayed()
            np.testing.assert_array_equal(first, expected[0][0])
            self.assertFalse(np.array_equal(before, first))
            self.assertEqual(state(), state_before)
            checkbox.click()
            app.processEvents()
            np.testing.assert_array_equal(displayed(), before)
            self.assertEqual(state(), state_before)
            with self.tracker_calls() as calls:
                checkbox.click()
                app.processEvents()
                np.testing.assert_array_equal(displayed(), first)
            self.assertFalse(calls, "unchanged candidate should reuse cached evidence")
            select(1)
            app.processEvents()
            np.testing.assert_array_equal(displayed(), expected[1][0])
            select(0)
            app.processEvents()
            np.testing.assert_array_equal(displayed(), first)
            select(None)
            app.processEvents()
            status = window.findChild(widgets.QLabel, "ft_d01_tracker_evidence_status")
            self.assertIsNotNone(status)
            self.assertIn("unavailable", status.text().lower())
            image = artist()
            if image is not None:
                visible = image.get_visible() if hasattr(image, "get_visible") else image.isVisible()
                if visible:
                    self.assertFalse(np.array_equal(displayed(), first),
                                     "unavailable evidence must not leave stale evidence visible")
            self.assertEqual(detections(), count)
'''

CASE_CONTRACT = """Implement these active unittest cases with substantive assertions:
test_tracker_evidence.py: test_exact_short_192, test_exact_long_512,
test_trajectory_identity, test_no_mutation.
test_tracker_evidence_ui.py: test_switch_and_restore, test_selection_and_cache,
test_no_extra_detection. Test actual cache bounds, configuration/version/WAV
invalidation and the native selected-chirp view. Both suites must run without skips.
The pinned source is at ../upstream (a read-only sibling) in the controller
snapshot. Use the existing CI dependency setup in target GitHub Actions.

Controller acceptance interface (fixed and independently exercised):
* bat_analyser.tracker_evidence.capture_evidence(*tracker_args, **tracker_kwargs)
  returns ((evidence[freq,time], absolute_time_seconds, frequencies_hz, fft, hop),
  unchanged_tracker_return). Evidence is the actual V4 DP matrix, with no
  quantization/interpolation. The numerical suite additionally exports
  tracker_inputs(samples, sample_rate, absolute_start) -> (args, kwargs), forwarding
  the supplied samples without copying, and DP_OPERAND = (1-based source line,
  matrix local, time local, frequency local, FFT local, hop local,
  time_is_relative bool, time_is_first_axis bool).
  The line must actually index the final unitless matrix in the pinned V4 DP,
  after all weighting. The controller drives two independent chirp inputs at
  each duration (9 ms/48 ms, 192 kHz, starts 37 ms and 111 ms) and captures upstream locals
  itself. Do not substitute another call, alternate path, expected arrays, or mocks.
* The UI suite additionally exports a context manager mount_window(candidates)
  yielding (app, actual native window, select, artist, state, detections).
  Candidates are (samples, rate, absolute_start). select(index_or_None) selects
  via the native path, with None representing unavailable evidence. artist()
  returns the actual rendered Matplotlib or pyqtgraph image item attached to
  the window's canvas/view (ensure data orientation is frequency by time).
  state() returns a comparable
  immutable snapshot of zoom, center, selection, annotations and trajectories.
  detections() returns the count of detection entry-point calls. Setup may
  supply synthetic data, and instrument detection without preempting the
  selected-chirp or toggle handlers. The actual QCheckBox objectName is
  ft_d01_tracker_evidence and its QLabel status is ft_d01_tracker_evidence_status.
  The controller discovers and clicks the real widget and reads rendered pixels.
  Fixture code only supplies wiring. Independent review must verify the exact DP
  operand coordinates and real UI wiring against the pinned source and full diff."""
