"""P4.2b: deterministic *review* sampling of frozen calibration V4 negatives.

Builds an acoustic-inspection queue; not a detector experiment, postfilter,
new human label, test evaluation or statistically independent validation.
Never opens WAV/JSON; reads only existing calibration CSVs and reports.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

from scripts.p30_freeze_inventory import (
    DETECTOR_SHA, MANIFEST_SHA, P2_SHA, require, read_csv, read_json,
    safe_calibration_relpath, sha256
)
from scripts.p4_readonly_audit import audit as verify_cohorts
from scripts.p42_negative_risk import describe as verify_negative_risk

P42_RUN_ID = "45002865108"
P42_PRIMARY = "sweep8_and_normal_contrast8_ge6"


def shortlist(negatives: list[dict], p24: dict, risk: dict) -> tuple[dict, list[dict]]:
    """Pure, deterministic selection. Counts are DESCRIPTIVE, not false alarms."""
    reference = verify_negative_risk(negatives)
    require(risk.get("status") == "p42_calibration_negative_descriptive_only"
            and risk.get("dataset_manifest_sha256") == MANIFEST_SHA
            and risk.get("independent_test_reused") is False
            and risk.get("scientific_merger_authorized") is False
            and risk.get("negative_risk") == reference,
            "P4.2 report has drifted relative to its immutable calibration inputs")
    require(p24.get("status") == "complete"
            and p24.get("dataset_manifest_sha256") == MANIFEST_SHA
            and p24.get("p0_detector_sha") == DETECTOR_SHA
            and p24.get("p2_experiment_sha") == P2_SHA
            and p24.get("previously_matched_refs") == 401
            and p24.get("manual_references") == 493
            and p24.get("reviewed_negative_wavs") == 203
            and p24.get("heldout_test_wav_json_opened") is False
            and p24.get("scientific_merge_authorized") is False,
            "Pinned P2.4 calibration evidence or safety status changed")
    primary = p24.get("fixed_gate_full_calibration_results", {}).get(P42_PRIMARY, {})
    require(primary.get("negative_tracked_proposals") == 524
            and primary.get("added_negative_tracked_proposals_vs_v4") == 0
            and primary.get("matched_manual_refs_after_gate_conservative") == 421
            and primary.get("preserves_existing_v4_seeds_by_construction") is True
            and primary.get("independent_validation") is False
            and primary.get("scientific_merge_authorized") is False,
            "Additive-gate calibration counts or interpretation changed")
    rows = []
    for item in negatives:
        name = safe_calibration_relpath(item["wav"])
        try:
            tracks = int(item["baseline_tracked_proposals"])
            seeds = int(item["baseline_candidates"])
            duration = float(item["duration_seconds"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError("invalid calibration risk CSV") from exc
        require(str(tracks) == item["baseline_tracked_proposals"]
                and str(seeds) == item["baseline_candidates"]
                and 0 <= tracks <= seeds
                and math.isfinite(duration) and 0 < duration < 86400,
                "invalid baseline proposal/count/exposure")
        requires_review = item.get("baseline_wav_has_tracked_proposal")
        require(requires_review in (None, "True", "False"),
                "invalid optional historical WAV proposal flag")
        require(requires_review is None or (requires_review == "True") == (tracks > 0),
                "historical proposal flag disagrees with track count")
        rows.append({
            "calibration_wav": name,
            "baseline_tracked_proposals": tracks,
            "baseline_candidates": seeds,
            "duration_seconds": round(duration, 6),
            "tracked_proposals_per_minute": round(60 * tracks / duration, 6),
        })
    require(len(rows) == 203
            and len({r["calibration_wav"] for r in rows}) == 203
            and sum(r["baseline_tracked_proposals"] > 0 for r in rows) == 102,
            "reviewed negative identities or observed P4.2 cohort count changed")
    positive = sorted(
        (r for r in rows if r["baseline_tracked_proposals"] > 0),
        key=lambda r: (-r["baseline_tracked_proposals"],
                       -r["tracked_proposals_per_minute"], r["calibration_wav"]),
    )
    zero = sorted(
        (r for r in rows if r["baseline_tracked_proposals"] == 0),
        key=lambda r: hashlib.sha256(("P42B-review-control:" + r["calibration_wav"]).encode()).hexdigest()
    )
    require(len(zero) == 101, "unexpected zero-proposal control pool")
    selected = []
    for rank, item in enumerate(positive[:20], 1):
        selected.append(dict(
            review_rank=rank, group="negative_high_proposal_burden",
            **item, review_decision="pending_audio_inspection",
            artifact_type="not_adjudicated",
        ))
    for idx, item in enumerate(zero[:10], 21):
        selected.append(dict(
            review_rank=idx, group="negative_zero_proposal_control",
            **item, review_decision="pending_audio_inspection",
            artifact_type="not_adjudicated",
        ))
    require(len(selected) == 30 and len({r["calibration_wav"] for r in selected}) == 30,
            "review shortlist not disjoint")
    summary = {
        "schema_version": 1,
        "status": "p42b_calibration_negative_acoustic_review_queue_only",
        "source_p42_run": P42_RUN_ID,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "reviewed_negative_wavs": 203,
        "v4_proposals": 524,
        "v4_wavs_with_proposals": 102,
        "v4_wavs_without_proposals": 101,
        "review_high_burden_wavs": 20,
        "review_zero_proposal_controls": 10,
        "v4_tracks_in_top20_review": sum(x["baseline_tracked_proposals"] for x in positive[:20]),
        "top20_proportion_of_v4_tracks": sum(x["baseline_tracked_proposals"] for x in positive[:20]) / 524,
        "calibration_primary_additive_gate_negative_tracks": 524,
        "calibration_primary_matched_manual_refs": 421,
        "calibration_v4_matched_manual_refs": 401,
        "calibration_only": True,
        "postfilter_experiment_executed": False,
        "new_threshold_selected": False,
        "independent_test_reopened": False,
        "scientific_merge_authorized": False,
        "warning": "V4 tracked proposals are not automatically confirmed false alarms; review shortlist is deliberately enriched and cannot estimate unbiased error rates."
    }
    return summary, selected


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
        "p24": exp / "p24-44945316237" / "report.json",
        "positives": exp / "p2-44887277704" / "positive_trajectory_pairs.csv",
        "negatives": exp / "p2-44887277704" / "negative_tracked_proposals.csv",
        "p42": exp / ("p42-negative-risk-" + P42_RUN_ID) / "risk.json",
        "manifest": root / "dataset-v1" / "manifest.csv",
    }
    require(all(p.is_file() for p in files.values()),
            "missing pinned calibration/P4.2 source evidence")
    require(not output.exists() and output != root and
            all(not output.is_relative_to(p.parent) for p in files.values()),
            "output must not overwrite or nest within scientific evidence")
    # Hash the entire manifest as opaque bytes; do not inspect test identities.
    require(sha256(files["manifest"]) == MANIFEST_SHA, "frozen manifest changed")
    negatives = read_csv(files["negatives"])
    verify_cohorts(read_json(files["p32"]), read_json(files["p2"]),
                   read_json(files["p25"]), read_csv(files["positives"]), negatives)
    summary, cases = shortlist(negatives, read_json(files["p24"]), read_json(files["p42"]))
    summary["evidence_sha256"] = {k: sha256(p) for k, p in files.items()}
    output.mkdir(parents=True, exist_ok=False)
    with (output / "negative_review_queue.csv").open("x", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(cases[0]))
        writer.writeheader()
        writer.writerows(cases)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    (output / "summary.md").write_text(
        "# P4.2b — V4 calibration negative review queue\n\n"
        "From already validated, explicitly reviewed no_chirp WAVs; no WAV/JSON opened.\n"
        "Selection is *purposefully biased* toward highly active negative WAVs; "
        "10 zero-proposal WAVs provide inspection controls.\n\n"
        f"- Proposals in high-burden top 20: {summary['v4_tracks_in_top20_review']}/524.\n"
        "- P2.4 primary additive gate: +20 matched annotated references "
        "with unchanged 524 baseline negative proposals *on calibration only*.\n"
        "- As an additive gate, it cannot suppress an existing V4 proposal.\n"
        "- Investigate echoes, interference and detector/tracker artifacts "
        "on calibration WAVs in native analyser before specifying a subtractive filter.\n"
        "- No independent test replay; no threshold tuning on P3; "
        "no automatic scientific merge.\n",
        encoding="utf-8")
    print("P42B_REVIEW: " + json.dumps({
        "status": summary["status"], "reviewed_negative_wavs": 203,
        "review_queue": len(cases),
        "top20_baseline_proposals": summary["v4_tracks_in_top20_review"],
        "scientific_merge_authorized": False
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
