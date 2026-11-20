"""Export a verified native morphology review project for Bat Acoustic Analyser.

Only frozen *calibration* WAV/JSON snapshots are read. Work copies and marker
annotations are created inside a new self-contained project; original files,
frozen data, and human decisions are never modified or silently prefilled.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

LAB_SHA = "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
DATASET_MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"
FIELDS = (
    "signal_classification", "annotation_assessment", "confidence",
    "notes", "reviewer", "reviewed_utc", "evidence", "other_cause",
)
QUEUE = "morphology"


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def calibration_path(root, value, expected):
    relative = str(value or "").replace("\\", "/")
    if not relative.startswith(expected):
        raise ValueError("Non-calibration path rejected: " + relative)
    if ":" in relative or ".." in Path(relative).parts:
        raise ValueError("Unsafe calibration path")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Path not inside frozen calibration dataset")
    return path


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def validate_inputs(queue_file, dataset):
    if digest(dataset / "manifest.csv") != DATASET_MANIFEST_SHA:
        raise ValueError("Frozen calibration manifest hash mismatch")
    meta = json.loads((queue_file.parent / "summary.json").read_text(
        encoding="utf-8-sig"))
    if (meta.get("schema_version") != 1 or
            meta.get("case_count") != 35 or
            meta.get("positive_high_snr") != 6 or
            meta.get("positive_medium_snr") != 16 or
            meta.get("negative_extra_candidates") != 13):
        raise ValueError("Input review queue is not the pinned 35-case result")
    with queue_file.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    if len(rows) != 35 or len({r["case_id"] for r in rows}) != 35:
        raise ValueError("Duplicate or missing review cases")
    counts = Counter(r["case_category"] for r in rows)
    if (counts["review_manually_annotated_chirp"] != 22 or
            counts["review_candidate_on_no_chirp_wav"] != 13 or
            len(counts) != 2):
        raise ValueError("Unexpected cohort membership")
    lookup = {}
    with (dataset / "manifest.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        for record in csv.DictReader(stream):
            key = record.get("dataset_wav")
            if record.get("partition") == "calibration" and key:
                if key in lookup:
                    raise ValueError("Duplicate dataset WAV in manifest")
                lookup[key] = record
    for item in rows:
        key = item["dataset_wav"]
        if key not in lookup:
            raise ValueError("Review WAV missing from calibration manifest")
        record = lookup[key]
        for field in ("source_wav", "source_json"):
            if item["original_" + field.split("_", 1)[1]] != record[field]:
                raise ValueError("Source provenance differs from dataset manifest")
        if not item["case_id"].startswith("morph_"):
            raise ValueError("Unexpected case ID")
    return rows, lookup


def build(queue_file, dataset, output):
    queue_file, dataset, output = (
        queue_file.resolve(), dataset.resolve(), output.resolve()
    )
    if not queue_file.is_file() or not (dataset / "manifest.csv").is_file():
        raise FileNotFoundError("Pinned review queue or frozen dataset missing")
    if output.exists() or output.is_relative_to(dataset):
        raise ValueError("Refusing output overwrite or dataset write")
    rows, lookup = validate_inputs(queue_file, dataset)
    grouped = defaultdict(list)
    for item in rows:
        grouped[item["dataset_wav"]].append(item)

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(
        prefix=".morphology-review-build-", dir=output.parent
    ))
    try:
        workspace = stage / "analyser_workspace"
        manifest_rows = []
        records_by_wav = {}
        for source_name in sorted(grouped):
            source = lookup[source_name]
            wav_file = calibration_path(dataset, source_name, "calibration/wav/")
            json_file = calibration_path(dataset, source["dataset_json"],
                                         "calibration/annotations/")
            if digest(wav_file).lower() != str(source["wav_sha256"]).lower():
                raise ValueError("Frozen WAV content has changed")
            if digest(json_file).lower() != str(source["json_sha256"]).lower():
                raise ValueError("Frozen JSON content has changed")
            with json_file.open(encoding="utf-8-sig") as stream:
                document = json.load(stream)
            if wav_file.name not in document.get("files", {}):
                raise ValueError("Selected recording missing in frozen annotation JSON")
            token = "morph_" + hashlib.sha256(
                source_name.encode("utf-8")
            ).hexdigest()[:16]
            wav_dst = workspace / "calibration" / "wav" / token / wav_file.name
            wav_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wav_file, wav_dst)
            if digest(wav_dst) != digest(wav_file):
                raise ValueError("Copied WAV hash mismatch")
            snapshot_rel = Path("calibration") / "annotations" / (token + ".json")
            working_json = wav_dst.parent / (token + ".json")
            snapshot_json = workspace / snapshot_rel
            record = copy.deepcopy(document["files"][wav_file.name])
            if not isinstance(record, dict):
                raise ValueError("Invalid WAV annotation entry")
            chirps = record.setdefault("chirps", [])
            if not isinstance(chirps, list):
                raise ValueError("Invalid chirp list")
            ids = {str(c.get("chirp_id")) for c in chirps if isinstance(c, dict)}
            if len(ids) != sum(isinstance(c, dict) for c in chirps):
                raise ValueError("Duplicate chirp IDs in frozen JSON")
            negatives = [case for case in grouped[source_name]
                         if case["case_category"] ==
                         "review_candidate_on_no_chirp_wav"]
            positives = [case for case in grouped[source_name]
                         if case["case_category"] ==
                         "review_manually_annotated_chirp"]
            if negatives and positives:
                raise ValueError("Positive and reviewed-negative cohorts mixed")
            if negatives:
                if record.get("review_status") != "no_chirp":
                    raise ValueError("Candidate WAV lacks explicit no_chirp label")
                if any(c.get("source") == "manual" and
                       c.get("status") == "validated"
                       for c in chirps if isinstance(c, dict)):
                    raise ValueError("Negative WAV contains validated manual reference")
                next_id = max((int(i) for i in ids if i.lstrip("-").isdigit()),
                              default=0) + 1
                for case in negatives:
                    center = float(case["candidate_time_ms"])
                    freq = float(case["candidate_peak_khz"])
                    if (not math.isfinite(center) or
                            not math.isfinite(freq) or
                            center < 0 or freq <= 0):
                        raise ValueError("Invalid candidate location")
                    while str(next_id) in ids:
                        next_id += 1
                    case["_navigation_id"] = next_id
                    ids.add(str(next_id))
                    # A 0.3 ms horizontal marker is only a cursor target,
                    # NOT a derived or scientifically accepted ridge.
                    start = max(0.0, center - 0.15)
                    end = center + 0.15
                    if end <= start:
                        raise ValueError("Invalid navigational marker")
                    chirps.append({
                        "chirp_id": next_id,
                        "source": "automatic",
                        "status": "draft",
                        "analysis_branch": "morphology_review_marker_only",
                        "review_only_candidate_marker": True,
                        "not_a_chirp_trajectory": True,
                        "candidate_peak_time_ms": center,
                        "candidate_peak_frequency_khz": freq,
                        "points": [
                            {"t_ms": start, "f_khz": freq},
                            {"t_ms": end, "f_khz": freq},
                        ],
                    })
                    next_id += 1
            for case in positives:
                matches = [c for c in chirps
                           if isinstance(c, dict) and
                           str(c.get("chirp_id")) == case["chirp_id"] and
                           c.get("source") == "manual" and
                           c.get("status") == "validated"]
                if len(matches) != 1:
                    raise ValueError("Missing validated manual reference chirp")
                case["_navigation_id"] = case["chirp_id"]
            slim = {
                **{key: copy.deepcopy(value) for key, value in document.items()
                   if key != "files"},
                "review_only_not_ground_truth": True,
                "files": {wav_file.name: record},
            }
            write_json(snapshot_json, slim)
            write_json(working_json, slim)
            wav_rel = wav_dst.relative_to(workspace).as_posix()
            json_rel = snapshot_json.relative_to(workspace).as_posix()
            manifest_rows.append({
                "partition": "calibration",
                "session": "morphology_review_v1",
                "dataset_wav": wav_rel,
                "dataset_json": json_rel,
                "source_wav": str(wav_dst),
                "source_json": str(working_json),
                "wav_sha256": digest(wav_dst),
                "json_sha256": digest(working_json),
            })
            records_by_wav[source_name] = (wav_rel, json_rel)

        case_records = []
        queue_rows = []
        decision_rows = []
        for case in rows:
            wav_rel, json_rel = records_by_wav[case["dataset_wav"]]
            case_id = case["case_id"]
            navigation = case["_navigation_id"]
            negative = case["case_category"] == "review_candidate_on_no_chirp_wav"
            reason = (
                "Candidat sur WAV no_chirp — marqueur horizontal de navigation, "
                "PAS une trajectoire acoustique; vérifier sur spectrogramme."
                if negative else
                "Nouvelle association à une annotation manuelle validée — "
                "vérifier la réalité acoustique et la géométrie."
            )
            detail = {
                "case_id": case_id,
                "queue": QUEUE,
                "reason": reason,
                "manual_chirp_id": case["chirp_id"] if not negative else None,
                "review_navigation_chirp_id": navigation,
                "review_category": case["case_category"],
                "review_priority": int(case["priority"]),
                "detector_variant": case["variant"],
                "candidate_peak_time_ms": float(case["candidate_time_ms"]),
                "candidate_peak_freq_khz": float(case["candidate_peak_khz"]),
                "blob_frequency_span_khz": float(case["blob_frequency_span_khz"]),
                "blob_width_ms": float(case["blob_width_ms"]),
                "blob_size_px": int(float(case["blob_size_px"])),
                "blob_slope_khz_per_ms": float(case["blob_slope_khz_per_ms"]),
                "review_only_marker": negative,
                "source_wav": case["original_wav"],
                "source_json": case["original_json"],
                "input_dataset_wav": case["dataset_wav"],
                "workspace_wav": wav_rel,
            }
            case_records.append(detail)
            write_json(stage / "cases" / (case_id + ".json"), detail)
            queue_rows.append({
                "case_id": case_id,
                "wav": wav_rel,
                "annotation": json_rel,
                "partition": "calibration",
                "session": "morphology_review_v1",
                "chirp_id": navigation,
                "review_priority": "review_suggested",
            })
            decision_rows.append({
                "case_id": case_id,
                "queue": QUEUE,
                **dict.fromkeys(FIELDS, ""),
            })
        write_csv(workspace / "manifest.csv", manifest_rows, [
            "partition", "session", "dataset_wav", "dataset_json",
            "source_wav", "source_json", "wav_sha256", "json_sha256",
        ])
        write_csv(stage / "morphology.analyser.csv", queue_rows, [
            "case_id", "wav", "annotation", "partition", "session",
            "chirp_id", "review_priority",
        ])
        write_csv(stage / "human_decisions.csv", decision_rows,
                  ["case_id", "queue", *FIELDS])
        write_json(stage / "review_cases.json", case_records)
        hashed = [
            stage / "morphology.analyser.csv",
            stage / "review_cases.json",
            workspace / "manifest.csv",
            *(stage / "cases").glob("*.json"),
        ]
        # Hash only immutable review indices. Human decisions and working JSON
        # are intentionally editable and not authenticated as immutable files.
        provenance = {
            "schema": "scientific_error_review_v1",
            "cohort": "development",
            "status": "complete",
            "scientific_calculations_executed": False,
            "queue": QUEUE,
            "source_dataset": "pinned calibration only",
            "calibration_manifest_sha256": DATASET_MANIFEST_SHA,
            "lab_git": LAB_SHA,
            "detector_git": DETECTOR_SHA,
            "cases": len(case_records),
            "files": {
                file.relative_to(stage).as_posix(): digest(file)
                for file in hashed
            },
        }
        write_json(stage / "review_manifest.json", provenance)
        if (len(case_records) != 35 or len(manifest_rows) < 1 or
                len(decision_rows) != 35):
            raise ValueError("Incomplete native morphology review project")
        os.replace(stage, output)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return output


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(
            "usage: build_native_morphology_review.py "
            "HYBRID_REVIEW_CSV DATASET_ROOT OUTPUT_ROOT"
        )
    target = build(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    print("NATIVE_REVIEW_EXPORT: " + json.dumps({
        "status": "built",
        "queue": "morphology.analyser.csv",
        "project": str(target),
        "review_cases": 35,
    }, ensure_ascii=False))
