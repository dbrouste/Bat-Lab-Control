import unittest
from scripts.p42e_fixed_hypotheses import FIXED_RULES
from scripts.p42f_publish_scoreboard import publish


def fixture():
    total = {"low_le15": 100, "medium_15_35": 200, "high_ge35": 101}
    rules = {}
    for name in FIXED_RULES:
        rules[name] = {
            "matched_v4_positive_tracks_retained": 401,
            "matched_v4_positive_tracks_lost": 0,
            "negative_v4_proposals_retained": 524,
            "negative_v4_proposals_suppressed_descriptive": 0,
            "snr_strata": {k: {"baseline": v, "retained": v, "lost": 0}
                           for k, v in total.items()},
            "same_calibration_only": True,
            "independent_validation": False,
        }
    return {
        "status": "p42e_fixed_hypotheses_calibration_screen_only",
        "baseline_v4_tracked_manual_chirps": 401,
        "baseline_v4_negative_tracked_proposals": 524,
        "baseline_manually_annotated_references_total": 493,
        "baseline_tracked_positive_by_snr": total,
        "historical_fixed_rules": rules,
        "candidate_selected": False, "threshold_optimized": False,
        "classifier_trained": False, "detector_production_changed": False,
        "p3_test_reopened": False, "scientific_merge_authorized": False,
    }


class ScoreboardTest(unittest.TestCase):
    def test_publishes_only_10_aggregate_rules(self):
        self.assertEqual(len(publish(fixture())), 10)

    def test_no_candidate_selection(self):
        data = fixture(); data["candidate_selected"] = True
        with self.assertRaises(ValueError): publish(data)

    def test_p3_replay_rejected(self):
        data = fixture(); data["p3_test_reopened"] = True
        with self.assertRaises(ValueError): publish(data)

    def test_missing_rule_rejected(self):
        data = fixture(); data["historical_fixed_rules"].pop(next(iter(FIXED_RULES)))
        with self.assertRaises(ValueError): publish(data)

    def test_positive_loss_denominator_rejected(self):
        data = fixture(); r = next(iter(data["historical_fixed_rules"].values()))
        r["matched_v4_positive_tracks_lost"] = 1
        with self.assertRaises(ValueError): publish(data)

    def test_negative_proposals_conservation_rejected(self):
        data = fixture(); r = next(iter(data["historical_fixed_rules"].values()))
        r["negative_v4_proposals_retained"] = 523
        with self.assertRaises(ValueError): publish(data)

    def test_high_snr_count_drift_rejected(self):
        data = fixture(); r = next(iter(data["historical_fixed_rules"].values()))
        r["snr_strata"]["high_ge35"]["lost"] = 1
        with self.assertRaises(ValueError): publish(data)

    def test_flag_independent_validation_rejected(self):
        data = fixture(); r = next(iter(data["historical_fixed_rules"].values()))
        r["independent_validation"] = True
        with self.assertRaises(ValueError): publish(data)


if __name__ == "__main__":
    unittest.main()
