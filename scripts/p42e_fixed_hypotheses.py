"""P4.2e: fixed, *exploratory* post-track hypotheses on calibration only.

Rules were already documented in P2.1/P2.3 prior to P4.2c/d. This does NOT
select, optimize, train or deploy a filter. Reports per-rule paired losses
on 401 manually annotated V4 tracks and retained proposals among 524
explicitly reviewed no_chirp tracks. P2 positive SNR is label context only.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

from scripts.p30_freeze_inventory import MANIFEST_SHA, P2_SHA, require, read_csv, read_json, sha256
from scripts.p42c_paired_features import FIELDS
from scripts.p42d_feature_compare import (
    SOURCE_RUN, POS, NEG, compare as validate_p42d_source, read_table,
)

# All thresholds were specified in prior P2.1/P2.3 exploratory tests.
# Do not alter based on P4.2d distribution results.
FIXED_RULES = {
    "p21_track_duration_ge_1ms": (("track_duration_ms", 1.0),),
    "p21_track_sweep_ge_8khz": (("track_frequency_drop_khz", 8.0),),
    "p21_duration1_and_sweep8": (
        ("track_duration_ms", 1.0), ("track_frequency_drop_khz", 8.0)),
    "p21_duration1p5_and_sweep12": (
        ("track_duration_ms", 1.5), ("track_frequency_drop_khz", 12.0)),
    "p21_track_gap_ratio_le_3": (("track_gap_ratio", -3.0),),
    "p23_normal_contrast4_ge_4db": (("normal_contrast_4khz_median_db", 4.0),),
    "p23_normal_contrast8_ge_6db": (("normal_contrast_8khz_median_db", 6.0),),
    "p23_normal_center_dominant_ge60": (
        ("normal_center_dominant_fraction", 0.60),),
    "p23_normal_energy_pm2_ge45": (
        ("normal_pm2_energy_fraction_median", 0.45),),
    "p24_sweep8_and_normal_contrast8_ge6": (
        ("track_frequency_drop_khz", 8.0),
        ("normal_contrast_8khz_median_db", 6.0)),
}
# Negative bound is used only to represent the pre-existing <=3 gap rule.
# No optimizers, ranking, or best-rule selection.
def passes(row, parts):
    for field, cutoff in parts:
        require(field in FIELDS, "unapproved experimental feature")
        value = row.get(field, "")
        if value is None or value == "":
            return False  # fail-closed diagnostic, explicit missingness counted separately
        v = float(value)
        require(math.isfinite(v), "nonfinite track feature")
        if cutoff < 0:
            if v > -cutoff:
                return False
        elif v < cutoff:
            return False
    return True


def summarize(rows, pairs):
    require(len(rows) == 925 and len(pairs) == 493,
            "incomplete P4.2c/P2 calibration evidence")
    reference = {}
    for r in pairs:
        key = (r["file"], str(r["chirp_id"]))
        require(key not in reference and r.get("baseline_tracked") in ("True", "False"),
                "invalid P2 manual reference")
        snr = float(r["snr_db"])
        require(math.isfinite(snr), "missing SNR from P2 calibration positives")
        reference[key] = (snr, r["baseline_tracked"] == "True")
    require(len(reference) == 493, "missing P2 manual identities")
    pos = [r for r in rows if r["cohort"] == POS]
    neg = [r for r in rows if r["cohort"] == NEG]
    require(len(pos) == 401 and len(neg) == 524,
            "P4.2c baseline positive/negative trajectories drift")
    used = set()
    strata = {"low_le15": 0, "medium_15_35": 0, "high_ge35": 0}
    for r in pos:
        key = (r["calibration_wav"], str(r["chirp_id"]))
        require(key in reference and reference[key][1] and key not in used,
                "unlabeled, duplicate or untracked V4 positive chirp")
        used.add(key)
        snr = reference[key][0]
        group = ("low_le15" if snr <= 15 else
                 "high_ge35" if snr >= 35 else "medium_15_35")
        strata[group] += 1
    require(sum(strata.values()) == 401 and
            sum(v[1] for v in reference.values()) == 401,
            "P2 positive tracked denominator differs")
    require(all(r.get("chirp_id") == "" for r in neg),
            "reviewed negative cohort unexpectedly carries manual labels")
    results = {}
    for rule, parts in FIXED_RULES.items():
        keep_pos = [passes(r, parts) for r in pos]
        keep_neg = [passes(r, parts) for r in neg]
        by_snr = {key: {"retained": 0, "lost": 0, "baseline": count}
                  for key, count in strata.items()}
        for r, kept in zip(pos, keep_pos):
            snr = reference[(r["calibration_wav"], r["chirp_id"])][0]
            label = "low_le15" if snr <= 15 else "high_ge35" if snr >= 35 else "medium_15_35"
            by_snr[label]["retained" if kept else "lost"] += 1
        neg_wavs = {r["calibration_wav"] for r, kept in zip(neg, keep_neg) if kept}
        positive_wavs = {r["calibration_wav"] for r, kept in zip(pos, keep_pos) if not kept}
        missing = sum(
            any(r.get(field, "") in ("", None) for field, _ in parts)
            for r in rows)
        results[rule] = {
            "label": "historical_fixed_exploratory_rule_not_selected",
            "matched_v4_positive_tracks_retained": sum(keep_pos),
            "matched_v4_positive_tracks_lost": len(pos) - sum(keep_pos),
            "positive_wavs_with_at_least_one_track_lost": len(positive_wavs),
            "snr_strata": by_snr,
            "negative_v4_proposals_retained": sum(keep_neg),
            "negative_v4_proposals_suppressed_descriptive": len(neg) - sum(keep_neg),
            "negative_wavs_with_retained_proposals": len(neg_wavs),
            "missing_feature_rows_rejected_diagnostic": missing,
            "same_calibration_only": True,
            "independent_validation": False,
        }
    return {
        "schema_version": 1,
        "status": "p42e_fixed_hypotheses_calibration_screen_only",
        "baseline_v4_tracked_manual_chirps": 401,
        "baseline_v4_negative_tracked_proposals": 524,
        "baseline_manually_annotated_references_total": 493,
        "baseline_tracked_positive_by_snr": strata,
        "historical_fixed_rules": results,
        "candidate_selected": False,
        "threshold_optimized": False,
        "classifier_trained": False,
        "detector_production_changed": False,
        "p3_test_reopened": False,
        "scientific_merge_authorized": False,
        "limitations": [
            "Exploratory reuse of the same calibration for hypothesis evaluation is not independent validation.",
            "Positive chirps in partly annotated WAVs were only labeled if matched and tracked by V4.",
            "Negative cohorts are V4 tracked proposals on reviewed no_chirp WAVs, not adjudicated final application-level false alarms.",
            "Suppressing V4 trajectories would be subtractive and may lose manual references; no rule is recommended or deployed.",
            "SNR groups apply only to the 401 tracked manual references; they are not all 493 references.",
            "Potential cluster dependence by WAV/session means raw track-level proportions are descriptive only.",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--p2", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    source = args.source.resolve()
    p2 = args.p2.resolve()
    out = args.output.resolve()
    require(source.name == "p42c-features-" + SOURCE_RUN
            and p2.name == "p2-44887277704"
            and (source / "report.json").is_file()
            and (source / "paired_v4_features.csv").is_file()
            and (p2 / "report.json").is_file()
            and (p2 / "positive_trajectory_pairs.csv").is_file(),
            "only pinned pre-existing P2/P4.2c calibration evidence allowed")
    require(not out.exists() and all(
        out != root and not out.is_relative_to(root) for root in (source, p2)),
        "output must be new and outside frozen evidence")
    p2_report = read_json(p2 / "report.json")
    require(p2_report.get("status") == "complete"
            and p2_report.get("dataset_manifest_sha256") == MANIFEST_SHA
            and p2_report.get("p2_experiment_sha") == P2_SHA
            and p2_report.get("positive_annotations_exhaustive") is False
            and p2_report.get("gate", {}).get("authorized_for_scientific_merge") is False,
            "P2 evidence provenance drift")
    rows = read_table(source / "paired_v4_features.csv")
    validate_p42d_source(read_json(source / "report.json"), rows)
    result = summarize(rows, read_csv(p2 / "positive_trajectory_pairs.csv"))
    result["evidence_sha256"] = {
        "p42c_report": sha256(source / "report.json"),
        "p42c_features": sha256(source / "paired_v4_features.csv"),
        "p2_report": sha256(p2 / "report.json"),
        "p2_positive_references": sha256(p2 / "positive_trajectory_pairs.csv"),
    }
    out.mkdir(parents=True, exist_ok=False)
    (out / "screen.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    lines = [
        "# P4.2e — historical rules on calibration only (NOT selected)", "",
        "The 10 cutoffs existed in P2.1/P2.3/P2.4. This is a descriptive post-track exploration.",
        "", "| Rule | V4 positive retained / 401 | High-SNR lost | Negative proposals remaining / 524 |",
        "|---|---:|---:|---:|"
    ]
    for k, value in result["historical_fixed_rules"].items():
        lines.append(
            f"| {k} | {value['matched_v4_positive_tracks_retained']}/401 | "
            f"{value['snr_strata']['high_ge35']['lost']} | "
            f"{value['negative_v4_proposals_retained']}/524 |")
    lines += ["", "No winner is chosen. Do NOT use this screen as independent evidence.",
              "Any reduction requires a new independently frozen campaign with explicit reviewed negative WAVs."]
    (out / "screen.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("P42E_SCREEN: " + json.dumps({
        "status": result["status"], "rules": len(FIXED_RULES),
        "positive": 401, "negative": 524, "candidate_selected": False,
        "scientific_merge_authorized": False,
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
