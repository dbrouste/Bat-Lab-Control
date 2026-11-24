"""P4.3f synthetic ultrasonic ridge evidence contracts, no actual corpus."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from scripts.p43a_review_audit import sha256
from scripts.p43f_v4_start_acoustic import (
    FFT_SIZE, _read_around_pair, analyze, local_power_db,
    spectrogram_window, support_on_paired_start,
)
from test_p43e_v4_start_geometry import (
    _chirp, _populate_geometry_fixture,
)
from test_p43d_v4_review_report import write_csv

SR = 384000


def waveform(freq=80000, level=0.8, duration_s=0.025):
    n = int(SR * duration_s)
    t = np.arange(n, dtype=np.float64) / SR
    return level * np.sin(2*np.pi*freq*t)


def test_pair(manual_f, auto_f):
    # Audio waveform frequency is Hz; GUI annotation coordinate is kHz.
    m = _chirp(5, "manual", [(4,manual_f/1000),(8,manual_f/1000)])
    a = _chirp(15, "automatic", [(4,auto_f/1000),(8,auto_f/1000)])
    return m,a


def project_with_valid_pcm(temp):
    root,by_wav,manifest=_populate_geometry_fixture(temp,scored=20)
    workspace=root/"analyser_workspace"
    for row in manifest:
        path=workspace/row["dataset_wav"]
        sf.write(path,waveform(duration_s=0.025),SR)
        row["wav_sha256"]=sha256(path)
    p=workspace/"manifest.csv"
    write_csv(p,manifest,list(manifest[0]))
    fp=root/"review_manifest.json"
    doc=json.loads(fp.read_text(encoding="utf-8"))
    doc["files"]["analyser_workspace/manifest.csv"]=sha256(p)
    fp.write_text(json.dumps(doc),encoding="utf-8")
    return root,manifest


class SpectralRidgeEvidenceTests(unittest.TestCase):
    def test_stronger_manual_crest_at_same_time(self):
        m,a=test_pair(80000,110000)
        evidence=support_on_paired_start(m,a,waveform(),SR,0.0)
        self.assertGreaterEqual(evidence["distinct_frequency_samples"],3)
        self.assertGreater(evidence["median_manual_minus_v4_local_power_db"],10)
        self.assertEqual(evidence["acoustic_evidence_direction"],
                         "manual_local_energy_stronger")

    def test_stronger_automatic_crest_at_same_time(self):
        m,a=test_pair(80000,110000)
        evidence=support_on_paired_start(m,a,waveform(110000),SR,0.0)
        self.assertLess(evidence["median_manual_minus_v4_local_power_db"],-10)
        self.assertEqual(evidence["acoustic_evidence_direction"],
                         "v4_local_energy_stronger")

    def test_close_frequencies_not_false_evidence(self):
        m,a=test_pair(80000,81500)
        evidence=support_on_paired_start(m,a,waveform(),SR,0.0)
        self.assertGreater(evidence["same_time_samples"],0)
        self.assertEqual(evidence["distinct_frequency_samples"],0)
        self.assertIsNone(evidence["median_manual_minus_v4_local_power_db"])
        self.assertEqual(evidence["acoustic_evidence_direction"],
                         "insufficient_separated_start_samples")

    def test_empty_acoustic_signal_not_marked_auto_noise_or_manual_truth(self):
        m,a=test_pair(80000,110000)
        zeros=np.zeros(int(SR*0.025),dtype=np.float64)
        evidence=support_on_paired_start(m,a,zeros,SR,0.0)
        self.assertEqual(evidence["acoustic_evidence_direction"],
                         "similar_local_energy")
        self.assertEqual(evidence["median_manual_minus_v4_local_power_db"],0)

    def test_no_extrapolation_after_auto_starts_later(self):
        m=_chirp(5,"manual",[(1,80000/1000),(4,80000/1000)])
        a=_chirp(15,"automatic",[(3,110),(4,110)])
        evidence=support_on_paired_start(m,a,waveform(),SR,0.0)
        self.assertEqual(evidence["same_time_samples"],0)
        self.assertEqual(evidence["distinct_frequency_samples"],0)
        self.assertEqual(evidence["acoustic_evidence_direction"],
                         "insufficient_separated_start_samples")

    def test_stft_resolution_and_out_of_time_probe(self):
        f,t,z=spectrogram_window(waveform(),SR,0)
        self.assertEqual(len(f),FFT_SIZE//2+1)
        self.assertGreater(len(t),1)
        self.assertIsNone(local_power_db(f,t,z,-1,80))
        self.assertIsNone(local_power_db(f,t,z,30,80))
        self.assertIsNone(local_power_db(f,t,z,5,500))

    def test_guard_rejects_sample_rate_that_cannot_resolve_band(self):
        with self.assertRaisesRegex(ValueError,"sample rate"):
            spectrogram_window(np.zeros(800),160000,0)

    def test_real_analysis_on_synthetic_p43b_wav_copies(self):
        with tempfile.TemporaryDirectory() as temp:
            root,_=project_with_valid_pcm(temp)
            original=(root/"human_decisions.csv").read_bytes()
            report,records=analyze(root)
            self.assertEqual(report["review_cases"],20)
            self.assertEqual(report["human_start_frequency_flags"],6)
            self.assertEqual(len(records),20)
            self.assertEqual(sum(report["evidence_direction_among_flagged"].values()),6)
            self.assertFalse(report["source_review_modified"])
            self.assertFalse(report["p3_independent_test_opened"])
            self.assertEqual((root/"human_decisions.csv").read_bytes(),original)
            self.assertTrue(all(r["sample_rate_hz"]==SR for r in records))

    def test_corrupted_frozen_pcm_hash_refused_without_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root,manifest=project_with_valid_pcm(temp)
            target=root/"analyser_workspace"/manifest[0]["dataset_wav"]
            with target.open("ab") as f:
                f.write(b"unauthorized")
            with self.assertRaisesRegex(ValueError,"WAV bytes"):
                analyze(root)


if __name__=="__main__":
    unittest.main()
