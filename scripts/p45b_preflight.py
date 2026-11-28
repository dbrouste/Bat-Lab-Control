"""Validate a P45B protocol against evidence supplied by the trusted controller."""

import re
from collections.abc import Mapping
from unicodedata import category


_RUN = 46079218969
_RESULT_SHA = "bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0"
_ENVELOPE_FIELDS = {"reference_run", "reference_result_sha256", "records"}
_RECORD_FIELDS = {
    "session", "wav", "wav_sha256", "annotation_sha256", "coverage",
    "provenance", "partition", "negative_event_ids", "matched_reference_ids",
}
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul", "conin$", "conout$"}
_WINDOWS_DEVICES.update(prefix + number for prefix in ("com", "lpt")
                        for number in "123456789¹²³")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _fields(value, expected, label):
    _require(
        isinstance(value, Mapping)
        and all(type(key) is str for key in value)
        and set(value) == expected,
        f"{label} has invalid fields",
    )


def _is_string(value):
    return type(value) is str and bool(value)


def _validate_reference(value, label):
    run = value["reference_run"]
    result = value["reference_result_sha256"]
    _require(type(run) is int and run == _RUN, f"{label} has an invalid reference run")
    _require(type(result) is str and result == _RESULT_SHA,
             f"{label} has an invalid reference result SHA-256")


def _validate_record(record, label):
    for field in ("session", "provenance", "wav", "partition", "coverage"):
        _require(_is_string(record[field]), f"{label} has an invalid {field}")

    wav = record["wav"]
    parts = wav.split("/")
    _require(
        len(parts) >= 2 and parts[0] == "calibration"
        and parts[-1].endswith(".wav")
        and all(part not in {"", ".", ".."} for part in parts)
        and all(not part.endswith((" ", "."))
                and part.split(".", 1)[0].rstrip(" ").casefold() not in _WINDOWS_DEVICES for part in parts)
        and all(char not in '<>:"\\|?*' and category(char) != "Cc" for char in wav),
        f"{label} has an invalid WAV path",
    )

    for field in ("wav_sha256", "annotation_sha256"):
        digest = record[field]
        _require(type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", digest),
                 f"{label} has an invalid {field}")

    for field in ("negative_event_ids", "matched_reference_ids"):
        ids = record[field]
        _require(type(ids) is list and all(_is_string(item) for item in ids),
                 f"{label} has an invalid {field}")

    _require(record["partition"] == "calibration", f"{label} has an invalid partition")
    coverage = record["coverage"]
    _require(coverage in {"exhaustive_no_chirp", "partial_positive"},
             f"{label} has invalid coverage")
    if coverage == "exhaustive_no_chirp":
        _require(not record["matched_reference_ids"], f"{label} has unexpected matched references")
    else:
        _require(not record["negative_event_ids"] and record["matched_reference_ids"],
                 f"{label} has invalid positive comparator IDs")


def _add_unique(seen, value, label):
    _require(value not in seen, f"Duplicate {label}")
    seen.add(value)


def validate(protocol, evidence):
    """Return an in-memory receipt or raise ValueError for a refused protocol.

    The controller supplies trusted evidence externally. Validation does not
    authenticate its acquisition or authorize real corpus access.
    """
    _fields(protocol, _ENVELOPE_FIELDS | {"schema_version"}, "Protocol")
    _fields(evidence, _ENVELOPE_FIELDS, "Evidence")
    version = protocol["schema_version"]
    _require(type(version) is int and version == 1, "Invalid schema version")
    _validate_reference(protocol, "Protocol")
    _validate_reference(evidence, "Evidence")

    records = protocol["records"]
    trusted_records = evidence["records"]
    _require(type(records) is list, "Protocol records must be a list")
    _require(isinstance(trusted_records, Mapping)
             and all(_is_string(key) for key in trusted_records),
             "Evidence records must map record IDs to records")

    record_ids, wavs, events, references = set(), set(), set(), set()
    negative_wavs = 0
    for index, record in enumerate(records):
        label = f"Protocol record {index}"
        _fields(record, _RECORD_FIELDS | {"id"}, label)
        record_id = record["id"]
        _require(_is_string(record_id), f"{label} has an invalid ID")
        _add_unique(record_ids, record_id, "record ID")
        _validate_record(record, label)
        _add_unique(wavs, record["wav"].casefold(), "WAV")
        for event in record["negative_event_ids"]:
            _add_unique(events, event, "negative event ID")
        for reference in record["matched_reference_ids"]:
            _add_unique(references, reference, "matched reference ID")
        if record["coverage"] == "exhaustive_no_chirp":
            negative_wavs += 1

        _require(record_id in trusted_records, f"{label} is missing from evidence")
        trusted = trusted_records[record_id]
        trusted_label = f"Evidence for protocol record {index}"
        _fields(trusted, _RECORD_FIELDS, trusted_label)
        _validate_record(trusted, trusted_label)
        for field in sorted(_RECORD_FIELDS):
            _require(record[field] == trusted[field], f"{label} differs from evidence in {field}")

    _require(len(record_ids) == len(trusted_records), "Evidence contains extra records")
    _require(negative_wavs == 184, "Expected 184 negative WAVs")
    _require(len(events) == 653, "Expected 653 negative event IDs")
    _require(len(references) == 153, "Expected 153 matched reference IDs")
    return {
        "schema_version": version,
        "reference_run": _RUN,
        "reference_result_sha256": _RESULT_SHA,
        "negative_wavs": negative_wavs,
        "negative_events": len(events),
        "matched_references": len(references),
        "real_execution_authorized": False,
    }
