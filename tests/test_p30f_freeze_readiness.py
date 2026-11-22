"""P3.0f readiness safety checks, synthetic only; no test/corpus access."""
from __future__ import annotations

import unittest

from scripts.p30f_freeze_readiness import (
    assess, EVALUATOR_SHA, EVALUATOR_SOURCE_SHA, MANIFEST_SHA, P30E_REPORT_SHA,
)
from test_p30e_diagnostic_gate import fixtures


PROTOCOL = ("# P3.0e — Final calibration replay and proposed scientific freeze\n"
            "**State: PRE-FREEZE DRAFT. Not FROZEN. P3.1 HELD-OUT TEST NOT AUTHORIZED.**\n"
            "Signed perpendicular error is not available in this pinned evaluator.\n"
            "No action on the held-out test is authorized by this draft.\n")


def inputs():
    final, matching, previous = fixtures()
    inventory = {
        "status": "calibration_inventory_verified_not_frozen",
        "p31_independent_test_authorized": False,
        "heldout_wav_json_opened": False,
        "scientific_merge_authorized": False,
        "dataset_manifest_sha256": MANIFEST_SHA,
    }
    return final, matching, previous, inventory


def run(final, matching, previous, inventory, *,
        report_hash=P30E_REPORT_SHA, evaluator_hash=EVALUATOR_SOURCE_SHA,
        manifest_hash=MANIFEST_SHA, evaluator_git_sha=EVALUATOR_SHA,
        protocol=PROTOCOL):
    return assess(
        final, matching, previous, inventory,
        report_hash=report_hash, evaluator_hash=evaluator_hash,
        manifest_hash=manifest_hash, evaluator_git_sha=evaluator_git_sha,
        protocol=protocol,
    )


class ReadinessChecks(unittest.TestCase):
    def test_complete_evidence_is_ready_but_not_frozen(self):
        result = run(*inputs())
        self.assertTrue(result["ready_for_scientific_freeze_review"])
        self.assertFalse(result["independent_test_authorized"])
        self.assertFalse(result["p31_test_execution_approved"])
        self.assertFalse(result["scientific_auto_merge_authorized"])
        self.assertFalse(result["heldout_test_wav_json_opened"])

    def test_p30e_report_hash_drift_rejected(self):
        with self.assertRaisesRegex(ValueError, "pinned"):
            run(*inputs(), report_hash="0" * 64)

    def test_evaluator_source_hash_drift_rejected(self):
        with self.assertRaisesRegex(ValueError, "pinned"):
            run(*inputs(), evaluator_hash="0" * 64)

    def test_frozen_state_cannot_be_self_declared(self):
        frozen = PROTOCOL.replace("PRE-FREEZE DRAFT", "FROZEN")
        with self.assertRaisesRegex(ValueError, "protocol"):
            run(*inputs(), protocol=frozen)

    def test_prior_inventory_cannot_authorize_test(self):
        args = list(inputs())
        args[3]["p31_independent_test_authorized"] = True
        with self.assertRaisesRegex(ValueError, "original P3.0b"):
            run(*args)

    def test_session_drift_is_not_ignored(self):
        args = list(inputs())
        args[0]["statistics"]["per_session"]["group-0"]["manual_refs"] += 1
        with self.assertRaisesRegex(ValueError, "session.manual_refs"):
            run(*args)


if __name__ == "__main__":
    unittest.main()
