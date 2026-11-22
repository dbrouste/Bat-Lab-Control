"""Synthetic P3.2 read-only aggregate interpretation, no independent test files."""
import copy
import unittest

from scripts.p32_independent_report import summarize, markdown
from scripts.p31_freeze_guard import DETECTOR_SHA, EVALUATOR_SHA, MANIFEST_SHA


def sample(negative_count=0, groups=1):
    stats = {
        "manual_references": 182,
        "recording_groups": groups,
        "v4_tracked_manual_references": 140,
        "primary_tracked_manual_references": 147,
        "secondary_tracked_manual_references": 148,
        "primary_paired_recall_delta": 7 / 182,
        "reviewed_negative_wavs": negative_count,
        "v4_negative_tracked_proposals": negative_count,
        "primary_negative_tracked_proposals": negative_count,
        "secondary_negative_tracked_proposals": negative_count,
        "negative_hours": float(negative_count),
        "primary_recall_cluster_ci95": (
            None if groups < 3 or negative_count == 0 else
            {"seed": 42, "replicates": 2000, "unit": "recording_session",
             "p025": 0.01, "p975": 0.08}
        ),
        "snr_strata": {
            "low_le15": {"manual_refs": 42},
            "medium_15_35": {"manual_refs": 80},
            "high_ge35": {"manual_refs": 60},
        },
        "paired_geometric_diagnostics": {
            "unit": "kHz_eq", "pair_count": 120,
            "signed_perpendicular_error_available": False,
        },
        "promotion_candidate_eligible_for_human_review": (
            groups >= 3 and negative_count > 0
        ),
        "scientific_auto_merge_authorized": False,
    }
    report = {
        "schema_version": 1, "status": "complete",
        "partition": "test", "independent_validation": True,
        "heldout_test_wav_json_opened": True, "scientific_merge_authorized": False,
        "no_parameter_tuning": True, "dataset_manifest_sha256": MANIFEST_SHA,
        "experiment_sha": EVALUATOR_SHA, "detector_sha": DETECTOR_SHA,
        "statistics": stats,
    }
    lock = {
        "mode": "p31_independent_test_one_shot_consumed",
        "github_run_id": "44999371210",
        "nonce": "p31-frozen-once-20261122-01",
        "test_partition": "test", "scientific_merge_authorized": False,
    }
    return report, lock


class P32Contracts(unittest.TestCase):
    def test_one_session_without_reviewed_negatives_is_inconclusive(self):
        s = summarize(*sample())
        self.assertFalse(s["scientific_superiority_supported"])
        self.assertEqual(s["primary_additional_matched_manual_references"], 7)
        self.assertEqual(s["reviewed_negative_wavs"], 0)
        self.assertEqual(len(s["limitations"]), 2)
        self.assertIn("NOT demonstrated", markdown(s).replace("NOT demonstrated", "NOT demonstrated"))

    def test_three_independent_groups_with_nonregression_can_be_reviewed(self):
        s = summarize(*sample(3, 3))
        self.assertTrue(s["scientific_superiority_supported"])
        self.assertFalse(s["scientific_auto_merge_authorized"])

    def test_missing_negative_but_many_groups_never_promotes(self):
        report, lock = sample(0, 3)
        report["statistics"]["promotion_candidate_eligible_for_human_review"] = False
        self.assertFalse(summarize(report, lock)["scientific_superiority_supported"])

    def test_false_promotion_is_rejected(self):
        report, lock = sample()
        report["statistics"]["promotion_candidate_eligible_for_human_review"] = True
        with self.assertRaisesRegex(ValueError, "eligibility"):
            summarize(report, lock)

    def test_incorrect_matched_reference_delta_is_rejected(self):
        report, lock = sample()
        report["statistics"]["primary_paired_recall_delta"] = .9
        with self.assertRaisesRegex(ValueError, "delta"):
            summarize(report, lock)

    def test_wrong_test_code_or_ledger_is_rejected(self):
        report, lock = sample()
        report["experiment_sha"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "provenance"):
            summarize(report, lock)
        report, lock = sample()
        lock["github_run_id"] = "another"
        with self.assertRaisesRegex(ValueError, "ledger"):
            summarize(report, lock)

    def test_missing_groups_snr_or_signed_metric_cannot_pass(self):
        report, lock = sample()
        report["statistics"]["recording_groups"] = 0
        with self.assertRaisesRegex(ValueError, "denominator"):
            summarize(report, lock)
        report, lock = sample()
        report["statistics"]["snr_strata"]["high_ge35"]["manual_refs"] = 61
        with self.assertRaisesRegex(ValueError, "SNR"):
            summarize(report, lock)
        report, lock = sample()
        report["statistics"]["paired_geometric_diagnostics"]["signed_perpendicular_error_available"] = True
        with self.assertRaisesRegex(ValueError, "geometric"):
            summarize(report, lock)


if __name__ == "__main__":
    unittest.main()
