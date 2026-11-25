"""P4.4c fictional protocol rehearsal; standard library only.

Run from this checkout: python -B -m scripts.p44c_calibration_readiness \
    --output p44c_report_demo
Output must be a new directory with an existing, unredirected parent path.
No inputs, audio, projects, corpus discovery or detectors.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
import re
import stat


STATUS = "p44c_calibration_readiness_descriptive_only"
VERSION = 1
SEED = 44403
BOOTSTRAP_SEED = 44404
BOOTSTRAP_REPLICATES = 1000
MAX_RECORDS = 500
MAX_EVENTS = 100
MAX_DURATION_S = 3600
ID = re.compile(r"synthetic_[a-z0-9_]{1,80}\Z")
ARMS = ("baseline_fixture", "candidate_fixture")
COVERAGES = ("partial_positive", "reviewed_no_chirp")
PROTECTIONS = dict.fromkeys((
    "p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
    "human_labels_opened", "frozen_calibration_project_opened",
    "external_dataset_opened", "detector_comparison_run"), False)
BASELINE_SPEC = {
    "kind": "fictional_identity_token_not_detector_artifact",
    "identifier": "synthetic_frozen_baseline_v1", "revision": 1,
}
DESIGN = {
    "analysis_partition": "validation",
    "allowed_partitions": ["development", "validation"],
    "leakage_units": ["session_id", "wav_group", "synthetic_content_sha256"],
    "one_record_per_wav": True,
    "matching": {"rule": "maximum_cardinality_one_to_one_center_gates",
                 "time_tolerance_s": 0.015, "frequency_tolerance_khz": 0.5,
                 "ties": "input_order_deterministic_augmenting_paths"},
    "metrics": {
        "partial_positive": {
            "name": "paired_matched_reference_recall",
            "numerator": "matched_available_generated_references",
            "denominator": "available_references_on_complete_pair_wavs",
            "unmatched_events": "unknown_attribution_never_automatic_false_positive",
        },
        "reviewed_no_chirp": {
            "name": "paired_false_positives_per_reviewed_negative_wav",
            "numerator": "generated_events_on_exhaustively_reviewed_negative_wavs",
            "denominator": "exhaustively_reviewed_negative_complete_pair_wavs",
        },
    },
    "pairing": "same_registered_wav_both_arms_known_or_exclude_both",
    "missing_outcome": "unknown_never_zero_failure_or_negative_label",
    "zero_denominator": "null",
    "contrast": "candidate_minus_baseline_ratio_of_pooled_sums",
    "uncertainty": {"unit": "session_id", "method": "paired_cluster_percentile_bootstrap",
                    "confidence": 0.95, "replicates": BOOTSTRAP_REPLICATES,
                    "seed": BOOTSTRAP_SEED, "minimum_paired_sessions": 2},
    "decision": "descriptive_only_no_selection_threshold_or_promotion",
}
LIMITATIONS = [
    "WAV identities, reviews, references, baseline and outcomes are fictional; no audio is synthesized or opened.",
    "Matching and arithmetic rehearse a protocol, not detector comparisons or real performance evidence.",
    "Token hashes check declarations, not WAV identity, provenance authenticity or exhaustive review.",
    "A sealed digest detects changes to this object; it is not a trusted timestamp or proof of preregistration before observations.",
    "Partial recall conditions on available references; unannotated regions and unmatched events remain unknown.",
    "No precision, full-WAV recall, specificity, power or scientific readiness is inferred.",
    "Complete-pair estimates condition on observed pairs; missingness may be informative and bootstrap intervals do not remove that bias.",
    "Bootstrap assumes independent sessions; tiny samples, hidden correlation and site/animal leakage remain unresolved.",
    "Descriptive intervals have no coverage guarantee, multiplicity correction or decision threshold.",
    "Center gates ignore extent/label uncertainty; matching maximizes count, not identity or minimum distance.",
    "Fixed seeds establish reproducibility, not real recording robustness.",
    "Controlled real-data evaluation requires separately approved access and protocol, authenticated reviews, session grouping, a frozen baseline artifact and independent preregistration.",
    "P3 access, V4 changes and scientific merging remain unauthorized.",
]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def equal(left, right):
    """Distinguish JSON booleans from numbers."""
    try:
        return canonical(left) == canonical(right)
    except (TypeError, ValueError):
        return False


def closed(value, fields, reason):
    require(type(value) is dict and set(value) == set(fields.split()), reason)


def identifier(value):
    require(type(value) is str and ID.fullmatch(value) is not None,
            "fictional identifiers only; paths and real identifiers forbidden")


def number(value, low, high, reason):
    require(type(value) in (int, float) and low <= value <= high
            and math.isfinite(value), reason)


def provenance():
    return dict(kind="fictional_generated", generator="p44c_factory_v1", seed=SEED,
                authentication="unverified_synthetic_declaration")


def baseline():
    return dict(identifier=BASELINE_SPEC["identifier"], sha256=digest(BASELINE_SPEC),
                frozen=True, meaning="fictional_token_not_real_baseline")


def seal_protocol(protocol):
    """Hash design/roster/identity without its digest; not a trust service."""
    payload = copy.deepcopy(protocol)
    del payload["preregistration"]["protocol_sha256"]
    return digest(payload)


def event(event_id, time_s, frequency_khz):
    return dict(event_id=event_id, time_s=time_s, frequency_khz=frequency_khz)


def synthetic_protocol():
    """Fresh fixed design: one development and six validation sessions, two WAVs/session."""
    records = []
    for session in range(7):
        for coverage in COVERAGES:
            token = f"synthetic_wav_{session}_{coverage}"
            positive = coverage == "partial_positive"
            refs = [event(f"synthetic_ref_{session}_{i}", 1.0 + i, 24.0 + i)
                    for i in range(1 + session % 4)] if positive else []
            records.append(dict(record_id=token, wav_group=token,
                session_id=f"synthetic_session_{session}",
                synthetic_content_token=token, synthetic_content_sha256=digest(token),
                partition="development" if session == 0 else "validation",
                coverage=coverage, duration_s=10.0 + session, reference_events=refs,
                exhaustive_review=not positive,
                review_id=f"synthetic_review_{session}_{coverage}",
                provenance=provenance()))
    protocol = dict(schema_version=VERSION, synthetic_only=True, provenance=provenance(),
        protections=PROTECTIONS.copy(), baseline=baseline(), records=records,
        preregistration=dict(identifier="synthetic_preregistration_v1",
            declared_timing="before_synthetic_outcomes", design=copy.deepcopy(DESIGN),
            protocol_sha256=""))
    protocol["preregistration"]["protocol_sha256"] = seal_protocol(protocol)
    return protocol


def validate_events(events, duration, references=False):
    require(type(events) is list and len(events) <= MAX_EVENTS, "bounded event list required")
    seen = set()
    for row in events:
        closed(row, "event_id time_s frequency_khz", "closed event schema required")
        identifier(row["event_id"])
        require(row["event_id"] not in seen, "duplicate event ID")
        seen.add(row["event_id"])
        number(row["time_s"], 0, duration, "event center outside WAV duration")
        number(row["frequency_khz"], 0.001, 200, "invalid event frequency")
    if references:
        require(bool(events), "positive WAV needs available reference events")


def validate_protocol(protocol):
    """Pure provenance, coverage and leakage checks."""
    closed(protocol, "schema_version synthetic_only provenance protections baseline records preregistration",
           "closed protocol schema; no inputs")
    require(type(protocol["schema_version"]) is int and protocol["schema_version"] == VERSION,
            "unsupported protocol version")
    require(protocol["synthetic_only"] is True, "synthetic-only declaration required")
    require(equal(protocol["provenance"], provenance()), "fictional generated provenance required")
    require(equal(protocol["protections"], PROTECTIONS), "source-only protections changed")
    require(equal(protocol["baseline"], baseline()), "frozen fictional baseline identity changed")
    pre = protocol["preregistration"]
    closed(pre, "identifier declared_timing design protocol_sha256", "closed preregistration schema required")
    require(pre["identifier"] == "synthetic_preregistration_v1"
            and pre["declared_timing"] == "before_synthetic_outcomes", "preregistration declaration changed")
    require(equal(pre["design"], DESIGN), "preregistered paired metrics/design changed")
    records = protocol["records"]
    require(type(records) is list and 0 < len(records) <= MAX_RECORDS, "bounded nonempty WAV roster required")
    ids, groups, contents, reviews, reference_ids, sessions, strata = set(), {}, set(), set(), set(), {}, set()
    for row in records:
        closed(row, "record_id wav_group session_id synthetic_content_token synthetic_content_sha256 "
               "partition coverage duration_s reference_events exhaustive_review review_id provenance",
               "closed WAV schema required")
        for key in ("record_id", "wav_group", "session_id", "synthetic_content_token", "review_id"):
            identifier(row[key])
        require(row["record_id"] not in ids, "duplicate WAV record ID")
        ids.add(row["record_id"])
        require(equal(row["provenance"], provenance()), "WAV/review provenance must be fictional generated")
        partition, coverage = row["partition"], row["coverage"]
        require(type(partition) is str and partition in DESIGN["allowed_partitions"], "forbidden partition")
        require(type(coverage) is str and coverage in COVERAGES, "exclusive declared coverage required")
        number(row["duration_s"], 0.001, MAX_DURATION_S, "invalid WAV duration")
        validate_events(row["reference_events"], row["duration_s"], coverage == "partial_positive")
        positive = coverage == "partial_positive"
        require((positive and row["exhaustive_review"] is False)
                or (not positive and row["exhaustive_review"] is True and not row["reference_events"]),
                "partial positive and exhaustive reviewed no_chirp WAVs are mutually exclusive")
        require(row["review_id"] not in reviews, "duplicate fictional review ID")
        reviews.add(row["review_id"])
        for ref in row["reference_events"]:
            require(ref["event_id"] not in reference_ids, "reference reused across WAVs")
            reference_ids.add(ref["event_id"])
        group = row["wav_group"]
        require(group not in groups, "duplicate/leaking WAV group or conflicting coverage; consolidate first")
        groups[group] = partition
        content = row["synthetic_content_sha256"]
        require(type(content) is str and content == digest(row["synthetic_content_token"]),
                "synthetic content fingerprint mismatch")
        require(content not in contents, "duplicate/leaking content under a WAV alias")
        contents.add(content)
        session = row["session_id"]
        require(session not in sessions or sessions[session] == partition, "session split leakage")
        sessions[session] = partition
        strata.add((partition, coverage))
    require(strata == {(p, c) for p in DESIGN["allowed_partitions"] for c in COVERAGES},
            "both coverage types required in each registered partition")
    require(type(pre["protocol_sha256"]) is str and pre["protocol_sha256"] == seal_protocol(protocol),
            "stale preregistration seal; roster/design/identity changed")
    return dict(wavs=len(ids), sessions=len(sessions), reference_events=len(reference_ids),
                validation_wavs=sum(r["partition"] == "validation" for r in records))


def synthetic_outcomes(protocol, scenario="mixed_missing"):
    """Bernoulli retention, center jitter and extra events, without detectors.

    Apply missingness last so scenarios share generated observations.
    """
    validate_protocol(protocol)
    require(scenario in ("complete", "mixed_missing", "all_missing", "single_session"),
            "unknown fictional outcome scenario")
    rng = random.Random(SEED)
    results = []
    for row in protocol["records"]:
        if row["partition"] != "validation":
            continue
        for arm in ARMS:
            events = []
            for ref in row["reference_events"]:
                if rng.random() < 0.65:
                    events.append(event(f"synthetic_observed_{len(events)}",
                        ref["time_s"] + rng.uniform(-0.01, 0.01),
                        ref["frequency_khz"] + rng.uniform(-0.3, 0.3)))
            for _ in range(rng.randrange(3)):
                events.append(event(f"synthetic_observed_{len(events)}", 8.0, 60.0))
            results.append(dict(record_id=row["record_id"], arm=arm, state="known",
                                events=events, reason=None))
    if scenario == "mixed_missing":
        # Explicit, absent, and both-arm missingness.
        missing = {(0, ARMS[1]), (3, ARMS[0]), (8, ARMS[0]), (8, ARMS[1])}
        validation = [r for r in protocol["records"] if r["partition"] == "validation"]
        for index, arm in sorted(missing):
            selected = next(r for r in results if r["record_id"] == validation[index]["record_id"]
                            and r["arm"] == arm)
            if index == 3:
                results.remove(selected)
            else:
                selected.update(state="unknown", events=None, reason="synthetic_not_observed")
    elif scenario in ("all_missing", "single_session"):
        first = next(r["session_id"] for r in protocol["records"] if r["partition"] == "validation")
        allowed = {r["record_id"] for r in protocol["records"] if r["session_id"] == first}
        results = [r for r in results if scenario == "single_session" and r["record_id"] in allowed]
    return dict(schema_version=VERSION, protocol_sha256=protocol["preregistration"]["protocol_sha256"],
                baseline_sha256=protocol["baseline"]["sha256"], provenance=provenance(), results=results)


def validate_outcomes(protocol, outcomes):
    validate_protocol(protocol)
    closed(outcomes, "schema_version protocol_sha256 baseline_sha256 provenance results",
           "closed fictional outcome schema required")
    require(type(outcomes["schema_version"]) is int and outcomes["schema_version"] == VERSION,
            "unsupported outcome version")
    require(outcomes["protocol_sha256"] == protocol["preregistration"]["protocol_sha256"],
            "outcomes bound to different preregistration")
    require(outcomes["baseline_sha256"] == protocol["baseline"]["sha256"], "outcome baseline mismatch")
    require(equal(outcomes["provenance"], provenance()), "outcomes must be fictional generated")
    rows = outcomes["results"]
    require(type(rows) is list and len(rows) <= MAX_RECORDS * 2, "bounded outcome list required")
    records = {r["record_id"]: r for r in protocol["records"] if r["partition"] == "validation"}
    indexed = {}
    for row in rows:
        closed(row, "record_id arm state events reason", "closed arm outcome schema required")
        identifier(row["record_id"])
        require(row["record_id"] in records, "unregistered/development outcome WAV")
        require(type(row["arm"]) is str and row["arm"] in ARMS, "unregistered arm")
        key = (row["record_id"], row["arm"])
        require(key not in indexed, "duplicate arm/WAV outcome")
        require(type(row["state"]) is str and row["state"] in ("known", "unknown"), "invalid outcome state")
        if row["state"] == "unknown":
            require(row["events"] is None and row["reason"] == "synthetic_not_observed",
                    "unknown outcomes require null events and explicit synthetic reason")
        else:
            require(row["reason"] is None, "known outcome must not have missingness reason")
            validate_events(row["events"], records[row["record_id"]]["duration_s"])
        indexed[key] = row
    return indexed


def match_events(references, observations):
    """Caller validates events; augmenting paths avoid greedy undercounting.

    MAX_EVENTS bounds recursion and work. This is not a detector.
    """
    require(len(references) <= MAX_EVENTS and len(observations) <= MAX_EVENTS, "matching size limit")
    gates = DESIGN["matching"]
    edges = [[j for j, obs in enumerate(observations)
              if abs(ref["time_s"] - obs["time_s"]) <= gates["time_tolerance_s"]
              and abs(ref["frequency_khz"] - obs["frequency_khz"]) <= gates["frequency_tolerance_khz"]]
             for ref in references]
    owners = {}

    def augment(i, visited):
        for j in edges[i]:
            if j not in visited:
                visited.add(j)
                if j not in owners or augment(owners[j], visited):
                    owners[j] = i
                    return True
        return False

    for i in range(len(references)):
        augment(i, set())
    return sorted((i, j) for j, i in owners.items())


def quantile(values, probability):
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def aggregate(pairs, coverage):
    """Paired contrast with planned denominators retained."""
    eligible = [r for r in pairs if r["coverage"] == coverage]
    complete = [r for r in eligible if r["pair_state"] == "complete"]
    groups = {}
    for row in complete:
        sums = groups.setdefault(row["session_id"], [0, 0, 0])
        for index, key in enumerate(("baseline_numerator", "candidate_numerator", "denominator")):
            sums[index] += row[key]
    b, c, d = (sum(row[key] for row in complete)
               for key in ("baseline_numerator", "candidate_numerator", "denominator"))
    interval, reason = None, "zero_paired_denominator" if not d else "fewer_than_two_paired_sessions"
    if d and len(groups) >= 2:
        rng = random.Random(BOOTSTRAP_SEED)
        clusters = [groups[key] for key in sorted(groups)]
        differences = []
        for _ in range(BOOTSTRAP_REPLICATES):
            sampled = [rng.choice(clusters) for _ in clusters]
            differences.append(sum(x[1] - x[0] for x in sampled) / sum(x[2] for x in sampled))
        interval = [quantile(differences, 0.025), quantile(differences, 0.975)]
        reason = "conditional_on_complete_pairs_independent_sessions_assumed"
    return dict(metric=DESIGN["metrics"][coverage]["name"], coverage=coverage,
        eligible_wavs=len(eligible), complete_pair_wavs=len(complete),
        unknown_pair_wavs=len(eligible) - len(complete),
        baseline_only_wavs=sum(r["baseline_state"] == "known" and r["candidate_state"] != "known" for r in eligible),
        candidate_only_wavs=sum(r["candidate_state"] == "known" and r["baseline_state"] != "known" for r in eligible),
        both_unknown_wavs=sum(r["baseline_state"] != "known" and r["candidate_state"] != "known" for r in eligible),
        eligible_denominator=sum(r["planned_denominator"] for r in eligible), paired_denominator=d,
        unknown_pair_denominator=sum(r["planned_denominator"] for r in eligible if r["pair_state"] != "complete"),
        baseline_numerator=b if d else None, candidate_numerator=c if d else None,
        baseline_estimate=b / d if d else None, candidate_estimate=c / d if d else None,
        candidate_minus_baseline=(c - b) / d if d else None,
        paired_sessions=len(groups), delta_ci95_session_bootstrap=interval,
        uncertainty_reason=reason)


def measure(protocol, outcomes):
    indexed = validate_outcomes(protocol, outcomes)
    pairs = []
    for row in protocol["records"]:
        if row["partition"] != "validation":
            continue
        positive = row["coverage"] == "partial_positive"
        pair = dict(record_id=row["record_id"], session_id=row["session_id"], coverage=row["coverage"],
                    planned_denominator=len(row["reference_events"]) if positive else 1)
        for arm, prefix in zip(ARMS, ("baseline", "candidate")):
            outcome = indexed.get((row["record_id"], arm))
            known = outcome is not None and outcome["state"] == "known"
            pair[prefix + "_state"] = "known" if known else "unknown"
            pair[prefix + "_missing_reason"] = None if known else (
                "absent_outcome" if outcome is None else outcome["reason"])
            count, unmatched = None, None
            if known:
                events = outcome["events"]
                count = len(match_events(row["reference_events"], events)) if positive else len(events)
                unmatched = len(events) - count if positive else None
            pair[prefix + "_observed_numerator"] = count
            pair[prefix + "_unmatched_positive_events_unknown_attribution"] = unmatched
        complete = pair["baseline_state"] == pair["candidate_state"] == "known"
        pair.update(pair_state="complete" if complete else "unknown",
                    denominator=pair["planned_denominator"] if complete else None,
                    baseline_numerator=pair["baseline_observed_numerator"] if complete else None,
                    candidate_numerator=pair["candidate_observed_numerator"] if complete else None)
        pair["candidate_minus_baseline"] = ((pair["candidate_numerator"] - pair["baseline_numerator"])
                                             / pair["denominator"] if complete else None)
        pairs.append(pair)
    return pairs, [aggregate(pairs, coverage) for coverage in COVERAGES]


def synthetic_cases():
    """Fresh invalid cases: all mutations are declarations, never file accesses."""
    protocol = synthetic_protocol()
    outcomes = synthetic_outcomes(protocol)
    cases = [("valid_mixed_missing", True, protocol, outcomes)]
    for scenario in ("complete", "all_missing", "single_session"):
        cases.append(("valid_" + scenario, True, copy.deepcopy(protocol), synthetic_outcomes(protocol, scenario)))
    changes = [
        ("real_provenance", "p.provenance.kind", "human"),
        ("p3_access", "p.protections.p3_opened", True),
        ("v4_change", "p.protections.v4_modified", True),
        ("merge_authorization", "p.protections.scientific_merge_authorized", True),
        ("input_path", "p.project", "forbidden"),
        ("baseline_drift", "p.baseline.sha256", "0" * 64),
        ("metric_drift", "p.preregistration.design.missing_outcome", "zero"),
        ("implicit_negative", "p.records.1.exhaustive_review", False),
        ("exhaustive_positive", "p.records.0.exhaustive_review", True),
        ("negative_with_references", "p.records.1.reference_events", protocol["records"][0]["reference_events"]),
        ("session_leakage", "p.records.2.session_id", protocol["records"][0]["session_id"]),
        ("wav_group_leakage", "p.records.2.wav_group", protocol["records"][0]["wav_group"]),
        ("stale_roster_seal", "p.records.2.duration_s", 20.0),
        ("unknown_as_zero", "o.results.1.events", []),
        ("wrong_outcome_baseline", "o.baseline_sha256", "0" * 64),
        ("wrong_outcome_protocol", "o.protocol_sha256", "0" * 64),
        ("duplicate_arm", "o.results", outcomes["results"] + [outcomes["results"][0]]),
        ("development_outcome", "o.results.0.record_id", protocol["records"][0]["record_id"]),
        ("nonfinite_event", "o.results.0.events", [event("synthetic_bad", float("inf"), 24)]),
    ]
    for name, path, value in changes:
        p, o = copy.deepcopy(protocol), copy.deepcopy(outcomes)
        keys = [int(k) if k.isdigit() else k for k in path.split(".")]
        target = {"p": p, "o": o}
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = copy.deepcopy(value)
        cases.append((name, False, p, o))
    p, o = copy.deepcopy(protocol), copy.deepcopy(outcomes)
    for key in ("synthetic_content_token", "synthetic_content_sha256"):
        p["records"][2][key] = p["records"][0][key]
    cases.append(("content_alias_leakage", False, p, o))
    return cases


def csv_table(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def build_report():
    protocol = synthetic_protocol()
    outcomes = synthetic_outcomes(protocol)
    pairs, metrics = measure(protocol, outcomes)
    cases = []
    for name, expected, p, o in synthetic_cases():
        try:
            measure(p, o)
            accepted, reason = True, "valid_fictional_protocol_missingness_retained"
        except ValueError as exc:
            accepted, reason = False, str(exc)
        require(accepted is expected, "fail-closed regression: " + name)
        cases.append(dict(case_id=name, expected_accept=expected, accepted=accepted, reason=reason))
    metric_rows = []
    for metric in metrics:
        row = {k: v for k, v in metric.items() if k != "delta_ci95_session_bootstrap"}
        interval = metric["delta_ci95_session_bootstrap"]
        row.update(delta_ci95_low=interval[0] if interval else None,
                   delta_ci95_high=interval[1] if interval else None)
        metric_rows.append(row)
    tables = {"synthetic_pairs.csv": csv_table(pairs), "paired_metrics.csv": csv_table(metric_rows),
              "protocol_cases.csv": csv_table(cases)}
    summary = dict(schema_version=VERSION, status=STATUS, synthetic_only=True, **PROTECTIONS,
        scientific_evaluation_run=False, source_inputs_read=0,
        seeds=dict(factory=SEED, session_bootstrap=BOOTSTRAP_SEED),
        limits=dict(max_wavs=MAX_RECORDS, max_events_per_wav_arm=MAX_EVENTS,
                    max_duration_s=MAX_DURATION_S, bootstrap_replicates=BOOTSTRAP_REPLICATES),
        fixture_inventory=validate_protocol(protocol),
        readiness=dict(synthetic_protocol_valid=True, fictional_outcomes_valid=True,
            all_preregistered_pairs_observed=all(r["pair_state"] == "complete" for r in pairs),
            real_data_evaluation_authorized=False, scientific_readiness="not_established"),
        protocol_example=protocol, outcome_example=outcomes, outcome_sha256=digest(outcomes),
        measured_synthetic_metrics=metrics,
        fail_closed_examples=dict(total=len(cases), accepted=sum(r["accepted"] for r in cases),
                                  rejected=sum(not r["accepted"] for r in cases)),
        csv_semantics="Blank numeric cells mean unknown/undefined, never zero. Observed one-arm counts are diagnostic only; paired estimates exclude both arms of incomplete pairs.",
        csv_sha256={name: hashlib.sha256(table.encode("utf-8")).hexdigest() for name, table in tables.items()},
        limitations=LIMITATIONS.copy())
    return summary, tables


def write_report(output, summary, tables):
    """Write only generated reports to the explicitly selected new directory."""
    output = Path(output)
    require(".." not in output.parts, "parent traversal forbidden")
    output = Path(os.path.abspath(output))
    require(set(tables) == {"synthetic_pairs.csv", "paired_metrics.csv", "protocol_cases.csv"},
            "closed report file allowlist required")
    # Check root first, refusing links/junctions before inspecting descendants.
    for parent in reversed(output.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
                and not (getattr(info, "st_file_attributes", 0) & 0x400), "redirected/non-directory output ancestor refused")
    output.mkdir(exist_ok=False)
    payloads = {"summary.json": json.dumps(summary, sort_keys=True, indent=2, allow_nan=False) + "\n", **tables}
    for name, data in payloads.items():
        with (output / name).open("x", encoding="utf-8", newline="") as stream:
            stream.write(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path,
                        help="new report directory; parent path must exist without links/junctions")
    args = parser.parse_args(argv)
    summary, tables = build_report()
    write_report(args.output, summary, tables)
    print("P44C_CALIBRATION_READINESS: " + STATUS)


if __name__ == "__main__":
    main()
