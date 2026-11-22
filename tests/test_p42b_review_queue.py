import copy
import unittest

from scripts.p30_freeze_inventory import DETECTOR_SHA, MANIFEST_SHA, P2_SHA
from scripts.p42_negative_risk import describe
from scripts.p42b_review_queue import shortlist


def inputs():
    # Synthetic, exact 203 negative WAVs with 102 bearing 524 tracked proposals.
    counts = [19] + [5] * 101 + [0] * 101
    negatives = [
        {"wav": f"calibration/wav/neg{i:03}.wav",
         "baseline_tracked_proposals": str(v),
         "baseline_candidates": str(v + 2),
         "duration_seconds": "10",
         "baseline_wav_has_tracked_proposal": str(v > 0)}
        for i, v in enumerate(counts)
    ]
    assert sum(counts) == 524
    p24 = {
        "status": "complete", "dataset_manifest_sha256": MANIFEST_SHA,
        "p0_detector_sha": DETECTOR_SHA, "p2_experiment_sha": P2_SHA,
        "previously_matched_refs": 401, "manual_references": 493,
        "reviewed_negative_wavs": 203, "heldout_test_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "fixed_gate_full_calibration_results": {
            "sweep8_and_normal_contrast8_ge6": {
                "negative_tracked_proposals": 524,
                "added_negative_tracked_proposals_vs_v4": 0,
                "matched_manual_refs_after_gate_conservative": 421,
                "preserves_existing_v4_seeds_by_construction": True,
                "independent_validation": False,
                "scientific_merge_authorized": False,
            }
        }
    }
    risk = {
        "status": "p42_calibration_negative_descriptive_only",
        "dataset_manifest_sha256": MANIFEST_SHA,
        "independent_test_reused": False,
        "scientific_merger_authorized": False,
        "negative_risk": describe(negatives),
    }
    return negatives, p24, risk


class ReviewQueueTests(unittest.TestCase):
    def test_queue_is_deterministic_and_no_tuning(self):
        x = inputs()
        a, rows = shortlist(*x)
        b, again = shortlist(*copy.deepcopy(x))
        self.assertEqual((a, rows), (b, again))
        self.assertEqual(len(rows), 30)
        self.assertEqual(len({r["calibration_wav"] for r in rows}), 30)
        self.assertEqual([r["group"] for r in rows].count("negative_zero_proposal_control"), 10)
        self.assertFalse(a["new_threshold_selected"])
        self.assertFalse(a["scientific_merge_authorized"])

    def test_unknown_test_path_rejected(self):
        n,p,r = inputs()
        n[0]["wav"] = "test/wav/secret.wav"
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_positive_negative_count_drift_rejected(self):
        n,p,r = inputs()
        n[0]["baseline_tracked_proposals"] = "18"
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_nonoriginal_negative_risk_rejected(self):
        n,p,r = inputs()
        r["independent_test_reused"] = True
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_additive_p24_gate_drift_rejected(self):
        n,p,r = inputs()
        p["fixed_gate_full_calibration_results"]["sweep8_and_normal_contrast8_ge6"]["negative_tracked_proposals"] = 523
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_historic_flag_drift_rejected(self):
        n,p,r = inputs()
        n[0]["baseline_wav_has_tracked_proposal"] = "False"
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_duplicate_wav_rejected(self):
        n,p,r = inputs()
        n[1]["wav"] = n[0]["wav"]
        with self.assertRaises(ValueError): shortlist(n,p,r)

    def test_unreviewed_negative_count_rejected(self):
        n,p,r = inputs()
        with self.assertRaises(ValueError): shortlist(n[:-1],p,r)


if __name__ == "__main__":
    unittest.main()
