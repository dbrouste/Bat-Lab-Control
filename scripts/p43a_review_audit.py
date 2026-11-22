"""P4.3a: non-destructive human-review audit; no detector/audio/test reads.

Uses the sealed P4.2h project and append-only decisions. Distinguishes
recording-level clustering from candidate-level counts, and flags inconsistent
positive judgments without modifying reference annotations.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

RUN = "45011988126"
QUEUE = "duration_p42g"
GROUPS = {
    "negative_suppressed_unadjudicated": 54,
    "positive_preserved_near_boundary": 20,
    "negative_retained_near_boundary": 20,
}
ALLOWED_SIGNALS = {"true_chirp", "artifact", "echo", "ambiguous",
                   "other", "undetermined"}
ALLOWED_ANNOTATION = {"correct", "annotation_error", "ambiguous",
                      "not_applicable", "not_evaluated"}
ALLOWED_CONFIDENCE = {"low", "medium", "high"}
FIELDS = ("case_id", "queue", "signal_classification", "annotation_assessment",
          "confidence", "notes", "reviewer", "reviewed_utc", "evidence",
          "other_cause", "revision")


def require(condition, text):
    if not condition:
        raise ValueError(text)


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv(path, columns):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        found = list(reader.fieldnames or [])
        require(len(found) == len(set(found)) and set(columns).issubset(found),
                "missing/duplicate CSV columns")
        rows = list(reader)
    require(all(None not in r and all(v is not None for v in r.values())
                for r in rows), "malformed CSV row")
    return rows


def summarize(review_cases, decision_rows, queue_rows, provenance):
    require(provenance.get("schema") == "scientific_error_review_v1"
            and provenance.get("cohort") == "development"
            and provenance.get("status") == "complete"
            and provenance.get("queue") == QUEUE
            and provenance.get("cases") == 94
            and provenance.get("scientific_calculations_executed") is False,
            "not the sealed calibration review")
    require(len(review_cases) == len(queue_rows) == 94, "missing review identities")
    cases = {}
    by_wav = defaultdict(list)
    for c in review_cases:
        case_id = c.get("case_id")
        group = c.get("review_category")
        wav = c.get("input_dataset_wav")
        require(isinstance(case_id, str) and case_id.startswith("p42g_")
                and case_id not in cases
                and group in GROUPS
                and isinstance(wav, str) and wav.startswith("calibration/wav/")
                and not any(x in ("", ".", "..") for x in wav.split("/"))
                and chr(92) not in wav and ":" not in wav,
                "invalid case identity/cohort or non-calibration WAV")
        cases[case_id] = c
        by_wav[wav].append(c)
    require(Counter(c["review_category"] for c in review_cases) == GROUPS,
            "cohort count drift")
    require(set(cases) == {f"p42g_{i:03d}" for i in range(1, 95)},
            "case IDs changed")
    require(len(by_wav) == 49, "calibration recording count changed")
    require(len({r.get("case_id") for r in queue_rows}) == 94
            and all(r.get("case_id") in cases and r.get("partition") == "calibration"
                    and r.get("chirp_id") ==
                    str(cases[r["case_id"]].get("review_navigation_chirp_id"))
                    for r in queue_rows), "case/navigation pairing changed")
    latest = {}
    revisions = {}
    initial = set()
    for row in decision_rows:
        case_id = row.get("case_id")
        require(case_id in cases and row.get("queue") == QUEUE,
                "decision identity does not belong to frozen review")
        raw_rev = row.get("revision") or "0"
        require(raw_rev.isdigit(), "invalid revision number")
        revision = int(raw_rev)
        require(revision == revisions.get(case_id, -1) + 1,
                "missing/duplicate/out-of-order decision revisions")
        revisions[case_id] = revision
        if revision == 0:
            require(case_id not in initial and
                    not any(row.get(k) for k in
                        ("signal_classification", "annotation_assessment",
                         "reviewer", "reviewed_utc")),
                    "initial decision must be unfilled")
            initial.add(case_id)
        else:
            require(row.get("signal_classification") in ALLOWED_SIGNALS
                    and row.get("annotation_assessment") in ALLOWED_ANNOTATION
                    and row.get("confidence") in ALLOWED_CONFIDENCE
                    and bool(row.get("reviewer"))
                    and bool(row.get("reviewed_utc"))
                    and bool(row.get("notes")),
                    "incomplete or malformed human decision")
        latest[case_id] = row
    require(set(initial) == set(cases) and set(latest) == set(cases),
            "missing initial or last decision row")
    pending = [case_id for case_id, r in latest.items()
               if not r.get("reviewed_utc")]
    summary_by_group = {}
    wav_cohorts = {}
    contradictory = []
    for name, expected in GROUPS.items():
        matches = [case_id for case_id, c in cases.items()
                   if c["review_category"] == name]
        decisions = [latest[x] for x in matches]
        require(len(matches) == expected, "cohort membership drift")
        summary_by_group[name] = {
            "cases": len(matches),
            "reviewed": sum(bool(d.get("reviewed_utc")) for d in decisions),
            "signal_classes": dict(sorted(Counter(
                d.get("signal_classification") or "pending" for d in decisions).items())),
            "annotation_assessments": dict(sorted(Counter(
                d.get("annotation_assessment") or "pending" for d in decisions).items())),
            "confidence": dict(sorted(Counter(
                d.get("confidence") or "pending" for d in decisions).items())),
            "distinct_calibration_wavs": len({cases[x]["input_dataset_wav"]
                                              for x in matches}),
        }
        wav_counts = Counter(cases[x]["input_dataset_wav"] for x in matches)
        wav_cohorts[name] = {
            "wavs": len(wav_counts),
            "max_reviewed_cases_per_wav": max(wav_counts.values()),
            "wavs_with_multiple_cases": sum(v > 1 for v in wav_counts.values()),
            "distribution_cases_per_wav": dict(sorted(Counter(wav_counts.values()).items())),
        }
        if name == "positive_preserved_near_boundary":
            contradictory = sorted(x for x in matches if
                latest[x].get("signal_classification") != "true_chirp")
    # Do not turn subjective notes into authoritative machine labels.
    # A flag for reinspection is not an automatic dataset correction.
    return {
        "schema_version": 1,
        "status": "p43a_calibration_human_review_audit_only",
        "source_review_run": RUN,
        "cases_total": len(cases),
        "decisions_history_rows": len(decision_rows),
        "reviewed_cases": len(cases) - len(pending),
        "pending_cases_count": len(pending),
        "pending_case_ids": sorted(pending),
        "per_group": summary_by_group,
        "per_wav_cluster_diagnostics": wav_cohorts,
        "positive_reference_conflict_case_ids": contradictory,
        "case_056": {
            "cohort": cases["p42g_056"]["review_category"],
            "signal_classification": latest["p42g_056"].get("signal_classification") or "",
            "annotation_assessment": latest["p42g_056"].get("annotation_assessment") or "",
            "navigation_matches_original_manual_chirp_id": (
                str(cases["p42g_056"]["manual_chirp_id"]) ==
                str(cases["p42g_056"]["review_navigation_chirp_id"])),
            "original_v4_candidate_index": cases["p42g_056"]["original_v4_candidate_index"],
            "positive_v4_trajectory_was_drawn_in_export":
                False,  # P4.2h original exporter adds auto curves only for NEG
            "requires_targeted_reinspection": True,
        },
        "interpretation": [
            "Reviewed negatives are V4 tracked proposals on explicit no_chirp WAVs, not measured app-level alarms.",
            "The 20 positive controls are conditional on V4 matched/tracked references, not all manual references.",
            "Case p42g_056 is a disagreement needing visual side-by-side replay of the correct original V4 candidate and manual chirp.",
            "Audio trajectory not displayed for positive controls in original P4.2h exporter; textual statements about auto/manual geometric offset are not validated measurements.",
            "No independent held-out P3 test reused and no production filter promoted.",
        ],
        "independent_validation": False,
        "v4_detector_changed": False,
        "p3_independent_test_reopened": False,
        "scientific_merge_authorized": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    a = parser.parse_args()
    root = a.project.resolve()
    out = a.output.resolve()
    require(root.name == "p42h-duration-review-"+RUN and root.is_dir(),
            "only original P4.2h calibration review project permitted")
    require(not out.exists() and not out.is_relative_to(root)
            and not root.is_relative_to(out), "output must be new, outside review")
    provenance = json.loads((root/"review_manifest.json").read_text(encoding="utf-8"))
    declared_hashes = provenance.get("files", {})
    require(isinstance(declared_hashes, dict) and declared_hashes,
            "no immutable index hashes")
    for name in ("review_cases.json", "duration_p42g.analyser.csv",
                 "analyser_workspace/manifest.csv"):
        require(name in declared_hashes, "missing mandatory immutable fingerprint")
    for relpath, h in declared_hashes.items():
        require(isinstance(relpath, str) and
                not Path(relpath).is_absolute() and
                not any(x in ("", ".", "..") for x in relpath.replace(chr(92),"/").split("/")),
                "invalid review fingerprint path")
        path = (root/relpath).resolve()
        require(path.is_relative_to(root) and path.is_file() and sha256(path) == h,
                "immutable review source changed")
    cases = json.loads((root/"review_cases.json").read_text(encoding="utf-8"))
    queue = read_csv(root/"duration_p42g.analyser.csv",
                     ("case_id", "partition", "chirp_id"))
    decisions = read_csv(root/"human_decisions.csv", FIELDS)
    report = summarize(cases, decisions, queue, provenance)
    report["decision_csv_sha256"] = sha256(root/"human_decisions.csv")
    out.mkdir(parents=True, exist_ok=False)
    (out/"summary.json").write_text(json.dumps(report, indent=2,
                              ensure_ascii=False, allow_nan=False)+"\n",
                              encoding="utf-8")
    print("P43A_REVIEW: "+json.dumps({
        "status": report["status"], "cases": report["cases_total"],
        "reviewed": report["reviewed_cases"],
        "pending": report["pending_cases_count"],
        "positive_conflicts": report["positive_reference_conflict_case_ids"],
        "group_scores": {k:v["signal_classes"] for k,v in report["per_group"].items()},
        "wav_groups": {k:v["distinct_calibration_wavs"] for k,v in report["per_group"].items()},
        "output": str(out),
    }, ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
