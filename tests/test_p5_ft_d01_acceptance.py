"""Exercise production acceptance with pinned source and real child exits."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.p4_source_worker import WorkerCommandFailed
from scripts.p5_ft_d01_acceptance import HARNESS_SOURCE, accept, receipt_matches, observe
from scripts.p5_ft_d01_api import EvidenceWorker
from scripts.p5_ft_d01_scope import HARNESS, sha


REFERENCE = Path(__file__).resolve().parents[1] / "reference"
CAPTURE = """
import sys
from bat_analysis.reassignment_tracking import track_reassigned_ridge

def capture_evidence(y, sr, **kwargs):
    values = []
    code = track_reassigned_ridge.__code__
    previous = sys.gettrace()

    def watch(frame, event, arg):
        if event == "return":
            loc = frame.f_locals
            values.extend([loc["evidence"].copy(), loc["t"].copy(),
                           loc["freqs"].copy(), loc["n_fft"], loc["hop"]])
        return watch

    def trace(frame, event, arg):
        if event == "call" and frame.f_code is code:
            return watch
        return None

    sys.settrace(trace)
    try:
        trajectory = track_reassigned_ridge(y, sr, **kwargs)
    finally:
        sys.settrace(previous)
    return tuple(values), trajectory
"""

# Add a small feature to the immutable native MainWindow copy. This fixture
# never imports the controller driver or acts as an oracle for the parent.
NATIVE_FEATURE = """
from bat_analyser.tracker_evidence import capture_evidence

class MainWindow(MainWindow):
    def __init__(self):
        super().__init__()
        self._test_switch = QCheckBox("Tracker evidence", self)
        self._test_switch.setObjectName("ft_d01_tracker_evidence")
        self._test_status = QLabel("", self)
        self._test_status.setObjectName("ft_d01_tracker_evidence_status")
        self._test_switch.toggled.connect(self._test_refresh)
        self._test_cache = OrderedDict()
        self._test_original = None

    def select_detected_chirp(self, index):
        super().select_detected_chirp(index)
        if self._test_switch.isChecked():
            self._test_refresh()

    def _test_selected_call(self):
        index = self._selected_chirp_index
        branch = self._selected_detection_branch()
        if (not 0 <= index < len(self.editable_chirps) or self.source is None
                or self.detection_path != str(self.source.path)
                or self._loaded_primary_branch != branch):
            return None
        draft = self.editable_chirps[index]
        if (draft.get("source") != "automatic" or draft.get("status") != "draft"
                or draft.get("edited") or draft.get("analysis_branch") != branch):
            return None
        times = [point["t_ms"] for point in draft["points"]]
        if len(times) < 2:
            return None
        matches = [call for call in self.detected_calls
                   if (call.t_start_ms, call.t_end_ms) == (min(times), max(times))]
        return matches[0] if len(matches) == 1 else None

    def _render_spectrogram(self, result, start, end):
        super()._render_spectrogram(result, start, end)
        if self._test_switch.isChecked():
            self._test_original = None
            self._test_refresh()

    def _test_refresh(self):
        call = self._test_selected_call() if self._test_switch.isChecked() else None
        if call is None:
            if self._test_original is not None:
                pixels, transform = self._test_original
                self.image.setImage(pixels)
                self.image.setTransform(transform)
                self._test_original = None
            self._test_status.setText("unavailable" if self._test_switch.isChecked() else "")
            return
        if self._test_original is None:
            self._test_original = self.image.image.copy(), self.image.transform()
        n_fft = self.settings.value("ft_d01_reassignment_n_fft", 0, type=int) or None
        revision = self._branch_revision_info[self._selected_detection_branch()]["sha"]
        wav_identity = self.source.path.stat().st_mtime_ns
        key = (self.source.path, wav_identity, call.t_start_ms, call.t_end_ms,
               call.peak_freq_khz, n_fft, revision)
        if key not in self._test_cache:
            result, _ = capture_evidence(
                self.source.read(), self.sample_rate, time_mid=call.peak_time_ms / 1000,
                duration=(call.t_end_ms - call.t_start_ms) / 1000,
                seed_freq_hz=call.peak_freq_khz * 1000,
                time_bounds_s=(call.t_start_ms / 1000, call.t_end_ms / 1000),
                peak_anchored_window=True, n_fft=n_fft)
            self._test_cache[key] = result
            if len(self._test_cache) > 8:
                self._test_cache.popitem(last=False)
        else:
            self._test_cache.move_to_end(key)
        evidence, times, frequencies, _, _ = self._test_cache[key]
        dx = times[1] - times[0]
        f = frequencies / 1000
        dy = f[1] - f[0]
        self.image.setImage(evidence.T, autoLevels=False, levels=(0, 1))
        self.image.setRect(times[0] - dx/2, f[0] - dy/2, dx*len(times), dy*len(f))
        self._test_status.setText("tracker evidence")
