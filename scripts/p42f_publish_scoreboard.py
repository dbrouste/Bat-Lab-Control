"""P4.2f: public-safe numeric readout of already-computed P4.2e calibration screen.

No audio, manifest, annotations, test data, threshold search or model selection.
This prints aggregate performance only; individual WAV/chirp identities omitted.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from scripts.p30_freeze_inventory import require, sha256
from scripts.p42e_fixed_hypotheses import FIXED_RULES

SOURCE_RUN = "45006641819"


def publish(report):
    require(report.get("status") == "p42e_fixed_hypotheses_calibration_screen_only"
            and report.get("baseline_v4_tracked_manual_chirps") == 401
            and report.get("baseline_v4_negative_tracked_proposals") == 524
            and report.get("baseline_manually_annotated_references_total") == 493
            and report.get("candidate_selected") is False
            and report.get("threshold_optimized") is False
            and report.get("classifier_trained") is False
            and report.get("detector_production_changed") is False
            and report.get("p3_test_reopened") is False
            and report.get("scientific_merge_authorized") is False,
            "P4.2e frozen scientific provenance or safety drift")
    rules = report.get("historical_fixed_rules")
    require(isinstance(rules, dict) and set(rules) == set(FIXED_RULES),
            "unexpected P4.2e hypothesis membership")
    total = report.get("baseline_tracked_positive_by_snr")
    require(isinstance(total, dict) and set(total) ==
            {"low_le15", "medium_15_35", "high_ge35"}
            and all(type(x) is int and x >= 0 for x in total.values())
            and sum(total.values()) == 401,
            "P2 positive reference SNR strata drift")
    safe = []
    for name in FIXED_RULES:
        r = rules[name]
        pos = r.get("matched_v4_positive_tracks_retained")
        poslost = r.get("matched_v4_positive_tracks_lost")
        neg = r.get("negative_v4_proposals_retained")
        negsupp = r.get("negative_v4_proposals_suppressed_descriptive")
        groups = r.get("snr_strata")
        require(all(type(x) is int and x >= 0 for x in (pos,poslost,neg,negsupp))
                and pos + poslost == 401
                and neg + negsupp == 524
                and isinstance(groups, dict) and set(groups) == set(total)
                and all(isinstance(g, dict)
                        and all(type(g.get(k)) is int and g[k] >= 0
                                for k in ("baseline","retained","lost"))
                        and g["baseline"] == total[label]
                        and g["retained"] + g["lost"] == total[label]
                        for label,g in groups.items())
                and sum(g["lost"] for g in groups.values()) == poslost
                and r.get("same_calibration_only") is True
                and r.get("independent_validation") is False,
                "P4.2e paired rule score/denominators inconsistent")
        safe.append({
            "historical_rule": name,
            "manual_v4_chirps_retained": pos,
            "manual_v4_chirps_lost": poslost,
            "high_snr_v4_chirps_lost": groups["high_ge35"]["lost"],
            "medium_snr_v4_chirps_lost": groups["medium_15_35"]["lost"],
            "low_snr_v4_chirps_lost": groups["low_le15"]["lost"],
            "negative_v4_proposals_retained": neg,
            "negative_v4_proposals_suppressed": negsupp,
        })
    return safe


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", required=True, type=Path)
    args = p.parse_args()
    source = args.source.resolve()
    require(source.name == "p42e-fixed-screen-" + SOURCE_RUN
            and (source / "screen.json").is_file(),
            "only immutable P4.2e completed output allowed")
    rows = publish(json.loads((source / "screen.json").read_text(encoding="utf-8")))
    print("P42F_SCOREBOARD_PROVENANCE: " + json.dumps({
        "p42e_source_run": SOURCE_RUN,
        "source_sha256": sha256(source / "screen.json"),
        "number_of_historical_rules": len(rows),
        "scientific_selection": False,
        "heldout_test_reused": False,
    }, separators=(",", ":")), flush=True)
    for row in rows:
        print("P42F_RULE: " + json.dumps(row, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
