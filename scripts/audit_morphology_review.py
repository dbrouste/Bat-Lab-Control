"""P1: read and summarize the existing human morphology review, without editing it."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

MANIFEST_SHA = "de326bd6f9aeb25d7792968db6ad46b5f0a7eeb8c7ae4dbad87e046810a03e31"
LAB_SHA = "7ec740313af65a2c10f4926bc1a233c4aaa4ed70"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
FIELDS = ("signal_classification", "annotation_assessment", "confidence", "notes",
          "reviewer", "reviewed_utc", "evidence", "other_cause")
SIGNALS = {"true_chirp", "artifact", "echo", "ambiguous", "other", "undetermined"}
ASSESSMENTS = {"correct", "annotation_error", "ambiguous", "not_applicable", "not_evaluated"}
CONFIDENCE = {"low", "medium", "high"}
EXPECTED = {"positive_high": 6, "positive_medium": 16, "negative": 13}


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def inside(root, rel):
    path = (root / rel).resolve()
    require(path.is_relative_to(root) and path != root,
            "path escapes review or dataset root")
    return path


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        require(reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)),
                "invalid CSV header")
        rows = list(reader)
        require(all(None not in row and all(v is not None for v in row.values()) for row in rows),
                "invalid CSV row")
        return rows


def group(case):
    cat = case["review_category"]
    priority = case["review_priority"]
    if cat == "review_manually_annotated_chirp" and not case["review_only_marker"]:
        require(priority in (1, 2), "invalid positive priority")
        return "positive_high" if priority == 1 else "positive_medium"
    require(cat == "review_candidate_on_no_chirp_wav" and
            case["review_only_marker"] is True and priority == 3, "invalid negative case")
    return "negative"


def read_decisions(path, case_ids):
    # Single atomic snapshot, compatible with the analyser's append-only revisions.
    payload = path.read_bytes()
    reader = csv.DictReader(io.StringIO(payload.decode("utf-8-sig"), newline=""))
    names = reader.fieldnames or []
    require(len(names) == len(set(names)) and
            {"case_id", "queue", *FIELDS}.issubset(names), "unsupported decisions schema")
    latest, revisions = {}, {}
    for row in reader:
        require(None not in row and all(v is not None for v in row.values()), "malformed decision row")
        key = row["case_id"]
        require(key in case_ids and row["queue"] == "morphology", "unknown case or queue")
        revision = int(row.get("revision") or 0)
        require(revision == revisions.get(key, -1) + 1, "noncontiguous decision history")
        values = {k: row[k].strip() for k in FIELDS}
        if revision == 0:
            require(not any(values.values()), "initial human decisions must be empty")
        else:
            require(values["signal_classification"] in SIGNALS and
                    values["annotation_assessment"] in ASSESSMENTS and
                    values["confidence"] in CONFIDENCE and
                    values["notes"] and values["reviewer"] and values["reviewed_utc"],
                    "incomplete or invalid human decision")
            require(values["signal_classification"] != "other" or values["other_cause"],
                    "missing other classification explanation")
            require(datetime.fromisoformat(values["reviewed_utc"]).tzinfo is not None,
                    "decision timestamp is not timezone aware")
        latest[key] = values
        revisions[key] = revision
    require(set(latest) == set(case_ids), "missing case decision histories")
    return latest, revisions, hashlib.sha256(payload).hexdigest()


def summarize(cases, decisions, revisions):
    groups = {g: {"total": n, "reviewed": 0, "pending": n,
                  "signal": Counter(), "annotation": Counter(), "confidence": Counter(),
                  "positive_confirmed": 0, "negative_true_chirp_label_conflict": 0,
                  "negative_artifact_or_echo": 0, "uncertain": 0}
              for g, n in EXPECTED.items()}
    require(Counter(group(c) for c in cases) == EXPECTED, "unexpected cohort counts")
    for case in cases:
        key = case["case_id"]
        g = group(case)
        result = groups[g]
        if revisions[key] == 0:
            continue
        d = decisions[key]
        signal, assessment, confidence = (d[k] for k in
            ("signal_classification", "annotation_assessment", "confidence"))
        result["reviewed"] += 1
        result["pending"] -= 1
        result["signal"][signal] += 1
        result["annotation"][assessment] += 1
        result["confidence"][confidence] += 1
        if signal in {"ambiguous", "undetermined", "other"} or confidence == "low" or assessment in {
            "ambiguous", "not_evaluated", "annotation_error"
        }:
            result["uncertain"] += 1
        if g != "negative" and signal == "true_chirp" and assessment == "correct" and confidence != "low":
            result["positive_confirmed"] += 1
        if g == "negative" and signal == "true_chirp":
            result["negative_true_chirp_label_conflict"] += 1
        if g == "negative" and signal in {"artifact", "echo"} and confidence != "low":
            result["negative_artifact_or_echo"] += 1
    reviewed = sum(x["reviewed"] for x in groups.values())
    return {"total": 35, "reviewed": reviewed, "pending": 35 - reviewed,
            "cohorts": groups, "review_complete": reviewed == 35,
            "interpretation": "Human signal and annotation decisions only, not proof of final detector trajectory accuracy.",
            "scientific_promotion_authorized": False}


def audit(project, dataset, p0):
    project, dataset = project.resolve(), dataset.resolve()
    previous = json.loads(p0.read_text(encoding="utf-8-sig"))
    require(previous.get("status") == "passed" and previous.get("phase") == "compare" and
            previous.get("manifest", {}).get("sha256") == MANIFEST_SHA and
            previous.get("reference_lab_sha") == LAB_SHA and previous.get("reference_detector_sha") == DETECTOR_SHA,
            "P0 calibration comparison not verified")
    require(digest(dataset / "manifest.csv") == MANIFEST_SHA, "frozen corpus drift; stop")
    manifest = json.loads((project / "review_manifest.json").read_text(encoding="utf-8-sig"))
    require(manifest.get("schema") == "scientific_error_review_v1" and
            manifest.get("cohort") == "development" and manifest.get("queue") == "morphology" and
            manifest.get("status") == "complete" and manifest.get("cases") == 35 and
            manifest.get("calibration_manifest_sha256") == MANIFEST_SHA and
            manifest.get("lab_git") == LAB_SHA and manifest.get("detector_git") == DETECTOR_SHA,
            "review project provenance mismatch")
    files_index = {p.replace("\\", "/"): h for p, h in manifest["files"].items()}
    required = {"morphology.analyser.csv", "analyser_workspace/manifest.csv", "review_cases.json"}
    require(required.issubset(files_index), "missing review index fingerprints")
    for rel, sha in files_index.items():
        require(rel in required or (rel.startswith("cases/morph_") and rel.endswith(".json")
                and "/" not in rel.removeprefix("cases/")), "unexpected immutable review file")
        require(digest(inside(project, rel)) == sha, "immutable review index modified")
    cases = json.loads((project / "review_cases.json").read_text(encoding="utf-8-sig"))
    require(len(cases) == 35 and len({c["case_id"] for c in cases}) == 35, "review case identity mismatch")
    ids = {c["case_id"] for c in cases}
    require(all(c["queue"] == "morphology" and c["case_id"].startswith("morph_")
                and "/" not in c["case_id"] and "\\" not in c["case_id"] for c in cases),
            "invalid case identity")
    require(files_index.keys() == required | {f"cases/{k}.json" for k in ids}, "review index file set mismatch")
    rows = csv_rows(project / "morphology.analyser.csv")
    require(len(rows) == 35 and {r["case_id"] for r in rows} == ids and
            all(r["partition"] == "calibration" for r in rows), "invalid review queue")
    dataset_rows = {r["dataset_wav"]: r for r in csv_rows(dataset / "manifest.csv")
                    if r["partition"] == "calibration"}
    workspace = (project / "analyser_workspace").resolve()
    require(workspace.is_relative_to(project), "invalid workspace root")
    work_rows = csv_rows(workspace / "manifest.csv")
    require(len(work_rows) == 22 and all(r["partition"] == "calibration" for r in work_rows),
            "unexpected review workspace membership")
    work_map = {r["dataset_wav"]: r for r in work_rows}
    require(len(work_map) == len(work_rows), "duplicate workspace WAV")
    queue_map = {r["case_id"]: r for r in rows}
    used = set()
    for case in cases:
        key = case["case_id"]
        require(json.loads(inside(project, f"cases/{key}.json").read_text(encoding="utf-8-sig")) == case,
                "case details and index disagree")
        source_name = case["input_dataset_wav"]
        source = dataset_rows.get(source_name)
        rel = case["workspace_wav"]
        record = work_map.get(rel)
        require(source and source_name.startswith("calibration/wav/") and record and
                rel.startswith("calibration/wav/") and source["wav_sha256"] == record["wav_sha256"],
                "workspace WAV provenance mismatch")
        row = queue_map[key]
        require(row["wav"] == rel and row["annotation"] == record["dataset_json"] and
                row["chirp_id"] == str(case["review_navigation_chirp_id"]), "queue mapping mismatch")
        if rel not in used:
            require(digest(inside(workspace, rel)) == record["wav_sha256"], "working WAV bytes changed")
            used.add(rel)
    require(len(used) == 22, "review WAV count mismatch")
    decisions, revisions, token = read_decisions(inside(project, "human_decisions.csv"), ids)
    result = summarize(cases, decisions, revisions)
    result.update({"status": "passed", "schema_version": 1, "mode": "p1_morphology_review_status",
                   "manifest_sha256": MANIFEST_SHA, "review_wavs_verified": len(used),
                   "decisions_sha256": token, "test_wav_json_opened": False,
                   "human_decisions_modified": False})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("project", "dataset", "p0", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    require(not output.is_relative_to(args.project.resolve()) and
            not output.is_relative_to(args.dataset.resolve()) and not output.exists(),
            "refuse overwrite or writing into scientific inputs")
    try:
        result = audit(args.project, args.dataset, args.p0)
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        # Do not export paths, case identities, notes or reviewer details.
        result = {"status": "failed", "error_type": type(exc).__name__,
                  "reason": str(exc) if type(exc) is ValueError and not isinstance(exc, json.JSONDecodeError)
                  and len(str(exc)) < 100 and not any(c in str(exc) for c in ("/", "\\")) else "invalid or missing review input"}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print("P1_REVIEW_STATUS: " + json.dumps(result, separators=(",", ":")))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
