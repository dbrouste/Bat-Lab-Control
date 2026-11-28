import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from p45b_features import trajectory_features, classify_event


class FeatureTests(unittest.TestCase):
    def test_linear_chirp(self):
        f = trajectory_features([(0, 60000), (.001, 50000), (.002, 40000)])
        self.assertAlmostEqual(f["duration_ms"], 2)
        self.assertAlmostEqual(f["bandwidth_khz"], 20)
        self.assertAlmostEqual(f["slope_khz_per_ms"], -10)
        self.assertAlmostEqual(f["median_abs_curvature_khz_per_ms2"], 0)
        self.assertAlmostEqual(f["max_gap_ms"], 1)

    def test_missing_track(self):
        self.assertTrue(all(v is None for v in trajectory_features(None).values()))
        self.assertIsNone(trajectory_features([(0, 1), (1, 2)])["median_abs_curvature_khz_per_ms2"])

    def test_invalid_track(self):
        for points in ([], [(0, 1), (0, 2)], [(0, 1), (1, float("nan"))]):
            with self.assertRaises(ValueError):
                trajectory_features(points)

    def test_partial_positive(self):
        self.assertEqual(classify_event("partial_positive", 0, {1}, "tracked"), "unknown_attribution")
        self.assertEqual(classify_event("partial_positive", 1, {1}, "tracked"), "matched_positive_track")
        self.assertEqual(classify_event("partial_positive", 1, {1}, "unknown"), "unknown_attribution")

    def test_negative_and_unknown(self):
        self.assertEqual(classify_event("exhaustive_no_chirp", 0, set(), "no_track"), "negative_event")
        for coverage, matches in (("unknown", set()), ("exhaustive_no_chirp", {0})):
            with self.assertRaises(ValueError):
                classify_event(coverage, 0, matches, "tracked")
