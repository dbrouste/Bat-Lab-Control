"""P3.2: analysis of the already-computed P3.1 report ONLY.

NEVER imports the scientific evaluator, detector or loads WAV, annotation JSON,
dataset manifest or positive_pairs.json. This does not rerun the held-out test.
Any absent negative cohort or independent session support is inconclusive.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from scripts.p30e_diagnostic_gate import require, load
from scripts.p31_freeze_guard import (
    DETECTOR_SHA, EVALUATOR_SHA, MANIFEST_SHA, PRIMARY, SECONDARY,
)

P31_RUN = "44999371210"
LOCK_NAME = "p31-independent-test-one-shot-20261122.lock"


def count(value, label):
    require(type(value) is int and value >= 0, label + " must be integer >=0")
    return value


def number(value, label):
    require(type(value) in (int, float) and math.isfinite(float(value)),
            label + " must be finite")
    return float(value)


def summarize(report: dict, lock: dict) -> dict:
    """Aggregate evidence only; no paths of original test audio are emitted."""
    require(report.get("schema_version") == 1 and
            report.get("status") == "complete" and
            report.get("partition") == "test" and
            report.get("independent_validation") is True and
            report.get("heldout_test_wav_json_opened") is True and
            report.get("scientific_merge_authorized") is False and
            report.get("no_parameter_tuning") is True and
            report.get("dataset_manifest_sha256") == MANIFEST_SHA and
            report.get("experiment_sha") == EVALUATOR_SHA and
            report.get("detector_sha") == DETECTOR_SHA,
            "P3.1 independent result has invalid provenance or test-lock status")
    require(lock.get("mode") == "p31_independent_test_one_shot_consumed" and
            lock.get("github_run_id") == P31_RUN and
            lock.get("nonce") == "p31-frozen-once-20261122-01" and
            lock.get("test_partition") == "test" and
            lock.get("scientific_merge_authorized") is False,
            "P3.1 one-shot durable ledger missing or invalid")
    stats = report.get("statistics")
    require(isinstance(stats, dict), "missing independently computed statistics")
    manual = count(stats.get("manual_references"), "manual_references")
    baseline = count(stats.get("v4_tracked_manual_references"), "V4 tracks")
    primary = count(stats.get("primary_tracked_manual_references"), "primary tracks")
    secondary = count(stats.get("secondary_tracked_manual_references"), "secondary tracks")
    negatives = count(stats.get("reviewed_negative_wavs"), "reviewed negatives")
    groups = count(stats.get("recording_groups"), "recording groups")
    require(manual > 0 and baseline <= manual and primary <= manual and
            secondary <= manual and groups > 0,
            "invalid matched manual reference denominator")
    delta = (primary - baseline) / manual
    require(math.isclose(number(stats.get("primary_paired_recall_delta"),
                                "paired delta"), delta, rel_tol=0, abs_tol=1e-12),
            "paired test recall delta inconsistent")
    neg_old = count(stats.get("v4_negative_tracked_proposals"), "V4 negatives")
    neg_new = count(stats.get("primary_negative_tracked_proposals"), "primary negatives")
    neg_secondary = count(stats.get("secondary_negative_tracked_proposals"), "secondary negatives")
    neg_hours = number(stats.get("negative_hours"), "negative_hours")
    require(neg_hours >= 0 and (negatives > 0) == (neg_hours > 0) and
            (negatives > 0 or (neg_old == neg_new == neg_secondary == 0)),
            "negative cohort duration or proposal totals inconsistent")
    ci = stats.get("primary_recall_cluster_ci95")
    if groups < 3 or negatives == 0:
        require(ci is None,
                "cannot report session bootstrap CI without predeclared group/negative support")
    else:
        require(isinstance(ci, dict) and ci.get("seed") == 42 and
                ci.get("replicates") == 2000 and
                ci.get("unit") == "recording_session" and
                number(ci.get("p025"), "CI lower") <= number(ci.get("p975"), "CI upper"),
                "unexpected preregistered bootstrap convention")
    snr = stats.get("snr_strata")
    require(isinstance(snr, dict) and set(snr) ==
            {"low_le15", "medium_15_35", "high_ge35"},
            "missing fixed SNR strata")
    require(sum(count(x.get("manual_refs"), "strata manual_refs")
                for x in snr.values()) == manual,
            "SNR strata total differs from reference denominator")
    geom = stats.get("paired_geometric_diagnostics")
    require(isinstance(geom, dict) and
            geom.get("unit") == "kHz_eq" and
            geom.get("signed_perpendicular_error_available") is False,
            "incompatible geometric metric or incorrectly claimed signed errors")
    eligible = bool(
        negatives > 0 and groups >= 3 and primary > baseline and
        ci is not None and ci["p025"] > 0 and neg_new <= neg_old)
    require(stats.get("promotion_candidate_eligible_for_human_review") is eligible,
            "scientific promotion eligibility differs from frozen rule")
    require(stats.get("scientific_auto_merge_authorized") is False,
            "scientific promotion is never automatic")
    limitations = []
    if groups < 3:
        limitations.append("Fewer than three independent recording groups: no inferential session-bootstrap interval.")
    if negatives == 0:
        limitations.append("No explicitly reviewed no_chirp WAVs: false-proposal nonregression is not assessable.")
    if negatives > 0 and neg_new > neg_old:
        limitations.append("Primary candidate increased proposals on reviewed no_chirp WAVs.")
    if not eligible and not limitations:
        limitations.append("Primary superiority was not established under the preregistered decision rule.")
    return {
        "schema_version": 1, "status": "independent_report_read_only",
        "p31_source_run_id": P31_RUN,
        "recording_groups": groups, "manual_references": manual,
        "v4_tracked_manual_references": baseline,
        "primary_tracked_manual_references": primary,
        "secondary_tracked_manual_references_descriptive": secondary,
        "v4_recall": baseline / manual,
        "primary_recall": primary / manual,
        "primary_paired_recall_delta": delta,
        "primary_additional_matched_manual_references": primary - baseline,
        "reviewed_negative_wavs": negatives, "negative_recording_hours": neg_hours,
        "v4_reviewed_negative_tracked_proposals": neg_old,
        "primary_reviewed_negative_tracked_proposals": neg_new,
        "secondary_reviewed_negative_proposals_descriptive": neg_secondary,
        "primary_recall_cluster_ci95": ci,
        "snr_strata": snr,
        "paired_geometric_diagnostics": geom,
        "scientific_superiority_supported": eligible,
        "scientific_auto_merge_authorized": False,
        "human_scientific_review_required": True,
        "no_holdout_reexecution": True,
        "limitations": limitations,
    }


def markdown(summary: dict) -> str:
    n = summary["manual_references"]
    v4 = summary["v4_tracked_manual_references"]
    p = summary["primary_tracked_manual_references"]
    delta = summary["primary_additional_matched_manual_references"]
    lines = [
        "# P3.2 — Independent test (read-only aggregate report)",
        "",
        "Source: pinned one-shot P3.1 run " + P31_RUN + ". No WAV/JSON reopened.",
        "",
        f"- Human annotated references: **{n}**.",
        f"- V4 matches/tracks: **{v4}/{n} ({100*v4/n:.2f}%)**.",
        f"- Primary gated hybrid: **{p}/{n} ({100*p/n:.2f}%)**.",
        f"- Paired difference: **{delta:+d} chirps ({100*delta/n:+.2f} percentage points)**.",
        f"- Secondary descriptive: **{summary['secondary_tracked_manual_references_descriptive']}/{n}**.",
        f"- Independent recording groups: **{summary['recording_groups']}**.",
        f"- Explicitly reviewed no_chirp WAV: **{summary['reviewed_negative_wavs']}**.",
        "",
        "## Prespecified scientific interpretation",
        "",
        ("The candidate **is eligible for human review**, but deployment still "
         "requires a separate human decision."
         if summary["scientific_superiority_supported"] else
         "**Independent overall superiority is NOT demonstrated.** Production V4 remains unchanged."),
        "",
        "Missing negative reference data does not mean zero false positives.",
        "One recording session does not support generalization to other independent sessions.",
        "Signed perpendicular geometric error was not available from the frozen evaluator.",
        "No threshold retuning, no rerun of the independent partition, no automatic merge.",
        "",
        "## Limitations",
        "",
        *["- " + limit for limit in summary["limitations"]],
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--lock", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    require(args.report.name == "report.json" and
            args.report.parent.name == "p31-independent-" + P31_RUN and
            args.lock.name == LOCK_NAME,
            "cannot inspect any nonfrozen or different P3.1 report")
    summary = summarize(load(args.report), load(args.lock))
    out = args.output.resolve()
    require(not out.exists() and not out.is_relative_to(args.report.resolve().parent),
            "P3.2 output must be new and separate from independent raw evaluation")
    out.mkdir(parents=True, exist_ok=False)
    summary["p31_original_report_sha256"] = hashlib.sha256(args.report.read_bytes()).hexdigest()
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(markdown(summary), encoding="utf-8")
    public = {k: summary[k] for k in (
        "status", "manual_references", "recording_groups",
        "v4_tracked_manual_references", "primary_tracked_manual_references",
        "secondary_tracked_manual_references_descriptive",
        "primary_additional_matched_manual_references", "primary_paired_recall_delta",
        "reviewed_negative_wavs", "scientific_superiority_supported",
        "scientific_auto_merge_authorized", "limitations")}
    print("P32_AGGREGATE: " + json.dumps(public, ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
