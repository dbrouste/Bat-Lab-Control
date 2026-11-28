import unittest
from copy import deepcopy
from types import MappingProxyType

from scripts.p45b_preflight import validate


def synthetic_inputs():
    records = []
    for index in range(185):
        negative = index < 184
        records.append({
            "id": f"record-{index}",
            "partition": "calibration",
            "coverage": "exhaustive_no_chirp" if negative else "partial_positive",
            "session": "synthetic-session",
            "wav": f"calibration/session/{index}.wav",
            "wav_sha256": "a" * 64,
            "annotation_sha256": "b" * 64,
            "provenance": "synthetic-controller",
            "negative_event_ids": [f"event-{index}-{n}" for n in range(3 + (index < 101))]
            if negative else [],
            "matched_reference_ids": [] if negative else [f"ref-{n}" for n in range(153)],
        })
    reference = {
        "reference_run": 46079218969,
        "reference_result_sha256": "bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0",
    }
    protocol = {**reference, "schema_version": 1, "records": records}
    evidence = {**reference, "records": {
        record["id"]: {key: deepcopy(value) for key, value in record.items() if key != "id"}
        for record in records
    }}
    return protocol, evidence


class PreflightTests(unittest.TestCase):
    def test_valid_protocol(self):
        protocol, evidence = synthetic_inputs()
        before = deepcopy((protocol, evidence))
        receipt = validate(protocol, MappingProxyType(evidence))
        self.assertEqual(receipt["negative_wavs"], 184)
        self.assertEqual(receipt["negative_events"], 653)
        self.assertEqual(receipt["matched_references"], 153)
        self.assertIs(receipt["real_execution_authorized"], False)
        self.assertEqual((protocol, evidence), before)

    def test_unsafe_paths_even_when_evidence_agrees(self):
        for wav in (
            "", "/calibration/a.wav", "other/a.wav", "calibration/a.flac",
            "calibration//a.wav", "calibration/./a.wav", "calibration/../a.wav",
            "calibration/C:a.wav", "calibration/a\\b.wav", "calibration/a\x00.wav",
            "calibration/a\x85.wav", "calibration/a.wav/",
            "calibration/NUL.wav", "calibration/COM¹.wav", "calibration/CONOUT$.wav",
            "calibration/NUL .wav", "calibration/COM1 .wav", "calibration/LPT¹ .wav",
            "calibration/folder./a.wav", "calibration/folder /a.wav", "calibration/a?b.wav",
        ):
            with self.subTest(wav=wav):
                protocol, evidence = synthetic_inputs()
                protocol["records"][0]["wav"] = evidence["records"]["record-0"]["wav"] = wav
                with self.assertRaisesRegex(ValueError, "WAV path|invalid wav"):
                    validate(protocol, evidence)

    def test_case_only_windows_aliases_are_duplicate_wavs(self):
        protocol, evidence = synthetic_inputs()
        first, second = protocol["records"][:2]
        second["wav"] = first["wav"].replace("session", "SESSION")
        evidence["records"][second["id"]]["wav"] = second["wav"]
        with self.assertRaisesRegex(ValueError, "Duplicate WAV"):
            validate(protocol, evidence)

    def test_forged_provenance(self):
        protocol, evidence = synthetic_inputs()
        protocol["records"][0]["provenance"] = "forged"
        with self.assertRaisesRegex(ValueError, "differs from evidence in provenance"):
            validate(protocol, evidence)

    def test_wrong_per_record_event_counts_with_same_total(self):
        protocol, evidence = synthetic_inputs()
        first, second = protocol["records"][:2]
        second["negative_event_ids"].append(first["negative_event_ids"].pop())
        with self.assertRaisesRegex(ValueError, "differs from evidence in negative_event_ids"):
            validate(protocol, evidence)

    def test_exact_id_lists(self):
        for index, field in ((0, "negative_event_ids"), (184, "matched_reference_ids")):
            with self.subTest(field=field):
                protocol, evidence = synthetic_inputs()
                protocol["records"][index][field][0] = "replacement"
                with self.assertRaisesRegex(ValueError, f"differs from evidence in {field}"):
                    validate(protocol, evidence)

    def test_evidence_requires_exact_record_keys(self):
        for key in ("record-0", "extra"):
            with self.subTest(key=key):
                protocol, evidence = synthetic_inputs()
                if key in evidence["records"]:
                    del evidence["records"][key]
                else:
                    evidence["records"][key] = deepcopy(evidence["records"]["record-0"])
                with self.assertRaisesRegex(ValueError, "missing from evidence|extra records"):
                    validate(protocol, evidence)

    def test_invalid_fields_and_types(self):
        for target, field, value in (
            ("protocol", "schema_version", True),
            ("protocol", "schema_version", 1.0),
            ("protocol", "extra", None),
            ("evidence", "reference_run", 46079218969.0),
            ("evidence", "reference_result_sha256", "a" * 64),
            ("evidence", "schema_version", 1),
            ("record", "annotation_sha256", "A" * 64),
            ("record", "session", float("nan")),
            ("record", "negative_event_ids", [float("inf")]),
            ("record", "matched_reference_ids", ()),
            ("trusted", "id", "record-0"),
            ("trusted", "matched_reference_ids", ()),
        ):
            with self.subTest(target=target, field=field, value=value):
                protocol, evidence = synthetic_inputs()
                mappings = {"protocol": protocol, "evidence": evidence,
                            "record": protocol["records"][0],
                            "trusted": evidence["records"]["record-0"]}
                mappings[target][field] = value
                with self.assertRaises(ValueError):
                    validate(protocol, evidence)

    def test_missing_fields(self):
        protocol, evidence = synthetic_inputs()
        del evidence["records"]["record-0"]["session"]
        with self.assertRaisesRegex(ValueError, "invalid fields"):
            validate(protocol, evidence)

    def test_duplicate_identifiers_and_wavs(self):
        for field in ("id", "wav", "negative_event_ids", "matched_reference_ids"):
            with self.subTest(field=field):
                protocol, evidence = synthetic_inputs()
                if field == "id":
                    protocol["records"].append(deepcopy(protocol["records"][0]))
                else:
                    index = 184 if field == "matched_reference_ids" else 1
                    record = protocol["records"][index]
                    if field == "wav":
                        record[field] = protocol["records"][0][field]
                    elif field == "negative_event_ids":
                        record[field][0] = protocol["records"][0][field][0]
                    else:
                        record[field][0] = record[field][1]
                    evidence["records"][record["id"]][field] = deepcopy(record[field])
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    validate(protocol, evidence)

    def test_label_roles(self):
        for index, field, value in (
            (0, "matched_reference_ids", ["unexpected-reference"]),
            (184, "negative_event_ids", ["unexpected-negative"]),
            (184, "matched_reference_ids", []),
            (0, "coverage", "partial"),
            (0, "partition", "test"),
        ):
            with self.subTest(index=index, field=field, value=value):
                protocol, evidence = synthetic_inputs()
                record = protocol["records"][index]
                record[field] = evidence["records"][record["id"]][field] = value
                with self.assertRaises(ValueError):
                    validate(protocol, evidence)

    def test_required_totals_even_when_evidence_agrees(self):
        for index, field, message in (
            (0, None, "184 negative WAVs"),
            (0, "negative_event_ids", "653 negative event IDs"),
            (184, "matched_reference_ids", "153 matched reference IDs"),
        ):
            with self.subTest(field=field):
                protocol, evidence = synthetic_inputs()
                record = protocol["records"][index]
                if field is None:
                    protocol["records"].pop(index)
                    del evidence["records"][record["id"]]
                else:
                    record[field].pop()
                    evidence["records"][record["id"]][field].pop()
                with self.assertRaisesRegex(ValueError, message):
                    validate(protocol, evidence)
