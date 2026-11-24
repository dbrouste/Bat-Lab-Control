"""P4.3f: read-only acoustic ridge evidence for V4 start-frequency failures.

This is NOT a new detector or a proof of the correct fundamental.
At matched times on two pinned trajectories we measure relative local STFT
energy around the drawn frequencies, and contrast them with a robust
same-frame noise floor. Only frozen copied WAVs from five calibration
recordings may be opened; the sealed P3 test stays untouched.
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
    BASE_COLUMNS, latest_decisions, canonical_flags, safe_project_path,
    validate_report_input,
)
from scripts.p43e_v4_start_geometry import (
    _track, _interpolate, SAMPLE_FRACTIONS, paired_case_geometry,
    track_geometry,
)

FFT_SIZE = 512
HOP_SIZE = 64
HALF_BAND_KHZ = 1.5
DISTINGUISHABLE_SEPARATION_KHZ = 3.0
EVIDENCE_MARGIN_DB = 3.0
MIN_OBSERVATIONS = 3
OUTPUT_FIELDS = (
    "case_id", "wav_group", "v4_status", "v4_flags",
    "geometry_start_offset_khz", "geometry_start_ratio",
    "same_time_samples", "distinct_frequency_samples",
    "median_manual_local_contrast_db", "median_v4_local_contrast_db",
    "median_manual_minus_v4_local_power_db",
    "manual_power_higher_sample_count", "v4_power_higher_sample_count",
    "tied_power_sample_count", "acoustic_evidence_direction",
    "max_audio_time_gap_ms", "sample_rate_hz",
)


def _db(v):
    return 20.0 * math.log10(max(float(v), 1e-12))


def spectrogram_window(y, fs, absolute_start_s, *, fft_size=FFT_SIZE, hop_size=HOP_SIZE):
    """Hann STFT, fixed 512-pt window and 64-sample hop, no zero padding.

    Frames are not extrapolated outside their actual audio boundaries.
    """
    import numpy as np
    from scipy import signal

    require(fs >= 2 * 150000 and fs <= 2000000,
            "sample rate does not resolve supported ultrasonic analysis band")
    require(fft_size in (256, 512, 1024) and hop_size == fft_size // 8,
            "unsupported fixed-window sensitivity setting")
    require(isinstance(y, np.ndarray) and y.ndim == 1,
            "expected clipped mono audio vector")
    require(len(y) >= fft_size and np.isfinite(y).all(),
            "short/nonfinite acoustic window")
    f, t, z = signal.stft(
        y, fs=fs, window="hann", nperseg=fft_size,
        noverlap=fft_size-hop_size, nfft=fft_size, boundary=None,
        padded=False, scaling="spectrum")
    require(z.shape[1] >= 1, "empty STFT")
    return f, t + absolute_start_s, abs(z)


def _nearest_index(values, value):
    import numpy as np
    right = int(np.searchsorted(values, value))
    return min((max(right-1,0), min(right,len(values)-1)),
               key=lambda i: abs(float(values[i])-value))


def local_power_db(freq_hz, frame_times, magnitude, t_ms, f_khz):
    """Local STFT crest peak and same-frame robust background estimate.

    Must not report any STFT value if target time/frequency is outside
    the observed positive-frequency band. This is only acoustic support,
    not proof the curve follows the correct call.
    """
    import numpy as np
    t_s = t_ms / 1000
    if (not 0 < f_khz*1000 < freq_hz[-1] or
            t_s < frame_times[0] or t_s > frame_times[-1]):
        return None
    frame = _nearest_index(frame_times, t_s)
    f0 = f_khz*1000
    selected = np.flatnonzero(
        (freq_hz >= f0-HALF_BAND_KHZ*1000) &
        (freq_hz <= f0+HALF_BAND_KHZ*1000))
    background = np.flatnonzero(
        (freq_hz >= 20000) &
        (freq_hz <= min(150000, freq_hz[-1])))
    if not len(selected) or len(background) < 5:
        return None
    peak = float(np.max(magnitude[selected, frame]))
    floor = float(np.median(magnitude[background, frame]))
    return _db(peak), _db(peak)-_db(floor), abs(float(frame_times[frame])-t_s)*1000


def support_on_paired_start(manual_raw, auto_raw, window_samples, fs, absolute_start_s,
                            *, fft_size=FFT_SIZE, hop_size=HOP_SIZE):
    """Compare samples at IDENTICAL times along the manual first-quarter span.

    Only observations with >=3kHz frequency separation are suitable for
    relative crest evidence; nearby frequencies share FFT response and
    are explicitly classed as unresolved rather than 'manual correct'.
    """
    import numpy as np

    manual, auto = _track(manual_raw, "manual"), _track(auto_raw, "v4")
    f, t, magnitude = spectrogram_window(
        window_samples, fs, absolute_start_s, fft_size=fft_size, hop_size=hop_size)
    duration = manual[-1][0]-manual[0][0]
    diffs, manual_contrast, auto_contrast, gaps = [], [], [], []
    total, indistinguishable, favors_manual, favors_auto, tied = 0,0,0,0,0
    for frac in SAMPLE_FRACTIONS["start"]:
        t_ms = manual[0][0]+frac*duration
        f_manual = _interpolate(manual,t_ms)
        f_auto = _interpolate(auto,t_ms)
        if f_manual is None or f_auto is None:
            continue
        m = local_power_db(f,t,magnitude,t_ms,f_manual)
        a = local_power_db(f,t,magnitude,t_ms,f_auto)
        if m is None or a is None:
            continue
        total += 1
        gaps.append(max(m[2],a[2]))
        if abs(f_manual-f_auto) < DISTINGUISHABLE_SEPARATION_KHZ:
            indistinguishable += 1
            continue
        diff = m[0]-a[0]
        diffs.append(diff)
        manual_contrast.append(m[1])
        auto_contrast.append(a[1])
        if diff >= EVIDENCE_MARGIN_DB:
            favors_manual += 1
        elif diff <= -EVIDENCE_MARGIN_DB:
            favors_auto += 1
        else:
            tied += 1
    med = (round(statistics.median(diffs), 6) if diffs else None)
    if len(diffs) < MIN_OBSERVATIONS:
        direction = "insufficient_separated_start_samples"
    elif med >= EVIDENCE_MARGIN_DB:
        direction = "manual_local_energy_stronger"
    elif med <= -EVIDENCE_MARGIN_DB:
        direction = "v4_local_energy_stronger"
    else:
        direction = "similar_local_energy"
    return {
        "same_time_samples": total,
        "distinct_frequency_samples": len(diffs),
        "median_manual_local_contrast_db": (
            round(statistics.median(manual_contrast),6) if manual_contrast else None),
        "median_v4_local_contrast_db": (
            round(statistics.median(auto_contrast),6) if auto_contrast else None),
        "median_manual_minus_v4_local_power_db": med,
        "manual_power_higher_sample_count":favors_manual,
        "v4_power_higher_sample_count":favors_auto,
        "tied_power_sample_count":tied,
        "acoustic_evidence_direction":direction,
        "max_audio_time_gap_ms":round(max(gaps),6) if gaps else None,
    }


def _load_frozen_pair(project, case, manifest_by_wav):
    workspace = project/"analyser_workspace"
    record = manifest_by_wav[case["workspace_wav"]]
    snap = safe_project_path(workspace,record["dataset_json"])
    require(sha256(snap)==record["json_sha256"],
            "paired evidence snapshot changed")
    doc = json.loads(snap.read_text(encoding="utf-8-sig"))
    filename = Path(case["workspace_wav"]).name
    chirps = doc.get("files",{}).get(filename,{}).get("chirps")
    require(isinstance(chirps,list),"missing frozen paired chirp list")
    manual = [c for c in chirps if str(c.get("chirp_id")) ==
              str(case["manual_chirp_id"])]
    auto = [c for c in chirps if str(c.get("chirp_id")) ==
            str(case["paired_v4_chirp_id"])]
    require(len(manual)==len(auto)==1
            and manual[0].get("source")=="manual"
            and manual[0].get("status")=="validated"
            and auto[0].get("source")=="automatic"
            and auto[0].get("status")=="draft"
            and auto[0].get("review_pair_case_id")==case["case_id"]
            and auto[0].get("review_only_predicted_v4_trajectory") is True
            and auto[0].get("not_manually_validated") is True
            and auto[0].get("not_a_ground_truth_chirp") is True
            and str(auto[0].get("matched_manual_chirp_id")) ==
                str(case["manual_chirp_id"])
            and int(auto[0].get("original_v4_candidate_index")) ==
                int(case["original_v4_candidate_index"]),
            "pinned manual/V4 pairing compromised")
    return manual[0],auto[0]


def _read_around_pair(audio, manual, auto):
    """Read at most ~2 seconds around paired curves, never full WAV in memory."""
    import numpy as np

    m, a = _track(manual,"manual"),_track(auto,"v4")
    lo = max(0.0,min(m[0][0],a[0][0])/1000-0.004)
    hi = max(m[-1][0],a[-1][0])/1000+0.004
    require(0 < hi-lo <= 2.0, "paired audio window outside safe bounds")
    sr = int(audio.samplerate)
    start = max(0,int(math.floor(lo*sr)))
    stop = min(int(audio.frames),int(math.ceil(hi*sr)))
    require(stop-start >= FFT_SIZE and start < int(audio.frames),
            "audio too short to analyze paired track")
    audio.seek(start)
    y = audio.read(stop-start, dtype="float64", always_2d=True)
    require(y.shape[0] == stop-start and y.ndim==2 and y.shape[1]>=1,
            "incomplete WAV window")
    y = np.mean(y,axis=1)
    return y,sr,start/sr


def analyze(project):
    """Return summary and per-case acoustic evidence without writing inputs."""
    import soundfile as sf

    project=Path(project).resolve()
    cases,wavs=validate_report_input(project)
    rows=read_csv(project/"human_decisions.csv",BASE_COLUMNS)
    latest=latest_decisions(rows,cases)
    require(all(latest[k].get("v4_tracking_status") in
                ("correct","issues","undetermined") for k in cases),
            "P4.3f requires 20 completed V4 assessments")
    workspace=project/"analyser_workspace"
    manifest=read_csv(workspace/"manifest.csv",
                      ("partition","dataset_wav","dataset_json","wav_sha256","json_sha256"))
    by_wav={r["dataset_wav"]:r for r in manifest}
    require(set(wavs)==set(by_wav),"P4.3f calibration identity mismatch")
    output=[]
    for i,wav in enumerate(sorted(wavs),1):
        source = safe_project_path(workspace,wav)
        require(sha256(source) == by_wav[wav]["wav_sha256"],
                "frozen calibration WAV bytes have changed")
        with sf.SoundFile(source) as audio:
            for key in sorted(wavs[wav]):
                case=cases[key]
                decision=latest[key]
                manual,auto=_load_frozen_pair(project,case,by_wav)
                geometry=track_geometry(manual,auto)
                y,sr,origin=_read_around_pair(audio,manual,auto)
                evidence=support_on_paired_start(manual,auto,y,sr,origin)
                flags=canonical_flags(decision["v4_tracking_status"],
                                      decision.get("v4_tracking_flags"),
                                      decision.get("v4_tracking_other"))
                output.append({
                    "case_id":key,"wav_group":f"W{i:02d}",
                    "v4_status":decision["v4_tracking_status"],
                    "v4_flags":"|".join(flags),
                    "geometry_start_offset_khz":geometry["signed_start_offset_khz"],
                    "geometry_start_ratio":geometry["start_v4_to_manual_frequency_ratio"],
                    **evidence,
                    "sample_rate_hz":sr,
                })
    require(len(output)==20 and len({r["case_id"] for r in output})==20,
            "acoustic evidence case count mismatch")
    marked=[r for r in output if "freq_start" in r["v4_flags"].split("|")]
    direction_counts=Counter(r["acoustic_evidence_direction"] for r in marked)
    wav_groups=defaultdict(list)
    for r in marked:
        wav_groups[r["wav_group"]].append(r)
    return {
        "schema_version":1,
        "status":"p43f_v4_start_acoustic_support_descriptive_only",
        "source_review_run":"45084468299",
        "review_cases":20,
        "source_calibration_wavs":5,
        "decision_csv_sha256":sha256(project/"human_decisions.csv"),
        "human_start_frequency_flags":len(marked),
        "evidence_direction_among_flagged":dict(sorted(direction_counts.items())),
        "flagged_start_distinct_frequency_evidence_count":sum(
            r["distinct_frequency_samples"]>=MIN_OBSERVATIONS for r in marked),
        "flagged_start_insufficient_evidence_count":direction_counts.get(
            "insufficient_separated_start_samples",0),
        "anonymized_cluster_summary":[{
            "wav_group":group,
            "start_flagged":len(entries),
            "manual_energy_stronger":sum(
                x["acoustic_evidence_direction"]=="manual_local_energy_stronger"
                for x in entries),
            "v4_energy_stronger":sum(
                x["acoustic_evidence_direction"]=="v4_local_energy_stronger"
                for x in entries),
        } for group,entries in sorted(wav_groups.items())],
        "method": {
            "stft_window":"hann","fft_size":FFT_SIZE,
            "hop_samples":HOP_SIZE,"local_half_band_khz":HALF_BAND_KHZ,
            "frequency_separation_min_khz":DISTINGUISHABLE_SEPARATION_KHZ,
            "margin_db":EVIDENCE_MARGIN_DB,
            "minimum_distinct_start_samples":MIN_OBSERVATIONS,
        },
        "interpretation_constraints":[
            "Hann spectral power at two proposed frequencies does not identify fundamental or harmonic by itself.",
            "STFT time support is finite; peaks can smear between adjacent rapid chirps.",
            "Both traces can be acoustically supported, or neither; median relative power does not determine correct species labels.",
            "Evidence is conditional on 20 manually matched positives from five calibration WAVs; it is not independent validation.",
            "Frequency bins closer than 3 kHz are treated as indistinguishable, not false evidence.",
            "Human error flags are used as strata, not rewritten or automatically adjudicated.",
            "No new V4 tracker or threshold has been selected; P3 remains unopened.",
        ],
        "source_review_modified":False,
        "detector_v4_changed":False,
        "p3_independent_test_opened":False,
        "scientific_merge_authorized":False,
    },output


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--project",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    project=args.project.resolve()
    output=args.output.resolve()
    require(not output.exists() and not output.is_relative_to(project)
            and not project.is_relative_to(output),
            "P4.3f report must be new and separate from review project")
    report,records=analyze(project)
    output.mkdir(parents=True,exist_ok=False)
    (output/"summary.json").write_text(
        json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",
        encoding="utf-8")
    with (output/"paired_acoustic_evidence.csv").open(
            "w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=OUTPUT_FIELDS,extrasaction="raise")
        writer.writeheader()
        writer.writerows(records)
    # Human-facing local text report; no user free-form notes are copied.
    report_lines=[
        "# P4.3f — Évidence spectrale des écarts au début de V4",
        "",
        f"{len(records)} paires appariées / 5 WAV de calibration.",
        "",
        f"Défauts de fréquence au début cochés : {report['human_start_frequency_flags']}",
        "",
        "L'énergie locale autour de chaque courbe est comparée à TEMPS IDENTIQUE.",
        "Cela ne constitue pas une preuve de fondamentale/harmonique.",
        "",
    ]
    for k,v in report["evidence_direction_among_flagged"].items():
        report_lines.append(f"- {k}: {v}")
    (output/"summary.md").write_text("\n".join(report_lines)+"\n",
                                     encoding="utf-8")
    print("P43F_ACOUSTIC: "+json.dumps({
        "status":report["status"],
        "cases":report["review_cases"],
        "flagged_start":report["human_start_frequency_flags"],
        "directions":report["evidence_direction_among_flagged"],
        "distinct_sample_cases":report[
            "flagged_start_distinct_frequency_evidence_count"],
    },ensure_ascii=False,separators=(",",":")),flush=True)


if __name__=="__main__":
    main()
