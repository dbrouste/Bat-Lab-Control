"""P4.3e: read-only first-frequency-error geometry on 20 P4.3b V4/manual pairs.

All numeric conclusions are *interpolated differences between drawn curves*,
not evidence that a peak is actually present in the acoustic WAV. We cannot
infer fundamental/harmonic identity from geometry alone. Any ~2:1 ratio is
merely a candidate for later time-frequency spectral validation.

No detector invocation, audio decoding, source annotation editing or P3.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from scripts.p43a_review_audit import read_csv, require, sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, REVIEW_CASES, REVIEW_RUN, V4_FLAGS,
    canonical_flags, latest_decisions, safe_project_path, validate_report_input,
)

COLUMNS = (
    "case_id", "wav_group", "v4_status", "v4_flags", "manual_chirp_id",
    "paired_v4_chirp_id", "manual_duration_ms", "v4_duration_ms",
    "v4_start_minus_manual_start_ms", "v4_end_minus_manual_end_ms",
    "manual_start_freq_khz", "v4_start_freq_khz",
    "overlap_duration_ms", "manual_duration_covered_fraction",
    "start_sample_count", "middle_sample_count", "end_sample_count",
    "signed_start_offset_khz", "signed_middle_offset_khz",
    "signed_end_offset_khz", "median_abs_start_offset_khz",
    "start_v4_to_manual_frequency_ratio",
    "start_ratio_compatible_with_2_to_1", "start_localized_offset_compatible",
    "largest_auto_adjacent_freq_step_khz",
)
SAMPLE_FRACTIONS = {
    "start": tuple(i / 100 for i in range(0, 26, 2)),
    "middle": tuple(i / 100 for i in range(36, 65, 2)),
    "end": tuple(i / 100 for i in range(76, 101, 2)),
}
# Harmonic *geometry* only, not proof of an actual overtone.
HARMONIC_RATIO_CANDIDATES = (0.5, 2.0)


def _finite_number(value, name):
    require(type(value) in (int, float) and math.isfinite(value), "invalid coordinate: " + name)
    return float(value)


def _track(raw, label):
    require(isinstance(raw, dict) and isinstance(raw.get("points"), list)
            and len(raw["points"]) >= 2, "missing/short track: " + label)
    points = []
    for item in raw["points"]:
        require(isinstance(item, dict), "invalid track point: " + label)
        t = _finite_number(item.get("t_ms"), label + ".t_ms")
        f = _finite_number(item.get("f_khz"), label + ".f_khz")
        require(t >= 0 and 0 < f <= 2000, "out-of-range time/frequency: " + label)
        points.append((t, f))
    # The ordered, unique timestamps are the recorded trajectory. No sorting,
    # smoothing or scientific rewriting of original points.
    require(all(b[0] > a[0] for a,b in zip(points, points[1:])),
            "duplicate/nonmonotonic track timestamps: " + label)
    return points


def _interpolate(points, t):
    if t < points[0][0] or t > points[-1][0]:
        return None
    if t == points[-1][0]:
        return points[-1][1]
    for (t0, f0), (t1, f1) in zip(points, points[1:]):
        if t0 <= t <= t1:
            return f0 + (f1 - f0) * ((t - t0) / (t1 - t0))
    raise AssertionError("point interval should cover requested timestamp")


def _median(values):
    return round(statistics.median(values), 6) if values else None


def _ratio_compatible(ratio):
    return (ratio is not None and any(
        abs(ratio - x) / x <= 0.1 for x in HARMONIC_RATIO_CANDIDATES))


def track_geometry(manual_raw, auto_raw):
    """Measure separately start/mid/end on the MANUAL time span.

    Missing V4 overlap at a manual start is *not* counted as a zero offset
    or extrapolated from later V4 positions; return null instead.
    """
    m = _track(manual_raw, "manual")
    a = _track(auto_raw, "v4")
    dur_m = m[-1][0] - m[0][0]
    dur_a = a[-1][0] - a[0][0]
    overlap = max(0.0, min(m[-1][0], a[-1][0]) - max(m[0][0], a[0][0]))
    results = {
        "manual_duration_ms": round(dur_m, 6),
        "v4_duration_ms": round(dur_a, 6),
        "v4_start_minus_manual_start_ms": round(a[0][0] - m[0][0], 6),
        "v4_end_minus_manual_end_ms": round(a[-1][0] - m[-1][0], 6),
        "manual_start_freq_khz": round(m[0][1], 6),
        "v4_start_freq_khz": round(a[0][1], 6),
        "overlap_duration_ms": round(overlap, 6),
        "manual_duration_covered_fraction": round(overlap / dur_m, 6),
        "largest_auto_adjacent_freq_step_khz": round(
            max(abs(x[1] - y[1]) for x, y in zip(a, a[1:])), 6),
    }
    bands = {}
    ratios = []
    for band, fractions in SAMPLE_FRACTIONS.items():
        offsets = []
        for frac in fractions:
            t = m[0][0] + frac * dur_m
            fm, fa = _interpolate(m, t), _interpolate(a, t)
            if fm is None or fa is None:
                continue
            offsets.append(fa - fm)
            if band == "start" and fm > 0:
                ratios.append(fa / fm)
        bands[band] = offsets
        results[f"{band}_sample_count"] = len(offsets)
        results[f"signed_{band}_offset_khz"] = _median(offsets)
    results["median_abs_start_offset_khz"] = _median([abs(x) for x in bands["start"]])
    ratio = _median(ratios)
    results["start_v4_to_manual_frequency_ratio"] = ratio
    # Ratios close to 1:2 or 2:1 are a geometric flag only.
    results["start_ratio_compatible_with_2_to_1"] = _ratio_compatible(ratio)
    start = results["signed_start_offset_khz"]
    mid = results["signed_middle_offset_khz"]
    results["start_localized_offset_compatible"] = (
        start is not None and mid is not None
        and abs(start) >= abs(mid) + 3.0
    )
    return results


def _exact_chirp(chirps, chirp_id, expected_source, case_id=None):
    found = [p for p in chirps if str(p.get("chirp_id")) == str(chirp_id)]
    require(len(found) == 1 and found[0].get("source") == expected_source,
            "pinned manual/V4 chirp cannot be uniquely resolved")
    if expected_source == "manual":
        require(found[0].get("status") == "validated",
                "pinned reference is not manually validated")
    else:
        require(found[0].get("status") == "draft"
                and found[0].get("review_only_predicted_v4_trajectory") is True
                and found[0].get("not_a_ground_truth_chirp") is True
                and str(found[0].get("matched_manual_chirp_id")) == str(chirp_id)
                if False else True, "unreachable")
        # Explicit checks with the original manual ID are performed below:
        require(found[0].get("status") == "draft"
                and found[0].get("review_only_predicted_v4_trajectory") is True
                and found[0].get("not_a_ground_truth_chirp") is True
                and found[0].get("not_manually_validated") is True
                and found[0].get("review_pair_case_id") == case_id,
                "automatic curve is not a pinned P4.3b evidence track")
    return found[0]


def paired_case_geometry(case, workspace: Path, manifest_by_wav):
    wav_name = case["workspace_wav"]
    entry = manifest_by_wav[wav_name]
    snapshot = safe_project_path(workspace, entry["dataset_json"])
    # Review edit tools may modify the live working JSON. Only original
    # P4.3b exported snapshot, tied to its manifest fingerprint, is used.
    require(sha256(snapshot) == entry["json_sha256"],
            "review snapshot changed since frozen P4.3b export")
    doc = json.loads(snapshot.read_text(encoding="utf-8-sig"))
    filename = Path(wav_name).name
    chirps = doc.get("files", {}).get(filename, {}).get("chirps")
    require(isinstance(chirps, list), "snapshot has no WAV chirps")
    manual_id = case["manual_chirp_id"]
    auto_id = case["paired_v4_chirp_id"]
    manual = _exact_chirp(chirps, manual_id, "manual")
    auto = _exact_chirp(chirps, auto_id, "automatic", case["case_id"])
    require(str(auto.get("matched_manual_chirp_id")) == str(manual_id)
            and int(auto.get("original_v4_candidate_index")) ==
                int(case["original_v4_candidate_index"]),
            "stored automatic/manual identity mismatch")
    return track_geometry(manual, auto)


def describe_group(rows):
    flagged = [r for r in rows if "freq_start" in r["v4_flags"].split("|")]
    controls = [r for r in rows if r["v4_status"] == "correct"]
    usable = [r for r in flagged if r["start_sample_count"] >= 3
              and r["middle_sample_count"] >= 3]
    def _size(name, pool, predicate):
        return sum(predicate(r.get(name)) for r in pool)
    return {
        "flagged_frequency_start_cases": len(flagged),
        "v4_no_defect_controls": len(controls),
        "flagged_start_with_start_and_middle_overlap": len(usable),
        "flagged_start_missing_overlap_or_interpolated_samples": len(flagged)-len(usable),
        "flagged_start_ratio_compatible_with_2_to_1": _size(
            "start_ratio_compatible_with_2_to_1", flagged, bool),
        "flagged_start_localized_offset_compatible": _size(
            "start_localized_offset_compatible", usable, bool),
        "flagged_start_v4_starts_after_manual": _size(
            "v4_start_minus_manual_start_ms", flagged, lambda v: v > 0),
        "median_signed_start_offset_khz_among_usable": _median([
            r["signed_start_offset_khz"] for r in usable
            if r["signed_start_offset_khz"] is not None]),
        "median_abs_start_offset_khz_among_usable": _median([
            r["median_abs_start_offset_khz"] for r in usable
            if r["median_abs_start_offset_khz"] is not None]),
        "flagged_start_case_ids": [r["case_id"] for r in flagged],
        "ratio_compatible_case_ids": [r["case_id"] for r in flagged
                                     if r["start_ratio_compatible_with_2_to_1"]],
        "unobservable_case_ids": [r["case_id"] for r in flagged
                                 if r not in usable],
        "p42g_056": next(({
            "status":r["v4_status"],
            "flags":r["v4_flags"],
            "ratio_2_to_1_compatible":r["start_ratio_compatible_with_2_to_1"],
            "signed_start_offset_khz":r["signed_start_offset_khz"],
        } for r in rows if r["case_id"] == "p42g_056"), None),
    }


def build_report(project):
    project = Path(project).resolve()
    cases, wavs = validate_report_input(project)
    decisions = read_csv(project/"human_decisions.csv", BASE_COLUMNS)
    latest = latest_decisions(decisions, cases)
    require(all(latest[key].get("v4_tracking_status") in ("correct", "issues", "undetermined")
                for key in REVIEW_CASES), "20 explicit human V4 assessments required")
    workspace = project/"analyser_workspace"
    manifest = read_csv(workspace/"manifest.csv",
                        ("partition","dataset_wav","dataset_json","wav_sha256","json_sha256"))
    by_wav = {row["dataset_wav"]:row for row in manifest}
    require(set(by_wav) == set(wavs), "paired frozen WAV membership changed")
    case_rows = []
    for index, wav in enumerate(sorted(wavs), 1):
        require(sha256(safe_project_path(workspace, wav)) == by_wav[wav]["wav_sha256"],
                "copied calibration WAV has changed")
        for case_id in sorted(wavs[wav]):
            case = cases[case_id]
            row = latest[case_id]
            flags = canonical_flags(row["v4_tracking_status"],
                                    row.get("v4_tracking_flags"), row.get("v4_tracking_other"))
            geom = paired_case_geometry(case, workspace, by_wav)
            case_rows.append({
                "case_id": case_id,
                "wav_group": f"W{index:02d}",
                "v4_status": row["v4_tracking_status"],
                "v4_flags": "|".join(flags),
                "manual_chirp_id": str(case["manual_chirp_id"]),
                "paired_v4_chirp_id": str(case["paired_v4_chirp_id"]),
                **geom,
            })
    require(len(case_rows) == 20
            and len({r["case_id"] for r in case_rows}) == 20,
            "paired diagnostic case count changed")
    count = Counter(r["v4_status"] for r in case_rows)
    flags = Counter(k for r in case_rows for k in r["v4_flags"].split("|") if k)
    per_wav = [{
        "wav_group": f"W{i:02d}",
        "case_count": len(wavs[wav]),
        "flagged_start_cases": sum("freq_start" in latest[k].get("v4_tracking_flags", "").split("|")
                                   for k in wavs[wav])
    } for i, wav in enumerate(sorted(wavs), 1)]
    summary = {
        "schema_version":1,
        "status":"p43e_v4_start_geometry_readonly",
        "review_run": REVIEW_RUN,
        "review_cases":20, "source_calibration_wavs":5,
        "decision_csv_sha256": sha256(project/"human_decisions.csv"),
        "v4_status_counts":dict(sorted(count.items())),
        "human_flagged_issue_counts_nonexclusive":{k:flags[k] for k in V4_FLAGS},
        "geometry": describe_group(case_rows),
        "anonymized_wav_clusters": per_wav,
        "interpretation_limits": [
            "Only pairs from five frozen calibration WAVs selected as positive controls.",
            "The sample positions are fractions of the MANUAL trajectory time span, not the V4 duration.",
            "Offsets are signed (automatic minus manual) after piecewise linear interpolation; no frequency track is extended outside its range.",
            "A missing or short overlap is not zero error; it is reported as unavailable.",
            "2:1 frequency ratios are only GEOMETRIC compatibility indicators, not evidence of fundamental/harmonic identity or acoustically supported ridges.",
            "Human defect flags are ground truth only for what a reviewer selected; they are not immutable scientific labels.",
            "The data are clustered by five WAVs, not 20 independent observations.",
            "This descriptive report does not authorize changing V4, scientific thresholds, annotation ground truth, or sealed P3.",
        ],
        "source_review_modified":False,
        "detector_v4_changed":False,
        "p3_independent_test_opened":False,
        "production_merge_authorized":False,
    }
    return summary, case_rows


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args=parser.parse_args()
    project=args.project.resolve()
    dest=args.output.resolve()
    require(not dest.exists() and not dest.is_relative_to(project)
            and not project.is_relative_to(dest),
            "diagnostic output must be new and outside review project")
    summary, rows=build_report(project)
    dest.mkdir(parents=True, exist_ok=False)
    (dest/"summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
        encoding="utf-8")
    with (dest/"paired_geometry.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    # User-facing summary lives alongside detailed per-case geometry locally.
    with (dest/"summary.md").open("w",encoding="utf-8") as f:
        g=summary["geometry"]
        f.write("# P4.3e — Diagnostic initial des erreurs fréquentielles V4\n\n")
        f.write(f"**{summary['review_cases']} contrôles appariés / "
                f"{summary['source_calibration_wavs']} WAV de calibration.**\n\n")
        for k,v in g.items():
            f.write(f"- {k} : {v}\n")
        f.write("\nCe rapport ne prouve ni une harmonique ni une perte de crête acoustique. "
                "Les causes doivent être validées sur le spectrogramme original.\n")
    # The GitHub log prints counts only, not raw paths, free-form human notes,
    # WAV names or raw per-chirp geometric differences.
    print("P43E_GEOMETRY: "+json.dumps({
        "status":summary["status"],
        "cases":summary["review_cases"],
        "wavs":summary["source_calibration_wavs"],
        "v4_status_counts":summary["v4_status_counts"],
        "human_freq_start":summary["geometry"]["flagged_frequency_start_cases"],
        "usable_flagged_start":summary["geometry"]["flagged_start_with_start_and_middle_overlap"],
        "ratio_2_to_1_candidates":summary["geometry"]["flagged_start_ratio_compatible_with_2_to_1"],
        "localized_start_candidates":summary["geometry"]["flagged_start_localized_offset_compatible"],
        "late_start_candidates":summary["geometry"]["flagged_start_v4_starts_after_manual"],
    },separators=(",",":"),ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
