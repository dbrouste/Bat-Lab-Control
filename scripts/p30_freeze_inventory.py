"""P3.0b: inventory verified calibration evidence WITHOUT opening held-out WAV/JSON.

This tool is deliberately NOT a P3.1 evaluator and never authorizes one.
Only existing P2/P2.4/P2.5 calibration reports and the manifest's raw digest
are inspected. It does not enumerate the independent test split.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sys


MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"
P2_SHA = "0f15f11973b5e9c17444a8805a37152a0cfce197"
P24_SHA = "b26236c0d431c7c287e689c09ce95b6b2df83999"
P25_SHA = "73620647a45be031dc5e314f60ccbb0def3a68d4"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
PRIMARY = "sweep8_and_normal_contrast8_ge6"
SECONDARY = "sweep_ge_8khz"
CALIBRATION_COUNTS = {
    "manual_references": 493,
    "annotated_positive_wavs": 37,
    "reviewed_negative_wavs": 203,
    "baseline_matched_refs": 401,
    "baseline_negative_proposals": 524,
    "primary_matched_refs": 421,
    "primary_negative_proposals": 524,
    "secondary_matched_refs": 423,
    "secondary_negative_proposals": 528,
}


def require(value, explanation):
    if not value:
        raise ValueError(explanation)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        cols = reader.fieldnames or []
        require(cols and len(cols) == len(set(cols)), "invalid calibration CSV columns")
        rows = list(reader)
    require(all(None not in row and all(v is not None for v in row.values()) for row in rows),
            "malformed calibration CSV")
    return rows


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def safe_calibration_relpath(value):
    require(isinstance(value, str) and value.startswith("calibration/wav/") and
            "\\" not in value and ":" not in value and
            all(part not in ("", ".", "..") for part in value.split("/")),
            "unsafe or out-of-calibration WAV reference")
    return value


def validate_calibration(p2, p24, p25, positives, negatives, effects):
    """Pure validation; no filesystem access; enforced before inventory export."""
    for name, report in (("P2", p2), ("P2.4", p24), ("P2.5", p25)):
        require(report.get("dataset_manifest_sha256") == MANIFEST_SHA,
                name + " does not match frozen dataset manifest")
        require(report.get("p0_detector_sha") == DETECTOR_SHA and
                report.get("p2_experiment_sha") == P2_SHA,
                name + " scientific code provenance drift")
        require(report.get("manual_references") == 493 and
                report.get("reviewed_negative_wavs") == 203,
                name + " calibration cohort changed")
    require(p24.get("status") == p25.get("status") == "complete",
            "incomplete calibration reports")
    for name, report in (("P2.4", p24), ("P2.5", p25)):
        require(report.get("heldout_test_wav_json_opened") is False and
                report.get("scientific_merge_authorized") is False and
                report.get("independent_validation_done") is False,
                name + " safety boundary violated")
    require(p24.get("previously_matched_refs") == 401 and
            p24.get("p2_matched_refs") == 423 and
            p24.get("annotated_positive_wavs") == 37,
            "P2.4 baseline references drift")
    gates = p24.get("fixed_gate_full_calibration_results", {})
    for gate, matched, negative in (
        (PRIMARY, 421, 524), (SECONDARY, 423, 528),
    ):
        info = gates.get(gate) or {}
        require(info.get("matched_manual_refs_after_gate_conservative") == matched and
                info.get("negative_tracked_proposals") == negative and
                info.get("preserves_existing_v4_seeds_by_construction") is True,
                "P2.4 candidate gate score drift: " + gate)
    require(p25.get("grouping_mode") == "manifest_session" and
            p25.get("recording_group_count") == 5 and
            p25.get("dataset_manifest_sha256") == MANIFEST_SHA,
            "P2.5 grouped audit drift")
    bootstrap = p25.get("grouped_bootstrap", {})
    require(bootstrap.get("seed") == 42 and
            bootstrap.get("iterations") == 2000,
            "P2.5 grouped bootstrap settings drift")
    require(len(positives) == 493 and len(negatives) == 203,
            "wrong calibration reference CSV sizes")
    keys = [(safe_calibration_relpath(r["file"]), r["chirp_id"]) for r in positives]
    negative_names = [safe_calibration_relpath(r["wav"]) for r in negatives]
    require(len(keys) == len(set(keys)) and len(set(k[0] for k in keys)) == 37,
            "duplicate or missing manual chirp references")
    require(len(negative_names) == len(set(negative_names)) and
            set(negative_names).isdisjoint(k[0] for k in keys),
            "negative WAVs overlap partially annotated positives")
    require(sum(int(r["baseline_tracked_proposals"]) for r in negatives) == 524,
            "baseline negative proposal count drift")
    require(all(float(r["duration_seconds"]) > 0 for r in negatives),
            "invalid negative recording duration")
    require(len(effects) >= 35 and
            sum(r.get("cohort") == "reviewed_no_chirp_added_proposal" for r in effects) == 13,
            "P2.4 reviewed extras incomplete")
    for r in effects:
        safe_calibration_relpath(r["wav"])
    return {
        "manual_references": 493,
        "annotated_positive_wavs": 37,
        "reviewed_negative_wavs": 203,
        "negative_duration_seconds": sum(float(r["duration_seconds"]) for r in negatives),
        "group_count": 5,
    }


def build_inventory(root, protocol_path):
    root = Path(root).resolve()
    p2_dir = root / "lab-scientific-experiments" / "p2-44887277704"
    p24_dir = root / "lab-scientific-experiments" / "p24-44945316237"
    p25_dir = root / "lab-scientific-experiments" / "p25-44945648853"
    files = {
        "dataset_manifest_raw_sha_only": root / "dataset-v1" / "manifest.csv",
        "p2_report": p2_dir / "report.json",
        "p2_positive_references": p2_dir / "positive_trajectory_pairs.csv",
        "p2_reviewed_negative_wavs": p2_dir / "negative_tracked_proposals.csv",
        "p24_report": p24_dir / "report.json",
        "p24_candidate_effects": p24_dir / "candidate_gate_effects.csv",
        "p25_report": p25_dir / "report.json",
        "p3_protocol": Path(protocol_path).resolve(),
        "p30_inventory_script": Path(__file__).resolve(),
    }
    require(all(p.is_file() for p in files.values()), "missing required calibration evidence")
    # Only HASH raw manifest bytes: never parse/list held-out identities or files.
    require(sha256(files["dataset_manifest_raw_sha_only"]) == MANIFEST_SHA,
            "dataset manifest changed; test remains locked")
    counts = validate_calibration(
        read_json(files["p2_report"]), read_json(files["p24_report"]),
        read_json(files["p25_report"]),
        read_csv(files["p2_positive_references"]),
        read_csv(files["p2_reviewed_negative_wavs"]),
        read_csv(files["p24_candidate_effects"]),
    )
    packages = sorted(
        (d.metadata.get("Name", "").lower(), d.version)
        for d in importlib.metadata.distributions()
    )
    environment_hash = hashlib.sha256(
        json.dumps(packages, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": 1,
        "status": "calibration_inventory_verified_not_frozen",
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "source_shas": {
            "reference_detector": DETECTOR_SHA,
            "p2_experiment": P2_SHA,
            "p24_fixed_gate_implementation": P24_SHA,
            "p25_session_robustness": P25_SHA,
        },
        "candidate_order": ["v4_reference", PRIMARY, SECONDARY],
        "candidate_rule": {
            "v4_reference": "original seeds unchanged",
            PRIMARY: "tracked additional seeds, sweep >=8 kHz and median normal contrast +/-8 kHz >=6 dB",
            SECONDARY: "tracked additional seeds, sweep >=8 kHz",
        },
        "calibration_expected": CALIBRATION_COUNTS,
        "calibration_verified": counts,
        "artifact_sha256": {k: sha256(path) for k, path in files.items()},
        "python_version": platform.python_version(),
        "dependency_inventory_sha256": environment_hash,
        "outstanding_before_p31": [
            "pin independent scoring implementation and exact matching/tolerance",
            "replay calibration-only reproducibility against preregistered endpoints",
            "verify one-shot heldout access gate and immutable output destination",
            "review and freeze primary decision rule before independent evaluation",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    data = args.data_root.resolve()
    forbidden = (
        data / "dataset-v1",
        data / "lab-scientific-experiments" / "p2-44887277704",
        data / "lab-scientific-experiments" / "p24-44945316237",
        data / "lab-scientific-experiments" / "p25-44945648853",
    )
    require(not output.exists() and output != data and
            all(not output.is_relative_to(path) for path in forbidden),
            "output must be new and disjoint from scientific inputs")
    inventory = build_inventory(data, args.protocol)
    output.mkdir(parents=True, exist_ok=False)
    target = output / "inventory.json"
    with target.open("x", encoding="utf-8") as stream:
        json.dump(inventory, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print("P30_INVENTORY: " + json.dumps({
        "status": inventory["status"],
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "manifest_sha256": MANIFEST_SHA,
        "artifact_sha256": inventory["artifact_sha256"],
        "dependency_inventory_sha256": inventory["dependency_inventory_sha256"],
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
