"""P3.0f: pre-freeze evidence audit. Never read any held-out test content.

Consumes only immutable calibration reports, raw manifest hash, pinned evaluator
source, and pre-freeze protocol. Output is NOT a freeze certificate and cannot
authorize an independent run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from scripts.p30e_diagnostic_gate import (
    EVALUATOR_SHA, MANIFEST_SHA, audit, load, require,
)

P30E_REPORT_SHA = "4ab559b5de688f328ecb15116cd45ff4b2bdfa455096d69df74d8d5af4f31ce9"
EVALUATOR_SOURCE_SHA = "02abfa792ebda03e31c0100e03ecbd0c246f1b59b5028a4db7197b66ffd7750f"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def assess(final: dict, matching: dict, previous: dict, inventory: dict,
           *, report_hash: str, evaluator_hash: str, manifest_hash: str,
           evaluator_git_sha: str, protocol: str) -> dict:
    """Pure fail-closed contract; does not open corpus WAV/JSON or parse manifest."""
    require(report_hash == P30E_REPORT_SHA and
            evaluator_hash == EVALUATOR_SOURCE_SHA and
            evaluator_git_sha == EVALUATOR_SHA and
            manifest_hash == MANIFEST_SHA,
            "pinned calibration report, code, or manifest has changed")
    require(inventory.get("status") == "calibration_inventory_verified_not_frozen" and
            inventory.get("p31_independent_test_authorized") is False and
            inventory.get("heldout_wav_json_opened") is False and
            inventory.get("scientific_merge_authorized") is False and
            inventory.get("dataset_manifest_sha256") == MANIFEST_SHA,
            "original P3.0b evidence no longer matches")
    require(protocol.startswith("# P3.0e") and
            "**State: PRE-FREEZE DRAFT. Not FROZEN. P3.1 HELD-OUT TEST NOT AUTHORIZED.**" in protocol and
            "No action on the held-out test is authorized by this draft" in protocol and
            "not available in this pinned evaluator" in protocol,
            "pre-freeze protocol text or negative guard is missing")
    analysis = audit(final, matching, previous)
    require(analysis["status"] == "calibration_diagnostics_verified_not_frozen" and
            analysis["independent_test_authorized"] is False,
            "P3.0e validation does not preserve test lock")
    return {
        "schema_version": 1,
        "status": "pre_freeze_evidence_verified_not_frozen",
        "ready_for_scientific_freeze_review": True,
        "independent_test_authorized": False,
        "p31_test_execution_approved": False,
        "scientific_auto_merge_authorized": False,
        "heldout_test_wav_json_opened": False,
        "evaluator_git_sha": EVALUATOR_SHA,
        "evaluator_file_sha256": evaluator_hash,
        "final_calibration_report_sha256": report_hash,
        "manifest_raw_sha256": manifest_hash,
        "p30e_diagnostics": analysis,
        "remaining_blockers": [
            "No signed-off FROZEN protocol or certificate exists",
            "No fail-closed, one-shot P3.1 test execution workflow has been reviewed",
            "Held-out independent session and reviewed negative support not known; absence would make endpoints inconclusive",
            "No scientific code auto-merge or deployment is authorized",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("manifest", "report", "matching", "previous", "inventory",
                 "evaluator-source", "pre-freeze-protocol", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    paths = [getattr(args, name.replace("-", "_")).resolve() for name in
             ("manifest", "report", "matching", "previous", "inventory",
              "evaluator-source", "pre-freeze-protocol")]
    require(not output.exists() and all(not output.is_relative_to(p.parent) for p in paths),
            "fresh output must not overlap any frozen input")
    evaluator_repo = args.evaluator_source.resolve().parents[1]
    git_sha = subprocess.check_output(
        ["git", "-C", str(evaluator_repo), "rev-parse", "HEAD"], text=True,
    ).strip()
    git_status = subprocess.check_output(
        ["git", "-C", str(evaluator_repo), "status", "--porcelain"], text=True,
    ).strip()
    require(not git_status, "pinned evaluator checkout is dirty")

    result = assess(
        load(args.report), load(args.matching), load(args.previous),
        load(args.inventory),
        report_hash=digest(args.report), evaluator_hash=digest(args.evaluator_source),
        manifest_hash=digest(args.manifest), evaluator_git_sha=git_sha,
        protocol=args.pre_freeze_protocol.read_text(encoding="utf-8"),
    )
    result["p30c_report_sha256"] = digest(args.matching)
    result["p30b_inventory_sha256"] = digest(args.inventory)
    result["pre_freeze_protocol_sha256"] = digest(args.pre_freeze_protocol)
    output.mkdir(parents=True, exist_ok=False)
    (output / "readiness.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print("P30F_READINESS: " + json.dumps({
        "status": result["status"],
        "ready_for_scientific_freeze_review": True,
        "independent_test_authorized": False,
        "heldout_test_wav_json_opened": False,
        "evaluator_git_sha": EVALUATOR_SHA,
        "calibration_report_sha256": P30E_REPORT_SHA,
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
