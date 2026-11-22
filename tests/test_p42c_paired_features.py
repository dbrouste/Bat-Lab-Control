"""Synthetic fail-closed contracts for P4.2c without audio or any test split."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from scripts.p30_freeze_inventory import MANIFEST_SHA, DETECTOR_SHA, P2_SHA
from scripts.p42c_paired_features import (
    validated_cohorts, classify_with_manual, summarize_feature_rows, discover_calibration_annotations,
)


def fixture():
    positives = [{
        "file": f"calibration/wav/positive{i % 37:02d}.wav", "chirp_id": str(i),
        "baseline_matched": "True" if i < 401 else "False",
        "baseline_tracked": "True" if i < 390 else "False",
    } for i in range(493)]
    negatives = [{
        "wav": f"calibration/wav/negative{i:03d}.wav",
        "baseline_candidates": str(677 if i == 0 else 0),
        "baseline_tracked_proposals": str(524 if i == 0 else 0),
    } for i in range(203)]
    p2 = {
        "status": "complete", "dataset_manifest_sha256": MANIFEST_SHA,
        "p2_experiment_sha": P2_SHA, "p0_detector_sha": DETECTOR_SHA,
        "manual_references": 493, "positive_wavs": 37, "reviewed_negative_wavs": 203,
        "positive_annotations_exhaustive": False,
        "baseline": {
            "matched": 401, "tracked": 390, "negative_candidates": 677,
            "negative_tracked_proposals": 524,
        }, "gate": {"authorized_for_scientific_merge": False}
    }
    return positives, negatives, p2


class Contracts(unittest.TestCase):

    def test_recursive_calibration_annotation_discovery(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            nested = root / "session" / "review"
            nested.mkdir(parents=True)
            (nested / "one.json").write_text(
                json.dumps({"files": {"one.wav": {"review_status": "no_chirp"}}}),
                encoding="utf-8")
            result = discover_calibration_annotations(
                root, {"calibration/wav/one.wav"})
            self.assertEqual(result["calibration/wav/one.wav"]["review_status"], "no_chirp")

    def test_same_basename_in_distinct_sessions_resolves_without_collision(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            for session in ("session_A", "session_B"):
                folder = root / session
                folder.mkdir(parents=True)
                (folder / "annotations.json").write_text(
                    json.dumps({"files": {"recording.wav": {"session": session}}}),
                    encoding="utf-8")
            expected = {
                "calibration/wav/session_A/recording.wav",
                "calibration/wav/session_B/recording.wav",
            }
            actual = discover_calibration_annotations(root, expected)
            self.assertEqual(set(actual), expected)
            self.assertEqual(actual["calibration/wav/session_A/recording.wav"]["session"], "session_A")
            self.assertEqual(actual["calibration/wav/session_B/recording.wav"]["session"], "session_B")

    def test_nested_session_with_original_key_prefix(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            folder = root / "session_A"
            folder.mkdir(parents=True)
            (folder / "annotations.json").write_text(
                json.dumps({"files": {"oldfolder/recording.wav": {"review_status": "no_chirp"}}}),
                encoding="utf-8")
            expected = {"calibration/wav/session_A/recording.wav"}
            actual = discover_calibration_annotations(root, expected)
            self.assertEqual(set(actual), expected)

    def test_duplicate_nested_annotation_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            root.mkdir(parents=True)
            for name in ("a.json", "b.json"):
                (root / name).write_text(
                    json.dumps({"files": {"one.wav": {"review_status": "no_chirp"}}}),
                    encoding="utf-8")
            with self.assertRaises(ValueError):
                discover_calibration_annotations(root, {"calibration/wav/one.wav"})

    def test_missing_calibration_annotation_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            root.mkdir(parents=True)
            with self.assertRaises(ValueError):
                discover_calibration_annotations(root, {"calibration/wav/one.wav"})


    def test_calibration_json_windows_prefixed_key(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "calibration" / "annotations"
            root.mkdir(parents=True)
            (root / "cases.json").write_text(
                json.dumps({"files": {"original\\\\recording.wav": {"review_status": "no_chirp"}}}),
                encoding="utf-8")
            result = discover_calibration_annotations(root, {"calibration/wav/recording.wav"})
            self.assertEqual(len(result), 1)

    def test_valid_frozen_calibration_only(self):
        by_wav, neg, tracked = validated_cohorts(*fixture())
        self.assertEqual((len(by_wav), len(neg), tracked), (37, 203, 390))

    def test_unannotated_positive_is_never_negative(self):
        pairs = {
            "a": {"baseline_matched": "True"},
            "b": {"baseline_matched": "False"}
        }
        self.assertEqual(classify_with_manual([("a",), ("b",)], {0: 4}, pairs), {4: "a"})

    def test_false_match_flag_rejected(self):
        pairs = {"a": {"baseline_matched": "False"}}
        with self.assertRaises(ValueError):
            classify_with_manual([("a",)], {0: 2}, pairs)

    def test_duplicate_candidate_assignment_rejected(self):
        pairs = {"a": {"baseline_matched": "True"},
                 "b": {"baseline_matched": "True"}}
        with self.assertRaises(ValueError):
            classify_with_manual([("a",), ("b",)], {0: 4, 1: 4}, pairs)

    def test_unreviewed_negative_in_positive_rejected(self):
        x = list(fixture()); x[1][0]["wav"] = x[0][0]["file"]
        with self.assertRaises(ValueError): validated_cohorts(*x)

    def test_heldout_path_rejected(self):
        x = list(fixture()); x[0][0]["file"] = "test/wav/a.wav"
        with self.assertRaises(ValueError): validated_cohorts(*x)

    def test_missing_p2_baseline_rejected(self):
        x = list(fixture()); x[2]["baseline"]["tracked"] = 391
        with self.assertRaises(ValueError): validated_cohorts(*x)

    def test_positive_annotations_completeness_must_be_false(self):
        x = list(fixture()); x[2]["positive_annotations_exhaustive"] = True
        with self.assertRaises(ValueError): validated_cohorts(*x)

    def test_summary_conserves_classes(self):
        rows = [
            {"cohort": "manual_matched_v4_tracked", "calibration_wav": "calibration/wav/a.wav",
             "track_duration_ms": 2.1},
            {"cohort": "reviewed_no_chirp_v4_tracked_proposal",
             "calibration_wav": "calibration/wav/b.wav", "track_duration_ms": 1.0},
        ]
        s = summarize_feature_rows(rows, 1, 1)
        self.assertEqual(s["manual_matched_v4_tracked"]["features"]["track_duration_ms"]["median"], 2.1)
        self.assertEqual(s["reviewed_no_chirp_v4_tracked_proposal"]["count"], 1)

    def test_nonfinite_feature_rejected(self):
        rows = [{"cohort": "manual_matched_v4_tracked",
                 "calibration_wav": "calibration/wav/a.wav",
                 "track_duration_ms": float("nan")}]
        with self.assertRaises(ValueError): summarize_feature_rows(rows, 1, 0)

    def test_missing_negative_row_rejected(self):
        x = list(fixture()); x[1].pop()
        with self.assertRaises(ValueError): validated_cohorts(*x)


if __name__ == "__main__":
    unittest.main()
