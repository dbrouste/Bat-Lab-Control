"""P4.2: descriptive risk audit of existing explicitly reviewed calibration negatives.

No detector, test files, annotations, P3 candidate parameters, or threshold search.
Tracked proposals are NOT adjudicated false positives. Existing calibration only.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from scripts.p30_freeze_inventory import MANIFEST_SHA, read_csv, read_json, require, safe_calibration_relpath, sha256
from scripts.p4_readonly_audit import audit as audit_p4


def describe(rows: list[dict]) -> dict:
    require(len(rows) == 203, "requires exactly 203 reviewed negative calibration WAVs")
    names = []
    values = []
    durations = []
    for row in rows:
        names.append(safe_calibration_relpath(row["wav"]))
        try:
            proposals = int(row["baseline_tracked_proposals"])
            duration = float(row["duration_seconds"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError("invalid count or duration") from exc
        require(str(proposals) == row["baseline_tracked_proposals"] and proposals >= 0,
                "invalid proposal count")
        require(math.isfinite(duration) and 0 < duration < 86400,
                "invalid negative WAV duration")
        values.append(proposals)
        durations.append(duration)
    require(len(names) == len(set(names)) and sum(values) == 524,
            "negative cohort uniqueness or frozen proposal total drift")
    ordered = sorted(values, reverse=True)
    total_seconds = sum(durations)
    require(total_seconds > 0, "invalid exposure")
    return {
        "explicit_reviewed_negative_wavs": len(rows),
        "v4_tracked_proposals": sum(values),
        "negative_seconds": total_seconds,
        "v4_proposals_per_hour": sum(values) * 3600 / total_seconds,
        "wavs_with_any_proposal": sum(v > 0 for v in values),
        "wavs_with_at_least_5": sum(v >= 5 for v in values),
        "wavs_with_at_least_10": sum(v >= 10 for v in values),
        "wavs_with_at_least_20": sum(v >= 20 for v in values),
        "max_proposals_in_one_wav": ordered[0],
        "top_5_share_of_proposals": sum(ordered[:5]) / 524,
        "top_10_share_of_proposals": sum(ordered[:10]) / 524,
        "zero_proposal_wavs": sum(v == 0 for v in values),
        "interpretation": "Existing baseline tracked proposals, not adjudicated end-to-end false positives."
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.data_root.resolve()
    output = args.output.resolve()
    exp = root / "lab-scientific-experiments"
    files = {
        "p32": exp / "p32-analysis-44999580207" / "summary.json",
        "p2": exp / "p2-44887277704" / "report.json",
        "p25": exp / "p25-44945648853" / "report.json",
        "positives": exp / "p2-44887277704" / "positive_trajectory_pairs.csv",
        "negatives": exp / "p2-44887277704" / "negative_tracked_proposals.csv",
        "manifest": root / "dataset-v1" / "manifest.csv",
    }
    require(all(p.is_file() for p in files.values()), "missing immutable calibration artifacts")
    require(not output.exists() and output != root
            and all(not output.is_relative_to(p.parent) for p in files.values()),
            "output must be new and separate from source evidence")
    require(sha256(files["manifest"]) == MANIFEST_SHA,
            "raw frozen manifest SHA drift (contents must not be parsed)")
    negatives = read_csv(files["negatives"])
    prior = audit_p4(read_json(files["p32"]), read_json(files["p2"]),
                     read_json(files["p25"]), read_csv(files["positives"]), negatives)
    stats = describe(negatives)
    result = {
        "schema_version": 1,
        "status": "p42_calibration_negative_descriptive_only",
        "reference": "V4 unchanged",
        "p4_audit_status": prior["status"],
        "dataset_manifest_sha256": MANIFEST_SHA,
        "negative_risk": stats,
        "source_evidence_sha256": {k: sha256(v) for k, v in files.items()},
        "independent_test_reused": False,
        "scientific_merger_authorized": False,
        "new_independent_validation": False,
        "candidate_threshold_selected": False,
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "risk.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    (output / "risk.md").write_text(
        "# P4.2 — Calibration-only reviewed negative risk\n\n"
        "The analysis describes baseline **tracked proposals**, NOT proven false positives.\n"
        "No thresholds or candidate configurations are selected.\n\n"
        f"- Reviewed negative WAVs: {stats['explicit_reviewed_negative_wavs']}\n"
        f"- Baseline tracked proposals: {stats['v4_tracked_proposals']}\n"
        f"- Proposal rate per hour: {stats['v4_proposals_per_hour']:.3f}\n"
        f"- WAVs with proposals: {stats['wavs_with_any_proposal']}\n"
        f"- Top 10 WAV share: {100*stats['top_10_share_of_proposals']:.2f}%\n\n"
        "## Experimental questions for the next scientific branch\n"
        "1. Are repeated negative proposals concentrated in a small set of noisy recordings?\n"
        "2. Can a morphology/audio-only post-filter reduce proposals while preserving high-SNR manually annotated references?\n"
        "3. Are echoes or spectral lines distinguishable in *calibration-only* acoustic evidence?\n\n"
        "Use session-paired comparisons and unchanged V4. Do not use or replay P3 test data.\n",
        encoding="utf-8")
    print("P42_NEGATIVE_RISK: " + json.dumps({
        "status": result["status"],
        "reviewed_negative_wavs": stats["explicit_reviewed_negative_wavs"],
        "v4_tracked_proposals": stats["v4_tracked_proposals"],
        "wavs_with_any_proposal": stats["wavs_with_any_proposal"],
        "scientific_merger_authorized": False
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
