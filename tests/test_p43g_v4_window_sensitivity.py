"""P4.3g STFT-window sensitivity: entirely synthetic audio + frozen fixture."""
from __future__ import annotations

import tempfile
import unittest

from scripts.p43f_v4_start_acoustic import (
    spectrogram_window, support_on_paired_start,
)
from scripts.p43g_v4_window_sensitivity import (
    WINDOWS, analyze, classification_across_windows, summarize_stability,
)
from test_p43f_v4_start_acoustic import (
    SR, project_with_valid_pcm, test_pair, waveform,
)


class WindowSensitivityContracts(unittest.TestCase):
    def test_three_windows_detect_known_strong_80khz_crest(self):
        m,a=test_pair(80000,110000)
        for n in WINDOWS:
            with self.subTest(fft=n):
                e=support_on_paired_start(
                    m,a,waveform(80000),SR,0.0,
                    fft_size=n,hop_size=n//8)
                self.assertGreaterEqual(e["distinct_frequency_samples"],3)
                self.assertEqual(e["acoustic_evidence_direction"],
                                 "manual_local_energy_stronger")

    def test_three_windows_detect_known_strong_110khz_crest(self):
        m,a=test_pair(80000,110000)
        for n in WINDOWS:
            with self.subTest(fft=n):
                e=support_on_paired_start(
                    m,a,waveform(110000),SR,0.0,
                    fft_size=n,hop_size=n//8)
                self.assertEqual(e["acoustic_evidence_direction"],
                                 "v4_local_energy_stronger")

    def test_unrecognized_window_size_and_hop_refused(self):
        import numpy as np
        data=np.zeros(1500)
        with self.assertRaisesRegex(ValueError,"unsupported"):
            spectrogram_window(data,SR,0,fft_size=768,hop_size=96)
        with self.assertRaisesRegex(ValueError,"unsupported"):
            spectrogram_window(data,SR,0,fft_size=512,hop_size=32)

    def test_cross_window_agreement_and_uncertainty_are_distinct(self):
        self.assertEqual(classification_across_windows(
            ["v4_local_energy_stronger"]*3),
            "v4_local_energy_stronger_all_windows")
        self.assertEqual(classification_across_windows(
            ["manual_local_energy_stronger"]*3),
            "manual_local_energy_stronger_all_windows")
        self.assertEqual(classification_across_windows([
            "v4_local_energy_stronger",
            "manual_local_energy_stronger",
            "v4_local_energy_stronger"]),
            "changed_direction_or_inconclusive")
        self.assertEqual(classification_across_windows(
            ["insufficient_separated_start_samples"]*3),
            "changed_direction_or_inconclusive")
        with self.assertRaises(ValueError):
            classification_across_windows(["v4_local_energy_stronger"]*2)

    def test_summary_respects_only_twelve_human_flagged_cases(self):
        rows=[]
        for n in range(20):
            d=("v4_local_energy_stronger" if n<7 else
               "manual_local_energy_stronger" if n<10 else
               "similar_local_energy")
            if n==11:
                directions=["v4_local_energy_stronger",
                            "manual_local_energy_stronger","similar_local_energy"]
            else:
                directions=[d]*3
            rows.append({
                "case_id":f"p42g_{55+n:03d}",
                "is_human_freq_start_error":n<12,
                **{f"direction_{w}":directions[i] for i,w in enumerate(WINDOWS)},
                "direction_stability":classification_across_windows(directions),
            })
        s=summarize_stability(rows)
        self.assertEqual(s["human_flagged_start_cases"],12)
        self.assertEqual(s["stable_v4_stronger_all_windows"],7)
        self.assertEqual(s["stable_manual_stronger_all_windows"],3)
        self.assertEqual(s["unstable_or_inconclusive_cases"],1)
        self.assertEqual(len(s["cases_with_cross_window_disagreement"]),1)

    def test_real_analysis_pipeline_on_synthetic_pcm_frozen_review(self):
        with tempfile.TemporaryDirectory() as temp:
            root,_=project_with_valid_pcm(temp)
            prior=(root/"human_decisions.csv").read_bytes()
            summary,rows=analyze(root, expected_flagged_start=6)
            self.assertEqual(summary["review_cases"],20)
            self.assertEqual(summary["human_flagged_start_cases"],6)
            self.assertEqual(len(rows),20)
            self.assertEqual(sum(summary["energy_directions_by_fft"]["512"].values()),6)
            self.assertEqual(sum(summary["stability_counts"].values()),6)
            self.assertEqual(len({r["case_id"] for r in rows}),20)
            self.assertEqual((root/"human_decisions.csv").read_bytes(),prior)
            self.assertFalse(summary["p3_opened"])
            self.assertFalse(summary["v4_modified"])
            self.assertFalse(summary["scientific_merge_authorized"])


if __name__=="__main__":
    unittest.main()
