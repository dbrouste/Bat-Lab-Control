"""P4.3g: sensitivity of the P4.3f *acoustic support* to Hann STFT width.

Tests only 256/512/1024-pt windows (1/8 hop) on the exact same copied
calibration WAV samples, human labels and V4/manual paired trajectories.
No model selection, automatic relabeling, tuning to P3, or V4 change.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from scripts.p43a_review_audit import require, sha256
from scripts.p43d_v4_review_report import (
    validate_report_input, latest_decisions, BASE_COLUMNS, read_csv,
    safe_project_path,
)
from scripts.p43f_v4_start_acoustic import (
    analyze as analyze_f, _load_frozen_pair, _read_around_pair,
    support_on_paired_start,
)

WINDOWS = (256, 512, 1024)
ALLOWED_DIRECTIONS = (
    "manual_local_energy_stronger", "v4_local_energy_stronger",
    "similar_local_energy", "insufficient_separated_start_samples",
)
COLUMNS = (
    "case_id", "wav_group", "is_human_freq_start_error",
    "direction_256", "direction_512", "direction_1024",
    "comparable_samples_256", "comparable_samples_512",
    "comparable_samples_1024",
    "median_manual_minus_v4_db_256", "median_manual_minus_v4_db_512",
    "median_manual_minus_v4_db_1024",
    "direction_stability",
)


def summarize_stability(records, *, expected_flagged=12):
    marked=[r for r in records if r["is_human_freq_start_error"]]
    require(len(marked)==expected_flagged,
            "expected exact human initial-frequency case count")
    counts={str(n):Counter() for n in WINDOWS}
    stable=Counter()
    for row in marked:
        directions=tuple(row[f"direction_{n}"] for n in WINDOWS)
        require(all(x in ALLOWED_DIRECTIONS for x in directions),
                "unrecognized STFT evidence status")
        for n,d in zip(WINDOWS,directions):
            counts[str(n)][d]+=1
        stable[row["direction_stability"]]+=1
    return {
        "human_flagged_start_cases":len(marked),
        "energy_directions_by_fft":{k:dict(sorted(v.items()))
                                    for k,v in counts.items()},
        "stability_counts":dict(sorted(stable.items())),
        "stable_v4_stronger_all_windows":stable["v4_local_energy_stronger_all_windows"],
        "stable_manual_stronger_all_windows":stable["manual_local_energy_stronger_all_windows"],
        "unstable_or_inconclusive_cases": (
            stable["changed_direction_or_inconclusive"]),
        "cases_with_cross_window_disagreement":[r["case_id"] for r in marked
            if r["direction_stability"]=="changed_direction_or_inconclusive"],
    }


def classification_across_windows(directions):
    require(len(directions)==3 and
            all(d in ALLOWED_DIRECTIONS for d in directions),
            "three valid energy classifications required")
    if len(set(directions)) == 1 and directions[0] != "insufficient_separated_start_samples":
        return directions[0]+"_all_windows"
    return "changed_direction_or_inconclusive"


def analyze(project, *, expected_flagged_start=12):
    import soundfile as sf

    project=Path(project).resolve()
    p43f_summary,base=analyze_f(project)
    cases,wavs=validate_report_input(project)
    decisions=latest_decisions(read_csv(project/"human_decisions.csv",BASE_COLUMNS),cases)
    manifest=read_csv(project/"analyser_workspace"/"manifest.csv",
                      ("partition","dataset_wav","dataset_json",
                       "wav_sha256","json_sha256"))
    by_wav={r["dataset_wav"]:r for r in manifest}
    require(set(by_wav)==set(wavs),"frozen calibration WAV membership mismatch")
    baseline={r["case_id"]:r for r in base}
    require(len(baseline)==20 and p43f_summary["review_cases"]==20,
            "P4.3f baseline missing")
    records=[]
    for group_index,wav in enumerate(sorted(wavs),1):
        path=safe_project_path(project/"analyser_workspace",wav)
        require(sha256(path)==by_wav[wav]["wav_sha256"],
                "WAV changed since frozen P4.3b paired export")
        with sf.SoundFile(path) as audio:
            for key in sorted(wavs[wav]):
                case=cases[key]
                manual,auto=_load_frozen_pair(project,case,by_wav)
                y,sr,start=_read_around_pair(audio,manual,auto)
                baseline_row=baseline[key]
                evaluations={
                    512:{
                        "acoustic_evidence_direction":baseline_row[
                            "acoustic_evidence_direction"],
                        "distinct_frequency_samples":baseline_row[
                            "distinct_frequency_samples"],
                        "median_manual_minus_v4_local_power_db":baseline_row[
                            "median_manual_minus_v4_local_power_db"],
                    }
                }
                for n in (256,1024):
                    evaluations[n]=support_on_paired_start(
                        manual,auto,y,sr,start,fft_size=n,hop_size=n//8)
                directions=[evaluations[n]["acoustic_evidence_direction"]
                            for n in WINDOWS]
                records.append({
                    "case_id":key,
                    "wav_group":f"W{group_index:02d}",
                    "is_human_freq_start_error":
                        "freq_start" in (decisions[key].get("v4_tracking_flags") or "").split("|"),
                    **{f"direction_{n}":
                       evaluations[n]["acoustic_evidence_direction"] for n in WINDOWS},
                    **{f"comparable_samples_{n}":
                       evaluations[n]["distinct_frequency_samples"] for n in WINDOWS},
                    **{f"median_manual_minus_v4_db_{n}":
                       evaluations[n]["median_manual_minus_v4_local_power_db"]
                       for n in WINDOWS},
                    "direction_stability":classification_across_windows(directions),
                })
    require(len(records)==20 and len({r["case_id"] for r in records})==20,
            "unexpected number of acoustic sensitivity cases")
    summary={
        "schema_version":1,
        "status":"p43g_v4_acoustic_window_sensitivity_descriptive_only",
        "review_cases":20,
        "source_calibration_wavs":5,
        "decision_csv_sha256":sha256(project/"human_decisions.csv"),
        "source_p43f_directions":p43f_summary["evidence_direction_among_flagged"],
        "method":{
            "fft_window":"Hann",
            "fft_sizes":list(WINDOWS),
            "hop_relative_to_fft":0.125,
            "same_frozen_audio_samples":True,
            "same_manual_and_v4_trajectories":True,
            "same_human_decision_labels":True,
            "no_parameter_selection":True,
        },
        **summarize_stability(records,expected_flagged=expected_flagged_start),
        "limitations":[
            "Agreement across three STFT windows increases descriptive robustness but does not prove either curve follows the physical fundamental.",
            "V4/local energy dominance can be due to a different ridge, echo, harmonic, or window-smearing; not a correctness label.",
            "Only 20 selected positive tracks clustered into five calibration WAVs, not independent data.",
            "No negative no_chirp benchmark or full recall/false-positive measure performed.",
            "Existing human decisions remain unchanged; no V4 tuning, production promotion or P3 access.",
        ],
        "review_modified":False,
        "v4_modified":False,
        "p3_opened":False,
        "scientific_merge_authorized":False,
    }
    return summary, records


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--project",type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args()
    project=args.project.resolve()
    output=args.output.resolve()
    require(not output.exists() and not output.is_relative_to(project)
            and not project.is_relative_to(output),
            "P4.3g output must be new and outside source review")
    report,rows=analyze(project)
    output.mkdir(parents=True,exist_ok=False)
    (output/"summary.json").write_text(json.dumps(
        report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    with (output/"window_sensitivity.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=COLUMNS,extrasaction="raise")
        w.writeheader()
        w.writerows(rows)
    (output/"summary.md").write_text(
        "# P4.3g — Sensibilité à la fenêtre de la preuve acoustique de début V4\n\n"
        + json.dumps(report["energy_directions_by_fft"],indent=2,ensure_ascii=False)
        + "\n\n"
        + json.dumps(report["stability_counts"],indent=2,ensure_ascii=False)
        + "\n\nAttention : trois fenêtres concordantes ne prouvent pas la fondamentale.\n",
        encoding="utf-8")
    print("P43G_SENSITIVITY: "+json.dumps({
        "status":report["status"],
        "review_cases":report["review_cases"],
        "human_start_flags":report["human_flagged_start_cases"],
        "directions":report["energy_directions_by_fft"],
        "stability":report["stability_counts"],
    },ensure_ascii=False,separators=(",",":")),flush=True)


if __name__=="__main__":
    main()
