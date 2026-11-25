"""Run: python -B -m unittest tests.test_p43o_crossing_ridge_association

External calibration/report integration is virtual: real existing validators,
unreadable acoustic sentinels, no development reads/writes outside checkout.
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

from scripts import p43o_crossing_ridge_association as s
from tests.test_p43l_synthetic_decoys import MemoryProject


class ScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()
        cls.configs = {c["case_id"]: c for c in s.configurations()}

    def test_predeclared_grid_descending_geometry_and_paired_noise(self):
        self.assertEqual(s.SEEDS, (20261125, 20261126, 20261127))
        self.assertEqual(len(self.configs), 72)
        self.assertEqual({(c["geometry"], c["b_gain"], c["support"], c["seed"])
            for c in self.configs.values()}, set(itertools.product(
                s.GEOMETRIES, s.B_GAINS, s.SUPPORTS, s.SEEDS)))
        self.assertEqual(len(self.rows), 144)
        self.assertEqual(len({(r["case_id"], r["method"]) for r in self.rows}), 144)
        for name, ((fa, sa), (fb, sb)) in s.GEOMETRIES.items():
            self.assertTrue(sa < 0 and sb < 0)
            separation = [(fa+sa*x)-(fb+sb*x) for x in (-8.5, 8.5)]
            self.assertEqual(separation[0]*separation[1] < 0, name.startswith("crossing_"))
        for seed in s.SEEDS:
            self.assertEqual(len({r["noise_sha256"] for r in self.rows if r["seed"] == seed}), 1)
        self.assertEqual(len({r["noise_sha256"] for r in self.rows}), 3)

    def test_factory_actual_phase_amplitude_and_intermittent_support(self):
        config = dict(next(s.configurations()), geometry="crossing_fast", support="gap_B", b_gain=0.35)
        scene = s.synthesize(config)
        t, x = scene["times_ms"], scene["times_ms"]-14.0
        self.assertFalse(np.any(scene["B"][(t >= 12) & (t <= 16)]))
        self.assertGreater(np.linalg.norm(scene["A"][(t >= 12) & (t <= 16)]), 1)
        self.assertFalse(np.any(scene["A"][(t <= 4) | (t >= 24)]))
        envelope = np.zeros_like(t)
        for start, end in ((4., 12.), (16., 24.)):
            envelope += (1-np.cos(np.pi*np.clip(np.minimum(t-start, end-t), 0, 1)))/2
        expected = 0.6*0.35*envelope*np.sin(2*np.pi*(60*x-1.65*x*x/2)+0.7)
        np.testing.assert_allclose(scene["B"], expected, atol=1e-12, rtol=0)
        np.testing.assert_array_equal(scene["signal"], scene["A"]+scene["B"]+scene["noise"])
        stronger = s.synthesize(dict(config, b_gain=1.8))
        np.testing.assert_allclose(stronger["B"], scene["B"]*(1.8/0.35), atol=1e-15)
        with self.assertRaises(ValueError):
            s.synthesize(dict(config, seed=0))

    def test_actual_stft_and_extraction_have_no_truth_access(self):
        n = round(s.SR*s.DURATION_MS/1000)
        signal = np.sin(2*np.pi*48000*np.arange(n)/s.SR)
        with patch.object(s, "frequency", side_effect=AssertionError("truth leak")), \
                patch.object(s, "active", side_effect=AssertionError("truth leak")):
            times, freqs, magnitude = s.spectrogram(signal)
            observed = s.core.candidates(freqs, magnitude)
            linked = s.link_ridges(times, observed, "constant_velocity")
        self.assertAlmostEqual(freqs[1]-freqs[0], 0.375)
        self.assertAlmostEqual(times[1]-times[0], 1/3)
        self.assertTrue(np.all((times >= 5.5) & (times <= 22.5)))
        self.assertTrue(all(abs(frame[0][0]-48) < 0.001 for frame in observed))
        self.assertTrue(all(sum(j >= 0 for j in a["indices"]) >= 1 for a in linked))
        for bad in (np.zeros(3), np.full(n, np.nan), np.zeros((n, 1))):
            with self.assertRaises(ValueError):
                s.spectrogram(bad)
        _, f, zero = s.spectrogram(np.zeros(n))
        empty = s.core.candidates(f, zero)
        self.assertTrue(all(not frame for frame in empty))
        for method in s.METHODS:
            result = s.evaluate(times, empty, s.link_ridges(times, empty, method), next(s.configurations()))
            self.assertEqual(result["coverage"], 0)
            self.assertEqual(result["tracks_without_identity"], 2)
            self.assertEqual(result["unknown_track_frames"], 2*len(times))

    def test_blind_joint_cost_matches_exhaustive_reference_with_memory(self):
        times = [6., 7., 8., 15., 16.]
        observed = [[(70., 40.), (60., 38.)], [(69., 38.), (59.5, 40.)],
            [(69., 35.), (58.5, 40.), (60., 25.)], [], [(40., 40.), (50., 40.)]]
        for method in s.METHODS:
            linked = s.link_ridges(times, observed, method)
            histories = [[], []]
            for t, frame, assignment in zip(times, observed, linked):
                for slot in range(2):
                    if histories[slot] and t-histories[slot][-1][0] > 6:
                        histories[slot] = []
                scores = []
                for a, b in itertools.product(range(-1, len(frame)), repeat=2):
                    if a >= 0 and a == b:
                        continue
                    cost = 0
                    for j, history in zip((a, b), histories):
                        if j < 0:
                            cost += 8
                            continue
                        f, db = frame[j]
                        residual = 0
                        if history:
                            prediction = history[-1][1]
                            if method == "constant_velocity" and len(history) > 1:
                                velocity = np.clip((history[-1][1]-history[-2][1]) /
                                    (history[-1][0]-history[-2][0]), -2, 2)
                                prediction += velocity*(t-history[-1][0])
                            residual = abs(f-prediction)
                        cost += float("inf") if residual > 4 else residual**2+0.25*(max(p[1] for p in frame)-db)
                    scores.append((cost, a, b))
                cost, a, b = min(scores)
                self.assertEqual(assignment["indices"], [a, b])
                self.assertEqual(assignment["cost"], cost)
                for slot, j in enumerate((a, b)):
                    if j >= 0:
                        histories[slot] = (histories[slot]+[(t, frame[j][0])])[-2:]
            self.assertTrue(any(linked[-1]["reinitialized"]))
        # Clipping and elapsed time, independent of truth.
        self.assertEqual(s.link_cost(3., (24., 30.), [(0., 10.), (1., 20.)], 30., "constant_velocity"), 0)

    def test_constructed_crossing_exposes_switches_across_ambiguity(self):
        config = dict(next(s.configurations()), geometry="crossing_fast", b_gain=1.0)
        times = np.arange(10., 19.)
        a, b = [s.frequency(times, config, source) for source in ("A", "B")]
        observed = [[(float(fa), 40.), (float(fb), 40.)] if fa != fb else [(float(fa), 40.)]
            for fa, fb in zip(a, b)]
        metrics = {}
        for method in s.METHODS:
            linked = s.link_ridges(times, observed, method)
            metrics[method] = s.evaluate(times, observed, linked, config)
            self.assertEqual(metrics[method]["unknown_track_frames"], 2)
            self.assertEqual(metrics[method]["adjacent_switches"], 0)
            crossing = json.loads(metrics[method]["trace_json"])[4]
            self.assertIn("ambiguous", crossing["labels"])
            self.assertEqual(crossing["generator_matches"].count(["A", "B"]), 1)
        self.assertEqual(metrics["displacement"]["gap_endpoint_switches"], 2)
        self.assertEqual(metrics["constant_velocity"]["resolved_endpoint_switches"], 0)

    def test_unknown_duplicate_off_ridge_denominators_and_invalid_input(self):
        config = dict(next(s.configurations()), geometry="noncrossing_parallel", support="gap_B")
        times = [10., 11., 14.]
        a, b = [s.frequency(times, config, source) for source in ("A", "B")]
        observed = [[(float(a[0]), 40.), (float(b[0]), 40.)],
            [(float(a[1]), 40.), (float(a[1]+0.2), 39.)], [(140., 40.)]]
        linked = [dict(indices=indices, reinitialized=[False, False])
            for indices in ([0, 1], [0, 1], [0, -1])]
        result = s.evaluate(times, observed, linked, config)
        self.assertEqual(result["active_source_frames"], 5)
        self.assertEqual(result["recovered_source_frames"], 2)
        self.assertEqual(result["coverage"], 2/5)
        self.assertEqual(result["duplicate_track_frames"], 2)
        self.assertEqual(result["off_ridge_track_frames"], 1)
        self.assertEqual(result["missing_track_frames"], 1)
        self.assertEqual(result["assignment_fraction"], 5/6)
        self.assertEqual(result["identity_known_fraction"], 2/6)
        self.assertEqual(result["unknown_track_frames"], 4)
        for t, obs in (([], []), ([2., 1.], [[], []]),
                ([np.nan], [[]]), ([10.], [[(np.nan, 30.)]])):
            with self.assertRaises(ValueError):
                s.link_ridges(t, obs, "displacement")
        with self.assertRaises(ValueError):
            s.link_ridges([10.], [[]], "production")
        with self.assertRaises(ValueError):
            s.evaluate(times, observed, [dict(indices=[0, 0])]*3, config)
        outside = s.evaluate([30.], [[]], [dict(indices=[-1, -1], reinitialized=[False]*2)], config)
        self.assertIsNone(outside["coverage"])
        self.assertIsNone(outside["pair_resolved_fraction"])

    def test_measured_waveform_controls_crossings_gaps_and_unequal_gains(self):
        for row in self.rows:
            if row["geometry"].startswith("noncrossing_") and row["support"] == "continuous":
                self.assertEqual(row["coverage"], 1)
                self.assertEqual(row["resolved_endpoint_switches"], 0)
            if row["geometry"].startswith("crossing_") and row["support"] == "continuous":
                self.assertGreater(row["unknown_track_frames"], 0)
                self.assertLess(row["pair_resolved_fraction"], 1)
            if row["support"] == "gap_B":
                self.assertLess(row["B_active_frames"], row["A_active_frames"])
                self.assertGreater(row["missing_track_frames"], 0)
        self.assertTrue(any(r["adjacent_switches"] for r in self.rows))
        self.assertTrue(any(r["gap_endpoint_switches"] for r in self.rows))
        self.assertTrue(any(r["reinitializations"] for r in self.rows))
        selected = [r for r in self.rows if r["geometry"] == "crossing_fast"
            and r["b_gain"] == 1.0 and r["support"] == "continuous" and r["seed"] == s.SEEDS[0]]
        self.assertGreater(selected[0]["resolved_endpoint_switches"], selected[1]["resolved_endpoint_switches"])
        for gain in s.B_GAINS:
            subset = [r for r in self.rows if r["b_gain"] == gain]
            self.assertTrue(all(r["A_recovered_frames"] > 0 and r["B_recovered_frames"] > 0 for r in subset))

    def test_deterministic_hashes_and_independent_trace_accounting(self):
        self.assertEqual(s.csv_text(self.rows), s.csv_text(s.run_suite()))
        for row in self.rows:
            config = self.configs[row["case_id"]]
            self.assertEqual(row["config_sha256"], hashlib.sha256(s.compact(config).encode()).hexdigest())
            trace = json.loads(row["trace_json"])
            self.assertEqual(row["observations_sha256"], s.digest(s.compact([t["candidates"] for t in trace]).encode()))
            counts = {label: sum(t["labels"].count(label) for t in trace) for label in s.LABELS}
            self.assertEqual(sum(counts.values()), row["track_slots"])
            for label, count in counts.items():
                self.assertEqual(row[label+"_track_frames"], count)
            expected = sum(len(t["active_sources"]) for t in trace)
            self.assertEqual(row["active_source_frames"], expected)
            self.assertAlmostEqual(row["coverage"], (counts["A"]+counts["B"])/expected)
            switches = adjacent = comparisons = 0
            for slot in range(2):
                known = [(i, t["labels"][slot]) for i, t in enumerate(trace) if t["labels"][slot] in ("A", "B")]
                comparisons += max(0, len(known)-1)
                for (i, a), (j, b) in zip(known, known[1:]):
                    switches += int(a != b)
                    adjacent += int(a != b and j == i+1)
            self.assertEqual(row["resolved_endpoint_switches"], switches)
            self.assertEqual(row["adjacent_switches"], adjacent)
            self.assertEqual(row["gap_endpoint_switches"], switches-adjacent)
            self.assertEqual(row["endpoint_comparisons"], comparisons)
        row = self.rows[0]
        scene = s.synthesize(self.configs[row["case_id"]])
        for key in ("signal", "A", "B", "noise"):
            self.assertEqual(row[key+"_sha256"], hashlib.sha256(np.asarray(scene[key], dtype="<f8").tobytes()).hexdigest())
        self.assertEqual(row["stft_sha256"], s.array_digest(s.spectrogram(scene["signal"])[2]))

    def test_group_uncertainty_and_paired_method_differences(self):
        for group in s.descriptive_groups(self.rows):
            subset = [r for r in self.rows if all(r[k] == group[k]
                for k in ("geometry", "b_gain", "support", "method"))]
            values = [r["coverage"] for r in subset]
            metric = group["metrics"]["coverage"]
            self.assertEqual(metric["defined_seeds"], 3)
            self.assertEqual((metric["seed_min"], metric["seed_max"]), (min(values), max(values)))
            self.assertAlmostEqual(metric["seed_sd"], np.std(values, ddof=1))
        for group in s.paired_differences(self.rows):
            by_key = {(r["seed"], r["method"]): r for r in self.rows
                if all(r[k] == group[k] for k in ("geometry", "b_gain", "support"))}
            differences = [by_key[seed, "constant_velocity"]["coverage"]-
                by_key[seed, "displacement"]["coverage"] for seed in s.SEEDS]
            self.assertAlmostEqual(group["metrics"]["coverage"]["mean"], sum(differences)/3)
            self.assertAlmostEqual(group["metrics"]["coverage"]["seed_sd"], np.std(differences, ddof=1))


class FrozenCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()

    @staticmethod
    def args(fs):
        return ["--project", str(fs.root), "--output", str(fs.output)]

    def refused(self, fs, message):
        before, dirs = dict(fs.files), set(fs.dirs)
        with fs, patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, message):
                s.main(self.args(fs))
        self.assertEqual(fs.files, before)
        self.assertEqual(fs.dirs, dirs)
        self.assertEqual(fs.writes, [])

    def test_external_cli_uses_real_helpers_and_reports_verified_membership(self):
        fs = MemoryProject()
        before = dict(fs.files)
        with fs, patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"), \
                patch.object(s.core, "validate_report_input", wraps=s.core.validate_report_input) as helper:
            s.main(self.args(fs))
            helper.assert_called_once_with(fs.root)
        summary = json.loads(fs.files[fs.output/"summary.json"])
        table = fs.files[fs.output/"crossing_ridge_association.csv"]
        rows = list(csv.DictReader(io.StringIO(table.decode())))
        self.assertEqual(summary["status"], "p43o_crossing_ridge_association_descriptive_only")
        self.assertEqual((summary["synthetic_cases"], summary["result_rows"], len(rows)), (72, 144, 144))
        self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(table).hexdigest())
        for key in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
                "original_annotations_opened", "review_modified", "production_detector_imported_or_executed"):
            self.assertIs(summary[key], False)
        p = summary["provenance"]
        self.assertEqual((p["review_cases"], p["source_calibration_wavs"], p["human_start_flags"]), (20, 5, 12))
        self.assertEqual(set(p["case_ids"]), s.core.REVIEW_CASES)
        self.assertFalse(p["acoustic_content_hashes_verified"])
        for rel, fingerprint in p["validated_metadata_sha256"].items():
            self.assertEqual(fingerprint, fs.digest(rel))
        self.assertEqual(summary["descriptive_groups"], s.descriptive_groups(self.rows))
        self.assertEqual(summary["paired_cost_differences"], s.paired_differences(self.rows))
        self.assertFalse(summary["uncertainty"]["independent_trials"])
        self.assertIn("no confidence intervals", summary["uncertainty"]["type"])
        self.assertFalse(summary["method"]["identity_input_to_extraction_or_linking"])
        self.assertEqual(set(fs.files)-set(before), {fs.output/"summary.json", fs.output/"crossing_ridge_association.csv"})
        self.assertTrue(all(fs.files[path] == data for path, data in before.items()))
        self.assertEqual(len(fs.writes), 2)
        self.assertTrue(all(path in {fs.root/rel for rel in s.core.IMMUTABLE_FILES
            | {"human_decisions.csv", "review_manifest.json"}} for path in fs.reads))

    def test_module_execution_and_default_external_project_are_virtual(self):
        fs = MemoryProject()
        argv = ["p43o_crossing_ridge_association", "--output", str(fs.output)]
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix)), patch.object(sys, "argv", argv), \
                patch("builtins.print"), patch.dict(sys.modules):
            sys.modules.pop("scripts.p43o_crossing_ridge_association", None)
            runpy.run_module("scripts.p43o_crossing_ridge_association", run_name="__main__")
        self.assertIn(fs.output/"summary.json", fs.files)
        self.assertFalse(fs.root.is_relative_to(s.SOURCE_ROOT))

    def test_frozen_metadata_hashes_unknown_index_and_duplicate_keys(self):
        for rel in s.core.IMMUTABLE_FILES:
            fs = MemoryProject()
            fs.files[fs.root/rel] += b" "
            self.refused(fs, "hash changed")
        for extra in ("P3/sealed.wav", "../outside.json", "arbitrary.json"):
            fs = MemoryProject()
            fs.index["files"][extra] = "0"*64
            fs.put_json("review_manifest.json", fs.index)
            self.refused(fs, "unknown or missing immutable")
            self.assertEqual(set(fs.reads), {fs.root/"review_manifest.json"})
        fs = MemoryProject()
        fs.put("review_manifest.json", b'{"files":{},"files":{}}')
        self.refused(fs, "duplicate JSON")
        fs = MemoryProject()
        fs.index["files"]["review_cases.json"] = "bad-digest"
        fs.put_json("review_manifest.json", fs.index)
        self.refused(fs, "invalid frozen hash")

    def test_restamped_invalid_membership_pairs_and_decision_history_rejected(self):
        fs = MemoryProject()
        fs.cases[0]["paired_v4_chirp_id"] = fs.cases[0]["manual_chirp_id"]
        fs.put_json("cases/p42g_055.json", fs.cases[0])
        fs.put_json("review_cases.json", fs.cases)
        for rel in ("review_cases.json", "cases/p42g_055.json"):
            fs.restamp(rel)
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

    def test_unsafe_paths_and_redirections_rejected_before_acoustic_reads(self):
        for bad in ("../P3/secret.wav", "/P3/secret.wav", "C:/P3/secret.wav",
                "calibration/wav/../../../P3/secret.wav", "calibration/wav/./x.wav",
                "calibration/wav//x.wav", "calibration\\wav\\x.wav", "calibration/wav/x.wav:stream",
                "test/wav/x.wav", "calibration/wav/foreign.wav"):
            fs = MemoryProject()
            fs.manifest[0]["dataset_wav"] = bad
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
            fs.manifest[0][field] = "not-a-hash"
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "unknown calibration source")

    def test_external_project_permitted_only_new_disjoint_external_output(self):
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
        def output_race():
            fs.dirs.add(fs.output)
            return self.rows
        with fs, patch.object(s, "run_suite", side_effect=output_race):
            with self.assertRaisesRegex(ValueError, "NEW external"):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])

    def test_size(self):
        self.assertLessEqual(sum(p.stat().st_size for p in (
            s.SOURCE_ROOT/"scripts/p43o_crossing_ridge_association.py", Path(__file__))), 45000)


if __name__ == "__main__":
    unittest.main()
