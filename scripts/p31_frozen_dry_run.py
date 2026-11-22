"""P3.0h frozen certificate rehearsal. No test files, no one-shot claim."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.p31_freeze_guard import (
    attest, validate_certificate, validate_request, require,
    digest, PRIMARY, SECONDARY,
)
from scripts.p30e_diagnostic_gate import load


NONCE = "p31-frozen-once-20261122-01"


def simulate(paths: dict, proof: dict, previous_preflight: dict) -> dict:
    current = attest({}, paths=paths)
    require(current == previous_preflight,
            "P3.0g readiness digest or schema differs from current freeze evidence")
    validate_certificate(proof, current, nonce=NONCE)
    validate_request({
        "schema_version": 1,
        "mode": "p31-run-independent-once",
        "one_shot_request_nonce": NONCE,
        "test_partition": "test",
        "scientific_auto_merge_authorized": False,
    }, nonce=NONCE)
    require(proof["primary"] == PRIMARY and
            proof["secondary_descriptive_only"] == SECONDARY,
            "Primary and secondary were reselected after calibration")
    return {
        "status": "frozen_certificate_verified_no_test_opened",
        "p31_independent_test_executed": False,
        "heldout_test_wav_json_opened": False,
        "one_shot_ledger_consumed": False,
        "scientific_auto_merge_authorized": False,
        "evaluator_sha": current["evaluator_sha"],
        "freeze_certificate_sha256": None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("readiness", "report", "matching", "previous", "inventory",
                 "manifest", "evaluator", "protocol", "p30g", "freeze-proof", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    paths = {name: getattr(args, name).resolve() for name in
             ("readiness", "report", "matching", "previous", "inventory",
              "manifest", "evaluator", "protocol")}
    proof = load(args.freeze_proof)
    result = simulate(paths, proof, load(args.p30g))
    result["freeze_certificate_sha256"] = digest(args.freeze_proof)
    output = args.output.resolve()
    require(not output.exists() and output.parent.is_dir(),
            "frozen dry-run output is not a new file")
    with output.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, sort_keys=True)
        target.write("\n")
    print("P30H_FROZEN_REHEARSAL: " + json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
