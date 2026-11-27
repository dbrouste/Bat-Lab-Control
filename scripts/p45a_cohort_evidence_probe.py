"""Read only the historical calibration-only WAV quality export for P4.5a.

This is a readiness probe, not a protocol, an acoustic review, a new split,
or a benchmark. No WAV/annotation files or P3/global manifests are opened.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import stat

from scripts import p45a_prepare_protocol as prep
from scripts import p45a_v4_reference_benchmark as b

EXPORT = Path("scientific-protocol-v1-reviewed/wav_quality.csv")
FIELDS = ("file", "session", "cohort", "reference_class", "duration_seconds",
          "sample_rate", "positive_references", "manual_pending", "excluded_manual")
EXPECTED = {
    "development": {"wavs": 309, "sessions": 4, "references": 214, "labelled_no_chirp": 184},
    "validation": {"wavs": 119, "sessions": 1, "references": 279, "labelled_no_chirp": 19},
}
LABELS = {"positive_partial", "reviewed_no_chirp", "unknown", "ambiguous"}
LIMIT = 16 * 1024 * 1024


def count(value):
    b.require(isinstance(value, str) and value.isascii() and value.isdecimal()
              and len(value) <= 8, "invalid reference count")
    return int(value)


def summarize(raw):
    b.require(len(raw) <= LIMIT, "historical export exceeds size limit")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    b.require(tuple(reader.fieldnames or ()) == FIELDS, "historical export schema differs")
    files, sessions = set(), {}
    counts = {cohort: Counter() for cohort in EXPECTED}
    for row in reader:
        b.require(set(row) == set(FIELDS) and all(v is not None for v in row.values()),
                  "malformed historical export row")
        cohort = row["cohort"]
        b.require(cohort in EXPECTED, "non-authorized historical cohort")
        prep.strict_relative(row["file"], "calibration", "wav")
        key = row["file"].casefold()
        b.require(key not in files and len(files) < 10000, "duplicate or oversized roster")
        files.add(key)
        session = row["session"].replace("\\", "/").strip().casefold()
        b.require(bool(session), "missing historical session")
        b.require(session not in sessions or sessions[session] == cohort,
                  "session split conflict")
        sessions[session] = cohort
        label = row["reference_class"]
        b.require(label in LABELS, "unknown historical label class")
        refs = count(row["positive_references"])
        count(row["manual_pending"])
        count(row["excluded_manual"])
        counts[cohort]["wavs"] += 1
        counts[cohort]["references"] += refs
        counts[cohort]["labelled_no_chirp"] += int(label == "reviewed_no_chirp")
        counts[cohort]["unknown_or_ambiguous"] += int(label in ("unknown", "ambiguous"))
    aggregates = {}
    for cohort, expected in EXPECTED.items():
        observed = {**dict(counts[cohort]),
                    "sessions": sum(value == cohort for value in sessions.values())}
        b.require(all(observed.get(k, 0) == v for k, v in expected.items()),
                  "historical cohort counts differ from recorded review")
        aggregates[cohort] = observed
    return {
        "status": "historical_calibration_export_matches_recorded_counts",
        "export_sha256": hashlib.sha256(raw).hexdigest(),
        "cohorts": aggregates,
        "physical_partition": "calibration",
        "annotation_path_mapping_present": False,
        "scope_authenticated": False,
        "exhaustive_negative_review_verified": False,
        "protocol_ready": False,
        "benchmark_executed": False,
        "activation_authorized": False,
        "p3_access_authorized": False,
        "next_action": "Authenticate historical membership and supply explicit annotation mapping; resolve logical versus physical partition layout without rediscovery.",
    }


def probe(data_root):
    root = b.unredirected(data_root)
    b.require(root.is_dir() and root.resolve(strict=True) == root, "data root unavailable or redirected")
    path = b.unredirected(root / EXPORT)
    b.require(path.is_relative_to(root) and path.is_file(), "historical calibration-only export unavailable")
    st = path.stat()
    b.require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= LIMIT
              and path.resolve(strict=True) == path, "historical export identity invalid")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    result = summarize(raw)
    b.require(b.sha256(path) == result["export_sha256"], "historical export changed during probe")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = probe(args.data_root)
    except (ValueError, OSError, csv.Error, UnicodeError):
        # Do not publish local paths or membership in logs, even on failure.
        print(json.dumps({"status": "historical_export_unavailable_or_inconsistent",
                          "protocol_ready": False, "activation_authorized": False}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
