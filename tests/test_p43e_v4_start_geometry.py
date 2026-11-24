"""P4.3e geometric readout contracts using synthetic P4.3b files only.

No physical WAV decode, detector replay, production/V4 edits, or P3.
"""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.p43a_review_audit import sha256
from scripts.p43e_v4_start_geometry import (
    _exact_chirp, _track, build_report, paired_case_geometry,
    track_geometry,
)
from test_p43d_v4_review_report import build_fixture, write_csv


def _chirp(chirp_id, source, points, case=None, manual_id=None, candidate_index=1):
    result = {
        "chirp_id": chirp_id,
        "source": source,
        "status": "validated" if source == "manual" else "draft",
        "points": [{"t_ms": t, "f_khz": f} for t, f in points],
    }
    if source == "automatic":
        result.update({
            "review_only_predicted_v4_trajectory": True,
            "not_a_ground_truth_chirp": True,
            "not_manually_validated": True,
            "review_pair_case_id": case,
            "matched_manual_chirp_id": str(manual_id),
            "original_v4_candidate_index": candidate_index,
        })
    return result


def _populate_geometry_fixture(temp, scored=20):
    root = build_fixture(temp, scored=scored)
    workspace = root/"analyser_workspace"
    cases = json.loads((root/"review_cases.json").read_text(encoding="utf-8"))
    for case in cases:
        # Real P4.3b cases contain the exact pinned V4 candidate ordinal.
        case["original_v4_candidate_index"] = 1
        (root/"cases"/f'{case["case_id"]}.json').write_text(
            json.dumps(case), encoding="utf-8")
    (root/"review_cases.json").write_text(json.dumps(cases), encoding="utf-8")
    by_wav = {}
    for case in cases:
        by_wav.setdefault(case["workspace_wav"], []).append(case)
    manifest_path = workspace/"manifest.csv"
    with manifest_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        manifest = list(reader)
        columns = reader.fieldnames
    for row in manifest:
        wav = row["dataset_wav"]
        chirps = []
        for case in by_wav[wav]:
            n = int(case["manual_chirp_id"])
            base = [(1.0, 100.0), (2.0, 90.0), (3.0, 80.0), (4.0, 70.0)]
            if n % 3 == 0:
                # Human flags only these as V4 issue cases in the fixture.
                auto = [(1.0, 115.0), (2.0, 105.0), (3.0, 81.0), (4.0, 70.0)]
            else:
                auto = base
            chirps.append(_chirp(n, "manual", base))
            chirps.append(_chirp(n + 100, "automatic", auto, case["case_id"],
                                 manual_id=n, candidate_index=case.get(
                                     "original_v4_candidate_index", 1)))
        snap = workspace / row["dataset_json"]
        snap.write_text(json.dumps({
            "files": {Path(wav).name: {"chirps": chirps}}
        }), encoding="utf-8")
        row["json_sha256"] = sha256(snap)
    write_csv(manifest_path, manifest, columns)
    provenance_path = root/"review_manifest.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    provenance["files"]["analyser_workspace/manifest.csv"] = sha256(manifest_path)
    provenance["files"]["review_cases.json"] = sha256(root/"review_cases.json")
    for case in cases:
        rel = f'cases/{case["case_id"]}.json'
        provenance["files"][rel] = sha256(root/rel)
    provenance_path.write_text(json.dumps(provenance), encoding="utf-8")
    return root, by_wav, manifest


