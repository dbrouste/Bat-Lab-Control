"""Exploratory candidate morphology gates, no waveform access, no optimization on test.

Every gate is preregistered below. This measures retained candidate identities,
NOT final full-pipeline recall or validated biological false positives.
"""
from __future__ import annotations

import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

LABELS = ("w1.0_nms20", "w1.33_nms6")
HEIGHT_THRESHOLDS = (7500.0, 10000.0, 12500.0, 15000.0, 20000.0, 25000.0)
SIZE_THRESHOLDS = (25.0, 35.0, 50.0, 75.0)
FREQ_THRESHOLDS = (50000.0, 65000.0, 85000.0, 100000.0)
POSITION_LIMITS = (0.15, 0.25, 0.35, 0.5)
RULES = []
for height in HEIGHT_THRESHOLDS:
    RULES.append((f"height_ge_{height:g}Hz", lambda r, threshold=height: float(r["height_hz"]) >= threshold))
for size in SIZE_THRESHOLDS:
    RULES.append((f"size_ge_{size:g}pix", lambda r, threshold=size: float(r["size"]) >= threshold))
for freq in FREQ_THRESHOLDS:
    RULES.append((f"peak_freq_ge_{freq:g}Hz", lambda r, threshold=freq: float(r["peak_freq_hz"]) >= threshold))
for position in POSITION_LIMITS:
    RULES.append((f"peak_pos_le_{position:g}", lambda r, threshold=position: float(r["peak_position_in_bbox"]) <= threshold))
for height in (10000.0, 12500.0, 15000.0):
    for position in (0.25, 0.4):
        RULES.append((
            f"height_ge_{height:g}_position_le_{position:g}",
            lambda r, h=height, pos=position: (
                float(r["height_hz"]) >= h
                and float(r["peak_position_in_bbox"]) <= pos
            ),
        ))
for height in (10000.0, 12500.0, 15000.0):
    for size in (25.0, 40.0):
        RULES.append((
            f"height_ge_{height:g}_size_ge_{size:g}",
            lambda r, h=height, n=size: (
                float(r["height_hz"]) >= h and float(r["size"]) >= n
            ),
        ))


def safe_rate(n, d):
    return round(n / d, 4) if d else None


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: screen_morphology_rules.py MORPHOLOGY_DIR OUTPUT_DIR")
    folder = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    if output.exists():
        raise ValueError("Refusing to overwrite results directory")
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    if (summary["dataset"] != "frozen calibration only"
        or summary["checked_wavs"] != 240
        or summary["positive_reference_total"] != 493
        or summary["lab_sha"] != "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
        or summary["detector_sha"] != "db919efb8db0bca3692385383762b50e9cd3ae16"):
        raise ValueError("Morphology benchmark provenance mismatch")
    with (folder / "candidate_morphology_individual.csv").open(
        encoding="utf-8-sig", newline=""
    ) as f:
        rows = list(csv.DictReader(f))
    if len(rows) != sum(
        v["recovered_positives"]["count"] + v["additional_no_chirp"]["count"]
        for v in summary["morphology"].values()
    ):
        raise ValueError("Incomplete morphology cohort table")
    result = []
    for variant in LABELS:
        pos = [r for r in rows if r["variant"] == variant and
               r["cohort"] == "recovered_annotated_positive"]
        neg = [r for r in rows if r["variant"] == variant and
               r["cohort"] == "additional_no_chirp_candidate"]
        if (len(pos) != summary["morphology"][variant]["recovered_positives"]["count"]
            or len(neg) != summary["morphology"][variant]["additional_no_chirp"]["count"]):
            raise ValueError("Cohorts do not match the pinned summary")
        for label, rule in [("all_added", lambda r: True)] + RULES:
            pp = [r for r in pos if rule(r)]
            nn = [r for r in neg if rule(r)]
            result.append({
                "variant": variant,
                "gate": label,
                "positive_recovered_retained": len(pp),
                "positive_high_snr_retained": sum(float(r["snr_db"]) >= 35 for r in pp),
                "positive_medium_snr_retained": sum(15 < float(r["snr_db"]) < 35 for r in pp),
                "negative_new_candidates_retained": len(nn),
                "positive_recovered_total": len(pos),
                "negative_new_candidates_total": len(neg),
                "positive_retention_fraction": safe_rate(len(pp), len(pos)),
                "negative_retention_fraction": safe_rate(len(nn), len(neg)),
                "retained_positive_per_negative": safe_rate(len(pp), len(nn)) if nn else None,
                "all_high_snr_recoveries_retained": (
                    sum(float(r["snr_db"]) >= 35 for r in pp)
                    == sum(float(r["snr_db"]) >= 35 for r in pos)
                ),
            })

    output.mkdir(parents=True, exist_ok=False)
    with (output / "morphology_gate_screen.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result[0]))
        writer.writeheader()
        writer.writerows(result)
    best = {}
    for variant in LABELS:
        options = [r for r in result if r["variant"] == variant and r["gate"] != "all_added"]
        options.sort(key=lambda r: (
            -int(r["positive_high_snr_retained"]),
            -int(r["positive_recovered_retained"]),
            int(r["negative_new_candidates_retained"]),
            r["gate"],
        ))
        best[variant] = {
            "baseline": next(r for r in result if r["variant"] == variant and r["gate"] == "all_added"),
            "top_five_by_positive_retention": options[:5],
            "zero_negative_extra": [
                r for r in options if r["negative_new_candidates_retained"] == 0
                and r["positive_recovered_retained"] > 0
            ],
            "at_most_10_negative_extra": sorted(
                [r for r in options if 0 <= r["negative_new_candidates_retained"] <= 10],
                key=lambda r: (-r["positive_recovered_retained"],
                               -r["positive_high_snr_retained"], r["gate"]),
            )[:5],
        }
    findings = {
        "schema_version": 1,
        "scope": "exploratory fixed univariate and paired morphology gates, frozen calibration",
        "rule_count_per_variant": len(RULES),
        "results": best,
        "limitations": (
            "Gate results are candidate-level retention, not rerun one-to-one "
            "matching or tracking. Positive reference associations remain "
            "unverified until reviewed by a human. Candidate additions to "
            "reviewed no_chirp WAVs are not full tracks. Thresholds were "
            "evaluated on the same calibration used for development, so "
            "apparent selectivity is optimistic and not a held-out result."
        ),
    }
    (output / "summary.json").write_text(json.dumps(
        findings, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    print("MORPHOLOGY_GATE_RESULT: " + json.dumps(
        findings, separators=(",", ":"), ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
