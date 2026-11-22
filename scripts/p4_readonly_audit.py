"""P4.0/P4.1: read already validated P3.2 aggregates and P2 calibration CSVs.

Never read independent-test WAVs, annotations, manifest membership or evaluate a detector.
The P3.1 one-shot is consumed and cannot be used as a tuning benchmark.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from scripts.p30_freeze_inventory import (
    MANIFEST_SHA, read_csv, read_json, require, safe_calibration_relpath, sha256
)

P31_RUN = "44999371210"
P32_RUN = "44999580207"


def audit(summary: dict, p2: dict, p25: dict, positives: list, negatives: list) -> dict:
    """Pure validation and counts. Never export identities or filenames."""
    require(summary.get("status") == "independent_report_read_only"
            and summary.get("p31_source_run_id") == P31_RUN
            and summary.get("no_holdout_reexecution") is True
            and summary.get("scientific_auto_merge_authorized") is False
            and summary.get("scientific_superiority_supported") is False
            and summary.get("human_scientific_review_required") is True,
            "P3.2 frozen report or scientific decision invalid")
    require(summary.get("manual_references") == 182
            and summary.get("recording_groups") == 1
            and summary.get("reviewed_negative_wavs") == 0,
            "P3.2 independent limitations drift")
    digest = summary.get("p31_original_report_sha256")
    require(isinstance(digest, str) and len(digest) == 64
            and all(ch in "0123456789abcdef" for ch in digest),
            "P3.1 immutable report digest missing")
    require(p2.get("dataset_manifest_sha256") == MANIFEST_SHA
            and p25.get("dataset_manifest_sha256") == MANIFEST_SHA
            and p25.get("grouping_mode") == "manifest_session"
            and p25.get("recording_group_count") == 5
            and p25.get("manual_references") == 493
            and p25.get("reviewed_negative_wavs") == 203,
            "calibration provenance/counts drift")
    require(len(positives) == 493 and len(negatives) == 203,
            "calibration cohorts drift")
    positive_keys = [(safe_calibration_relpath(row["file"]), row["chirp_id"]) for row in positives]
    negative_names = [safe_calibration_relpath(row["wav"]) for row in negatives]
    require(len(set(positive_keys)) == len(positive_keys)
            and len({key[0] for key in positive_keys}) == 37
            and len(set(negative_names)) == len(negative_names)
            and set(negative_names).isdisjoint(key[0] for key in positive_keys),
            "duplicate/overlapping calibration positives and explicit negatives")
    durations = [float(row["duration_seconds"]) for row in negatives]
    require(all(0 < d < 86400 for d in durations),
            "invalid explicitly reviewed negative duration")
    require(sum(int(row["baseline_tracked_proposals"]) for row in negatives) == 524,
            "calibration baseline negative proposal drift")
    return {
        "schema_version": 1,
        "status": "p4_readonly_inventory_not_new_validation",
        "p31_source_run_id": P31_RUN,
        "p32_source_run_id": P32_RUN,
        "p31_report_sha256": digest,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "independent_test": {
            "manual_references": 182, "recording_groups": 1,
            "explicit_reviewed_negative_wavs": 0,
            "scientific_superiority_supported": False
        },
        "existing_calibration_only": {
            "manual_references": 493, "annotated_positive_wavs": 37,
            "explicit_reviewed_negative_wavs": 203,
            "reviewed_negative_seconds": sum(durations),
            "recording_groups": 5,
            "v4_negative_proposals": 524
        },
        "new_independent_cohorts_verified": 0,
        "next_action": "Collect genuinely new independent sessions and reviewed no_chirp WAVs; pre-register a new split before any evaluation.",
        "heldout_test_wav_json_opened": False,
        "p31_test_reexecution_authorized": False,
        "parameter_tuning_from_p31_authorized": False,
        "scientific_merge_authorized": False
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    root = args.data_root.resolve()
    output = args.output.resolve()
    experiments = root / "lab-scientific-experiments"
    paths = {
        "p32": experiments / ("p32-analysis-" + P32_RUN) / "summary.json",
        "p2": experiments / "p2-44887277704" / "report.json",
        "p25": experiments / "p25-44945648853" / "report.json",
        "positives": experiments / "p2-44887277704" / "positive_trajectory_pairs.csv",
        "negatives": experiments / "p2-44887277704" / "negative_tracked_proposals.csv",
        "manifest": root / "dataset-v1" / "manifest.csv",
    }
    require(all(path.is_file() for path in paths.values()), "missing immutable P3.2 or P2/P2.5 evidence")
    require(output != root and not output.exists()
            and all(not output.is_relative_to(path.parent) for path in paths.values()),
            "new output must be separate from all original evidence")
    # Read manifest as raw bytes for digest verification ONLY. Never parse its split membership.
    require(sha256(paths["manifest"]) == MANIFEST_SHA, "frozen corpus manifest drift")
    result = audit(read_json(paths["p32"]), read_json(paths["p2"]),
                   read_json(paths["p25"]), read_csv(paths["positives"]),
                   read_csv(paths["negatives"]))
    result["source_evidence_sha256"] = {
        name: sha256(path) for name, path in paths.items() if name != "manifest"
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "audit.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    (output / "audit.md").write_text(
        "# P4.0/P4.1 — Scientific closure and calibration cohort audit\n\n"
        "P3 independent test is consumed; no further access or tuning is allowed.\n\n"
        "- Test: 182 annotated chirps, one recording group and zero reviewed negative WAVs.\n"
        "- Scientific promotion: **NOT supported**; V4 remains reference.\n"
        "- Existing calibration: 493 manual chirps in 37 positive WAVs; "
        "203 explicitly reviewed no_chirp WAVs across five recording groups.\n"
        "- Positive WAVs may be incompletely annotated and are **never negatives**.\n"
        "- These calibration WAVs do **not** constitute a fresh independent holdout.\n"
        "- New independent cohorts verified: **zero**.\n"
        "- Next: collect new sessions and reviewed negatives, then freeze a new protocol.\n"
        "- No scientific merge, P3 replay, threshold retuning or source annotation edits.\n",
        encoding="utf-8"
    )
    print("P4_AUDIT: " + json.dumps({
        "status": result["status"], "calibration": result["existing_calibration_only"],
        "new_independent_cohorts_verified": 0, "scientific_merge_authorized": False
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
