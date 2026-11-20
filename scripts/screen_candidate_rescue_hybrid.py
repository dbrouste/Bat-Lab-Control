"""Read-only V4 candidate parameter screen on frozen calibration (no tracking).

Uses the pinned original extractor, exact V4 branch filters, original NMS and
original candidate matcher. Compares all validated positive references and all
explicit no_chirp recordings; never reads held-out test audio or changes inputs.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import math
import csv
import json
from pathlib import Path
import sys

from replay_missed_candidates import (
    LAB_SHA, PROCESSING_SHA, MANIFEST_SHA,
    sha256_file, safe_calibration, snr_group, output_csv,
)

VARIANTS = {
    "baseline_w1.33_nms20": (1.33, 20.0),
    "w1.0_nms20": (1.0, 20.0),
    "w0.85_nms20": (0.85, 20.0),
    "w1.33_nms12": (1.33, 12.0),
    "w1.33_nms6": (1.33, 6.0),
    "w1.0_nms12": (1.0, 12.0),
}
BASELINE = "baseline_w1.33_nms20"
TARGETS = ("w1.0_nms20", "w1.33_nms6")
# Fixed, descriptive hypotheses selected from morphology. This is NOT a
# deployed configuration. Each hypothesis keeps the exact baseline candidate
# set and adds only extra peaks satisfying audio-only morphology.
PROPOSALS = {
    "nms6_height20k": [
        ("w1.33_nms6", lambda p: float(p["height_hz"]) >= 20000)
    ],
    "nms6_height15k_peakpos025": [
        ("w1.33_nms6", lambda p: float(p["height_hz"]) >= 15000
         and float(p["peak_position_in_bbox"]) <= 0.25)
    ],
    "width1_freq100k": [
        ("w1.0_nms20", lambda p: float(p["peak_freq_hz"]) >= 100000)
    ],
    "combined_height20_freq100k": [
        ("w1.33_nms6", lambda p: float(p["height_hz"]) >= 20000),
        ("w1.0_nms20", lambda p: float(p["peak_freq_hz"]) >= 100000),
    ],
}
FEATURES = ("width_ms", "height_hz", "size", "slope_hz_per_ms",
            "peak_db", "peak_freq_hz", "peak_position_in_bbox")


def identity(c):
    return (round(float(c["time_mid"]), 11),
            round(float(c["peak_freq_hz"]), 4),
            round(float(c["t_start"]), 11), round(float(c["t_end"]), 11),
            round(float(c["f_low"]), 3), round(float(c["f_high"]), 3),
            str(c.get("detector_branch")))


def features(c):
    row = {}
    for key in FEATURES:
        value = c.get(key)
        try:
            value = float(value)
        except (ValueError, TypeError):
            value = None
        row[key] = round(value, 7) if value is not None and math.isfinite(value) else None
    return row


def quantile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    x = (len(ordered) - 1) * q
    i = int(x)
    v = ordered[i] + (ordered[min(i+1, len(ordered)-1)] - ordered[i]) * (x-i)
    return round(v, 4)


def distribution(rows):
    out = {"count": len(rows)}
    for key in FEATURES:
        values = [r[key] for r in rows if r.get(key) is not None]
        out[key] = {
            "available": len(values),
            "p10": quantile(values, 0.1),
            "p50": quantile(values, 0.5),
            "p90": quantile(values, 0.9),
        }
    return out


def load_inputs(args):
    dataset = args.dataset.resolve()
    with args.report.open(encoding="utf-8-sig") as fh:
        report = json.load(fh)
    meta = report["metadata"]
    frozen = meta["frozen_dataset"]
    if (meta.get("status") != "complete"
            or frozen.get("partition") != "calibration"
            or frozen.get("hashes_verified") is not True
            or frozen.get("manifest_sha256") != MANIFEST_SHA
            or meta.get("laboratory_git", {}).get("git_commit") != LAB_SHA
            or meta.get("algorithm_git", {}).get("git_commit") != PROCESSING_SHA):
        raise ValueError("Benchmark provenance invalid for fixed calibration")
    if Path(frozen["dataset"]).resolve() != dataset:
        raise ValueError("Frozen dataset differs from benchmark report")
    if args.output.resolve().is_relative_to(dataset) or args.output.exists():
        raise ValueError("Output must be new and outside the dataset")

    manifest = dataset / "manifest.csv"
    if sha256_file(manifest) != MANIFEST_SHA:
        raise ValueError("Manifest hash mismatch")
    expected = {r["file"]: r for r in report["per_file"]}
    if len(expected) != report["totals"]["files_evaluated"] or report["totals"]["files_missing"]:
        raise ValueError("Benchmark incomplete or duplicate rows")
    selected = {}
    with manifest.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("partition") == "calibration" and row["dataset_wav"] in expected:
                selected[row["dataset_wav"]] = row
    if set(selected) != set(expected):
        raise ValueError("Frozen calibration cohort does not match report")
    return report, selected, expected


def main():
    p = argparse.ArgumentParser()
    for name in ("report", "dataset", "lab", "processing", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    args = p.parse_args()
    report, selected, previous = load_inputs(args)
    meta = report["metadata"]

    sys.path.insert(0, str(args.lab.resolve()))
    sys.path.insert(0, str(args.processing.resolve()))
    import numpy as np
    import soundfile as sf
    from bat_analysis.detection import (
        _extract_candidates, _time_freq_nms, detect_candidates_snr_blobs,
    )
    from benchmark.reassignment_detector_seeds import (
        _manual_annotations, match_candidates,
    )
    from laboratory.runner import remove_excluded_references
    from laboratory.dataset import stable_hash

    if not Path(sys.modules["benchmark.reassignment_detector_seeds"].__file__).resolve(
    ).is_relative_to(args.processing.resolve()):
        raise ValueError("Unexpected detector module")
    if not Path(sys.modules["chirp_geometry"].__file__).resolve(
    ).is_relative_to(args.lab.resolve()):
        raise ValueError("Unexpected geometry module")

    detail_by_file = defaultdict(list)
    for d in report["details"]:
        detail_by_file[d["file"]].append(d)

    variants = {n: Counter() for n in VARIANTS}
    changes = []
    checked_files = 0
    morph = defaultdict(list)
    morphology_rows = []
    delta = defaultdict(Counter)
    hybrid_totals = defaultdict(Counter)
    hybrid_changes = []
    annotation_cache = {}
    for name in sorted(selected):
        row = selected[name]
        wav = safe_calibration(args.dataset, row["dataset_wav"], "calibration/wav/")
        ann = safe_calibration(args.dataset, row["dataset_json"], "calibration/annotations/")
        if sha256_file(wav).lower() != str(row["wav_sha256"]).lower():
            raise ValueError("WAV hash changed")
        if ann not in annotation_cache:
            if sha256_file(ann).lower() != str(row["json_sha256"]).lower():
                raise ValueError("Annotation JSON hash changed")
            with ann.open(encoding="utf-8-sig") as fh:
                annotation_cache[ann] = json.load(fh)
        record = remove_excluded_references(
            {name: annotation_cache[ann]["files"][wav.name]}
        )[0][name]
        if stable_hash(record) != meta["input_fingerprints"][name]["annotation_sha256"]:
            raise ValueError("Annotation content no longer matches benchmark")
        manual = _manual_annotations(record)
        reference = detail_by_file[name]
        if [str(m[0]) for m in manual] != [str(d.get("chirp_id")) for d in reference]:
            raise ValueError("Manual reference identity changed")
        negative = previous[name].get("reference_class") == "reviewed_no_chirp"
        if negative != (record.get("review_status") == "no_chirp"):
            raise ValueError("Explicit negative label changed")
        if negative and manual:
            raise ValueError("No chirp WAV has a validated manual chirp")
        if not negative and not manual:
            raise ValueError("Unknown/unlabeled WAV must not be scored as negative")

        y, sr = sf.read(wav, always_2d=False)
        if y.ndim == 2:
            y = np.mean(y, axis=1)
        kw = dict(percentile_q=96.0, fmin=20000, fmax=150000, n_fft=512, hop=128)
        raw10 = _extract_candidates(y, int(sr), snr_threshold_db=10.0, **kw)
        raw9 = _extract_candidates(y, int(sr), snr_threshold_db=9.0, **kw)
        common_general = [
            {**c, "detector_branch": "general"} for c in raw10
            if int(c["size"]) > 10
            and float(c["height_hz"]) > 5000.0
            and float(c["slope_hz_per_ms"]) <= -500.0
        ]
        low_v4 = [
            {**c, "detector_branch": "lowfreq"} for c in raw9
            if float(c["f_high"]) <= 45000.0
            and int(c["size"]) > 10
            and float(c["height_hz"]) >= 2000.0
            and float(c["width_ms"]) >= 3.0
            and -1500.0 <= float(c["slope_hz_per_ms"]) < 0.0
        ]
        maps = {}
        candidates_by_variant = {}
        for label, (width, nms) in VARIANTS.items():
            general = [c for c in common_general
                       if float(c["width_ms"]) >= width]
            candidates = _time_freq_nms(general + low_v4, nms, 25000.0)
            associations = match_candidates(
                candidates, manual, geometry_mode="square_normals_v1")
            mapped = {j: i for i, j in associations}
            maps[label] = mapped
            candidates_by_variant[label] = candidates
            current = variants[label]
            current["files"] += 1
            current["negative_wavs"] += int(negative)
            current["positive_wavs"] += int(not negative)
            current["positive_candidates" if not negative else "negative_candidates"] += len(candidates)
            current["negative_alert_wavs"] += int(negative and len(candidates) > 0)
            current["matched"] += len(associations)
            for j in mapped:
                current["matched_" + snr_group(reference[j].get("snr_max_db"))] += 1

            if label == BASELINE:
                if (len(candidates) != int(previous[name]["candidates"])
                        or len(associations) != int(previous[name].get("matched", 0))):
                    raise ValueError("Reconstructed default candidates disagree with benchmark")
                for j, d in enumerate(reference):
                    if bool(d.get("detector_matched")) != (j in mapped):
                        raise ValueError("Default matcher differs on manual reference")
                    if j in mapped and int(d["candidate_index"]) != mapped[j]:
                        raise ValueError("Default matcher candidate indices differ")

        base = maps[BASELINE]
        baseline_candidates = candidates_by_variant[BASELINE]
        baseline_ids = {identity(z) for z in baseline_candidates}
        if len(baseline_ids) != len(baseline_candidates):
            raise ValueError("Baseline candidate identities are not unique")

        for proposal_name, sources in PROPOSALS.items():
            seen = set(baseline_ids)
            extras = []
            for source_name, filter_func in sources:
                for cand in candidates_by_variant[source_name]:
                    key = identity(cand)
                    if key in seen or not filter_func(cand):
                        continue
                    seen.add(key)
                    extras.append(cand)
            rescues = list(baseline_candidates) + extras
            assignment = match_candidates(
                rescues, manual, geometry_mode="square_normals_v1")
            alternative = {ref: idx for idx, ref in assignment}
            scores = hybrid_totals[proposal_name]
            scores["files"] += 1
            if negative:
                scores["negative_wavs"] += 1
                scores["negative_candidates"] += len(rescues)
                scores["negative_alert_wavs"] += int(bool(rescues))
                scores["added_negative_candidates"] += len(extras)
            else:
                scores["positive_wavs"] += 1
                scores["positive_candidates"] += len(rescues)
                scores["added_positive_candidates"] += len(extras)
                scores["matched"] += len(assignment)
                for j in alternative:
                    scores["matched_" + snr_group(reference[j].get("snr_max_db"))] += 1
                for j in sorted(set(alternative) ^ set(base)):
                    detail = reference[j]
                    group = snr_group(detail.get("snr_max_db"))
                    change = "recovered" if j in alternative else "lost"
                    scores[change + "_" + group] += 1
                    hybrid_changes.append({
                        "proposal": proposal_name,
                        "change": change,
                        "dataset_wav": name,
                        "original_wav": row.get("source_wav", ""),
                        "original_json": row.get("source_json", ""),
                        "chirp_id": detail.get("chirp_id"),
                        "snr_db": detail.get("snr_max_db"),
                        "snr_group": group,
                        "review_decision": "pending",
                    })
                scores["existing_ref_candidate_switched"] += sum(
                    identity(rescues[alternative[j]]) !=
                    identity(baseline_candidates[base[j]])
                    for j in set(alternative) & set(base)
                )

        for i, z in enumerate(baseline_candidates):
            if negative:
                morph["baseline|negative_candidates"].append(features(z))
            elif i in set(base.values()):
                morph["baseline|matched_positive_candidates"].append(features(z))
        for label in TARGETS:
            alternate = candidates_by_variant[label]
            alt_ids = {identity(z) for z in alternate}
            if len(alt_ids) != len(alternate):
                raise ValueError("Variant candidate identities are not unique")
            added_ids = alt_ids - baseline_ids
            removed_ids = baseline_ids - alt_ids
            name_suffix = "negative" if negative else "positive"
            delta[label]["added_candidates_" + name_suffix] += len(added_ids)
            delta[label]["removed_candidates_" + name_suffix] += len(removed_ids)
            if len(alternate) != len(baseline_candidates) + len(added_ids) - len(removed_ids):
                raise ValueError("Candidate identity delta inconsistent with counts")
            if negative:
                for z in alternate:
                    if identity(z) not in added_ids:
                        continue
                    attr = features(z)
                    morph[label + "|added_negative"].append(attr)
                    morphology_rows.append({
                        "variant": label, "cohort": "additional_no_chirp_candidate",
                        "dataset_wav": name, "original_wav": row.get("source_wav", ""),
                        "original_json": row.get("source_json", ""),
                        "chirp_id": "", "snr_db": "",
                        "detector_branch": z.get("detector_branch"),
                        "time_mid_s": round(float(z["time_mid"]), 9),
                        **attr,
                    })
            else:
                for ref_idx, peak_idx in maps[label].items():
                    if ref_idx in base:
                        continue
                    z = alternate[peak_idx]
                    attr = features(z)
                    morph[label + "|recovered_positive"].append(attr)
                    delta[label]["recovered_positive"] += 1
                    delta[label]["recovered_from_new_candidates"] += int(
                        identity(z) in added_ids)
                    morphology_rows.append({
                        "variant": label, "cohort": "recovered_annotated_positive",
                        "dataset_wav": name, "original_wav": row.get("source_wav", ""),
                        "original_json": row.get("source_json", ""),
                        "chirp_id": str(reference[ref_idx].get("chirp_id")),
                        "snr_db": reference[ref_idx].get("snr_max_db"),
                        "detector_branch": z.get("detector_branch"),
                        "time_mid_s": round(float(z["time_mid"]), 9),
                        **attr,
                    })
        for label in VARIANTS:
            if label == BASELINE:
                continue
            alt = maps[label]
            for j in sorted(set(alt) ^ set(base)):
                d = reference[j]
                kind = "recovered" if j in alt else "lost"
                variants[label][kind + "_" + snr_group(d.get("snr_max_db"))] += 1
                changes.append({
                    "variant": label,
                    "change": kind,
                    "dataset_wav": name,
                    "original_wav": row.get("source_wav", ""),
                    "original_json": row.get("source_json", ""),
                    "chirp_id": str(d.get("chirp_id")),
                    "snr_db": d.get("snr_max_db"),
                    "snr_group": snr_group(d.get("snr_max_db")),
                    "manual_review": "pending",
                })
        checked_files += 1

    baseline = variants[BASELINE]
    if (baseline["matched"] != report["totals"]["matched"]
            or baseline["negative_candidates"]
               != report["totals"]["reviewed_no_chirp"]["candidate_alerts"]
            or baseline["negative_alert_wavs"]
               != report["totals"]["reviewed_no_chirp"]["wavs_with_candidate_alert"]
            or baseline["files"] != report["totals"]["files_evaluated"]):
        raise ValueError("Screen baseline does not exactly reproduce frozen benchmark")
    results = []
    for label, (width, nms) in VARIANTS.items():
        c = variants[label]
        results.append({
            "variant": label,
            "general_width_min_ms": width,
            "nms_window_ms": nms,
            "matched": c["matched"],
            "matched_high_snr": c["matched_high_ge35"],
            "matched_medium_snr": c["matched_medium_15to35"],
            "matched_low_snr": c["matched_low_le15"],
            "recovered_high": c["recovered_high_ge35"],
            "lost_high": c["lost_high_ge35"],
            "recovered_medium": c["recovered_medium_15to35"],
            "lost_medium": c["lost_medium_15to35"],
            "positive_candidates": c["positive_candidates"],
            "negative_alert_wavs": c["negative_alert_wavs"],
            "negative_candidates": c["negative_candidates"],
            "safe_gates_pass": (
                c["lost_high_ge35"] == 0
                and c["negative_alert_wavs"] <= baseline["negative_alert_wavs"]
                and c["negative_candidates"] <= baseline["negative_candidates"]
            ),
        })
    baseline_result = next(r for r in results if r["variant"] == BASELINE)
    for label in TARGETS:
        trial = next(r for r in results if r["variant"] == label)
        if delta[label]["recovered_positive"] != (
            trial["recovered_high"] + trial["recovered_medium"]
            + trial.get("recovered_low", 0)
        ):
            raise ValueError("Recovered candidate count differs from prior screen")
        expected = trial["negative_candidates"] - baseline_result["negative_candidates"]
        if (delta[label]["added_candidates_negative"]
                - delta[label]["removed_candidates_negative"] != expected):
            raise ValueError("New negative candidate delta differs from prior screen")
    morphology_summary = {
        label: {
            "delta": dict(delta[label]),
            "recovered_positives": distribution(
                morph[label + "|recovered_positive"]),
            "additional_no_chirp": distribution(
                morph[label + "|added_negative"]),
        } for label in TARGETS
    }
    reference_cohorts = {
        "baseline_matched_positives": distribution(
            morph["baseline|matched_positive_candidates"]),
        "baseline_no_chirp_candidates": distribution(
            morph["baseline|negative_candidates"]),
    }
    baseline_matches = baseline_result["matched"]
    baseline_negative = baseline_result["negative_candidates"]
    baseline_negative_wavs = baseline_result["negative_alert_wavs"]
    hybrid_summary = {}
    for name in PROPOSALS:
        stats = hybrid_totals[name]
        if (stats["files"] != 240 or stats["positive_wavs"] != 37
                or stats["negative_wavs"] != 203):
            raise ValueError("Incomplete hybrid variant comparison")
        recovered = sum(
            stats["recovered_" + band]
            for band in ("high_ge35", "medium_15to35", "low_le15", "unknown")
        )
        lost = sum(
            stats["lost_" + band]
            for band in ("high_ge35", "medium_15to35", "low_le15", "unknown")
        )
        if stats["matched"] != baseline_matches + recovered - lost:
            raise ValueError("Hybrid matched count does not reconcile")
        if stats["negative_candidates"] != baseline_negative + stats["added_negative_candidates"]:
            raise ValueError("Hybrid negative candidate count does not reconcile")
        hybrid_summary[name] = {
            "matched": stats["matched"],
            "recovered_references": recovered,
            "lost_references": lost,
            "recovered_high_snr": stats["recovered_high_ge35"],
            "recovered_medium_snr": stats["recovered_medium_15to35"],
            "lost_high_snr": stats["lost_high_ge35"],
            "positive_candidates": stats["positive_candidates"],
            "added_positive_candidates": stats["added_positive_candidates"],
            "negative_candidates": stats["negative_candidates"],
            "additional_negative_candidates": stats["added_negative_candidates"],
            "negative_alert_wavs": stats["negative_alert_wavs"],
            "extra_negative_alert_wavs": stats["negative_alert_wavs"] - baseline_negative_wavs,
            "existing_candidate_switched": stats["existing_ref_candidate_switched"],
            "hard_negative_nonregression_gate_pass": (
                stats["negative_candidates"] <= baseline_negative
                and stats["negative_alert_wavs"] <= baseline_negative_wavs
                and stats["lost_high_ge35"] == 0
            ),
        }
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    fields = list(results[0])
    output_csv(out / "candidate_variant_results.csv", results, fields)
    output_csv(out / "candidate_morphology_individual.csv", morphology_rows, [
        "variant", "cohort", "dataset_wav", "original_wav", "original_json",
        "chirp_id", "snr_db", "detector_branch", "time_mid_s", *FEATURES,
    ])
    output_csv(out / "candidate_hybrid_changed_references.csv", hybrid_changes, [
        "proposal", "change", "dataset_wav", "original_wav", "original_json",
        "chirp_id", "snr_db", "snr_group", "review_decision",
    ])
    output_csv(out / "candidate_variant_changed_references.csv", changes, [
        "variant", "change", "dataset_wav", "original_wav", "original_json",
        "chirp_id", "snr_db", "snr_group", "manual_review",
    ])
    summary = {
        "schema_version": 1,
        "dataset": "frozen calibration only",
        "checked_wavs": checked_files,
        "positive_reference_total": len(report["details"]),
        "lab_sha": LAB_SHA, "detector_sha": PROCESSING_SHA,
        "variants": results,
        "hybrid_proposals": hybrid_summary,
        "morphology": morphology_summary,
        "reference_cohorts": reference_cohorts,
        "scientific_limitation": (
            "The two cohorts are not exchangeable classification samples; "
            "manual positives are chirp-level annotations while no_chirp "
            "recordings are labeled at WAV level. This is candidate-only, "
            "without tracking, independent validation, or physical proof. "
            "This is candidate matching only; no trajectory tracking. "
            "Review newly associated candidates acoustically before treating "
            "them as recovered chirps. Positives are not exhaustively annotated. "
            "No chirp cohort measures candidate alerts, not final false tracks."
        ),
    }
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    compact = {
        "checked_wavs": checked_files,
        "positive_references": len(report["details"]),
        "baseline_associations": baseline_matches,
        "baseline_negative_candidates": baseline_negative,
        "hybrid_proposals": hybrid_summary,
        "limitations": ("Exploratory add-only candidate matching on development "
                        "calibration, no tracking, no held-out evaluation."),
    }
    print("CANDIDATE_HYBRID_RESULT: " + json.dumps(
        compact, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
