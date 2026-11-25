"""Science/security regressions and real frozen-export CLI integration.
Run: python -B -m unittest tests.test_p43n_echo_separation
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

from scripts import p43n_echo_separation as s
from tests.test_p43l_synthetic_decoys import MemoryProject


class Contracts(unittest.TestCase):
    def fields(self, actual, **expected):
        self.assertEqual({key: actual[key] for key in expected}, expected)


class SyntheticScienceTests(Contracts):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()
        cls.configs = {c["case_id"]: c for c in s.configurations()}

    def row(self, delay, decay, seed=s.SEEDS[0]):
        return next(r for r in self.rows if (r["delay_ms"], r["decay_ms"], r["seed"])
            == (delay, decay, seed))

    def test_factorial_predeclared_grid_and_controls(self):
        configs = list(self.configs.values())
        self.assertEqual(s.SEEDS, (20261125, 20261126, 20261127))
        self.assertEqual(s.DELAYS_MS, (0, 0.05, 0.5, 2, 6))
        self.assertEqual(s.DECAYS_MS, (2, 8, 32))
        self.assertEqual({(c["delay_ms"], c["decay_ms"], c["seed"])
            for c in configs if c["family"] == "echo_grid"},
            set(itertools.product(s.DELAYS_MS, s.DECAYS_MS, s.SEEDS)))
        controls = [c for c in configs if c["family"] == "no_echo_control"]
        self.assertEqual({c["seed"] for c in controls}, set(s.SEEDS))
        self.assertTrue(all(c["echo_gain"] == 0 for c in controls))
        for seed in s.SEEDS:
            subset = [r for r in self.rows if r["seed"] == seed]
            self.assertEqual(len({r["noise_sha256"] for r in subset}), 1)
        self.assertEqual(len({r["noise_sha256"] for r in self.rows}), 3)

    def test_factory_actual_delay_attenuation_decay_and_fractional_phase(self):
        config = self.configs[self.row(0.05, 8)["case_id"]]
        scene = s.synthesize(config)
        t = scene["times_ms"]
        shifted = t-0.05
        x = shifted-14
        taper = (1-np.cos(np.pi*np.clip(np.minimum(shifted-4, 24-shifted), 0, 1)))/2
        expected = 0.6*0.65*np.exp(-np.maximum(shifted-4, 0)/8)*taper*np.sin(
            2*np.pi*(50*x-0.4*x*x))
        np.testing.assert_allclose(scene["echo"], expected, atol=2e-12, rtol=0)
        np.testing.assert_array_equal(scene["signal"], scene["original"]+scene["echo"]+scene["noise"])
        self.assertFalse(np.any(scene["echo"][(shifted <= 4) | (shifted >= 24)]))
        nonzero = (shifted > 5) & (shifted < 23) & (np.abs(s.chirp(shifted)) > 0.1)
        np.testing.assert_allclose(scene["echo"][nonzero]/s.chirp(shifted)[nonzero],
            0.65*np.exp(-(shifted[nonzero]-4)/8), rtol=1e-13)
        rounded = dict(config, delay_ms=round(0.05*s.SR/1000)*1000/s.SR)
        self.assertGreater(np.linalg.norm(scene["echo"]-s.synthesize(rounded)["echo"]), 0.1)
        original_energy = np.dot(scene["original"], scene["original"])
        energies = []
        for decay in s.DECAYS_MS:
            echo = s.synthesize(dict(config, decay_ms=decay))["echo"]
            energies.append(float(np.dot(echo, echo)))
        self.assertEqual(energies, sorted(energies))
        self.assertTrue(all(0 < energy < 0.65**2*original_energy for energy in energies))
        for changes in (dict(delay_ms=-1), dict(delay_ms=7), dict(echo_gain=1.1),
                dict(decay_ms=0), dict(decay_ms=float("nan")), dict(seed=-1)):
            with self.assertRaises(ValueError):
                s.synthesize(dict(config, **changes))

    def test_full_record_stft_and_blind_extraction(self):
        t = np.arange(round(s.SR*s.DURATION_MS/1000))/s.SR
        times, frequencies, magnitude = s.spectrogram(np.sin(2*np.pi*48000*t))
        self.assertEqual(magnitude.shape[0], (len(t)-1024)//128+1)
        self.assertAlmostEqual(times[0], 511.5/s.SR*1000)
        self.assertGreater(times[-1], max(s.ACTIVE_MS)+max(s.DELAYS_MS)+s.TAPER_MS)
        self.assertAlmostEqual(frequencies[1]-frequencies[0], 0.375)
        with patch.object(s, "frequency", side_effect=AssertionError("truth leaked")):
            observed = s.core.candidates(frequencies, magnitude)
        self.assertTrue(all(abs(frame[0][0]-48) < 0.001 for frame in observed))
        _, f, zeros = s.spectrogram(np.zeros_like(t))
        self.assertTrue(all(not frame for frame in s.core.candidates(f, zeros)))
        for invalid in (np.zeros(3), np.full_like(t, np.nan), np.zeros((len(t), 1))):
            with self.assertRaises(ValueError):
                s.spectrogram(invalid)

    def test_overlap_known_analytic_answers_and_coherent_interference(self):
        a = np.array([[1., 0.], [0., 1.]])
        same = s.overlap_metrics(a, a, 2*a, np.array([True, True]))
        self.fields(same, tf_power_overlap=1, tf_mask_iou=1, coactive_spectral_overlap_mean=1,
            echo_to_original_band_energy_ratio=1, clean_interference_energy_fraction=1)
        opposite = s.overlap_metrics(a, a, np.zeros_like(a), np.array([True, True]))
        self.assertEqual(opposite["clean_interference_energy_fraction"], -1)
        disjoint = s.overlap_metrics(a, 1-a, np.ones_like(a), np.array([True, True]))
        self.fields(disjoint, tf_power_overlap=0, tf_mask_iou=0, tf_mask_union_cells=4,
            coactive_spectral_overlap_mean=0)
        partial = s.overlap_metrics(a, np.array([[1., 0.], [1., 0.]]),
            np.ones_like(a), np.array([True, True]))
        self.assertEqual(partial["tf_power_overlap"], 0.5)
        self.assertAlmostEqual(partial["tf_mask_iou"], 1/3)
        absent = s.overlap_metrics(a, np.zeros_like(a), a, np.array([False, False]))
        self.fields(absent, tf_power_overlap=None, tf_mask_iou=None,
            coactive_spectral_overlap_mean=None, echo_to_original_band_energy_ratio=0)

    def test_measured_grid_delay_decay_and_start_end_separate(self):
        for seed in s.SEEDS:
            zero, near, far = (self.row(d, 32, seed) for d in (0, 0.05, 6))
            self.assertEqual(zero["pair_unresolved_fraction"], 1)
            self.assertEqual(near["pair_unresolved_fraction"], 1)
            self.assertGreater(near["tf_power_overlap"], 0.8)
            self.assertLess(far["tf_power_overlap"], 0.001)
            self.assertLess(far["pair_unresolved_fraction"], 0.1)
            for edge in ("start", "end"):
                shared = json.loads(near["echo_"+edge+"_json"])
                self.fields(shared, supported_fraction=1, exclusive_frames=0,
                    shared_only_frames=shared["expected_frames"])
            short, long = self.row(6, 2, seed), self.row(6, 32, seed)
            self.assertEqual(json.loads(short["echo_start_json"])["supported_fraction"], 1)
            self.assertLess(json.loads(short["echo_end_json"])["supported_fraction"], 0.3)
            self.assertGreater(json.loads(long["echo_end_json"])["supported_fraction"], 0.8)
            self.assertGreater(short["pair_unresolved_fraction"], long["pair_unresolved_fraction"])
            self.assertLess(short["echo_to_original_band_energy_ratio"], long["echo_to_original_band_energy_ratio"])
            control = self.row(0, None, seed)
            self.fields(control, coactive_frames=0, pair_unresolved_fraction=None, tf_power_overlap=None)
            for region in ("echo_start", "echo_end"):
                support = json.loads(control[region+"_json"])
                self.fields(support, expected_frames=0, supported_fraction=None, boundary_ms=None)
            self.assertEqual(control["echo_only_frames"]+control["both_unresolved_frames"], 0)

    def test_assignment_ambiguity_missing_and_off_ridge(self):
        config = dict(delay_ms=2., decay_ms=8., echo_gain=0.65, seed=s.SEEDS[0])
        times = [10., 11., 12., 13.]
        fo = s.frequency(times)
        fe = s.frequency(np.array(times)-2)
        observed = [[(float(fo[0]), 30.), (float(fe[0]), 20.)],
            [(float(fe[1]), 30.)], [], [(130., 20.)]]
        result = s.evaluate(times, observed, config)
        self.fields(result, pair_resolved_frames=1, pair_unresolved_frames=3, pair_unresolved_fraction=0.75)
        for label in ("original_only", "echo_only", "unknown", "off_ridge"):
            self.assertEqual(result[label+"_frames"], 1)
        near = s.evaluate([10.], [[(float(fo[0]), 30.)]], dict(config, delay_ms=0.05))
        self.fields(near, both_unresolved_frames=1, pair_resolved_frames=0)
        for bad_times, bad_observed in (([], []), ([10.], []), ([10., 9.], [[], []])):
            with self.assertRaises(ValueError):
                s.evaluate(bad_times, bad_observed, config)

    def test_reproducibility_hashes_and_independent_trace_accounting(self):
        self.assertEqual(s.csv_text(self.rows), s.csv_text(s.run_suite()))
        self.assertEqual(len({r["case_id"] for r in self.rows}), 48)
        for row in self.rows:
            config = self.configs[row["case_id"]]
            self.assertEqual(row["config_sha256"], s.digest(s.compact(config).encode()))
            trace = json.loads(row["trace_json"])
            self.assertEqual(row["observations_sha256"], s.digest(s.compact(
                [item["candidates"] for item in trace]).encode()))
            self.assertEqual(sum(row[key+"_frames"] for key in s.LABELS), row["frames"])
            self.assertAlmostEqual(sum(row[key+"_fraction"] for key in s.LABELS), 1)
            for label in s.LABELS:
                self.assertEqual(row[label+"_frames"], sum(t["label"] == label for t in trace))
            joint = sum(t["original_active"] and t["echo_active"] for t in trace)
            resolved = sum(t["coactive"] and ["original"] in t["generator_matches"]
                and ["echo"] in t["generator_matches"] for t in trace)
            self.fields(row, coactive_frames=joint, pair_unresolved_frames=joint-resolved)
        row = self.row(2, 8)
        scene = s.synthesize(self.configs[row["case_id"]])
        for key in ("signal", "original", "echo", "noise"):
            self.assertEqual(row[key+"_sha256"], hashlib.sha256(
                np.asarray(scene[key], dtype="<f8").tobytes()).hexdigest())
        _, _, magnitude = s.spectrogram(scene["signal"])
        self.assertEqual(row["stft_sha256"], s.array_digest(magnitude))
        po, pe = [s.spectrogram(scene[k])[2]**2 for k in ("original", "echo")]
        self.assertAlmostEqual(row["tf_power_overlap"], np.minimum(po/po.sum(), pe/pe.sum()).sum())
        mo, me = po >= po.max()*0.01, pe >= pe.max()*0.01
        self.fields(row, tf_mask_intersection_cells=int(np.count_nonzero(mo & me)),
            tf_mask_union_cells=int(np.count_nonzero(mo | me)))

    def test_zero_delay_observational_equivalence_is_measured(self):
        for witness in s.zero_delay_witnesses():
            self.assertLess(witness["relative_l2_residual"], witness["equivalence_tolerance"])
            row = self.row(0, witness["decay_ms"])
            self.assertEqual(row["signal_sha256"], witness["signal_sha256"])
            scene = s.synthesize(self.configs[row["case_id"]])
            alternative = scene["original"]*(1+0.65*np.exp(
                -np.maximum(scene["times_ms"]-4, 0)/witness["decay_ms"]))+scene["noise"]
            np.testing.assert_allclose(scene["signal"], alternative, atol=1e-14, rtol=0)


class FrozenCliTests(Contracts):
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

    def test_external_cli_real_helpers_and_report_integrity(self):
        fs = MemoryProject()
        before = dict(fs.files)
        with fs, patch.object(s.core, "default_project", side_effect=AssertionError("explicit project ignored")), \
                patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"), \
                patch.object(s.core, "validate_report_input", wraps=s.core.validate_report_input) as membership:
            s.main(self.args(fs))
            membership.assert_called_once_with(fs.root)
        summary = json.loads(fs.files[fs.output/"summary.json"])
        table = fs.files[fs.output/"echo_separation.csv"]
        self.check_report(summary, table)
        for rel, fingerprint in summary["provenance"]["validated_metadata_sha256"].items():
            self.assertEqual(fingerprint, fs.digest(rel))
        self.assertTrue(all(fs.files[path] == data for path, data in before.items()))
        self.assertEqual(set(fs.files)-set(before),
            {fs.output/"summary.json", fs.output/"echo_separation.csv"})
        self.assertEqual(len(fs.writes), 2)
        self.assertTrue(all(path in {fs.root/rel for rel in s.core.IMMUTABLE_FILES
            | {"human_decisions.csv", "review_manifest.json"}} for path in fs.reads))

    def check_report(self, summary, table):
        rows = list(csv.DictReader(io.StringIO(table.decode())))
        self.fields(summary, status="p43n_echo_separation_descriptive_only",
            results_csv_sha256=hashlib.sha256(table).hexdigest())
        self.assertEqual((summary["synthetic_cases"], summary["result_rows"], len(rows)), (48, 48, 48))
        self.assertTrue(summary["unresolved_echo_original_ambiguity"])
        self.assertIn("not_inferred", summary["acoustic_source_identity"])
        for key in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
                "original_annotations_opened", "review_modified", "production_detector_imported_or_executed",
                "automatic_waveform_correction"):
            self.assertIs(summary[key], False)
        provenance = summary["provenance"]
        self.assertEqual((provenance["review_cases"], provenance["source_calibration_wavs"],
            provenance["human_start_flags"]), (20, 5, 12))
        self.assertEqual(set(provenance["case_ids"]), s.core.REVIEW_CASES)
        self.assertFalse(provenance["acoustic_content_hashes_verified"])
        self.assertFalse(summary["method"]["calibration_used_for_synthesis_or_tuning"])
        self.assertFalse(summary["uncertainty"]["independent_trials"])
        self.assertEqual(len(summary["zero_delay_single_source_witnesses"]), 3)
        keys = ("family", "delay_ms", "decay_ms")
        for group in summary["descriptive_groups"]:
            subset = [r for r in self.rows if all(r[k] == group[k] for k in keys)]
            values = [r["pair_unresolved_fraction"] for r in subset]
            metric = group["metrics"]["pair_unresolved_fraction"]
            if values[0] is None:
                self.fields(metric, defined_seeds=0, mean=None)
            else:
                self.fields(metric, defined_seeds=3, seed_min=min(values), seed_max=max(values))
                self.assertAlmostEqual(metric["seed_sd"], float(np.std(values, ddof=1)))
                self.assertAlmostEqual(metric["mean"], float(np.mean(values)))
        for row in rows:
            if row["family"] == "no_echo_control":
                self.fields(row, tf_power_overlap="", pair_unresolved_fraction="")

    def test_hash_tampering_unknown_files_and_duplicate_json_fail_closed(self):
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

    def test_membership_not_forged_from_counts_or_restamped_hashes(self):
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

    def test_unsafe_source_paths_and_symlinks_without_acoustic_reads(self):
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
            fs.aliases[fs.root/rel] = fs.root/"P3"/rel
            self.refused(fs, "redirected source")
        for field in ("wav_sha256", "json_sha256"):
            fs = MemoryProject()
            fs.manifest[0][field] = "bad-digest"
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "unknown calibration source")

    def test_external_project_accepted_new_disjoint_output_required(self):
        fs = MemoryProject()
        with fs:
            self.assertFalse(fs.root.is_relative_to(s.SOURCE_ROOT))
            self.assertEqual(s.core.validate_locations(fs.root, fs.output), (fs.root, fs.output))
            for project, output in ((fs.root, fs.root/"report"), (fs.root, fs.root.parent),
                    (fs.root, s.SOURCE_ROOT/"report"), (s.SOURCE_ROOT/"review", fs.output),
                    (s.SOURCE_ROOT.parent, fs.output), (fs.root, s.SOURCE_ROOT.parent)):
                with self.assertRaises(ValueError):
                    s.core.validate_locations(project, output)
            fs.dirs.add(fs.output)
        self.refused(fs, "NEW external")
        fs = MemoryProject()
        fs.files[fs.output] = b"existing file"
        self.refused(fs, "NEW external")
        fs = MemoryProject()
        fs.aliases[fs.output] = s.SOURCE_ROOT/"report"
        self.refused(fs, "NEW external")

    def test_source_mutation_detected_before_any_output(self):
        fs = MemoryProject()
        def mutate():
            fs.files[fs.root/"human_decisions.csv"] += b"\n"
            return self.rows
        with fs, patch.object(s, "run_suite", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "changed during synthetic"):
                s.main(self.args(fs))
        self.assertEqual(fs.writes, [])
        self.assertNotIn(fs.output, fs.dirs)

    def test_required_output_no_implicit_external_reads(self):
        fs = MemoryProject()
        with fs, patch("sys.stderr", new=io.StringIO()):
            for argv in ([], ["--project", str(fs.root)]):
                with self.assertRaises(SystemExit):
                    s.main(argv)
        self.assertEqual((fs.reads, fs.writes), ([], []))

    def test_runner_default_and_fail_closed(self):
        fs = MemoryProject()
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix)), \
                patch.object(s, "run_suite", return_value=self.rows), patch("builtins.print"), \
                patch.object(s.core, "default_project", wraps=s.core.default_project) as locate:
            s.main(["--output", str(fs.output)])
            locate.assert_called_once_with()
        self.check_report(json.loads(fs.files[fs.output/"summary.json"]),
            fs.files[fs.output/"echo_separation.csv"])
        fs = MemoryProject()
        with fs, patch.object(s.core.sys, "prefix", str(fs.prefix.parent)):
            with self.assertRaisesRegex(ValueError, "supply --project explicitly"):
                s.main(["--output", str(fs.output)])
        self.assertEqual((fs.reads, fs.writes), ([], []))
        self.assertNotIn(fs.output, fs.dirs)

    def test_real_frozen_export_both_cli_forms(self):
        if Path(sys.prefix).resolve().name != ".venv":
            self.skipTest("real frozen-export integration requires the laboratory .venv")
        project = s.core.default_project().resolve()
        provenance, before = s.core.validate_sources(project)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("BATLAB")}
        with tempfile.TemporaryDirectory(prefix="p43n-reports-") as reporting:
            reports = []
            for label, extra in (("explicit", ["--project", str(project)]), ("runner", [])):
                output = Path(reporting)/label
                result = subprocess.run([sys.executable, "-B", "-m",
                    "scripts.p43n_echo_separation", *extra, "--output", str(output)],
                    cwd=s.SOURCE_ROOT, env=env, capture_output=True, text=True, timeout=180)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                self.assertIn("P43N_ECHO_SEPARATION:", result.stdout)
                summary = json.loads((output/"summary.json").read_text(encoding="utf-8"))
                table = (output/"echo_separation.csv").read_bytes()
                self.check_report(summary, table)
                self.assertEqual(summary["provenance"], provenance)
                self.assertEqual({p.name for p in output.iterdir()},
                    {"summary.json", "echo_separation.csv"})
                reports.append((summary, table))
            self.assertEqual(*reports)
        self.assertEqual(s.core.validate_sources(project), (provenance, before))

    def test_portable_dependency_closure_and_combined_size(self):
        pending, seen = ["scripts.p43n_echo_separation"], set()
        permitted = {"scripts.p43n_echo_separation", "scripts.p43l_synthetic_decoys",
            "scripts.p43d_v4_review_report", "scripts.p43a_review_audit"}
        while pending:
            module = pending.pop()
            if module in seen:
                continue
            seen.add(module)
            self.assertIn(module, permitted)
            path = s.SOURCE_ROOT/(module.replace(".", "/")+".py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                for item in node.names:
                    name = item.name if isinstance(node, ast.Import) else node.module
                    if name == "scripts":
                        name += "."+item.name
                    if name.startswith("scripts."):
                        pending.append(name)
                    else:
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names
                            | {"numpy", "__future__"})
        self.assertEqual(seen, permitted)
        files = (s.SOURCE_ROOT/"scripts/p43n_echo_separation.py", Path(__file__))
        self.assertLessEqual(sum(path.stat().st_size for path in files), 45000)


if __name__ == "__main__":
    unittest.main()
