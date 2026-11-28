"""Controller-owned acceptance fixtures. No real data or external I/O."""
import copy
import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
RUN = 46079218969
PIN = "bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0"


def fixture():
    records = []
    event = 0
    for i in range(184):
        count = 4 if i < 101 else 3  # 404 + 249 = 653
        row = dict(id="negative-%d" % i, partition="calibration",
                   coverage="exhaustive_no_chirp", session="fictional-session",
                   wav="calibration/negative-%d.wav" % i, wav_sha256="a" * 64,
                   annotation_sha256="b" * 64, provenance="fictional-reviewed-negative",
                   negative_event_ids=["event-%d" % j for j in range(event, event + count)],
                   matched_reference_ids=[])
        event += count
        records.append(row)
    records.append(dict(id="positive", partition="calibration", coverage="partial_positive",
                        session="fictional-positive", wav="calibration/positive.wav",
                        wav_sha256="c" * 64, annotation_sha256="d" * 64,
                        provenance="fictional-paired-annotations", negative_event_ids=[],
                        matched_reference_ids=["reference-%d" % j for j in range(153)]))
    protocol = dict(schema_version=1, reference_run=RUN, reference_result_sha256=PIN, records=records)
    evidence = dict(reference_run=RUN, reference_result_sha256=PIN,
                    records={r["id"]: {k: copy.deepcopy(v) for k, v in r.items() if k != "id"}
                             for r in records})
    return protocol, evidence


@unittest.skipUnless((Path(__file__).resolve().parents[1] / "scripts/p45b_preflight.py").is_file(),
                     "preflight implementation has not been generated yet")
class PreflightAcceptance(unittest.TestCase):
    def setUp(self):
        from scripts.p45b_preflight import validate
        self.validate = validate
        self.protocol, self.evidence = fixture()

    def refused(self, mutate):
        protocol, evidence = copy.deepcopy(self.protocol), copy.deepcopy(self.evidence)
        mutate(protocol, evidence)
        with self.assertRaises(ValueError):
            self.validate(protocol, evidence)

    def test_approved_synthetic_cohort(self):
        result = self.validate(self.protocol, self.evidence)
        self.assertEqual((result["negative_wavs"], result["negative_events"], result["matched_references"]),
                         (184, 653, 153))
        self.assertIs(result["real_execution_authorized"], False)

    def test_reference_pins_and_types(self):
        for key, value in (("schema_version", True), ("reference_run", True),
                           ("reference_run", 1), ("reference_result_sha256", "a" * 64)):
            with self.subTest(key=key, value=value):
                self.refused(lambda p, e: p.update({key: value}))

    def test_unknown_missing_fields_and_evidence(self):
        self.refused(lambda p, e: p.update(approval=True))
        self.refused(lambda p, e: p.pop("records"))
        self.refused(lambda p, e: e["records"].pop("positive"))
        self.refused(lambda p, e: p["records"][0].update(approved=True))
        self.refused(lambda p, e: e.update(approved=True))

    def test_partition_and_scope(self):
        for key, value in (("partition", "validation"), ("partition", "p3"),
                           ("coverage", "unknown"), ("provenance", ""),
                           ("wav_sha256", "bad"), ("session", None)):
            with self.subTest(key=key, value=value):
                self.refused(lambda p, e: p["records"][0].update({key: value}))

    def test_unsafe_paths_even_if_evidence_matches(self):
        for value in ("../x.wav", "/calibration/x.wav", "C:/calibration/x.wav",
                      "calibration/../x.wav", "calibration//x.wav", "calibration/./x.wav",
                      "calibration\\x.wav", "validation/x.wav", "calibration/x.wav:ads",
                      "calibration/x\n.wav", "calibration/NUL.wav", "calibration/COM¹.wav",
                      "calibration/CONOUT$.wav", "calibration/NUL .wav", "calibration/COM1 .wav",
                      "calibration/CON .suffix.wav", "calibration/LPT¹ .wav", "calibration/directory./x.wav",
                      "calibration/directory /x.wav", "calibration/a?b.wav"):
            def mutate(p, e):
                p["records"][0]["wav"] = value
                e["records"]["negative-0"]["wav"] = value
            with self.subTest(path=value):
                self.refused(mutate)

    def test_case_aliases_are_duplicate_wavs_on_windows(self):
        def mutate(p, e):
            p["records"][1]["wav"] = p["records"][0]["wav"].upper().replace("CALIBRATION/", "calibration/")
            e["records"]["negative-1"]["wav"] = p["records"][1]["wav"]
        self.refused(mutate)

    def test_provenance_and_events_must_match_trusted_evidence(self):
        for key, value in (("provenance", "invented"), ("annotation_sha256", "f" * 64),
                           ("negative_event_ids", ["substituted"] * 4)):
            self.refused(lambda p, e: p["records"][0].update({key: value}))
        def exchange(p, e):
            # Aggregate counts remain correct, per-record attribution is wrong.
            a, b = p["records"][:2]
            a["negative_event_ids"][0], b["negative_event_ids"][0] = b["negative_event_ids"][0], a["negative_event_ids"][0]
        self.refused(exchange)

    def test_duplicate_counts_and_partial_positives(self):
        self.refused(lambda p, e: p["records"].append(copy.deepcopy(p["records"][0])))
        self.refused(lambda p, e: p["records"].pop(0))
        self.refused(lambda p, e: p["records"][0]["negative_event_ids"].pop())
        self.refused(lambda p, e: p["records"][-1]["matched_reference_ids"].pop())
        self.refused(lambda p, e: p["records"][-1]["negative_event_ids"].append("unmatched-positive"))

    def test_matching_evidence_cannot_override_fixed_safety_contract(self):
        def reconcile(protocol, evidence):
            evidence.update(reference_run=protocol["reference_run"],
                            reference_result_sha256=protocol["reference_result_sha256"],
                            records={r["id"]: {k: copy.deepcopy(v) for k, v in r.items() if k != "id"}
                                     for r in protocol["records"]})
        changes = [lambda p: p.update(reference_run=1),
                   lambda p: p.update(reference_result_sha256="f" * 64),
                   lambda p: p["records"].pop(0),
                   lambda p: p["records"][0]["negative_event_ids"].pop(),
                   lambda p: p["records"][-1]["matched_reference_ids"].pop(),
                   lambda p: p["records"][0]["negative_event_ids"].__setitem__(0, "event-4"),
                   lambda p: p["records"][-1]["negative_event_ids"].append("unmatched-positive"),
                   lambda p: p["records"][0].update(partition="validation"),
                   lambda p: p["records"][0].update(coverage="partial_positive")]
        for change in changes:
            def mutate(p, e):
                change(p)
                reconcile(p, e)
            self.refused(mutate)
