import csv
import tempfile
import unittest
from pathlib import Path

from scripts import audit_morphology_review as audit


class ReviewTests(unittest.TestCase):
    def cases(self):
        return [
            {"case_id": f"morph_{g}_{i}", "review_category":
             "review_candidate_on_no_chirp_wav" if g == 3 else "review_manually_annotated_chirp",
             "review_priority": g, "review_only_marker": g == 3}
            for g, n in ((1, 6), (2, 16), (3, 13)) for i in range(n)
        ]

    def test_pending_is_not_rejected_or_confirmed(self):
        cases = self.cases()
        result = audit.summarize(cases, {}, {c["case_id"]: 0 for c in cases})
        self.assertEqual(result["pending"], 35)
        self.assertFalse(result["scientific_promotion_authorized"])
        self.assertEqual(result["cohorts"]["negative"]["negative_artifact_or_echo"], 0)

    def test_negative_true_chirp_is_label_conflict(self):
        cases = self.cases()
        key = next(c["case_id"] for c in cases if c["review_only_marker"])
        revisions = {c["case_id"]: int(c["case_id"] == key) for c in cases}
        result = audit.summarize(cases, {key: {"signal_classification": "true_chirp",
            "annotation_assessment": "not_applicable", "confidence": "high"}}, revisions)
        self.assertEqual(result["cohorts"]["negative"]["negative_true_chirp_label_conflict"], 1)
        self.assertEqual(result["pending"], 34)

    def test_latest_revision_and_no_write(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "human_decisions.csv"
            empty = {"case_id": "morph_a", "queue": "morphology",
                     **dict.fromkeys(audit.FIELDS, ""), "revision": ""}
            revised = {**empty, "revision": "1", "signal_classification": "echo",
                       "annotation_assessment": "not_applicable", "confidence": "high",
                       "notes": "review", "reviewer": "human", "reviewed_utc": "2026-11-21T00:00:00+00:00"}
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(empty))
                w.writeheader()
                w.writerows([empty, revised])
            payload = path.read_bytes()
            latest, rev, _ = audit.read_decisions(path, {"morph_a"})
            self.assertEqual(rev["morph_a"], 1)
            self.assertEqual(latest["morph_a"]["signal_classification"], "echo")
            self.assertEqual(path.read_bytes(), payload)

    def test_reject_prefilled_initial_decision(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "human_decisions.csv"
            row = {"case_id": "morph_a", "queue": "morphology",
                   **dict.fromkeys(audit.FIELDS, ""), "signal_classification": "true_chirp"}
            with path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(row))
                w.writeheader()
                w.writerow(row)
            with self.assertRaisesRegex(ValueError, "initial human decisions"):
                audit.read_decisions(path, {"morph_a"})


if __name__ == "__main__":
    unittest.main()
