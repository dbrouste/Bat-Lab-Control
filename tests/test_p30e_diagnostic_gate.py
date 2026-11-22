"""Synthetic regression tests for P3.0e JSON verification; no WAV/JSON opened."""
from __future__ import annotations

import copy
import unittest

from scripts.p30e_diagnostic_gate import audit, DETECTOR_SHA, EVALUATOR_SHA, MANIFEST_SHA


def fixtures():
    strata = {
        "low_le15": {"manual_refs": 200, "v4_tracks": 160,
                     "primary_tracks": 170, "secondary_tracks": 171},
        "medium_15_35": {"manual_refs": 200, "v4_tracks": 160,
                         "primary_tracks": 170, "secondary_tracks": 171},
        "high_ge35": {"manual_refs": 93, "v4_tracks": 81,
                      "primary_tracks": 81, "secondary_tracks": 81},
    }
    sessions = {}
    for i in range(5):
        sessions[f"group-{i}"] = {
            "manual_refs": 100 if i < 4 else 93,
            "v4_tracks": 80 if i < 4 else 81,
            "primary_tracks": 85 if i < 4 else 81,
            "reviewed_negative_wavs": 41 if i < 3 else 40,
            "v4_negative_tracks": 105 if i < 4 else 104,
            "primary_negative_tracks": 105 if i < 4 else 104,
        }
    stats = {
        "manual_references": 493,
        "reviewed_negative_wavs": 203,
        "recording_groups": 5,
        "v4_tracked_manual_references": 401,
        "primary_tracked_manual_references": 421,
        "secondary_tracked_manual_references": 423,
        "v4_negative_tracked_proposals": 524,
        "primary_negative_tracked_proposals": 524,
        "secondary_negative_tracked_proposals": 528,
        "primary_paired_recall_delta": 20 / 493,
        "snr_strata": strata,
        "per_session": sessions,
        "paired_geometric_diagnostics": {
            "unit": "kHz_eq", "pair_count": 390,
            "signed_perpendicular_error_available": False,
            "mean_primary_minus_v4_absolute_perpendicular_error_khz_eq": 0.5,
        },
        "primary_recall_cluster_ci95": {
            "seed": 42, "replicates": 2000,
            "unit": "recording_session", "p025": 0.01, "p975": 0.09,
        },
        "negative_nonregression": True,
        "scientific_auto_merge_authorized": False,
    }
    final = {
        "status": "complete", "partition": "calibration",
        "independent_validation": False,
        "heldout_test_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "no_parameter_tuning": True,
        "dataset_manifest_sha256": MANIFEST_SHA,
        "detector_sha": DETECTOR_SHA,
        "experiment_sha": EVALUATOR_SHA,
        "statistics": stats,
    }
    matching = {
        "status": "matching_replay_verified_not_frozen",
        "dataset_manifest_sha256": MANIFEST_SHA,
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "scientific_merge_authorized": False,
    }
    old = {
        "status": "complete", "partition": "calibration",
        "heldout_test_wav_json_opened": False,
        "statistics": copy.deepcopy(stats),
    }
    return final, matching, old


class P30EStructuredGate(unittest.TestCase):
    def test_frozen_calibration_diagnostics_reconcile(self):
        final, matching, old = fixtures()
        result = audit(final, matching, old)
        self.assertEqual(result["snr_totals"]["manual_refs"], 493)
        self.assertEqual(result["session_totals"]["reviewed_negative_wavs"], 203)
        self.assertEqual(result["status"], "calibration_diagnostics_verified_not_frozen")
        self.assertFalse(result["independent_test_authorized"])

    def test_real_snr_count_discrepancy_still_fails(self):
        final, matching, old = fixtures()
        final["statistics"]["snr_strata"]["high_ge35"]["manual_refs"] = 92
        with self.assertRaisesRegex(ValueError, "SNR strata"):
            audit(final, matching, old)

    def test_implicit_missing_snr_bin_still_fails(self):
        final, matching, old = fixtures()
        del final["statistics"]["snr_strata"]["high_ge35"]
        with self.assertRaisesRegex(ValueError, "strata keys"):
            audit(final, matching, old)

    def test_per_session_mismatch_still_fails(self):
        final, matching, old = fixtures()
        final["statistics"]["per_session"]["group-1"]["v4_tracks"] += 1
        with self.assertRaisesRegex(ValueError, "session.v4_tracks"):
            audit(final, matching, old)

    def test_geometric_vertical_or_signed_mislabel_still_fails(self):
        final, matching, old = fixtures()
        final["statistics"]["paired_geometric_diagnostics"]["unit"] = "kHz_vertical"
        with self.assertRaisesRegex(ValueError, "geometric protocol"):
            audit(final, matching, old)

    def test_holdout_flags_cannot_be_relaxed(self):
        final, matching, old = fixtures()
        final["heldout_test_wav_json_opened"] = True
        with self.assertRaisesRegex(ValueError, "calibration-only"):
            audit(final, matching, old)

    def test_matching_provenance_required(self):
        final, matching, old = fixtures()
        matching["p31_independent_test_authorized"] = True
        with self.assertRaisesRegex(ValueError, "provenance"):
            audit(final, matching, old)

    def test_wrong_reference_evaluator_sha_fails(self):
        final, matching, old = fixtures()
        final["experiment_sha"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "calibration-only"):
            audit(final, matching, old)


if __name__ == "__main__":
    unittest.main()
