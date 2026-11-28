import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from p4_authorization import authorize

class AuthorizationTests(unittest.TestCase):
    def test_default_deny(self):
        self.assertFalse(authorize("p45b", "source_development").allowed)
    def test_technical_under_scientific_lock(self):
        for action in ("source_development", "synthetic_tests", "source_review"):
            self.assertTrue(authorize("p45b", action, approval_open=True).allowed)
    def test_merge_requires_review(self):
        self.assertFalse(authorize("p45b", "technical_merge", approval_open=True).allowed)
        self.assertFalse(authorize("p45b", "technical_merge", approval_open=True, independent_review=True).allowed)
        self.assertTrue(authorize("p45b", "technical_merge", approval_open=True,
                                  independent_review=True, tests_verified=True).allowed)
    def test_scientific_requires_all_evidence(self):
        for blocked in (False, True):
            for preflight in (False, True):
                for review in (False, True):
                    self.assertEqual(authorize("p45b", "calibration_diagnostic", approval_open=True,
                        scientific_blocked=blocked, preflight_verified=preflight,
                        independent_review=review).allowed, not blocked and preflight and review)
    def test_protected_scope(self):
        for action in ("p3_access", "validation_access", "v4_modify", "annotation_modify",
                       "manifest_modify", "threshold_change", "variant_benchmark", "unknown"):
            self.assertFalse(authorize("p45b", action, approval_open=True, scientific_blocked=False,
                preflight_verified=True, independent_review=True).allowed)
    def test_unknown_task_and_invalid_evidence(self):
        self.assertFalse(authorize("p45c", "source_development", approval_open=True).allowed)
        self.assertFalse(authorize("p45b", "source_development", approval_open="true").allowed)