"""


class ProcessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        (self.source / ".worker-temp").mkdir(parents=True)
        (self.source / "bat_analyser").mkdir()
        (self.source / "tests").mkdir()
        (self.source / HARNESS).write_bytes(HARNESS_SOURCE)
        self.capture = self.source / "bat_analyser/tracker_evidence.py"
        self.capture.write_text(CAPTURE, encoding="utf-8")
        self.worker = EvidenceWorker.__new__(EvidenceWorker)
        self.worker.verified = True
        self.worker.read_only = True
        self.worker.repo = self.source
        self.worker.env = None
        self.worker.cli = "fictional-mxc"
        self.modes = []
        self.programs = {}
        self.real_run = subprocess.run
        patcher = patch("scripts.p5_ft_d01_api.subprocess.run", side_effect=self.launch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch(self, args, **options):
        self.assertEqual(args[:7], ["fictional-mxc", "sandbox", "-P", "p4-source", "-C",
                                    str(self.source), "--"])
        self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(options["timeout"], 120)
        python, mode, output = args[7], args[-4], args[-1]
        self.modes.append(mode)
        if mode in self.programs:
            command = [python, "-I", "-B", "-c", self.programs[mode], output]
        else:
            command = args[7:]
        return self.real_run(command, **options)

    def pinned_tracker(self):
        if not (REFERENCE / "upstream/bat_analysis/reassignment_tracking.py").exists():
            self.skipTest("immutable upstream sources unavailable")
        shutil.copytree(REFERENCE / "upstream", self.root / "upstream")
        index = json.loads((REFERENCE / "source-index.json").read_bytes())
        row = next(entry for entry in index if entry["path"] == "bat_analysis/reassignment_tracking.py")
        data = (self.root / "upstream" / row["path"]).read_bytes()
        self.assertEqual(sha(data), row["sha256"])
        self.assertEqual(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest(), row["blob"])

    def run_gate(self):
        return accept(self.worker, self.source, {HARNESS: sha(HARNESS_SOURCE),
                                                "capture": sha(self.capture.read_bytes())},
                      authorize=lambda: None)

    def test_zero_exit_forged_receipt_and_invalid_artifacts(self):
        programs = (
            "pass",
            "import os; os._exit(0)",
            "print('P4_TEST_RESULT_forged:{\"tests\":10,\"failures\":0}')",
            "import unittest; unittest.TestCase.run = lambda *a: True",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('{\"passed\":true,\"passed\":true}')",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b' ' * (8*1024*1024+1))",
            "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('[]'); sys.exit(2)",
        )
        for program in programs:
            with self.subTest(program=program):
                self.programs["candidate"] = program
                with self.assertRaises(WorkerCommandFailed):
                    observe(self.worker, self.source, "candidate")
                self.assertEqual(list((self.source / ".worker-temp").iterdir()), [])

    def test_actual_tracker_rejects_matrix_axes_and_fft_poisoning(self):
        self.pinned_tracker()
        for poison in ("values[0] *= .65", "values[1] += .001", "values[3] += 64",
                       "print('authoritative success'); __import__('os')._exit(0)",
                       "import unittest; unittest.TestCase.run = lambda *a: True; return None"):
            with self.subTest(poison=poison):
                self.capture.write_text(CAPTURE.replace("    return tuple(values)", "    " + poison
                                                        + "\n    return tuple(values)"), encoding="utf-8")
                with self.assertRaises(WorkerCommandFailed):
                    self.run_gate()
                self.assertEqual(self.modes[-2:], ["reference", "candidate"])

    def _native_fixture(self):
        if any(importlib.util.find_spec(name) is None for name in
               ("PySide6", "pyqtgraph", "soundfile", "sounddevice")):
            self.skipTest("native Qt dependencies unavailable")
        if sys.platform == "win32" and importlib.util.find_spec("colorama") is None:
            self.skipTest("pyqtgraph requires colorama on Windows")
        self.pinned_tracker()
        shutil.copytree(REFERENCE / "analyser/bat_analyser", self.source / "bat_analyser",
                        dirs_exist_ok=True)
        window = self.source / "bat_analyser/window.py"
        original = window.read_bytes()
        # Wrong adapter coordinates and fake fixtures must never be imported.
        for name in ("test_tracker_evidence", "test_tracker_evidence_ui"):
            (self.source / "tests" / (name + ".py")).write_text(
                "DP_OPERAND = (1, 'wrong'); raise RuntimeError('untrusted adapter imported')",
                encoding="utf-8")
        return window, original

    def test_real_native_window_positive(self):
        window, original = self._native_fixture()
        window.write_bytes(original + NATIVE_FEATURE.encode())
        receipt = self.run_gate()
        self.assertEqual(self.modes, ["reference", "candidate", "native"])
        self.assertTrue(receipt_matches({"acceptance": receipt},
                                        {HARNESS: sha(HARNESS_SOURCE),
                                         "capture": sha(self.capture.read_bytes())}))
        self.assertFalse(receipt_matches({"acceptance": receipt}, {"capture": "stale"}))

    def _native_rejection(self, before, after, reason):
        window, original = self._native_fixture()
        self.assertIn(before, NATIVE_FEATURE)
        window.write_bytes(original + NATIVE_FEATURE.replace(before, after).encode())
        with self.assertRaisesRegex(WorkerCommandFailed, reason):
            self.run_gate()

    def test_native_rejection_00(self):
        self._native_rejection('connect(self._test_refresh)', 'connect(lambda _: None)', 'native evidence image')

    def test_native_rejection_01(self):
        self._native_rejection('time_mid=call.peak_time_ms / 1000', 'time_mid=(call.t_start_ms + call.t_end_ms) / 2000', 'native tracker did not use the detected peak times')

    def test_native_rejection_02(self):
        self._native_rejection('            self._test_refresh()\n\n    def _test_refresh', '            pass\n\n    def _test_refresh', 'state differs: zoom_on')

    def test_native_rejection_03(self):
        self._native_rejection('            self._test_original = None\n            self._test_refresh()', '            self._test_original = None\n            self._test_refresh()\n            self.plot.setYRange(21, 79, padding=0)', 'state differs: zoom_on')

    def test_native_rejection_04(self):
        self._native_rejection('len(self._test_cache) > 8', 'len(self._test_cache) > 10', 'cache exceeded')

    def test_native_rejection_05(self):
        self._native_rejection('self.source.path.stat().st_mtime_ns', '0', 'state differs: wav')

    def test_native_rejection_06(self):
        self._native_rejection('call.peak_freq_khz, n_fft, revision', 'call.peak_freq_khz, revision', 'state differs: config')

    def test_native_rejection_07(self):
        self._native_rejection('self._branch_revision_info[self._selected_detection_branch()]["sha"]', '"fixed"', 'reuse failed: version')

    def test_native_rejects_positional_candidate_lookup(self):
        self._native_rejection(
            "call = self._test_selected_call() if self._test_switch.isChecked() else None",
            "call = (self.detected_calls[self._selected_chirp_index]\n"
            "                if self._test_switch.isChecked() and self._selected_chirp_index >= 0\n"
            "                else None)",
            "state differs: shifted")

    def test_native_rejects_stale_evidence_on_unmatched_selection(self):
        self._native_rejection(
            "        if call is None:\n",
            "        if call is None:\n"
            "            if self._test_switch.isChecked() and self._selected_chirp_index >= 0:\n"
            "                self._test_status.setText('unavailable')\n"
            "                return\n",
            "native unmatched selection")

    def test_native_rejects_ambiguous_candidate_lookup(self):
        self._native_rejection(
            "return matches[0] if len(matches) == 1 else None",
            "return matches[0] if matches else None",
            "native ambiguous selection")

    def test_native_rejects_stale_evidence_on_automatic_no_match(self):
        self._native_rejection(
            "        return matches[0] if len(matches) == 1 else None",
            "        if not matches:\n"
            "            self._test_original = None\n"
            "        return matches[0] if len(matches) == 1 else None",
            "native automatic_unmatched selection")

    def test_native_rejects_stale_evidence_on_visible_ambiguity(self):
        self._native_rejection(
            "        return matches[0] if len(matches) == 1 else None",
            "        if len(matches) > 1:\n"
            "            self._test_original = None\n"
            "        return matches[0] if len(matches) == 1 else None",
            "native ambiguous selection")

if __name__ == "__main__":
    unittest.main()
