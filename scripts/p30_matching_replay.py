"""P3.0c: verify pinned scientific matching and fixed gates without held-out access.

Only P3.0b calibration report fingerprints and synthetic candidates are read.
No WAV/JSON is opened, no test membership enumerated, no detector promoted.
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import subprocess
from pathlib import Path

from scripts.p30_freeze_inventory import (
    DETECTOR_SHA, P24_SHA, PRIMARY, SECONDARY, build_inventory, require,
)


def pinned_revision(path: Path, expected: str) -> None:
    sha = subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", "HEAD"], text=True
    ).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(path), "status", "--porcelain"], text=True
    ).strip()
    require(sha == expected and not dirty, "scientific source SHA or worktree drift")


def validate_prior(prior: dict, current: dict) -> None:
    require(prior.get("schema_version") == 1 and
            prior.get("status") == "calibration_inventory_verified_not_frozen" and
            prior.get("p31_independent_test_authorized") is False and
            prior.get("heldout_wav_json_opened") is False and
            prior.get("scientific_merge_authorized") is False,
            "P3.0b inventory is incomplete or does not maintain the test lock")
    for name in ("artifact_sha256", "dependency_inventory_sha256",
                 "dataset_manifest_sha256", "source_shas",
                 "calibration_expected", "calibration_verified",
                 "candidate_order", "candidate_rule"):
        require(prior.get(name) == current.get(name),
                "calibration provenance changed since P3.0b: " + name)
    require(current["source_shas"]["p24_fixed_gate_implementation"] == P24_SHA and
            current["source_shas"]["reference_detector"] == DETECTOR_SHA,
            "incorrect candidate or detector source pin")


def verify_matching_and_gates(bench, gate_module) -> dict:
    """Exercise pinned matcher with synthetic records; no recorded sounds."""
    import numpy as np
    from scipy.interpolate import PchipInterpolator

    signature = inspect.signature(bench.match_candidates)
    parameters = signature.parameters
    require(parameters["time_slack_ms"].default == 1.5 and
            parameters["max_seed_error_khz"].default == 18.0 and
            parameters["geometry_mode"].default == "vertical_legacy",
            "pinned matcher defaults drift")
    # Production P2/P2.4 always explicitly override legacy geometry mode.
    def reference(chirp_id, freq_khz):
        t = np.array([0.010, 0.020], dtype=float)
        f = np.array([freq_khz * 1000.0] * 2)
        return (chirp_id, t, f, PchipInterpolator(t, f, extrapolate=False))

    def candidate(freq_khz, peak=0.015):
        return {"time_mid": peak, "peak_freq_hz": freq_khz * 1000.0}

    manual = [reference("a", 60.0), reference("b", 120.0)]
    matched = bench.match_candidates(
        [candidate(60.0), candidate(120.0)], manual,
        geometry_mode="square_normals_v1",
    )
    require(set(matched) == {(0, 0), (1, 1)} and len(matched) == 2,
            "one-to-one matching or square-normal geometry changed")
    dupe = bench.match_candidates(
        [candidate(60.0), candidate(60.0)], manual[:1],
        geometry_mode="square_normals_v1",
    )
    require(len(dupe) == 1 and dupe[0][1] == 0,
            "duplicate candidates may not match one manual reference twice")
    require(not bench.match_candidates(
        [candidate(180.0)], manual[:1], geometry_mode="square_normals_v1",
    ), "18 kHz-equivalent frequency distance bound changed")
    require(not bench.match_candidates(
        [candidate(60.0, 0.006)], manual[:1],
        geometry_mode="square_normals_v1",
    ), "1.5 ms time slack bound changed")

    def info(sweep, contrast, *, tracked=True):
        return {
            "tracked": tracked,
            "track_sweep_khz": sweep if tracked else None,
            "normal": (
                {"normal_contrast_8khz_median_db": contrast}
                if tracked and sweep >= 8 else None
            ),
        }

    passes = gate_module.passes
    require(passes(PRIMARY, info(8.0, 6.0)) is True and
            passes(PRIMARY, info(8.0, 5.999)) is False and
            passes(PRIMARY, info(7.999, 6.0)) is False and
            passes(PRIMARY, info(8.0, 6.0, tracked=False)) is False,
            "primary 8 kHz + normal 6 dB gate thresholds drift")
    require(passes(SECONDARY, info(8.0, 0.0)) is True and
            passes(SECONDARY, info(7.999, 20.0)) is False,
            "secondary 8 kHz sweep gate drift")
    return {
        "geometry_mode": "square_normals_v1",
        "time_slack_ms": 1.5,
        "max_seed_error_khz_eq": 18.0,
        "assignment": "scipy.optimize.linear_sum_assignment, one-to-one",
        "duplicate_seed_matches": len(dupe),
        "primary_gate": PRIMARY,
        "secondary_gate": SECONDARY,
        "p31_evaluator_frozen": False,
        "independent_test_access_authorized": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--protocol", required=True, type=Path)
    parser.add_argument("--prior-inventory", required=True, type=Path)
    parser.add_argument("--laboratory-source", required=True, type=Path)
    parser.add_argument("--detector-source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    data = args.data_root.resolve()
    output = args.output.resolve()
    prior_path = args.prior_inventory.resolve()
    frozen_inputs = [
        data / "dataset-v1",
        data / "lab-scientific-experiments" / "p2-44887277704",
        data / "lab-scientific-experiments" / "p24-44945316237",
        data / "lab-scientific-experiments" / "p25-44945648853",
        prior_path.parent,
        args.laboratory_source.resolve(),
        args.detector_source.resolve(),
    ]
    require(not output.exists() and output != data and
            all(not output.is_relative_to(p) for p in frozen_inputs),
            "P3.0c output must be new and disjoint from frozen inputs")
    require(prior_path.name == "inventory.json" and
            prior_path.parent.name == "p30-inventory-44964032037" and
            prior_path.is_file(), "expected immutable P3.0b inventory missing")
    pinned_revision(args.laboratory_source.resolve(), P24_SHA)
    pinned_revision(args.detector_source.resolve(), DETECTOR_SHA)
    previous = json.loads(prior_path.read_text(encoding="utf-8"))
    current = build_inventory(data, args.protocol)
    validate_prior(previous, current)

    import benchmark.reassignment_detector_seeds as matcher
    from experiments import p24_full_calibration_gates as gate
    require(Path(matcher.__file__).resolve().is_relative_to(args.detector_source.resolve()),
            "matcher loaded from unpinned detector checkout")
    require(Path(gate.__file__).resolve().is_relative_to(args.laboratory_source.resolve()),
            "gate loaded from unpinned experiment checkout")
    settings = verify_matching_and_gates(matcher, gate)
    report = {
        "schema_version": 1,
        "status": "matching_replay_verified_not_frozen",
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "dataset_manifest_sha256": current["dataset_manifest_sha256"],
        "p30b_inventory_sha256": hashlib.sha256(prior_path.read_bytes()).hexdigest(),
        "matching_source_sha256": hashlib.sha256(Path(matcher.__file__).read_bytes()).hexdigest(),
        "gates_source_sha256": hashlib.sha256(Path(gate.__file__).read_bytes()).hexdigest(),
        "source_shas": current["source_shas"],
        "replay_contract": settings,
        "outstanding_before_p31": [
            "implement/pin/test full independent evaluator on calibration only",
            "freeze exact endpoint and one-shot execution protocol before test access",
            "verify availability of independent sessions and explicitly reviewed negative WAVs",
        ],
    }
    output.mkdir(parents=True, exist_ok=False)
    with (output / "matching_report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    print("P30_MATCHING_REPLAY: " + json.dumps(report, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
