"""Prepare an unapproved P4.5a protocol candidate from an explicit scoped roster.

No dataset discovery, global manifest, detector imports, decoding, scientific
measurements, approval, activation or mutation of original inputs.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import stat

from scripts import p45a_v4_reference_benchmark as b


ROSTER_NAME = "p45a_membership.json"
CANDIDATE_NAME = "p45a_protocol.candidate.json"
ROW_FIELDS = ("record_id partition session_id recording_group session_evidence_ref "
              "wav annotation annotation_key coverage exhaustive_review review_ref duration_s")
DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?\Z", re.I)


def strict_relative(value, partition, kind):
    b.relative_name(value, partition, kind)
    for part in value.split("/"):
        b.require(not DEVICE.fullmatch(part)
                  and not any(c in part for c in '<>"|?*~')
                  and all(ord(c) >= 32 for c in part),
                  "reserved/device/alias scoped path")


def candidate_shape(roster):
    """Validate ALL declarations with synthetic hashes before any corpus I/O."""
    b.closed(roster, "schema_version authorization baseline records")
    b.require(type(roster["records"]) is list
              and 0 < len(roster["records"]) <= 10000, "bounded roster required")
    result = copy.deepcopy(roster)
    for row in result["records"]:
        b.closed(row, ROW_FIELDS)
        partition = row["partition"]
        b.require(type(partition) is str and partition in b.PARTITIONS,
                  "P3/unknown partition forbidden")
        strict_relative(row["wav"], partition, "wav")
        strict_relative(row["annotation"], partition, "annotations")
        # Placeholders are internal schema checks only, never emitted.
        row["wav_sha256"] = b.digest(["draft-wav", row["wav"].casefold()])
        row["annotation_sha256"] = b.digest(["draft-ann", row["annotation"].casefold()])
    b.validate_protocol(result)
    return result


def read_json(raw):
    def unique_pairs(pairs):
        out = {}
        for key, value in pairs:
            b.require(key not in out, "duplicate JSON key")
            out[key] = value
        return out
    return json.loads(raw.decode("utf-8-sig"),
                      object_pairs_hook=unique_pairs)


def checked_hash(root, row, kind):
    path = b.scoped_file(root, row, kind)
    # Do not silently accept hard-linked copies, devices or redirected targets.
    st = path.stat()
    b.require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
              "regular non-hardlinked scoped file required")
    resolved = path.resolve(strict=True)
    b.require(resolved == path and resolved.is_relative_to(root),
              "scoped file identity/alias mismatch")
    return b.sha256(path)


def prepare(roster_path, roster_sha, dataset, output):
    b.fingerprint(roster_sha)
    # Validate input and output paths before opening even the roster.
    roster_path = b.unredirected(roster_path)
    dataset = b.unredirected(dataset)
    source = Path(__file__).resolve().parents[1]
    b.require(roster_path.name == ROSTER_NAME
              and not roster_path.is_relative_to(dataset)
              and not roster_path.is_relative_to(source),
              "separate explicitly authorized membership roster required")
    output = b.output_path(output, [dataset, roster_path, source])
    b.require(roster_path.is_file(), "missing roster")
    roster_stat = roster_path.stat()
    b.require(stat.S_ISREG(roster_stat.st_mode) and roster_stat.st_nlink == 1,
              "regular non-hardlinked membership roster required")
    b.require(roster_path.resolve(strict=True) == roster_path,
              "membership roster identity/alias mismatch")
    limit = 32 * 1024 * 1024
    b.require(roster_stat.st_size <= limit, "oversized roster")
    # Parse exactly the bounded bytes whose approved digest was verified.
    with roster_path.open("rb") as handle:
        raw = handle.read(limit + 1)
    b.require(len(raw) <= limit, "oversized roster")
    b.require(hashlib.sha256(raw).hexdigest() == roster_sha, "membership roster SHA mismatch")
    candidate = candidate_shape(read_json(raw))
    b.require(b.sha256(roster_path) == roster_sha, "membership roster changed")
    b.require(dataset.is_dir() and dataset.resolve(strict=True) == dataset,
              "explicit nonredirected dataset root required")
    for row in candidate["records"]:
        for kind in ("wav", "annotation"):
            row[kind + "_sha256"] = checked_hash(dataset, row, kind)
    # Real content hashes can reveal leakage not visible from declared paths.
    b.validate_protocol(candidate)
    for row in candidate["records"]:
        for kind in ("wav", "annotation"):
            b.require(checked_hash(dataset, row, kind) == row[kind + "_sha256"],
                      "scoped input changed during preparation")
    b.require(b.sha256(roster_path) == roster_sha, "membership roster changed")
    output = b.output_path(output, [dataset, roster_path, source])
    output.mkdir(exist_ok=False)
    candidate_path = output / CANDIDATE_NAME
    with candidate_path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(candidate, sort_keys=True, indent=2, allow_nan=False) + "\n")
    summary = dict(status="p45a_candidate_requires_independent_approval",
                   roster_sha256=roster_sha, candidate_sha256=b.sha256(candidate_path),
                   records_by_partition={p: sum(r["partition"] == p for r in candidate["records"])
                                         for p in b.PARTITIONS},
                   p3_access_authorized=False, benchmark_executed=False,
                   independent_approval_verified=False, activation_authorized=False,
                   limitations=["Declared roster provenance and scope must be authenticated externally.",
                                "No annotation interpretation, duration or source pin verification.",
                                "No claim of isolation from P3 membership by content inspection."])
    with (output / "preflight_summary.json").open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(summary, indent=2) + "\n")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("roster", "dataset", "output"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--roster-sha256", required=True)
    args = parser.parse_args(argv)
    result = prepare(args.roster, args.roster_sha256, args.dataset, args.output)
    print(b.canonical(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
