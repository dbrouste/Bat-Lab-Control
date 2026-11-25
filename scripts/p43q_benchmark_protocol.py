"""P4.3q: synthetic, source-only proposal validation; no scientific evaluation.

python -B -m scripts.p43q_benchmark_protocol --output NEW_DIRECTORY
No input files, external projects, corpus discovery, or production imports.
The manifest is a fictional protocol example, not evidence about a real corpus.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import re
from pathlib import Path

STATUS = "p43q_benchmark_protocol_descriptive_only"
VERSION = 1
METRICS = {
    "partial_positive": {
        "metric": "matched_reference_recall",
        "numerator": "one_to_one_matched_manual_reference_chirps",
        "denominator": "available_manual_reference_chirps",
        "unmatched_detection": "unknown; never an automatic false positive",
        "limitation": "Conditional on partial coverage; not exhaustive WAV recall or precision.",
    },
    "reviewed_no_chirp": {
        "metric": "false_positives_per_reviewed_negative_wav",
        "numerator": "detections_on_exhaustively_reviewed_no_chirp_wavs",
        "denominator": "exhaustively_reviewed_no_chirp_wavs",
        "limitation": "No negative labels may be inferred from missing positive annotations.",
    },
    "missing_observation": "unknown; report separately, never zero or negative",
    "zero_denominator": "undefined/null; never a numerical zero",
    "matching": "Preregister one-to-one temporal/frequency matching before any future evaluation.",
    "splitting": "Keep all records of a WAV group in one development/validation partition.",
    "aggregation": "Report denominators and group-level uncertainty; no independent-chirp assumption.",
}
PROTECTIONS = dict(p3_use=False, source_label_edits=False, detector_changes=False,
                   scientific_evaluation=False)
FIELDS = {"record_id", "wav_group", "partition", "coverage", "reference_chirps",
          "exhaustive_review", "provenance"}
ID = re.compile(r"synthetic_[a-z0-9_]+\Z")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def synthetic_manifest():
    """Fresh deterministic in-memory fixture. 'Review' denotes fictional semantics."""
    records = []
    for partition, group in (("development", "a"), ("validation", "b")):
        for coverage, count, exhaustive in (
                ("partial_positive", 3, False), ("reviewed_no_chirp", 0, True)):
            kind = "positive" if count else "negative"
            records.append(dict(record_id=f"synthetic_{group}_{kind}",
                wav_group=f"synthetic_wav_{group}_{kind}", partition=partition,
                coverage=coverage, reference_chirps=count,
                exhaustive_review=exhaustive, provenance="synthetic_fixture"))
    return dict(schema_version=VERSION, synthetic_only=True,
                protections=PROTECTIONS.copy(), metrics=copy.deepcopy(METRICS), records=records)


def validate_manifest(manifest):
    """Pure validator: accepts an object, never a path or a dataset loader.

    Schema acceptance is not provenance verification or benchmark authorization.
    All fields are closed; IDs cannot encode filesystem paths or P3 partitions.
    """
    require(type(manifest) is dict and set(manifest) == {
        "schema_version", "synthetic_only", "protections", "metrics", "records"},
        "closed manifest schema required")
    require(type(manifest["schema_version"]) is int and manifest["schema_version"] == VERSION,
            "unsupported schema version")
    require(manifest["synthetic_only"] is True, "synthetic-only protocol required")
    protections = manifest["protections"]
    require(type(protections) is dict and set(protections) == set(PROTECTIONS)
            and all(protections[k] is False for k in PROTECTIONS),
            "P3, label edits, detector changes and evaluation are prohibited")
    require(manifest["metrics"] == METRICS, "predeclared metrics must remain unchanged")
    records = manifest["records"]
    require(type(records) is list and bool(records), "nonempty synthetic records required")
    seen, groups, counts = set(), {}, {}
    for row in records:
        require(type(row) is dict and set(row) == FIELDS, "closed record schema required")
        for key in ("record_id", "wav_group"):
            require(type(row[key]) is str and ID.fullmatch(row[key]) is not None,
                    "synthetic identifiers only; no paths")
        require(row["record_id"] not in seen, "duplicate record ID")
        seen.add(row["record_id"])
        require(row["partition"] in ("development", "validation"), "P3/test partitions forbidden")
        require(row["coverage"] in ("partial_positive", "reviewed_no_chirp"), "unknown coverage")
        require(row["provenance"] == "synthetic_fixture", "real/human provenance forbidden")
        count = row["reference_chirps"]
        require(type(count) is int and count >= 0, "reference count must be a nonnegative integer")
        positive = row["coverage"] == "partial_positive"
        require((positive and count > 0 and row["exhaustive_review"] is False)
                or (not positive and count == 0 and row["exhaustive_review"] is True),
                "partial positives and exhaustive no_chirp negatives must stay distinct")
        signature = (row["partition"], row["coverage"])
        group = row["wav_group"]
        require(group not in groups or groups[group] == signature,
                "WAV-group leakage or conflicting coverage")
        groups[group] = signature
        # A manifest has one summary record per WAV: no doubled denominators.
        require(group not in counts, "duplicate WAV group; consolidate references before validation")
        counts[group] = count
    require({r["coverage"] for r in records} == {"partial_positive", "reviewed_no_chirp"},
            "both partial-positive and reviewed-negative examples required")
    return dict(records=len(records), wav_groups=len(groups),
        available_reference_chirps=sum(counts.values()),
        partial_positive_wavs=sum(r["coverage"] == "partial_positive" for r in records),
        reviewed_negative_wavs=sum(r["coverage"] == "reviewed_no_chirp" for r in records))


def synthetic_cases():
    base = synthetic_manifest()
    cases = [("valid", True, base)]
    mutations = (
        ("p3", lambda m: m["records"][0].update(partition="P3")),
        ("label_edit", lambda m: m["protections"].update(source_label_edits=True)),
        ("evaluation", lambda m: m["protections"].update(scientific_evaluation=True)),
        ("real_provenance", lambda m: m["records"][0].update(provenance="human")),
        ("path", lambda m: m["records"][0].update(wav_group="../human_decisions.csv")),
        ("leakage", lambda m: m["records"][2].update(wav_group=m["records"][0]["wav_group"])),
        ("conflicting_coverage", lambda m: m["records"][1].update(wav_group=m["records"][0]["wav_group"])),
        ("implicit_negative", lambda m: m["records"][1].update(exhaustive_review=False)),
        ("exhaustive_positive", lambda m: m["records"][0].update(exhaustive_review=True)),
        ("metric_change", lambda m: m["metrics"].update(missing_observation="negative")),
    )
    for name, mutate in mutations:
        manifest = copy.deepcopy(base)
        mutate(manifest)
        cases.append((name, False, manifest))
    return cases


def analyze():
    rows = []
    for name, expected, manifest in synthetic_cases():
        try:
            inventory = validate_manifest(manifest)
            accepted, reason = True, "valid synthetic proposal"
        except ValueError as exc:
            inventory, accepted, reason = {}, False, str(exc)
        require(accepted is expected, "synthetic protocol regression: " + name)
        rows.append(dict(case_id=name, expected_accept=expected, accepted=accepted,
            reason=reason, manifest_sha256=digest(canonical(manifest).encode("utf-8")),
            **{k: inventory.get(k) for k in ("records", "wav_groups")}))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=tuple(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    table = buffer.getvalue()
    example = synthetic_manifest()
    summary = dict(schema_version=VERSION, status=STATUS, synthetic_only=True,
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "original_annotations_opened", "review_modified",
            "human_annotations_opened", "external_project_opened",
            "production_detector_imported_or_executed", "scientific_evaluation_run"), False),
        synthetic_cases=len(rows), accepted_protocols=sum(r["accepted"] for r in rows),
        rejected_protocols=sum(not r["accepted"] for r in rows),
        fixture_inventory=validate_manifest(example), metrics=copy.deepcopy(METRICS),
        results_csv="protocol_cases.csv", results_csv_sha256=digest(table.encode("utf-8")),
        example_manifest_sha256=digest(canonical(example).encode("utf-8")),
        limitations=["Proposal validation only; no detector evaluation or measured recall/precision.",
            "All WAV groups, chirp counts and review states are fictional, generated in memory.",
            "Schema validity cannot authenticate real labels, exhaustiveness or source identity.",
            "Partial positive coverage cannot label unmatched detections as false positives.",
            "Future matching rules and uncertainty estimates require preregistration and independent review.",
            "No P3 access, real-data generalization, threshold selection or scientific promotion authorized."])
    return summary, table, example


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new generated report directory")
    args = parser.parse_args(argv)
    summary, table, example = analyze()
    # Exclusive directory creation refuses existing destinations without opening contents.
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "protocol_cases.csv").write_text(table, encoding="utf-8", newline="")
    for filename, value in (("summary.json", summary), ("protocol_example.json", example),
                            ("protocol_template.json", dict(schema_version=VERSION,
                                synthetic_only=True, protections=PROTECTIONS.copy(),
                                metrics=copy.deepcopy(METRICS), records=[]))):
        (args.output / filename).write_text(json.dumps(value, sort_keys=True,
            indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("P43Q_BENCHMARK_PROTOCOL: " + canonical(summary))


if __name__ == "__main__":
    main()
