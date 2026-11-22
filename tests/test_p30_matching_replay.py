"""Synthetic, file-free contracts for P3.0c matching replay."""
import copy
import unittest

from scripts.p30_matching_replay import validate_prior
from scripts.p30_freeze_inventory import DETECTOR_SHA, P24_SHA


def inventory():
    return {
        "schema_version": 1,
        "status": "calibration_inventory_verified_not_frozen",
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "artifact_sha256": {"p2_report": "a" * 64},
        "dependency_inventory_sha256": "b" * 64,
        "dataset_manifest_sha256": "c" * 64,
        "source_shas": {
            "p24_fixed_gate_implementation": P24_SHA,
            "reference_detector": DETECTOR_SHA,
        },
        "calibration_expected": {"manual_references": 493},
        "calibration_verified": {"manual_references": 493},
        "candidate_order": ["v4_reference", "sweep8_and_normal_contrast8_ge6", "sweep_ge_8khz"],
        "candidate_rule": {"v4_reference": "unchanged"},
    }


class P30MatchingReplayTest(unittest.TestCase):
    def test_identical_inventories_pass(self):
        p = inventory()
        validate_prior(p, copy.deepcopy(p))

    def test_p31_access_flag_is_rejected(self):
        p, q = inventory(), inventory()
        p["p31_independent_test_authorized"] = True
        with self.assertRaisesRegex(ValueError, "test lock"):
            validate_prior(p, q)

    def test_artifact_changed_is_rejected(self):
        p, q = inventory(), inventory()
        q["artifact_sha256"]["p2_report"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "provenance changed"):
            validate_prior(p, q)

    def test_runtime_environment_drift_rejected(self):
        p, q = inventory(), inventory()
        q["dependency_inventory_sha256"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "dependency_inventory_sha256"):
            validate_prior(p, q)

    def test_wrong_scientific_pin_rejected(self):
        p, q = inventory(), inventory()
        p["source_shas"]["p24_fixed_gate_implementation"] = "e" * 40
        q["source_shas"]["p24_fixed_gate_implementation"] = "e" * 40
        with self.assertRaisesRegex(ValueError, "source pin"):
            validate_prior(p, q)


if __name__ == "__main__":
    unittest.main()
