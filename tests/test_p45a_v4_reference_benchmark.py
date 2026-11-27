"""P4.5a contracts: fictional protocols/audio; production APIs mocked, no corpus."""
import copy
import hashlib
import json
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

from scripts import p45a_v4_reference_benchmark as b


def protocol():
    rows = []
    for partition in b.PARTITIONS:
        for session in range(2):
            for coverage in ("partial_positive", "exhaustive_no_chirp", "unknown"):
                token = f"{partition}_{session}_{coverage}"
                rows.append(dict(record_id=token, partition=partition, session_id=f"{partition}_{session}",
                    recording_group=token, session_evidence_ref="fictional_session_log",
                    wav=f"{partition}/wav/{token}.wav", wav_sha256=b.digest(token),
                    annotation=f"{partition}/annotations/{token}.json", annotation_sha256=b.digest(token + "ann"),
                    annotation_key=token + ".wav", coverage=coverage, exhaustive_review=coverage == "exhaustive_no_chirp",
                    review_ref="fictional_review", duration_s=.1))
    return dict(schema_version=1, authorization=dict(issue=112, approved_by="fictional_reviewer",
        approved_utc="2026-11-27T00:00:00Z", session_provenance_ref="fictional_session_registry"),
        baseline=dict(detector_sha=b.DETECTOR_SHA, geometry_sha=b.GEOMETRY_SHA, options=copy.deepcopy(b.OPTIONS)), records=rows)


def annotation(row):
    return dict(files={row["annotation_key"]: dict(review_status=("no_chirp" if row["exhaustive_review"] else "reviewed"),
        chirps=[dict(chirp_id=1, source="manual", status="validated", points=[
            dict(t_ms=10., f_khz=30.), dict(t_ms=20., f_khz=20.)])]
        if row["coverage"] == "partial_positive" else [])})


def fake_runtime():
    detector = SimpleNamespace(detect_candidates_snr_blobs=Mock(return_value=[dict(time_mid=.015, peak_freq_hz=25000.)]))
    def manual(entry):
        return [(c["chirp_id"], np.array([.01, .02]), np.array([30000., 20000.]),
                 lambda t: np.interp(t, [.01, .02], [30000., 20000.]))
                for c in entry["chirps"] if c.get("source") == "manual" and c.get("status") == "validated"]
    bench = SimpleNamespace(_manual_annotations=Mock(side_effect=manual),
        match_candidates=Mock(side_effect=lambda candidates, refs, **kwargs: [(0, 0)] if refs else []),
        track_reassigned_candidate=Mock(return_value=np.array([[.01, 30000.], [.02, 20000.]])),
        ReferenceSNR=SimpleNamespace(from_audio=Mock(return_value="fictional_snr")),
        compare_trajectory=Mock(return_value={k: (1. if "coverage" in k else 0.) for k in b.ERROR_FIELDS}))
    return detector, bench


def outcome(record, matched=1, events=1):
    positive = record["coverage"] == "partial_positive"
    return dict(**{k: record[k] for k in ("record_id", "partition", "session_id", "coverage", "duration_s")},
        state="known", references=2 if positive else 0, matched=matched if positive else 0,
        events=events, tracks=1, tracking_unknown=0, tracking_failures=[], details=[])


