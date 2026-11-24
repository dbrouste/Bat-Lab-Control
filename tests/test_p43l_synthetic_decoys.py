"""Synthetic science/security regressions; in-memory unreadable acoustic sentinels."""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts import p43l_synthetic_decoys as s
from scripts.p43d_v4_review_report import V4_COLUMNS


def csv_bytes(rows, columns):
    return s.csv_text(rows, columns).encode("utf-8-sig")


class MemoryProject:
    """Record and constrain every read."""
    def __init__(self):
        base = s.SOURCE_ROOT.parent / "p43l_virtual_only"
        self.prefix = base / "Python-Toolbox/Bat-Chirp-Laboratory/.venv"
        self.root = (base / "Python-data/lab-scientific-experiments"
            / ("p43b-positive-paired-review-" + s.REVIEW_RUN))
        self.output = base / "new_report"
        self.files, self.dirs, self.aliases = {}, set(), {}
        self.reads, self.writes, self.cases, self.decisions, self.manifest = [], [], [], [], []
        for group in range(5):
            wav = f"calibration/wav/W{group}/synthetic.wav"
            annotation = f"calibration/annotations/W{group}.json"
            self.put("analyser_workspace/" + wav, b"UNREADABLE WAV SENTINEL")
            self.put("analyser_workspace/" + annotation, b"UNREADABLE ANNOTATION SENTINEL")
            self.manifest.append({"partition": "calibration", "dataset_wav": wav,
                "dataset_json": annotation,
                "wav_sha256": self.digest("analyser_workspace/" + wav),
                "json_sha256": self.digest("analyser_workspace/" + annotation)})
            for offset in range(4):
                number = 55 + 4*group + offset
                key = f"p42g_{number:03d}"
                case = {"case_id": key, "queue": "duration_p42g",
                    "review_category": "positive_preserved_near_boundary",
                    "pair_replay_verified": True,
                    "review_visualization_mode": "pinned_v4_manual_pair_only",
                    "workspace_wav": wav, "manual_chirp_id": str(number),
                    "paired_v4_chirp_id": str(number+100),
                    "review_navigation_chirp_id": str(number)}
                self.cases.append(case)
                self.put_json(f"cases/{key}.json", case)
                initial = dict.fromkeys((*s.BASE_COLUMNS, *V4_COLUMNS), "")
                initial.update(case_id=key, queue="duration_p42g", revision="0")
                human = dict(initial, revision="1", signal_classification="true_chirp",
                    annotation_assessment="correct", confidence="high",
                    notes="In-memory synthetic metadata", reviewer="Synthetic fixture",
                    reviewed_utc="2026-11-25T00:00:00Z",
                    v4_tracking_status="issues" if number < 67 else "correct",
                    v4_tracking_flags="freq_start" if number < 67 else "")
                self.decisions.extend((initial, human))
        self.put_json("review_cases.json", self.cases)
        self.write_manifest()
        self.write_decisions()
        self.queue = [{"case_id": case["case_id"], "partition": "calibration",
            "chirp_id": case["manual_chirp_id"], "wav": case["workspace_wav"],
            "annotation": self.manifest[i//4]["dataset_json"]}
            for i, case in enumerate(self.cases)]
        self.write_queue()
        self.index = {
            "schema": "scientific_error_review_v1", "cohort": "development",
            "status": "complete", "queue": "duration_p42g", "cases": 20,
            "review_only_paired_v4_manual": True, "source_review_run": "45011988126",
            "source_human_review_audit_run": "45014701333",
            "scientific_calculations_executed": False,
            "files": {rel: self.digest(rel) for rel in s.IMMUTABLE_FILES},
        }
        self.put_json("review_manifest.json", self.index)

    def put(self, rel, data):
        path = self.root / rel
        self.files[path] = data
        self.dirs.update(path.parents)

    def put_json(self, rel, value):
        self.put(rel, json.dumps(value).encode())

    def digest(self, rel):
        return hashlib.sha256(self.files[self.root / rel]).hexdigest()

    def restamp(self, rel):
        self.index["files"][rel] = self.digest(rel)
        self.put_json("review_manifest.json", self.index)

    def write_manifest(self):
        self.put("analyser_workspace/manifest.csv", csv_bytes(self.manifest, s.MANIFEST_COLUMNS))

    def write_queue(self):
        self.put("duration_p42g.analyser.csv", csv_bytes(
            self.queue, ("case_id", "partition", "chirp_id", "wav", "annotation")))

    def write_decisions(self):
        self.put("human_decisions.csv", csv_bytes(self.decisions, (*s.BASE_COLUMNS, *V4_COLUMNS)))

    def resolve(self, path):
        path = Path(os.path.abspath(path))
        for source, target in self.aliases.items():
            if path.is_relative_to(source):
                return target / path.relative_to(source)
        return path

    def open(self, path, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
        self.reads.append(path)
        if path not in self.files or path not in {
            self.root / rel for rel in s.IMMUTABLE_FILES | {
            "review_manifest.json", "human_decisions.csv"}
        } or mode not in ("r", "rb"):
            raise AssertionError("unapproved read (including audio/annotations): " + str(path))
        data = self.files[path]
        return io.BytesIO(data) if "b" in mode else io.StringIO(
            data.decode(encoding or "utf-8"), newline=newline)

    def write_text(self, path, data, encoding=None, errors=None, newline=None):
        if path.parent != self.output or self.output not in self.dirs:
            raise AssertionError("unapproved write: " + str(path))
        self.writes.append(path)
        self.files[path] = data.encode(encoding or "utf-8")
        return len(data)

    def mkdir(self, path, mode=0o777, parents=False, exist_ok=False):
        if path != self.output or (path in self.dirs and not exist_ok):
            raise AssertionError("unapproved mkdir: " + str(path))
        self.dirs.add(path)

    def __enter__(self):
        self.stack = ExitStack()
        fs = self
        replacements = {
            "resolve": lambda p, strict=False: fs.resolve(p),
            "exists": lambda p: p in fs.files or p in fs.dirs,
            "is_dir": lambda p: p in fs.dirs,
            "is_file": lambda p: p in fs.files,
            "open": lambda p, *args, **kwargs: fs.open(p, *args, **kwargs),
            "read_text": lambda p, encoding=None, errors=None: fs.open(
            p, encoding=encoding, errors=errors).read(),
            "write_text": lambda p, *args, **kwargs: fs.write_text(p, *args, **kwargs),
            "mkdir": lambda p, *args, **kwargs: fs.mkdir(p, *args, **kwargs),
        }
        for name, replacement in replacements.items():
            self.stack.enter_context(patch.object(Path, name, replacement))
        return self

    def __exit__(self, *args):
        self.stack.__exit__(*args)


class SyntheticScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()

    def row(self, sweep, value, chooser="frame_peak"):
        return next(row for row in self.rows if row["sweep"] == sweep
            and row["feature_value"] == value and row["chooser"] == chooser
            and row["seed"] == s.SEEDS[0])

    def test_fixed_sweeps_and_paired_seeds(self):
        configs = list(s.configurations())
        self.assertEqual(len(configs), 87)
        for sweep, levels in s.SWEEPS:
            subset = [c for c in configs if c["sweep"] == sweep]
            self.assertEqual({(c["feature_value"], c["seed"]) for c in subset},
                set(itertools.product(levels, s.SEEDS)))
            expected = {"harmonic_gain": 0, "echo_gain": 1.5 if sweep == "echo_delay_ms" else 0,
                "echo_delay_ms": 4, "crossing_gain": 0, "tone_gain": 0}
            for config in subset:
                expected[sweep] = config["feature_value"]
                self.assertEqual(config["parameters"], expected)
        baselines = [r for r in self.rows if r["feature_value"] == 0 and r["chooser"] == "frame_peak"]
        self.assertEqual(len({r["signal_sha256"] for r in baselines}), len(s.SEEDS))

    def test_reproducibility_and_trace(self):
        self.assertEqual(s.csv_text(self.rows), s.csv_text(s.run_suite()))
        configs = {c["case_id"]: c for c in s.configurations()}
        self.assertEqual(len(self.rows), 174)
        self.assertEqual(len({(r["case_id"], r["chooser"]) for r in self.rows}), 174)
        for row in self.rows:
            config = configs[row["case_id"]]
            self.assertEqual(row["config_sha256"], s._hash(s._json(config).encode()))
            trace = json.loads(row["frame_trace_json"])
            times = [item["time_ms"] for item in trace]
            path = [item["selected_khz"] for item in trace]
            self.assertEqual(row["selected_path_sha256"], s._hash(s._json(path).encode()))
            derived = s.evaluate(times, path, config["parameters"])
            self.assertEqual(derived, {key: row[key] for key in derived})
            self.assertEqual(sum(row[f"{label}_frames"] for label in s.LABELS), row["frames"])
            self.assertAlmostEqual(sum(row[f"{label}_fraction"] for label in s.LABELS), 1)
        config = configs[self.rows[0]["case_id"]]
        y = s.synthesize(config)
        _, _, magnitude = s.spectrogram(y)
        self.assertEqual(self.rows[0]["signal_sha256"], s._array_hash(y))
        self.assertEqual(self.rows[0]["stft_sha256"], s._array_hash(magnitude))

    def test_clean_chirp_and_harmonic(self):
        for chooser in s.CHOOSERS:
            clean = self.row("harmonic_gain", 0, chooser)
            loud = self.row("harmonic_gain", 2, chooser)
            self.assertEqual(clean["target_fraction"], 1)
            self.assertLess(clean["max_target_error_khz"], 0.15)
            self.assertEqual(loud["decoy_fraction"], 1)
            self.assertEqual(json.loads(loud["decoy_counts_json"]), {"harmonic": loud["frames"]})

    def test_echo_crossings_and_tone(self):
        for chooser in s.CHOOSERS:
            echo = self.row("echo_gain", 2, chooser)
            self.assertGreater(echo["decoy_fraction"], 0.7)
            self.assertIn("echo", json.loads(echo["decoy_counts_json"]))
            crossing = self.row("crossing_gain", 2, chooser)
            self.assertGreater(crossing["decoy_fraction"], 0.75)
            self.assertTrue(set(json.loads(crossing["decoy_counts_json"])) <=
                {"crossing_up_early", "crossing_up_late"})
            tone = self.row("tone_gain", 2, chooser)
            self.assertGreater(tone["decoy_fraction"], 0.8)
            self.assertIn("narrowband", json.loads(tone["decoy_counts_json"]))
        self.assertGreater(self.row("echo_delay_ms", 0.5)["ambiguous_fraction"], 0.9)
        self.assertGreater(self.row("echo_delay_ms", 2)["decoy_fraction"], 0.8)
        scene = s.components(json.loads(self.row("crossing_gain", 2)["parameters_json"]))
        self.assertEqual([c["name"] for c in scene],
            ["target", "crossing_up_early", "crossing_up_late"])

    def test_unknown_off_ridge_and_ambiguity(self):
        config = next(s.configurations())
        times, frequencies, magnitude = s.spectrogram(np.zeros(round(s.SR*s.DURATION_MS/1000)))
        observed = s.candidates(frequencies, magnitude)
        for chooser in s.CHOOSERS:
            result = s.evaluate(times, s.choose_ridge(observed, chooser), config["parameters"])
            self.assertEqual(result["unknown_frames"], len(times))
            self.assertEqual(result["target_fraction"], 0)
            self.assertIsNone(result["median_target_error_khz"])
        result = s.evaluate([14], [130.0], config["parameters"])
        self.assertEqual(result["off_ridge_frames"], 1)
        parameters = dict(config["parameters"], echo_gain=1, echo_delay_ms=0.5)
        result = s.evaluate([14], [50.2], parameters)
        self.assertEqual(result["ambiguous_frames"], 1)
        self.assertEqual(result["target_fraction"], 0)
        self.assertEqual(result["target_near_fraction"], 1)

    def test_dp_bruteforce_and_gaps(self):
        observed = [[(40.0, 25), (50.0, 24)], [(50.0, 25), (40.1, 24)],
            [(40.2, 25), (50.0, 24)]]
        def score(indices):
            return sum(observed[t][index][1] - max(p[1] for p in observed[t])
                for t, index in enumerate(indices)) - s.CONTINUITY_DB_PER_KHZ2 * sum(
                (observed[t][indices[t]][0]-observed[t-1][indices[t-1]][0])**2
                for t in range(1, len(indices)))
        optimum = max(itertools.product(range(2), repeat=3), key=score)
        expected = [observed[t][index][0] for t, index in enumerate(optimum)]
        self.assertEqual(s.choose_ridge(observed, "continuity_dp"), expected)
        self.assertEqual(s.choose_ridge(observed + [[]] + [[(120.0, 25)]], "continuity_dp"),
            expected + [None, 120.0])
        with self.assertRaises(ValueError):
            s.choose_ridge(observed, "production_v4")
        with self.assertRaises(ValueError):
            s.spectrogram(np.full(round(s.SR*s.DURATION_MS/1000), np.nan))


class FrozenReadOnlyTests(unittest.TestCase):
    def refused(self, fs, message, explicit=True):
        with fs, patch.object(s.sys, "prefix", str(fs.prefix)):
            with self.assertRaisesRegex(ValueError, message):
                s.main(self.arguments(fs, explicit))
        self.assertEqual(fs.writes, [])
        self.assertNotIn(fs.output, fs.dirs)

    def test_external_cli_and_real_helpers(self):
        self.check_cli(explicit=True)

    def test_cadence_output_only_cli(self):
        self.check_cli(explicit=False)

    @staticmethod
    def arguments(fs, explicit):
        return (["--project", str(fs.root)] if explicit else []) + ["--output", str(fs.output)]

    def check_cli(self, explicit):
        fs = MemoryProject()
        before = dict(fs.files)
        with fs, patch("builtins.print"), patch.object(
            s.sys, "prefix", str(fs.prefix) if not explicit else "unconfigured"), patch.object(
            s, "validate_report_input", wraps=s.validate_report_input) as helper:
            s.main(self.arguments(fs, explicit))
            helper.assert_called_once_with(fs.root)
        summary = json.loads(fs.files[fs.output / "summary.json"])
        table = fs.files[fs.output / "synthetic_decoys.csv"]
        rows = list(csv.DictReader(io.StringIO(table.decode())))
        self.assertEqual(summary["status"], "p43l_synthetic_decoys_descriptive_only")
        self.assertEqual((summary["synthetic_cases"], summary["result_rows"], len(rows)), (87, 174, 174))
        self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(table).hexdigest())
        for key in ("p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
            "original_annotations_opened", "production_detector_imported_or_executed"):
            self.assertIs(summary[key], False)
        provenance = summary["provenance"]
        self.assertEqual((provenance["review_cases"], provenance["source_calibration_wavs"],
            provenance["human_start_flags"]), (20, 5, 12))
        self.assertEqual(set(provenance["case_ids"]), s.REVIEW_CASES)
        self.assertFalse(provenance["acoustic_content_hashes_verified"])
        for rel, digest in provenance["validated_metadata_sha256"].items():
            self.assertEqual(digest, fs.digest(rel))
        self.assertTrue(all(fs.files[path] == data for path, data in before.items()))
        self.assertEqual(set(fs.files)-set(before),
            {fs.output / "summary.json", fs.output / "synthetic_decoys.csv"})
        self.assertEqual(len(fs.writes), 2)
        for group in summary["counts_by_sweep_and_chooser"]:
            subset = [row for row in rows if row["sweep"] == group["sweep"]
                and row["chooser"] == group["chooser"]]
            self.assertEqual(group["rows"], len(subset))
            for field in ("frames", *(f"{label}_frames" for label in s.LABELS)):
                self.assertEqual(group[field], sum(int(row[field]) for row in subset))
        self.assertTrue(any("does not test the actual V4" in line for line in summary["limits"]))

    def test_default_project_fails_closed(self):
        fs = MemoryProject()
        fs.dirs.remove(fs.root)
        self.refused(fs, "only the frozen", explicit=False)
        fs = MemoryProject()
        fs.files[fs.root / "review_cases.json"] += b" "
        self.refused(fs, "metadata hash changed", explicit=False)
        with patch.object(s.sys, "prefix", str(s.SOURCE_ROOT)):
            with self.assertRaisesRegex(ValueError, "supply --project"):
                s.main(["--output", str(fs.output)])

    def test_unknown_index_sources(self):
        for extra in ("P3/sealed.wav", "../outside.json", "arbitrary.json"):
            fs = MemoryProject()
            fs.index["files"][extra] = "0"*64
            fs.put_json("review_manifest.json", fs.index)
            self.refused(fs, "unknown or missing immutable")
            self.assertEqual(set(fs.reads), {fs.root / "review_manifest.json"})

    def test_metadata_hashes_and_declared_digests(self):
        for rel in ("review_cases.json", "cases/p42g_055.json",
            "analyser_workspace/manifest.csv", "duration_p42g.analyser.csv"):
            fs = MemoryProject()
            fs.files[fs.root / rel] += b" "
            self.refused(fs, "metadata hash changed")
        for field in ("wav_sha256", "json_sha256"):
            fs = MemoryProject()
            fs.manifest[0][field] = "not-a-hash"
            fs.write_manifest()
            fs.restamp("analyser_workspace/manifest.csv")
            self.refused(fs, "unknown calibration source")

    def test_paths_and_redirects(self):
        bad_paths = ("../P3/secret.wav", "/P3/secret.wav", "C:/P3/secret.wav",
            "calibration/wav/../../../P3/secret.wav", "calibration/wav/./x.wav",
            "calibration/wav//x.wav", "calibration\\wav\\x.wav",
            "calibration/wav/x.wav:stream", "test/wav/x.wav",
            "calibration/wav/foreign.wav")
        for bad in bad_paths:
            with self.subTest(path=bad):
                fs = MemoryProject()
                fs.manifest[0]["dataset_wav"] = bad
                fs.write_manifest()
                fs.restamp("analyser_workspace/manifest.csv")
                self.refused(fs, "source|unsafe path")
        for rel in ("review_manifest.json", "cases", "human_decisions.csv",
            "analyser_workspace/calibration/wav/W0",
            "analyser_workspace/calibration/annotations/W0.json"):
            fs = MemoryProject()
            fs.aliases[fs.root / rel] = fs.root / "P3" / rel
            self.refused(fs, "redirected source")

    def test_membership_pairs_and_history(self):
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

    def test_duplicate_keys_and_mutation(self):
        fs = MemoryProject()
        fs.put("review_manifest.json", b'{"files":{},"files":{}}')
        self.refused(fs, "duplicate JSON key")
        fs = MemoryProject()
        def mutate_after_validation():
            fs.files[fs.root / "human_decisions.csv"] += b"\n"
            return []
        with patch.object(s, "run_suite", side_effect=mutate_after_validation):
            self.refused(fs, "changed during synthetic")

    def test_external_locations(self):
        fs = MemoryProject()
        with fs:
            self.assertEqual(s.validate_locations(fs.root, fs.output),
                (fs.root, fs.output))
            for project, output in ((fs.root, fs.root / "report"),
                (fs.root, fs.root.parent),
                (fs.root, s.SOURCE_ROOT / "report"),
                (s.SOURCE_ROOT / "review", fs.output),
                (s.SOURCE_ROOT.parent, fs.output),
                (fs.root, s.SOURCE_ROOT.parent)):
                with self.assertRaises(ValueError):
                    s.validate_locations(project, output)
            fs.dirs.add(fs.output)
            with self.assertRaisesRegex(ValueError, "NEW external"):
                s.validate_locations(fs.root, fs.output)
            fs.dirs.remove(fs.output)
            fs.aliases[fs.output] = s.SOURCE_ROOT / "report"
            with self.assertRaises(ValueError):
                s.validate_locations(fs.root, fs.output)

    def test_size_limit(self):
        self.assertLessEqual(sum(path.stat().st_size for path in (
            s.SOURCE_ROOT / "scripts/p43l_synthetic_decoys.py", Path(__file__))), 45000)


if __name__ == "__main__":
    unittest.main()
