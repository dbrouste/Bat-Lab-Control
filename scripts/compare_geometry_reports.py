"""Compare two read-only calibration benchmark reports, without raw audio."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path


def _same(a, b, label):
    if a != b:
        raise ValueError(f"Incomparable benchmark inputs: {label}")


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(float(value)) else None


def _metric_diff(before, after):
    old, new = _number(before), _number(after)
    if old is None or new is None:
        return None
    return round(new - old, 8)


def compare(before_path, after_path, output_path):
    with Path(before_path).open(encoding="utf-8-sig") as stream:
        before = json.load(stream)
    with Path(after_path).open(encoding="utf-8-sig") as stream:
        after = json.load(stream)
    bmeta, ameta = before["metadata"], after["metadata"]

    for name in ("options", "dataset_fingerprint", "input_fingerprints",
                 "algorithm_git", "processing_root", "excluded_manual_references"):
        _same(bmeta.get(name), ameta.get(name), name)
    for name, meta in (("before", bmeta), ("after", ameta)):
        frozen = meta.get("frozen_dataset") or {}
        if meta.get("status") != "complete":
            raise ValueError(f"{name} failed: incomplete experiment")
        if frozen.get("partition") != "calibration" or not frozen.get("hashes_verified"):
            raise ValueError(f"{name} did not verify a calibration-only dataset")
    _same(bmeta["frozen_dataset"]["manifest_sha256"],
          ameta["frozen_dataset"]["manifest_sha256"], "manifest hash")
    _same(bmeta["frozen_dataset"]["wav_count"],
          ameta["frozen_dataset"]["wav_count"], "wav count")

    metrics = ("files_evaluated", "files_missing", "annotated", "candidates",
               "matched", "tracked", "weighted_detector_recall",
               "full_pipeline_within_tolerance_fraction",
               "weighted_full_pipeline_within_tolerance_fraction",
               "mean_geometric_error_khz_eq",
               "mean_geometric_coverage_fraction")
    totals_before, totals_after = before["totals"], after["totals"]
    values = {name: {
        "before": totals_before.get(name),
        "after": totals_after.get(name),
        "delta": _metric_diff(totals_before.get(name), totals_after.get(name)),
    } for name in metrics}
    negatives = ("wav_count", "wavs_with_candidate_alert", "candidate_alerts")
    neg_before = totals_before.get("reviewed_no_chirp") or {}
    neg_after = totals_after.get("reviewed_no_chirp") or {}
    neg = {name: {
        "before": neg_before.get(name),
        "after": neg_after.get(name),
        "delta": _metric_diff(neg_before.get(name), neg_after.get(name)),
    } for name in negatives}

    def index_details(report):
        mapping = {}
        for row in report["details"]:
            key = (str(row["file"]), str(row["chirp_id"]))
            if key in mapping:
                raise ValueError("duplicate manual chirp identity")
            mapping[key] = row
        return mapping

    bdetails, adetails = index_details(before), index_details(after)
    _same(sorted(bdetails), sorted(adetails), "manual chirp identity set")

    by_snr = {}
    for group in ("low_15_db_or_less", "medium_15_to_35_db",
                  "high_35_db_or_more"):
        b = (totals_before.get("by_snr") or {}).get(group) or {}
        a = (totals_after.get("by_snr") or {}).get(group) or {}
        by_snr[group] = {k: {
            "before": b.get(k), "after": a.get(k),
            "delta": _metric_diff(b.get(k), a.get(k)),
        } for k in ("annotated", "detector_matched", "tracking_succeeded",
                    "full_pipeline_within_tolerance_fraction")}

    rows = []
    categorical = {"matched_changed": 0, "tracking_changed": 0,
                   "candidate_index_changed": 0, "tolerance_changed": 0,
                   "geometric_error_changed": 0, "coverage_changed": 0}
    for key in sorted(bdetails):
        b, a = bdetails[key], adetails[key]
        changed = {}
        for col, flag in (("detector_matched", "matched_changed"),
                          ("tracking_success", "tracking_changed"),
                          ("candidate_index", "candidate_index_changed")):
            if b.get(col) != a.get(col):
                categorical[flag] += 1
                changed[col] = [b.get(col), a.get(col)]
        for col, flag in (
            ("within_snr_tolerance_fraction", "tolerance_changed"),
            ("mean_geometric_error_khz_eq", "geometric_error_changed"),
            ("geometric_coverage_fraction", "coverage_changed"),
        ):
            delta = _metric_diff(b.get(col), a.get(col))
            if delta is not None and abs(delta) > 1e-7:
                categorical[flag] += 1
                changed[col] = [b.get(col), a.get(col)]
        if changed:
            identity = hashlib.sha256(
                (key[0] + "\x1f" + key[1]).encode("utf-8")).hexdigest()[:14]
            rows.append({"chirp_hash": identity, "changed": changed})
    output = {
        "schema_version": 1,
        "scope": "frozen calibration only",
        "interpretation": ("Both versions have different geometry definitions. "
            "Geometric distances and tolerance scores are diagnostic changes, "
            "not proof of improved physical detection or calibrated accuracy."),
        "before": {"commit": bmeta["laboratory_git"].get("git_commit"),
                   "time_policy": bmeta.get("geometry_time_scale_policy"),
                   "matching_policy": bmeta.get("geometry_matching_policy")},
        "after": {"commit": ameta["laboratory_git"].get("git_commit"),
                  "time_policy": ameta.get("geometry_time_scale_policy"),
                  "matching_policy": ameta.get("geometry_matching_policy")},
        "dataset": {"manifest_sha256": bmeta["frozen_dataset"]["manifest_sha256"],
                    "reference_count": len(bdetails),
                    "wav_count": bmeta["frozen_dataset"]["wav_count"]},
        "metrics": values,
        "reviewed_negatives": neg,
        "by_snr": by_snr,
        "chirp_change_counts": categorical,
        "changed_chirps": rows,
    }
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(output, ensure_ascii=False, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")
    # Only summary counts and aggregate metrics enter Actions logs.
    summary = {k: v for k, v in output.items() if k != "changed_chirps"}
    print("GEOMETRY_COMPARISON_RESULT: " + json.dumps(
        summary, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    return output


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: compare_geometry_reports.py BEFORE AFTER OUTPUT")
    compare(sys.argv[1], sys.argv[2], sys.argv[3])
