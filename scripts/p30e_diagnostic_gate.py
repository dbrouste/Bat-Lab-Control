"""Strict, read-only validation of the P3.0e calibration report JSON.

No dataset/manifest/WAV/JSON annotation is opened. Avoids Windows PowerShell
PSObject member-enumeration ambiguity in the SNR and session group guards.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

EXPECTED = {
    "manual_references": 493,
    "reviewed_negative_wavs": 203,
    "recording_groups": 5,
    "v4_tracked_manual_references": 401,
    "primary_tracked_manual_references": 421,
    "secondary_tracked_manual_references": 423,
    "v4_negative_tracked_proposals": 524,
    "primary_negative_tracked_proposals": 524,
    "secondary_negative_tracked_proposals": 528,
}
SNR_KEYS = frozenset(("low_le15", "medium_15_35", "high_ge35"))
MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
EVALUATOR_SHA = "6e2ad6126dfa3a27989ccf15b81732d0e018912f"


def require(predicate, message: str) -> None:
    if not predicate:
        raise ValueError(message)


def integer(value, label: str) -> int:
    require(type(value) is int and value >= 0, label + " is not a nonnegative integer")
    return value


def audit(final: dict, matching: dict, previous: dict) -> dict:
    """Validate complete statistics without accessing the underlying data."""
    require(final.get("status") == "complete" and
            final.get("partition") == "calibration" and
            final.get("independent_validation") is False and
            final.get("heldout_test_wav_json_opened") is False and
            final.get("scientific_merge_authorized") is False and
            final.get("no_parameter_tuning") is True and
            final.get("dataset_manifest_sha256") == MANIFEST_SHA and
            final.get("detector_sha") == DETECTOR_SHA and
            final.get("experiment_sha") == EVALUATOR_SHA,
            "final evaluator report does not meet the calibration-only contract")

    stats = final.get("statistics")
    require(isinstance(stats, dict), "missing final statistics")
    for field, count in EXPECTED.items():
        require(integer(stats.get(field), field) == count, field + " differs from P2.4")
    require(math.isclose(float(stats.get("primary_paired_recall_delta")),
                         20.0 / 493.0, rel_tol=0, abs_tol=1e-12),
            "paired recall change differs from frozen calibration")

    strata = stats.get("snr_strata")
    require(isinstance(strata, dict) and set(strata) == SNR_KEYS,
            "SNR diagnostic strata keys incomplete")
    snr_totals = {}
    for field in ("manual_refs", "v4_tracks", "primary_tracks", "secondary_tracks"):
        values = [integer(strata[k].get(field), f"SNR {k}.{field}")
                  for k in SNR_KEYS]
        snr_totals[field] = sum(values)
    require(snr_totals["manual_refs"] == 493 and
            snr_totals["v4_tracks"] == 401 and
            snr_totals["primary_tracks"] == 421 and
            snr_totals["secondary_tracks"] == 423,
            "SNR strata do not reconcile with all reference outcomes")

    sessions = stats.get("per_session")
    require(isinstance(sessions, dict) and len(sessions) == 5,
            "unexpected number of independent calibration sessions")
    group_fields = {
        "manual_refs": 493, "v4_tracks": 401, "primary_tracks": 421,
        "reviewed_negative_wavs": 203, "v4_negative_tracks": 524,
        "primary_negative_tracks": 524,
    }
    session_totals = {}
    for field, expected in group_fields.items():
        total = sum(integer(row.get(field), f"session.{field}")
                    for row in sessions.values())
        session_totals[field] = total
        require(total == expected, f"session.{field} not conserved")

    geom = stats.get("paired_geometric_diagnostics")
    require(isinstance(geom, dict) and geom.get("unit") == "kHz_eq" and
            geom.get("signed_perpendicular_error_available") is False,
            "incorrect geometric protocol or signed-error label")
    geom_count = integer(geom.get("pair_count"), "perpendicular pair_count")
    require(0 < geom_count <= 401, "inconsistent paired geometry cohort")
    geom_mean = geom.get("mean_primary_minus_v4_absolute_perpendicular_error_khz_eq")
    require(geom_mean is not None and math.isfinite(float(geom_mean)),
            "nonfinite perpendicular geometry mean")

    ci = stats.get("primary_recall_cluster_ci95")
    require(isinstance(ci, dict) and ci.get("unit") == "recording_session" and
            integer(ci.get("seed"), "bootstrap seed") == 42 and
            integer(ci.get("replicates"), "bootstrap replicates") == 2000 and
            math.isfinite(float(ci.get("p025"))) and
            math.isfinite(float(ci.get("p975"))) and
            float(ci["p025"]) <= float(ci["p975"]),
            "session bootstrap protocol differs from calibration")
    require(stats.get("negative_nonregression") is True and
            stats.get("scientific_auto_merge_authorized") is False,
            "calibration outcome or scientific lock differs")

    require(matching.get("status") == "matching_replay_verified_not_frozen" and
            matching.get("dataset_manifest_sha256") == MANIFEST_SHA and
            matching.get("p31_independent_test_authorized") is False and
            matching.get("heldout_wav_json_opened") is False and
            matching.get("scientific_merge_authorized") is False,
            "P3.0c provenance or test lock mismatch")
    require(previous.get("status") == "complete" and
            previous.get("partition") == "calibration" and
            previous.get("heldout_test_wav_json_opened") is False,
            "P3.0d must be a complete calibration-only report")
    old = previous.get("statistics", {})
    for field in EXPECTED:
        require(old.get(field) == stats[field],
                "P3.0d scientific count drift for " + field)

    return {
        "status": "calibration_diagnostics_verified_not_frozen",
        "snr_totals": snr_totals,
        "session_totals": session_totals,
        "geometry_pairs": geom_count,
        "independent_test_authorized": False,
    }


def load(path: Path) -> dict:
    content = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(content, dict), "expected JSON object")
    return content


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--matching", required=True, type=Path)
    parser.add_argument("--previous", required=True, type=Path)
    args = parser.parse_args()
    summary = audit(load(args.report), load(args.matching), load(args.previous))
    summary["report_sha256"] = hashlib.sha256(args.report.read_bytes()).hexdigest()
    print("P30E_DIAGNOSTIC_GATE: " + json.dumps(summary, separators=(",", ":")),
          flush=True)


if __name__ == "__main__":
    main()
