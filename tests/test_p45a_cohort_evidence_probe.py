"""Fictional metadata only; no historical report or real dataset access."""
import csv
import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import p45a_cohort_evidence_probe as p


def fixture():
    rows = []
    for cohort, expected in p.EXPECTED.items():
        for i in range(expected["wavs"]):
            session = f"{cohort}_{i % expected['sessions']}"
            negative = i < expected["labelled_no_chirp"]
            rows.append(dict(file=f"calibration/wav/{session}/{i}.wav", session=session,
                             cohort=cohort, reference_class="reviewed_no_chirp" if negative else
                             "positive_partial" if i == expected["labelled_no_chirp"] else "unknown",
                             duration_seconds="1.0", sample_rate="384000",
                             positive_references=str(expected["references"] if
                                                     i == expected["labelled_no_chirp"] else 0),
                             manual_pending="0", excluded_manual="0"))
    return rows


def raw(rows):
    out = io.StringIO(newline="")
    w = csv.DictWriter(out, fieldnames=p.FIELDS)
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


class EvidenceProbeTests(unittest.TestCase):
    def test_counts_no_promotion_or_membership_in_summary(self):
        result = p.summarize(raw(fixture()))
        self.assertEqual(result["cohorts"]["development"]["wavs"], 309)
        self.assertEqual(result["cohorts"]["validation"]["references"], 279)
        for field in ("scope_authenticated", "protocol_ready", "benchmark_executed",
                      "exhaustive_negative_review_verified", "activation_authorized",
                      "annotation_path_mapping_present", "p3_access_authorized"):
            self.assertFalse(result[field])
        self.assertNotIn("calibration/wav/", str(result))

    def test_reject_p3_and_path_aliases(self):
        for field, value in (("cohort", "final_test_reserved"),
                             ("file", "test/wav/a.wav"),
                             ("file", "calibration/wav/../test/a.wav")):
            rows = fixture()
            rows[-1][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                p.summarize(raw(rows))

    def test_counts_duplicates_and_session_leakage(self):
        mutations = (
            lambda r: r.pop(),
            lambda r: r[-1].update(file=r[0]["file"]),
            lambda r: r[-1].update(session=r[0]["session"]),
            lambda r: r[-1].update(positive_references="100"),
        )
        for change in mutations:
            rows = fixture()
            change(rows)
            with self.assertRaises(ValueError):
                p.summarize(raw(rows))

    def test_only_explicit_export_opened(self):
        with tempfile.TemporaryDirectory(prefix="p45a-evidence-") as d:
            root = Path(d).resolve()
            path = root / p.EXPORT
            path.parent.mkdir()
            path.write_bytes(raw(fixture()))
            original = Path.open
            reads = []
            def track(self, *args, **kwargs):
                reads.append(self)
                return original(self, *args, **kwargs)
            with patch.object(Path, "open", track), patch.object(Path, "glob", side_effect=AssertionError("discovery")), patch.object(Path, "rglob", side_effect=AssertionError("discovery")):
                result = p.probe(root)
            self.assertTrue(reads)
            self.assertTrue(all(read == path for read in reads))
            self.assertFalse(result["protocol_ready"])

    def test_missing_export(self):
        with tempfile.TemporaryDirectory(prefix="p45a-evidence-") as d:
            with self.assertRaisesRegex(ValueError, "export unavailable"):
                p.probe(Path(d))


if __name__ == "__main__":
    unittest.main()
