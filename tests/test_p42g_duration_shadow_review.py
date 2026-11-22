"""Synthetic P4.2g review-only shadow post-tracker contracts; no audio access."""
import copy
import unittest

from scripts.p42d_feature_compare import POS, NEG
from scripts.p42e_fixed_hypotheses import FIXED_RULES
from scripts.p42g_duration_shadow_review import duration_filter


def fixture():
    totals = {"low_le15": 100, "medium_15_35": 200, "high_ge35": 101}
    rules = {}
    for name in FIXED_RULES:
        rules[name] = {
            "matched_v4_positive_tracks_retained": 401,
            "matched_v4_positive_tracks_lost": 0,
            "negative_v4_proposals_retained": 524,
            "negative_v4_proposals_suppressed_descriptive": 0,
            "snr_strata": {k: {"baseline": v, "retained": v, "lost": 0}
                           for k, v in totals.items()},
            "same_calibration_only": True,
            "independent_validation": False,
        }
    rules["p21_track_duration_ge_1ms"]["negative_v4_proposals_retained"] = 470
    rules["p21_track_duration_ge_1ms"]["negative_v4_proposals_suppressed_descriptive"] = 54
    report = {
        "status": "p42e_fixed_hypotheses_calibration_screen_only",
        "baseline_v4_tracked_manual_chirps": 401,
        "baseline_v4_negative_tracked_proposals": 524,
        "baseline_manually_annotated_references_total": 493,
        "baseline_tracked_positive_by_snr": totals,
        "historical_fixed_rules": rules,
        "candidate_selected": False, "threshold_optimized": False,
        "classifier_trained": False, "detector_production_changed": False,
        "p3_test_reopened": False, "scientific_merge_authorized": False,
    }
    pos = [{
        "cohort": POS, "calibration_wav": f"calibration/wav/pos{i % 37:02d}.wav",
        "candidate_index": str(i), "chirp_id": str(i),
        "track_duration_ms": "1.0" if i == 0 else "2.0",
    } for i in range(401)]
    neg = [{
        "cohort": NEG,
        "calibration_wav": f"calibration/wav/neg{i % 102:03d}.wav",
        "candidate_index": str(i), "chirp_id": "",
        "track_duration_ms": "0.9" if i < 54 else "1.001",
    } for i in range(524)]
    return pos + neg, report


class DurationReviewTests(unittest.TestCase):
    def test_paired_shadow_filter_54_negative_zero_positive_losses(self):
        summary, queue = duration_filter(*fixture())
        self.assertEqual(summary["calibration_positive_tracks_lost"], 0)
        self.assertEqual(summary["calibration_negative_proposals_suppressed"], 54)
        self.assertEqual(summary["calibration_negative_proposals_retained"], 470)
        self.assertEqual(summary["review_queue_total"], 94)
        self.assertFalse(summary["no_p3_test_replay"] is False)
        self.assertTrue(summary["no_detector_write"])
        self.assertEqual(len([x for x in queue
                              if x["review_cohort"] == "negative_suppressed_unadjudicated"]), 54)

    def test_exact_boundary_is_retained(self):
        summary, queue = duration_filter(*fixture())
        self.assertEqual(summary["calibration_positive_tracks_lost"], 0)
        self.assertEqual(next(r for r in queue if
            r["review_cohort"] == "positive_preserved_near_boundary")["track_duration_ms"], "1")

    def test_manual_chirp_loss_aborts(self):
        rows, screen = fixture()
        rows[0]["track_duration_ms"] = "0.99999"
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_negative_suppression_drift_aborts(self):
        rows, screen = fixture()
        rows[401]["track_duration_ms"] = "1.0"
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_p3_reuse_flag_aborts(self):
        rows, screen = fixture()
        screen["p3_test_reopened"] = True
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_production_promotion_flag_aborts(self):
        rows, screen = fixture()
        screen["scientific_merge_authorized"] = True
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_wrong_calibration_label_rejected(self):
        rows, screen = fixture()
        rows[401]["cohort"] = POS
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_test_split_wav_rejected(self):
        rows, screen = fixture()
        rows[0]["calibration_wav"] = "test/wav/a.wav"
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_path_traversal_rejected(self):
        rows, screen = fixture()
        rows[401]["calibration_wav"] = "calibration/wav/../test.wav"
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_duplicate_track_rejected(self):
        rows, screen = fixture()
        rows[402]["calibration_wav"] = rows[401]["calibration_wav"]
        rows[402]["candidate_index"] = rows[401]["candidate_index"]
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_missing_negative_manual_label(self):
        rows, screen = fixture()
        rows[401]["chirp_id"] = "invented"
        with self.assertRaises(ValueError): duration_filter(rows, screen)

    def test_nonfinite_duration_rejected(self):
        rows, screen = fixture()
        rows[401]["track_duration_ms"] = "nan"
        with self.assertRaises(ValueError): duration_filter(rows, screen)


if __name__ == "__main__":
    unittest.main()
