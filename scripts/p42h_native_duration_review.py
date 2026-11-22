"""P4.2h: native, self-contained Bat Acoustic Analyser project for P4.2g review.

The importer expects the existing audited scientific_error_review_v1 workspace:
- only calibration WAV snapshots are COPIED into a NEW workspace;
- original WAV/JSON and the frozen P3 test are NEVER opened for writing;
- candidate IDs are resolved by recomputing pinned V4 candidates and tracking
  only queued calibration recordings. Predicted geometry is replayed exactly;
- negative draft trajectories are NOT annotation truth, labels remain blank.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import os
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from scripts.p30_freeze_inventory import (
    DETECTOR_SHA, MANIFEST_SHA, require, read_json, sha256,
    safe_calibration_relpath,
)
from scripts.p42c_paired_features import LAB_SHA, discover_calibration_annotations
from scripts.p42d_feature_compare import SOURCE_RUN as P42C_RUN
from scripts.p42g_duration_shadow_review import (
    P42E_RUN, duration_filter,
)
from scripts.p42d_feature_compare import compare as validate_features, read_table

P42G_RUN = "45011063043"
QUEUE = "duration_p42g"
FIELDS = (
    "signal_classification", "annotation_assessment", "confidence", "notes",
    "reviewer", "reviewed_utc", "evidence", "other_cause",
)
REVIEW_TYPES = {
    "negative_suppressed_unadjudicated": 54,
    "positive_preserved_near_boundary": 20,
    "negative_retained_near_boundary": 20,
}
SESSION = "p42g_duration_1ms_calibration_review"
SNAPSHOT_COUNT = 94


def write_csv(path, records, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), extrasaction="raise")
        writer.writeheader()
        writer.writerows(records)


def write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(doc, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def validate_review_queue(rows, summary):
    require(summary.get("status") == "p42g_duration_1ms_shadow_filter_review_only"
            and summary.get("fixed_minimum_duration_ms") == 1.0
            and summary.get("calibration_positive_tracks_lost") == 0
            and summary.get("calibration_negative_proposals_suppressed") == 54
            and summary.get("calibration_negative_proposals_retained") == 470
            and summary.get("review_queue_total") == SNAPSHOT_COUNT
            and summary.get("review_queue_suppressed_negative_proposals") == 54
            and summary.get("no_audio_or_annotation_opened") is True
            and summary.get("no_detector_write") is True
            and summary.get("no_p3_test_replay") is True
            and summary.get("no_scientific_merge_authorized") is True,
            "P4.2g calibration-only review provenance drift")
    require(len(rows) == SNAPSHOT_COUNT
            and [int(r["review_rank"]) for r in rows] == list(range(1, 95)),
            "review queue count/rank changed")
    seen = set()
    cohorts = Counter()
    for r in rows:
        wav = safe_calibration_relpath(r["calibration_wav"])
        require(wav == r["calibration_wav"], "noncanonical calibration WAV path")
        idx = r.get("candidate_index", "")
        require(idx.isdigit() and str(int(idx)) == idx, "bad original V4 index")
        key = (wav, idx)
        require(key not in seen, "duplicate V4 case identity")
        seen.add(key)
        name = r["review_cohort"]
        require(name in REVIEW_TYPES, "unknown duration review class")
        cohorts[name] += 1
        duration = float(r["track_duration_ms"])
        require(math.isfinite(duration) and duration > 0, "bad tracked duration")
        require(r.get("review_decision") == "pending" and not r.get("review_note"),
                "human decisions cannot be preset")
        positive = name == "positive_preserved_near_boundary"
        expected_keep = name != "negative_suppressed_unadjudicated"
        require(bool(r.get("manual_chirp_id")) == positive
                and r.get("filter_keeps") == str(expected_keep)
                and ((duration >= 1.0) == expected_keep or
                     abs(duration - 1.0) <= 1e-6),
                "review case label/duration mismatch")
        # P4.2g stores durations to 9 significant digits. A V4 duration
        # just below 1 ms can round up to precisely 1.0 in CSV. This narrow
        # ambiguity is accepted here ONLY if the original binary decision
        # is preserved, and will be checked again after exact V4 replay.
    require(dict(cohorts) == REVIEW_TYPES, "review cohort allocation drift")
    return sorted({r["calibration_wav"] for r in rows})


def candidate_time_frequency(candidate, curve, duration_ms):
    """Candidate/trajectory coordinates, all derived from pinned V4 only."""
    import numpy as np
    z = np.asarray(curve, dtype=float)
    require(z.ndim == 2 and z.shape[0] >= 2 and z.shape[1] >= 2
            and np.isfinite(z[:, :2]).all()
            and np.all(np.diff(z[:, 0]) > 0),
            "invalid V4 predicted trajectory")
    replay_ms = (float(z[-1, 0]) - float(z[0, 0])) * 1000.0
    require(math.isclose(replay_ms, duration_ms, rel_tol=1e-5, abs_tol=1e-4),
            "original V4 candidate index/trajectory duration cannot be reproduced")
    peak_t_ms = float(candidate["time_mid"]) * 1000.0
    peak_f_khz = float(candidate["peak_freq_hz"]) / 1000.0
    points = [{"t_ms": float(t)*1000.0, "f_khz": float(f)/1000.0}
              for t, f in z[:, :2]]
    require(all(math.isfinite(p["t_ms"]) and math.isfinite(p["f_khz"])
                and p["t_ms"] >= 0 and p["f_khz"] > 0 for p in points)
            and math.isfinite(peak_t_ms) and math.isfinite(peak_f_khz)
            and peak_t_ms >= 0 and peak_f_khz > 0,
            "invalid pinned V4 candidate coordinates")
    return peak_t_ms, peak_f_khz, points


def assemble_stage(stage, dataset, queue, annotation_sources,
                   detector, bench, sf, np, hybrid_candidates, track,
                   remove_excluded_references):
    workspace = stage / "analyser_workspace"
    by_wav = defaultdict(list)
    for row in queue:
        by_wav[row["calibration_wav"]].append(row)
    manifest, cases, case_rows, decisions = [], [], [], []
    for progress, (wav_name, group) in enumerate(sorted(by_wav.items()), 1):
        source = (dataset / wav_name).resolve()
        require(source.is_relative_to((dataset / "calibration" / "wav").resolve())
                and source.is_file(), "unsafe or missing calibration WAV")
        src_json, document, original_entry = annotation_sources[wav_name]
        require(src_json.is_relative_to((dataset / "calibration" / "annotations").resolve())
                and src_json.is_file(), "annotation outside frozen calibration")
        require(isinstance(original_entry, dict), "invalid calibration record")
        pos = any(x["review_cohort"] == "positive_preserved_near_boundary" for x in group)
        neg = any(x["review_cohort"] != "positive_preserved_near_boundary" for x in group)
        require(pos != neg, "mixed positives and reviewed no_chirp")
        if neg:
            require(original_entry.get("review_status") == "no_chirp",
                    "expected explicit no_chirp WAV")
        else:
            require(original_entry.get("review_status") != "no_chirp",
                    "positive reference on no_chirp WAV")
        y, sr = sf.read(source, always_2d=False)
        if y.ndim == 2:
            y = np.mean(y, axis=1)
        baseline, _, _ = hybrid_candidates(y, int(sr), detector)
        selected_entry = remove_excluded_references({wav_name: original_entry})[0][wav_name]
        original_manual = bench._manual_annotations(selected_entry)
        matches = (dict((i, j) for i, j in bench.match_candidates(
                    baseline, original_manual, geometry_mode="square_normals_v1"))
                   if pos else {})
        manual_ids = {str(entry[0]): i for i, entry in enumerate(original_manual)}
        if pos:
            require(len(manual_ids) == len(original_manual), "ambiguous manual chirp ID")
        else:
            require(not original_manual, "reviewed no_chirp WAV contains manual reference")
        token = "p42g_" + hashlib.sha256(wav_name.encode()).hexdigest()[:16]
        wav_dst = workspace / "calibration" / "wav" / token / source.name
        wav_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, wav_dst)
        require(sha256(source) == sha256(wav_dst), "working WAV copy mismatch")
        record = copy.deepcopy(original_entry)
        chirps = record.setdefault("chirps", [])
        require(isinstance(chirps, list), "invalid annotation chirp list")
        used_ids = {str(c.get("chirp_id")) for c in chirps if isinstance(c, dict)}
        require(len(used_ids) == sum(isinstance(c, dict) for c in chirps),
                "pre-existing duplicate chirp IDs")
        next_id = max((int(x) for x in used_ids if x.lstrip("-").isdigit()), default=0) + 1
        resolved = {}
        for entry in group:
            idx = int(entry["candidate_index"])
            require(0 <= idx < len(baseline), "V4 candidate ordinal outside pinned set")
            candidate = baseline[idx]
            curve = track(y, int(sr), candidate, bench,
                          {"n_fft": None, "hop": None,
                           "search_margin_ms": None, "trim_echo_rebound": True})
            require(curve is not None, "previously tracked V4 candidate lost")
            t_ms, f_khz, points = candidate_time_frequency(
                candidate, curve, float(entry["track_duration_ms"]))
            exact_duration_ms = (float(curve[-1][0]) - float(curve[0][0])) * 1000.0
            require((exact_duration_ms >= 1.0) ==
                    (entry["filter_keeps"] == "True"),
                    "pinned V4 exact threshold decision drift after replay")
            if pos:
                chirp_id = str(entry["manual_chirp_id"])
                require(chirp_id in manual_ids
                        and matches.get(idx) == manual_ids[chirp_id],
                        "V4 positive candidate/manual matching drift")
                matches_manual = [c for c in chirps if isinstance(c, dict)
                    and str(c.get("chirp_id")) == chirp_id
                    and c.get("source") == "manual"
                    and c.get("status") == "validated"]
                require(len(matches_manual) == 1,
                        "positive reference annotation missing or not validated")
                navigation = chirp_id
            else:
                while str(next_id) in used_ids:
                    next_id += 1
                navigation = next_id
                used_ids.add(str(navigation))
                next_id += 1
                chirps.append({
                    "chirp_id": navigation,
                    "source": "automatic", "status": "draft",
                    "analysis_branch": "p42g_v4_duration_shadow_review_only",
                    "review_only_predicted_v4_trajectory": True,
                    "not_manually_validated": True,
                    "not_a_ground_truth_chirp": True,
                    "points": points,
                })
            resolved[int(entry["review_rank"])] = (navigation, t_ms, f_khz)
        slim = {
            **{key: copy.deepcopy(value) for key, value in document.items()
               if key != "files"},
            "review_only_not_ground_truth": True,
            "files": {source.name: record},
        }
        snapshot = workspace / "calibration" / "annotations" / (token+".json")
        working = wav_dst.parent / (token+".json")
        write_json(snapshot, slim)
        write_json(working, slim)
        wav_rel = wav_dst.relative_to(workspace).as_posix()
        json_rel = snapshot.relative_to(workspace).as_posix()
        manifest.append({
            "partition": "calibration", "session": SESSION,
            "dataset_wav": wav_rel, "dataset_json": json_rel,
            "source_wav": str(wav_dst), "source_json": str(working),
            "wav_sha256": sha256(wav_dst),
            "json_sha256": sha256(working),
        })
        for entry in group:
            rank = int(entry["review_rank"])
            nav, time_ms, freq_khz = resolved[rank]
            case_id = f"p42g_{rank:03d}"
            reason = {
                "negative_suppressed_unadjudicated":
                    "V4 predicted trajectory under 1 ms on reviewed no_chirp WAV; "
                    "verify acoustic reality / echo / noise; not a biological label.",
                "positive_preserved_near_boundary":
                    "Manually validated reference retained by >=1 ms shadow criterion; "
                    "inspect duration and preservation near threshold.",
                "negative_retained_near_boundary":
                    "V4 predicted trajectory >=1 ms on reviewed no_chirp WAV; "
                    "negative control, not an automatic true false-positive label.",
            }[entry["review_cohort"]]
            details = {
                "case_id": case_id, "queue": QUEUE, "reason": reason,
                "review_priority": rank,
                "review_category": entry["review_cohort"],
                "review_navigation_chirp_id": nav,
                "manual_chirp_id": entry["manual_chirp_id"] or None,
                "original_v4_candidate_index": int(entry["candidate_index"]),
                "candidate_peak_time_ms": time_ms,
                "candidate_peak_freq_khz": freq_khz,
                "predicted_track_duration_ms": float(entry["track_duration_ms"]),
                "review_only_marker": not pos,
                "input_dataset_wav": wav_name,
                "workspace_wav": wav_rel,
                "source_wav": str(source),
                "source_json": str(src_json),
            }
            cases.append(details)
            write_json(stage/"cases"/(case_id+".json"), details)
            case_rows.append({
                "case_id": case_id, "wav": wav_rel,
                "annotation": json_rel, "partition": "calibration",
                "session": SESSION, "chirp_id": nav,
                "review_priority": "review_suggested",
            })
            decisions.append({"case_id": case_id, "queue": QUEUE,
                              **dict.fromkeys(FIELDS, "")})
        if progress % 20 == 0 or progress == len(by_wav):
            print(f"P42H_PROGRESS: {progress}/{len(by_wav)} calibration WAVs", flush=True)
    require(len(cases) == len(case_rows) == len(decisions) == SNAPSHOT_COUNT
            and len({c["case_id"] for c in cases}) == SNAPSHOT_COUNT,
            "native scientific review export cases incomplete")
    write_csv(workspace/"manifest.csv", manifest, (
        "partition", "session", "dataset_wav", "dataset_json", "source_wav",
        "source_json", "wav_sha256", "json_sha256"))
    write_csv(stage/(QUEUE+".analyser.csv"), case_rows, (
        "case_id", "wav", "annotation", "partition", "session",
        "chirp_id", "review_priority"))
    write_csv(stage/"human_decisions.csv", decisions, ("case_id", "queue", *FIELDS))
    write_json(stage/"review_cases.json", cases)
    hashed = [stage/(QUEUE+".analyser.csv"), stage/"review_cases.json",
              workspace/"manifest.csv", *(stage/"cases").glob("*.json")]
    write_json(stage/"review_manifest.json", {
        "schema": "scientific_error_review_v1",
        "cohort": "development",
        "status": "complete",
        "scientific_calculations_executed": False,
        "queue": QUEUE, "source_dataset": "frozen calibration only",
        "calibration_manifest_sha256": MANIFEST_SHA,
        "lab_git": LAB_SHA, "detector_git": DETECTOR_SHA,
        "cases": SNAPSHOT_COUNT,
        "files": {p.relative_to(stage).as_posix(): sha256(p) for p in hashed},
    })
    return len(by_wav)


def load_calibration_annotation_sources(dataset, wav_names):
    # Only CALIBRATION annotations, never enumerate held-out test members.
    root = (dataset/"calibration"/"annotations").resolve()
    require(root.is_dir(), "missing calibration annotations")
    by_basename = {Path(name).name: name for name in wav_names}
    require(len(by_basename) == len(wav_names), "ambiguous calibration WAV basenames")
    result = {}
    for file in sorted(root.rglob("*.json")):
        ann = file.resolve()
        require(ann.is_relative_to(root), "calibration annotation traversal")
        doc = read_json(ann)
        require(isinstance(doc.get("files"), dict), "invalid frozen annotation document")
        for key, record in doc["files"].items():
            basename = Path(str(key).replace(chr(92), "/")).name
            if basename in by_basename:
                wav = by_basename[basename]
                require(wav not in result, "duplicate calibration annotation WAV")
                result[wav] = (ann, doc, record)
    require(set(result) == set(wav_names),
            "selected calibration WAV missing annotation")
    return result


def build(args):
    import numpy as np
    import soundfile as sf
    from benchmark import reassignment_detector_seeds as bench
    from laboratory.runner import remove_excluded_references
    import bat_analysis.detection as detector
    from experiments.p2_hybrid_trajectory import (
        revision, hybrid_candidates,
    )
    from experiments.p21_artifact_diagnostics import track

    dataset = args.dataset.resolve()
    lab = args.lab.resolve()
    processing = args.processing.resolve()
    queue_path = args.queue.resolve()
    output = args.output.resolve()
    require(revision(lab) == LAB_SHA and revision(processing) == DETECTOR_SHA,
            "unpinned experimental lab or production V4 checkout")
    require(Path(detector.__file__).resolve().is_relative_to(processing)
            and Path(bench.__file__).resolve().is_relative_to(processing),
            "unexpected detector module")
    require(dataset.name == "dataset-v1"
            and sha256(dataset/"manifest.csv") == MANIFEST_SHA,
            "frozen calibration manifest changed")
    require(queue_path.name == "calibration_duration_review_queue.csv"
            and queue_path.parent.name == "p42g-duration-review-"+P42G_RUN,
            "not pinned P4.2g queue source")
    require(not output.exists() and not output.is_relative_to(dataset)
            and not dataset.is_relative_to(output)
            and not output.is_relative_to(queue_path.parent)
            and not output.is_relative_to(lab)
            and not output.is_relative_to(processing),
            "refusing overwrite or write inside source/calibration/code")
    summary = read_json(queue_path.parent/"summary.json")
    with queue_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    wav_names = validate_review_queue(rows, summary)
    selected = load_calibration_annotation_sources(dataset, wav_names)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".p42h-review-", dir=output.parent))
    try:
        count = assemble_stage(stage, dataset, rows, selected, detector, bench,
                               sf, np, hybrid_candidates, track,
                               remove_excluded_references)
        os.replace(stage, output)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return {
        "status": "native_scientific_review_complete",
        "queue": QUEUE+".analyser.csv",
        "project": str(output),
        "cases": SNAPSHOT_COUNT,
        "calibration_wavs_copied": count,
        "original_wav_json_modified": False,
        "independent_p3_opened": False,
        "production_v4_changed": False,
        "scientific_merge_authorized": False,
    }


def main():
    p = argparse.ArgumentParser()
    for name in ("dataset", "lab", "processing", "queue", "output"):
        p.add_argument("--"+name, type=Path, required=True)
    result = build(p.parse_args())
    print("P42H_NATIVE_REVIEW: "+json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
