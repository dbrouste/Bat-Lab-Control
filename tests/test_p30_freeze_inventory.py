"""Synthetic P3.0b contracts; no audio files, held-out IDs, or dataset access."""
import unittest

from scripts.p30_freeze_inventory import (
    PRIMARY, SECONDARY, MANIFEST_SHA, DETECTOR_SHA, P2_SHA,
    safe_calibration_relpath, validate_calibration,
)


def valid_fixture():
    base = {
        "dataset_manifest_sha256": MANIFEST_SHA,
        "p0_detector_sha": DETECTOR_SHA, "p2_experiment_sha": P2_SHA,
        "manual_references": 493, "reviewed_negative_wavs": 203,
    }
    p2 = dict(base)
    p24 = dict(base,
        status="complete", previously_matched_refs=401,
        p2_matched_refs=423, annotated_positive_wavs=37,
        heldout_test_wav_json_opened=False,
        scientific_merge_authorized=False, independent_validation_done=False,
        fixed_gate_full_calibration_results={
            PRIMARY: {
                "matched_manual_refs_after_gate_conservative": 421,
                "negative_tracked_proposals": 524,
                "preserves_existing_v4_seeds_by_construction": True,
            },
            SECONDARY: {
                "matched_manual_refs_after_gate_conservative": 423,
                "negative_tracked_proposals": 528,
                "preserves_existing_v4_seeds_by_construction": True,
            },
        })
    p25 = dict(base,
        status="complete", grouping_mode="manifest_session", recording_group_count=5,
        grouped_bootstrap={"seed": 42, "iterations": 2000},
        heldout_test_wav_json_opened=False,
        scientific_merge_authorized=False, independent_validation_done=False)
    positives = [
        {"file": "calibration/wav/pos-%02d.wav" % (i % 37),
         "chirp_id": str(i)}
        for i in range(493)
    ]
    negatives = [
        {"wav": "calibration/wav/neg-%03d.wav" % i,
         "baseline_tracked_proposals": "524" if i == 0 else "0",
         "duration_seconds": "1"}
        for i in range(203)
    ]
    effects = [
        {"cohort": "annotated_positive_matched_extra",
         "wav": "calibration/wav/pos-00.wav"} for _ in range(22)
    ] + [
        {"cohort": "reviewed_no_chirp_added_proposal",
         "wav": "calibration/wav/neg-000.wav"} for _ in range(13)
    ]
    return p2, p24, p25, positives, negatives, effects


class P30InventoryContracts(unittest.TestCase):
    def test_frozen_calibration_contract_is_accepted(self):
        result = validate_calibration(*valid_fixture())
        self.assertEqual(result["manual_references"], 493)
        self.assertEqual(result["group_count"], 5)
        self.assertEqual(result["negative_duration_seconds"], 203)

    def test_heldout_path_is_always_rejected(self):
        with self.assertRaisesRegex(ValueError, "out-of-calibration"):
            safe_calibration_relpath("test/wav/hidden.wav")
        with self.assertRaises(ValueError):
            safe_calibration_relpath("calibration/wav/../test/wav/a.wav")
        inputs = valid_fixture()
        inputs[3][0]["file"] = "test/wav/hidden.wav"
        with self.assertRaises(ValueError):
            validate_calibration(*inputs)

    def test_rejects_candidate_score_drift(self):
        inputs = valid_fixture()
        inputs[1]["fixed_gate_full_calibration_results"][PRIMARY][
            "negative_tracked_proposals"] = 525
        with self.assertRaisesRegex(ValueError, "gate score drift"):
            validate_calibration(*inputs)

    def test_rejects_test_or_merge_authorization(self):
        inputs = valid_fixture()
        inputs[2]["heldout_test_wav_json_opened"] = True
        with self.assertRaisesRegex(ValueError, "safety boundary"):
            validate_calibration(*inputs)

    def test_rejects_incomplete_negatives(self):
        inputs = valid_fixture()
        inputs[4].pop()
        with self.assertRaisesRegex(ValueError, "reference CSV sizes"):
            validate_calibration(*inputs)

    def test_rejects_non_independent_grouping(self):
        inputs = valid_fixture()
        inputs[2]["recording_group_count"] = 1
        with self.assertRaisesRegex(ValueError, "grouped audit drift"):
            validate_calibration(*inputs)


if __name__ == "__main__":
    unittest.main()
