"""P4.3b: selected positive controls, pinned V4/manual *paired* native review.

Produces a NEW immutable 20-case review project with the 20 exact matched V4
tracks drawn alongside their manual annotations. The 94-case project and
human decisions remain intact; only the selected 20 decision histories are
copied (not reset or relabeled). No P3 or production detector changes.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import os
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from scripts.p30_freeze_inventory import DETECTOR_SHA, MANIFEST_SHA, require, sha256
from scripts.p42c_paired_features import LAB_SHA
from scripts.p42h_native_duration_review import (
    P42G_RUN, REVIEW_TYPES, QUEUE, FIELDS, candidate_time_frequency,
    load_calibration_annotation_sources, validate_review_queue, write_csv, write_json,
)
from scripts.p43a_review_audit import read_csv as read_strict_csv, summarize

SOURCE_RUN = "45011988126"
AUDIT_RUN = "45014701333"
NEW_CASES = 20
NEW_WAVS = 5
SESSION = "p43b_paired_positive_calibration_review"


def safe_child(root, rel):
    require(isinstance(rel, str) and rel and not Path(rel).is_absolute()
            and not any(part in ("", ".", "..") for part in rel.replace("\\", "/").split("/"))
            and ":" not in rel and not rel.startswith("\\"),
            "unsafe native-review file path")
    target = (root / rel).resolve()
    require(target.is_relative_to(root.resolve()), "review path escapes source")
    return target


def read_structured_review(project, audit):
    require(project.is_dir() and project.name == "p42h-duration-review-"+SOURCE_RUN,
            "only pinned original P4.2h review permitted")
    require(audit.is_dir() and audit.name == "p43a-human-review-audit-"+AUDIT_RUN,
            "only pinned successful P4.3a audit permitted")
    provenance = json.loads((project/"review_manifest.json").read_text(encoding="utf-8-sig"))
    require(provenance.get("schema") == "scientific_error_review_v1"
            and provenance.get("queue") == QUEUE
            and provenance.get("cohort") == "development"
            and provenance.get("cases") == 94
            and provenance.get("calibration_manifest_sha256") == MANIFEST_SHA
            and provenance.get("lab_git") == LAB_SHA
            and provenance.get("detector_git") == DETECTOR_SHA
            and provenance.get("scientific_calculations_executed") is False,
            "source review provenance mismatch")
    digests = provenance.get("files")
    require(isinstance(digests, dict) and len(digests) >= 97,
            "source immutable fingerprint index missing")
    for rel, digest in digests.items():
        require(isinstance(digest, str) and len(digest) == 64
                and sha256(safe_child(project, rel.replace("\\", "/"))) == digest,
                "source immutable review metadata changed: "+rel)
    cases = json.loads((project/"review_cases.json").read_text(encoding="utf-8-sig"))
    queue = read_strict_csv(project/(QUEUE+".analyser.csv"),
                            ("case_id", "wav", "annotation", "partition", "chirp_id"))
    decisions_file = project/"human_decisions.csv"
    decisions = read_strict_csv(decisions_file, ("case_id", "queue", *FIELDS, "revision"))
    check = summarize(cases, decisions, queue, provenance)
    audit_summary = json.loads((audit/"summary.json").read_text(encoding="utf-8"))
    require(audit_summary.get("status") == "p43a_calibration_human_review_audit_only"
            and audit_summary.get("decision_csv_sha256") == sha256(decisions_file)
            and check["reviewed_cases"] == 94
            and check["pending_cases_count"] == 0
            and audit_summary.get("positive_reference_conflict_case_ids") == ["p42g_056"],
            "review decisions changed since reviewed P4.3a audit")
    positives = sorted((c for c in cases if
                       c["review_category"] == "positive_preserved_near_boundary"),
                       key=lambda c: c["review_priority"])
    require(len(positives) == NEW_CASES
            and len({c["input_dataset_wav"] for c in positives}) == NEW_WAVS,
            "original positive reviewed cohort drift")
    allowed = {c["case_id"] for c in positives}
    retained = [r for r in decisions if r["case_id"] in allowed]
    require(len({r["case_id"] for r in retained}) == NEW_CASES
            and all(r["queue"] == QUEUE for r in retained),
            "incomplete/foreign human review decision history")
    records = read_strict_csv(project/"analyser_workspace"/"manifest.csv",
        ("partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256"))
    by_source = {r["dataset_wav"]: r for r in records}
    require(len(by_source) == 49, "original WAV manifest not 49 unique recordings")
    return positives, retained, by_source, audit_summary


def make_paired_project(stage, source, dataset, queue_rows, positives, decisions,
                        wav_manifest, detector, bench, sf, np, hybrid_candidates,
                        track, remove_excluded_references):
    positive_by_wav = defaultdict(list)
    for c in positives:
        positive_by_wav[c["input_dataset_wav"]].append(c)
    sources = load_calibration_annotation_sources(dataset, list(positive_by_wav))
    queue_by_id = {f"p42g_{int(row['review_rank']):03d}": row for row in queue_rows}
    require(len(queue_by_id) == 94, "source queue changed")
    workspace = stage/"analyser_workspace"
    manifests, cases_out, queue_out = [], [], []
    for wav_name, group in sorted(positive_by_wav.items()):
        source_case = group[0]
        old_rel = source_case["workspace_wav"]
        record = wav_manifest.get(old_rel)
        require(record is not None and record["partition"] == "calibration",
                "WAV missing from sealed review manifest")
        require(all(c["workspace_wav"] == old_rel for c in group),
                "conflicting paired controls on source WAV")
        old_wav = safe_child(source/"analyser_workspace", old_rel)
        old_snapshot = safe_child(source/"analyser_workspace", record["dataset_json"])
        old_working = old_wav.parent / (old_snapshot.stem+".json")
        require(old_working.is_file()
                and sha256(old_wav) == record["wav_sha256"]
                and sha256(old_working) == record["json_sha256"]
                and sha256(old_snapshot) == record["json_sha256"],
                "original review WAV or JSON was edited; refusing non-reproducible pair")
        frozen_wav = safe_child(dataset, wav_name)
        require(frozen_wav.is_relative_to((dataset/"calibration"/"wav").resolve())
                and sha256(frozen_wav) == sha256(old_wav),
                "P4.2h WAV differs from frozen calibration")
        src_json, original_doc, original_entry = sources[wav_name]
        require(src_json.is_relative_to((dataset/"calibration"/"annotations").resolve()),
                "not a calibration reference")
        y, sr = sf.read(old_wav, always_2d=False)
        if y.ndim == 2:
            y = np.mean(y, axis=1)
        baseline, _, _ = hybrid_candidates(y, int(sr), detector)
        selected_entry = remove_excluded_references({wav_name: original_entry})[0][wav_name]
        originals = bench._manual_annotations(selected_entry)
        manual_ids = {str(a[0]): i for i, a in enumerate(originals)}
        require(len(manual_ids) == len(originals), "duplicate calibrated manual IDs")
        matches = dict((i,j) for i,j in bench.match_candidates(
            baseline, originals, geometry_mode="square_normals_v1"))
        copied_doc = json.loads(old_snapshot.read_text(encoding="utf-8-sig"))
        old_file = copied_doc.get("files", {}).get(old_wav.name)
        require(isinstance(old_file, dict), "original review annotation record missing")
        updated_doc = copy.deepcopy(copied_doc)
        chirps = updated_doc["files"][old_wav.name].get("chirps")
        require(isinstance(chirps, list), "missing original chirps")
        used = {str(c.get("chirp_id")) for c in chirps}
        require(len(used) == len(chirps), "duplicate existing annotation IDs")
        next_id = max((int(cid) for cid in used if cid.lstrip("-").isdigit()),
                      default=0) + 1
        copied_wav = safe_child(workspace, old_rel)
        copied_wav.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old_wav, copied_wav)
        require(sha256(copied_wav) == record["wav_sha256"], "copied WAV changed")
        for case in sorted(group, key=lambda c: c["review_priority"]):
            case_id = case["case_id"]
            original_row = queue_by_id.get(case_id)
            require(original_row is not None and
                    original_row["calibration_wav"] == wav_name and
                    original_row["review_cohort"] == "positive_preserved_near_boundary" and
                    original_row["manual_chirp_id"] == str(case["manual_chirp_id"]) and
                    int(original_row["candidate_index"]) ==
                      int(case["original_v4_candidate_index"]),
                    "positive review case identity no longer matches P4.2g")
            manual_id = str(case["manual_chirp_id"])
            require(manual_id in manual_ids, "missing pinned manual reference")
            manual = [c for c in chirps if str(c.get("chirp_id")) == manual_id]
            require(len(manual) == 1 and manual[0].get("source") == "manual"
                    and manual[0].get("status") == "validated"
                    and str(case["review_navigation_chirp_id"]) == manual_id,
                    "not the validated P4.2h manual chirp")
            idx = int(case["original_v4_candidate_index"])
            require(0 <= idx < len(baseline), "candidate ordinal out of original V4 set")
            require(matches.get(idx) == manual_ids[manual_id],
                    "pinned V4 candidate no longer matched to manual chirp")
            candidate = baseline[idx]
            curve = track(y, int(sr), candidate, bench,
                          {"n_fft": None, "hop": None,
                           "search_margin_ms": None, "trim_echo_rebound": True})
            require(curve is not None, "selected pinned V4 track vanished")
            peak_t, peak_f, pts = candidate_time_frequency(
                candidate, curve, float(original_row["track_duration_ms"]))
            require(math.isclose(peak_t, case["candidate_peak_time_ms"],
                                 abs_tol=1e-6, rel_tol=1e-7)
                    and math.isclose(peak_f, case["candidate_peak_freq_khz"],
                                     abs_tol=1e-6, rel_tol=1e-7)
                    and float(curve[-1][0] - curve[0][0]) * 1000.0 >= 1.0
                    and original_row["filter_keeps"] == "True",
                    "candidate peak/duration drift against P4.2g original review")
            while str(next_id) in used:
                next_id += 1
            auto_id = str(next_id)
            used.add(auto_id)
            next_id += 1
            chirps.append({
                "chirp_id": int(auto_id),
                "source": "automatic",
                "status": "draft",
                "analysis_branch": "p43b_pinned_v4_paired_review_only",
                "review_only_predicted_v4_trajectory": True,
                "not_manually_validated": True,
                "not_a_ground_truth_chirp": True,
                "review_pair_case_id": case_id,
                "matched_manual_chirp_id": manual_id,
                "original_v4_candidate_index": idx,
                "points": pts,
            })
            updated = copy.deepcopy(case)
            updated.update({
                "paired_v4_chirp_id": auto_id,
                "pair_replay_verified": True,
                "paired_v4_manual_reference_id": manual_id,
                "review_visualization_mode": "pinned_v4_manual_pair_only",
            })
            cases_out.append(updated)
            queue_out.append({
                "case_id": case_id, "wav": old_rel,
                "annotation": record["dataset_json"], "partition": "calibration",
                "session": SESSION, "chirp_id": manual_id,
                "review_priority": "review_suggested",
            })
            write_json(stage/"cases"/(case_id+".json"), updated)
        dest_snapshot = safe_child(workspace, record["dataset_json"])
        dest_work = copied_wav.parent / (dest_snapshot.stem + ".json")
        write_json(dest_snapshot, updated_doc)
        write_json(dest_work, updated_doc)
        manifests.append({
            "partition": "calibration", "session": SESSION,
            "dataset_wav": old_rel, "dataset_json": record["dataset_json"],
            "source_wav": str(copied_wav), "source_json": str(dest_work),
            "wav_sha256": sha256(copied_wav),
            "json_sha256": sha256(dest_work),
        })
        print(f"P43B_PROGRESS: {len(manifests)}/{NEW_WAVS} positive WAVs", flush=True)
    require(len(manifests) == NEW_WAVS
            and len(cases_out) == len(queue_out) == NEW_CASES
            and len({c["paired_v4_chirp_id"] for c in cases_out}) >= 1,
            "paired project review completeness failure")
    # Each pair has its OWN ID per-WAV; duplicate numeric IDs across different
    # WAVs are valid and never used as a global identity.
    write_csv(workspace/"manifest.csv", manifests,
              ("partition", "session", "dataset_wav", "dataset_json",
               "source_wav", "source_json", "wav_sha256", "json_sha256"))
    # Immediately open the only contradictory control at the first row.
    # The remaining 19 are historical controls, not a request to re-review all.
    queue_out.sort(key=lambda r: (r["case_id"] != "p42g_056", r["case_id"]))
    write_csv(stage/(QUEUE+".analyser.csv"), queue_out,
              ("case_id", "wav", "annotation", "partition", "session",
               "chirp_id", "review_priority"))
    write_csv(stage/"human_decisions.csv", decisions,
              ("case_id", "queue", *FIELDS, "revision"))
    write_json(stage/"review_cases.json", cases_out)
    hashed = [stage/(QUEUE+".analyser.csv"), stage/"review_cases.json",
              workspace/"manifest.csv", *(stage/"cases").glob("*.json")]
    write_json(stage/"review_manifest.json", {
        "schema": "scientific_error_review_v1",
        "cohort": "development", "status": "complete",
        "scientific_calculations_executed": False,
        "queue": QUEUE,
        "source_dataset": "frozen calibration only",
        "source_review_run": SOURCE_RUN,
        "source_human_review_audit_run": AUDIT_RUN,
        "calibration_manifest_sha256": MANIFEST_SHA,
        "lab_git": LAB_SHA, "detector_git": DETECTOR_SHA,
        "cases": NEW_CASES,
        "review_only_paired_v4_manual": True,
        "files": {p.relative_to(stage).as_posix(): sha256(p) for p in hashed},
    })


def build(args):
    import numpy as np
    import soundfile as sf
    from benchmark import reassignment_detector_seeds as bench
    from laboratory.runner import remove_excluded_references
    import bat_analysis.detection as detector
    from experiments.p2_hybrid_trajectory import revision, hybrid_candidates
    from experiments.p21_artifact_diagnostics import track

    dataset, lab, processing = (args.dataset.resolve(), args.lab.resolve(),
                                args.processing.resolve())
    source, audit = args.source.resolve(), args.audit.resolve()
    queue_path, output = args.queue.resolve(), args.output.resolve()
    require(revision(lab) == LAB_SHA and revision(processing) == DETECTOR_SHA
            and Path(detector.__file__).resolve().is_relative_to(processing)
            and Path(bench.__file__).resolve().is_relative_to(processing),
            "unpinned V4 or bench")
    require(dataset.name == "dataset-v1"
            and sha256(dataset/"manifest.csv") == MANIFEST_SHA,
            "frozen calibration manifest changed")
    require(queue_path.name == "calibration_duration_review_queue.csv"
            and queue_path.parent.name == "p42g-duration-review-"+P42G_RUN,
            "queue is not pinned P4.2g")
    require(not output.exists() and
            not any(output.is_relative_to(x) or x.is_relative_to(output)
                    for x in (dataset,lab,processing,source,audit,queue_path.parent)),
            "no source project overwrite permitted")
    positives, decisions, manifest, _ = read_structured_review(source, audit)
    with queue_path.open(encoding="utf-8-sig", newline="") as stream:
        queue = list(csv.DictReader(stream))
    source_summary = json.loads((queue_path.parent/"summary.json").read_text(encoding="utf-8"))
    validate_review_queue(queue, source_summary)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".p43b-paired-", dir=output.parent))
    try:
        make_paired_project(stage, source, dataset, queue, positives, decisions,
                            manifest, detector, bench, sf, np, hybrid_candidates,
                            track, remove_excluded_references)
        os.replace(stage, output)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return {
        "status": "p43b_20_positive_paired_review_complete",
        "queue": QUEUE+".analyser.csv",
        "project": str(output),
        "cases": NEW_CASES, "positive_calibration_wavs": NEW_WAVS,
        "human_decision_history_copied": len(decisions),
        "original_94_case_project_modified": False,
        "original_source_wav_json_modified": False,
        "independent_p3_opened": False,
        "production_v4_changed": False,
        "scientific_merge_authorized": False,
    }


def main():
    parser = argparse.ArgumentParser()
    for name in ("dataset", "lab", "processing", "source", "audit", "queue", "output"):
        parser.add_argument("--"+name, required=True, type=Path)
    result = build(parser.parse_args())
    print("P43B_PAIRED_REVIEW: "+json.dumps(result, ensure_ascii=False,
                                       separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
