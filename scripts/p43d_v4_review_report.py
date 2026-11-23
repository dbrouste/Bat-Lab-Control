"""P4.3d: read-only scientific summary of manually inspected V4 positive pairs.

Reads only the frozen P4.3b calibration review project and its append-only
human_decisions.csv; never reads the sealed P3 test or production detector.
The optional V4 fields are separate from the old signal/manual judgments.
No unaudited true/false positive rates, statistics of independence, or
automatic "ground truth" relabeling.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.p43a_review_audit import read_csv, require, sha256

REVIEW_RUN = "45084468299"
QUEUE = "duration_p42g"
COHORT = "positive_preserved_near_boundary"
REVIEW_CASES = {f"p42g_{i:03d}" for i in range(55, 75)}
REVIEW_WAVS = 5
V4_STATUSES = {"correct", "issues", "undetermined"}
V4_FLAGS = (
    "freq_start", "freq_end", "freq_whole",
    "time_start", "time_end", "on_noise", "other",
)
SIGNALS = {"true_chirp", "artifact", "echo", "ambiguous", "other", "undetermined"}
ANNOTATIONS = {"correct", "annotation_error", "ambiguous", "not_applicable",
               "not_evaluated"}
CONFIDENCES = {"low", "medium", "high"}
BASE_COLUMNS = (
    "case_id", "queue", "signal_classification", "annotation_assessment",
    "confidence", "notes", "reviewer", "reviewed_utc", "evidence",
    "other_cause", "revision",
)
V4_COLUMNS = ("v4_tracking_status", "v4_tracking_flags", "v4_tracking_other")


def safe_project_path(root: Path, relative: str) -> Path:
    require(isinstance(relative, str) and relative and not relative.startswith(("/", "\\"))
            and ":" not in relative and not any(p in ("", ".", "..")
                                                 for p in relative.replace("\\", "/").split("/")),
            "unsafe path in sealed native review")
    target = (root / relative.replace("\\", "/")).resolve()
    require(target.is_relative_to(root.resolve()), "review project path escapes root")
    return target


def validate_report_input(project: Path):
    project = project.resolve()
    require(project.is_dir() and project.name == "p43b-positive-paired-review-" + REVIEW_RUN,
            "only sealed P4.3b positive calibration project is permitted")
    index = json.loads((project / "review_manifest.json").read_text(encoding="utf-8-sig"))
    require(index.get("schema") == "scientific_error_review_v1"
            and index.get("cohort") == "development"
            and index.get("status") == "complete"
            and index.get("queue") == QUEUE
            and index.get("cases") == 20
            and index.get("review_only_paired_v4_manual") is True
            and index.get("source_review_run") == "45011988126"
            and index.get("source_human_review_audit_run") == "45014701333"
            and index.get("scientific_calculations_executed") is False,
            "review is not the verified P4.3b calibration cohort")
    hashes = index.get("files")
    require(isinstance(hashes, dict), "review provenance index missing")
    required = {"review_cases.json", "duration_p42g.analyser.csv",
                "analyser_workspace/manifest.csv"} | {
                f"cases/{case_id}.json" for case_id in REVIEW_CASES}
    require(required.issubset(set(hashes)), "review immutable metadata missing")
    for rel, hashed in hashes.items():
        require(isinstance(hashed, str) and len(hashed) == 64
                and all(c in "0123456789abcdef" for c in hashed),
                "invalid review fingerprint value")
        path = safe_project_path(project, rel)
        require(path.is_file() and sha256(path) == hashed,
                "immutable review metadata has changed")
    cases = json.loads((project / "review_cases.json").read_text(encoding="utf-8-sig"))
    queue = read_csv(project / "duration_p42g.analyser.csv",
                     ("case_id", "partition", "chirp_id", "wav", "annotation"))
    manifest = read_csv(project / "analyser_workspace" / "manifest.csv",
                        ("partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256"))
    require(len(cases) == len(queue) == 20 and len(manifest) == REVIEW_WAVS,
            "review case/recording count mismatch")
    by_id = {}
    wavs = defaultdict(list)
    for case in cases:
        key = case.get("case_id")
        wav = case.get("workspace_wav")
        require(key in REVIEW_CASES and key not in by_id and case.get("queue") == QUEUE
                and case.get("review_category") == COHORT
                and case.get("pair_replay_verified") is True
                and case.get("review_visualization_mode") == "pinned_v4_manual_pair_only"
                and str(case.get("paired_v4_chirp_id")) != str(case.get("manual_chirp_id"))
                and str(case.get("manual_chirp_id")) ==
                    str(case.get("review_navigation_chirp_id")),
                "case identity or paired manual/V4 link invalid")
        require(isinstance(wav, str) and wav.startswith("calibration/wav/"),
                "non-calibration WAV in P4.3b")
        safe_project_path(project / "analyser_workspace", wav)
        by_id[key] = case
        wavs[wav].append(key)
        detail = json.loads(safe_project_path(project, f"cases/{key}.json").read_text(encoding="utf-8"))
        require(detail == case, "case annex is inconsistent with case manifest")
    require(set(by_id) == REVIEW_CASES and len(wavs) == REVIEW_WAVS,
            "not the expected original 20 matched reference cases / 5 WAVs")
    require(len({row["case_id"] for row in queue}) == 20, "duplicate queue case ID")
    for row in queue:
        case = by_id.get(row["case_id"])
        require(case is not None and row["partition"] == "calibration"
                and row["wav"] == case["workspace_wav"]
                and row["chirp_id"] == str(case["manual_chirp_id"]),
                "review navigation does not match original manual reference")
    manifest_by_wav = {row["dataset_wav"]: row for row in manifest}
    require(len(manifest_by_wav) == REVIEW_WAVS
            and set(manifest_by_wav) == set(wavs), "not the five pinned copied WAVs")
    # JSON copies may be edited by the analyser during review; their fingerprints
    # are not immutable case metadata. Do not read/write/compare their
    # annotations as scientific evidence here.
    for row in manifest:
        require(row["partition"] == "calibration"
                and safe_project_path(project / "analyser_workspace",
                                      row["dataset_json"]).is_file(),
                "copied calibration annotation manifest invalid")
    return by_id, wavs


def canonical_flags(status, raw_flags, other):
    """Validate and canonicalize non-exclusive human V4 defect categories."""
    status = str(status or "").strip()
    raw_flags = str(raw_flags or "").strip()
    other = str(other or "").strip()
    require(status in V4_STATUSES, "unknown V4 quality assessment")
    flags = [f.strip() for f in raw_flags.split("|") if f.strip()]
    require(len(flags) == len(set(flags)) and
            all(f in V4_FLAGS for f in flags), "invalid or duplicate V4 defect label")
    if status == "issues":
        require(bool(flags), "V4 issues status without a selected issue")
    else:
        require(not flags and not other, "no-defect/non-evaluable status has issue fields")
    require(("other" in flags) == bool(other),
            "V4 Other must be selected and described together")
    return [f for f in V4_FLAGS if f in flags]


def latest_decisions(rows, cases):
    revisions = {}
    latest = {}
    historic = set()
    for row in rows:
        key = row.get("case_id")
        require(key in cases and row.get("queue") == QUEUE,
                "decision is not from the positive matched calibration queue")
        revision = str(row.get("revision") or "0")
        require(revision.isdigit(), "review revision is not numeric")
        number = int(revision)
        require(number == revisions.get(key, -1) + 1,
                "decision revision missing, duplicated or out of order")
        revisions[key] = number
        if number == 0:
            require(key not in historic and
                    not any(row.get(k) for k in
                            ("signal_classification", "annotation_assessment",
                             "reviewed_utc", "reviewer", *V4_COLUMNS)),
                    "original initial decision was not blank")
            historic.add(key)
        else:
            require(row.get("signal_classification") in SIGNALS
                    and row.get("annotation_assessment") in ANNOTATIONS
                    and row.get("confidence") in CONFIDENCES
                    and bool(row.get("reviewer")) and bool(row.get("reviewed_utc"))
                    and bool(row.get("notes")),
                    "human reviewed decision is malformed")
            status = str(row.get("v4_tracking_status") or "")
            if status:
                canonical_flags(status, row.get("v4_tracking_flags"),
                                row.get("v4_tracking_other"))
            else:
                require(not row.get("v4_tracking_flags") and
                        not row.get("v4_tracking_other"),
                        "V4 issue tags provided without an explicit review status")
        latest[key] = row
    require(set(historic) == set(cases) and set(latest) == set(cases),
            "missing initial or current decision for one of 20 cases")
    return latest


def summarize(project: Path):
    project = project.resolve()
    cases, wavs = validate_report_input(project)
    rows = read_csv(project / "human_decisions.csv", BASE_COLUMNS)
    current = latest_decisions(rows, cases)
    status_counts = Counter()
    flag_counts = Counter()
    flag_pairs = Counter()
    issues_per_case = Counter()
    signals = Counter()
    manual_annotations = Counter()
    crossings = Counter()
    confidence_counts = Counter()
    pending = []
    cases_with_issue = []
    undecidable = []
    contradictory = []
    wav_summary = []
    for wav_i, wav in enumerate(sorted(wavs), 1):
        reviewed_in_wav = []
        with_issue_in_wav = []
        for case_id in sorted(wavs[wav]):
            row = current[case_id]
            status = (row.get("v4_tracking_status") or "").strip()
            if not status:
                status_counts["not_reviewed"] += 1
                pending.append(case_id)
                continue
            require(status in V4_STATUSES, "unrecognized human V4 status")
            labels = canonical_flags(status, row.get("v4_tracking_flags"),
                                     row.get("v4_tracking_other"))
            status_counts[status] += 1
            reviewed_in_wav.append(case_id)
            signals[row["signal_classification"]] += 1
            manual_annotations[row["annotation_assessment"]] += 1
            confidence_counts[row["confidence"]] += 1
            crossings[f'{row["annotation_assessment"]} + {status}'] += 1
            issues_per_case[len(labels)] += 1
            for i, label in enumerate(labels):
                flag_counts[label] += 1
                for second in labels[i+1:]:
                    flag_pairs[f"{label} + {second}"] += 1
            if status == "issues":
                cases_with_issue.append(case_id)
                with_issue_in_wav.append(case_id)
            elif status == "undetermined":
                undecidable.append(case_id)
            if row["signal_classification"] != "true_chirp":
                contradictory.append(case_id)
        wav_summary.append({
            "recording": f"W{wav_i:02d}",
            "cases": len(wavs[wav]),
            "v4_scored": len(reviewed_in_wav),
            "cases_with_v4_issues": len(with_issue_in_wav),
        })
    # Only completed V4 reviews form the denominator. This curated, matched
    # calibration cohort is not an independent experiment or full WAV recall.
    n_scored = 20 - len(pending)
    require(sum(status_counts.values()) == 20 and
            sum(flag_counts.values()) >= status_counts["issues"],
            "review totals internally inconsistent")
    return {
        "schema_version": 1,
        "status": ("p43d_paired_v4_review_complete" if not pending
                   else "p43d_paired_v4_review_pending"),
        "source_run": REVIEW_RUN,
        "cohort": "positive_preserved_near_boundary",
        "review_cases": 20,
        "source_calibration_wavs": REVIEW_WAVS,
        "v4_scored": n_scored,
        "v4_unscored": len(pending),
        "pending_case_ids": sorted(pending),
        "v4_status_counts": dict(sorted(status_counts.items())),
        "v4_cases_with_any_issue": len(cases_with_issue),
        "v4_issue_counts_nonexclusive": {k: flag_counts.get(k, 0) for k in V4_FLAGS},
        "v4_issue_combinations": dict(sorted(flag_pairs.items())),
        "number_of_issues_per_case": {str(k): v for k,v in sorted(issues_per_case.items())},
        "signal_classes_among_v4_scored": dict(sorted(signals.items())),
        "manual_annotation_assessment_among_v4_scored":
            dict(sorted(manual_annotations.items())),
        "manual_vs_v4_status_among_scored": dict(sorted(crossings.items())),
        "confidence_among_v4_scored": dict(sorted(confidence_counts.items())),
        "v4_uncertain_case_ids": sorted(undecidable),
        "reference_signal_disagreement_case_ids": sorted(contradictory),
        "p42g_056": {
            "v4_status": current["p42g_056"].get("v4_tracking_status") or "not_reviewed",
            "signal_classification":
                current["p42g_056"].get("signal_classification") or "",
            "annotation_assessment":
                current["p42g_056"].get("annotation_assessment") or "",
            "v4_review_complete": "p42g_056" not in pending,
        },
        "recording_cluster_counts_anonymized": wav_summary,
        "recordings_with_any_v4_issue":
            sum(r["cases_with_v4_issues"] > 0 for r in wav_summary),
        "recordings_with_unscored_cases":
            sum(r["v4_scored"] != r["cases"] for r in wav_summary),
        "decisions_history_rows": len(rows),
        "decision_csv_sha256": sha256(project / "human_decisions.csv"),
        "interpretation_constraints": [
            "These are 20 curated matched positive controls on five calibration WAVs, not an independent test set.",
            "Issue tags are nonexclusive; their counts must not be summed into a number of defective chirps.",
            "The 20 cases are clustered within five WAVs; they are not statistically independent observations.",
            "Historical true-chirp/manual annotation decisions are not V4 quality judgments.",
            "A missing V4 status is never interpreted as no tracking defect.",
            "Manual visual labels do not quantify geometric tracking errors without a separate acoustic measurement.",
            "No conclusions on V4 false-positive rate, detection recall or scientific filter promotion follow from this report.",
        ],
        "source_review_modified": False,
        "production_v4_changed": False,
        "p3_independent_test_reopened": False,
        "scientific_merge_authorized": False,
    }


def render_markdown(summary):
    lines = [
        "# P4.3d — Bilan des suivis V4 sur références positives",
        "",
        f"Cas évalués : **{summary['v4_scored']}/20** ; "
        f"en attente : **{summary['v4_unscored']}** ; "
        f"enregistrements de calibration : **{summary['source_calibration_wavs']}**.",
        "",
        "## Évaluation globale V4",
        "",
    ]
    for status, label in (("correct", "Aucun défaut"),
                          ("issues", "Défaut(s) observé(s)"),
                          ("undetermined", "Non évaluable"),
                          ("not_reviewed", "Pas encore évalué")):
        lines.append(f"- {label} : {summary['v4_status_counts'].get(status, 0)}")
    lines += ["", "## Défauts cochés (cumulables)", ""]
    for key in V4_FLAGS:
        lines.append(f"- {key} : {summary['v4_issue_counts_nonexclusive'][key]}")
    lines += ["", "## Revue à terminer", ""]
    lines.append(", ".join(summary["pending_case_ids"]) if summary["pending_case_ids"]
                 else "Toutes les évaluations V4 sont enregistrées.")
    lines += [
        "", "## Réserves scientifiques", "",
        "Résultats descriptifs des 20 contrôles positifs appariés provenant de "
        "cinq WAV de calibration. Ne pas assimiler les défauts cumulables "
        "à des chirps indépendants ou à un taux d'erreur V4 global.",
        "",
        "Les annotations d'origine, V4 et le test indépendant P3 restent inchangés.",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    project = args.project.resolve()
    require(not output.exists() and not output.is_relative_to(project)
            and not project.is_relative_to(output),
            "report output must be a new directory outside the review project")
    report = summarize(project)
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    (output / "summary.md").write_text(render_markdown(report), encoding="utf-8")
    print("P43D_REVIEW: " + json.dumps({
        "status": report["status"],
        "scored": report["v4_scored"],
        "pending": report["v4_unscored"],
        "issues": report["v4_cases_with_any_issue"],
        "recordings_with_any_issue": report["recordings_with_any_v4_issue"],
        "output": str(output),
    }, ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
