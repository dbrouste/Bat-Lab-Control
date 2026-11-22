"""P4.2e synthetic frozen calibration post-track hypotheses, zero audio reads."""
import unittest
from scripts.p42d_feature_compare import POS, NEG
from scripts.p42e_fixed_hypotheses import FIXED_RULES, summarize, passes


def fixture():
    def row(cohort, wav, idx, chirp):
        return {
            "cohort": cohort, "calibration_wav": wav,
            "candidate_index": str(idx), "chirp_id": chirp,
            "track_duration_ms": "2", "track_frequency_drop_khz": "16",
            "track_gap_ratio": "2",
            "normal_contrast_4khz_median_db": "5",
            "normal_contrast_8khz_median_db": "7",
            "normal_center_dominant_fraction": "0.7",
            "normal_pm2_energy_fraction_median": "0.5",
        }
    pos = [row(POS, f"calibration/wav/pos{i % 37:02d}.wav", i, str(i))
           for i in range(401)]
    neg = [row(NEG, f"calibration/wav/neg{i % 102:03d}.wav", i, "")
           for i in range(524)]
    refs = [{
        "file": f"calibration/wav/pos{i % 37:02d}.wav",
        "chirp_id": str(i),
        "snr_db": "40" if i < 100 else "20" if i < 300 else "12",
        "baseline_tracked": "True" if i < 401 else "False",
    } for i in range(493)]
    return pos + neg, refs


class FixedRulesContracts(unittest.TestCase):
    def test_pinned_hypotheses_are_read_only_and_descriptive(self):
        rows, refs = fixture()
        out = summarize(rows, refs)
        self.assertEqual(len(out["historical_fixed_rules"]), 10)
        self.assertEqual(out["baseline_tracked_positive_by_snr"]["high_ge35"], 100)
        self.assertFalse(out["candidate_selected"])
        self.assertFalse(out["threshold_optimized"])
        self.assertFalse(out["scientific_merge_authorized"])

    def test_fixed_rules_are_not_default_filter(self):
        rows, refs = fixture()
        out = summarize(rows, refs)
        self.assertTrue(all(v["independent_validation"] is False
            for v in out["historical_fixed_rules"].values()))

    def test_preexisting_duration_rule(self):
        self.assertFalse(passes({"track_duration_ms": "0.8"},
            FIXED_RULES["p21_track_duration_ge_1ms"]))

    def test_preexisting_sweep_rule(self):
        self.assertTrue(passes({"track_frequency_drop_khz": "9"},
            FIXED_RULES["p21_track_sweep_ge_8khz"]))

    def test_preexisting_gap_rule(self):
        self.assertFalse(passes({"track_gap_ratio": "4"},
            FIXED_RULES["p21_track_gap_ratio_le_3"]))

    def test_missing_normal_feature_fails_closed(self):
        self.assertFalse(passes({"normal_contrast_8khz_median_db": ""},
            FIXED_RULES["p23_normal_contrast8_ge_6db"]))

    def test_reference_identity_drift_rejected(self):
        rows, refs = fixture()
        refs[0]["chirp_id"] = "changed"
        with self.assertRaises(ValueError): summarize(rows, refs)

    def test_missing_positive_pair_rejected(self):
        rows, refs = fixture()
        with self.assertRaises(ValueError): summarize(rows, refs[:-1])

    def test_unmatched_positive_cannot_be_scored_as_manual(self):
        rows, refs = fixture()
        refs[0]["baseline_tracked"] = "False"
        with self.assertRaises(ValueError): summarize(rows, refs)

    def test_positive_class_count_drift_rejected(self):
        rows, refs = fixture()
        rows[0]["cohort"] = NEG
        with self.assertRaises(ValueError): summarize(rows, refs)

    def test_negative_human_label_conflict_rejected(self):
        rows, refs = fixture()
        rows[401]["chirp_id"] = "fake"
        with self.assertRaises(ValueError): summarize(rows, refs)


if __name__ == "__main__":
    unittest.main()
