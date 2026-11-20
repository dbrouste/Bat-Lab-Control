"""Replay detector candidates only around missed CALIBRATION references.

Reuses the pinned detector's original candidate generator and matcher, not a
proxy. Produces a local original-source review queue; logs counts only.
No held-out test WAV/JSON is opened and no input files are changed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import sys


LAB_SHA = "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
PROCESSING_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def snr_group(snr):
    if snr is None:
        return "unknown"
    if float(snr) <= 15:
        return "low_le15"
    if float(snr) < 35:
        return "medium_15to35"
    return "high_ge35"


def safe_calibration(dataset, relative, prefix):
    name = str(relative or "").replace("\\", "/")
    if not name.startswith(prefix) or ".." in Path(name).parts or ":" in name:
        raise ValueError("A referenced dataset file is not in the calibration partition")
    path = (dataset / name).resolve()
    if not path.is_relative_to(dataset.resolve()) or not path.is_file():
        raise ValueError("Calibration file path invalid or missing")
    return path


def output_csv(path, rows, keys):
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--report", required=True, type=Path)
    cli.add_argument("--dataset", required=True, type=Path)
    cli.add_argument("--lab", required=True, type=Path)
    cli.add_argument("--processing", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--sensitivity", action="store_true", help="Test candidate matching thresholds only")
    cli.add_argument("--stage-audit", action="store_true", help="Attribute high SNR misses to detector V4 stages")
    args = cli.parse_args()

    dataset = args.dataset.resolve()
    with args.report.open(encoding="utf-8-sig") as fh:
        report = json.load(fh)
    meta = report["metadata"]
    frozen = meta.get("frozen_dataset") or {}
    if (meta.get("status") != "complete"
            or frozen.get("partition") != "calibration"
            or frozen.get("hashes_verified") is not True
            or frozen.get("manifest_sha256") != MANIFEST_SHA
            or meta.get("laboratory_git", {}).get("git_commit") != LAB_SHA
            or meta.get("algorithm_git", {}).get("git_commit") != PROCESSING_SHA
            or report["totals"].get("files_missing") != 0):
        raise ValueError("Benchmark provenance or completeness does not match the pinned calibration")
    if Path(frozen["dataset"]).resolve() != dataset:
        raise ValueError("Dataset argument differs from benchmark provenance")
    if args.output.resolve().is_relative_to(dataset):
        raise ValueError("Refusing to write any output inside the dataset")
    if args.output.exists():
        raise ValueError("Output folder already exists; refusing to overwrite")

    # Require the exact isolated snapshots instead of whatever version is
    # installed in the runner's editable local Python environment.
    sys.path.insert(0, str(args.lab.resolve()))
    sys.path.insert(0, str(args.processing.resolve()))
    import numpy as np
    import soundfile as sf
    from benchmark.reassignment_detector_seeds import _manual_annotations, match_candidates
    from bat_analysis.detection import detect_candidates_snr_blobs
    if args.stage_audit:
        from bat_analysis.detection import _extract_candidates, _time_freq_nms
    from chirp_geometry import point_distance_to_manual_curve
    from laboratory.dataset import stable_hash
    from laboratory.runner import remove_excluded_references

    if sys.modules["chirp_geometry"].__file__ and not Path(
        sys.modules["chirp_geometry"].__file__
    ).resolve().is_relative_to(args.lab.resolve()):
        raise ValueError("Unexpected chirp geometry import source")
    if not Path(sys.modules["benchmark.reassignment_detector_seeds"].__file__
               ).resolve().is_relative_to(args.processing.resolve()):
        raise ValueError("Unexpected detector benchmark import source")

    missed = defaultdict(list)
    source_rows = {r["file"]: r for r in report["per_file"]}
    for d in report["details"]:
        if not d.get("detector_matched"):
            missed[d["file"]].append(d)
    expected_missed = report["totals"]["annotated"] - report["totals"]["matched"]
    if expected_missed != sum(map(len, missed.values())):
        raise ValueError("Missed count inconsistent with benchmark totals")

    # Load manifest metadata, but open only positive CALIBRATION JSON/WAVs
    # explicitly present among the missed references. No test audio is opened.
    manifest = dataset / "manifest.csv"
    if sha256_file(manifest) != MANIFEST_SHA:
        raise ValueError("Frozen dataset manifest was modified")
    selected = {}
    with manifest.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("partition") == "calibration" and row.get("dataset_wav") in missed:
                selected[row["dataset_wav"]] = row
    if set(selected) != set(missed):
        raise ValueError("Missed positive WAV not found in calibration manifest")
    json_cache = {}
    cases = []
    counts = Counter()
    matched_replay = 0
    candidate_count_replay = 0
    sensitivity = defaultdict(Counter)
    stage_counts = Counter()
    stage_rows = []
    for name in sorted(missed):
        row = selected[name]
        wav = safe_calibration(dataset, name, "calibration/wav/")
        annotation_path = safe_calibration(dataset, row["dataset_json"],
                                           "calibration/annotations/")
        if sha256_file(wav).lower() != str(row["wav_sha256"]).lower():
            raise ValueError("WAV hash changed since dataset freeze")
        if annotation_path not in json_cache:
            if sha256_file(annotation_path).lower() != str(row["json_sha256"]).lower():
                raise ValueError("Annotation JSON hash changed since freeze")
            with annotation_path.open(encoding="utf-8-sig") as fh:
                json_cache[annotation_path] = json.load(fh)
        original_record = json_cache[annotation_path]["files"][wav.name]
        record = remove_excluded_references({name: original_record})[0][name]
        if stable_hash(record) != meta["input_fingerprints"][name]["annotation_sha256"]:
            raise ValueError("Reference annotation changed since benchmark")

        manual = _manual_annotations(record)
        all_details = [d for d in report["details"] if d["file"] == name]
        if len(manual) != len(all_details):
            raise ValueError("Manual reference membership changed")
        expected_ids = [str(d.get("chirp_id")) for d in all_details]
        ids = [str(x[0]) for x in manual]
        if ids != expected_ids or len(set(ids)) != len(ids):
            raise ValueError("Manual IDs or reference ordering changed")

        y, sr = sf.read(wav, always_2d=False)
        if y.ndim == 2:
            y = np.mean(y, axis=1)
        kwargs = {}
        min_width = meta["options"].get("v4_general_min_width_ms")
        if min_width is not None:
            kwargs["v4_general_min_width_ms"] = min_width
        candidates = detect_candidates_snr_blobs(
            np.asarray(y), int(sr), slope_filter_mode="adaptive_v4", **kwargs)
        matches = match_candidates(candidates, manual, geometry_mode="square_normals_v1")
        previous = source_rows[name]
        if (len(candidates) != int(previous["candidates"])
                or len(matches) != int(previous["matched"])):
            raise ValueError("Detector replay disagrees with original benchmark counts")
        mapping = {j: i for i, j in matches}
        for j, original in enumerate(all_details):
            if bool(original["detector_matched"]) != (j in mapping):
                raise ValueError("Candidate association changed on exact replay")
            if j in mapping and int(original["candidate_index"]) != mapping[j]:
                raise ValueError("Candidate IDs changed on exact replay")
        claimed = {i: j for i, j in matches}
        matched_replay += len(matches)
        candidate_count_replay += len(candidates)
        if args.stage_audit and any(
            snr_group(d.get("snr_max_db")) == "high_ge35"
            for d in missed[name]
        ):
            defaults = dict(percentile_q=96.0, fmin=20000, fmax=150000,
                            n_fft=512, hop=128)
            general_raw = _extract_candidates(
                y, int(sr), snr_threshold_db=10.0, **defaults)
            low_raw = _extract_candidates(
                y, int(sr), snr_threshold_db=9.0, **defaults)
            gen_core = [
                {**z, "detector_branch": "general"} for z in general_raw
                if int(z["size"]) > 10 and float(z["height_hz"]) > 5000
                and float(z["slope_hz_per_ms"]) <= -500
            ]
            general_min_width = meta["options"].get("v4_general_min_width_ms")
            if general_min_width is None:
                general_min_width = 1.33
            gen_v4 = [z for z in gen_core
                      if float(z["width_ms"]) >= float(general_min_width)]
            low_v4 = [
                {**z, "detector_branch": "lowfreq"} for z in low_raw
                if float(z["f_high"]) <= 45000
                and int(z["size"]) > 10
                and float(z["height_hz"]) >= 2000
                and float(z["width_ms"]) >= 3.0
                and -1500 <= float(z["slope_hz_per_ms"]) < 0
            ]
            pre_nms = gen_v4 + low_v4
            post_nms = _time_freq_nms(pre_nms, 20.0, 25000.0)
            def peak_key(p):
                return (round(float(p["time_mid"]), 9),
                        round(float(p["peak_freq_hz"]), 3),
                        str(p["detector_branch"]))
            if [peak_key(z) for z in post_nms] != [
                peak_key(z) for z in candidates
            ]:
                raise ValueError("Reconstructed V4 stages differ from frozen detector")

        if args.sensitivity:
            for slack in (1.5, 3.0):
                for radius in (18.0, 22.0, 30.0):
                    label = f"slack_{slack:g}_radius_{radius:g}"
                    alternative = match_candidates(
                        candidates, manual, geometry_mode="square_normals_v1",
                        time_slack_ms=slack, max_seed_error_khz=radius)
                    alternative_mapping = {ref: peak for peak, ref in alternative}
                    if slack == 1.5 and radius == 18.0 and alternative_mapping != mapping:
                        raise ValueError("Explicit default candidate matcher does not reproduce baseline")
                    result = sensitivity[label]
                    result["total_matched"] += len(alternative)
                    result["newly_matched"] += len(set(alternative_mapping) - set(mapping))
                    result["previously_matched_now_missing"] += len(set(mapping) - set(alternative_mapping))
                    result["existing_candidate_switched"] += sum(
                        alternative_mapping[ref] != mapping[ref]
                        for ref in mapping.keys() & alternative_mapping.keys())
                    for ref in alternative_mapping.keys() - mapping.keys():
                        result["new_" + snr_group(all_details[ref].get("snr_max_db"))] += 1

        for j, (chirp_id, t, f, _curve) in enumerate(manual):
            if j in mapping:
                continue
            t0, t1 = float(t[0]), float(t[-1])
            duration_ms = (t1 - t0) * 1000.0
            temporal = []
            center_ok = []
            geometric = []
            for i, c in enumerate(candidates):
                peak_time = float(c["time_mid"])
                peak_freq = float(c["peak_freq_hz"])
                if not (t0 - 0.0015 <= peak_time <= t1 + 0.0015):
                    continue
                temporal.append(i)
                center_ms = abs(peak_time - 0.5 * (t0 + t1)) * 1000
                if center_ms > max(3.0, 1.5 * duration_ms):
                    continue
                distance = float(point_distance_to_manual_curve(
                    t * 1000, f / 1000, peak_time * 1000, peak_freq / 1000))
                center_ok.append((i, distance, center_ms))
                if distance <= 18.0:
                    geometric.append((i, distance, center_ms))
            if not temporal:
                reason = "no_peak_in_annotated_time_window"
            elif not center_ok:
                reason = "center_time_gate"
            elif not geometric:
                reason = "geometric_distance_gt_18_khz_eq"
            else:
                reason = "eligible_peak_not_associated"
            group = snr_group(all_details[j].get("snr_max_db"))
            counts[(group, reason)] += 1
            if args.stage_audit and group == "high_ge35":
                def eligible(p):
                    peak_time = float(p["time_mid"])
                    if not (t0 - 0.0015 <= peak_time <= t1 + 0.0015):
                        return False
                    if abs(peak_time - (t0 + t1) * 0.5) * 1000 > max(
                        3.0, 1.5 * duration_ms
                    ):
                        return False
                    return point_distance_to_manual_curve(
                        t * 1000, f / 1000,
                        peak_time * 1000, float(p["peak_freq_hz"]) / 1000,
                    ) <= 18.0

                def timed(p):
                    return t0 - 0.0015 <= float(p["time_mid"]) <= t1 + 0.0015

                n_g_raw = sum(map(eligible, general_raw))
                n_l_raw = sum(map(eligible, low_raw))
                n_g_core = sum(map(eligible, gen_core))
                n_g_v4 = sum(map(eligible, gen_v4))
                n_l_v4 = sum(map(eligible, low_v4))
                n_pre = sum(map(eligible, pre_nms))
                n_post = sum(map(eligible, post_nms))
                if n_post:
                    raise ValueError("Missed high SNR still has an eligible final peak")
                if n_pre:
                    stage = "suppressed_by_nms"
                elif n_g_core and not n_g_v4:
                    stage = "excluded_by_general_width"
                elif n_g_raw or n_l_raw:
                    stage = "rejected_by_blob_branch_filters"
                else:
                    stage = "no_eligible_raw_blob_peak"
                stage_counts[stage] += 1
                stage_rows.append({
                    "dataset_wav": name,
                    "original_wav": row.get("source_wav", ""),
                    "original_json": row.get("source_json", ""),
                    "chirp_id": str(chirp_id),
                    "snr_db": all_details[j].get("snr_max_db"),
                    "baseline_reason": reason,
                    "stage": stage,
                    "general_raw_near_time": sum(map(timed, general_raw)),
                    "low_raw_near_time": sum(map(timed, low_raw)),
                    "general_eligible_raw": n_g_raw,
                    "low_eligible_raw": n_l_raw,
                    "general_eligible_core": n_g_core,
                    "general_eligible_after_width": n_g_v4,
                    "low_eligible_after_filters": n_l_v4,
                    "eligible_before_nms": n_pre,
                    "eligible_after_nms": n_post,
                    "review_decision": "pending",
                })
            cases.append({
                "dataset_wav": name,
                "original_wav": row.get("source_wav", ""),
                "original_json": row.get("source_json", ""),
                "chirp_id": str(chirp_id),
                "snr_max_db": all_details[j].get("snr_max_db"),
                "snr_group": group,
                "reason": reason,
                "wav_candidate_count": len(candidates),
                "peaks_in_time_window": len(temporal),
                "peaks_after_center_gate": len(center_ok),
                "peaks_within_18_khz_eq": len(geometric),
                "eligible_used_by_other_manual": sum(i in claimed for i, _, _ in geometric),
                "nearest_time_eligible_distance_khz_eq": (
                    round(min(d for _, d, _ in center_ok), 4) if center_ok else ""),
                "review_decision": "pending",
            })
    priority = {"high_ge35": 0, "medium_15to35": 1, "low_le15": 2, "unknown": 3}
    cases.sort(key=lambda a: (
        priority[a["snr_group"]],
        0 if a["reason"] == "eligible_peak_not_associated" else 1,
        -(float(a["snr_max_db"]) if a["snr_max_db"] is not None else -1),
        a["dataset_wav"], a["chirp_id"],
    ))
    for i, case in enumerate(cases, 1):
        case["review_order"] = i

    summary = {
        "schema_version": 1,
        "scope": "frozen calibration missed-positive candidate replay",
        "lab_sha": LAB_SHA, "processing_sha": PROCESSING_SHA,
        "verified_wavs": len(missed),
        "replayed_candidates_in_selected_wavs": candidate_count_replay,
        "replayed_matched_in_selected_wavs": matched_replay,
        "missed_total": len(cases),
        "threshold_sensitivity": {label: dict(stats) for label, stats in sorted(sensitivity.items())} if args.sensitivity else None,
        "high_snr_stage_audit": {
            "cases": len(stage_rows),
            "stage_counts": dict(stage_counts),
            "scope": "high-SNR missed references; peak eligibility with 18 kHz_eq gate",
        } if args.stage_audit else None,
        "by_snr_and_reason": {
            group: {reason: counts[(group, reason)] for reason in (
                "no_peak_in_annotated_time_window",
                "center_time_gate",
                "geometric_distance_gt_18_khz_eq",
                "eligible_peak_not_associated",
            )} for group in ("high_ge35", "medium_15to35",
                             "low_le15", "unknown")
        },
        "caution": (
            "A peak passing the gates is not proof of a true chirp; "
            "manual review and acoustic validation remain necessary. "
            "This diagnostic reproduces the existing candidate-matcher gates, "
            "not the final ridge tracker."
        ),
    }
    args.output.mkdir(parents=True, exist_ok=False)
    output_csv(args.output / "candidate_gate_review.csv", cases, [
        "review_order", "dataset_wav", "original_wav", "original_json",
        "chirp_id", "snr_max_db", "snr_group", "reason",
        "wav_candidate_count", "peaks_in_time_window", "peaks_after_center_gate",
        "peaks_within_18_khz_eq", "eligible_used_by_other_manual",
        "nearest_time_eligible_distance_khz_eq", "review_decision"])
    if args.stage_audit:
        expected_high = sum(
            snr_group(d.get("snr_max_db")) == "high_ge35"
            for group in missed.values() for d in group
        )
        if len(stage_rows) != expected_high:
            raise ValueError("High SNR stage audit is incomplete")
        stage_rows.sort(key=lambda r: (
            -float(r["snr_db"]), r["dataset_wav"], r["chirp_id"]))
        output_csv(args.output / "high_snr_stage_audit.csv", stage_rows, [
            "dataset_wav", "original_wav", "original_json", "chirp_id",
            "snr_db", "baseline_reason", "stage",
            "general_raw_near_time", "low_raw_near_time",
            "general_eligible_raw", "low_eligible_raw",
            "general_eligible_core", "general_eligible_after_width",
            "low_eligible_after_filters", "eligible_before_nms",
            "eligible_after_nms", "review_decision",
        ])
    if args.sensitivity:
        output_csv(args.output / "matching_sensitivity.csv",
                   [{"variant": label, **dict(stats)}
                    for label, stats in sorted(sensitivity.items())],
                   ["variant", "total_matched", "newly_matched",
                    "new_high_ge35", "new_medium_15to35",
                    "new_low_le15", "new_unknown",
                    "previously_matched_now_missing", "existing_candidate_switched"])
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("CHIRP_CANDIDATE_GATE_SUMMARY: " + json.dumps(
        summary, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
