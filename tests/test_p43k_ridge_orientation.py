"""In-memory scientific/security contracts; real validators, synthetic exports.

No real review/P3 access, temporary directories or report files.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from scripts import p43k_ridge_orientation as k
from scripts.p43d_v4_review_report import BASE_COLUMNS, V4_COLUMNS
from scripts.p43f_v4_start_acoustic import local_power_db, spectrogram_window

SR = 384000
REAL_SOUND_FILE = sf.SoundFile


def track(frequency=80.0, slope=0.0, curvature=0.0, centre=12.0,
          start=8.0, end=16.0):
    ts = np.linspace(start, end, 81)
    return {"points": [{"t_ms": float(t), "f_khz": float(
        frequency + slope*(t-centre) + 0.5*curvature*(t-centre)**2)} for t in ts]}


def signal(frequency=80.0, slope=0.0, curvature=0.0, centre=12.0,
           harmonic=False):
    x = np.arange(int(SR*0.025)) / SR * 1000 - centre
    phase = 2*np.pi*(frequency*x + 0.5*slope*x*x + curvature*x**3/6)
    y = 0.6*np.sin(phase)
    if harmonic:
        y += 0.3*np.sin(2*phase)
    return y + np.random.default_rng(k.SYNTHETIC_SEED).normal(0, 1e-5, len(x))


def observation(raw, y, at=12):
    f, t, z = spectrogram_window(y, SR, 0)
    return k.ridge_observation(k._track(raw, "synthetic"), f, t, z, at)


def csv_bytes(rows, columns):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


class ReportBuffer(io.StringIO):
    def __init__(self, fixture, path, encoding):
        super().__init__(newline="")
        self.fixture, self.path, self.encoding_name = fixture, path, encoding

    def close(self):
        if not self.closed:
            self.fixture.files[self.path] = self.getvalue().encode(self.encoding_name)
        super().close()


class MemoryProject:
    """An external-looking P4.3b fixture without touching external storage."""
    def __init__(self):
        base = k.SOURCE_ROOT.parent / "p43k_virtual_only"
        self.root = base / ("p43b-positive-paired-review-" + k.REVIEW_RUN)
        self.output = base / "new_report"
        self.files, self.dirs, self.aliases = {}, set(), {}
        self.reads, self.writes, self.audio_reads = [], [], []
        self.manifest, self.cases, self.decisions = [], [], []
        pcm = io.BytesIO()
        sf.write(pcm, signal(90, -1), SR, format="WAV", subtype="PCM_16")
        wav_bytes = pcm.getvalue()
        for group in range(5):
            wav = f"calibration/wav/W{group}/sample.wav"
            annotation = f"calibration/annotations/W{group}.json"
            self.put("analyser_workspace/" + wav, wav_bytes)
            chirps = []
            for offset in range(4):
                number = 55 + 4*group + offset
                key = f"p42g_{number:03d}"
                case = {
                    "case_id": key, "queue": "duration_p42g",
                    "review_category": "positive_preserved_near_boundary",
                    "pair_replay_verified": True,
                    "review_visualization_mode": "pinned_v4_manual_pair_only",
                    "workspace_wav": wav, "manual_chirp_id": str(number),
                    "paired_v4_chirp_id": str(number+100),
                    "review_navigation_chirp_id": str(number),
                    "original_v4_candidate_index": offset,
                }
                self.cases.append(case)
                self.put_json(f"cases/{key}.json", case)
                manual = dict(track(90, -1, centre=10, start=2, end=18),
                              chirp_id=number, source="manual", status="validated")
                auto = dict(track(90, 1 if number < 67 else -1,
                                  centre=10, start=2, end=18),
                            chirp_id=number+100, source="automatic", status="draft",
                            review_only_predicted_v4_trajectory=True,
                            not_a_ground_truth_chirp=True, not_manually_validated=True,
                            review_pair_case_id=key, matched_manual_chirp_id=str(number),
                            original_v4_candidate_index=offset)
                chirps.extend((manual, auto))
                initial = dict.fromkeys((*BASE_COLUMNS, *V4_COLUMNS), "")
                initial.update(case_id=key, queue="duration_p42g", revision="0")
                human = dict(initial, revision="1", signal_classification="true_chirp",
                             annotation_assessment="correct", confidence="high",
                             notes="Synthetic fixture", reviewer="Synthetic human",
                             reviewed_utc="2026-11-25T00:00:00Z",
                             v4_tracking_status="issues" if number < 67 else "correct",
                             v4_tracking_flags="freq_start" if number < 67 else "")
                self.decisions.extend((initial, human))
            self.put_json("analyser_workspace/" + annotation,
                          {"files": {"sample.wav": {"chirps": chirps}}})
            self.manifest.append({
                "partition": "calibration", "dataset_wav": wav,
                "dataset_json": annotation,
                "wav_sha256": self.digest("analyser_workspace/" + wav),
                "json_sha256": self.digest("analyser_workspace/" + annotation),
            })
        self.put_json("review_cases.json", self.cases)
        self.write_manifest()
        self.write_decisions()
        self.put("duration_p42g.analyser.csv", csv_bytes([{
            "case_id": c["case_id"], "partition": "calibration",
            "chirp_id": c["manual_chirp_id"], "wav": c["workspace_wav"],
            "annotation": self.manifest[i//4]["dataset_json"],
        } for i, c in enumerate(self.cases)],
            ("case_id", "partition", "chirp_id", "wav", "annotation")))
        self.index = {
            "schema": "scientific_error_review_v1", "cohort": "development",
            "status": "complete", "queue": "duration_p42g", "cases": 20,
            "review_only_paired_v4_manual": True,
            "source_review_run": "45011988126",
            "source_human_review_audit_run": "45014701333",
            "scientific_calculations_executed": False,
            "files": {r: self.digest(r) for r in k.IMMUTABLE_FILES},
        }
        self.put_json("review_manifest.json", self.index)

    def put(self, rel, data):
        path = self.root / rel
        self.files[path] = data
        self.dirs.update(path.parents)

    def put_json(self, rel, data):
        self.put(rel, json.dumps(data).encode("utf-8"))

    def digest(self, rel):
        return hashlib.sha256(self.files[self.root / rel]).hexdigest()

    def write_manifest(self):
        self.put("analyser_workspace/manifest.csv",
                 csv_bytes(self.manifest, k.MANIFEST_COLUMNS))

    def write_decisions(self):
        self.put("human_decisions.csv", csv_bytes(self.decisions, (*BASE_COLUMNS, *V4_COLUMNS)))

    def restamp(self, rel):
        self.index["files"][rel] = self.digest(rel)
        self.put_json("review_manifest.json", self.index)

    def restamp_snapshot(self, row):
        row["json_sha256"] = self.digest("analyser_workspace/" + row["dataset_json"])
        self.write_manifest()
        self.restamp("analyser_workspace/manifest.csv")

    def resolve(self, path):
        path = Path(os.path.abspath(path))
        for source, target in self.aliases.items():
            if path.is_relative_to(source):
                return target / path.relative_to(source)
        return path

    def open(self, path, mode="r", buffering=-1, encoding=None, errors=None, newline=None):
        if mode in ("r", "rb"):
            self.reads.append(path)
            if path not in self.files:
                raise AssertionError("unapproved or nonexistent input read: " + str(path))
            data = self.files[path]
            return io.BytesIO(data) if "b" in mode else io.StringIO(
                data.decode(encoding or "utf-8"), newline=newline)
        if mode != "w" or not path.is_relative_to(self.output):
            raise AssertionError("unexpected write: " + str(path))
        self.writes.append(path)
        return ReportBuffer(self, path, encoding or "utf-8")

    def write_text(self, path, data, encoding=None, errors=None, newline=None):
        with self.open(path, "w", encoding=encoding, newline=newline) as stream:
            return stream.write(data)

    def mkdir(self, path, mode=0o777, parents=False, exist_ok=False):
        if path != self.output or (path in self.dirs and not exist_ok):
            raise AssertionError("unexpected mkdir: " + str(path))
        self.dirs.add(path)

    def audio(self, path, mode="r"):
        if mode != "r" or path not in self.files or path.suffix != ".wav":
            raise AssertionError("unapproved WAV decode")
        self.audio_reads.append(path)
        return REAL_SOUND_FILE(io.BytesIO(self.files[path]), mode="r")

    def __enter__(self):
        self.stack = ExitStack()
        fixture = self
        replacements = {
            "resolve": lambda p, strict=False: fixture.resolve(p),
            "exists": lambda p: p in fixture.files or p in fixture.dirs,
            "is_dir": lambda p: p in fixture.dirs,
            "is_file": lambda p: p in fixture.files,
            "open": lambda p, *a, **kw: fixture.open(p, *a, **kw),
            "read_text": lambda p, encoding=None, errors=None: fixture.files[p].decode(
                encoding or "utf-8"),
            "write_text": lambda p, *a, **kw: fixture.write_text(p, *a, **kw),
            "mkdir": lambda p, *a, **kw: fixture.mkdir(p, *a, **kw),
        }
        for name, replacement in replacements.items():
            self.stack.enter_context(patch.object(Path, name, replacement))
        self.stack.enter_context(patch("soundfile.SoundFile", side_effect=self.audio))
        return self

    def __exit__(self, *args):
        self.stack.__exit__(*args)


class OrientationScienceTests(unittest.TestCase):
    def test_opposite_slope_at_identical_brightness_is_rejected(self):
        y = signal(slope=3)
        correct, reason = observation(track(slope=3), y)
        wrong, _ = observation(track(slope=-3), y)
        self.assertIsNone(reason)
        self.assertTrue(correct["joint_supported"])
        self.assertFalse(wrong["orientation_supported"])
        self.assertGreater(wrong["angle_error_deg"], 130)
        self.assertAlmostEqual(correct["observed_slope_khz_ms"], 3, delta=0.15)
        f, t, z = spectrogram_window(y, SR, 0)
        # Both curves cross at identical brightness.
        self.assertGreater(local_power_db(f, t, z, 12, 80)[1], 6)
        self.assertAlmostEqual(correct["fit_rms_khz"], wrong["fit_rms_khz"])

    def test_curvature_detected_when_centre_and_tangent_agree(self):
        y = signal(curvature=2)
        correct, reason = observation(track(curvature=2, start=10, end=14), y)
        wrong, _ = observation(track(curvature=-2, start=10, end=14), y)
        self.assertIsNone(reason)
        self.assertTrue(correct["joint_supported"])
        self.assertAlmostEqual(correct["observed_curvature_khz_ms2"], 2, delta=0.7)
        self.assertTrue(wrong["orientation_supported"])
        self.assertFalse(wrong["curvature_supported"])
        self.assertFalse(wrong["joint_supported"])

    def test_harmonic_is_supported_without_fundamental_adjudication(self):
        y = signal(45, -1, harmonic=True)
        fundamental, _ = observation(track(45, -1), y)
        harmonic, _ = observation(track(90, -2), y)
        self.assertTrue(fundamental["joint_supported"])
        self.assertTrue(harmonic["joint_supported"])
        self.assertAlmostEqual(harmonic["observed_slope_khz_ms"],
                               2*fundamental["observed_slope_khz_ms"], delta=0.15)

    def test_delayed_echo_has_supported_orientation_too(self):
        ms = np.arange(int(SR*0.025)) / SR * 1000
        def pulse(at):
            x = at - 7
            return 0.6*np.sin(2*np.pi*(80*x-x*x)) * ((at >= 4) & (at <= 10))
        y = pulse(ms) + 0.5*pulse(ms-8)
        original, _ = observation(track(80, -2, centre=7, start=4, end=10), y, 7)
        echo, reason = observation(track(80, -2, centre=15, start=12, end=18), y, 15)
        self.assertIsNone(reason)
        self.assertTrue(original["joint_supported"])
        self.assertTrue(echo["joint_supported"])
        self.assertAlmostEqual(echo["observed_slope_khz_ms"], -2, delta=0.15)

    def test_frequency_offset_requires_position_for_joint_support(self):
        measured, _ = observation(track(85), signal(90))
        self.assertTrue(measured["orientation_supported"])
        self.assertTrue(measured["curvature_supported"])
        self.assertFalse(measured["joint_supported"])
        self.assertAlmostEqual(measured["centre_offset_khz"], 5, delta=0.1)

    def test_competing_ridges_are_unknown(self):
        ms = np.arange(int(SR*0.025)) / SR * 1000
        y = np.sin(2*np.pi*80*ms) + np.sin(2*np.pi*85*ms)
        measured, reason = observation(track(82.5), y)
        self.assertIsNone(measured)
        self.assertEqual(reason, "ambiguous_peaks")

    def test_missing_fractions_null(self):
        f, t, z = spectrogram_window(np.zeros(int(SR*0.025)), SR, 0)
        evidence = k.paired_orientation(track(), track(), f, t, z)
        for who in ("manual", "v4"):
            for region in k.REGIONS:
                self.assertEqual(evidence[f"{who}_{region}_observed"], 0)
                self.assertEqual(evidence[f"{who}_{region}_unknown"], 13)
                self.assertIsNone(evidence[f"{who}_{region}_joint_supported_fraction"])
        self.assertEqual(evidence["interpretation"], "unresolved")
        self.assertIsNone(evidence["start_paired_joint_support_difference_v4_minus_manual"])
        self.assertEqual(evidence["manual_longest_joint_run"], 0)

    def test_paired_denominators_do_not_impute_missing_v4(self):
        y = signal(slope=1)
        f, t, z = spectrogram_window(y, SR, 0)
        manual = track(slope=1)
        auto = track(slope=1, start=13, end=16)
        evidence = k.paired_orientation(manual, auto, f, t, z)
        self.assertGreater(evidence["manual_start_observed"], 0)
        self.assertEqual(evidence["v4_start_observed"], 0)
        self.assertEqual(evidence["start_paired_observed"], 0)
        self.assertIsNone(evidence["v4_start_joint_supported_fraction"])
        self.assertEqual(evidence["interpretation"], "unresolved")

    def test_paired_crossing_tracks(self):
        f, t, z = spectrogram_window(signal(slope=1), SR, 0)
        evidence = k.paired_orientation(track(slope=1), track(slope=-1), f, t, z)
        self.assertGreaterEqual(evidence["start_paired_observed"], 3)
        self.assertLess(evidence["start_paired_joint_support_difference_v4_minus_manual"], -0.25)
        self.assertEqual(evidence["interpretation"],
                         "manual_start_more_orientation_curvature_supported")

    def test_frame_order_matters_even_with_same_frame_peaks(self):
        f, t, z = spectrogram_window(signal(slope=3), SR, 0)
        mid = int(np.argmin(abs(t-0.012)))
        indices = np.arange(mid-4, mid+5)
        shuffled = z.copy()
        shuffled[:, indices] = z[:, indices[[0, 8, 1, 7, 4, 6, 2, 5, 3]]]
        measured, reason = k.ridge_observation(k._track(track(slope=3), "test"),
                                             f, t, shuffled, 12)
        self.assertIsNone(measured)
        self.assertEqual(reason, "nonquadratic_patch")

class FrozenReadOnlyTests(unittest.TestCase):
    def test_combined_source_size_limit(self):
        paths = (k.SOURCE_ROOT / "scripts/p43k_ridge_orientation.py", Path(__file__))
        self.assertLessEqual(sum(p.stat().st_size for p in paths), 45000)

    def test_full_external_cli_and_read_only_helpers(self):
        fixture = MemoryProject()
        before = dict(fixture.files)
        with fixture, patch("builtins.print"):
            k.main(["--project", str(fixture.root), "--output", str(fixture.output)])
        report = json.loads(fixture.files[fixture.output / "summary.json"])
        rows = list(csv.DictReader(io.StringIO(
            fixture.files[fixture.output / "ridge_orientation.csv"].decode("utf-8-sig"))))
        self.assertEqual(report["status"], "p43k_orientation_descriptive_only")
        self.assertEqual((report["review_cases"], report["source_calibration_wavs"],
                          report["human_start_flags"]), (20, 5, 12))
        self.assertEqual(len(rows), 20)
        self.assertEqual({r["case_id"] for r in rows}, k.REVIEW_CASES)
        self.assertEqual(len({r["wav_group"] for r in rows}), 5)
        self.assertEqual(sum(r["human_freq_start_flag"] == "True" for r in rows), 12)
        self.assertEqual(sum(report["interpretations_among_flagged"].values()), 12)
        for name in ("p3_opened", "v4_modified", "review_modified", "scientific_merge_authorized"):
            self.assertIs(report[name], False)
        self.assertEqual(report["decision_csv_sha256"], fixture.digest("human_decisions.csv"))
        self.assertEqual(len(fixture.audio_reads), 5)
        self.assertEqual(len(fixture.writes), 2)
        self.assertTrue(all(fixture.files[p] == b for p, b in before.items()))
        self.assertEqual(set(fixture.files) - set(before),
                         {fixture.output / "summary.json", fixture.output / "ridge_orientation.csv"})
        self.assertTrue(any("harmonic or echo" in line for line in report["limits"]))
        for counts in report["observation_totals"].values():
            self.assertEqual(counts["observed"] + counts["unknown"], 20*13)

    def refused(self, fixture, message):
        with fixture:
            with self.assertRaisesRegex(ValueError, message):
                k.main(["--project", str(fixture.root), "--output", str(fixture.output)])
        self.assertFalse(fixture.writes)
        self.assertFalse(fixture.audio_reads)

    def test_unknown_index_file_not_opened(self):
        fixture = MemoryProject()
        fixture.index["files"]["P3/sealed.wav"] = "0"*64
        fixture.put_json("review_manifest.json", fixture.index)
        self.refused(fixture, "unknown or missing immutable source")
        self.assertFalse(any("P3" in p.parts for p in fixture.reads))

    def test_immutable_and_calibration_hash_tampering_rejected(self):
        for rel in ("review_cases.json", "analyser_workspace/manifest.csv",
                    "analyser_workspace/calibration/wav/W0/sample.wav",
                    "analyser_workspace/calibration/annotations/W0.json"):
            with self.subTest(rel=rel):
                fixture = MemoryProject()
                fixture.files[fixture.root / rel] += b" "
                self.refused(fixture, "hash changed|immutable review metadata")

    def test_unsafe_and_foreign_manifest_sources(self):
        for bad in ("../P3/sealed.wav", "/P3/sealed.wav", "C:/P3/sealed.wav",
                    "calibration/wav/../../../P3/sealed.wav",
                    "calibration/wav/./sample.wav", "calibration/wav//sample.wav",
                    "calibration\\wav\\sample.wav", "test/wav/sample.wav",
                    "calibration/wav/foreign.wav"):
            with self.subTest(path=bad):
                fixture = MemoryProject()
                fixture.manifest[0]["dataset_wav"] = bad
                fixture.write_manifest()
                fixture.restamp("analyser_workspace/manifest.csv")
                self.refused(fixture, "source file|unsafe path|five pinned")

    def test_redirected_approved_sources_rejected(self):
        for rel in ("review_manifest.json", "human_decisions.csv", "cases",
                    "analyser_workspace/calibration/wav/W0"):
            with self.subTest(path=rel):
                fixture = MemoryProject()
                fixture.aliases[fixture.root / rel] = fixture.root / "P3" / rel
                self.refused(fixture, "redirected source")

    def test_pinned_pair_identity_checked_by_existing_helper(self):
        fixture = MemoryProject()
        row = fixture.manifest[0]
        rel = "analyser_workspace/" + row["dataset_json"]
        doc = json.loads(fixture.files[fixture.root / rel])
        doc["files"]["sample.wav"]["chirps"][1]["matched_manual_chirp_id"] = "999"
        fixture.put_json(rel, doc)
        fixture.restamp_snapshot(row)
        self.refused(fixture, "pairing compromised")

    def test_decision_history_and_flags(self):
        fixture = MemoryProject()
        fixture.decisions.append(dict(fixture.decisions[-1]))
        fixture.write_decisions()
        self.refused(fixture, "revision")
        fixture = MemoryProject()
        fixture.decisions[1].update(v4_tracking_status="correct", v4_tracking_flags="")
        fixture.write_decisions()
        self.refused(fixture, "twelve")
        fixture = MemoryProject()
        fixture.decisions[1].update(v4_tracking_status="", v4_tracking_flags="")
        fixture.write_decisions()
        self.refused(fixture, "unknown V4 quality")

    def test_external_project_accepted_and_output_boundaries_enforced(self):
        fixture = MemoryProject()
        with fixture:
            self.assertEqual(k.validate_locations(fixture.root, fixture.output),
                             (fixture.root, fixture.output))
            for project, output in (
                (fixture.root, fixture.root / "new_report"),
                (fixture.root, fixture.root.parent),
                (fixture.root, k.SOURCE_ROOT / "new_report"),
                (k.SOURCE_ROOT / "review", fixture.output),
                (k.SOURCE_ROOT.parent, fixture.output),
                (fixture.root, k.SOURCE_ROOT.parent),
            ):
                with self.subTest(project=project, output=output):
                    with self.assertRaises(ValueError):
                        k.validate_locations(project, output)
            fixture.dirs.add(fixture.output)
            with self.assertRaisesRegex(ValueError, "NEW external"):
                k.validate_locations(fixture.root, fixture.output)
            fixture.dirs.remove(fixture.output)
            fixture.aliases[fixture.output] = k.SOURCE_ROOT / "report"
            with self.assertRaises(ValueError):
                k.validate_locations(fixture.root, fixture.output)


if __name__ == "__main__":
    unittest.main()
