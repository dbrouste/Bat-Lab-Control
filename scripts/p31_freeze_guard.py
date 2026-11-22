"""P3.0g one-shot guard. Strict preflight uses calibration evidence ONLY.

The consumer MUST call 'consume' before the very first independent test WAV or
test annotation is opened. Durable one-shot receipt is atomically created outside
the ephemeral runner workspace. Failed/partial test runs are never auto-retried.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
from pathlib import Path

from scripts.p30f_freeze_readiness import (
    EVALUATOR_SHA, EVALUATOR_SOURCE_SHA, MANIFEST_SHA,
    P30E_REPORT_SHA, assess, digest,
)
from scripts.p30e_diagnostic_gate import load, require

PRIMARY = "sweep8_and_normal_contrast8_ge6"
SECONDARY = "sweep_ge_8khz"
DETECTOR_SHA = "db919efb8db0bca3692385383762b50e9cd3ae16"
P30F_RUN = 44997491689
P30E_RUN = 44991743045
P30C_RUN = 44974751398


def attest(evidence: dict, *, paths: dict[str, Path]) -> dict:
    """No test membership, test WAV or test JSON may be loaded here."""
    required = ("readiness", "report", "matching", "previous", "inventory",
                "manifest", "evaluator", "protocol")
    require(set(paths) == set(required), "incomplete or additional attestation inputs")
    for name in required:
        require(paths[name].is_file(), "missing immutable pre-freeze input: " + name)
    ready = load(paths["readiness"])
    matching = load(paths["matching"])
    final = load(paths["report"])
    previous = load(paths["previous"])
    inventory = load(paths["inventory"])
    calculated = assess(
        final, matching, previous, inventory,
        report_hash=digest(paths["report"]),
        evaluator_hash=digest(paths["evaluator"]),
        manifest_hash=digest(paths["manifest"]),
        evaluator_git_sha=EVALUATOR_SHA,
        protocol=paths["protocol"].read_text(encoding="utf-8"),
    )
    require(calculated["status"] == "pre_freeze_evidence_verified_not_frozen",
            "previous readiness conditions no longer pass")
    require(ready.get("status") == calculated["status"] and
            ready.get("ready_for_scientific_freeze_review") is True and
            ready.get("independent_test_authorized") is False and
            ready.get("p31_test_execution_approved") is False and
            ready.get("scientific_auto_merge_authorized") is False and
            ready.get("heldout_test_wav_json_opened") is False and
            ready.get("evaluator_git_sha") == EVALUATOR_SHA and
            ready.get("evaluator_file_sha256") == EVALUATOR_SOURCE_SHA and
            ready.get("final_calibration_report_sha256") == P30E_REPORT_SHA and
            ready.get("manifest_raw_sha256") == MANIFEST_SHA and
            ready.get("p30c_report_sha256") == digest(paths["matching"]) and
            ready.get("pre_freeze_protocol_sha256") == digest(paths["protocol"]) and
            ready.get("p30b_inventory_sha256") == digest(paths["inventory"]),
            "P3.0f readiness file no longer matches immutable inputs")
    require(final["detector_sha"] == DETECTOR_SHA and
            final["experiment_sha"] == EVALUATOR_SHA,
            "detector/evaluator source pin changed")
    # Exact Python environment must match the previously frozen inventory.
    # Inspect installed package metadata only (never test partition data).
    packages = sorted(
        (dist.metadata.get("Name", "").lower(), dist.version)
        for dist in importlib.metadata.distributions()
    )
    environment_hash = hashlib.sha256(
        json.dumps(packages, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    require(inventory.get("python_version") == platform.python_version() and
            inventory.get("dependency_inventory_sha256") == environment_hash,
            "Python/runtime dependency environment differs from P3.0b")
    return {
        "schema_version": 1,
        "status": "one_shot_preflight_verified_test_still_locked",
        "p31_test_execution_approved": False,
        "heldout_test_wav_json_opened": False,
        "scientific_auto_merge_authorized": False,
        "manifest_sha256": MANIFEST_SHA,
        "detector_sha": DETECTOR_SHA,
        "evaluator_sha": EVALUATOR_SHA,
        "evaluator_source_sha256": EVALUATOR_SOURCE_SHA,
        "p30e_report_sha256": P30E_REPORT_SHA,
        "p30f_readiness_sha256": digest(paths["readiness"]),
        "p30c_report_sha256": digest(paths["matching"]),
        "pre_freeze_protocol_sha256": digest(paths["protocol"]),
        "primary": PRIMARY,
        "secondary_descriptive_only": SECONDARY,
    }


def validate_certificate(proof: dict, ready: dict, *, nonce: str) -> None:
    """Require exact immutable approval, not just a self-labelled FROZEN flag."""
    keys = {
        "schema_version", "status", "p31_test_execution_approved",
        "scientific_auto_merge_authorized", "manifest_sha256",
        "evaluator_sha", "evaluator_source_sha256", "detector_sha",
        "p30c_report_sha256", "p30e_report_sha256",
        "p30f_readiness_sha256", "pre_freeze_protocol_sha256",
        "primary", "secondary_descriptive_only",
        "one_shot_request_nonce", "one_shot_approved_by",
        "approval_scope", "protocol_frozen_at_utc",
    }
    require(set(proof) == keys and
            proof.get("schema_version") == 1 and
            proof.get("status") == "FROZEN" and
            proof.get("p31_test_execution_approved") is True and
            proof.get("scientific_auto_merge_authorized") is False and
            proof.get("one_shot_request_nonce") == nonce and
            proof.get("one_shot_approved_by") == "project_owner" and
            proof.get("approval_scope") == "one independent test, no retuning, no automatic promotion" and
            isinstance(proof.get("protocol_frozen_at_utc"), str) and
            proof["protocol_frozen_at_utc"].endswith("Z"),
            "one-shot freeze certificate lacks explicit approved protocol")
    for name in ("manifest_sha256", "evaluator_sha", "evaluator_source_sha256",
                 "detector_sha", "p30c_report_sha256", "p30e_report_sha256",
                 "p30f_readiness_sha256", "pre_freeze_protocol_sha256",
                 "primary", "secondary_descriptive_only"):
        require(proof.get(name) == ready.get(name),
                "frozen certificate disagrees with preflight evidence: " + name)


def validate_request(request: dict, *, nonce: str) -> None:
    require(set(request) == {
        "schema_version", "mode", "one_shot_request_nonce",
        "test_partition", "scientific_auto_merge_authorized",
    } and request.get("schema_version") == 1 and
            request.get("mode") == "p31-run-independent-once" and
            request.get("test_partition") == "test" and
            request.get("scientific_auto_merge_authorized") is False and
            request.get("one_shot_request_nonce") == nonce,
            "invalid or ambiguous one-shot P3.1 test request")


def claim_once(path: Path, receipt: dict) -> None:
    """Atomic, durable O_EXCL ledger; never delete or reset on failed P3.1."""
    require(path.parent.is_dir(), "one-shot ledger parent does not exist")
    require(not path.is_symlink(), "symlink ledger is forbidden")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(path), flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(receipt, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=("preflight", "consume"))
    for name in ("readiness", "report", "matching", "previous", "inventory",
                 "manifest", "evaluator", "protocol"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--freeze-proof", type=Path)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--nonce")
    parser.add_argument("--claim-file", type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    paths = {name: getattr(args, name).resolve() for name in
             ("readiness", "report", "matching", "previous", "inventory",
              "manifest", "evaluator", "protocol")}
    evidence = attest({}, paths=paths)
    if args.mode == "preflight":
        require(args.output is not None and args.freeze_proof is None and
                args.request is None and args.claim_file is None and
                args.nonce is None and args.run_id is None,
                "preflight must not carry any independent test authorization")
        output = args.output.resolve()
        require(not output.exists() and output.parent.is_dir(),
                "preflight requires a fresh output file")
        with output.open("x", encoding="utf-8") as file:
            json.dump(evidence, file, indent=2, sort_keys=True)
            file.write("\n")
        print("P30G_PREFLIGHT: " + json.dumps(evidence, sort_keys=True), flush=True)
    else:
        require(args.output is None and args.freeze_proof is not None and
                args.request is not None and args.claim_file is not None and
                args.nonce and args.run_id and args.run_id.isdecimal(),
                "one-shot consume needs certificate, request, run ID and durable ledger")
        proof = load(args.freeze_proof)
        request = load(args.request)
        validate_certificate(proof, evidence, nonce=args.nonce)
        validate_request(request, nonce=args.nonce)
        receipt = {
            "mode": "p31_independent_test_one_shot_consumed",
            "nonce": args.nonce,
            "github_run_id": args.run_id,
            "freeze_certificate_sha256": digest(args.freeze_proof),
            "test_partition": "test",
            "scientific_merge_authorized": False,
        }
        claim_once(args.claim_file.resolve(), receipt)
        print("P31_ONE_SHOT_CONSUMED: " +
              json.dumps({**receipt, "heldout_content_read": False}), flush=True)


if __name__ == "__main__":
    main()
