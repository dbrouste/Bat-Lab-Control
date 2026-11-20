"""Triage a frozen-calibration laboratory report. No audio or annotations read.

All source identities remain in local CSVs; Actions logs contain aggregate counts.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path

EXPECTED_LAB = "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
EXPECTED_DETECTOR = "db919efb8db0bca3692385383762b50e9cd3ae16"
EXPECTED_MANIFEST = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"


def group_snr(value):
    if value is None:
        return "unknown"
    value = float(value)
    if not math.isfinite(value):
        return "unknown"
    if value <= 15:
        return "low_le15"
    if value < 35:
        return "medium_15to35"
    return "high_ge35"


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def summarize(report):
    metadata = report["metadata"]
    frozen = metadata.get("frozen_dataset") or {}
    if metadata.get("status") != "complete":
        raise ValueError("Refusing an incomplete source benchmark")
    if frozen.get("partition") != "calibration" or frozen.get("hashes_verified") is not True:
        raise ValueError("Source must be hash-verified calibration-only")
    if metadata.get("laboratory_git", {}).get("git_commit") != EXPECTED_LAB:
        raise ValueError("Unexpected laboratory version")
    if metadata.get("algorithm_git", {}).get("git_commit") != EXPECTED_DETECTOR:
        raise ValueError("Unexpected detector version")
    if frozen.get("manifest_sha256") != EXPECTED_MANIFEST:
        raise ValueError("Unexpected frozen dataset manifest")

    details = report["details"]
    per_file = report["per_file"]
    totals = report["totals"]
    if totals.get("files_missing") != 0:
        raise ValueError("Input contains worker errors")
    rows_by_name = {}
    for row in per_file:
        if row["file"] in rows_by_name:
            raise ValueError("Duplicate per-file row")
        rows_by_name[row["file"]] = row
    if len(rows_by_name) != totals["files_evaluated"]:
        raise ValueError("Inconsistent evaluated file count")
    if len(details) != totals["annotated"]:
        raise ValueError("Reference-detail count mismatch")

    all_counts = Counter()
    missed_counts = Counter()
    missed_by_wave_candidates = Counter()
    missed_by_wave = Counter()
    successes = Counter()
    queues = []
    for d in details:
        name = d["file"]
        file_row = rows_by_name[name]
        if file_row.get("reference_class") == "reviewed_no_chirp":
            raise ValueError("Negative WAV unexpectedly has positive references")
        group = group_snr(d.get("snr_max_db"))
        all_counts[group] += 1
        matched = bool(d.get("detector_matched"))
        tracked = bool(d.get("tracking_success"))
        if not matched:
            missed_counts[group] += 1
            missed_by_wave[name] += 1
            candidates = int(file_row.get("candidates") or 0)
            missed_by_wave_candidates[(group, "zero" if candidates == 0 else "nonzero")] += 1
            queues.append({
                "dataset_wav": name,
                "chirp_id": str(d.get("chirp_id", "")),
                "snr_db": d.get("snr_max_db"),
                "snr_band": group,
                "wav_candidates": candidates,
                "wav_manual_references": file_row.get("annotated", ""),
                "wav_associations": file_row.get("matched", ""),
                "other_manual_missed_in_wav": "",
                "triage": ("no_candidate_in_wav" if candidates == 0
                           else "candidates_exist_but_not_associated"),
                "annotation_verification": "not_reviewed",
            })
        elif not tracked:
            successes[(group, "matched_untracked")] += 1
        else:
            successes[(group, "matched_tracked")] += 1
    for row in queues:
        row["other_manual_missed_in_wav"] = missed_by_wave[row["dataset_wav"]] - 1

    priority = {"high_ge35": 0, "medium_15to35": 1, "low_le15": 2, "unknown": 3}
    queues.sort(key=lambda x: (
        priority[x["snr_band"]],
        0 if x["wav_candidates"] else 1,
        -float(x["snr_db"]) if x["snr_db"] is not None else 0,
        x["dataset_wav"], x["chirp_id"],
    ))
    for idx, row in enumerate(queues, start=1):
        row["review_order"] = idx

    neg = []
    for row in per_file:
        if row.get("reference_class") == "reviewed_no_chirp":
            neg.append({
                "dataset_wav": row["file"],
                "candidate_count": int(row.get("candidates") or 0),
                "review_state": "no_chirp",
                "manual_review": "not_reviewed",
            })
    neg.sort(key=lambda x: (-x["candidate_count"], x["dataset_wav"]))
    for idx, row in enumerate(neg, start=1):
        row["review_order"] = idx
    neg_counts = [x["candidate_count"] for x in neg]
    neg_total = sum(neg_counts)
    expected = totals.get("reviewed_no_chirp") or {}
    if (len(neg) != expected.get("wav_count")
            or neg_total != expected.get("candidate_alerts")):
        raise ValueError("Negative cohort disagrees with benchmark totals")

    by_snr = {}
    for group in ("high_ge35", "medium_15to35", "low_le15", "unknown"):
        by_snr[group] = {
            "references": all_counts[group],
            "missed": missed_counts[group],
            "matched_untracked": successes[(group, "matched_untracked")],
            "matched_tracked": successes[(group, "matched_tracked")],
            "missed_in_wav_with_zero_candidates": missed_by_wave_candidates[(group, "zero")],
            "missed_in_wav_with_other_candidates": missed_by_wave_candidates[(group, "nonzero")],
        }
    if sum(missed_counts.values()) != totals["annotated"] - totals["matched"]:
        raise ValueError("Missed reference counts disagree with benchmark")
    if (sum(successes[(g, "matched_tracked")] for g in by_snr) != totals["tracked"]):
        raise ValueError("Tracking counts disagree with benchmark")

    positive_candidates = sum(int(row.get("candidates") or 0) for row in per_file
                              if row.get("reference_class") != "reviewed_no_chirp")
    negative = {
        "wav_count": len(neg),
        "with_candidates": sum(v > 0 for v in neg_counts),
        "candidate_total": neg_total,
        "candidate_count_ge5": sum(v >= 5 for v in neg_counts),
        "candidate_count_ge10": sum(v >= 10 for v in neg_counts),
        "candidate_count_ge20": sum(v >= 20 for v in neg_counts),
        "top_5_share": (sum(neg_counts[:5]) / neg_total if neg_total else None),
        "top_10_share": (sum(neg_counts[:10]) / neg_total if neg_total else None),
        "max_candidates_per_wav": max(neg_counts, default=0),
    }
    summary = {
        "schema_version": 1,
        "scope": "frozen calibration only; no reanalysis",
        "benchmark_lab_sha": EXPECTED_LAB,
        "benchmark_processing_sha": EXPECTED_DETECTOR,
        "manifest_sha256": EXPECTED_MANIFEST,
        "reference_wavs": sum(row.get("annotated", 0) > 0 for row in per_file),
        "positive_candidates_total": positive_candidates,
        "by_snr": by_snr,
        "missed_total": sum(missed_counts.values()),
        "matched_not_tracked": sum(successes[(g, "matched_untracked")] for g in by_snr),
        "wav_with_missed_references": len(missed_by_wave),
        "negative_wavs": negative,
        "interpretation": (
            "Candidate counts for positive WAVs are totals for the entire WAV, "
            "NOT evidence of a candidate at any missed chirp. "
            "Separating detector absence from association failure needs a "
            "candidate-localization replay. Reviewed no_chirp WAVs measure "
            "candidate alert volume, not final full-track false positives."
        ),
    }
    return summary, queues, neg


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.report.open(encoding="utf-8-sig") as f:
        report = json.load(f)
    if args.output.resolve().is_relative_to(
        Path(report["metadata"]["frozen_dataset"]["dataset"]).resolve()
    ):
        raise ValueError("Output must be outside the dataset")
    args.output.mkdir(parents=True, exist_ok=False)
    summary, queue, negatives = summarize(report)
    write_csv(args.output / "missed_reference_review.csv", [
        "review_order", "dataset_wav", "chirp_id", "snr_db", "snr_band",
        "wav_candidates", "wav_manual_references", "wav_associations",
        "other_manual_missed_in_wav", "triage", "annotation_verification",
    ], queue)
    write_csv(args.output / "reviewed_negative_candidates.csv", [
        "review_order", "dataset_wav", "candidate_count",
        "review_state", "manual_review",
    ], negatives)
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8"
    )
    print("CHIRP_MISS_TRIAGE_RESULT: " + json.dumps(summary, ensure_ascii=False,
          separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
