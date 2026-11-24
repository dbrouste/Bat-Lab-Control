"""P4.3j automatic bounded synthesis of P4.3h/i reports, without tuning V4."""
from __future__ import annotations
import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def summarize(h, i, rows_h, rows_i):
    require(h["status"] == "p43h_regional_crest_support_descriptive_only", "not P4.3h")
    require(i["status"] == "p43i_continuity_descriptive_only", "not P4.3i")
    for report in (h, i):
        require(report["review_cases"] == 20 and report["source_calibration_wavs"] == 5,
                "pinned cohort must be unchanged")
        require(report["p3_opened"] is False and report["v4_modified"] is False
                and report["review_modified"] is False
                and report["scientific_merge_authorized"] is False,
                "read-only scientific guard violated")
    require(h["decision_csv_sha256"] == i["decision_csv_sha256"],
            "human decision fingerprints differ")
    by_h = {r["case_id"]: r for r in rows_h}
    by_i = {r["case_id"]: r for r in rows_i}
    require(len(rows_h) == len(rows_i) == len(by_h) == len(by_i) == 20
            and set(by_h) == set(by_i), "P4.3h/P4.3i pair membership mismatch")
    count = 0
    classifications = Counter()
    for key in sorted(by_h):
        old, new = by_h[key], by_i[key]
        require(old["wav_group"] == new["wav_group"], "WAV grouping mismatched")
        flagged_h = str(old["human_freq_start_flag"]).lower() == "true"
        flagged_i = str(new["human_freq_start_flag"]).lower() == "true"
        require(flagged_h == flagged_i, "human review labels inconsistent")
        if flagged_h:
            count += 1
            classifications[(old["regional_pattern"], new["interpretation"])] += 1
    require(count == 12, "expected exactly 12 reviewed start problems")
    return {
        "schema_version": 1,
        "status": "p43j_descriptive_synthesis_no_detector_selection",
        "review_cases": 20, "human_start_flags": 12,
        "paired_patterns": [
            {"p43h_pattern": h_key, "p43i_support": i_key, "count": n}
            for (h_key, i_key), n in sorted(classifications.items())
        ],
        "recommendations": [
            "Investigate ridge temporal support and spectral morphology separately; avoid using energy-only correction.",
            "Before a detector variant, define a calibration benchmark on independent recording groups including validated no_chirp files.",
            "Treat unannotated calls in positive WAVs as unknown rather than false positives.",
        ],
        "safe_to_auto_promote_detector": False,
        "requires_separate_detector_benchmark": True,
        "p3_opened": False,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--h", required=True, type=Path)
    ap.add_argument("--i", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    hdir, idir, target = args.h.resolve(), args.i.resolve(), args.output.resolve()
    require(not target.exists() and target != hdir and target != idir
            and not target.is_relative_to(hdir)
            and not target.is_relative_to(idir),
            "new synthesis directory required")
    h = json.loads((hdir / "summary.json").read_text(encoding="utf-8"))
    i = json.loads((idir / "summary.json").read_text(encoding="utf-8"))
    with (hdir / "regional_crest_support.csv").open(encoding="utf-8-sig", newline="") as f:
        hrows = list(csv.DictReader(f))
    with (idir / "continuity.csv").open(encoding="utf-8-sig", newline="") as f:
        irows = list(csv.DictReader(f))
    result = summarize(h, i, hrows, irows)
    target.mkdir(parents=True, exist_ok=False)
    (target / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("P43J_SYNTHESIS: " + json.dumps({
        "cases": 20, "human_start_flags": 12, "paired_patterns": result["paired_patterns"],
        "detector_promotion": False,
    }, ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
