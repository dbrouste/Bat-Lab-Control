"""P4.5a: frozen V4 reference benchmark, scoped calibration/validation only.

Requires an independently approved, SHA-pinned p45a_protocol.json. Never discover
recordings or read a corpus-wide manifest. See docs/p4/p45a-reference-benchmark.md.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import importlib
import importlib.metadata
import importlib.abc
import importlib.machinery
import io
import json
import math
import os
from pathlib import Path
import platform
import random
import re
import subprocess
import stat
import sys


STATUS = "p45a_v4_reference_descriptive_only"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
GEOMETRY_SHA = "b26236c0d431c7c287e689c09ce95b6b2df83999"
PARTITIONS = ("calibration", "validation")
SEED, REPLICATES = 45001, 1000
OPTIONS = dict(slope_filter_mode="adaptive_v4", n_fft=None, hop=None,
               use_broad_seed=True, complete_ends=True, trim_echo_rebound=True,
               geometry_mode="square_normals_v1", time_slack_ms=1.5,
               max_seed_error_khz=18.0)
ERROR_FIELDS = ("mean_geometric_error_khz_eq", "geometric_coverage_fraction",
                "mean_full_interval_error_khz", "coverage_fraction",
                "start_error_ms", "end_error_ms")
ID = re.compile(r"[a-zA-Z0-9_-]{1,100}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
LIMITATIONS = [
    "Recall conditions on available validated manual references; positive annotation coverage is partial.",
    "Unmatched positive events have unknown attribution; precision and specificity are not estimated.",
    "Negative event counts require explicit exhaustive no_chirp review; unknown recordings are excluded.",
    "Track errors condition on successful tracks; report missing tracks and exceptions alongside errors.",
    "Historical vertical error extrapolates endpoints; geometric error conditions on covered normals.",
    "Session bootstrap is descriptive and assumes independent sessions; fewer than two sessions gives no interval.",
    "Session provenance and exhaustive review require human authentication; hashes only bind approved declarations.",
    "No P3 access or isolation claim against P3 membership, parameter tuning, variant comparison or promotion.",
    "Repeatability is environment-specific; package versions and code identities are recorded.",
]


def require(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()



MAX_METADATA_BYTES = 32 * 1024 * 1024
MAX_AUDIO_BYTES = 1024 * 1024 * 1024


def _verified_file_info(path, limit):
    path = unredirected(path)
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "regular non-hardlinked input required")
    require(info.st_size <= limit, "scoped input exceeds byte limit")
    return path, info


def read_verified_bytes(path, expected, limit, label="scoped input"):
    """Return the exact bounded bytes whose approved SHA was checked."""
    fingerprint(expected)
    path, before = _verified_file_info(path, limit)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _, after = _verified_file_info(path, limit)
    require(len(raw) <= limit
            and (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
            "input changed during verified read")
    require(hashlib.sha256(raw).hexdigest() == expected, label + " SHA mismatch")
    return raw


def read_verified_json(path, expected, limit=MAX_METADATA_BYTES, label="approved protocol"):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    def constant(_):
        raise ValueError("nonfinite JSON constant")
    def finite_float(text):
        value = float(text)
        require(math.isfinite(value), "nonfinite JSON number")
        return value
    raw = read_verified_bytes(path, expected, limit, label)
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs,
                      parse_constant=constant, parse_float=finite_float)


def closed(value, fields):
    require(type(value) is dict and set(value) == set(fields.split()), "closed schema required")


def identifier(value):
    require(type(value) is str and ID.fullmatch(value), "opaque identifier required")


def fingerprint(value):
    require(type(value) is str and HEX.fullmatch(value), "SHA-256 required")


def finite(value, low, high):
    require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
            "finite bounded number required")


def relative_name(value, partition, kind):
    # Pure lexical validation comes BEFORE filesystem resolution/stat/hash.
    require(type(value) is str and "\\" not in value and ":" not in value,
            "unsafe scoped path")
    parts = value.split("/")
    require(len(parts) >= 3 and parts[:2] == [partition, kind]
            and all(p and p not in (".", "..") and not p.endswith((".", " "))
                    and p.casefold() not in ("p3", "test", "holdout", "heldout", ".git")
                    for p in parts), "path outside authorized partition; P3 embargo")
    require(Path(value).suffix.lower() == (".wav" if kind == "wav" else ".json"),
            "unexpected scoped file type")
    return value


def validate_protocol(protocol):
    """Validate the entire roster before any WAV/annotation path is inspected."""
    closed(protocol, "schema_version authorization baseline records")
    require(type(protocol["schema_version"]) is int and protocol["schema_version"] == 1,
            "unsupported protocol version")
    auth = protocol["authorization"]
    closed(auth, "issue approved_by approved_utc session_provenance_ref")
    require(auth["issue"] == 112 and type(auth["issue"]) is int, "P4.5a authorization required")
    for key in ("approved_by", "approved_utc", "session_provenance_ref"):
        require(type(auth[key]) is str and 3 <= len(auth[key]) <= 200,
                "authenticated scope/session provenance required")
    require(canonical(protocol["baseline"]) == canonical(dict(detector_sha=DETECTOR_SHA,
            geometry_sha=GEOMETRY_SHA, options=OPTIONS)), "frozen V4 configuration drift")
    rows = protocol["records"]
    require(type(rows) is list and 0 < len(rows) <= 10000, "bounded nonempty roster required")
    seen = {k: set() for k in ("record_id", "wav", "wav_sha256", "recording_group")}
    sessions, annotations, annotation_contents, annotation_keys, partitions = {}, {}, {}, set(), set()
    for row in rows:
        closed(row, "record_id partition session_id recording_group session_evidence_ref wav wav_sha256 "
               "annotation annotation_sha256 annotation_key coverage exhaustive_review review_ref duration_s")
        partition = row["partition"]
        require(type(partition) is str and partition in PARTITIONS, "P3/unknown partition forbidden")
        partitions.add(partition)
        for key in ("record_id", "session_id", "recording_group"):
            identifier(row[key])
        for key in ("session_evidence_ref", "review_ref"):
            require(type(row[key]) is str and 3 <= len(row[key]) <= 200, "review/session evidence required")
        for key in ("wav_sha256", "annotation_sha256"):
            fingerprint(row[key])
        relative_name(row["wav"], partition, "wav")
        relative_name(row["annotation"], partition, "annotations")
        require(type(row["annotation_key"]) is str and row["annotation_key"]
                and len(row["annotation_key"]) <= 500, "explicit annotation lookup key required")
        require(row["annotation_key"].replace("\\", "/").split("/")[-1].casefold()
                == Path(row["wav"]).name.casefold(), "annotation/WAV identity mismatch")
        key = (row["annotation"].casefold(), row["annotation_key"].casefold())
        require(key not in annotation_keys, "annotation record reused")
        annotation_keys.add(key)
        for key, values in seen.items():
            value = row[key].casefold()
            require(value not in values, "duplicate/leaking " + key)
            values.add(value)
        session = row["session_id"].casefold()
        require(session not in sessions or sessions[session] == partition, "session split leakage")
        sessions[session] = partition
        ann = row["annotation"].casefold()
        identity = (partition, row["annotation_sha256"])
        require(ann not in annotations or annotations[ann] == identity, "annotation identity conflict")
        annotations[ann] = identity
        # Identical annotation bytes cannot silently cross partitions either.
        ann_sha = row["annotation_sha256"]
        require(ann_sha not in annotation_contents or annotation_contents[ann_sha] == partition,
                "annotation content split leakage")
        annotation_contents[ann_sha] = partition
        coverage = row["coverage"]
        require(type(coverage) is str and coverage in ("partial_positive", "exhaustive_no_chirp", "unknown"),
                "explicit coverage required")
        require(type(row["exhaustive_review"]) is bool
                and row["exhaustive_review"] == (coverage == "exhaustive_no_chirp"),
                "negative requires explicit exhaustive review")
        finite(row["duration_s"], 0.000001, 86400)
    require(partitions == set(PARTITIONS), "both approved partitions required; never substitute calibration")
    return rows


def unredirected(path):
    """Reject links/junctions on every existing ancestor before resolve()."""
    path = Path(os.path.abspath(path))
    require(all(part.casefold() not in ("p3", "test", "holdout", "heldout") for part in path.parts),
            "embargoed path forbidden before filesystem access")
    for part in [*reversed(path.parents), path]:
        require(not part.is_symlink() and not getattr(part, "is_junction", lambda: False)(),
                "links/junctions forbidden")
    return path


def scoped_file(root, row, kind):
    field = "wav" if kind == "wav" else "annotation"
    relative_name(row[field], row["partition"], "wav" if kind == "wav" else "annotations")
    path = unredirected(root / row[field])
    require(path.is_relative_to(root) and path.is_file(), "missing scoped input")
    return path


def source_pin(root, expected):
    root = unredirected(root)
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    require(git("rev-parse", "HEAD") == expected
            and not git("status", "--porcelain", "--untracked-files=all"), "scientific source SHA/worktree drift")
    return root



class _PinnedSourceLoader(importlib.machinery.SourceFileLoader):
    """Compile the pinned Git blob directly, without reading/writing .pyc."""
    def __init__(self, name, path, root, revision):
        super().__init__(name, path)
        self.root, self.revision = root, revision

    def get_code(self, fullname):
        relative = Path(self.path).resolve().relative_to(self.root).as_posix()
        try:
            raw = subprocess.check_output(
                ["git", "-C", str(self.root), "show", self.revision + ":" + relative],
                stderr=subprocess.DEVNULL, timeout=15)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError("scientific module absent from pinned Git tree") from exc
        require(len(raw) <= 4 * 1024 * 1024, "scientific source blob exceeds byte limit")
        return self.source_to_code(raw, self.path)


class _PinnedSourceFinder(importlib.abc.MetaPathFinder):
    def __init__(self, processing, geometry):
        self.roots = {"bat_analysis": (processing, DETECTOR_SHA),
                      "benchmark": (processing, DETECTOR_SHA),
                      "chirp_geometry": (geometry, GEOMETRY_SHA)}

    def find_spec(self, fullname, path=None, target=None):
        pinned = self.roots.get(fullname.split(".")[0])
        if pinned is None:
            return None
        root, revision = pinned
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        require(spec is not None, "pinned scientific module unavailable")
        if spec.submodule_search_locations is not None:
            require(all(Path(p).resolve().is_relative_to(root)
                        for p in spec.submodule_search_locations),
                    "unpinned scientific package namespace")
        if spec.origin is None:
            require(spec.submodule_search_locations is not None,
                    "scientific namespace missing locations")
            return spec
        origin = Path(spec.origin).resolve()
        require(origin.is_relative_to(root) and origin.suffix == ".py",
                "pinned scientific imports require tracked Python source")
        spec.loader = _PinnedSourceLoader(fullname, str(origin), root, revision)
        return spec


def load_runtime(processing, geometry):
    # A module's current __file__ and checkout cannot authenticate cached code.
    # Require a fresh interpreter; never reload or silently reuse scientific state.
    require(not any(name.split(".")[0] in ("bat_analysis", "benchmark", "chirp_geometry")
                    for name in sys.modules),
            "preloaded scientific modules forbidden; use a fresh interpreter")
    # Source pins must pass before any detector/geometry import.
    processing = source_pin(processing, DETECTOR_SHA)
    geometry = source_pin(geometry, GEOMETRY_SHA)
    sys.path[:0] = [str(processing), str(geometry)]
    # Keep the finder for lazy scientific imports during the complete one-shot run.
    sys.meta_path.insert(0, _PinnedSourceFinder(processing, geometry))
    detector = importlib.import_module("bat_analysis.detection")
    bench = importlib.import_module("benchmark.reassignment_detector_seeds")
    geom = importlib.import_module("chirp_geometry")
    for module, root in ((detector, processing), (bench, processing), (geom, geometry)):
        require(Path(module.__file__).resolve().is_relative_to(root), "unpinned scientific import")
    # Check transitive production/geometry imports too, including preloaded modules.
    for name, module in list(sys.modules.items()):
        root = (processing if name.split(".")[0] in ("bat_analysis", "benchmark") else
                geometry if name.split(".")[0] == "chirp_geometry" else None)
        if root and getattr(module, "__file__", None):
            require(Path(module.__file__).resolve().is_relative_to(root), "unpinned transitive import")
    require(geom.PROTOCOL == OPTIONS["geometry_mode"], "geometry protocol drift")
    return detector, bench


def references(document, row, bench):
    require(type(document) is dict and type(document.get("files")) is dict,
            "annotation document invalid")
    entry = document["files"].get(row["annotation_key"])
    require(type(entry) is dict and type(entry.get("chirps")) is list, "annotation key/chirps missing")
    if row["coverage"] == "exhaustive_no_chirp":
        # A full-record no_chirp decision can retain untouched automatic drafts.
        # They are never manual references or evidence of exhaustive review.
        require(entry.get("review_status") == "no_chirp"
                and all(type(c) is dict and c.get("source") == "automatic"
                        and c.get("status") == "draft"
                        and c.get("edited", False) is False
                        for c in entry["chirps"]),
                "no_chirp review conflicts with annotations")
    manual = [c for c in entry["chirps"] if type(c) is dict
              and c.get("source") == "manual" and c.get("status") == "validated"]
    ids = set()
    for chirp in manual:
        cid = str(chirp.get("chirp_id", ""))
        require(cid and cid not in ids, "duplicate/missing reference identity")
        ids.add(cid)
        points = chirp.get("points")
        require(type(points) is list and len(points) >= 2, "invalid manual reference")
        previous = -1
        for point in points:
            require(type(point) is dict, "invalid reference point")
            finite(point.get("t_ms"), 0, row["duration_s"] * 1000)
            finite(point.get("f_khz"), 0.000001, 1000)
            require(point["t_ms"] > previous, "nonmonotonic manual reference")
            previous = point["t_ms"]
    result = bench._manual_annotations(entry)
    require(len(result) == len(manual), "reference silently filtered by pinned scorer")
    if row["coverage"] == "partial_positive":
        require(result and entry.get("review_status") != "no_chirp", "positive coverage conflict")
    elif row["coverage"] == "exhaustive_no_chirp":
        require(not result, "no_chirp review conflicts with annotations")
    return result


def measure(samples, sr, row, manual, detector, bench):
    """Production V4 candidates and tracks; labels never seed tracking."""
    import numpy as np
    samples = np.asarray(samples)
    require(samples.ndim in (1, 2) and np.isfinite(samples).all(), "invalid audio")
    require(type(sr) is int and sr > 0 and abs(len(samples) / sr - row["duration_s"]) <= 1 / sr,
            "WAV duration differs from approved protocol")
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    candidates = detector.detect_candidates_snr_blobs(samples, sr, slope_filter_mode="adaptive_v4")
    matches = bench.match_candidates(candidates, manual, geometry_mode="square_normals_v1",
                                    time_slack_ms=1.5, max_seed_error_khz=18.0)
    require(len({i for i, j in matches}) == len(matches)
            and len({j for i, j in matches}) == len(matches), "one-to-one assignment violated")
    curves, failures = {}, []
    # Track without reference-dependent initialization or candidate selection.
    for index, candidate in enumerate(candidates):
        try:
            curve = bench.track_reassigned_candidate(samples, sr, candidate, n_fft=None, hop=None,
                use_broad_seed=True, complete_ends=True, trim_echo_rebound=True, diagnostics={})
            if curve is not None:
                z = np.asarray(curve)
                require(z.ndim == 2 and len(z) >= 2 and z.shape[1] >= 2
                        and np.isfinite(z).all() and np.all(np.diff(z[:, 0]) > 0), "invalid V4 track")
            curves[index] = curve
        except Exception as exc:
            failures.append(dict(candidate_index=index, reason=type(exc).__name__))
    snr = bench.ReferenceSNR.from_audio(samples, sr) if manual else None
    matched = {j: i for i, j in matches}
    details = []
    for j, (_, times, freqs, reference) in enumerate(manual):
        i = matched.get(j)
        state = ("not_matched" if i is None else "unknown" if i not in curves else
                 "no_track" if curves[i] is None else "tracked")
        item = dict(reference_index=j, candidate_index=i, state=state)
        item.update(dict.fromkeys(ERROR_FIELDS))
        if state == "tracked":
            metrics = bench.compare_trajectory(reference, times[0], times[-1], curves[i], snr,
                geometry_mode="square_normals_v1", manual_points=np.column_stack((times, freqs)))
            for field in ERROR_FIELDS:
                value = metrics.get(field)
                require(value is None or math.isfinite(value), "nonfinite score")
                item[field] = value
        details.append(item)
    return dict(state="known", references=len(manual), matched=len(matches),
                events=len(candidates), tracks=sum(c is not None for c in curves.values()),
                tracking_unknown=len(failures), tracking_failures=failures, details=details)


def ratio(a, b):
    return a / b if b else None


def aggregate(rows):
    known = [r for r in rows if r["state"] == "known"]
    positives = [r for r in known if r["coverage"] == "partial_positive"]
    negatives = [r for r in known if r["coverage"] == "exhaustive_no_chirp"]
    refs = sum(r["references"] for r in positives)
    seconds = sum(r["duration_s"] for r in negatives)
    details = [d for r in positives for d in r["details"]]
    result = dict(planned_records=len(rows), evaluated_records=len(known),
        excluded_records=len(rows)-len(known), available_references=refs,
        planned_available_references=sum(r.get("references", 0) for r in rows if r["coverage"] == "partial_positive"),
        matched_references=sum(r["matched"] for r in positives),
        reviewed_negative_records=len(negatives), reviewed_negative_seconds=seconds,
        negative_events=sum(r["events"] for r in negatives),
        negative_records_with_events=sum(r["events"] > 0 for r in negatives),
        tracking_unknown_candidates=sum(r["tracking_unknown"] for r in known),
        reference_track_states=dict(Counter(d["state"] for d in details)))
    result["available_reference_recall"] = ratio(result["matched_references"], refs)
    result["events_per_negative_record"] = ratio(result["negative_events"], len(negatives))
    result["events_per_negative_hour"] = ratio(result["negative_events"] * 3600, seconds)
    for field in ERROR_FIELDS:
        values = [d[field] for d in details if d.get(field) is not None]
        result[field] = dict(n=len(values), mean=ratio(sum(values), len(values)))
    return result


def uncertainty(rows):
    """Resample whole sessions, recomputing ratios of pooled counts."""
    sessions = sorted({r["session_id"] for r in rows})
    metrics = ("available_reference_recall", "events_per_negative_record", "events_per_negative_hour", *ERROR_FIELDS)
    result = dict(unit="session", seed=SEED, replicates=REPLICATES, intervals={})
    for metric in metrics:
        coverage = "exhaustive_no_chirp" if metric in metrics[1:3] else "partial_positive"
        eligible = [s for s in sessions if any(r["session_id"] == s and r["state"] == "known"
                    and r["coverage"] == coverage and (metric not in ERROR_FIELDS or
                        any(d.get(metric) is not None for d in r["details"])) for r in rows)]
        values = []
        if len(eligible) >= 2:
            rng = random.Random(SEED)
            for _ in range(REPLICATES):
                sample = []
                # Draw once per cluster, preserving all its records and durations.
                for _ in eligible:
                    selected = rng.choice(eligible)
                    sample.extend(r for r in rows if r["session_id"] == selected)
                estimate = aggregate(sample)[metric]
                values.append(estimate["mean"] if metric in ERROR_FIELDS else estimate)
        values.sort()
        result["intervals"][metric] = dict(sessions=len(eligible),
            low=values[int((len(values)-1)*.025)] if values else None,
            high=values[int((len(values)-1)*.975)] if values else None,
            reason=None if values else "fewer_than_two_observed_sessions")
    return result


def build_report(rows, protocol_sha):
    groups = []
    for partition in PARTITIONS:
        subset = [r for r in rows if r["partition"] == partition]
        groups.append(dict(partition=partition, metrics=aggregate(subset), uncertainty=uncertainty(subset),
            sessions=[dict(session_id=session, metrics=aggregate([r for r in subset if r["session_id"] == session]))
                      for session in sorted({r["session_id"] for r in subset})]))
    return dict(schema_version=1, status=STATUS, protocol_sha256=protocol_sha,
        baseline=dict(detector_sha=DETECTOR_SHA, geometry_sha=GEOMETRY_SHA, options=OPTIONS),
        p3_opened=False, v4_modified=False, annotations_modified=False, manifest_modified=False,
        scientific_merge_authorized=False, variant_comparison_run=False,
        partitions=groups, exclusions=dict(Counter(r["reason"] for r in rows if r["state"] != "known")),
        rows=rows, result_sha256=digest(rows), limitations=LIMITATIONS)


def output_path(output, protected):
    output = unredirected(output)
    require(not output.exists() and output.parent.is_dir(), "new output with existing parent required")
    for root in protected:
        require(not output.is_relative_to(root) and not root.is_relative_to(output),
                "output overlaps protected inputs/source")
    return output


def execute(protocol_path, protocol_sha, dataset, processing, geometry, output):
    dataset = unredirected(dataset)
    processing, geometry = unredirected(processing), unredirected(geometry)
    protocol_path = unredirected(protocol_path)
    fingerprint(protocol_sha)
    require(protocol_path.name == "p45a_protocol.json" and not protocol_path.is_relative_to(dataset),
            "separate scoped p45a_protocol.json required; never open global manifests")
    output = output_path(output, [dataset, processing, geometry, protocol_path,
                                 Path(__file__).resolve().parents[1]])
    protocol = read_verified_json(protocol_path, protocol_sha)
    records = validate_protocol(protocol)
    # Verify every file before production import or audio decoding. No glob/rglob/walk.
    files = {}
    for row in records:
        for kind in ("wav", "annotation"):
            path = scoped_file(dataset, row, kind)
            _verified_file_info(path, MAX_AUDIO_BYTES if kind == "wav" else MAX_METADATA_BYTES)
            require(sha256(path) == row[kind + "_sha256"], "scoped input SHA mismatch")
            files[row["record_id"], kind] = path
    detector, bench = load_runtime(processing, geometry)
    import soundfile as sf
    rows = []
    for row in sorted(records, key=lambda r: (r["partition"], r["record_id"])):
        identity = {k: row[k] for k in ("record_id", "partition", "session_id", "coverage", "duration_s")}
        identity["session_id"] = identity["session_id"].casefold()
        if row["coverage"] == "unknown":
            rows.append(dict(**identity, state="excluded", reason="unknown_annotation_coverage"))
            continue
        document = read_verified_json(files[row["record_id"], "annotation"],
                                      row["annotation_sha256"], label="scoped input")
        manual = references(document, row, bench)
        # SHA failures are fatal security failures, never ordinary exclusions.
        audio_bytes = read_verified_bytes(files[row["record_id"], "wav"],
                                          row["wav_sha256"], MAX_AUDIO_BYTES)
        try:
            with io.BytesIO(audio_bytes) as verified_audio:
                y, sr = sf.read(verified_audio, always_2d=False)
            del audio_bytes
            outcome = measure(y, int(sr), row, manual, detector, bench)
        except (OSError, RuntimeError) as exc:
            outcome = dict(state="excluded", reason="execution_" + type(exc).__name__,
                           references=len(manual))
        rows.append(dict(**identity, **outcome))
    # Recheck immutable sources/inputs after scoring, before publishing any result.
    source_pin(processing, DETECTOR_SHA)
    source_pin(geometry, GEOMETRY_SHA)
    require(sha256(protocol_path) == protocol_sha, "protocol changed during evaluation")
    for row in records:
        for kind in ("wav", "annotation"):
            require(sha256(scoped_file(dataset, row, kind)) == row[kind + "_sha256"], "input changed during evaluation")
    report = build_report(rows, protocol_sha)
    require(all(any(r["state"] == "known" and r["partition"] == p for r in rows) for p in PARTITIONS),
            "both partitions need observed outcomes; no completed benchmark")
    report["environment"] = dict(python=platform.python_version(), platform=platform.platform(),
        packages={name: importlib.metadata.version(name) for name in ("numpy", "scipy", "soundfile")})
    report["implementation_sha256"] = sha256(Path(__file__))
    output_path(output, [dataset, processing, geometry, protocol_path, Path(__file__).resolve().parents[1]])
    output.mkdir(exist_ok=False)
    with (output / "summary.json").open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    columns = ("record_id", "partition", "session_id", "coverage", "state", "reason", "references",
               "matched", "events", "tracks", "tracking_unknown", "duration_s")
    with (output / "records.csv").open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("protocol", "dataset", "processing", "geometry", "output"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--protocol-sha256", required=True)
    args = parser.parse_args(argv)
    report = execute(args.protocol, args.protocol_sha256, args.dataset,
                     args.processing, args.geometry, args.output)
    print(canonical({k: report[k] for k in ("status", "result_sha256", "p3_opened", "scientific_merge_authorized")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