class ProtocolTests(unittest.TestCase):
    def test_accepts_both_scoped_partitions(self):
        self.assertEqual(len(b.validate_protocol(protocol())), 12)

    def test_forbidden_partitions_rejected_before_io(self):
        for partition in ("test", "p3", "development", "unknown", "Validation"):
            p = protocol()
            p["records"][-1]["partition"] = partition
            with self.subTest(partition=partition), patch.object(Path, "open", side_effect=AssertionError("IO")):
                with self.assertRaises(ValueError):
                    b.validate_protocol(p)

    def test_missing_validation_never_substituted(self):
        p = protocol()
        p["records"] = [r for r in p["records"] if r["partition"] == "calibration"]
        with self.assertRaisesRegex(ValueError, "both approved"):
            b.validate_protocol(p)

    def test_path_traversal_windows_aliases_and_embargo(self):
        for name in ("test/wav/a.wav", "calibration/wav/../../test/a.wav", "calibration/wav//a.wav",
                     "calibration/wav/p3/a.wav", "calibration/wav/a.wav:stream", "calibration/wav/a./x.wav",
                     "C:/test/a.wav", "calibration\\wav\\a.wav", "calibration/wav/a.json"):
            p = protocol()
            p["records"][0]["wav"] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                b.validate_protocol(p)

    def test_duplicates_and_casefold_leakage(self):
        for key in ("record_id", "recording_group", "wav_sha256", "session_id", "annotation_sha256"):
            p = protocol()
            p["records"][6][key] = p["records"][0][key].upper() if key in ("record_id", "recording_group", "session_id") else p["records"][0][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                b.validate_protocol(p)

    def test_no_negative_inference_and_closed_schema(self):
        for field, value in (("coverage", "negative"), ("exhaustive_review", 1),
                             ("duration_s", float("nan")), ("review_ref", ""), ("session_evidence_ref", "")):
            p = protocol()
            p["records"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                b.validate_protocol(p)
        p = protocol()
        p["variant"] = "p45b"
        with self.assertRaises(ValueError):
            b.validate_protocol(p)

    def test_frozen_configuration_rejects_changes_and_boolean_alias(self):
        for field, value in (("slope_filter_mode", "adaptive_v3"), ("hop", 128), ("complete_ends", 1)):
            p = protocol()
            p["baseline"]["options"][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "configuration"):
                b.validate_protocol(p)

    def test_negative_review_conflicts_and_reference_filtering(self):
        _, bench = fake_runtime()
        p = protocol()
        positive, negative = p["records"][:2]
        self.assertEqual(len(b.references(annotation(positive), positive, bench)), 1)
        self.assertEqual(b.references(annotation(negative), negative, bench), [])
        doc = annotation(negative)
        doc["files"][negative["annotation_key"]]["review_status"] = "unknown"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            b.references(doc, negative, bench)
        doc = annotation(positive)
        doc["files"][positive["annotation_key"]]["chirps"][0]["points"].reverse()
        with self.assertRaisesRegex(ValueError, "nonmonotonic"):
            b.references(doc, positive, bench)
        doc = annotation(positive)
        bench._manual_annotations.return_value = []
        bench._manual_annotations.side_effect = None
        with self.assertRaisesRegex(ValueError, "silently filtered"):
            b.references(doc, positive, bench)


    def test_reviewed_negative_ignores_only_untouched_automatic_drafts(self):
        row = protocol()["records"][1]
        for edited in ("absent", False):
            doc = annotation(row)
            proposal = dict(chirp_id=7, source="automatic", status="draft",
                            points=[dict(t_ms=-999, f_khz=-999)])
            if edited != "absent":
                proposal["edited"] = edited
            doc["files"][row["annotation_key"]]["chirps"] = [proposal]
            before = copy.deepcopy(doc)
            _, bench = fake_runtime()
            with self.subTest(edited=edited):
                self.assertEqual(b.references(doc, row, bench), [])
                self.assertEqual(doc, before)
                bench._manual_annotations.assert_called_once_with(
                    doc["files"][row["annotation_key"]])

    def test_negative_draft_exception_rejects_human_or_ambiguous_entries(self):
        row = protocol()["records"][1]
        good = dict(source="automatic", status="draft")
        invalid = [
            None, "proposal", [],
            dict(source="manual", status="draft"),
            dict(source="manual", status="validated",
                 annotation_quality=dict(status="excluded")),
            dict(source="automatic", status="validated"),
            dict(source="automatic", status="pending"),
            dict(source="automatic", status=None),
            dict(source="automatic"),
            dict(status="draft"),
            dict(source="unknown", status="draft"),
            dict(source="automatic", status="draft", edited=True),
            dict(source="automatic", status="draft", edited=0),
            dict(source="automatic", status="draft", edited=None),
            dict(source="automatic", status="draft", edited="false"),
        ]
        for bad in invalid:
            doc = annotation(row)
            doc["files"][row["annotation_key"]]["chirps"] = [good, bad]
            before = copy.deepcopy(doc)
            _, bench = fake_runtime()
            with self.subTest(proposal=bad):
                with self.assertRaisesRegex(ValueError, "conflicts"):
                    b.references(doc, row, bench)
                bench._manual_annotations.assert_not_called()
                self.assertEqual(doc, before)

    def test_automatic_drafts_do_not_establish_negative_coverage(self):
        row = protocol()["records"][1]
        doc = annotation(row)
        doc["files"][row["annotation_key"]].update(review_status="unknown",
            chirps=[dict(source="automatic", status="draft")])
        _, bench = fake_runtime()
        with self.assertRaisesRegex(ValueError, "conflicts"):
            b.references(doc, row, bench)
        bench._manual_annotations.assert_not_called()
        declared = protocol()
        declared["records"][1]["exhaustive_review"] = False
        with self.assertRaises(ValueError):
            b.validate_protocol(declared)


class MeasurementTests(unittest.TestCase):
    def test_negative_events_come_from_v4_not_stored_automatic_drafts(self):
        row = protocol()["records"][1]
        doc = annotation(row)
        doc["files"][row["annotation_key"]]["chirps"] = [
            dict(chirp_id=i, source="automatic", status="draft") for i in range(17)]
        detector, bench = fake_runtime()
        detector.detect_candidates_snr_blobs.return_value *= 2
        before = copy.deepcopy(doc)
        refs = b.references(doc, row, bench)
        measured = b.measure(np.zeros(100), 1000, row, refs, detector, bench)
        self.assertEqual(refs, [])
        self.assertEqual((measured["references"], measured["matched"],
                          measured["events"], measured["tracks"]), (0, 0, 2, 2))
        summary = b.aggregate([dict(coverage=row["coverage"], duration_s=.1, **measured)])
        self.assertEqual(summary["reviewed_negative_records"], 1)
        self.assertEqual(summary["events_per_negative_record"], 2)
        self.assertEqual(bench.track_reassigned_candidate.call_count, 2)
        bench.ReferenceSNR.from_audio.assert_not_called()
        self.assertEqual(doc, before)

    def test_calls_actual_production_interfaces_with_fixed_options(self):
        detector, bench = fake_runtime()
        row = protocol()["records"][0]
        refs = b.references(annotation(row), row, bench)
        result = b.measure(np.zeros((100, 2)), 1000, row, refs, detector, bench)
        self.assertEqual((result["references"], result["matched"], result["events"], result["tracks"]), (1, 1, 1, 1))
        self.assertEqual(result["details"][0]["state"], "tracked")
        self.assertEqual(detector.detect_candidates_snr_blobs.call_args.kwargs, {"slope_filter_mode": "adaptive_v4"})
        self.assertEqual(bench.track_reassigned_candidate.call_args.kwargs,
            dict(n_fft=None, hop=None, use_broad_seed=True, complete_ends=True, trim_echo_rebound=True, diagnostics={}))
        self.assertEqual(bench.compare_trajectory.call_args.kwargs["geometry_mode"], "square_normals_v1")

    def test_tracking_is_label_independent_including_unmatched_candidates(self):
        detector, bench = fake_runtime()
        detector.detect_candidates_snr_blobs.return_value *= 2
        row = protocol()["records"][0]
        refs = b.references(annotation(row), row, bench)
        b.measure(np.zeros(100), 1000, row, refs, detector, bench)
        calls = list(bench.track_reassigned_candidate.call_args_list)
        bench.track_reassigned_candidate.reset_mock()
        b.measure(np.zeros(100), 1000, row, [], detector, bench)
        self.assertEqual(len(calls), 2)
        self.assertEqual(bench.track_reassigned_candidate.call_count, 2)
        for before, after in zip(calls, bench.track_reassigned_candidate.call_args_list):
            np.testing.assert_array_equal(before.args[0], after.args[0])
            self.assertEqual(before.args[1:], after.args[1:])
            self.assertEqual(before.kwargs, after.kwargs)

    def test_tracker_exception_preserves_unknown_without_zero_errors(self):
        detector, bench = fake_runtime()
        bench.track_reassigned_candidate.side_effect = RuntimeError("fictional failure")
        row = protocol()["records"][0]
        result = b.measure(np.zeros(100), 1000, row, b.references(annotation(row), row, bench), detector, bench)
        self.assertEqual((result["matched"], result["tracking_unknown"]), (1, 1))
        self.assertEqual(result["details"][0]["state"], "unknown")
        self.assertTrue(all(result["details"][0][k] is None for k in b.ERROR_FIELDS))
        bench.compare_trajectory.assert_not_called()

    def test_no_track_is_distinct_from_unknown_and_missed_detection(self):
        detector, bench = fake_runtime()
        bench.track_reassigned_candidate.return_value = None
        row = protocol()["records"][0]
        result = b.measure(np.zeros(100), 1000, row, b.references(annotation(row), row, bench), detector, bench)
        self.assertEqual(result["details"][0]["state"], "no_track")
        self.assertEqual(result["tracking_unknown"], 0)
        detector.detect_candidates_snr_blobs.return_value = []
        bench.match_candidates.side_effect = None
        bench.match_candidates.return_value = []
        result = b.measure(np.zeros(100), 1000, row, b.references(annotation(row), row, bench), detector, bench)
        self.assertEqual(result["details"][0]["state"], "not_matched")

    def test_audio_and_duration_mismatch_fail_closed(self):
        detector, bench = fake_runtime()
        for samples in (np.zeros(50), np.full(100, np.nan), np.zeros((100, 2, 1))):
            with self.assertRaises(ValueError):
                b.measure(samples, 1000, protocol()["records"][0], [], detector, bench)
        detector.detect_candidates_snr_blobs.assert_not_called()


class StatisticsTests(unittest.TestCase):
    def test_hand_counts_and_zero_denominators(self):
        p = protocol()
        rows = [outcome(p["records"][0], matched=1), outcome(p["records"][3], matched=2),
                outcome(p["records"][1], events=3), outcome(p["records"][4], events=0)]
        result = b.aggregate(rows)
        self.assertEqual(result["available_reference_recall"], .75)
        self.assertEqual(result["events_per_negative_record"], 1.5)
        self.assertEqual(result["events_per_negative_hour"], 54000)
        self.assertEqual(result["negative_records_with_events"], 1)
        self.assertIsNone(b.aggregate([])["available_reference_recall"])
        self.assertIsNone(b.aggregate([])["events_per_negative_hour"])
        self.assertNotIn("precision", result)
        self.assertNotIn("specificity", result)

    def test_unknown_coverage_is_excluded_not_negative(self):
        row = protocol()["records"][2]
        row = {k: row[k] for k in ("record_id", "partition", "session_id", "coverage", "duration_s")}
        row.update(state="excluded", reason="unknown_annotation_coverage")
        result = b.aggregate([row])
        self.assertEqual(result["reviewed_negative_records"], 0)
        self.assertEqual(result["excluded_records"], 1)
        self.assertIsNone(result["events_per_negative_record"])

    def test_session_cluster_bootstrap_hand_bounds_and_repeatability(self):
        p = protocol()
        rows = [outcome(p["records"][0], matched=0), outcome(p["records"][3], matched=2)]
        result = b.uncertainty(rows)
        self.assertEqual(result, b.uncertainty(rows))
        self.assertEqual(result["intervals"]["available_reference_recall"]["low"], 0)
        self.assertEqual(result["intervals"]["available_reference_recall"]["high"], 1)
        interval = b.uncertainty(rows[:1])["intervals"]["available_reference_recall"]
        self.assertIsNone(interval["low"])
        self.assertEqual(interval["sessions"], 1)

    def test_partition_reports_stay_separate(self):
        p = protocol()
        rows = [outcome(p["records"][0], matched=0), outcome(p["records"][6], matched=2)]
        report = b.build_report(rows, "a" * 64)
        self.assertEqual([g["metrics"]["available_reference_recall"] for g in report["partitions"]], [0, 1])
        for key in ("p3_opened", "v4_modified", "annotations_modified", "manifest_modified",
                    "scientific_merge_authorized", "variant_comparison_run"):
            self.assertIs(report[key], False)
        self.assertEqual(json.loads(b.canonical(report)), report)


class IOTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="p45a_fictional_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dataset = self.root / "data"
        self.processing, self.geometry = self.root / "processing", self.root / "geometry"
        self.proto = self.root / "scope" / "p45a_protocol.json"
        self.proto.parent.mkdir()
        self.p = protocol()
        for index, row in enumerate(self.p["records"]):
            wav, ann = self.dataset / row["wav"], self.dataset / row["annotation"]
            wav.parent.mkdir(parents=True, exist_ok=True)
            ann.parent.mkdir(parents=True, exist_ok=True)
            # Unique bytes for each recording, even across sessions/partitions.
            samples = np.zeros(1000)
            samples[index] = .1 + index * .01
            sf.write(wav, samples, 10000, subtype="FLOAT")
            ann.write_text(json.dumps(annotation(row)), encoding="utf-8")
            row["wav_sha256"], row["annotation_sha256"] = b.sha256(wav), b.sha256(ann)
        self.save()

    def save(self):
        self.proto.write_text(json.dumps(self.p), encoding="utf-8")
        self.sha = b.sha256(self.proto)

    def execute(self, output=None):
        return b.execute(self.proto, self.sha, self.dataset, self.processing, self.geometry,
                         output or self.root / "report")

    def test_end_to_end_fictional_audio_repeatable_and_read_only(self):
        before = {path: b.sha256(path) for path in [self.proto, *self.dataset.rglob("*.wav"), *self.dataset.rglob("*.json")]}
        runtime = fake_runtime()
        with patch.object(b, "load_runtime", return_value=runtime), patch.object(b, "source_pin"), \
             patch.object(Path, "rglob", side_effect=AssertionError("discovery forbidden")), \
             patch.object(Path, "glob", side_effect=AssertionError("discovery forbidden")):
            report = self.execute()
            repeated = self.execute(self.root / "repeat")
        self.assertEqual(report, repeated)
        self.assertEqual(len(report["rows"]), 12)
        self.assertEqual(report["exclusions"], {"unknown_annotation_coverage": 4})
        self.assertEqual(before, {path: b.sha256(path) for path in before})
        self.assertEqual(json.loads((self.root / "report/summary.json").read_text()), report)
        self.assertEqual(set(p.name for p in (self.root / "report").iterdir()), {"summary.json", "records.csv"})

    def test_protocol_hash_and_roster_checked_before_runtime_or_wavs(self):
        self.p["records"][-1]["wav"] = "test/wav/embargo.wav"
        self.save()
        with patch.object(b, "load_runtime") as runtime, patch.object(sf, "read") as audio:
            with self.assertRaises(ValueError):
                self.execute()
        runtime.assert_not_called()
        audio.assert_not_called()
        self.assertFalse((self.root / "report").exists())

    def test_protocol_parses_verified_bytes_without_reopening_text(self):
        approved = copy.deepcopy(self.p)
        replacement = copy.deepcopy(self.p)
        replacement["authorization"]["approved_by"] = "unapproved_replacement"
        original = Path.read_text
        def untrusted_text(path, *args, **kwargs):
            if path == self.proto:
                return json.dumps(replacement)
            return original(path, *args, **kwargs)
        with patch.object(Path, "read_text", untrusted_text), \
             patch.object(b, "validate_protocol", wraps=b.validate_protocol) as validate, \
             patch.object(b, "load_runtime", return_value=fake_runtime()), \
             patch.object(b, "source_pin"):
            self.execute()
        validate.assert_called_once_with(approved)

    def test_protocol_changed_verified_buffer_rejected_before_corpus(self):
        changed = copy.deepcopy(self.p)
        changed["authorization"]["approved_by"] = "unapproved_replacement"
        bad_bytes = json.dumps(changed).encode()
        original = Path.open
        def replaced(path, *args, **kwargs):
            if path == self.proto and args and args[0] == "rb":
                return io.BytesIO(bad_bytes)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", replaced), patch.object(b, "scoped_file") as corpus, \
             patch.object(b, "load_runtime") as runtime, patch.object(sf, "read") as audio:
            with self.assertRaisesRegex(ValueError, "approved protocol SHA mismatch"):
                self.execute()
        corpus.assert_not_called()
        runtime.assert_not_called()
        audio.assert_not_called()
        self.assertFalse((self.root / "report").exists())

    def test_annotation_swap_restored_on_audio_read_is_rejected(self):
        row = sorted(self.p["records"], key=lambda r: (r["partition"], r["record_id"]))[0]
        target = self.dataset / row["annotation"]
        original = target.read_bytes()
        altered = annotation(row)
        altered["files"][row["annotation_key"]]["chirps"] = [
            dict(source="automatic", status="draft")]
        def runtime(*args):
            target.write_text(json.dumps(altered), encoding="utf-8")
            return fake_runtime()
        original_read = sf.read
        def restore_on_decode(*args, **kwargs):
            result = original_read(*args, **kwargs)
            target.write_bytes(original)
            return result
        try:
            with patch.object(b, "load_runtime", side_effect=runtime), \
                 patch.object(sf, "read", side_effect=restore_on_decode) as decode, \
                 patch.object(b, "source_pin"):
                with self.assertRaisesRegex(ValueError, "scoped input SHA mismatch"):
                    self.execute()
            decode.assert_not_called()
            self.assertFalse((self.root / "report").exists())
        finally:
            target.write_bytes(original)

    def test_audio_swap_restored_during_decode_is_rejected(self):
        row = sorted(self.p["records"], key=lambda r: (r["partition"], r["record_id"]))[0]
        target = self.dataset / row["wav"]
        original = target.read_bytes()
        replacement = self.root / "replacement.wav"
        sf.write(replacement, np.ones(1000) * .42, 10000, subtype="FLOAT")
        bad_bytes = replacement.read_bytes()
        def runtime(*args):
            target.write_bytes(bad_bytes)
            return fake_runtime()
        original_read = sf.read
        def restore_after_decode(*args, **kwargs):
            result = original_read(*args, **kwargs)
            target.write_bytes(original)
            return result
        try:
            with patch.object(b, "load_runtime", side_effect=runtime), \
                 patch.object(sf, "read", side_effect=restore_after_decode) as decode, \
                 patch.object(b, "source_pin"):
                with self.assertRaisesRegex(ValueError, "scoped input SHA mismatch"):
                    self.execute()
            decode.assert_not_called()
            self.assertFalse((self.root / "report").exists())
        finally:
            target.write_bytes(original)

    def test_decoder_receives_only_verified_memory_buffer(self):
        original_read = sf.read
        seen = []
        def decode(stream, *args, **kwargs):
            self.assertIsInstance(stream, io.BytesIO)
            raw = stream.getvalue()
            self.assertIn(hashlib.sha256(raw).hexdigest(),
                          {r["wav_sha256"] for r in self.p["records"]})
            seen.append(stream)
            return original_read(stream, *args, **kwargs)
        with patch.object(b, "load_runtime", return_value=fake_runtime()), \
             patch.object(b, "source_pin"), patch.object(sf, "read", side_effect=decode):
            self.execute()
        self.assertEqual(len(seen), 8)

    def test_verified_json_rejects_nonfinite_literals_and_float_overflow(self):
        path = self.root / "nonfinite.json"
        for value in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
            path.write_text('{"value":' + value + '}', encoding="utf-8")
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "nonfinite JSON"):
                b.read_verified_json(path, b.sha256(path))

    def test_duplicate_protocol_keys_and_byte_limit_fail_before_runtime(self):
        raw = json.dumps(self.p)
        self.proto.write_text(raw[:-1] + ', "schema_version": 1}', encoding="utf-8")
        self.sha = b.sha256(self.proto)
        with patch.object(b, "load_runtime") as runtime:
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                self.execute()
        runtime.assert_not_called()
        self.save()
        with patch.object(b, "MAX_AUDIO_BYTES", 1), patch.object(b, "load_runtime") as runtime:
            with self.assertRaisesRegex(ValueError, "byte limit"):
                self.execute()
        runtime.assert_not_called()

    def test_input_hash_drift_stops_before_detector(self):
        (self.dataset / self.p["records"][0]["wav"]).write_bytes(b"changed")
        with patch.object(b, "load_runtime") as runtime:
            with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                self.execute()
        runtime.assert_not_called()

    def test_preloaded_scientific_modules_are_rejected_even_inside_pinned_root(self):
        roots = (("bat_analysis", self.processing), ("bat_analysis.detection", self.processing),
                 ("benchmark", self.processing), ("benchmark.reassignment_detector_seeds", self.processing),
                 ("chirp_geometry", self.geometry), ("chirp_geometry.core", self.geometry))
        for name, root in roots:
            stale = SimpleNamespace(__file__=str(root / "cached.py"),
                                    stale_revision="loaded_before_checkout_changed")
            with self.subTest(name=name), patch.dict(b.sys.modules, {name: stale}), \
                 patch.object(b, "source_pin") as pins, patch.object(b.importlib, "import_module") as imports:
                with self.assertRaisesRegex(ValueError, "preloaded scientific modules"):
                    b.load_runtime(self.processing, self.geometry)
                pins.assert_not_called()
                imports.assert_not_called()

    def test_fresh_scientific_imports_use_verified_roots(self):
        modules = {}
        for name, root in (("bat_analysis.detection", self.processing),
                           ("benchmark.reassignment_detector_seeds", self.processing),
                           ("chirp_geometry", self.geometry)):
            modules[name] = SimpleNamespace(__file__=str(root / (name.replace(".", "/") + ".py")),
                                            PROTOCOL=b.OPTIONS["geometry_mode"])
        def imported(name):
            b.sys.modules[name] = modules[name]
            return modules[name]
        with patch.dict(b.sys.modules, {}), patch.object(b.sys, "meta_path", list(b.sys.meta_path)), \
             patch.object(b, "source_pin", side_effect=lambda root, sha: root), \
             patch.object(b.importlib, "import_module", side_effect=imported) as imports:
            self.assertEqual(b.load_runtime(self.processing, self.geometry),
                             (modules["bat_analysis.detection"], modules["benchmark.reassignment_detector_seeds"]))
            self.assertEqual(imports.call_count, 3)

    def test_fresh_import_still_rejects_outside_transitive_scientific_module(self):
        def imported(name):
            root = self.geometry if name == "chirp_geometry" else self.processing
            module = SimpleNamespace(__file__=str(root / "approved.py"), PROTOCOL=b.OPTIONS["geometry_mode"])
            b.sys.modules[name] = module
            b.sys.modules["bat_analysis.outside"] = SimpleNamespace(__file__=str(self.root / "outside.py"))
            return module
        with patch.dict(b.sys.modules, {}), patch.object(b, "source_pin", side_effect=lambda root, sha: root), \
             patch.object(b.importlib, "import_module", side_effect=imported):
            with self.assertRaisesRegex(ValueError, "unpinned transitive import"):
                b.load_runtime(self.processing, self.geometry)



    def test_pinned_git_sources_ignore_existing_unchecked_bytecode_including_lazy_imports(self):
        import py_compile
        modules = {
            self.processing: {
                "bat_analysis/__init__.py": "",
                "bat_analysis/detection.py": 'MARKER = "pinned_detector"\n',
                "bat_analysis/late.py": 'MARKER = "pinned_late"\n',
                "benchmark/__init__.py": "",
                "benchmark/reassignment_detector_seeds.py": 'MARKER = "pinned_benchmark"\n',
            },
            self.geometry: {
                "chirp_geometry/__init__.py": 'PROTOCOL = "square_normals_v1"\nMARKER = "pinned_geometry"\n',
            },
        }
        revisions, bytecode = {}, {}
        for root, files in modules.items():
            root.mkdir()
            (root / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
            for name, code in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(code, encoding="utf-8")
            def git(*args):
                return b.subprocess.check_output(["git", "-C", str(root), *args],
                    stderr=b.subprocess.DEVNULL, text=True).strip()
            git("init", "-q")
            git("add", "--", ".")
            git("-c", "user.name=fictional", "-c", "user.email=fictional@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-qm", "fictional pinned source")
            revisions[root] = git("rev-parse", "HEAD")
            for name, code in files.items():
                if not code:
                    continue
                path = root / name
                original = path.read_bytes()
                path.write_text(code.replace("pinned_", "stale_"), encoding="utf-8")
                cached = Path(py_compile.compile(str(path), doraise=True,
                    invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH))
                bytecode[cached] = cached.read_bytes()
                path.write_bytes(original)
            self.assertEqual(git("status", "--porcelain", "--untracked-files=all"), "")
        # Prove the fixture exposes the actual -B/cache problem without importing it.
        unsafe = b.importlib.machinery.SourceFileLoader("fictional_unsafe",
            str(self.processing / "bat_analysis/detection.py")).get_code("fictional_unsafe")
        namespace = {}
        exec(unsafe, namespace)
        self.assertEqual(namespace["MARKER"], "stale_detector")
        with patch.dict(b.sys.modules, {}), patch.object(b.sys, "meta_path", list(b.sys.meta_path)), \
             patch.object(b.sys, "path", list(b.sys.path)), \
             patch.object(b, "DETECTOR_SHA", revisions[self.processing]), \
             patch.object(b, "GEOMETRY_SHA", revisions[self.geometry]):
            detector, bench = b.load_runtime(self.processing, self.geometry)
            self.assertEqual(detector.MARKER, "pinned_detector")
            self.assertEqual(bench.MARKER, "pinned_benchmark")
            self.assertEqual(b.sys.modules["chirp_geometry"].MARKER, "pinned_geometry")
            late = b.importlib.import_module("bat_analysis.late")
            self.assertEqual(late.MARKER, "pinned_late")
        for path, original in bytecode.items():
            self.assertEqual(path.read_bytes(), original)

    def test_source_pin_before_import_and_no_import_on_failure(self):
        with patch.object(b, "source_pin", side_effect=ValueError("source drift")), \
             patch.object(b.importlib, "import_module") as imports:
            with self.assertRaisesRegex(ValueError, "source drift"):
                b.load_runtime(self.processing, self.geometry)
        imports.assert_not_called()

    def test_source_pin_rejects_dirty_or_wrong_revision(self):
        for outputs in (("wrong",), (b.DETECTOR_SHA, " M detector.py")):
            with patch.object(b.subprocess, "check_output", side_effect=outputs):
                with self.assertRaisesRegex(ValueError, "SHA/worktree drift"):
                    b.source_pin(self.processing, b.DETECTOR_SHA)

    def test_post_evaluation_mutation_prevents_report(self):
        detector, bench = fake_runtime()
        consumed = sorted(self.p["records"], key=lambda r: (r["partition"], r["record_id"]))[0]
        def mutate(*args, **kwargs):
            # Mutate a WAV only after its verified buffer has already been decoded.
            (self.dataset / consumed["wav"]).write_bytes(b"changed")
            return [dict(time_mid=.015, peak_freq_hz=25000.)]
        detector.detect_candidates_snr_blobs.side_effect = mutate
        with patch.object(b, "load_runtime", return_value=(detector, bench)), patch.object(b, "source_pin"):
            with self.assertRaisesRegex(ValueError, "changed during"):
                self.execute()
        self.assertFalse((self.root / "report").exists())

    def test_output_overlap_and_reuse_rejected_before_runtime(self):
        for output in (self.dataset / "report", self.processing / "report", self.root,
                       Path(b.__file__).parent / "forbidden_report"):
            with self.subTest(output=output), patch.object(b, "load_runtime") as runtime:
                with self.assertRaises(ValueError):
                    self.execute(output)
                runtime.assert_not_called()

    def test_links_and_junctions_rejected(self):
        for method in ("is_symlink", "is_junction"):
            with patch.object(Path, method, return_value=True, create=True):
                with self.assertRaisesRegex(ValueError, "links/junctions"):
                    self.execute()

    def test_mismatched_protocol_digest(self):
        self.sha = "f" * 64
        with patch.object(b, "load_runtime") as runtime, self.assertRaisesRegex(ValueError, "protocol SHA"):
            self.execute()
        runtime.assert_not_called()


class ProtocolPreparationTests(unittest.TestCase):
    """Fictional bytes only; preparation never decodes audio or imports V4."""

    def setUp(self):
        from scripts import p45a_prepare_protocol as prep
        self.prep = prep
        self.tmp = tempfile.TemporaryDirectory(prefix="p45a-preparation-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.dataset = self.root / "scoped"
        self.dataset.mkdir()
        self.roster_path = self.root / prep.ROSTER_NAME
        self.output = self.root / "candidate"
        self.roster = protocol()
        for row in self.roster["records"]:
            for kind in ("wav", "annotation"):
                del row[kind + "_sha256"]
                path = self.dataset / row[kind]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((kind + ":" + row["record_id"]).encode())
        # Unrelated data are deliberately present but must never be read.
        (self.dataset / "test").mkdir()
        (self.dataset / "test" / "secret.wav").write_bytes(b"unrelated")
        (self.dataset / "manifest.csv").write_bytes(b"unrelated")

    def run_preparation(self):
        self.roster_path.write_text(json.dumps(self.roster), encoding="utf-8")
        return self.prep.prepare(self.roster_path, b.sha256(self.roster_path),
                                 self.dataset, self.output)

    def test_candidate_hashes_and_no_activation(self):
        with patch.object(b, "load_runtime", side_effect=AssertionError("runtime")), \
             patch.object(Path, "glob", side_effect=AssertionError("discovery")), \
             patch.object(Path, "rglob", side_effect=AssertionError("discovery")), \
             patch.object(b, "sha256", wraps=b.sha256) as hashes:
            summary = self.run_preparation()
        candidate_path = self.output / self.prep.CANDIDATE_NAME
        candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
        self.assertEqual(len(b.validate_protocol(candidate)), 12)
        self.assertEqual(summary["records_by_partition"], dict(calibration=6, validation=6))
        self.assertEqual(summary["candidate_sha256"], b.sha256(candidate_path))
        self.assertFalse(summary["activation_authorized"])
        self.assertFalse(summary["independent_approval_verified"])
        self.assertFalse(summary["benchmark_executed"])
        self.assertFalse((self.output / "p45a_protocol.json").exists())
        allowed = {self.roster_path, candidate_path}
        for row in candidate["records"]:
            for kind in ("wav", "annotation"):
                p = self.dataset / row[kind]
                allowed.add(p)
                self.assertEqual(row[kind + "_sha256"], b.sha256(p))
        self.assertTrue(all(Path(call.args[0]) in allowed for call in hashes.call_args_list))

    def test_missing_validation_or_bad_last_member_precedes_corpus_io(self):
        original = copy.deepcopy(self.roster)
        mutations = [
            lambda p: p.update(records=[r for r in p["records"] if r["partition"] == "calibration"]),
            lambda p: p["records"][-1].update(partition="test"),
            lambda p: p["records"][-1].update(wav="validation/wav/../p3/a.wav"),
            lambda p: p["records"][-1].update(wav="validation/wav/CON.wav", annotation_key="CON.wav"),
            lambda p: p["records"][-1].update(wav="validation/wav/TEST~1.wav", annotation_key="TEST~1.wav"),
            lambda p: p["records"][-1].update(session_id=p["records"][0]["session_id"]),
            lambda p: p["records"][-1].update(coverage="exhaustive_no_chirp", exhaustive_review=False),
        ]
        for mutate in mutations:
            self.roster = copy.deepcopy(original)
            mutate(self.roster)
            with self.subTest(mutate=mutate), patch.object(self.prep, "checked_hash") as io:
                with self.assertRaises(ValueError):
                    self.run_preparation()
                io.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_real_duplicate_wav_content_rejected(self):
        a, z = self.roster["records"][0], self.roster["records"][-1]
        (self.dataset / z["wav"]).write_bytes((self.dataset / a["wav"]).read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate/leaking wav_sha256"):
            self.run_preparation()
        self.assertFalse(self.output.exists())

    def test_real_annotation_content_split_leakage(self):
        a, z = self.roster["records"][0], self.roster["records"][-1]
        (self.dataset / z["annotation"]).write_bytes((self.dataset / a["annotation"]).read_bytes())
        with self.assertRaisesRegex(ValueError, "annotation content split leakage"):
            self.run_preparation()
        self.assertFalse(self.output.exists())

    def test_roster_pin_and_wrong_name_rejected_before_corpus_io(self):
        self.roster_path.write_text(json.dumps(self.roster), encoding="utf-8")
        with patch.object(self.prep, "checked_hash") as io:
            with self.assertRaisesRegex(ValueError, "roster SHA mismatch"):
                self.prep.prepare(self.roster_path, "0" * 64, self.dataset, self.output)
            with self.assertRaisesRegex(ValueError, "membership roster"):
                self.prep.prepare(self.dataset / "manifest.csv", "0" * 64, self.dataset, self.output)
            io.assert_not_called()

    def test_duplicate_json_key_rejected(self):
        self.roster_path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        with patch.object(self.prep, "checked_hash") as io:
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                self.prep.prepare(self.roster_path, b.sha256(self.roster_path), self.dataset, self.output)
            io.assert_not_called()

    def test_scoped_mutation_and_missing_file_do_not_publish(self):
        original = self.prep.checked_hash
        n = len(self.roster["records"]) * 2
        count = 0

        def changed(root, row, kind):
            nonlocal count
            count += 1
            if count == n + 1:
                (root / row[kind]).write_bytes(b"changed")
            return original(root, row, kind)

        with patch.object(self.prep, "checked_hash", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "changed during preparation"):
                self.run_preparation()
        self.assertFalse(self.output.exists())
        (self.dataset / self.roster["records"][0]["wav"]).unlink()
        with self.assertRaisesRegex(ValueError, "missing scoped input"):
            self.run_preparation()
        self.assertFalse(self.output.exists())

    def test_output_overlap_and_reuse_refused(self):
        for path in (self.dataset / "candidate", self.root):
            self.output = path
            with patch.object(self.prep, "checked_hash") as io:
                with self.assertRaises(ValueError):
                    self.run_preparation()
                io.assert_not_called()

    def test_hardlink_refusal(self):
        import os
        row = self.roster["records"][0]
        try:
            os.link(self.dataset / row["wav"], self.root / "alias.wav")
        except OSError as exc:
            self.skipTest("Hardlinks unavailable: " + str(exc))
        with self.assertRaisesRegex(ValueError, "non-hardlinked"):
            self.run_preparation()
        self.assertFalse(self.output.exists())


    def test_hardlinked_roster_rejected_before_read(self):
        import os
        self.roster_path.write_text(json.dumps(self.roster), encoding="utf-8")
        expected = b.sha256(self.roster_path)
        try:
            os.link(self.roster_path, self.root / "membership-alias.json")
        except OSError as exc:
            self.skipTest("Hardlinks unavailable: " + str(exc))
        with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
            with self.assertRaisesRegex(ValueError, "non-hardlinked membership roster"):
                self.prep.prepare(self.roster_path, expected, self.dataset, self.output)
        self.assertFalse(self.output.exists())

    def test_parsed_bytes_must_match_approved_digest(self):
        import io
        self.roster_path.write_text(json.dumps(self.roster), encoding="utf-8")
        expected = b.sha256(self.roster_path)
        modified = copy.deepcopy(self.roster)
        modified["records"][0]["review_ref"] = "different_review"
        with patch.object(Path, "open", return_value=io.BytesIO(json.dumps(modified).encode())), \
             patch.object(self.prep, "checked_hash") as read_corpus:
            with self.assertRaisesRegex(ValueError, "membership roster SHA mismatch"):
                self.prep.prepare(self.roster_path, expected, self.dataset, self.output)
            read_corpus.assert_not_called()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
