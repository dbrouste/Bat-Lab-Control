"""P4.3h read-only: spatially paired crest strength across chirp time regions.

A high-energy V4 ridge is not proof of a physically correct trajectory.
Use exact frozen P4.3b pairs, one 512-point Hann STFT per pair, and compare
manual/V4 ridge power at IDENTICAL times in beginning, middle and end.
Only the five calibration WAV copies are read; P3 is never touched.
"""
from __future__ import annotations
import argparse
import csv
import json
import statistics
from collections import Counter
from pathlib import Path

from scripts.p43a_review_audit import require, sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, latest_decisions, read_csv, safe_project_path,
    validate_report_input,
)
from scripts.p43e_v4_start_geometry import _track, _interpolate, SAMPLE_FRACTIONS
from scripts.p43f_v4_start_acoustic import (
    _load_frozen_pair, _read_around_pair, spectrogram_window, local_power_db,
    DISTINGUISHABLE_SEPARATION_KHZ, EVIDENCE_MARGIN_DB, MIN_OBSERVATIONS,
)

REGIONS = ("start", "middle", "end")
FIELDNAMES = (
    "case_id", "wav_group", "human_freq_start_flag",
    "start_status", "middle_status", "end_status",
    "start_samples", "middle_samples", "end_samples",
    "start_manual_minus_v4_db", "middle_manual_minus_v4_db",
    "end_manual_minus_v4_db", "regional_pattern",
)


def region_support(manual_raw, v4_raw, f, t, magnitude):
    """Report observed separated paired crests; never extrapolate missing V4.

    The global manual timeline defines the three fixed regions. Samples
    <3 kHz apart are not independent evidence and are excluded.
    """
    manual = _track(manual_raw, "manual")
    v4 = _track(v4_raw, "v4")
    duration = manual[-1][0] - manual[0][0]
    result = {}
    for region in REGIONS:
        differences = []
        for fraction in SAMPLE_FRACTIONS[region]:
            time_ms = manual[0][0] + fraction * duration
            mf = _interpolate(manual, time_ms)
            af = _interpolate(v4, time_ms)
            if mf is None or af is None or abs(mf-af) < DISTINGUISHABLE_SEPARATION_KHZ:
                continue
            m = local_power_db(f, t, magnitude, time_ms, mf)
            a = local_power_db(f, t, magnitude, time_ms, af)
            if m is not None and a is not None:
                differences.append(m[0] - a[0])
        median = round(statistics.median(differences), 6) if differences else None
        if len(differences) < MIN_OBSERVATIONS:
            status = "insufficient"
        elif median <= -EVIDENCE_MARGIN_DB:
            status = "v4_brighter"
        elif median >= EVIDENCE_MARGIN_DB:
            status = "manual_brighter"
        else:
            status = "similar"
        result[region] = {"samples": len(differences),
                          "median_manual_minus_v4_db": median, "status": status}
    return result


def pattern_for_regions(regions):
    statuses = tuple(regions[r]["status"] for r in REGIONS)
    if statuses[0] == "v4_brighter" and statuses[1] in ("similar", "manual_brighter"):
        return "v4_start_brightness_not_persistent"
    if all(s == "v4_brighter" for s in statuses):
        return "v4_brighter_all_regions"
    if statuses[0] == "v4_brighter" and any(s == "insufficient" for s in statuses[1:]):
        return "v4_start_brightness_later_unresolved"
    if all(s == "insufficient" for s in statuses):
        return "no_separated_region_evidence"
    return "mixed_or_other"


def summarize(rows):
    marked = [r for r in rows if r["human_freq_start_flag"]]
    require(len(rows) == 20 and len({r["case_id"] for r in rows}) == 20,
            "expected exactly 20 frozen paired cases")
    require(len(marked) == 12, "expected twelve human start frequency flags")
    return dict(sorted(Counter(r["regional_pattern"] for r in marked).items()))


def analyze(project):
    import soundfile as sf

    project = Path(project).resolve()
    cases, wavs = validate_report_input(project)
    decisions = latest_decisions(read_csv(project / "human_decisions.csv", BASE_COLUMNS), cases)
    workspace = project / "analyser_workspace"
    manifest = read_csv(workspace / "manifest.csv",
                        ("partition", "dataset_wav", "dataset_json",
                         "wav_sha256", "json_sha256"))
    by_wav = {r["dataset_wav"]: r for r in manifest}
    require(set(by_wav) == set(wavs) and len(wavs) == 5,
            "frozen calibration WAV membership mismatch")
    output = []
    for group_index, wav in enumerate(sorted(wavs), 1):
        wav_path = safe_project_path(workspace, wav)
        require(sha256(wav_path) == by_wav[wav]["wav_sha256"],
                "frozen calibration WAV hash mismatch")
        with sf.SoundFile(wav_path) as audio:
            for case_id in sorted(wavs[wav]):
                manual, auto = _load_frozen_pair(project, cases[case_id], by_wav)
                y, fs, origin = _read_around_pair(audio, manual, auto)
                f, t, magnitude = spectrogram_window(y, fs, origin)
                regions = region_support(manual, auto, f, t, magnitude)
                flag = "freq_start" in (
                    decisions[case_id].get("v4_tracking_flags") or "").split("|")
                output.append({
                    "case_id": case_id, "wav_group": f"W{group_index:02d}",
                    "human_freq_start_flag": flag,
                    **{f"{r}_status": regions[r]["status"] for r in REGIONS},
                    **{f"{r}_samples": regions[r]["samples"] for r in REGIONS},
                    **{f"{r}_manual_minus_v4_db":
                       regions[r]["median_manual_minus_v4_db"] for r in REGIONS},
                    "regional_pattern": pattern_for_regions(regions),
                })
    counts = summarize(output)
    summary = {
        "schema_version": 1,
        "status": "p43h_regional_crest_support_descriptive_only",
        "review_cases": 20, "source_calibration_wavs": 5,
        "human_flagged_start_cases": 12,
        "decision_csv_sha256": sha256(project / "human_decisions.csv"),
        "patterns_among_flagged": counts,
        "method": {
            "fft_size": 512, "stft_window": "hann", "hop_samples": 64,
            "paired_at_same_times": True, "three_fixed_manual_time_regions": True,
            "no_parameter_selection": True,
        },
        "limitations": [
            "A brighter ridge is not proof of the biological fundamental.",
            "Time-region comparisons can be unresolved if tracks do not overlap.",
            "FFT brightness is biased by smearing and nearby overlapping calls.",
            "Twenty selected positives in five WAVs are neither independent validation nor a false-positive benchmark.",
            "No detector or scoring changes are proposed by this descriptive report.",
        ],
        "review_modified": False, "v4_modified": False,
        "p3_opened": False, "scientific_merge_authorized": False,
    }
    return summary, output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    project, output = args.project.resolve(), args.output.resolve()
    require(not output.exists() and not output.is_relative_to(project)
            and not project.is_relative_to(output),
            "P4.3h output must be fresh and separate from reviewed originals")
    summary, rows = analyze(project)
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    with (output / "regional_crest_support.csv").open(
            "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDNAMES, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    print("P43H_REGIONAL_SUPPORT: " + json.dumps(
        {"review_cases": 20, "human_flagged_start_cases": 12,
         "patterns": summary["patterns_among_flagged"]},
        ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
