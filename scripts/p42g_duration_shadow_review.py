"""P4.2g: isolated post-tracking duration>=1 ms prototype, review-only.

This module NEVER calls or modifies production V4 detector. It consumes solely
frozen P4.2c calibration predicted-track features and the P4.2e fixed-rule
scoreboard, then emits a deterministic local review queue. It NEVER opens WAVs,
annotations, a dataset manifest, or the consumed P3 held-out test.

The 54 negative proposals are *unadjudicated* review items; matching manual
chirps retained on calibration does not establish sensitivity on unseen audio.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

from scripts.p30_freeze_inventory import require, sha256
from scripts.p42d_feature_compare import (
    POS, NEG, SOURCE_RUN, compare as validate_features, read_table,
)
from scripts.p42e_fixed_hypotheses import FIXED_RULES
from scripts.p42f_publish_scoreboard import publish as validate_fixed_rules

P42E_RUN = "45006641819"
RULE_ID = "p21_track_duration_ge_1ms"
DURATION_MS = 1.0
MAX_POSITIVE_CONTROLS = 20
MAX_RETAINED_NEGATIVE_CONTROLS = 20

assert FIXED_RULES[RULE_ID] == (("track_duration_ms", DURATION_MS),)


def duration_filter(rows: list[dict], reference: dict) -> tuple[dict, list[dict]]:
    """Pure shadow filter with exact P4.2c row identities and fixed P2.1 rule."""
    validated = validate_fixed_rules(reference)
    pinned = next(r for r in validated if r["historical_rule"] == RULE_ID)
    require(pinned["manual_v4_chirps_retained"] == 401
            and pinned["manual_v4_chirps_lost"] == 0
            and pinned["high_snr_v4_chirps_lost"] == 0
            and pinned["negative_v4_proposals_retained"] == 470
            and pinned["negative_v4_proposals_suppressed"] == 54,
            "P4.2e duration hypothesis/paired counts changed")

    pos = []
    suppressed = []
    retained = []
    seen = set()
    for r in rows:
        wav = r.get("calibration_wav", "")
        require(isinstance(wav, str) and wav.startswith("calibration/wav/")
                and all(part not in ("", ".", "..") for part in wav.split("/"))
                and "\\" not in wav and ":" not in wav,
                "untrusted or non-calibration WAV path")
        candidate = str(r.get("candidate_index", ""))
        require(candidate.isdigit() and str(int(candidate)) == candidate,
                "invalid tracked candidate index")
        class_name = r.get("cohort")
        require(class_name in (POS, NEG), "invalid P4.2c cohort")
        key = (wav, candidate)
        require(key not in seen, "duplicate V4 tracked trajectory identity")
        seen.add(key)
        duration = float(r["track_duration_ms"])
        require(math.isfinite(duration) and duration > 0,
                "nonpositive/nonfinite predicted trajectory duration")
        keep = duration >= DURATION_MS
        chirp = str(r.get("chirp_id", ""))
        require((bool(chirp) and class_name == POS)
                or (not chirp and class_name == NEG),
                "missing positive manual chirp ID or negative label contamination")
        item = {
            "calibration_wav": wav,
            "candidate_index": candidate,
            "manual_chirp_id": chirp,
            "track_duration_ms": format(duration, ".9g"),
            "filter_keeps": str(keep),
        }
        if class_name == POS:
            pos.append(item)
            require(keep, "lost a manually matched/tracked V4 chirp")
        elif keep:
            retained.append(item)
        else:
            suppressed.append(item)

    require(len(pos) == 401 and len(retained) == 470 and len(suppressed) == 54,
            "P4.2g cohort counts differ from validated P4.2e fixed-rule result")
    require(len({(r["calibration_wav"], r["manual_chirp_id"]) for r in pos}) == 401,
            "duplicate manual positive reference")
    require(len({r["calibration_wav"] for r in (*retained, *suppressed)}) == 102,
            "negative review WAV cohort drift")
    # All suppressed proposals are included for possible human inspection.
    # No morphology threshold is fitted here.
    neg_order = sorted(suppressed, key=lambda r: (
        -sum(x["calibration_wav"] == r["calibration_wav"] for x in suppressed),
        r["calibration_wav"], int(r["candidate_index"])))
    pos_controls = sorted(pos, key=lambda r: (
        float(r["track_duration_ms"]), r["calibration_wav"],
        int(r["candidate_index"])))[:MAX_POSITIVE_CONTROLS]
    neg_controls = sorted(retained, key=lambda r: (
        float(r["track_duration_ms"]), r["calibration_wav"],
        int(r["candidate_index"])))[:MAX_RETAINED_NEGATIVE_CONTROLS]
    queue = []
    for label, items in (
        ("negative_suppressed_unadjudicated", neg_order),
        ("positive_preserved_near_boundary", pos_controls),
        ("negative_retained_near_boundary", neg_controls),
    ):
        for r in items:
            queue.append({
                "review_rank": len(queue) + 1,
                "review_cohort": label,
                **r,
                "review_decision": "pending",
                "review_note": "",
            })
    negative_wav_counts = Counter(r["calibration_wav"] for r in suppressed)
    result = {
        "schema_version": 1,
        "status": "p42g_duration_1ms_shadow_filter_review_only",
        "filter_stage": "after_existing_v4_ridge_tracking",
        "fixed_source_historical_rule": RULE_ID,
        "fixed_minimum_duration_ms": DURATION_MS,
        "baseline_tracked_manual_v4_chirps": 401,
        "baseline_reviewed_negative_v4_proposals": 524,
        "calibration_positive_tracks_lost": 0,
        "calibration_negative_proposals_suppressed": 54,
        "calibration_negative_proposals_retained": 470,
        "negative_wavs_with_suppressed_proposals": len(negative_wav_counts),
        "review_queue_suppressed_negative_proposals": len(suppressed),
        "review_queue_retained_positive_controls": len(pos_controls),
        "review_queue_retained_negative_controls": len(neg_controls),
        "review_queue_total": len(queue),
        "suppression_fraction_on_reviewed_negative_tracks_only": 54/524,
        "no_new_parameter_selected": True,
        "no_detector_write": True,
        "no_audio_or_annotation_opened": True,
        "no_p3_test_replay": True,
        "no_scientific_merge_authorized": True,
        "review_needed_before_any_scientific_decision": True,
        "limitations": (
            "Calibration-only shadow filtering of already-tracked V4 trajectory features; "
            "negative proposals require acoustic adjudication. The 401 references are "
            "only V4-matched/tracked annotations; other manually annotated chirps "
            "remain outside this particular conditional filter recall denominator. "
            "The selected inspection controls are not an unbiased sample. "
            "Does not demonstrate independent generalization or application FP rate."
        ),
    }
    return result, queue


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--features", required=True, type=Path)
    p.add_argument("--screen", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    source = args.features.resolve()
    screen = args.screen.resolve()
    output = args.output.resolve()
    require(source.name == "p42c-features-" + SOURCE_RUN
            and screen.name == "p42e-fixed-screen-" + P42E_RUN
            and (source/"report.json").is_file()
            and (source/"paired_v4_features.csv").is_file()
            and (screen/"screen.json").is_file(),
            "only completed frozen P4.2c and P4.2e calibration sources accepted")
    require(not output.exists() and all(
        output != root and not output.is_relative_to(root) and
        not root.is_relative_to(output)
        for root in (source, screen)), "must write a separate, new output directory")
    rows = read_table(source/"paired_v4_features.csv")
    validate_features(json.loads((source/"report.json").read_text(encoding="utf-8")), rows)
    result, queue = duration_filter(rows, json.loads(
        (screen/"screen.json").read_text(encoding="utf-8")))
    result["source_sha256"] = {
        "p42c_report": sha256(source/"report.json"),
        "p42c_features": sha256(source/"paired_v4_features.csv"),
        "p42e_fixed_rule_screen": sha256(screen/"screen.json"),
    }
    output.mkdir(parents=True, exist_ok=False)
    (output/"summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    with (output/"calibration_duration_review_queue.csv").open(
            "x", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(queue[0]))
        writer.writeheader()
        writer.writerows(queue)
    (output/"summary.md").write_text(
        "# P4.2g — Shadow filter ≥1 ms, calibration only\n\n"
        "An existing P2.1 rule evaluated AFTER the V4 tracker, not a V4 code change.\n"
        "- Existing annotated chirps retained: **401/401**.\n"
        "- Existing no_chirp tracked proposals suppressed: **54/524** (10.3%).\n"
        f"- Negative recordings affected: **{result['negative_wavs_with_suppressed_proposals']}**.\n"
        f"- Local acoustic inspection queue: **{len(queue)}** entries "
        "(54 suppressed proposals, up to 20 near-boundary annotated positives "
        "and 20 retained-negative controls).\n"
        "- The 54 candidates are NOT automatically adjudicated false positives.\n"
        "- No retuning, test replay, production filter activation or automatic promotion.\n",
        encoding="utf-8")
    print("P42G_DURATION_REVIEW: " + json.dumps({
        "status": result["status"],
        "manual_chirps_lost": result["calibration_positive_tracks_lost"],
        "negative_proposals_suppressed": result["calibration_negative_proposals_suppressed"],
        "review_items": result["review_queue_total"],
        "scientific_merge_authorized": False,
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
