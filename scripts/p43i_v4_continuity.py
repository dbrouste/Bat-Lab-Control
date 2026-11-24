"""P4.3i: read-only trajectory coherence evidence on frozen P4.3b calibration WAVs.

Measure whether each manually/V4 drawn ridge is acoustically supported over
successive *observed* time locations, not whether a bright crest is fundamental.
No detector runs, curve corrections, train/test leakage or parameter tuning.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

from scripts.p43a_review_audit import require, sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, latest_decisions, read_csv, safe_project_path,
    validate_report_input,
)
from scripts.p43e_v4_start_geometry import _track, _interpolate
from scripts.p43f_v4_start_acoustic import (
    _load_frozen_pair, _read_around_pair, spectrogram_window, local_power_db,
)

COLUMNS = (
    "case_id", "wav_group", "human_freq_start_flag",
    "manual_start_supported_fraction", "v4_start_supported_fraction",
    "manual_middle_supported_fraction", "v4_middle_supported_fraction",
    "manual_end_supported_fraction", "v4_end_supported_fraction",
    "manual_longest_supported_run", "v4_longest_supported_run",
    "start_support_difference_v4_minus_manual", "interpretation",
)
REGIONS = ("start", "middle", "end")
# Fixed a priori for descriptive analysis. Not selection of detector thresholds.
MIN_CONTRAST_DB = 6.0
SAMPLES_PER_REGION = 13


def longest_run(flags):
    longest = current = 0
    for supported in flags:
        current = current + 1 if supported else 0
        longest = max(longest, current)
    return longest


def track_support(track_raw, f, t, magnitude):
    """13 fixed samples per temporal third, never extrapolate a ridge."""
    points = _track(track_raw, "observed track")
    duration = points[-1][0] - points[0][0]
    require(duration > 0, "positive track duration needed")
    rows = {}
    all_flags = []
    for idx, region in enumerate(REGIONS):
        measurements = []
        for i in range(SAMPLES_PER_REGION):
            fraction = (idx + (i + 0.5) / SAMPLES_PER_REGION) / 3
            time_ms = points[0][0] + fraction * duration
            freq = _interpolate(points, time_ms)
            measured = local_power_db(f, t, magnitude, time_ms, freq)
            # Missing acoustic observations are explicitly excluded.
            if measured is None:
                measurements.append(None)
            else:
                measurements.append(bool(measured[1] >= MIN_CONTRAST_DB))
        valid = [x for x in measurements if x is not None]
        rows[region] = {
            "observed": len(valid),
            "fraction": round(sum(valid) / len(valid), 6) if valid else None,
        }
        all_flags.extend(measurements)
    # Missing windows interrupt continuity; do not join separated intervals.
    return rows, longest_run([x is True for x in all_flags])


def interpret(manual, auto):
    m = manual["start"]["fraction"]
    a = auto["start"]["fraction"]
    if m is None or a is None:
        return "unresolved"
    delta = a - m
    if delta >= 0.25:
        return "v4_start_more_supported"
    if delta <= -0.25:
        return "manual_start_more_supported"
    return "similar_start_support"


def analyze(project):
    import soundfile as sf
    project = Path(project).resolve()
    cases, wavs = validate_report_input(project)
    decisions = latest_decisions(read_csv(project / "human_decisions.csv", BASE_COLUMNS), cases)
    workspace = project / "analyser_workspace"
    manifest = read_csv(workspace / "manifest.csv",
        ("partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256"))
    by_wav = {r["dataset_wav"]: r for r in manifest}
    require(len(wavs) == 5 and set(wavs) == set(by_wav), "unexpected frozen WAV cohort")
    rows = []
    for group_index, wav in enumerate(sorted(wavs), 1):
        path = safe_project_path(workspace, wav)
        require(sha256(path) == by_wav[wav]["wav_sha256"], "WAV fingerprint changed")
        with sf.SoundFile(path) as audio:
            for key in sorted(wavs[wav]):
                manual, auto = _load_frozen_pair(project, cases[key], by_wav)
                y, sr, origin = _read_around_pair(audio, manual, auto)
                freq, times, mag = spectrogram_window(y, sr, origin)
                m, mrun = track_support(manual, freq, times, mag)
                a, arun = track_support(auto, freq, times, mag)
                is_flagged = "freq_start" in (
                    decisions[key].get("v4_tracking_flags") or "").split("|")
                ms = m["start"]["fraction"]
                av = a["start"]["fraction"]
                rows.append({
                    "case_id": key, "wav_group": f"W{group_index:02d}",
                    "human_freq_start_flag": is_flagged,
                    **{f"manual_{r}_supported_fraction": m[r]["fraction"] for r in REGIONS},
                    **{f"v4_{r}_supported_fraction": a[r]["fraction"] for r in REGIONS},
                    "manual_longest_supported_run": mrun,
                    "v4_longest_supported_run": arun,
                    "start_support_difference_v4_minus_manual": (
                        round(av - ms, 6) if av is not None and ms is not None else None),
                    "interpretation": interpret(m, a),
                })
    require(len(rows) == 20 and len({r["case_id"] for r in rows}) == 20,
            "frozen case cardinality mismatch")
    flagged = [r for r in rows if r["human_freq_start_flag"]]
    require(len(flagged) == 12, "review human flags changed")
    summary = {
        "schema_version": 1,
        "status": "p43i_continuity_descriptive_only",
        "review_cases": 20, "source_calibration_wavs": 5,
        "human_start_flags": 12,
        "decision_csv_sha256": sha256(project / "human_decisions.csv"),
        "interpretations_among_flagged": dict(sorted(
            Counter(row["interpretation"] for row in flagged).items())),
        "method": {
            "window": "hann", "fft_size": 512, "hop_samples": 64,
            "samples_per_time_region": SAMPLES_PER_REGION,
            "acoustic_local_contrast_db": MIN_CONTRAST_DB,
            "fixed_before_analysis": True, "no_parameter_selection": True,
        },
        "limits": [
            "A loud contiguous ridge can still be an echo, interference or harmonic.",
            "V4 and manual durations differ; regional coverage is within each own track, not a paired-time superiority test.",
            "Contiguous discrete samples are a diagnostic proxy, not physical chirp continuity.",
            "The 20 reviewed chirps are selected and clustered in only five calibration WAVs.",
            "No-chirp false-positive/recall metrics were not evaluated; no detector modification.",
        ],
        "p3_opened": False, "v4_modified": False,
        "review_modified": False, "scientific_merge_authorized": False,
    }
    return summary, rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    project, output = args.project.resolve(), args.output.resolve()
    require(not output.exists() and not output.is_relative_to(project)
            and not project.is_relative_to(output),
            "P4.3i results must be outside source review, in a new path")
    report, rows = analyze(project)
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8")
    with (output / "continuity.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    print("P43I_CONTINUITY: " + json.dumps(
        {"cases": 20, "human_start_flags": 12,
         "counts": report["interpretations_among_flagged"]},
        ensure_ascii=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
