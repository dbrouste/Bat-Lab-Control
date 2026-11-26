"""Synthetic-only unittest suite; writes use memory or temporary directories."""
from __future__ import annotations

import contextlib
import copy
import csv
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from scripts import p44d_residual_error_triage as s


class ScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()
        cls.report = s.build_report(cls.rows)
        cls.by_key = {(r["scenario"], r["seed"], r["window_samples"]): r for r in cls.rows}

    def row(self, name, window=512, seed=s.SEEDS[0]):
        return self.by_key[name, seed, window]

    def config(self, name, seed=s.SEEDS[0]):
        return dict(case_id=f"{name}_s{seed}", scenario=name, seed=seed)

    def test_grid_and_times(self):
        self.assertEqual(s.SEEDS, (44041, 44042, 44043))
        self.assertEqual(len(self.rows), 72)
        self.assertEqual(set(self.by_key), set(itertools.product(s.SCENARIOS, s.SEEDS, s.WINDOWS)))
        axes = {tuple(t["time_ms"] for t in r["trace"]) for r in self.rows}
        self.assertEqual(len(axes), 1)
        self.assertEqual(len(next(iter(axes))), 40)
        self.assertTrue(all(s.EVALUATION_MS[0] <= t <= s.EVALUATION_MS[1]
                            for t in next(iter(axes))))
        invalid = [dict(self.config("control"), seed=1), dict(self.config("control"), case_id="fake"),
                   dict(self.config("control"), project="forbidden"),
                   dict(self.config("control"), seed=float(s.SEEDS[0])), {}]
        for config in invalid:
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "fixed synthetic"):
                s.synthesize(config)

    def test_factory_and_paired_noise(self):
        control = s.synthesize(self.config("control"))
        t = np.arange(13824) * 1000 / 192000
        x = t - 32
        edge = np.clip(np.minimum(t - 8, 56 - t) / 1.5, 0, 1)
        expected = .65 * (1 - np.cos(np.pi*edge))/2 * np.sin(2*np.pi*(24*x - .14*x*x/2))
        np.testing.assert_allclose(control["clean"], expected, rtol=0, atol=2e-16)
        draws = np.random.Generator(np.random.PCG64(44041)).standard_normal(13824)
        np.testing.assert_array_equal(control["noise"], .015 * draws)
        np.testing.assert_array_equal(control["signal"], control["clean"] + control["noise"])
        noisy = s.synthesize(self.config("noise"))
        np.testing.assert_array_equal(noisy["noise"], .7 * draws)
        np.testing.assert_array_equal(noisy["clean"], control["clean"])
        overlap = s.synthesize(self.config("unresolved_overlap"))
        np.testing.assert_array_equal(overlap["clean"], 2 * control["clean"])
        echo = s.synthesize(self.config("echo"))
        delay = 1536
        np.testing.assert_allclose(echo["components"][1][delay:],
                                   .9 * control["clean"][:-delay], atol=3e-12, rtol=0)
        self.assertTrue(np.all(echo["components"][1][:delay] == 0))
        for name in ("silence", "noise_only"):
            scene = s.synthesize(self.config(name))
            self.assertFalse(scene["specs"])
            self.assertTrue(np.all(scene["clean"] == 0))
        self.assertTrue(np.all(s.synthesize(self.config("silence"))["signal"] == 0))

    def test_independent_stft(self):
        y = s.synthesize(self.config("control"))["signal"]
        for window in s.WINDOWS:
            times, freqs, power = s.spectrogram(y, window)
            index = 7
            start = round(times[index] / 1000 * s.SR - (window-1)/2)
            hann = .5 - .5*np.cos(2*np.pi*np.arange(window)/(window-1))
            expected = np.abs(np.fft.rfft(y[start:start+window]*hann))**2/hann.sum()**2
            full_freqs = np.arange(window//2+1)*s.SR/window/1000
            band = (full_freqs >= 10) & (full_freqs <= 68)
            np.testing.assert_array_equal(freqs, full_freqs[band])
            np.testing.assert_allclose(power[index], expected[band], rtol=2e-12, atol=1e-17)
        for signal, window in ((y, 100), (y[:-1], 512), (np.full(len(y), np.nan), 512)):
            with self.assertRaises(ValueError):
                s.spectrogram(signal, window)

    def test_hand_spectral_trace(self):
        f = np.arange(10., 69.)
        power = np.ones((6, len(f)))
        power[0, 24-10] = 100
        power[0, 48-10] = 200
        power[1, 22-10] = power[1, 26-10] = 100
        power[2] = 0
        power[3] = 1
        power[4, 24-10] = 4
        trace = s.spectral_trace(np.arange(6.), f, power, [24., 24., 24., 24., 24., 67.])
        self.assertEqual(trace[0]["residual_khz"], 0)
        self.assertEqual(trace[0]["peak_contrast_db"], 20)
        self.assertAlmostEqual(trace[0]["harmonic_ratio_db"], 10*np.log10(2))
        self.assertEqual(trace[1]["peak_khz"], 22)
        self.assertEqual(trace[1]["residual_khz"], -2)
        self.assertEqual(trace[1]["pair_separation_khz"], 4)
        self.assertEqual([t["unknown_reason"] for t in trace[2:]],
                         ["nonpositive_spectral_reference", "no_local_peak", "weak_peak", "incomplete_search_band"])
        self.assertAlmostEqual(trace[4]["peak_contrast_db"], 10*np.log10(4))
        for item in trace[2:]:
            self.assertIsNone(item["peak_khz"])
            self.assertIsNone(item["residual_khz"])
        for times, freqs, powers, cand in (([], f, power[:0], []),
                ([1., 0.], f, power[:2], [24., 24.]), ([0.], f[::-1], power[:1], [24.]),
                ([0.], f, -power[:1], [24.]), ([0.], f, power[:1], [np.nan])):
            with self.assertRaises(ValueError):
                s.spectral_trace(times, freqs, powers, cand)

    def test_hand_summary(self):
        times = [13., 17., 28., 30., 34., 36., 47., 51.]
        trace = [dict(time_ms=t, residual_khz=r, pair_separation_khz=6. if abs(t-32)>9 else 1.,
                      peak_contrast_db=20., harmonic_ratio_db=-3., unknown_reason=None)
                 for t, r in zip(times, [-2., 0., 0., 0., 0., 0., 2., 4.])]
        result = s.summarize_trace(trace)
        self.assertEqual(result["convergence_khz"], 5)
        self.assertEqual(result["crossing_evidence"], 1)
        self.assertEqual(result["start_residual_khz"], -1)
        self.assertEqual(result["end_residual_khz"], 3)
        self.assertEqual(result["median_abs_residual_khz"], 0)
        self.assertAlmostEqual(result["p90_abs_residual_khz"], 2.6)
        trace[0].update(unknown_reason="weak_peak", residual_khz=None)
        result = s.summarize_trace(trace)
        self.assertEqual(result["coverage"], 7/8)
        self.assertEqual(result["frame_unknown_reasons"], {"weak_peak": 1})
        self.assertEqual(result["start_residual_khz"], 0)
        self.assertIsNone(result["convergence_khz"])

    def test_mechanisms_and_offsets(self):
        for seed, window in itertools.product(s.SEEDS, s.WINDOWS):
            baseline = self.row("control", window, seed)
            self.assertLess(baseline["priority_points"], 1)
            self.assertLess(baseline["p90_abs_residual_khz"], .2)
            crossing = self.row("crossing", window, seed)
            self.assertGreater(crossing["crossing_evidence"], .5)
            self.assertGreater(crossing["contributions"]["crossing"], 10)
            echo = self.row("echo", window, seed)
            self.assertEqual(echo["echo_lag_ms"], 8)
            self.assertGreater(echo["echo_abs_correlation"], .49)
            self.assertLess(baseline["echo_abs_correlation"], .05)
            harmonic = self.row("harmonic_dominance", window, seed)
            self.assertEqual(harmonic["harmonic_dominance_fraction"], 1)
            self.assertGreater(harmonic["harmonic_ratio_median_db"], 0)
            noisy = self.row("noise", window, seed)
            self.assertLess(noisy["median_peak_contrast_db"], baseline["median_peak_contrast_db"] - 20)
            self.assertGreater(noisy["contributions"]["noise"], 3)
            self.assertGreater(noisy["priority_points"], baseline["priority_points"])
            for boundary, direction in itertools.product(("start", "end"), ("high", "low")):
                row = self.row(f"frequency_{boundary}_{direction}", window, seed)
                sign = -1 if direction == "high" else 1
                self.assertGreater(sign * row[f"{boundary}_residual_khz"], 1.3)
                other = "end" if boundary == "start" else "start"
                self.assertLess(abs(row[f"{other}_residual_khz"]), .1)
                self.assertEqual(row["signal_sha256"], baseline["signal_sha256"])
                for item in row["trace"]:
                    expected = float(s.frequency(item["time_ms"])) - item["candidate_khz"]
                    self.assertLess(abs(item["residual_khz"] - expected), .2)

    def test_unknowns_and_design_audit(self):
        self.assertEqual(self.report["counts"], dict(total=72, ranked=54, unresolvable_unknown=18))
        for row in self.rows:
            unknown = row["scenario"] in ("silence", "noise_only", "unresolved_overlap")
            self.assertEqual(row["category"] == "unresolvable_unknown", unknown)
            if unknown:
                for key in ("priority_points", "priority_rank", "sort_key", "contributions"):
                    self.assertIsNone(row[key])
                self.assertTrue(row["unknown_reasons"])
            if row["scenario"] == "unresolved_overlap":
                self.assertEqual(row["coverage"], 1)
                self.assertEqual(row["unknown_reasons"], ["exact_source_identity_nonidentifiability"])
                # Removing the design audit permits signal-only scoring.
                self.assertIsNotNone(s.prioritize(row)["priority_points"])
            if row["scenario"] in ("silence", "noise_only"):
                self.assertEqual(row["coverage"], 0)
                self.assertIsNone(row["median_abs_residual_khz"])
                self.assertEqual(sum(row["frame_unknown_reasons"].values()), row["frames"])

    def test_independent_echo(self):
        y = s.synthesize(self.config("echo"))["signal"]
        curve = s.echo_correlation(y)
        shift = round(8 * s.SR / 1000)
        a, b = y[shift:], y[:-shift]
        a, b = a-a.mean(), b-b.mean()
        expected = abs(sum(a*b)) / np.sqrt(sum(a*a)*sum(b*b))
        self.assertAlmostEqual(curve["echo_abs_correlation"], expected, places=12)
        self.assertEqual(len(curve["echo_curve"]), 21)
        silent = s.echo_correlation(np.zeros(len(y)))
        self.assertIsNone(silent["echo_abs_correlation"])
        self.assertIsNone(silent["echo_lag_ms"])
        with self.assertRaises(ValueError):
            s.echo_correlation([1., 2.])

    def test_score_and_abstention(self):
        metrics = copy.deepcopy(self.row("control"))
        metrics.update(start_residual_khz=1.5, end_residual_khz=0., crossing_evidence=.5,
                       echo_abs_correlation=.325, harmonic_dominance_fraction=.5,
                       median_peak_contrast_db=18.)
        result = s.prioritize(metrics)
        self.assertEqual(result["contributions"], dict(endpoint=17.5, crossing=10., echo=7.5, harmonic=10., noise=5.))
        self.assertEqual(result["priority_points"], 50)
        metrics.update(start_residual_khz=0., crossing_evidence=0., echo_abs_correlation=0.,
                       harmonic_dominance_fraction=0., median_peak_contrast_db=6.)
        self.assertEqual(s.prioritize(metrics)["priority_points"], 10)
        self.assertEqual(s.prioritize(metrics)["category"], "review_priority")
        for key, value in (("coverage", .59), ("supported_frames", 11), ("start_supported_frames", 2),
                           ("echo_abs_correlation", None)):
            with self.subTest(key=key):
                candidate = {**metrics, key: value}
                self.assertIsNone(s.prioritize(candidate)["priority_points"])

    def test_ties_and_regressions(self):
        ranked = s.rank_rows(copy.deepcopy(self.rows[::-1]))
        self.assertEqual(s.compact(ranked), s.compact(self.rows))
        resolved = [r for r in self.rows if r["priority_rank"] is not None]
        self.assertEqual([r["priority_rank"] for r in resolved], list(range(1, 55)))
        self.assertEqual([r["sort_key"] for r in resolved], sorted(r["sort_key"] for r in resolved))
        tie_rows = [dict(case_id=name, window_samples=w, priority_points=10., category="review_priority")
                    for name, w in (("b", 512), ("a", 1024), ("a", 512))]
        self.assertEqual([(r["case_id"], r["window_samples"]) for r in s.rank_rows(tie_rows)],
                         [("a", 512), ("a", 1024), ("b", 512)])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            s.rank_rows([tie_rows[0], tie_rows[0]])
        self.assertEqual(self.rows[0]["case_id"], "crossing_s44043")
        self.assertAlmostEqual(self.row("control")["priority_points"], .180469, places=6)
        self.assertAlmostEqual(self.row("crossing", 1024)["priority_points"], 38.340365, places=6)
        self.assertAlmostEqual(self.row("frequency_end_high", 1024)["end_residual_khz"], -1.5825, places=10)
        self.assertGreater(self.row("crossing", 1024)["priority_points"] - self.row("crossing")["priority_points"], 20)

    def test_repeatability_and_spread(self):
        repeated = s.run_suite()
        self.assertEqual(s.compact(self.rows), s.compact(repeated))
        self.assertEqual(s.csv_text(self.rows), s.csv_text(repeated))
        self.assertEqual(self.report["result_sha256"], hashlib.sha256(s.compact(self.rows).encode()).hexdigest())
        for group in self.report["uncertainty"]["by_scenario_window"]:
            subset = [r for r in self.rows if (r["scenario"], r["window_samples"]) ==
                      (group["scenario"], group["window_samples"])]
            values = [r["priority_points"] for r in subset if r["priority_points"] is not None]
            self.assertEqual(group["seed_count"], 3)
            self.assertEqual(sum(group["category_counts"].values()), 3)
            self.assertEqual(group["resolved_seed_count"], len(values))
            if values:
                mean = sum(values)/len(values)
                self.assertAlmostEqual(group["priority_mean"], mean)
                self.assertAlmostEqual(group["priority_sample_sd"], np.sqrt(sum((v-mean)**2 for v in values)/2))
            else:
                self.assertIsNone(group["priority_min"])
                self.assertIsNone(group["priority_sample_sd"])
        self.assertEqual(len(self.report["uncertainty"]["paired_window_differences"]), 36)
        parsed = list(csv.DictReader(io.StringIO(s.csv_text(self.rows))))
        self.assertEqual(len(parsed), 72)
        self.assertEqual(parsed[0]["case_id"], self.rows[0]["case_id"])
        unknown = next(row for row in parsed if row["scenario"] == "silence")
        self.assertEqual(unknown["priority_points"], "")
        self.assertEqual(unknown["start_residual_khz"], "")
        self.assertIsNone(json.loads(unknown["contributions_json"]))
        self.assertEqual(json.loads(s.compact(self.report)), self.report)


class SourceAndCliTests(unittest.TestCase):
    root = Path(s.__file__).resolve().parents[1]

    def assert_report(self, written, stdout):
        self.assertEqual(set(written), {"summary.json", "summary.csv"})
        report = json.loads(written["summary.json"])
        self.assertEqual(report, self.expected)
        self.assertEqual(len(report["rows"]), 72)
        self.assertEqual(written["summary.csv"], s.csv_text(report["rows"]))
        self.assertEqual(len(list(csv.DictReader(io.StringIO(written["summary.csv"])))), 72)
        printed = json.loads(stdout)
        self.assertEqual(printed["status"], s.STATUS)
        self.assertFalse(printed["scientific_merge_authorized"])

    @classmethod
    def setUpClass(cls):
        cls.expected = s.build_report()

    def test_suite_performs_no_file_io(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("suite attempted file/data access")
        with contextlib.ExitStack() as stack:
            for target in ("builtins.open", "io.open", "pathlib.Path.open", "numpy.load", "numpy.fromfile"):
                stack.enter_context(patch(target, side_effect=forbidden))
            report = s.build_report()
        self.assertEqual(report["status"], "p44d_residual_error_triage_descriptive_only")
        self.assertTrue(report["synthetic_only"])
        for flag in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_labels_read",
                     "real_labels_created", "real_audio_opened"):
            self.assertIs(report[flag], False)

    def test_output_guards(self):
        root = self.root
        for path in (root, root/"scripts", root/"tests"/"p44d_report", root/".git"/"p44d_report",
                     root/"control"/"p44d_report", root/"absent_parent"/"report"):
            with self.subTest(path=str(path)), self.assertRaises(ValueError):
                s.validate_output(path)
        target = root/"p44d_virtual_report"
        for method in ("is_symlink", "is_junction"):
            with patch.object(Path, method, return_value=True, create=True):
                with self.assertRaisesRegex(ValueError, "links"):
                    s.validate_output(target)

    def test_external_output_cli(self):
        with tempfile.TemporaryDirectory(prefix="p44d_synthetic_") as temporary:
            parent = Path(temporary)
            self.assertNotIn(self.root, parent.parents)
            for index, entry in enumerate(([str(Path(s.__file__).resolve())],
                                          ["-m", "scripts.p44d_residual_error_triage"])):
                destination = parent / f"report_{index}"
                cwd = parent if index == 0 else self.root
                argument = str(destination) if index == 0 else os.path.relpath(destination, cwd)
                self.assertEqual(s.validate_output(destination), destination)
                result = subprocess.run([sys.executable, "-B", *entry, "--output", argument],
                                        cwd=cwd, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_report({p.name: p.read_text(encoding="utf-8")
                                    for p in destination.iterdir()}, result.stdout)
                with self.assertRaisesRegex(ValueError, "new directory"):
                    s.validate_output(destination)

    def test_main_cli_in_memory(self):
        destination = self.root/"p44d_virtual_report"
        written = {}

        @contextlib.contextmanager
        def open_capture(path, mode="r", *args, **kwargs):
            self.assertEqual(path.parent, destination)
            self.assertEqual(mode, "x")
            self.assertEqual(kwargs, dict(encoding="utf-8", newline=""))
            with io.StringIO() as stream:
                yield stream
                written[path.name] = stream.getvalue()

        output = io.StringIO()
        with patch.object(Path, "mkdir", autospec=True) as mkdir, patch.object(Path, "open", open_capture), \
                contextlib.redirect_stdout(output):
            self.assertEqual(s.main(["--output", str(destination)]), 0)
        mkdir.assert_called_once_with(destination, exist_ok=False)
        self.assert_report(written, output.getvalue())

    def test_cli_rejects_bad_arguments(self):
        for argv in ([], ["--project", "forbidden", "--output", "report"], ["--out", "report"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), \
                    patch.object(s, "build_report", side_effect=AssertionError("unexpected suite")):
                with self.assertRaises(SystemExit) as stopped:
                    s.main(argv)
                self.assertEqual(stopped.exception.code, 2)

    def test_combined_source_size_limit(self):
        paths = [Path(s.__file__), Path(__file__)]
        self.assertLessEqual(sum(path.stat().st_size for path in paths), 45000)


if __name__ == "__main__":
    unittest.main()
