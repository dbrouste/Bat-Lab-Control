"""P4.2d synthetic descriptive contracts. No WAV, JSON annotation or test access."""
import copy
import unittest

from scripts.p30_freeze_inventory import DETECTOR_SHA, MANIFEST_SHA
from scripts.p42c_paired_features import FIELDS, LAB_SHA
from scripts.p42d_feature_compare import NEG, POS, compare, percentile


def fixture():
    report = {
        "status": "p42c_calibration_features_descriptive_only",
        "dataset_manifest_sha256": MANIFEST_SHA,
        "lab_sha": LAB_SHA, "detector_sha": DETECTOR_SHA,
        "calibration_positive_wavs": 37,
        "calibration_negative_wavs": 203, "manual_references": 493,
        "matched_v4_refs": 401, "tracked_v4_manual_references": 401,
        "negative_v4_tracked_proposals": 524,
        "negative_wavs_with_v4_tracks": 102,
        "explanatory_only": True, "threshold_selected": False,
        "p3_independent_test_reopened": False, "scientific_merge_authorized": False,
    }
    def row(cohort, name, idx, chirp):
        return {
            "cohort": cohort, "calibration_wav": name, "candidate_index": str(idx),
            "chirp_id": chirp, "normal_profile_available": "True",
            **{field: "2.0" for field in FIELDS},
        }
    pos = [row(POS, f"calibration/wav/positive{i % 37:02d}.wav", i, str(i))
           for i in range(401)]
    neg = [row(NEG, f"calibration/wav/no_chirp{i % 102:03d}.wav", i, "")
           for i in range(524)]
    return report, pos + neg


class DescriptiveCompareContracts(unittest.TestCase):
    def test_conserves_pinned_401_and_524(self):
        a, rows = fixture()
        result = compare(a, rows)
        self.assertEqual(result["v4_matched_and_tracked_reference_count"], 401)
        self.assertEqual(result["v4_negative_proposal_count"], 524)
        self.assertEqual(result["cohorts"][NEG]["unique_wavs_with_trajectories"], 102)
        self.assertFalse(result["thresholds_selected"])
        self.assertFalse(result["classifier_trained"])
        self.assertFalse(result["independent_validation"])

    def test_percentiles_use_linear_interpolation(self):
        self.assertEqual(percentile([1, 2, 3, 4], .5), 2.5)
        self.assertIsNone(percentile([], .5))

    def test_frozen_report_rejects_test_reuse(self):
        a, rows = fixture()
        a["p3_independent_test_reopened"] = True
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_partially_annotated_seed_cannot_be_negative(self):
        a, rows = fixture()
        rows[0]["chirp_id"] = ""
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_test_partition_path_rejected(self):
        a, rows = fixture()
        rows[1]["calibration_wav"] = "test/wav/secret.wav"
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_duplicate_track_rejected(self):
        a, rows = fixture()
        rows[1]["candidate_index"] = rows[0]["candidate_index"]
        rows[1]["calibration_wav"] = rows[0]["calibration_wav"]
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_extra_track_rejected(self):
        a, rows = fixture()
        rows.append(copy.deepcopy(rows[0]))
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_nonfinite_feature_rejected(self):
        a, rows = fixture()
        rows[0]["track_gap_ratio"] = "NaN"
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_explicit_normal_missing_not_imputed(self):
        a, rows = fixture()
        rows[0]["normal_profile_available"] = "False"
        for feature in FIELDS:
            if feature.startswith("normal_"):
                rows[0][feature] = ""
        result = compare(a, rows)
        self.assertEqual(result["cohorts"][POS]["features"]["normal_contrast_8khz_median_db"]["missing_tracks"], 1)

    def test_false_normal_support_with_values_rejected(self):
        a, rows = fixture()
        rows[0]["normal_profile_available"] = "False"
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_invalid_p3_provenance_rejected(self):
        a, rows = fixture()
        a["scientific_merge_authorized"] = True
        with self.assertRaises(ValueError):
            compare(a, rows)

    def test_negative_zero_controls_not_misrepresented_as_tracks(self):
        a, rows = fixture()
        result = compare(a, rows)
        self.assertEqual(result["cohorts"][NEG]["unique_wavs_with_trajectories"], 102)
        self.assertIn("101 had zero", result["limitations"][2])


if __name__ == "__main__":
    unittest.main()
