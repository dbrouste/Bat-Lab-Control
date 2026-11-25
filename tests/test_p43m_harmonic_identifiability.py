"""Scientific regressions, virtual security checks and real frozen-export CLI.

Run: python -B -m unittest tests.test_p43m_harmonic_identifiability
MemoryProject constructs synthetic metadata with unreadable acoustic sentinels;
all membership, paired-link, hash and decision helpers execute for real.
The laboratory .venv also runs both CLI forms against its real frozen export,
writing only temporary external reports, never recordings or annotations.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts import p43m_harmonic_identifiability as s
from tests.test_p43l_synthetic_decoys import MemoryProject


class ScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()

    def grid(self, gains, chooser, seed=None):
        return next(row for row in self.rows if row["family"] == "amplitude_grid"
            and json.loads(row["gains_json"]) == list(gains) and row["chooser"] == chooser
            and row["seed"] == (s.SEEDS[0] if seed is None else seed))

    def test_factories_and_fixed_design(self):
        configs = list(s.configurations())
        self.assertEqual(len(configs), 63)
        self.assertEqual(len({c["case_id"] for c in configs}), 63)
        actual = {(c["gains"][1], c["gains"][2], c["gains"][3], c["seed"])
            for c in configs if c["family"] == "amplitude_grid"}
        self.assertEqual(actual, set(itertools.product(s.GAINS, s.GAINS, s.INDEPENDENT_GAINS, s.SEEDS)))
        times = np.array([6., 14., 22.])
        tracks = s.tracks(times)
        np.testing.assert_allclose(tracks["r2"], 2*tracks["r1"])
        np.testing.assert_allclose(tracks["r3"], 3*tracks["r1"])
        self.assertFalse(np.allclose(tracks["independent"], 2*tracks["r1"]))
        config = configs[0]
        signal = s.synthesize(config)
        self.assertEqual(signal.shape, (round(s.SR*s.DURATION_MS/1000),))
        self.assertTrue(np.all(np.isfinite(signal)))
        np.testing.assert_array_equal(signal, s.synthesize(config))
        self.assertNotEqual(s.array_digest(signal), s.array_digest(
            s.synthesize(dict(config, seed=s.SEEDS[1]))))
        with self.assertRaisesRegex(ValueError, "amplitudes"):
            s.synthesize(dict(config, gains=[1., -1., 1., 0.]))

    def test_measured_harmonics_and_independent_competitor(self):
        for chooser, seed in itertools.product(s.CHOOSERS, s.SEEDS):
            fundamental = self.grid((1, .25, .25, 0), chooser, seed)
            second = self.grid((1, 3, .25, 0), chooser, seed)
            third = self.grid((1, .25, 3, 0), chooser, seed)
            independent = self.grid((1, .25, .25, 2), chooser, seed)
            self.assertEqual(fundamental["r1_fraction"], 1)
            self.assertLess(fundamental["p95_r1_error_khz"], .15)
            self.assertEqual(second["r2_fraction"], 1)
            self.assertEqual(third["r3_fraction"], 1)
            self.assertEqual(independent["independent_fraction"], 1)
            for row in (fundamental, second, third, independent):
                metrics = json.loads(row["candidate_metrics_json"])
                for key in ("r1", "r2", "r3"):
                    self.assertEqual(metrics[key]["recovery_fraction"], 1)
                ratios = json.loads(row["ratio_metrics_json"])
                for order in ("2", "3"):
                    self.assertEqual(ratios[order]["paired_frames"], row["frames"])
                    self.assertLess(ratios[order]["max_absolute_ratio_error"], .02)
            # Brighter harmonics/competitors displace a fully observable r1.
            self.assertEqual(second["synthetic_f0_selection_fraction"], 0)
            self.assertEqual(third["synthetic_f0_selection_fraction"], 0)
            self.assertEqual(independent["synthetic_f0_selection_fraction"], 0)

    def test_identical_observations_different_generator_meanings(self):
        pairs = s.matched_pairs(self.rows)
        self.assertEqual(len(pairs), len(s.SEEDS)*len(s.CHOOSERS))
        for pair in pairs:
            self.assertTrue(pair["identical_signal_observations_and_selection"])
            self.assertEqual(pair["common_fundamental_defined"], [True, False])
        configs = list(s.configurations())
        for seed in s.SEEDS:
            pair = [c for c in configs if c["family"] == "matched_observations" and c["seed"] == seed]
            np.testing.assert_array_equal(s.synthesize(pair[0]), s.synthesize(pair[1]))
        for row in self.rows:
            if row["source_model"] == "independent_at_ratios":
                self.assertFalse(row["synthetic_f0_reference_defined"])
                self.assertIsNone(row["synthetic_f0_selection_fraction"])
            if row["family"] == "missing_reference_control":
                self.assertEqual(row["r1_frames"], 0)
                self.assertNotIn("r1", json.loads(row["candidate_metrics_json"]))
                for metrics in json.loads(row["ratio_metrics_json"]).values():
                    self.assertEqual(metrics["paired_frames"], 0)
                    self.assertIsNone(metrics["median_absolute_ratio_error"])
        changed = [dict(row) for row in self.rows]
        next(row for row in changed if row["family"] == "matched_observations")["signal_sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "twin changed"):
            s.matched_pairs(changed)

    def test_exact_ambiguity_and_exhaustive_objective(self):
        for witness in s.ambiguity_witnesses():
            times, observed = s.matched_candidate_observations(witness["case_id"])
            self.assertEqual(len(times), 9)
            scores = []
            for indices in itertools.product(range(2), repeat=len(times)):
                path = [frame[index][0] for frame, index in zip(observed, indices)]
                scores.append(s.path_objective(observed, path)[0])
            self.assertAlmostEqual(max(scores), witness["dp_optimum_db"], places=9)
            self.assertTrue(witness["two_distinct_optimal_paths"])
            self.assertEqual(witness["midpoint_frequency_ratio"], 2)
            self.assertNotEqual(witness["all_low_path"], witness["all_high_path"])
            for objective in witness["lane_objectives_db"]:
                self.assertAlmostEqual(objective, max(scores), places=9)
            for frame in observed:
                self.assertEqual(frame, sorted(frame, key=lambda item: (-item[1], item[0])))
            if witness["case_id"] == "parallel_local_ratio":
                self.assertEqual(witness["frame_peak"], witness["all_low_path"])
                # Changing tie ordering changes the representative, not the evidence.
                reverse = [list(reversed(frame)) for frame in observed]
                self.assertEqual(s.core.choose_ridge(reverse, "continuity_dp"), witness["all_high_path"])
                self.assertFalse(witness["ratio_is_persistent"])
            else:
                self.assertEqual(witness["frame_peak"], witness["all_high_path"])
                np.testing.assert_allclose(witness["all_high_path"], 2*np.array(witness["all_low_path"]))
        with self.assertRaises(ValueError):
            s.matched_candidate_observations("made_up")

    def test_reproducibility_hashes_and_recalculation(self):
        self.assertEqual(s.csv_text(self.rows), s.csv_text(s.run_suite()))
        self.assertEqual(len(self.rows), 126)
        self.assertEqual(len({(r["case_id"], r["chooser"]) for r in self.rows}), 126)
        configs = {c["case_id"]: c for c in s.configurations()}
        for row in self.rows:
            config = configs[row["case_id"]]
            trace = json.loads(row["trace_json"])
            times = [item["time_ms"] for item in trace]
            path = [item["selected_khz"] for item in trace]
            observed = [item["candidates"] for item in trace]
            self.assertEqual(row["config_sha256"], s.digest(s.compact(config).encode()))
            self.assertEqual(row["observations_sha256"], s.digest(s.compact(observed).encode()))
            self.assertEqual(row["path_sha256"], s.digest(s.compact(path).encode()))
            recalculated = s.evaluate(times, observed, path, config)
            self.assertEqual(recalculated, {key: row[key] for key in recalculated})
            self.assertEqual(sum(row[f"{key}_frames"] for key in s.LABELS), row["frames"])
            self.assertAlmostEqual(sum(row[f"{key}_fraction"] for key in s.LABELS), 1)
        row = self.rows[0]
        signal = s.synthesize(configs[row["case_id"]])
        _, _, magnitude = s.core.spectrogram(signal)
        self.assertEqual(row["signal_sha256"], s.array_digest(signal))
        self.assertEqual(row["stft_sha256"], s.array_digest(magnitude))

    def test_unknown_off_ridge_overlap_and_gap_denominators(self):
        config = next(s.configurations())
        zero = np.zeros(round(s.SR*s.DURATION_MS/1000))
        times, freqs, magnitude = s.core.spectrogram(zero)
        observed = s.core.candidates(freqs, magnitude)
        for chooser in s.CHOOSERS:
            result = s.evaluate(times, observed, s.core.choose_ridge(observed, chooser), config)
            self.assertEqual(result["unknown_frames"], len(times))
            self.assertEqual(result["path_objective_db"], 0)
            self.assertIsNone(result["median_r1_error_khz"])
        result = s.evaluate([14], [[(130., 20.)]], [130.], config)
        self.assertEqual(result["off_ridge_frames"], 1)
        # An expanded association tolerance must preserve overlaps as ambiguous.
        with patch.object(s, "MATCH_KHZ", 25.):
            result = s.evaluate([14], [[(57., 20.)]], [57.], config)
        self.assertEqual(result["overlap_frames"], 1)
        self.assertEqual(result["r1_frames"], 0)
        observed = [[(40., 20.)], [], [(100., 25.)]]
        self.assertEqual(s.path_objective(observed, [40., None, 100.]), (0., 0.))
        with self.assertRaises(ValueError):
            s.path_objective(observed, [40.])
        with self.assertRaises(ValueError):
            s.path_objective([[(40., 20.)]], [41.])


class FrozenCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()

    @staticmethod
    def args(fs):
        return ["--project", str(fs.root), "--output", str(fs.output)]

    def refused(self, fs, message):
        before = dict(fs.files)
        directories_before = set(fs.dirs)
        with fs, patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, message):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])
        self.assertEqual(fs.dirs, directories_before)
        self.assertEqual(fs.files, before)

    def test_external_cli_real_validators_and_unchanged_sources(self):
        fs = MemoryProject()
        before = dict(fs.files)
        with fs, patch.object(s.core, "default_project", side_effect=AssertionError("explicit project ignored")), \
                patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"), patch.object(
                s.core, "validate_report_input", wraps=s.core.validate_report_input) as membership:
            s.main(self.args(fs))
            membership.assert_called_once_with(fs.root)
        summary = json.loads(fs.files[fs.output / "summary.json"])
        table = fs.files[fs.output / "harmonic_identifiability.csv"]
        rows = list(csv.DictReader(io.StringIO(table.decode())))
        self.assertEqual(summary["status"], "p43m_harmonic_identifiability_descriptive_only")
        self.assertEqual((summary["synthetic_cases"], summary["result_rows"], len(rows)), (63, 126, 126))
        self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(table).hexdigest())
        self.assertEqual(summary["matched_observation_pairs"], s.matched_pairs(self.rows))
        self.assertEqual(len(summary["feature_ambiguity_witnesses"]), 2)
        for key in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
                "original_annotations_opened", "production_detector_imported_or_executed", "review_modified"):
            self.assertIs(summary[key], False)
        provenance = summary["provenance"]
        self.assertEqual((provenance["review_cases"], provenance["source_calibration_wavs"],
            provenance["human_start_flags"]), (20, 5, 12))
        self.assertEqual(set(provenance["case_ids"]), s.core.REVIEW_CASES)
        self.assertEqual(set(provenance["recording_membership"]), {row["dataset_wav"] for row in fs.manifest})
        for rel, fingerprint in provenance["validated_metadata_sha256"].items():
            self.assertEqual(fingerprint, fs.digest(rel))
        self.assertFalse(provenance["acoustic_content_hashes_verified"])
        self.assertFalse(summary["method"]["calibration_used_for_synthesis_or_tuning"])
        for group in summary["descriptive_groups"]:
            subset = [r for r in self.rows if r["family"] == group["family"]
                and r["source_model"] == group["source_model"] and r["chooser"] == group["chooser"]
                and json.loads(r["gains_json"]) == group["gains"]]
            values = [r["r1_fraction"] for r in subset]
            self.assertEqual(group["rows"], len(subset))
            self.assertEqual(group["seed_min"], min(values))
            self.assertEqual(group["seed_max"], max(values))
            self.assertAlmostEqual(group["seed_sd"], float(np.std(values, ddof=1)))
            for field in ("frames", *(f"{key}_frames" for key in s.LABELS)):
                self.assertEqual(group[field], sum(r[field] for r in subset))
        self.assertFalse(summary["uncertainty"]["independent_trials"])
        self.assertTrue(any("NOT verified" in limit for limit in summary["limits"]))
        for row in rows:
            if row["source_model"] == "independent_at_ratios":
                self.assertEqual(row["synthetic_f0_selection_fraction"], "")
        self.assertTrue(all(fs.files[path] == data for path, data in before.items()))
        self.assertEqual(set(fs.files)-set(before),
            {fs.output / "summary.json", fs.output / "harmonic_identifiability.csv"})
        self.assertEqual(len(fs.writes), 2)
        self.assertTrue(all(path in {fs.root / rel for rel in s.core.IMMUTABLE_FILES
            | {"human_decisions.csv", "review_manifest.json"}} for path in fs.reads))

    def test_hash_changes_unknown_sources_and_duplicate_json(self):
        for rel in s.core.IMMUTABLE_FILES:
            fs = MemoryProject()
            fs.files[fs.root / rel] += b" "
            self.refused(fs, "hash changed")
        for extra in ("P3/sealed.wav", "../outside.json", "arbitrary.json"):
            fs = MemoryProject()
            fs.index["files"][extra] = "0"*64
            fs.put_json("review_manifest.json", fs.index)
            self.refused(fs, "unknown or missing immutable")
            self.assertEqual(set(fs.reads), {fs.root / "review_manifest.json"})
        fs = MemoryProject()
        fs.put("review_manifest.json", b'{"files":{},"files":{}}')
        self.refused(fs, "duplicate JSON")
        fs = MemoryProject()
        fs.index["files"]["review_cases.json"] = "malformed"
        fs.put_json("review_manifest.json", fs.index)
        self.refused(fs, "invalid frozen hash")

    def test_membership_and_decisions_not_forged_from_counts(self):
        fs = MemoryProject()
        fs.cases[0]["paired_v4_chirp_id"] = fs.cases[0]["manual_chirp_id"]
        fs.put_json("cases/p42g_055.json", fs.cases[0])
        fs.put_json("review_cases.json", fs.cases)
        fs.restamp("cases/p42g_055.json")
        fs.restamp("review_cases.json")
        self.refused(fs, "paired manual/V4 link")
        fs = MemoryProject()
        fs.queue[0]["wav"] = "calibration/wav/foreign.wav"
        fs.write_queue()
        fs.restamp("duration_p42g.analyser.csv")
        self.refused(fs, "review navigation")
        fs = MemoryProject()
        fs.queue[0]["annotation"] = "P3/sealed.json"
        fs.write_queue()
        fs.restamp("duration_p42g.analyser.csv")
        self.refused(fs, "unknown queue annotation")
        fs = MemoryProject()
        fs.decisions.append(dict(fs.decisions[-1]))
        fs.write_decisions()
        self.refused(fs, "revision")
        fs = MemoryProject()
        fs.decisions[1].update(v4_tracking_status="correct", v4_tracking_flags="")
        fs.write_decisions()
        self.refused(fs, "twelve")

    def test_unsafe_sources_and_symlink_redirects(self):
        for bad in ("../P3/secret.wav", "/P3/secret.wav", "C:/P3/secret.wav",
                "calibration/wav/../../../P3/secret.wav", "calibration/wav/./x.wav",
                "calibration/wav//x.wav", "calibration\\wav\\x.wav",
                "calibration/wav/x.wav:stream", "test/wav/x.wav", "calibration/wav/foreign.wav"):
            fs = MemoryProject()
            fs.manifest[0]["dataset_wav"] = bad
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "source|unsafe path")
        for rel in ("review_manifest.json", "cases", "human_decisions.csv",
                "analyser_workspace/calibration/wav/W0", "analyser_workspace/calibration/annotations/W0.json"):
            fs = MemoryProject()
            fs.aliases[fs.root / rel] = fs.root / "P3" / rel
            self.refused(fs, "redirected source")
        for field in ("wav_sha256", "json_sha256"):
            fs = MemoryProject()
            fs.manifest[0][field] = "bad-digest"
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "unknown calibration source")

    def test_new_external_disjoint_output_and_external_project(self):
        fs = MemoryProject()
        with fs:
            self.assertEqual(s.core.validate_locations(fs.root, fs.output), (fs.root, fs.output))
            for project, output in ((fs.root, fs.root / "report"), (fs.root, fs.root.parent),
                    (fs.root, s.SOURCE_ROOT / "report"), (s.SOURCE_ROOT / "review", fs.output),
                    (s.SOURCE_ROOT.parent, fs.output), (fs.root, s.SOURCE_ROOT.parent)):
                with self.assertRaises(ValueError):
                    s.core.validate_locations(project, output)
            fs.dirs.add(fs.output)
        self.refused(fs, "NEW external")
        fs = MemoryProject()
        fs.aliases[fs.output] = s.SOURCE_ROOT / "report"
        self.refused(fs, "NEW external")

    def test_source_mutation_detected_before_output(self):
        fs = MemoryProject()
        def mutate():
            fs.files[fs.root / "human_decisions.csv"] += b"\n"
            return self.rows
        with fs, patch.object(s, "run_suite", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed during synthetic"):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])
        self.assertNotIn(fs.output, fs.dirs)

    def test_runner_default_and_fail_closed_paths(self):
        fs = MemoryProject()
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix)), \
                patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"), \
                patch.object(s.core, "default_project", wraps=s.core.default_project) as locate:
            s.main(["--output", str(fs.output)])
            locate.assert_called_once_with()
        self.assertEqual(json.loads(fs.files[fs.output / "summary.json"])["provenance"]
            ["validated_metadata_sha256"]["review_manifest.json"], fs.digest("review_manifest.json"))
        fs = MemoryProject()
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix.parent)):
            with self.assertRaisesRegex(ValueError, "supply --project explicitly"):
                s.main(["--output", str(fs.output)])
        self.assertEqual((fs.reads, fs.writes), ([], []))
        self.assertNotIn(fs.output, fs.dirs)
        with patch("sys.stderr", new=io.StringIO()), self.assertRaises(SystemExit):
            s.main(["--project", str(fs.root)])

    def test_real_frozen_export_both_cli_forms(self):
        if Path(sys.prefix).resolve().name != ".venv":
            self.skipTest("real frozen-export integration requires the laboratory .venv")
        project = s.core.default_project().resolve()
        provenance, before = s.core.validate_sources(project)
        env = {key: value for key, value in os.environ.items()
            if not key.upper().startswith("BATLAB")}
        with tempfile.TemporaryDirectory(prefix="p43m-reports-") as reporting:
            outputs = []
            for label, extra in (("explicit", ["--project", str(project)]), ("runner", [])):
                output = Path(reporting) / label
                result = subprocess.run([sys.executable, "-B", "-m",
                    "scripts.p43m_harmonic_identifiability", *extra, "--output", str(output)],
                    cwd=s.SOURCE_ROOT, env=env, capture_output=True, text=True, timeout=180)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("P43M_HARMONIC_IDENTIFIABILITY:", result.stdout)
                summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
                table = (output / "harmonic_identifiability.csv").read_bytes()
                self.assertEqual(summary["provenance"], provenance)
                self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(table).hexdigest())
                self.assertEqual((summary["synthetic_cases"], summary["result_rows"]), (63, 126))
                self.assertEqual(len(list(csv.DictReader(io.StringIO(table.decode())))), 126)
                self.assertEqual(set(p.name for p in output.iterdir()),
                    {"summary.json", "harmonic_identifiability.csv"})
                outputs.append((summary, table))
            self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(s.core.validate_sources(project), (provenance, before))

    def test_portable_dependency_closure_and_size(self):
        # Follow local imports statically, without importing any detector/audio module.
        pending, seen = ["scripts.p43m_harmonic_identifiability"], set()
        permitted = {"scripts.p43m_harmonic_identifiability", "scripts.p43l_synthetic_decoys",
            "scripts.p43d_v4_review_report", "scripts.p43a_review_audit"}
        while pending:
            module = pending.pop()
            if module in seen:
                continue
            seen.add(module)
            self.assertIn(module, permitted)
            path = s.SOURCE_ROOT / (module.replace(".", "/") + ".py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = (["scripts." + item.name for item in node.names]
                        if node.module == "scripts" else [node.module])
                else:
                    continue
                for name in names:
                    if name.startswith("scripts."):
                        pending.append(name)
                    else:
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"numpy", "__future__"})
        self.assertEqual(seen, permitted)
        files = (s.SOURCE_ROOT / "scripts/p43m_harmonic_identifiability.py", Path(__file__))
        self.assertLessEqual(sum(path.stat().st_size for path in files), 45000)


if __name__ == "__main__":
    unittest.main()
