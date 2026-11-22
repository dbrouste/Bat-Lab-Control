"""P4 audit synthetic contracts: no scientific evaluation, no held-out file use."""
import unittest

from scripts.p4_readonly_audit import audit
from scripts.p30_freeze_inventory import MANIFEST_SHA


def fixture():
    p = [{"file": "calibration/wav/positive%02d.wav" % (i // 14),
          "chirp_id": str(i)} for i in range(493)]
    # Ensure precisely 37 distinct positive WAVs (493 -> 36*14 + 1).
    n = [{"wav": "calibration/wav/negative%03d.wav" % i,
          "duration_seconds": "10", "baseline_tracked_proposals": str(524 if i == 0 else 0)}
         for i in range(203)]
    summary = dict(status="independent_report_read_only", p31_source_run_id="44999371210",
                   no_holdout_reexecution=True, scientific_auto_merge_authorized=False,
                   scientific_superiority_supported=False, human_scientific_review_required=True,
                   manual_references=182, recording_groups=1, reviewed_negative_wavs=0,
                   p31_original_report_sha256="a"*64)
    p2 = dict(dataset_manifest_sha256=MANIFEST_SHA)
    p25 = dict(dataset_manifest_sha256=MANIFEST_SHA, grouping_mode="manifest_session",
               recording_group_count=5, manual_references=493, reviewed_negative_wavs=203)
    return summary, p2, p25, p, n


class TestP4Audit(unittest.TestCase):
    def test_valid_existing_calibration_is_not_new_independent(self):
        report = audit(*fixture())
        self.assertEqual(report["new_independent_cohorts_verified"], 0)
        self.assertFalse(report["scientific_merge_authorized"])
        self.assertEqual(report["existing_calibration_only"]["annotated_positive_wavs"], 37)

    def test_missing_heldout_limits_rejected(self):
        x = list(fixture()); x[0]["reviewed_negative_wavs"] = 1
        with self.assertRaises(ValueError): audit(*x)

    def test_merge_permission_rejected(self):
        x = list(fixture()); x[0]["scientific_auto_merge_authorized"] = True
        with self.assertRaises(ValueError): audit(*x)

    def test_positive_negative_overlap_rejected(self):
        x = list(fixture()); x[4][0]["wav"] = x[3][0]["file"]
        with self.assertRaises(ValueError): audit(*x)

    def test_out_of_calibration_reference_rejected(self):
        x = list(fixture()); x[3][0]["file"] = "test/wav/secret.wav"
        with self.assertRaises(ValueError): audit(*x)

    def test_duplicate_negative_rejected(self):
        x = list(fixture()); x[4][1]["wav"] = x[4][0]["wav"]
        with self.assertRaises(ValueError): audit(*x)

    def test_provenance_drift_rejected(self):
        x = list(fixture()); x[2]["dataset_manifest_sha256"] = "0"*64
        with self.assertRaises(ValueError): audit(*x)


if __name__ == "__main__":
    unittest.main()
