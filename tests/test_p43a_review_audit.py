"""Synthetic P4.3a contracts: 94-case review, unmodified original decisions."""
import copy
import unittest

from scripts.p43a_review_audit import summarize


def fixture():
    cases, queue, decisions = [], [], []
    for rank in range(1, 95):
        case_id = f"p42g_{rank:03d}"
        group = ("negative_suppressed_unadjudicated" if rank <= 54
                 else "positive_preserved_near_boundary" if rank <= 74
                 else "negative_retained_near_boundary")
        wav = f"calibration/wav/wav{(rank-1)%49:02d}.wav"
        positive = 55 <= rank <= 74
        cases.append({
            "case_id": case_id, "review_category": group,
            "input_dataset_wav": wav,
            "manual_chirp_id": str(rank) if positive else None,
            "review_navigation_chirp_id": str(rank),
            "original_v4_candidate_index": rank-1,
        })
        queue.append({"case_id": case_id, "partition": "calibration",
                      "chirp_id": str(rank)})
        initial = {"case_id": case_id, "queue": "duration_p42g",
                   "signal_classification": "", "annotation_assessment": "",
                   "confidence": "", "notes": "", "reviewer": "",
                   "reviewed_utc": "", "revision": ""}
        decisions.append(initial)
        final = dict(initial, revision="1", reviewer="Reviewer",
                     reviewed_utc="2026-11-22T00:00:00+00:00",
                     signal_classification=("artifact" if rank == 56 or
                         not positive else "true_chirp"),
                     annotation_assessment=("correct" if positive and rank != 56
                                            else "not_applicable"),
                     confidence="high", notes="reviewed")
        decisions.append(final)
    return cases, decisions, queue, {
        "schema": "scientific_error_review_v1", "cohort": "development",
        "status": "complete", "queue": "duration_p42g", "cases": 94,
        "scientific_calculations_executed": False,
    }


class ReviewAuditContracts(unittest.TestCase):
    def test_complete_report_and_case_056_conflict(self):
        r = summarize(*fixture())
        self.assertEqual(r["reviewed_cases"], 94)
        self.assertEqual(r["positive_reference_conflict_case_ids"], ["p42g_056"])
        self.assertEqual(r["per_group"]["negative_suppressed_unadjudicated"]["signal_classes"],
                         {"artifact": 54})
        self.assertEqual(r["per_group"]["positive_preserved_near_boundary"]["signal_classes"],
                         {"artifact": 1, "true_chirp": 19})
        self.assertEqual(r["per_group"]["negative_retained_near_boundary"]["signal_classes"],
                         {"artifact": 20})
        self.assertFalse(r["case_056"]["positive_v4_trajectory_was_drawn_in_export"])
        self.assertFalse(r["scientific_merge_authorized"])

    def test_clustered_wavs_reported(self):
        r = summarize(*fixture())
        self.assertEqual(len({c["input_dataset_wav"] for c in fixture()[0]}), 49)
        self.assertGreater(r["per_wav_cluster_diagnostics"]
            ["negative_suppressed_unadjudicated"]["wavs_with_multiple_cases"], 0)

    def test_second_review_revision_selects_last(self):
        c, d, q, p = fixture()
        d.append(dict(d[1], revision="2", signal_classification="echo"))
        r = summarize(c,d,q,p)
        self.assertEqual(r["per_group"]["negative_suppressed_unadjudicated"]
                         ["signal_classes"], {"artifact": 53, "echo": 1})

    def test_missing_review_kept_pending(self):
        c, d, q, p = fixture()
        d = [x for x in d if not (x["case_id"] == "p42g_001" and x["revision"] == "1")]
        r = summarize(c,d,q,p)
        self.assertEqual(r["pending_cases_count"], 1)

    def test_duplicate_revision_rejected(self):
        c, d, q, p = fixture()
        d.append(dict(d[1]))
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_non_calibration_path_rejected(self):
        c, d, q, p = fixture()
        c[0]["input_dataset_wav"] = "test/wav/foo.wav"
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_case_count_drift_rejected(self):
        c, d, q, p = fixture()
        q.pop()
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_case_identity_tampered_rejected(self):
        c, d, q, p = fixture()
        c[0]["case_id"] = "p42g_999"
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_bad_manual_navigation_pair_rejected(self):
        c, d, q, p = fixture()
        c[55]["review_navigation_chirp_id"] = 99999
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_reserved_test_flag_rejected(self):
        c, d, q, p = fixture()
        p["cohort"] = "heldout_test"
        with self.assertRaises(ValueError): summarize(c,d,q,p)

    def test_decisions_cannot_be_automatically_prefilled(self):
        c,d,q,p = fixture()
        d[0]["signal_classification"] = "artifact"
        with self.assertRaises(ValueError): summarize(c,d,q,p)


if __name__ == "__main__":
    unittest.main()
