"""Synthetic calculations and virtual external-project security regressions.

Run: python -B -m unittest tests.test_p43p_synthetic_robustness
The existing in-memory fixture rejects ALL acoustic/annotation content reads.
No real calibration project, temporary external files, or detector is used.
"""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts import p43p_synthetic_robustness as s
from tests.test_p43l_synthetic_decoys import MemoryProject


class SyntheticScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()
        cls.configs = {c["case_id"]: c for c in s.configurations()}
        cls.groups = s.descriptive_groups(cls.rows)

    def row(self, sweep, value, seed=s.SEEDS[0]):
        return next(r for r in self.rows
            if (r["sweep"], r["value"], r["seed"]) == (sweep, value, seed))

    def test_predeclared_one_factor_grid_and_common_times(self):
        self.assertEqual(len(self.rows), 120)
        self.assertEqual(len(self.configs), 120)
        self.assertEqual(len(self.groups), 24)
        self.assertEqual(s.SEEDS, tuple(range(20261125, 20261130)))
        grids = set()
        for sweep, levels in s.SWEEPS.items():
            subset = [r for r in self.rows if r["sweep"] == sweep]
            self.assertEqual({(r["value"], r["seed"]) for r in subset},
                set(itertools.product(levels, s.SEEDS)))
            for row in subset:
                expected = {**s.BASE, sweep: row["value"]}
                self.assertEqual({k: row[k] for k in s.BASE}, expected)
                trace = json.loads(row["trace_json"])
                grids.add(tuple(t["time_ms"] for t in trace))
                self.assertTrue(all(s.EVALUATION_MS[0] <= t["time_ms"] <= s.EVALUATION_MS[1]
                    for t in trace))
        self.assertEqual(len(grids), 1)
        self.assertEqual(len(next(iter(grids))), 51)
        for seed in s.SEEDS:
            baselines = [self.row(sweep, s.BASE[sweep], seed) for sweep in s.SWEEPS]
            for key in ("signal_sha256", "stft_power_sha256", "trace_json"):
                self.assertEqual(len({r[key] for r in baselines}), 1)
        invalid = dict(next(s.configurations()), seed=999)
        with self.assertRaisesRegex(ValueError, "predeclared"):
            s.synthesize(invalid)
        invalid = dict(next(s.configurations()))
        invalid["parameters"] = {**invalid["parameters"], "amplitude": 99}
        with self.assertRaisesRegex(ValueError, "predeclared"):
            s.synthesize(invalid)

    def test_independent_generator_phase_envelope_and_paired_noise(self):
        config = self.configs[self.row("slope_khz_ms", -2.0)["case_id"]]
        scene = s.synthesize(config)
        p = config["parameters"]
        t = np.arange(15360)/384000*1000
        x = t-14
        edge = np.clip(np.minimum(t-4, 24-t), 0, 1)
        expected = p["amplitude"]*(0.5-0.5*np.cos(np.pi*edge))*np.sin(
            2*np.pi*(60*x+p["slope_khz_ms"]*x*x/2))
        np.testing.assert_allclose(scene["call"], expected, rtol=0, atol=0)
        np.testing.assert_array_equal(scene["signal"], scene["call"]+scene["noise"])
        draws = np.random.Generator(np.random.PCG64(config["seed"])).normal(0, 1, 15360)
        np.testing.assert_array_equal(scene["noise"], draws*np.sqrt(p["noise_power"]))
        for power in s.SWEEPS["noise_power"]:
            config = self.configs[self.row("noise_power", power)["case_id"]]
            np.testing.assert_array_equal(s.synthesize(config)["noise"], draws*np.sqrt(power))
        config = self.configs[self.row("amplitude", 0.)["case_id"]]
        noise_only = s.synthesize(config)
        self.assertTrue(np.all(noise_only["call"] == 0))
        np.testing.assert_array_equal(noise_only["signal"], noise_only["noise"])
        # Zero amplitude does not force an absence/negative label for observed noise peaks.
        row = self.row("amplitude", 0.)
        self.assertGreater(row["observed_frames"], 0)
        self.assertIsNotNone(row["median_contrast_db"])

    def test_independent_stft_direct_single_frame_and_shared_centers(self):
        y = s.synthesize(next(s.configurations()))["signal"]
        for n in s.SWEEPS["window_samples"]:
            times, freqs, power = s.spectrogram(y, n)
            # Derive exact starting index from reported symmetric-window centre.
            start = round(times[7]/1000*s.SR-(n-1)/2)
            window = np.hanning(n)
            independent = np.abs(np.fft.rfft(y[start:start+n]*window))**2/window.sum()**2
            full_freqs = np.fft.rfftfreq(n, 1/384000)/1000
            band = (full_freqs >= 20) & (full_freqs <= 150)
            np.testing.assert_array_equal(freqs, full_freqs[band])
            np.testing.assert_array_equal(power[7], independent[band])
            self.assertEqual(times[7], (start+(n-1)/2)/384000*1000)
        for y_bad, n in (([0.], 1024), (y, 333), (np.full(len(y), np.nan), 512)):
            with self.assertRaises(ValueError):
                s.spectrogram(y_bad, n)

    def test_hand_calculated_local_support_ties_and_unknowns(self):
        f = np.arange(20., 41.)
        p = np.ones((5, len(f)))
        p[0, 10] = 100
        p[1, 9] = p[1, 11] = 10  # equal peaks: lower frequency wins
        p[2] = 0                # no positive reference, not -infinity dB
        p[3] = 1                # flat spectrum: no local peak
        p[4, 10] = 0.5          # create a peak weaker than the flanking background
        p[4, 8:13] = [0.1, 0.2, 0.5, 0.2, 0.1]
        trace = s.local_support(np.arange(5.), f, p, np.full(5, 30.))
        self.assertEqual(trace[0]["peak_khz"], 30)
        self.assertEqual(trace[0]["contrast_db"], 20)
        self.assertEqual(trace[0]["residual_khz"], 0)
        self.assertEqual(trace[1]["peak_khz"], 29)
        self.assertEqual(trace[1]["contrast_db"], 10)
        self.assertEqual(trace[1]["residual_khz"], -1)
        self.assertEqual(trace[2]["unknown_reason"], "nonpositive_reference")
        self.assertEqual(trace[3]["unknown_reason"], "no_local_peak")
        self.assertAlmostEqual(trace[4]["contrast_db"], 10*np.log10(0.5))
        result = s.measure(trace)
        self.assertEqual((result["frames"], result["observed_frames"], result["unknown_frames"]), (5, 3, 2))
        self.assertEqual(result["observed_fraction"], 3/5)
        self.assertEqual(result["median_contrast_db"], 10)
        self.assertEqual(result["median_abs_residual_khz"], 0)
        self.assertAlmostEqual(result["p95_abs_residual_khz"], 0.9)
        for t in trace[2:4]:
            self.assertIsNone(t["contrast_db"])
            self.assertIsNone(t["peak_bin"])
            self.assertIsNone(t["residual_khz"])
        censored = s.local_support([0.], f, p[:1], [25.])
        self.assertEqual(censored[0]["unknown_reason"], "incomplete_flanks")
        unknown = s.measure(censored)
        self.assertEqual(unknown["observed_fraction"], 0)
        for metric in s.METRICS[1:]:
            self.assertIsNone(unknown[metric])
        for times, freqs, powers, candidate in (([], f, p[:0], []),
                ([1., 0.], f, p[:2], [30., 30.]), ([0.], f, -p[:1], [30.]),
                ([0.], f, p[:1], [np.nan]), ([0.], f[::-1], p[:1], [30.])):
            with self.assertRaises(ValueError):
                s.local_support(times, freqs, powers, candidate)

    def test_silence_all_windows_is_unknown_never_negative(self):
        for n in s.SWEEPS["window_samples"]:
            times, freqs, power = s.spectrogram(np.zeros(15360), n)
            trace = s.local_support(times, freqs, power, np.full(len(times), 60.))
            metrics = s.measure(trace)
            self.assertEqual(metrics["unknown_frames"], len(times))
            self.assertEqual(metrics["observed_frames"], 0)
            self.assertEqual(metrics["observed_fraction"], 0)
            self.assertTrue(all(t["contrast_db"] is None for t in trace))
            self.assertIsNone(metrics["median_contrast_db"])

    def test_repeatability_hashes_and_independent_trace_accounting(self):
        self.assertEqual(s.csv_text(self.rows), s.csv_text(s.run_suite()))
        for row in self.rows:
            config = self.configs[row["case_id"]]
            self.assertEqual(row["config_sha256"], hashlib.sha256(s.compact(config).encode()).hexdigest())
            trace = json.loads(row["trace_json"])
            observed = [t for t in trace if t["unknown_reason"] is None]
            self.assertEqual(row["observed_frames"], len(observed))
            self.assertEqual(row["frames"], len(trace))
            self.assertEqual(row["unknown_frames"], len(trace)-len(observed))
            self.assertEqual(row["observed_fraction"], len(observed)/len(trace))
            counts = json.loads(row["unknown_reasons_json"])
            self.assertEqual(sum(counts.values()), row["unknown_frames"])
            for item in observed:
                self.assertEqual(item["residual_khz"], item["peak_khz"]-item["candidate_khz"])
                self.assertLessEqual(abs(item["residual_khz"]), s.SEARCH_KHZ)
                self.assertGreater(item["flank_power"], 0)
            for key in ("contrast_db", "residual_khz"):
                target = "median_"+key
                self.assertAlmostEqual(row[target], np.median([t[key] for t in observed]))
        row = self.rows[0]
        scene = s.synthesize(self.configs[row["case_id"]])
        for key in ("signal", "call", "noise"):
            self.assertEqual(row[key+"_sha256"], hashlib.sha256(
                np.asarray(scene[key], dtype="<f8").tobytes()).hexdigest())
        times, freqs, power = s.spectrogram(scene["signal"], row["window_samples"])
        self.assertEqual(row["stft_power_sha256"], s.array_digest(power))
        trace = json.loads(row["trace_json"])
        # Independently reconstruct the maximum and reference for one real frame.
        item, column = trace[0], power[0]
        candidate = item["candidate_khz"]
        peaks = [i for i in range(1, len(freqs)-1) if abs(freqs[i]-candidate) <= 1.5
            and column[i] > column[i-1] and column[i] >= column[i+1]]
        k = min(peaks, key=lambda i: (-column[i], i))
        reference = np.median([v for f, v in zip(freqs, column) if 3 <= abs(f-candidate) <= 8])
        self.assertEqual(item["peak_bin"], k)
        self.assertAlmostEqual(item["contrast_db"], 10*np.log10(column[k]/reference))

    def test_measured_changes_and_reported_instability(self):
        clean = self.row("noise_power", 0.)
        noisy = self.row("noise_power", 1.)
        self.assertGreater(clean["median_contrast_db"], noisy["median_contrast_db"]+20)
        self.assertGreater(self.row("amplitude", 1.2)["median_contrast_db"],
            self.row("amplitude", 0.03)["median_contrast_db"]+20)
        zero = self.row("candidate_offset_khz", 0.)
        off = self.row("candidate_offset_khz", 4.)
        self.assertGreater(zero["median_contrast_db"], off["median_contrast_db"]+20)
        self.assertGreater(self.row("slope_khz_ms", 0.)["median_contrast_db"],
            self.row("slope_khz_ms", -2.)["median_contrast_db"])
        self.assertNotEqual(self.row("window_samples", 256)["median_contrast_db"],
            self.row("window_samples", 2048)["median_contrast_db"])
        self.assertTrue(any(g["evidence_unstable"] for g in self.groups))
        self.assertTrue(any(g["evidence_incomplete"] for g in self.groups))
        noise_only = next(g for g in self.groups if (g["sweep"], g["value"]) == ("amplitude", 0.))
        self.assertEqual(noise_only["evidence_state"], "unstable")
        self.assertGreater(noise_only["peak_bin_disagreement_frames"], 0)

    def test_independent_group_variance_paired_effects_and_disagreements(self):
        for g in self.groups:
            subset = [r for r in self.rows if (r["sweep"], r["value"]) == (g["sweep"], g["value"])]
            for metric in s.METRICS:
                defined = [r[metric] for r in subset if r[metric] is not None]
                stat = g["metrics"][metric]
                self.assertEqual(stat["defined_seeds"], len(defined))
                self.assertAlmostEqual(stat["sample_variance"], np.var(defined, ddof=1))
                self.assertAlmostEqual(stat["sample_sd"], np.std(defined, ddof=1))
                self.assertEqual((stat["minimum"], stat["maximum"]), (min(defined), max(defined)))
                changes = [r[metric]-self.row(g["sweep"], s.BASE[g["sweep"]], r["seed"])[metric]
                    for r in subset]
                paired = g["paired_minus_baseline"][metric]
                self.assertAlmostEqual(paired["mean"], sum(changes)/len(changes))
                self.assertAlmostEqual(paired["sample_variance"], np.var(changes, ddof=1))
            traces = [json.loads(r["trace_json"]) for r in subset]
            missing = peaks = 0
            for frame in zip(*traces):
                states = {t["unknown_reason"] is None for t in frame}
                missing += int(len(states) == 2)
                bins = {t["peak_bin"] for t in frame if t["unknown_reason"] is None}
                peaks += int(len(bins) > 1)
            self.assertEqual(g["unknown_pattern_disagreement_frames"], missing)
            self.assertEqual(g["peak_bin_disagreement_frames"], peaks)
            d = g["paired_minus_baseline"]["median_contrast_db"]
            reversal = d["minimum"] < 0 < d["maximum"]
            self.assertEqual(g["evidence_unstable"], bool(missing or peaks or reversal))
        self.assertEqual(s.describe([None, None])["sample_variance"], None)
        self.assertEqual(s.describe([None, 2])["unknown_seeds"], 1)
        self.assertEqual(s.describe([None, 2])["sample_variance"], None)
        self.assertEqual(s.describe([1, None, 3])["sample_variance"], 2)
        with self.assertRaises(ValueError):
            s.descriptive_groups(self.rows[:-1])

    def test_all_unknown_group_and_partial_paired_comparisons(self):
        rows = [dict(r) for r in self.rows]
        for r in rows:
            if r["sweep"] == "noise_power" and r["value"] == 1.:
                trace = json.loads(r["trace_json"])
                for t in trace:
                    t.update(unknown_reason="no_local_peak", peak_bin=None, peak_khz=None,
                        residual_khz=None, contrast_db=None, flank_power=None)
                r.update(s.measure(trace), trace_json=s.compact(trace))
        group = next(g for g in s.descriptive_groups(rows)
            if (g["sweep"], g["value"]) == ("noise_power", 1.))
        self.assertEqual(group["evidence_state"], "unavailable")
        self.assertFalse(group["evidence_unstable"])
        self.assertTrue(group["evidence_incomplete"])
        self.assertEqual(group["metrics"]["median_contrast_db"]["unknown_seeds"], 5)
        self.assertIsNone(group["paired_minus_baseline"]["median_contrast_db"]["mean"])


class FrozenCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()

    @staticmethod
    def args(fs):
        return ["--project", str(fs.root), "--output", str(fs.output)]

    def refused(self, fs, message, explicit=True):
        before, dirs = dict(fs.files), set(fs.dirs)
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix)), \
                patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, message):
                s.main(self.args(fs) if explicit else self.args(fs)[2:])
        self.assertEqual(fs.files, before)
        self.assertEqual(fs.dirs, dirs)
        self.assertEqual(fs.writes, [])

    def test_external_cli_real_validation_helpers_and_no_acoustic_reads(self):
        fs = MemoryProject()
        before = dict(fs.files)
        with fs, patch("builtins.print"), patch.object(s.core, "validate_report_input",
                wraps=s.core.validate_report_input) as helper:
            s.main(self.args(fs))
            helper.assert_called_once_with(fs.root)
        summary = json.loads(fs.files[fs.output/"summary.json"])
        data = fs.files[fs.output/"synthetic_robustness.csv"]
        rows = list(csv.DictReader(io.StringIO(data.decode())))
        self.assertEqual(summary["status"], "p43p_synthetic_robustness_descriptive_only")
        self.assertEqual((summary["synthetic_cases"], summary["result_rows"], len(rows)), (120, 120, 120))
        self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(data).hexdigest())
        for flag in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
                "original_annotations_opened", "review_modified", "production_detector_imported_or_executed"):
            self.assertIs(summary[flag], False)
        p = summary["provenance"]
        self.assertEqual((p["review_cases"], p["source_calibration_wavs"], p["human_start_flags"]), (20, 5, 12))
        self.assertEqual(set(p["case_ids"]), s.core.REVIEW_CASES)
        for rel, fingerprint in p["validated_metadata_sha256"].items():
            self.assertEqual(fingerprint, fs.digest(rel))
        self.assertFalse(p["acoustic_content_hashes_verified"])
        self.assertFalse(p["calibration_used_for_synthesis_or_tuning"])
        self.assertEqual(summary["descriptive_groups"], s.descriptive_groups(self.rows))
        self.assertEqual(summary["unstable_configurations"], [
            dict(sweep=g["sweep"], value=g["value"], reasons=g["instability_reasons"])
            for g in s.descriptive_groups(self.rows) if g["evidence_unstable"]])
        self.assertFalse(summary["method"]["production_threshold_selected"])
        self.assertFalse(summary["uncertainty"]["independent_trials"])
        self.assertIn("no confidence intervals", summary["uncertainty"]["type"])
        self.assertEqual(set(fs.files)-set(before), {fs.output/"summary.json", fs.output/"synthetic_robustness.csv"})
        self.assertTrue(all(fs.files[path] == data for path, data in before.items()))
        self.assertEqual(len(fs.writes), 2)
        self.assertTrue(all(path in {fs.root/rel for rel in s.core.IMMUTABLE_FILES
            | {"review_manifest.json", "human_decisions.csv"}} for path in fs.reads))

    def test_module_execution_with_virtual_external_project(self):
        for explicit in (True, False):
            self.check_module_execution(explicit)

    def check_module_execution(self, explicit):
        fs = MemoryProject()
        args = self.args(fs) if explicit else self.args(fs)[2:]
        # Explicit project must work without a laboratory venv.
        prefix = s.SOURCE_ROOT if explicit else fs.prefix
        with fs, patch.object(sys, "prefix", str(prefix)), \
                patch.object(sys, "argv", ["p43p", *args]), \
                patch("builtins.print"), patch.dict(sys.modules):
            sys.modules.pop("scripts.p43p_synthetic_robustness", None)
            runpy.run_module("scripts.p43p_synthetic_robustness", run_name="__main__")
        self.assertIn(fs.output/"summary.json", fs.files)
        self.assertFalse(fs.root.is_relative_to(s.SOURCE_ROOT))

    def test_default_project_fails_closed(self):
        fs = MemoryProject()
        fs.dirs.remove(fs.root)
        self.refused(fs, "only the frozen", explicit=False)
        fs = MemoryProject()
        fs.files[fs.root/"review_cases.json"] += b" "
        self.refused(fs, "metadata hash changed", explicit=False)
        with patch.object(sys, "prefix", str(s.SOURCE_ROOT)):
            with self.assertRaisesRegex(ValueError, "supply --project"):
                s.main(["--output", str(fs.output)])

    def test_frozen_hashes_allowlist_and_duplicate_json(self):
        for rel in sorted(s.core.IMMUTABLE_FILES):
            fs = MemoryProject()
            fs.files[fs.root/rel] += b" "
            self.refused(fs, "hash changed")
        for extra in ("../escape.json", "P3/sealed.wav", "arbitrary.json", "C:/sealed.json"):
            fs = MemoryProject()
            fs.index["files"][extra] = "0"*64
            fs.put_json("review_manifest.json", fs.index)
            self.refused(fs, "unknown or missing immutable")
            self.assertEqual(set(fs.reads), {fs.root/"review_manifest.json"})
        fs = MemoryProject()
        fs.put("review_manifest.json", b'{"files":{},"files":{}}')
        self.refused(fs, "duplicate JSON")
        fs = MemoryProject()
        fs.index["files"]["review_cases.json"] = "invalid"
        fs.put_json("review_manifest.json", fs.index)
        self.refused(fs, "invalid frozen hash")

    def test_restamped_bad_membership_and_decisions_are_not_forged(self):
        fs = MemoryProject()
        fs.cases[0]["paired_v4_chirp_id"] = fs.cases[0]["manual_chirp_id"]
        fs.put_json("cases/p42g_055.json", fs.cases[0])
        fs.put_json("review_cases.json", fs.cases)
        fs.restamp("cases/p42g_055.json")
        fs.restamp("review_cases.json")
        self.refused(fs, "paired manual/V4 link")
        for field, value, error in (("wav", "calibration/wav/foreign.wav", "review navigation"),
                ("annotation", "P3/sealed.json", "unknown queue annotation")):
            fs = MemoryProject()
            fs.queue[0][field] = value
            fs.write_queue()
            fs.restamp("duration_p42g.analyser.csv")
            self.refused(fs, error)
        fs = MemoryProject()
        fs.decisions.append(dict(fs.decisions[-1]))
        fs.write_decisions()
        self.refused(fs, "revision")
        fs = MemoryProject()
        fs.decisions[1].update(v4_tracking_status="correct", v4_tracking_flags="")
        fs.write_decisions()
        self.refused(fs, "twelve")

    def test_traversal_unknown_sources_and_redirects(self):
        for path in ("../P3/sealed.wav", "/P3/sealed.wav", "C:/P3/sealed.wav",
                "calibration/wav/../../../P3/sealed.wav", "calibration/wav/./x.wav",
                "calibration/wav//x.wav", "calibration\\wav\\x.wav",
                "calibration/wav/x.wav:stream", "test/wav/x.wav", "calibration/wav/foreign.wav"):
            fs = MemoryProject()
            fs.manifest[0]["dataset_wav"] = path
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "source|unsafe path")
        for rel in ("review_manifest.json", "cases", "human_decisions.csv",
                "analyser_workspace/calibration/wav/W0", "analyser_workspace/calibration/annotations/W0.json"):
            fs = MemoryProject()
            fs.aliases[fs.root/rel] = fs.root/"P3"/rel
            self.refused(fs, "redirected source")
        for field in ("wav_sha256", "json_sha256"):
            fs = MemoryProject()
            fs.manifest[0][field] = "bad-digest"
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "unknown calibration source")

    def test_external_project_allowed_output_must_be_new_external_disjoint(self):
        fs = MemoryProject()
        with fs:
            self.assertEqual(s.core.validate_locations(fs.root, fs.output), (fs.root, fs.output))
            for project, output in ((fs.root, fs.root/"report"), (fs.root, fs.root.parent),
                    (fs.root, s.SOURCE_ROOT/"report"), (s.SOURCE_ROOT/"review", fs.output),
                    (s.SOURCE_ROOT.parent, fs.output), (fs.root, s.SOURCE_ROOT.parent)):
                with self.assertRaises(ValueError):
                    s.core.validate_locations(project, output)
            fs.dirs.add(fs.output)
            with self.assertRaisesRegex(ValueError, "NEW external"):
                s.core.validate_locations(fs.root, fs.output)
            fs.dirs.remove(fs.output)
            fs.files[fs.output] = b"existing file"
            with self.assertRaises(ValueError):
                s.core.validate_locations(fs.root, fs.output)
            del fs.files[fs.output]
            fs.aliases[fs.output] = s.SOURCE_ROOT/"report"
            with self.assertRaises(ValueError):
                s.core.validate_locations(fs.root, fs.output)

    def test_source_mutation_and_output_race_fail_before_writes(self):
        fs = MemoryProject()
        def mutate():
            fs.files[fs.root/"human_decisions.csv"] += b"\n"
            return self.rows
        with fs, patch.object(s, "run_suite", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed during synthetic"):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])
        self.assertNotIn(fs.output, fs.dirs)
        fs = MemoryProject()
        def race():
            fs.dirs.add(fs.output)
            return self.rows
        with fs, patch.object(s, "run_suite", side_effect=race):
            with self.assertRaisesRegex(ValueError, "NEW external"):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])

    def test_only_requested_files_size_and_no_detector_dependency(self):
        paths = (s.SOURCE_ROOT/"scripts/p43p_synthetic_robustness.py", Path(__file__))
        self.assertLessEqual(sum(p.stat().st_size for p in paths), 45000)
        # Review-report metadata helpers are allowed; production packages are not.
        self.assertFalse(any(name.startswith(("batlab.", "detectors.", "p3.", "v4.")) for name in sys.modules))


if __name__ == "__main__":
    unittest.main()