class InterpolatedGeometryContracts(unittest.TestCase):
    def test_equal_tracks_zero_signed_frequency_error(self):
        samples = [(1, 105), (2, 95), (3, 85), (4, 75)]
        result = track_geometry(_chirp(1, "manual", samples),
                                _chirp(2, "automatic", samples))
        self.assertEqual(result["signed_start_offset_khz"], 0.0)
        self.assertEqual(result["signed_middle_offset_khz"], 0.0)
        self.assertEqual(result["signed_end_offset_khz"], 0.0)
        self.assertEqual(result["overlap_duration_ms"], 3)
        self.assertEqual(result["manual_duration_covered_fraction"], 1)
        self.assertEqual(result["start_sample_count"], 13)
        self.assertFalse(result["start_ratio_compatible_with_2_to_1"])
        self.assertFalse(result["start_localized_offset_compatible"])

    def test_harmonic_compatible_ratio_is_not_assumed_true_harmonic(self):
        manual = [(0, 160), (4, 120)]
        auto = [(0, 80), (4, 60)]
        result = track_geometry(_chirp(1, "manual", manual),
                                _chirp(2, "automatic", auto))
        self.assertTrue(result["start_ratio_compatible_with_2_to_1"])
        self.assertEqual(result["start_v4_to_manual_frequency_ratio"], 0.5)
        self.assertLess(result["signed_start_offset_khz"], 0)

    def test_localized_beginning_mismatch_distinguished_from_global(self):
        manual = [(0, 100), (1, 90), (2, 80), (3, 70), (4, 60)]
        auto = [(0, 120), (1, 110), (2, 80), (3, 70), (4, 60)]
        res = track_geometry(_chirp(1, "manual", manual),
                             _chirp(2, "automatic", auto))
        self.assertTrue(res["start_localized_offset_compatible"])
        self.assertGreater(res["signed_start_offset_khz"],
                           res["signed_middle_offset_khz"])
        global_auto = [(t, f+15) for t, f in manual]
        all_track = track_geometry(_chirp(1,"manual",manual),
                                   _chirp(2,"automatic",global_auto))
        self.assertFalse(all_track["start_localized_offset_compatible"])

    def test_delayed_start_is_unobserved_not_zero_or_extrapolated(self):
        manual = [(0, 100), (4, 60)]
        auto = [(2, 80), (4, 60)]
        res = track_geometry(_chirp(1, "manual", manual),
                             _chirp(2, "automatic", auto))
        self.assertEqual(res["start_sample_count"], 0)
        self.assertIsNone(res["signed_start_offset_khz"])
        self.assertIsNone(res["start_v4_to_manual_frequency_ratio"])
        self.assertEqual(res["v4_start_minus_manual_start_ms"], 2)
        self.assertEqual(res["manual_duration_covered_fraction"], 0.5)
        self.assertEqual(res["middle_sample_count"], 8)

    def test_nonoverlapping_pair_retains_signed_temporal_lag(self):
        result = track_geometry(
            _chirp(1, "manual", [(0, 80), (1, 70)]),
            _chirp(2, "automatic", [(2, 70), (3, 50)]))
        self.assertEqual(result["overlap_duration_ms"], 0)
        self.assertIsNone(result["signed_start_offset_khz"])
        self.assertEqual(result["v4_start_minus_manual_start_ms"], 2)

    def test_reject_duplicate_timestamps_and_nonfinite_points(self):
        for points in ([(0, 80), (0, 70)],
                       [(1, 80), (0, 70)],
                       [(0, 80), (1, float("nan"))]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                _track(_chirp(1, "manual", points), "manual")

    def test_reject_wrong_pinned_automatic_identity(self):
        auto = _chirp(100, "automatic", [(0,90),(1,80)],
                      case="p42g_999", manual_id=5)
        with self.assertRaisesRegex(ValueError, "pinned"):
            _exact_chirp([auto],100,"automatic","p42g_056")

    def test_readonly_report_resolves_all_20_pinned_pairs(self):
        with tempfile.TemporaryDirectory() as temp:
            root, wavs, _ = _populate_geometry_fixture(temp)
            initial = (root/"human_decisions.csv").read_bytes()
            report, case_rows = build_report(root)
            self.assertEqual(report["status"], "p43e_v4_start_geometry_readonly")
            self.assertEqual(report["review_cases"], 20)
            self.assertEqual(report["source_calibration_wavs"], 5)
            self.assertEqual(len(case_rows), 20)
            self.assertEqual(report["v4_status_counts"],
                             {"correct": 7, "issues": 6, "undetermined": 7})
            self.assertEqual(report["geometry"]["flagged_frequency_start_cases"], 6)
            self.assertEqual(report["geometry"]
                             ["flagged_start_localized_offset_compatible"], 6)
            self.assertEqual(sum(r["case_count"] for r in
                                 report["anonymized_wav_clusters"]),20)
            self.assertFalse(report["p3_independent_test_opened"])
            self.assertFalse(report["production_merge_authorized"])
            self.assertEqual((root/"human_decisions.csv").read_bytes(), initial)

    def test_stale_copied_json_fingerprint_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root, _, manifest = _populate_geometry_fixture(temp)
            snapshot = root/"analyser_workspace"/manifest[0]["dataset_json"]
            snapshot.write_text("{}",encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"snapshot changed"):
                build_report(root)

    def test_working_json_not_used_to_infer_paired_ground_truth(self):
        with tempfile.TemporaryDirectory() as temp:
            root, _, manifest = _populate_geometry_fixture(temp)
            row = manifest[0]
            working = root/"analyser_workspace"/row["dataset_wav"]
            live_json = working.parent/(Path(row["dataset_json"]).stem+".json")
            live_json.write_text('{"files":{}}',encoding="utf-8")
            report, cases = build_report(root)
            self.assertEqual(len(cases),20)
            self.assertEqual(report["v4_status_counts"]["issues"],6)

    def test_wrong_calibration_pair_id_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root, by_wav, manifest = _populate_geometry_fixture(temp)
            row=manifest[0]
            target=root/"analyser_workspace"/row["dataset_json"]
            data=json.loads(target.read_text())
            wav=Path(row["dataset_wav"]).name
            auto=next(c for c in data["files"][wav]["chirps"]
                      if c.get("source")=="automatic")
            auto["matched_manual_chirp_id"]="98765"
            target.write_text(json.dumps(data),encoding="utf-8")
            row["json_sha256"]=sha256(target)
            manifest_path=root/"analyser_workspace"/"manifest.csv"
            write_csv(manifest_path, manifest, list(manifest[0]))
            index=root/"review_manifest.json"
            info=json.loads(index.read_text())
            info["files"]["analyser_workspace/manifest.csv"]=sha256(manifest_path)
            index.write_text(json.dumps(info))
            with self.assertRaisesRegex(ValueError,"identity mismatch"):
                build_report(root)


if __name__ == "__main__":
    unittest.main()
