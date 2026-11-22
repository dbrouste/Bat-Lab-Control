"""P4.2c: V4 tracked-trajectory features on pinned calibration ONLY.

Positives = MANUALLY matched+tracked V4 references; unmatched positive seeds
are never marked negative. Negatives = V4 tracked proposals on explicitly
reviewed no_chirp WAVs, not independently adjudicated alarm-level false positives.
Measurements are predicted-track-only; references assign class, not features.
No parameter search, threshold selection, test membership inspection or P3 rerun.

Requires isolated pinned checkouts on PYTHONPATH: P2.4 lab SHA and original V4.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from scripts.p30_freeze_inventory import (
    MANIFEST_SHA, DETECTOR_SHA, P2_SHA, require, read_csv, read_json,
    safe_calibration_relpath, sha256,
)
from scripts.p4_readonly_audit import audit as audit_cohorts

LAB_SHA = "b26236c0d431c7c287e689c09ce95b6b2df83999"
P2_RUN = "44887277704"
FIELDS = (
    "track_duration_ms", "track_frequency_drop_khz", "track_max_step_khz",
    "track_gap_ratio", "track_points", "duration_over_blob_ratio",
    "candidate_blob_width_ms", "candidate_blob_span_khz", "candidate_peak_db",
    "candidate_slope_khz_per_ms", "normal_contrast_4khz_median_db",
    "normal_contrast_8khz_median_db", "normal_center_dominant_fraction",
    "normal_pm2_energy_fraction_median",
)


def validated_cohorts(positives: list[dict], negatives: list[dict], p2: dict):
    """Pure, fail-closed reference partition. Never infer negative from missing annotation."""
    require(len(positives) == 493 and len(negatives) == 203
            and p2.get("status") == "complete"
            and p2.get("dataset_manifest_sha256") == MANIFEST_SHA
            and p2.get("p2_experiment_sha") == P2_SHA
            and p2.get("p0_detector_sha") == DETECTOR_SHA
            and p2.get("manual_references") == 493
            and p2.get("positive_wavs") == 37
            and p2.get("reviewed_negative_wavs") == 203
            and p2.get("positive_annotations_exhaustive") is False
            and p2.get("baseline", {}).get("matched") == 401
            and p2.get("baseline", {}).get("negative_candidates") == 677
            and p2.get("baseline", {}).get("negative_tracked_proposals") == 524
            and p2.get("gate", {}).get("authorized_for_scientific_merge") is False,
            "pinned P2 baseline or partial-annotation safety drift")
    by_wav = defaultdict(dict)
    for item in positives:
        wav = safe_calibration_relpath(item["file"])
        chirp_id = str(item["chirp_id"])
        require(chirp_id and chirp_id not in by_wav[wav], "duplicate manual chirp")
        require(item.get("baseline_matched") in ("True", "False")
                and item.get("baseline_tracked") in ("True", "False")
                and (item["baseline_tracked"] != "True" or item["baseline_matched"] == "True"),
                "invalid P2 manual reference flags")
        by_wav[wav][chirp_id] = item
    neg = {}
    for item in negatives:
        wav = safe_calibration_relpath(item["wav"])
        require(wav not in neg and wav not in by_wav, "duplicate or ambiguous no_chirp WAV")
        require(item.get("baseline_tracked_proposals") is not None
                and item.get("baseline_candidates") is not None, "missing P2 negative counts")
        neg[wav] = item
    require(len(by_wav) == 37 and len(neg) == 203
            and sum(p["baseline_matched"] == "True" for f in by_wav.values() for p in f.values()) == 401
            and sum(int(x["baseline_candidates"]) for x in neg.values()) == 677
            and sum(int(x["baseline_tracked_proposals"]) for x in neg.values()) == 524,
            "P2 cohort counts differ from baseline")
    expected_tracked = p2.get("baseline", {}).get("tracked")
    require(type(expected_tracked) is int and 0 <= expected_tracked <= 401
            and sum(p["baseline_tracked"] == "True" for f in by_wav.values() for p in f.values())
            == expected_tracked, "P2 manual tracked count drift")
    return by_wav, neg, expected_tracked


def classify_with_manual(manual, assignments, pairs):
    """Classes only assigned by one-to-one matched human reference identity."""
    ids = [str(x[0]) for x in manual]
    require(len(ids) == len(set(ids)) and set(ids) == set(pairs),
            "manual reference identity or count changed")
    require(len(assignments) == len(set(assignments.values())),
            "one-to-one matching violated")
    for j, key in enumerate(ids):
        require((j in assignments) == (pairs[key]["baseline_matched"] == "True"),
                "baseline one-to-one association drift")
    return {candidate_id: ids[j] for j, candidate_id in assignments.items()}


def summarize_feature_rows(rows, expected_positive, expected_negatives):
    require(len(rows) == expected_positive + expected_negatives,
            "tracked feature rows do not conserve pinned totals")
    require(sum(r["cohort"] == "manual_matched_v4_tracked" for r in rows) == expected_positive
            and sum(r["cohort"] == "reviewed_no_chirp_v4_tracked_proposal" for r in rows)
            == expected_negatives, "invalid trajectory cohort allocation")
    numeric = set(FIELDS)
    require(all(r["cohort"] in (
        "manual_matched_v4_tracked", "reviewed_no_chirp_v4_tracked_proposal")
        and r["calibration_wav"].startswith("calibration/wav/")
        and all((r.get(k) is None or
                 (type(r[k]) in (int, float) and math.isfinite(float(r[k]))))
                for k in numeric)
        for r in rows), "non-finite or invalid extracted features")
    summary = {}
    for cohort in ("manual_matched_v4_tracked", "reviewed_no_chirp_v4_tracked_proposal"):
        subset = [r for r in rows if r["cohort"] == cohort]
        d = {}
        for key in FIELDS:
            values = sorted(float(r[key]) for r in subset if r.get(key) is not None)
            d[key] = ({
                "measured": len(values), "missing": len(subset) - len(values),
                "min": values[0],
                "median": (values[(len(values)-1)//2] + values[len(values)//2]) / 2,
                "max": values[-1],
            } if values else {"measured": 0, "missing": len(subset)})
        summary[cohort] = {"count": len(subset), "features": d}
    return summary


def should_log_progress(completed: int, total: int) -> bool:
    """Pure, bounded progress contract independent of unavailable manifest objects."""
    require(type(completed) is int and type(total) is int
            and 1 <= completed <= total, "invalid calibration progress index")
    return completed % 40 == 0 or completed == total


def discover_calibration_annotations(annotations_dir: Path, expected_names: set[str]):
    """Index only calibration annotation JSON, never enumerate test records.

    Record count diagnostics reveal *structure*, not private filenames or keys.
    Match expected P2 WAV basenames only, rejecting ambiguity.
    """
    annotations_dir = annotations_dir.resolve()
    require(annotations_dir.is_dir(), "missing calibration annotation folder")
    # P2 WAV references may retain session subfolders, whereas JSON files
    # index WAV records by the basename. Never fabricate a flattened P2 path.
    expected_by_basename = {}
    for original in expected_names:
        base = Path(original).name
        require(base and base not in expected_by_basename,
                "ambiguous basename across frozen P2 calibration WAVs")
        expected_by_basename[base] = original
    records = {}
    inspected_files = 0
    inspected_json = 0
    inspected_keys = 0
    suffixes = Counter()
    for entry in sorted(annotations_dir.rglob("*")):
        if not entry.is_file():
            continue
        inspected_files += 1
        suffixes[entry.suffix.lower()] += 1
        if entry.suffix.lower() != ".json":
            continue
        inspected_json += 1
        ann = entry.resolve()
        require(ann.is_relative_to(annotations_dir), "annotation escaped calibration tree")
        doc = read_json(ann)
        require(isinstance(doc.get("files"), dict),
                "invalid calibration annotation JSON")
        for wav_name, record in doc["files"].items():
            require(isinstance(wav_name, str), "invalid annotation WAV key")
            inspected_keys += 1
            normalized = wav_name.replace(chr(92), "/")
            basename = Path(normalized).name
            require(basename not in ("", ".", ".."), "invalid calibration JSON WAV key")
            if basename in expected_by_basename:
                original = expected_by_basename[basename]
                require(original not in records, "ambiguous P2 calibration annotation")
                records[original] = record
    missing = len(expected_names - set(records))
    if missing:
        print("P42C_CALIBRATION_INDEX_DIAGNOSTICS: " + json.dumps({
            "files": inspected_files, "json": inspected_json,
            "annotation_wav_keys": inspected_keys, "p2_matches": len(records),
            "expected": len(expected_names), "suffix_counts": dict(suffixes),
            "heldout_enumerated": False,
        }, separators=(",", ":")), flush=True)
    require(missing == 0,
            f"missing {missing} of {len(expected_names)} frozen P2 calibration annotations")
    return records


def compute(args):
    # Import AFTER source SHAs are verified by the workflow and local guards.
    import numpy as np
    import soundfile as sf
    from benchmark import reassignment_detector_seeds as bench
    from benchmark.snr_metrics import ReferenceSNR
    import bat_analysis.detection as detector
    from laboratory.runner import remove_excluded_references
    from experiments.p2_hybrid_trajectory import hybrid_candidates, identity, revision
    from experiments.p21_artifact_diagnostics import curve_features, track
    from experiments.p23_perpendicular_ridge import normal_profiles

    dataset = args.dataset.resolve()
    processing = args.processing.resolve()
    laboratory = args.lab.resolve()
    require(revision(processing) == DETECTOR_SHA and revision(laboratory) == LAB_SHA
            and Path(detector.__file__).resolve().is_relative_to(processing)
            and Path(bench.__file__).resolve().is_relative_to(processing)
            and Path(curve_features.__code__.co_filename).resolve().is_relative_to(laboratory),
            "unpinned scientific dependencies")
    require(sha256(dataset / "manifest.csv") == MANIFEST_SHA,
            "frozen manifest digest changed")
    p2 = read_json(args.p2 / "report.json")
    positives = read_csv(args.p2 / "positive_trajectory_pairs.csv")
    negatives = read_csv(args.p2 / "negative_tracked_proposals.csv")
    by_wav, neg, expected_positive = validated_cohorts(positives, negatives, p2)
    # IMPORTANT: Hash the frozen manifest as opaque bytes only. Never parse
    # split membership or test records. Resolve the 240 existing P2 calibration
    # members exclusively against the calibration/annotations directory.
    expected_names = set(by_wav) | set(neg)
    annotations = discover_calibration_annotations(
        dataset / "calibration" / "annotations", expected_names)
    rows = []
    errors = Counter()
    for file_idx, name in enumerate(sorted(expected_names), 1):
        wav = (dataset / name).resolve()
        require(wav.is_relative_to(dataset / "calibration" / "wav")
                and wav.is_file(), "unsafe/missing P2 calibration WAV")
        selected = remove_excluded_references({name: annotations[name]})[0][name]
        manual = bench._manual_annotations(selected)
        is_negative = name in neg
        require((selected.get("review_status") == "no_chirp" and not manual)
                if is_negative else
                (selected.get("review_status") != "no_chirp" and len(manual) > 0),
                "partial annotation or explicit negative label conflict")
        y, sr = sf.read(wav, always_2d=False)
        if y.ndim == 2:
            y = np.mean(y, axis=1)
        baseline, _, _ = hybrid_candidates(y, int(sr), detector)
        if is_negative:
            require(len(baseline) == int(neg[name]["baseline_candidates"]),
                    "baseline negative candidate count drift")
            mapped = {}
        else:
            associations = bench.match_candidates(
                baseline, manual, geometry_mode="square_normals_v1")
            mapped = classify_with_manual(
                manual, {j: i for i, j in associations}, by_wav[name])
        ref = None
        negative_tracks = 0
        for idx, candidate in enumerate(baseline):
            if not is_negative:
                if idx not in mapped:
                    continue  # Unannotated positive-WAV candidates are NOT negatives.
                chirp_id = mapped[idx]
                if by_wav[name][chirp_id]["baseline_tracked"] != "True":
                    continue
            else:
                chirp_id = ""
            curve = track(y, int(sr), candidate, bench, {
                "n_fft": None, "hop": None, "search_margin_ms": None,
                "trim_echo_rebound": True,
            })
            if curve is None:
                require(is_negative, "previously tracked annotated V4 chirp disappeared")
                continue
            geom = curve_features(curve, candidate)
            require(geom is not None, "non-null track has no geometry")
            if is_negative:
                negative_tracks += 1
            if ref is None:
                ref = ReferenceSNR.from_audio(y, int(sr))
            try:
                spectral = normal_profiles(curve, ref)
            except ValueError as exc:
                # Explicit diagnostic missingness, not an invented zero or silently filtered track.
                errors[type(exc).__name__] += 1
                spectral = {}
            rows.append({
                "cohort": ("reviewed_no_chirp_v4_tracked_proposal" if is_negative
                           else "manual_matched_v4_tracked"),
                "calibration_wav": name,
                "session": "",  # session lookup intentionally unavailable without manifest parsing
                "chirp_id": chirp_id,
                "candidate_index": idx,
                **geom, **{k: spectral.get(k) for k in FIELDS if k.startswith("normal_")},
                "normal_profile_available": bool(spectral),
            })
        if is_negative:
            require(negative_tracks == int(neg[name]["baseline_tracked_proposals"]),
                    "pinned V4 negative tracked proposal count drift")
        if should_log_progress(file_idx, len(expected_names)):
            print(f"P42C_PROGRESS: {file_idx}/{len(expected_names)} calibration WAVs", flush=True)
    summary = summarize_feature_rows(rows, expected_positive, 524)
    return {
        "schema_version": 1, "status": "p42c_calibration_features_descriptive_only",
        "lab_sha": LAB_SHA, "detector_sha": DETECTOR_SHA,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "calibration_positive_wavs": 37, "calibration_negative_wavs": 203,
        "manual_references": 493, "matched_v4_refs": 401,
        "tracked_v4_manual_references": expected_positive,
        "negative_v4_tracked_proposals": 524,
        "negative_wavs_with_v4_tracks": 102,
        "normal_profile_missing_reasons": dict(errors),
        "feature_distributions": summary,
        "explanatory_only": True,
        "threshold_selected": False, "production_detector_changed": False,
        "p3_independent_test_reopened": False,
        "scientific_merge_authorized": False,
        "limitation": (
            "Negative proposed tracks on explicitly reviewed no_chirp WAVs are not "
            "fully adjudicated application-level alarms. Positive WAVs are incompletely "
            "annotated; unmatched seeds are unscored. Calibration cannot establish "
            "generalization and no suppressor has been evaluated."
        ),
    }, rows


def main():
    ap = argparse.ArgumentParser()
    for arg in ("dataset", "lab", "processing", "p2", "output"):
        ap.add_argument("--" + arg, type=Path, required=True)
    args = ap.parse_args()
    output = args.output.resolve()
    roots = (args.dataset.resolve(), args.lab.resolve(), args.processing.resolve(),
             args.p2.resolve())
    require(not output.exists() and all(
        output != r and not output.is_relative_to(r) for r in roots),
        "new diagnostic output cannot overwrite source or code")
    # P3 frozen test output is never an accepted input here.
    require(args.p2.resolve().name == "p2-" + P2_RUN
            and args.dataset.resolve().name == "dataset-v1",
            "only frozen original P2 calibration may be read")
    report, rows = compute(args)
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8")
    with (output / "paired_v4_features.csv").open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("P42C_FEATURES: " + json.dumps({
        "status": report["status"],
        "tracked_manual": report["tracked_v4_manual_references"],
        "negative_proposals": report["negative_v4_tracked_proposals"],
        "scientific_merge_authorized": False
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
