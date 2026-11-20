"""Strict, read-only P0 scientific baseline audit for the frozen calibration split.

No automatic repair, corpus synchronization, threshold change, or test audio read.
The benchmark replay is performed separately, in an isolated output directory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

LAB_SHA = "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"
EXPECTED = {
    "files_evaluated": 240, "files_missing": 0,
    "annotated": 493, "candidates": 1831,
    "matched": 401, "tracked": 401,
    "weighted_detector_recall": 0.8530941058414251,
    "full_pipeline_within_tolerance_fraction": 0.724421906693712,
    "weighted_full_pipeline_within_tolerance_fraction": 0.7589219864348378,
    "mean_geometric_error_khz_eq": 1.167683075192356,
    "mean_geometric_coverage_fraction": 0.9530673316708229,
}
BY_SNR = {
    "low_15_db_or_less": (2, 0),
    "medium_15_to_35_db": (131, 67),
    "high_35_db_or_more": (360, 334),
}
NEGATIVE = {"wav_count": 203, "wavs_with_candidate_alert": 108,
            "candidate_alerts": 677}
ABS_TOL = 1e-8


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def same(a: object, b: object) -> bool:
    if type(a) in (int, float) and type(b) in (int, float):
        return math.isfinite(a) and math.isfinite(b) and math.isclose(
            a, b, rel_tol=1e-9, abs_tol=ABS_TOL)
    return a == b


def inspect_manifest(dataset: Path) -> dict:
    manifest = dataset / "manifest.csv"
    require(manifest.is_file(), "missing frozen manifest")
    sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    require(sha == MANIFEST_SHA, "manifest SHA-256 drift; STOP and review corpus changes")
    with manifest.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        require({"partition", "dataset_wav", "dataset_json", "wav_sha256",
                 "json_sha256"}.issubset(reader.fieldnames or []),
                "manifest required columns missing")
        rows = list(reader)
    partitions = {"calibration": [], "test": []}
    json_partitions: dict[str, set[str]] = {}
    wav_sha_partitions: dict[str, set[str]] = {}
    for row in rows:
        split = row["partition"]
        require(split in partitions, "unknown manifest partition")
        partitions[split].append(row)
        annotation = row["dataset_json"].replace("\\", "/").casefold()
        json_partitions.setdefault(annotation, set()).add(split)
        wav_hash = row["wav_sha256"].lower()
        require(len(wav_hash) == 64 and len(row["json_sha256"]) == 64,
                "invalid manifest checksum")
        wav_sha_partitions.setdefault(wav_hash, set()).add(split)
    require(len(partitions["calibration"]) == 428, "calibration WAV count drift")
    require(len(partitions["test"]) > 0, "held-out test partition missing")
    require(all(len(v) == 1 for v in json_partitions.values()),
            "annotation JSON appears in both partitions")
    require(all(len(v) == 1 for v in wav_sha_partitions.values()),
            "identical audio fingerprint crosses split")
    # We intentionally do not open WAV or JSON files in the test partition.
    return {"sha256": sha, "calibration_rows": len(partitions["calibration"]),
            "test_rows_metadata_only": len(partitions["test"]),
            "heldout_wav_json_opened": False}


def report_invariants(report: dict, name: str) -> None:
    metadata = report["metadata"]
    frozen = metadata["frozen_dataset"]
    require(metadata["status"] == "complete", f"{name}: incomplete benchmark")
    require(frozen["partition"] == "calibration", f"{name}: accessed non-calibration partition")
    require(frozen["hashes_verified"] is True, f"{name}: WAV/JSON hashes unverified")
    require(frozen["manifest_sha256"] == MANIFEST_SHA, f"{name}: manifest mismatch")
    require(frozen["wav_count"] == 428, f"{name}: unexpected calibration WAV count")
    require(metadata["laboratory_git"]["git_commit"] == LAB_SHA,
            f"{name}: incorrect laboratory revision")
    require(metadata["algorithm_git"]["git_commit"] == DETECTOR_SHA,
            f"{name}: incorrect detector revision")
    require(metadata["laboratory_git"]["git_dirty"] is False,
            f"{name}: laboratory checkout dirty")
    require(metadata["algorithm_git"]["git_dirty"] is False,
            f"{name}: detector checkout dirty")
    require(metadata["include_reviewed_negatives"] is True,
            f"{name}: negative cohort missing")
    require(metadata["scoring_protocol"] == "square_normals_v1",
            f"{name}: geometry protocol changed")
    require(metadata["geometric_tolerances_calibrated"] is False,
            f"{name}: unexpected tolerance calibration claim")
    require(metadata["positive_annotations_exhaustive"] is False,
            f"{name}: incorrect assertion of exhaustive positive annotations")
    totals = report["totals"]
    for key, value in EXPECTED.items():
        require(same(totals[key], value), f"{name}: expected {key}={value}, got {totals[key]}")
    neg = totals["reviewed_no_chirp"]
    for key, value in NEGATIVE.items():
        require(neg[key] == value, f"{name}: negative {key} changed")
    for key, (count, matched) in BY_SNR.items():
        group = totals["by_snr"][key]
        require(group["annotated"] == count and group["detector_matched"] == matched,
                f"{name}: SNR cohort {key} changed")
    require(len(report["details"]) == 493, f"{name}: incomplete reference details")


def compare(reference: dict, replay: dict) -> dict:
    report_invariants(reference, "reference")
    report_invariants(replay, "replay")
    mr, mp = reference["metadata"], replay["metadata"]
    for key in ("dataset_fingerprint", "input_fingerprints", "scoring_protocol",
                "geometry_distance_unit", "geometry_time_scale_policy",
                "geometry_matching_policy", "options"):
        require(mr[key] == mp[key], f"reference/replay {key} changed")
    keys = list(EXPECTED)
    for key in keys:
        require(same(reference["totals"][key], replay["totals"][key]),
                f"nonreproducible scientific metric: {key}")
    for key in BY_SNR:
        a, b = reference["totals"]["by_snr"][key], replay["totals"]["by_snr"][key]
        for metric in ("annotated", "detector_matched", "tracking_succeeded",
                       "full_pipeline_within_tolerance_fraction"):
            require(same(a.get(metric), b.get(metric)),
                    f"nonreproducible {key}.{metric}")
    # Aggregate equality alone can mask per-reference swaps. Compare selected
    # scientific fields by stable reference ID while excluding timing metadata.
    def keyed_details(data):
        entries = {}
        for item in data["details"]:
            key = (item["file"], str(item["chirp_id"]))
            require(key not in entries, "duplicate chirp identity in benchmark")
            entries[key] = item
        return entries
    original = keyed_details(reference)
    observed = keyed_details(replay)
    require(original.keys() == observed.keys(), "reference identity set changed")
    details_fields = ("detector_matched", "tracking_success",
                      "start_error_ms", "end_error_ms",
                      "mean_geometric_error_khz_eq",
                      "geometric_coverage_fraction",
                      "within_snr_tolerance_fraction", "candidate_index")
    for key in original:
        for field in details_fields:
            if field in original[key] or field in observed[key]:
                require(same(original[key].get(field), observed[key].get(field)),
                        "nonreproducible per-chirp metric: " + field)
    for key in NEGATIVE:
        require(reference["totals"]["reviewed_no_chirp"][key] ==
                replay["totals"]["reviewed_no_chirp"][key],
                f"nonreproducible negative metric: {key}")
    return {"code_fingerprint_note": "Source SHA pinned; legacy code_fingerprint includes absolute paths and is not cross-run comparable",
            "matched_references": replay["totals"]["matched"],
            "annotated_references": replay["totals"]["annotated"],
            "negative_candidates": replay["totals"]["reviewed_no_chirp"]["candidate_alerts"],
            "metrics_compared": keys, "by_snr_compared": list(BY_SNR),
            "code_fingerprint": mp["code_fingerprint"],
            "dataset_fingerprint": mp["dataset_fingerprint"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase", choices=("preflight", "compare"), required=True)
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--reference-report", type=Path, required=True)
    ap.add_argument("--replay-report", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    result = {"schema_version": 1, "phase": args.phase, "status": "failed",
              "reference_lab_sha": LAB_SHA, "reference_detector_sha": DETECTOR_SHA,
              "test_partition_audio_accessed": False}
    try:
        manifest = inspect_manifest(args.dataset)
        with args.reference_report.open(encoding="utf-8") as stream:
            reference = json.load(stream)
        report_invariants(reference, "reference")
        result["manifest"] = manifest
        if args.phase == "compare":
            require(args.replay_report is not None, "missing replay-report")
            with args.replay_report.open(encoding="utf-8") as stream:
                replay = json.load(stream)
            result["comparison"] = compare(reference, replay)
        result["status"] = "passed"
    except (OSError, ValueError, TypeError, KeyError, IndexError, json.JSONDecodeError) as exc:
        # Keep private source paths and individual chirp identifiers out of Actions logs.
        result["error_type"] = type(exc).__name__
        result["error"] = str(exc)[:300] if isinstance(exc, ValueError) else "Malformed or missing audit input"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    print("SCIENTIFIC_BASELINE_RESULT: " + json.dumps(result, ensure_ascii=False,
                                                  separators=(",", ":")))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
