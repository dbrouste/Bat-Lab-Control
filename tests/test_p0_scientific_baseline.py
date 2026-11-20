"""Unit contracts for the P0 scientific baseline verifier (no corpus required)."""
from __future__ import annotations

import copy
import csv
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import audit_scientific_baseline as audit


def report():
    return {
        "metadata": {
            "status": "complete", "laboratory_git": {"git_commit": audit.LAB_SHA, "git_dirty": False},
            "algorithm_git": {"git_commit": audit.DETECTOR_SHA, "git_dirty": False},
            "frozen_dataset": {"partition": "calibration", "manifest_sha256": audit.MANIFEST_SHA,
                               "hashes_verified": True, "wav_count": 428},
            "include_reviewed_negatives": True, "scoring_protocol": "square_normals_v1",
            "geometric_tolerances_calibrated": False, "positive_annotations_exhaustive": False,
            "dataset_fingerprint": "inputs-v1", "input_fingerprints": {"sample": "sha"},
            "code_fingerprint": "location-dependent",
            "geometry_distance_unit": "kHz_eq", "geometry_time_scale_policy": "policy-v1",
            "geometry_matching_policy": "policy-v1", "options": {"geometry_mode": "square_normals_v1"},
        },
        "totals": {
            **audit.EXPECTED,
            "reviewed_no_chirp": dict(audit.NEGATIVE),
            "by_snr": {name: {"annotated": count, "detector_matched": matched,
                               "tracking_succeeded": matched,
                               "full_pipeline_within_tolerance_fraction": 0.5}
                       for name, (count, matched) in audit.BY_SNR.items()},
        },
        "details": [{"file": f"sample-{i}.wav", "chirp_id": str(i),
                     "detector_matched": i < 401, "tracking_success": i < 401}
                    for i in range(493)],
    }


class BaselineP0Tests(unittest.TestCase):
    def test_identical_baseline_passes(self):
        result = audit.compare(report(), report())
        self.assertEqual(result["matched_references"], 401)

    def test_changed_scientific_metric_fails_closed(self):
        replay = report()
        replay["totals"]["matched"] += 1
        with self.assertRaisesRegex(ValueError, "replay: expected matched"):
            audit.compare(report(), replay)

    def test_changed_snr_cohort_fails_closed(self):
        replay = report()
        replay["totals"]["by_snr"]["high_35_db_or_more"]["detector_matched"] -= 1
        with self.assertRaisesRegex(ValueError, "SNR cohort"):
            audit.compare(report(), replay)

    def test_dirty_detector_fails_closed(self):
        replay = report()
        replay["metadata"]["algorithm_git"]["git_dirty"] = True
        with self.assertRaisesRegex(ValueError, "checkout dirty"):
            audit.compare(report(), replay)

    def test_manifest_metadata_only_does_not_open_test_audio(self):
        with tempfile.TemporaryDirectory() as root:
            dataset = Path(root)
            manifest = dataset / "manifest.csv"
            with manifest.open("w", newline="", encoding="utf-8") as fp:
                writer = csv.DictWriter(fp, fieldnames=[
                    "partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256"])
                writer.writeheader()
                for i in range(428):
                    writer.writerow({"partition": "calibration", "dataset_wav": f"calibration/wav/{i}.wav",
                                     "dataset_json": f"calibration/annotations/{i}.json",
                                     "wav_sha256": f"{i+1:064x}", "json_sha256": "a" * 64})
                writer.writerow({"partition": "test", "dataset_wav": "test/wav/not-created.wav",
                                 "dataset_json": "test/annotations/not-created.json",
                                 "wav_sha256": "f" * 64, "json_sha256": "b" * 64})
            checksum = hashlib.sha256(manifest.read_bytes()).hexdigest()
            with patch.object(audit, "MANIFEST_SHA", checksum):
                result = audit.inspect_manifest(dataset)
            self.assertFalse(result["heldout_wav_json_opened"])
            self.assertEqual(result["calibration_rows"], 428)
            self.assertEqual(result["test_rows_metadata_only"], 1)


if __name__ == "__main__":
    unittest.main()
