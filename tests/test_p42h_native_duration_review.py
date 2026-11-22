"""P4.2h synthetic contracts: pinned queue, candidate replay and calibration containment."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.p42h_native_duration_review import (
    REVIEW_TYPES, SNAPSHOT_COUNT, candidate_time_frequency,
    load_calibration_annotation_sources, validate_review_queue,
)


def fixture():
    rows = []
    classes = (
        [("negative_suppressed_unadjudicated", 0.5, "", "False")]*54 +
        [("positive_preserved_near_boundary", 1.01, None, "True")]*20 +
        [("negative_retained_near_boundary", 1.01, "", "True")]*20
    )
    for rank, (name, duration, chirp, kept) in enumerate(classes, 1):
        if chirp is None:
            chirp = str(rank)
        rows.append({
            "review_rank": str(rank), "review_cohort": name,
            "calibration_wav": f"calibration/wav/file{rank:03d}.wav",
            "candidate_index": "0", "manual_chirp_id": chirp,
            "track_duration_ms": str(duration), "filter_keeps": kept,
            "review_decision": "pending", "review_note": "",
        })
    summary = {
        "status": "p42g_duration_1ms_shadow_filter_review_only",
        "fixed_minimum_duration_ms": 1.0,
        "calibration_positive_tracks_lost": 0,
        "calibration_negative_proposals_suppressed": 54,
        "calibration_negative_proposals_retained": 470,
        "review_queue_total": SNAPSHOT_COUNT,
        "review_queue_suppressed_negative_proposals": 54,
        "no_audio_or_annotation_opened": True,
        "no_detector_write": True,
        "no_p3_test_replay": True,
        "no_scientific_merge_authorized": True,
    }
    return rows, summary


class NativeDurationContracts(unittest.TestCase):
    def test_all_94_review_cases_conserved(self):
        rows, summary = fixture()
        self.assertEqual(len(validate_review_queue(rows, summary)), 94)

    def test_test_wav_rejected(self):
        rows, summary = fixture()
        rows[0]["calibration_wav"] = "test/wav/a.wav"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_noncanonical_path_rejected(self):
        rows, summary = fixture()
        rows[0]["calibration_wav"] = "calibration/wav/../test.wav"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_tampered_negative_classification_rejected(self):
        rows, summary = fixture()
        rows[0]["review_cohort"] = "positive_preserved_near_boundary"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_prior_human_decision_rejected(self):
        rows, summary = fixture()
        rows[0]["review_decision"] = "artifact"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_duplicate_candidate_index_on_same_wav_rejected(self):
        rows, summary = fixture()
        rows[1]["calibration_wav"] = rows[0]["calibration_wav"]
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)


    def test_near_threshold_csv_rounding_requires_original_keeps_flag(self):
        rows, summary = fixture()
        rows[0]["track_duration_ms"] = "1"
        self.assertEqual(len(validate_review_queue(rows, summary)), 94)
        # But a duration clearly on the wrong side cannot be accepted.
        rows[0]["track_duration_ms"] = "1.00001"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_near_threshold_label_cannot_be_overridden(self):
        rows, summary = fixture()
        rows[0]["track_duration_ms"] = "1"
        rows[0]["filter_keeps"] = "True"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_duration_rule_boundary_rejected_on_mismatch(self):
        rows, summary = fixture()
        rows[0]["track_duration_ms"] = "1.01"
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_tracked_count_drift_rejected(self):
        rows, summary = fixture()
        summary["calibration_negative_proposals_suppressed"] = 55
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_p3_reopened_rejected(self):
        rows, summary = fixture()
        summary["no_p3_test_replay"] = False
        with self.assertRaises(ValueError):
            validate_review_queue(rows, summary)

    def test_calibration_annotation_resolution_never_looks_in_test(self):
        with tempfile.TemporaryDirectory() as temp:
            dataset = Path(temp)
            ann = dataset/"calibration"/"annotations"
            ann.mkdir(parents=True)
            (ann/"a.json").write_text(
                json.dumps({"files": {"one.wav": {"review_status": "no_chirp"}}}),
                encoding="utf-8")
            (dataset/"test"/"annotations").mkdir(parents=True)
            (dataset/"test"/"annotations"/"bad.json").write_text(
                "{ this is intentionally invalid JSON", encoding="utf-8")
            rows = load_calibration_annotation_sources(dataset,
                ["calibration/wav/one.wav"])
            self.assertEqual(list(rows), ["calibration/wav/one.wav"])

    def test_duplicate_calibration_basename_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            ann = Path(temp)/"calibration"/"annotations"
            ann.mkdir(parents=True)
            for name in ("a.json","b.json"):
                (ann/name).write_text(
                    json.dumps({"files": {"one.wav": {}}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_calibration_annotation_sources(Path(temp),
                    ["calibration/wav/one.wav"])

    def test_original_v4_curve_coordinates_recovered(self):
        import numpy as np
        curve = np.array([[0.100, 50000], [0.1005, 48000], [0.101, 45000]])
        t, f, points = candidate_time_frequency(
            {"time_mid": 0.1005, "peak_freq_hz": 48000}, curve, 1.0)
        self.assertAlmostEqual(t, 100.5)
        self.assertAlmostEqual(f, 48)
        self.assertEqual(len(points), 3)

    def test_replayed_duration_drift_rejected(self):
        import numpy as np
        curve = np.array([[0.1, 50000], [0.1005, 48000], [0.101, 45000]])
        with self.assertRaises(ValueError):
            candidate_time_frequency(
                {"time_mid": 0.1005, "peak_freq_hz": 48000}, curve, 0.8)

    def test_nonfinite_curve_rejected(self):
        import numpy as np
        curve = np.array([[0.1, 50000], [float("nan"), 48000]])
        with self.assertRaises(ValueError):
            candidate_time_frequency(
                {"time_mid": 0.1005, "peak_freq_hz": 48000}, curve, 1.0)


if __name__ == "__main__":
    unittest.main()
