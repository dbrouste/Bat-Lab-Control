"""Synthetic P4.3i/j contracts; no live WAV or protected P3 access."""
import unittest
from unittest.mock import patch

from scripts.p43i_v4_continuity import track_support, interpret, longest_run
from scripts.p43j_evidence_synthesis import summarize


def track(f):
    return {"points": [
        {"t_ms": 0., "f_khz": float(f)},
        {"t_ms": 9., "f_khz": float(f)},
    ]}


class EvidenceContracts(unittest.TestCase):
    def test_run_breaks_on_unobserved_sample(self):
        self.assertEqual(longest_run([True, True, False, True]), 2)

    def test_bright_vs_weak_track_fixed_frequency(self):
        with patch("scripts.p43i_v4_continuity.local_power_db",
                   side_effect=lambda f, t, mag, tm, fk: (10., 10. if fk > 70 else 0., 0.)):
            manual, mr = track_support(track(60), None, None, None)
            auto, ar = track_support(track(80), None, None, None)
        self.assertEqual(manual["start"]["fraction"], 0)
        self.assertEqual(auto["start"]["fraction"], 1)
        self.assertEqual(interpret(manual, auto), "v4_start_more_supported")
        self.assertEqual(mr, 0)
        self.assertEqual(ar, 39)

    def test_unobserved_not_scored_as_zero(self):
        with patch("scripts.p43i_v4_continuity.local_power_db", return_value=None):
            regions, longest = track_support(track(60), None, None, None)
        self.assertIsNone(regions["start"]["fraction"])
        self.assertEqual(longest, 0)
        self.assertEqual(interpret(regions, regions), "unresolved")

    def test_synthesis_rejects_cohort_mismatch(self):
        base = dict(review_cases=20, source_calibration_wavs=5,
                    p3_opened=False, v4_modified=False, review_modified=False,
                    scientific_merge_authorized=False, decision_csv_sha256="abc")
        h = dict(base, status="p43h_regional_crest_support_descriptive_only")
        i = dict(base, status="p43i_continuity_descriptive_only")
        hrows = [{"case_id": str(n), "wav_group": "W01",
                  "human_freq_start_flag": str(n < 12), "regional_pattern": "unresolved"}
                 for n in range(20)]
        irows = [{"case_id": str(n), "wav_group": "W01",
                  "human_freq_start_flag": str(n < 12), "interpretation": "unresolved"}
                 for n in range(20)]
        result = summarize(h, i, hrows, irows)
        self.assertFalse(result["safe_to_auto_promote_detector"])
        irows[0]["case_id"] = "corrupted"
        with self.assertRaises(ValueError):
            summarize(h, i, hrows, irows)

    def test_synthesis_rejects_opened_p3(self):
        base = dict(review_cases=20, source_calibration_wavs=5,
                    p3_opened=True, v4_modified=False, review_modified=False,
                    scientific_merge_authorized=False, decision_csv_sha256="abc")
        with self.assertRaises(ValueError):
            summarize(dict(base, status="p43h_regional_crest_support_descriptive_only"),
                      dict(base, status="p43i_continuity_descriptive_only"), [], [])


if __name__ == "__main__":
    unittest.main()
