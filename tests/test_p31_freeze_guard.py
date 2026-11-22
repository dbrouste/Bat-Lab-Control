"""Synthetic-only P3.0g test access and one-shot ledger regression tests."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.p31_freeze_guard import (
    PRIMARY, SECONDARY, DETECTOR_SHA,
    EVALUATOR_SHA, EVALUATOR_SOURCE_SHA, MANIFEST_SHA, P30E_REPORT_SHA,
    validate_certificate, validate_request, claim_once,
)


NONCE = "p31-frozen-once-20261122-01"


def evidence():
    return {
        "manifest_sha256": MANIFEST_SHA,
        "evaluator_sha": EVALUATOR_SHA,
        "evaluator_source_sha256": EVALUATOR_SOURCE_SHA,
        "detector_sha": DETECTOR_SHA,
        "p30c_report_sha256": "a" * 64,
        "p30e_report_sha256": P30E_REPORT_SHA,
        "p30f_readiness_sha256": "b" * 64,
        "pre_freeze_protocol_sha256": "c" * 64,
        "primary": PRIMARY,
        "secondary_descriptive_only": SECONDARY,
    }


def proof():
    return {
        **evidence(),
        "schema_version": 1,
        "status": "FROZEN",
        "p31_test_execution_approved": True,
        "scientific_auto_merge_authorized": False,
        "one_shot_request_nonce": NONCE,
        "one_shot_approved_by": "project_owner",
        "approval_scope": "one independent test, no retuning, no automatic promotion",
        "protocol_frozen_at_utc": "2026-11-22T00:00:00Z",
    }


def request():
    return {
        "schema_version": 1, "mode": "p31-run-independent-once",
        "one_shot_request_nonce": NONCE, "test_partition": "test",
        "scientific_auto_merge_authorized": False,
    }


class OneShotContracts(unittest.TestCase):
    def test_valid_certificate_pins_all_preflight_evidence(self):
        validate_certificate(proof(), evidence(), nonce=NONCE)
        validate_request(request(), nonce=NONCE)

    def test_unfrozen_certificate_is_rejected(self):
        p = proof()
        p["status"] = "PRE-FREEZE"
        with self.assertRaisesRegex(ValueError, "certificate"):
            validate_certificate(p, evidence(), nonce=NONCE)

    def test_certificate_cannot_promote_science(self):
        p = proof()
        p["scientific_auto_merge_authorized"] = True
        with self.assertRaisesRegex(ValueError, "certificate"):
            validate_certificate(p, evidence(), nonce=NONCE)

    def test_nonce_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "certificate"):
            validate_certificate(proof(), evidence(), nonce="different")
        with self.assertRaisesRegex(ValueError, "request"):
            validate_request(request(), nonce="different")

    def test_modified_code_or_calibration_is_rejected(self):
        p = proof()
        p["evaluator_source_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "disagrees"):
            validate_certificate(p, evidence(), nonce=NONCE)
        p = proof()
        p["p30e_report_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "disagrees"):
            validate_certificate(p, evidence(), nonce=NONCE)

    def test_requested_partition_must_be_test_only(self):
        r = request()
        r["test_partition"] = "calibration"
        with self.assertRaisesRegex(ValueError, "request"):
            validate_request(r, nonce=NONCE)

    def test_unknown_fields_forbidden(self):
        p = proof()
        p["force"] = True
        with self.assertRaisesRegex(ValueError, "certificate"):
            validate_certificate(p, evidence(), nonce=NONCE)

    def test_claim_is_atomic_and_second_call_cannot_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "p31-once.lock"
            receipt = {"run": 1, "mode": "test"}
            claim_once(lock, receipt)
            original = lock.read_bytes()
            with self.assertRaises(FileExistsError):
                claim_once(lock, {"run": 2})
            self.assertEqual(lock.read_bytes(), original)

    def test_ledger_parent_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "parent"):
                claim_once(Path(tmp) / "missing" / "lock", {"run": 1})


if __name__ == "__main__":
    unittest.main()
