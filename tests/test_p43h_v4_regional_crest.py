"""Synthetic P4.3h contracts: scientific limits and no implicit interpolation."""
import unittest
from unittest.mock import patch

from scripts.p43h_v4_regional_crest import (
    pattern_for_regions, region_support, summarize,
)


def traj(f):
    return {"points": [
        {"t_ms": 0., "f_khz": float(f)},
        {"t_ms": 10., "f_khz": float(f)},
    ]}


class RegionalCrestTests(unittest.TestCase):
    def test_v4_brighter_start_only(self):
        def local(f, t, m, tm, fk):
            # V4 brightest at start; manual brightest in the middle/end.
            v4 = fk > 70.
            peak = (12. if v4 else 0.) if tm < 3 else (0. if v4 else 12.)
            return (peak, peak, 0.)
        with patch("scripts.p43h_v4_regional_crest.local_power_db", side_effect=local):
            regions = region_support(traj(60), traj(80), None, None, None)
        self.assertEqual(regions["start"]["status"], "v4_brighter")
        self.assertEqual(regions["middle"]["status"], "manual_brighter")
        self.assertEqual(regions["end"]["status"], "manual_brighter")
        self.assertEqual(pattern_for_regions(regions),
                         "v4_start_brightness_not_persistent")

    def test_late_v4_not_extrapolated(self):
        manual = traj(60)
        v4 = {"points": [
            {"t_ms": 7., "f_khz": 80.},
            {"t_ms": 10., "f_khz": 80.},
        ]}
        with patch("scripts.p43h_v4_regional_crest.local_power_db",
                   return_value=(10., 10., 0.)):
            regions = region_support(manual, v4, None, None, None)
        self.assertEqual(regions["start"]["samples"], 0)
        self.assertEqual(regions["start"]["status"], "insufficient")

    def test_nearby_ridges_are_not_independent(self):
        with patch("scripts.p43h_v4_regional_crest.local_power_db") as local:
            regions = region_support(traj(60), traj(62), None, None, None)
        self.assertFalse(local.called)
        self.assertEqual(regions["start"]["status"], "insufficient")

    def test_missing_region_avoids_inventing_persistence(self):
        regions = {k: {"status": "insufficient"} for k in
                   ("start", "middle", "end")}
        regions["start"]["status"] = "v4_brighter"
        self.assertEqual(pattern_for_regions(regions),
                         "v4_start_brightness_later_unresolved")

    def test_summary_requires_exact_frozen_cohort(self):
        rows = [
            {"case_id": f"case_{n}", "human_freq_start_flag": n < 12,
             "regional_pattern": "mixed_or_other"} for n in range(20)
        ]
        self.assertEqual(summarize(rows), {"mixed_or_other": 12})
        rows[19]["case_id"] = rows[0]["case_id"]
        with self.assertRaises(Exception):
            summarize(rows)


if __name__ == "__main__":
    unittest.main()
