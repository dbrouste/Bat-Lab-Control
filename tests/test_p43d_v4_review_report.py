"""P4.3d contracts on synthetic P4.3b metadata; never open P3 or real WAVs."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from scripts.p43a_review_audit import sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, V4_COLUMNS, V4_FLAGS, canonical_flags, render_markdown,
    summarize,
)


def write_csv(path, rows, headers):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def build_fixture(tmp, scored=0):
    root = Path(tmp) / "p43b-positive-paired-review-45084468299"
    (root / "cases").mkdir(parents=True)
    (root / "analyser_workspace").mkdir()
    cases, queue, manifest, decisions = [], [], [], []
    for i in range(5):
        wav_rel = f"calibration/wav/pos{i}/example{i}.wav"
        json_rel = f"calibration/annotations/pos{i}.json"
        wav = root / "analyser_workspace" / wav_rel
        ann = root / "analyser_workspace" / json_rel
        wav.parent.mkdir(parents=True)
        ann.parent.mkdir(parents=True, exist_ok=True)
        wav.write_bytes(b"synthetic-not-a-valid-WAV")
        ann.write_text("{}", encoding="utf-8")
        manifest.append({"partition": "calibration", "dataset_wav": wav_rel,
                         "dataset_json": json_rel, "wav_sha256": sha256(wav),
                         "json_sha256": sha256(ann)})
        for offset in range(4):
            n = 55 + 4*i + offset
            case_id = f"p42g_{n:03d}"
            case = {
                "case_id": case_id, "queue": "duration_p42g",
                "review_category": "positive_preserved_near_boundary",
                "pair_replay_verified": True,
                "review_visualization_mode": "pinned_v4_manual_pair_only",
                "workspace_wav": wav_rel,
                "manual_chirp_id": str(n),
                "review_navigation_chirp_id": str(n),
                "paired_v4_chirp_id": str(n+100),
            }
            cases.append(case)
            (root/"cases"/(case_id+".json")).write_text(json.dumps(case), encoding="utf-8")
            queue.append({"case_id":case_id, "partition":"calibration",
                          "wav":wav_rel,"annotation":json_rel,
                          "chirp_id":str(n)})
            old = dict.fromkeys((*BASE_COLUMNS, *V4_COLUMNS), "")
            old.update({"case_id":case_id, "queue":"duration_p42g",
                        "revision":"0"})
            decisions.append(old)
            human = dict(old, revision="1",
                         signal_classification=("artifact" if n == 56 else "true_chirp"),
                         annotation_assessment=("not_applicable" if n == 56 else "correct"),
                         confidence="high", reviewer="Human",
                         reviewed_utc="2026-11-22T00:00:00Z",
                         notes="Old manual review preserved")
            decisions.append(human)
            if n - 55 < scored:
                v4status = ("issues" if n % 3 == 0 else
                            "correct" if n % 3 == 1 else "undetermined")
                flags = "freq_start|time_end" if v4status == "issues" else ""
                revision = dict(human, revision="2",
                                v4_tracking_status=v4status,
                                v4_tracking_flags=flags, v4_tracking_other="")
                decisions.append(revision)
    (root/"review_cases.json").write_text(json.dumps(cases), encoding="utf-8")
    write_csv(root/"duration_p42g.analyser.csv",queue,
              ("case_id","partition","wav","annotation","chirp_id"))
    write_csv(root/"analyser_workspace"/"manifest.csv",manifest,
              ("partition","dataset_wav","dataset_json","wav_sha256","json_sha256"))
    write_csv(root/"human_decisions.csv",decisions,(*BASE_COLUMNS,*V4_COLUMNS))
    fingerprints = ["review_cases.json", "duration_p42g.analyser.csv",
                    "analyser_workspace/manifest.csv"]
    fingerprints += [f"cases/p42g_{i:03d}.json" for i in range(55,75)]
    index = {"schema":"scientific_error_review_v1", "cohort":"development",
             "status":"complete", "queue":"duration_p42g", "cases":20,
             "review_only_paired_v4_manual":True,
             "source_review_run":"45011988126",
             "source_human_review_audit_run":"45014701333",
             "scientific_calculations_executed":False,
             "files":{name:sha256(root/name) for name in fingerprints}}
    (root/"review_manifest.json").write_text(json.dumps(index), encoding="utf-8")
    return root


class V4ReportTests(unittest.TestCase):
    def test_pending_treats_historic_decisions_as_unreviewed_v4(self):
        with tempfile.TemporaryDirectory() as temp:
            root = build_fixture(temp)
            before = (root/"human_decisions.csv").read_bytes()
            report = summarize(root)
            self.assertEqual(report["status"], "p43d_paired_v4_review_pending")
            self.assertEqual(report["v4_unscored"], 20)
            self.assertEqual(report["v4_scored"], 0)
            self.assertEqual(report["v4_status_counts"], {"not_reviewed": 20})
            self.assertEqual(report["v4_issue_counts_nonexclusive"],
                             {key:0 for key in V4_FLAGS})
            self.assertEqual(report["recordings_with_unscored_cases"],5)
            self.assertEqual(report["p42g_056"]["v4_status"], "not_reviewed")
            self.assertEqual((root/"human_decisions.csv").read_bytes(), before)

    def test_completed_report_nonexclusive_flags_and_wav_clustering(self):
        with tempfile.TemporaryDirectory() as temp:
            report = summarize(build_fixture(temp, 20))
            self.assertEqual(report["status"],"p43d_paired_v4_review_complete")
            self.assertEqual(report["v4_unscored"],0)
            self.assertEqual(report["v4_scored"],20)
            self.assertEqual(sum(report["v4_status_counts"].values()),20)
            self.assertEqual(report["source_calibration_wavs"],5)
            self.assertEqual(report["v4_issue_counts_nonexclusive"]["freq_start"],
                             report["v4_issue_counts_nonexclusive"]["time_end"])
            self.assertEqual(report["v4_issue_combinations"],
                             {"freq_start + time_end": report["v4_cases_with_any_issue"]})
            self.assertEqual(sum(r["cases"] for r in
                                 report["recording_cluster_counts_anonymized"]),20)
            self.assertEqual(report["manual_annotation_assessment_among_v4_scored"]
                             ["not_applicable"],1)
            self.assertIn("p42g_056", report["reference_signal_disagreement_case_ids"])
            self.assertFalse(report["production_v4_changed"])
            self.assertFalse(report["p3_independent_test_reopened"])
            self.assertIn("en attente : **0**",render_markdown(report))

    def test_only_reviewed_cases_in_denominators(self):
        with tempfile.TemporaryDirectory() as temp:
            report = summarize(build_fixture(temp,3))
            self.assertEqual(report["v4_scored"],3)
            self.assertEqual(report["v4_unscored"],17)
            self.assertEqual(sum(report["signal_classes_among_v4_scored"].values()),3)
            self.assertEqual(len(report["pending_case_ids"]),17)
            self.assertEqual(report["recordings_with_unscored_cases"],5)

    def test_invalid_v4_other_must_be_explained(self):
        with self.assertRaisesRegex(ValueError,"Other"):
            canonical_flags("issues","other","")
        self.assertEqual(canonical_flags("issues","other","Ridge drift"),["other"])
        with self.assertRaises(ValueError):
            canonical_flags("correct","freq_end","")
        with self.assertRaises(ValueError):
            canonical_flags("issues","freq_end|freq_end","")
        with self.assertRaises(ValueError):
            canonical_flags("undetermined","time_start","")

    def test_fingerprint_tamper_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root=build_fixture(temp)
            with (root/"review_cases.json").open("a",encoding="utf-8") as f:
                f.write("\n ")
            with self.assertRaisesRegex(ValueError,"immutable"):
                summarize(root)

    def test_duplicate_or_out_of_order_decisions_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = build_fixture(temp,2)
            path = root/"human_decisions.csv"
            with path.open(encoding="utf-8-sig",newline="") as stream:
                reader=csv.DictReader(stream)
                rows=list(reader)
            rows.append(dict(rows[-1]))
            write_csv(path,rows,(*BASE_COLUMNS,*V4_COLUMNS))
            with self.assertRaisesRegex(ValueError,"revision"):
                summarize(root)

    def test_foreign_cohort_case_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root=build_fixture(temp)
            c=root/"review_cases.json"
            cases=json.loads(c.read_text())
            cases[0]["review_category"]="negative_retained_near_boundary"
            c.write_text(json.dumps(cases))
            index=root/"review_manifest.json"
            data=json.loads(index.read_text())
            data["files"]["review_cases.json"]=sha256(c)
            index.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                summarize(root)

    def test_no_v4_columns_on_legacy_decisions_still_pending(self):
        with tempfile.TemporaryDirectory() as temp:
            root=build_fixture(temp)
            path=root/"human_decisions.csv"
            with path.open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.DictReader(f))
            write_csv(path,[{k:r.get(k,"") for k in BASE_COLUMNS} for r in rows],
                      BASE_COLUMNS)
            report=summarize(root)
            self.assertEqual(report["v4_unscored"],20)


if __name__ == "__main__":
    unittest.main()
