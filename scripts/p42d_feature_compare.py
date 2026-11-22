"""P4.2d: descriptive pair-of-cohorts comparison from immutable P4.2c CSV only.

The P3 one-shot remains locked. No acoustic WAV, annotation JSON, or dataset
manifest is opened. This module neither fits models nor selects thresholds.
Track-level contrasts are descriptive: WAV-level pseudoreplication is explicit.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from scripts.p30_freeze_inventory import DETECTOR_SHA, MANIFEST_SHA, require, sha256
from scripts.p42c_paired_features import FIELDS, LAB_SHA

SOURCE_RUN = "45005233703"
POS = "manual_matched_v4_tracked"
NEG = "reviewed_no_chirp_v4_tracked_proposal"


def percentile(values, p):
    if not values:
        return None
    x = (len(values) - 1) * p
    k = int(x)
    return values[k] + (values[min(k + 1, len(values) - 1)] - values[k]) * (x - k)


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames or []
        require(len(cols) == len(set(cols)) and
                set(FIELDS).issubset(cols) and
                {"cohort", "calibration_wav", "chirp_id", "candidate_index",
                 "normal_profile_available"}.issubset(cols),
                "P4.2c feature columns incomplete")
        data = list(rd)
    require(all(None not in row and all(v is not None for v in row.values())
                for row in data), "malformed P4.2c feature rows")
    return data


def compare(report: dict, rows: list[dict]) -> dict:
    require(report.get("status") == "p42c_calibration_features_descriptive_only"
            and report.get("dataset_manifest_sha256") == MANIFEST_SHA
            and report.get("lab_sha") == LAB_SHA
            and report.get("detector_sha") == DETECTOR_SHA
            and report.get("calibration_positive_wavs") == 37
            and report.get("calibration_negative_wavs") == 203
            and report.get("manual_references") == 493
            and report.get("matched_v4_refs") == 401
            and report.get("tracked_v4_manual_references") == 401
            and report.get("negative_v4_tracked_proposals") == 524
            and report.get("negative_wavs_with_v4_tracks") == 102
            and report.get("explanatory_only") is True
            and report.get("threshold_selected") is False
            and report.get("p3_independent_test_reopened") is False
            and report.get("scientific_merge_authorized") is False,
            "unexpected P4.2c provenance or scientific safety flags")
    require(len(rows) == 925, "missing V4 feature rows")
    subsets = {POS: [], NEG: []}
    unique = set()
    for row in rows:
        label = row.get("cohort")
        require(label in subsets, "unknown cohort in P4.2c")
        wav = row.get("calibration_wav", "")
        require(isinstance(wav, str) and wav.startswith("calibration/wav/")
                and "\\" not in wav and
                all(x not in ("", ".", "..") for x in wav.split("/")),
                "unsafe noncalibration WAV identity")
        require(row.get("normal_profile_available") in ("True", "False"),
                "invalid normal profile availability flag")
        require(row.get("candidate_index", "").isdigit(), "invalid candidate index")
        chirp = row.get("chirp_id", "")
        require(bool(chirp) == (label == POS), "unlabeled positive or labeled negative")
        key = (label, wav, row["candidate_index"])
        require(key not in unique, "duplicate V4 predicted trajectory")
        unique.add(key)
        require(all((row.get(f, "") == "" or
                    (math.isfinite(float(row[f]))))
                    for f in FIELDS), "nonfinite feature")
        normal = [f for f in FIELDS if f.startswith("normal_")]
        if row["normal_profile_available"] == "False":
            require(all(row.get(f, "") == "" for f in normal),
                    "missing normal support must not be zero-imputed")
        else:
            require(all(row.get(f, "") != "" for f in normal),
                    "normal support flag contradicts recorded features")
        subsets[label].append(row)
    require(len(subsets[POS]) == 401 and len(subsets[NEG]) == 524,
            "baseline V4 paired cohorts missing")
    require(len({r["calibration_wav"] for r in subsets[POS]}) <= 37
            and len({r["calibration_wav"] for r in subsets[NEG]}) == 102
            and {r["calibration_wav"] for r in subsets[POS]}.isdisjoint(
                r["calibration_wav"] for r in subsets[NEG]),
            "positive-negative WAV cohort conflated")
    require(len({(r["calibration_wav"], r["chirp_id"]) for r in subsets[POS]}) == 401,
            "duplicate matched manual positive reference")
    groups = {}
    for label, group in subsets.items():
        by_wav = defaultdict(list)
        for r in group:
            by_wav[r["calibration_wav"]].append(r)
        descriptive = {}
        for field in FIELDS:
            try:
                values = sorted(float(r[field]) for r in group if r.get(field, "") != "")
                wav_medians = sorted(statistics.median(float(r[field]) for r in records
                    if r.get(field, "") != "") for records in by_wav.values()
                    if any(r.get(field, "") != "" for r in records))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("invalid numeric feature") from exc
            descriptive[field] = {
                "measured_tracks": len(values),
                "missing_tracks": len(group) - len(values),
                "p10": percentile(values, 0.10),
                "p25": percentile(values, 0.25),
                "median": percentile(values, 0.50),
                "p75": percentile(values, 0.75),
                "p90": percentile(values, 0.90),
                "median_of_per_wav_medians": percentile(wav_medians, .5),
                "wavs_with_measurement": len(wav_medians),
            }
        groups[label] = {
            "trajectory_count": len(group),
            "unique_wavs_with_trajectories": len(by_wav),
            "normal_profile_available_count": sum(
                r["normal_profile_available"] == "True" for r in group),
            "features": descriptive,
        }
    differences = {}
    for field in FIELDS:
        a = groups[POS]["features"][field]["median"]
        b = groups[NEG]["features"][field]["median"]
        differences[field] = {
            "positive_minus_negative_track_median": a - b if a is not None and b is not None else None,
            "interpretation": "descriptive only, not a filter score or statistical claim",
        }
    return {
        "schema_version": 1,
        "status": "p42d_descriptive_calibration_comparison_only",
        "source_p42c_run": SOURCE_RUN,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "cohorts": groups,
        "descriptive_median_differences": differences,
        "manual_references_total": 493,
        "v4_matched_and_tracked_reference_count": 401,
        "v4_negative_proposal_count": 524,
        "thresholds_selected": False,
        "classifier_trained": False,
        "production_detector_changed": False,
        "independent_validation": False,
        "p3_test_reopened": False,
        "scientific_merge_authorized": False,
        "limitations": [
            "Positive WAVs are incompletely annotated; all unmatched proposals are unscored.",
            "The 524 negative trajectories on 203 reviewed no_chirp WAVs are not independently adjudicated end-to-end false alarms.",
            "Only 102 negative WAVs contribute feature rows; other 101 had zero tracked V4 proposals.",
            "The 401 positive and 524 negative trajectories are clustered within WAVs. Track-level percentiles are descriptive, not independent confidence intervals.",
            "No threshold, classifier, operating point, or postfilter is selected from these data.",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    src = args.source.resolve()
    out = args.output.resolve()
    require(src.name == "p42c-features-" + SOURCE_RUN
            and (src / "report.json").is_file()
            and (src / "paired_v4_features.csv").is_file(),
            "only immutable completed P4.2c calibration report is authorized")
    require(not out.exists() and not out.is_relative_to(src) and
            not src.is_relative_to(out) and out != src,
            "new output must be separate from P4.2c evidence")
    result = compare(json.loads((src / "report.json").read_text(encoding="utf-8")),
                     read_table(src / "paired_v4_features.csv"))
    result["source_evidence_sha256"] = {
        "report_json": sha256(src / "report.json"),
        "paired_features_csv": sha256(src / "paired_v4_features.csv"),
    }
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    lines = [
        "# P4.2d — V4 descriptive feature contrast, calibration only", "",
        "Predicted-track features: manually matched/tracked positive chirps vs tracked proposals on explicitly reviewed negative WAVs.",
        "No threshold selection, model fitting, independent validation or test reexecution.", "",
        "| Feature | Positive median | Negative median | Positive missing | Negative missing |",
        "|---|---:|---:|---:|---:|",
    ]
    for f in FIELDS:
        a = result["cohorts"][POS]["features"][f]
        b = result["cohorts"][NEG]["features"][f]
        fmt = lambda z: "n/a" if z is None else f"{z:.4g}"
        lines.append(f"| {f} | {fmt(a['median'])} | {fmt(b['median'])} | "
                     f"{a['missing_tracks']} | {b['missing_tracks']} |")
    lines += ["", "## Interpretation limits", ""]
    lines += ["- " + s for s in result["limitations"]]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("P42D_COMPARE: " + json.dumps({
        "status": result["status"], "positive": 401, "negative": 524,
        "normal_support_positive": result["cohorts"][POS]["normal_profile_available_count"],
        "normal_support_negative": result["cohorts"][NEG]["normal_profile_available_count"],
        "scientific_merge_authorized": False,
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
