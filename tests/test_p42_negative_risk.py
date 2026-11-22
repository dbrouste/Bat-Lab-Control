import unittest
from scripts.p42_negative_risk import describe


def negatives():
    return [{"wav": f"calibration/wav/negative{i:03d}.wav",
             "duration_seconds": "10",
             "baseline_tracked_proposals": str(524 if i == 0 else 0)}
            for i in range(203)]


class TestP42NegativeRisk(unittest.TestCase):
    def test_counts_and_exposure(self):
        result = describe(negatives())
        self.assertEqual(result["v4_tracked_proposals"], 524)
        self.assertEqual(result["wavs_with_any_proposal"], 1)
        self.assertEqual(result["explicit_reviewed_negative_wavs"], 203)
        self.assertEqual(result["top_10_share_of_proposals"], 1.0)

    def test_not_explicitly_reviewed_rejected(self):
        r = negatives()[:-1]
        with self.assertRaises(ValueError): describe(r)

    def test_duplicate_wav_rejected(self):
        r = negatives(); r[1]["wav"] = r[0]["wav"]
        with self.assertRaises(ValueError): describe(r)

    def test_test_partition_rejected(self):
        r = negatives(); r[0]["wav"] = "test/wav/secret.wav"
        with self.assertRaises(ValueError): describe(r)

    def test_negative_duration_rejected(self):
        r = negatives(); r[0]["duration_seconds"] = "nan"
        with self.assertRaises(ValueError): describe(r)

    def test_proposal_total_drift_rejected(self):
        r = negatives(); r[0]["baseline_tracked_proposals"] = "523"
        with self.assertRaises(ValueError): describe(r)

    def test_fractional_count_rejected(self):
        r = negatives(); r[0]["baseline_tracked_proposals"] = "524.0"
        with self.assertRaises(ValueError): describe(r)


if __name__ == "__main__":
    unittest.main()
