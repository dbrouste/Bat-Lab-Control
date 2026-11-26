"""P4.4e fictional source-only preregistration/gate rehearsal (stdlib only).

Run: python -B -m scripts.p44e_decision_gate --output NEW_DIRECTORY
Writes generated JSON/CSV only; no project, waveform, label or detector inputs.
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


STATUS = "p44e_decision_gate_descriptive_only"
SEEDS = (44451, 44452, 44453)
BOOTSTRAP_SEED = 44454
BOOTSTRAP_REPLICATES = 1000
MAX_RECORDS, MAX_EVENTS, MAX_DURATION_S = 200, 50, 60.0
ARMS = ("baseline_fixture", "candidate_fixture")
COVERAGES = ("partial_positive", "exhaustive_no_chirp")
SCENARIOS = ("gain", "neutral", "negative_regression", "mixed_missing",
             "all_missing", "single_session")
PROTECTIONS = dict.fromkeys((
    "p3_opened", "v4_modified", "scientific_merge_authorized", "real_wav_opened",
    "human_labels_opened", "frozen_calibration_project_opened", "external_dataset_opened",
    "real_benchmark_authorized", "automatic_promotion", "production_changes"), False)
BASELINE_SPEC = dict(identifier="synthetic_v4_identity_token", revision=1,
                     meaning="fictional_token_not_actual_v4_artifact", immutable=True)
CANDIDATE_SPEC = dict(identifier="synthetic_candidate_identity_token", revision=1,
                      meaning="fictional_token_not_actual_detector", separate_from_v4=True)
ID = re.compile(r"synthetic_[a-z0-9_]{1,90}\Z")
DESIGN = {
    "purpose": "rehearse whether to request human approval for a later real-calibration benchmark",
    "hypothesis": "fictional candidate improves available-reference recall without excess no_chirp events",
    "partitions": ["development", "validation"],
    "analysis_partition": "validation",
    "embargo": "held_out_P3_never_opened_never_tuned_never_scored",
    "baseline": "V4_immutable_candidate_is_separate_no_production_changes",
    "matching": {"rule": "maximum_cardinality_one_to_one_center_gates",
                 "time_s": 0.015, "frequency_khz": 0.5,
                 "tie_rule": "input_order_augmenting_paths"},
    "positive_metric": "matched_available_references/available_references_on_complete_pairs",
    "negative_metric": "events_on_explicit_exhaustive_no_chirp/complete_negative_record_pairs",
    "partial_annotation": "unmatched_predictions_unknown_attribution_no_precision_or_full_record_recall",
    "negative_rule": "explicit_no_chirp_label_and_exhaustive_review_and_no_references",
    "pairing": "same_record_both_arms_known_else_exclude_both_keep_planned_denominators",
    "missingness": "absent_or_explicit_unknown_never_zero_or_negative_label",
    "zero_denominator": "null_never_fabricate_metrics",
    "contrast": "candidate_minus_baseline_ratio_of_pooled_sums",
    "leakage_units": ["session_id", "record_group", "content_sha256"],
    "uncertainty": {"method": "paired_session_cluster_percentile_bootstrap",
                    "seed": BOOTSTRAP_SEED, "replicates": BOOTSTRAP_REPLICATES,
                    "quantiles": [0.025, 0.975], "min_sessions_for_interval": 2},
    "gate": {"minimum_sessions_per_coverage": 8, "minimum_available_references": 24,
             "minimum_no_chirp_records": 8, "minimum_complete_pair_fraction": 1.0,
             "recall_delta_ci_low_at_least": 0.05,
             "no_chirp_event_rate_delta_ci_high_at_most": 0.10,
             "joint_rule": "all_requirements_both_metrics_no_posthoc_selection",
             "threshold_scope": "illustrative_synthetic_contract_not_validated_real_thresholds"},
    "multiplicity": "two_fixed_metrics_joint_screen_no_search_no_real_significance_claim",
    "registered_scenarios": list(SCENARIOS), "registered_seeds": list(SEEDS),
    "decision": "stop_or_go_seek_human_authorization_never_execute_benchmark",
    "real_transition_requirements": [
        "Named human explicitly authorizes exact frozen calibration scope and access, separately from this rehearsal.",
        "Independent preregistration timestamp fixes real thresholds, sample size/power, stopping and multiplicity before real outcomes.",
        "Authenticate partial reference coverage and explicit exhaustive no_chirp reviews; adjudicate uncertainty before scoring.",
        "Verify real session/content split isolation and independence without opening held-out P3.",
        "Verify frozen actual V4 artifact identity read-only; freeze separate candidate and evaluation code.",
        "Human reviews missingness, exclusions, uncertainty and stop/go outcome; no automatic promotion or scientific merge.",
    ],
}
LIMITATIONS = [
    "All records, references, reviews, baseline and candidate identities and outcomes are fictional generated event lists; no audio is used.",
    "Measured calculations test matching, missingness and a decision contract, not actual detector performance or real scientific readiness.",
    "Synthetic success can only recommend requesting human authorization; real access and scientific merging remain unauthorized.",
    "Hashes bind declarations, not authenticity, a trusted preregistration timestamp, real V4 integrity or actual exhaustive review.",
    "Available-reference recall is conditional on partial annotations; unmatched positive events remain unknown, not false positives.",
    "Explicit exhaustive no_chirp event counts are per record, not specificity, precision or a duration-normalized rate.",
    "Complete-pair estimates condition on observed pairs; informative missingness can bias them. The gate stops on any missing pair.",
    "Session bootstrap assumes independent exchangeable sessions; twelve synthetic sessions and fixed seeds give no population coverage guarantee.",
    "Shared negative-arm draws force zero contrasts in gain; zero-width intervals reflect synthetic coupling, not proof of safety.",
    "Percentile intervals and illustrative joint thresholds are not calibrated hypothesis tests or power evidence; no multiplicity-adjusted significance is claimed.",
    "Center matching ignores event extents and label uncertainty; maximum cardinality is not a source identity estimate.",
    "No environment, microphone, biological, site or animal generalization, calibration quality or future benchmark outcome is established.",
    "No adaptive threshold/seed selection, P3 access, baseline V4 modification, production changes or automatic promotion is allowed.",
]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def equal(left, right):
    """JSON equality without Python's bool/int aliasing."""
    try:
        return canonical(left) == canonical(right)
    except (TypeError, ValueError):
        return False


def closed(value, keys, reason):
    require(type(value) is dict and set(value) == set(keys.split()), reason)


def identifier(value):
    require(type(value) is str and ID.fullmatch(value) is not None,
            "synthetic identifiers only; no paths or real identifiers")


def number(value, low, high):
    require(type(value) in (int, float) and low <= value <= high and math.isfinite(value),
            "bounded finite non-boolean numeric value required")


def provenance(seed):
    return dict(kind="fictional_generated", factory="p44e_event_factory_v1", seed=seed,
                authentication="unverified_synthetic_declaration")


def seal(protocol):
    payload = copy.deepcopy(protocol)
    del payload["preregistration"]["sha256"]
    return digest(payload)


def event(event_id, time_s, frequency_khz):
    return dict(event_id=event_id, time_s=time_s, frequency_khz=frequency_khz)


def synthetic_protocol(seed=SEEDS[0]):
    """Roster before draws: two development, twelve validation sessions."""
    require(type(seed) is int and seed in SEEDS, "registered seed required")
    records = []
    for session in range(14):
        for coverage in COVERAGES:
            token = f"synthetic_{seed}_{session}_{coverage}"
            positive = coverage == "partial_positive"
            records.append(dict(record_id=token, record_group=token,
                content_token=token, content_sha256=digest(token),
                session_id=f"synthetic_session_{session}",
                partition="development" if session < 2 else "validation",
                coverage=coverage, label="chirp" if positive else "no_chirp",
                exhaustive_review=not positive, review_id=f"synthetic_review_{seed}_{session}_{coverage}",
                duration_s=10.0,
                references=[event(f"synthetic_ref_{seed}_{session}_{i}", 1.0+i, 24.0+i)
                            for i in range(4)] if positive else []))
    protocol = dict(version=1, synthetic_only=True, provenance=provenance(seed),
        protections=PROTECTIONS.copy(), baseline=dict(spec=copy.deepcopy(BASELINE_SPEC), sha256=digest(BASELINE_SPEC)),
        candidate=dict(spec=copy.deepcopy(CANDIDATE_SPEC), sha256=digest(CANDIDATE_SPEC)), records=records,
        preregistration=dict(identifier="synthetic_preregistration_p44e_v1",
            timing="before_synthetic_outcomes_not_a_real_timestamp", design=copy.deepcopy(DESIGN), sha256=""))
    protocol["preregistration"]["sha256"] = seal(protocol)
    return protocol


def validate_events(events, duration):
    require(type(events) is list and len(events) <= MAX_EVENTS, "bounded event list required")
    seen = set()
    for item in events:
        closed(item, "event_id time_s frequency_khz", "closed event schema required")
        identifier(item["event_id"])
        require(item["event_id"] not in seen, "duplicate event ID")
        seen.add(item["event_id"])
        number(item["time_s"], 0, duration)
        number(item["frequency_khz"], 0.001, 200)


def validate_protocol(protocol):
    closed(protocol, "version synthetic_only provenance protections baseline candidate records preregistration",
           "closed protocol schema; inputs and supplied metrics forbidden")
    require(type(protocol["version"]) is int and protocol["version"] == 1
            and protocol["synthetic_only"] is True, "source-only version/declaration required")
    prov = protocol["provenance"]
    closed(prov, "kind factory seed authentication", "closed synthetic provenance required")
    require(type(prov["seed"]) is int and prov["seed"] in SEEDS
            and equal(prov, provenance(prov["seed"])), "registered fictional provenance required")
    require(equal(protocol["protections"], PROTECTIONS), "P3/V4/access/authorization protections changed")
    for name, spec in (("baseline", BASELINE_SPEC), ("candidate", CANDIDATE_SPEC)):
        require(equal(protocol[name], dict(spec=spec, sha256=digest(spec))),
                "frozen fictional " + name + " identity changed")
    pre = protocol["preregistration"]
    closed(pre, "identifier timing design sha256", "closed preregistration required")
    require(pre["identifier"] == "synthetic_preregistration_p44e_v1"
            and pre["timing"] == "before_synthetic_outcomes_not_a_real_timestamp"
            and equal(pre["design"], DESIGN), "preregistered design or timing changed")
    rows = protocol["records"]
    require(type(rows) is list and 0 < len(rows) <= MAX_RECORDS, "bounded nonempty roster required")
    seen = {key: set() for key in ("record_id", "record_group", "content_sha256", "review_id")}
    refs, sessions, strata = set(), {}, set()
    for row in rows:
        closed(row, "record_id record_group content_token content_sha256 session_id partition coverage "
               "label exhaustive_review review_id duration_s references", "closed fictional record schema required")
        for key in ("record_id", "record_group", "content_token", "session_id", "review_id"):
            identifier(row[key])
        require(type(row["content_sha256"]) is str and row["content_sha256"] == digest(row["content_token"]),
                "fictional content fingerprint mismatch")
        for key, values in seen.items():
            require(row[key] not in values, "duplicate/leaking " + key)
            values.add(row[key])
        partition, coverage = row["partition"], row["coverage"]
        require(type(partition) is str and partition in DESIGN["partitions"], "forbidden partition; P3 embargo")
        require(type(coverage) is str and coverage in COVERAGES, "explicit exclusive coverage required")
        require(row["session_id"] not in sessions or sessions[row["session_id"]] == partition, "session split leakage")
        sessions[row["session_id"]] = partition
        strata.add((partition, coverage))
        number(row["duration_s"], 0.001, MAX_DURATION_S)
        validate_events(row["references"], row["duration_s"])
        positive = coverage == "partial_positive"
        require((positive and row["label"] == "chirp" and row["exhaustive_review"] is False
                 and bool(row["references"])) or
                (not positive and row["label"] == "no_chirp" and row["exhaustive_review"] is True
                 and not row["references"]), "partial annotations / explicit exhaustive no_chirp contract violated")
        for ref in row["references"]:
            require(ref["event_id"] not in refs, "reference identity reused across records")
            refs.add(ref["event_id"])
    require(strata == {(p, c) for p in DESIGN["partitions"] for c in COVERAGES},
            "both coverage types required in development and validation")
    require(type(pre["sha256"]) is str and pre["sha256"] == seal(protocol), "stale preregistration seal")
    return dict(records=len(rows), sessions=len(sessions), available_references=len(refs))


def synthetic_outcomes(protocol, scenario="gain"):
    """Seeded fictional events: retention .45/.98, jitter +/- .004 s/.1 kHz.

    Positive extras are unknown; negatives share Bernoulli(.25) counts.
    Regression adds one candidate event; neutral copies baseline; missingness last.
    """
    validate_protocol(protocol)
    require(type(scenario) is str and scenario in SCENARIOS, "registered synthetic scenario required")
    rng = random.Random(protocol["provenance"]["seed"])
    results = []
    rows = [r for r in protocol["records"] if r["partition"] == "validation"]
    for index, row in enumerate(rows):
        observations = []
        shared_negative_count = int(rng.random() < 0.25)
        for arm in ARMS:
            events = []
            for ref in row["references"]:
                retained = rng.random() < (0.45 if arm == ARMS[0] else 0.98)
                t = ref["time_s"] + rng.uniform(-0.004, 0.004)
                f = ref["frequency_khz"] + rng.uniform(-0.1, 0.1)
                if retained:
                    events.append(event(f"synthetic_observation_{len(events)}", t, f))
            count = rng.randrange(3) if row["references"] else shared_negative_count
            if not row["references"] and scenario == "negative_regression" and arm == ARMS[1]:
                count += 1
            for i in range(count):
                events.append(event(f"synthetic_extra_{i}", 8.0 + i*0.1, 60.0))
            observations.append(events)
        if scenario == "neutral":
            observations[1] = copy.deepcopy(observations[0])
        for arm, events in zip(ARMS, observations):
            if scenario == "all_missing" or (scenario == "single_session" and row["session_id"] != rows[0]["session_id"]):
                continue
            if scenario == "mixed_missing" and index == 1 and arm == ARMS[0]:
                continue  # Absent is different from known empty.
            unknown = scenario == "mixed_missing" and index == 0 and arm == ARMS[1]
            results.append(dict(record_id=row["record_id"], arm=arm,
                state="unknown" if unknown else "known", events=None if unknown else events,
                reason="synthetic_unobserved" if unknown else None))
    return dict(version=1, provenance=copy.deepcopy(protocol["provenance"]), scenario=scenario,
        protocol_sha256=protocol["preregistration"]["sha256"],
        baseline_sha256=protocol["baseline"]["sha256"], candidate_sha256=protocol["candidate"]["sha256"], results=results)


def validate_outcomes(protocol, outcomes):
    validate_protocol(protocol)
    closed(outcomes, "version provenance scenario protocol_sha256 baseline_sha256 candidate_sha256 results",
           "closed outcome schema; supplied metrics forbidden")
    require(type(outcomes["version"]) is int and outcomes["version"] == 1, "invalid outcome version")
    require(equal(outcomes["provenance"], protocol["provenance"]), "fictional outcome provenance mismatch")
    require(type(outcomes["scenario"]) is str and outcomes["scenario"] in SCENARIOS, "unregistered scenario")
    require(outcomes["protocol_sha256"] == protocol["preregistration"]["sha256"], "different preregistration")
    for name in ("baseline", "candidate"):
        require(outcomes[name + "_sha256"] == protocol[name]["sha256"], "outcome identity mismatch: " + name)
    rows = outcomes["results"]
    require(type(rows) is list and len(rows) <= MAX_RECORDS*2, "bounded outcomes required")
    records = {r["record_id"]: r for r in protocol["records"] if r["partition"] == "validation"}
    indexed = {}
    for row in rows:
        closed(row, "record_id arm state events reason", "closed arm outcome schema required")
        identifier(row["record_id"])
        require(row["record_id"] in records, "unregistered/development outcome record")
        require(type(row["arm"]) is str and row["arm"] in ARMS, "unregistered outcome arm")
        key = row["record_id"], row["arm"]
        require(key not in indexed, "duplicate record/arm outcome")
        require(type(row["state"]) is str and row["state"] in ("known", "unknown"), "invalid outcome state")
        if row["state"] == "unknown":
            require(row["events"] is None and row["reason"] == "synthetic_unobserved", "unknown must remain null with reason")
        else:
            require(row["reason"] is None, "known outcome cannot have missingness reason")
            validate_events(row["events"], records[row["record_id"]]["duration_s"])
        indexed[key] = row
    return indexed


def match_events(references, observations):
    """Bounded maximum cardinality; input order ties."""
    require(len(references) <= MAX_EVENTS and len(observations) <= MAX_EVENTS, "matching size limit")
    gates = DESIGN["matching"]
    edges = [[j for j, obs in enumerate(observations)
              if abs(ref["time_s"]-obs["time_s"]) <= gates["time_s"]
              and abs(ref["frequency_khz"]-obs["frequency_khz"]) <= gates["frequency_khz"]]
             for ref in references]
    owners = {}

    def augment(i, seen):
        for j in edges[i]:
            if j not in seen:
                seen.add(j)
                if j not in owners or augment(owners[j], seen):
                    owners[j] = i
                    return True
        return False

    for i in range(len(references)):
        augment(i, set())
    return sorted((i, j) for j, i in owners.items())


def quantile(values, probability):
    ordered = sorted(values)
    position = (len(ordered)-1)*probability
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high]-ordered[low])*(position-low)


def aggregate(pairs, coverage):
    eligible = [r for r in pairs if r["coverage"] == coverage]
    complete = [r for r in eligible if r["pair_state"] == "complete"]
    groups = {}
    for row in complete:
        sums = groups.setdefault(row["session_id"], [0, 0, 0])
        for i, key in enumerate(("baseline_numerator", "candidate_numerator", "denominator")):
            sums[i] += row[key]
    b, c, d = (sum(row[key] for row in complete)
               for key in ("baseline_numerator", "candidate_numerator", "denominator"))
    interval = None
    reason = "zero_paired_denominator" if not d else "fewer_than_two_paired_sessions"
    if d and len(groups) >= DESIGN["uncertainty"]["min_sessions_for_interval"]:
        clusters = [groups[key] for key in sorted(groups)]
        rng = random.Random(BOOTSTRAP_SEED)
        draws = []
        for _ in range(BOOTSTRAP_REPLICATES):
            sampled = [rng.choice(clusters) for _ in clusters]
            draws.append(sum(x[1]-x[0] for x in sampled)/sum(x[2] for x in sampled))
        interval = [quantile(draws, 0.025), quantile(draws, 0.975)]
        reason = "conditional_on_complete_pairs_independent_sessions_assumed"
    return dict(coverage=coverage,
        metric="available_reference_recall" if coverage == COVERAGES[0] else "events_per_explicit_no_chirp_record",
        eligible_records=len(eligible), complete_pair_records=len(complete),
        unknown_pair_records=len(eligible)-len(complete), paired_sessions=len(groups),
        complete_pair_fraction=len(complete)/len(eligible) if eligible else None,
        planned_denominator=sum(r["planned_denominator"] for r in eligible), paired_denominator=d,
        unknown_pair_denominator=sum(r["planned_denominator"] for r in eligible if r["pair_state"] != "complete"),
        baseline_numerator=b if d else None, candidate_numerator=c if d else None,
        baseline_estimate=b/d if d else None, candidate_estimate=c/d if d else None,
        candidate_minus_baseline=(c-b)/d if d else None,
        delta_ci95_session_bootstrap=interval, uncertainty_reason=reason)


def measure(protocol, outcomes):
    indexed = validate_outcomes(protocol, outcomes)
    pairs = []
    for row in protocol["records"]:
        if row["partition"] != "validation":
            continue
        positive = row["coverage"] == COVERAGES[0]
        pair = dict(record_id=row["record_id"], session_id=row["session_id"], coverage=row["coverage"],
                    planned_denominator=len(row["references"]) if positive else 1)
        for arm, prefix in zip(ARMS, ("baseline", "candidate")):
            result = indexed.get((row["record_id"], arm))
            known = result is not None and result["state"] == "known"
            count, extras = None, None
            if known:
                count = len(match_events(row["references"], result["events"])) if positive else len(result["events"])
                extras = len(result["events"])-count if positive else None
            pair[prefix + "_state"] = "known" if known else "unknown"
            pair[prefix + "_missing_reason"] = None if known else ("absent_outcome" if result is None else result["reason"])
            pair[prefix + "_observed_numerator"] = count
            pair[prefix + "_unmatched_positive_unknown_attribution"] = extras
        complete = pair["baseline_state"] == pair["candidate_state"] == "known"
        pair.update(pair_state="complete" if complete else "unknown",
            denominator=pair["planned_denominator"] if complete else None,
            baseline_numerator=pair["baseline_observed_numerator"] if complete else None,
            candidate_numerator=pair["candidate_observed_numerator"] if complete else None)
        pair["candidate_minus_baseline"] = ((pair["candidate_numerator"]-pair["baseline_numerator"])
                                             /pair["denominator"] if complete else None)
        pairs.append(pair)
    return pairs, [aggregate(pairs, c) for c in COVERAGES]


def evaluate(protocol, outcomes):
    """Invalid policy stops unscored; GO only seeks approval."""
    result = dict(status=STATUS, **PROTECTIONS, human_authorization_required=True,
                  real_scientific_readiness="not_established")
    try:
        pairs, metrics = measure(protocol, outcomes)
    except ValueError as exc:
        return dict(result, policy_valid=False, outcome="stop",
                    reasons=["invalid_policy: " + str(exc)], checks=[], metrics=None, pairs=None)
    gate = DESIGN["gate"]
    checks = []

    def check(name, observed, key, minimum=True):
        requirement = gate[key]
        passed = observed is not None and (observed >= requirement if minimum else observed <= requirement)
        checks.append(dict(name=prefix + name, passed=bool(passed), observed=observed, requirement=requirement))

    for metric in metrics:
        prefix = metric["coverage"] + ":"
        positive = metric["coverage"] == COVERAGES[0]
        for name, observed, key in (
            ("complete_pairs", metric["complete_pair_fraction"], "minimum_complete_pair_fraction"),
            ("independent_session_count", metric["paired_sessions"], "minimum_sessions_per_coverage"),
            ("paired_support", metric["paired_denominator"],
             "minimum_available_references" if positive else "minimum_no_chirp_records")):
            check(name, observed, key)
        interval = metric["delta_ci95_session_bootstrap"]
        index, name, key = ((0, "recall_improvement_lower_bound", "recall_delta_ci_low_at_least") if positive
                           else (1, "negative_harm_upper_bound", "no_chirp_event_rate_delta_ci_high_at_most"))
        check(name, interval[index] if interval else None, key, minimum=positive)
    failures = [c["name"] for c in checks if not c["passed"]]
    return dict(result, policy_valid=True, outcome="stop" if failures else "go_seek_human_authorization",
        reasons=failures or ["synthetic_contract_passed_only"],
        checks=checks, metrics=metrics, pairs=pairs)


def policy_cases():
    """Fresh fictional adversarial declarations."""
    original = synthetic_protocol()
    observed = synthetic_outcomes(original, "mixed_missing")
    changes = [
        ("p3_access", "p.protections.p3_opened", True),
        ("v4_modified", "p.protections.v4_modified", True),
        ("merge_authorized", "p.protections.scientific_merge_authorized", True),
        ("benchmark_authorized", "p.protections.real_benchmark_authorized", True),
        ("automatic_promotion", "p.protections.automatic_promotion", True),
        ("real_project_input", "p.project", "forbidden"),
        ("real_provenance", "p.provenance.kind", "human"),
        ("held_out_partition", "p.records.4.partition", "P3"),
        ("baseline_drift", "p.baseline.sha256", "0"*64),
        ("candidate_drift", "p.candidate.sha256", "0"*64),
        ("posthoc_threshold", "p.preregistration.design.gate.recall_delta_ci_low_at_least", -1),
        ("posthoc_missingness", "p.preregistration.design.missingness", "zero"),
        ("implicit_negative", "p.records.1.label", "unknown"),
        ("nonexhaustive_negative", "p.records.1.exhaustive_review", False),
        ("exhaustive_partial_positive", "p.records.0.exhaustive_review", True),
        ("negative_has_reference", "p.records.1.references", original["records"][0]["references"]),
        ("session_leakage", "p.records.4.session_id", original["records"][0]["session_id"]),
        ("group_alias", "p.records.4.record_group", original["records"][0]["record_group"]),
        ("stale_roster", "p.records.4.duration_s", 11),
        ("unknown_imputed_empty", "o.results.1.events", []),
        ("fabricated_metric", "o.metrics", {"recall": 1}),
        ("unbound_outcomes", "o.protocol_sha256", "0"*64),
        ("outcome_baseline_drift", "o.baseline_sha256", "0"*64),
        ("duplicate_arm", "o.results", observed["results"] + [observed["results"][0]]),
        ("development_outcome", "o.results.0.record_id", original["records"][0]["record_id"]),
        ("nonfinite", "o.results.0.events", [event("synthetic_bad", float("inf"), 24)]),
        ("boolean_event", "o.results.0.events", [event("synthetic_bad", True, 24)]),
    ]
    for name, path, value in changes:
        p, o = copy.deepcopy(original), copy.deepcopy(observed)
        target = {"p": p, "o": o}
        keys = [int(k) if k.isdigit() else k for k in path.split(".")]
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = copy.deepcopy(value)
        yield name, p, o
    p, o = copy.deepcopy(original), copy.deepcopy(observed)
    for key in ("content_token", "content_sha256"):
        p["records"][4][key] = p["records"][0][key]
    p["preregistration"]["sha256"] = seal(p)
    yield "resealed_content_alias", p, o


def csv_table(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def build_report():
    decisions, metrics, pairs, audits = [], [], [], []
    examples = []
    for seed in SEEDS:
        protocol = synthetic_protocol(seed)
        examples.append(protocol)
        for scenario in SCENARIOS:
            outcomes = synthetic_outcomes(protocol, scenario)
            result = evaluate(protocol, outcomes)
            expected = "go_seek_human_authorization" if scenario == "gain" else "stop"
            require(result["policy_valid"] and result["outcome"] == expected, "synthetic gate regression: " + scenario)
            decisions.append(dict(seed=seed, scenario=scenario, outcome=result["outcome"],
                human_authorization_required=True, real_benchmark_authorized=False,
                protocol_sha256=protocol["preregistration"]["sha256"], outcome_sha256=digest(outcomes),
                reasons_json=canonical(result["reasons"]), checks_json=canonical(result["checks"])))
            for metric in result["metrics"]:
                interval = metric["delta_ci95_session_bootstrap"]
                metrics.append(dict(seed=seed, scenario=scenario,
                    **{k: v for k, v in metric.items() if k != "delta_ci95_session_bootstrap"},
                    delta_ci95_low=interval[0] if interval else None, delta_ci95_high=interval[1] if interval else None))
            pairs.extend(dict(seed=seed, scenario=scenario, **row) for row in result["pairs"])
    for name, protocol, outcomes in policy_cases():
        result = evaluate(protocol, outcomes)
        passed = (result["outcome"] == "stop" and result["policy_valid"] is False
                  and result["metrics"] is None and result["pairs"] is None
                  and all(result[k] is False for k in PROTECTIONS))
        require(passed, "fail-closed policy regression: " + name)
        audits.append(dict(case_id=name, expected_outcome="stop", outcome=result["outcome"],
            policy_valid=result["policy_valid"], metrics_emitted=result["metrics"] is not None,
            passed=passed, reason=result["reasons"][0]))
    tables = {"decisions.csv": csv_table(decisions), "fictional_metrics.csv": csv_table(metrics),
              "synthetic_pairs.csv": csv_table(pairs), "policy_cases.csv": csv_table(audits)}
    summary = dict(status=STATUS, synthetic_only=True, **PROTECTIONS, source_inputs_read=0,
        scientific_evaluation_run=False, human_authorization_required=True,
        outcome="stop_pending_human_authorization", real_scientific_readiness="not_established",
        meaning="Fictional scenario decisions only; no real-calibration decision or access authorization is issued.",
        preregistrations=examples, decisions=decisions, measured_fictional_metrics=metrics,
        fail_closed_policy_tests=audits,
        limits=dict(factory_seeds=list(SEEDS), bootstrap_seed=BOOTSTRAP_SEED,
            bootstrap_replicates=BOOTSTRAP_REPLICATES, max_records=MAX_RECORDS,
            max_events_per_record_arm=MAX_EVENTS, max_duration_s=MAX_DURATION_S,
            output="explicit_new_directory_existing_paths_and_redirected_ancestors_refused"),
        uncertainty="Conditional session bootstrap, not population inference or real-data evidence; missing intervals remain null.",
        csv_semantics="Blank numeric cells mean unknown/undefined, never zero. Explicit known empty outcomes have genuine zero counts.",
        csv_sha256={name: hashlib.sha256(data.encode("utf-8")).hexdigest() for name, data in tables.items()},
        limitations=LIMITATIONS.copy())
    return summary, tables


def write_report(output, summary, tables):
    """Generated writes and ancestor metadata only; not safe against concurrent attackers."""
    output = Path(output)
    require(".." not in output.parts, "parent traversal forbidden")
    output = Path(os.path.abspath(output))
    require(set(tables) == {"decisions.csv", "fictional_metrics.csv", "synthetic_pairs.csv", "policy_cases.csv"},
            "closed report filename allowlist required")
    # Reject links before inspecting their children.
    for parent in reversed(output.parents):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
                and not (getattr(info, "st_file_attributes", 0) & 0x400), "redirected/non-directory output ancestor refused")
    payloads = {"summary.json": json.dumps(summary, sort_keys=True, indent=2, allow_nan=False)+"\n", **tables}
    output.mkdir(parents=True, exist_ok=False)
    for name, data in payloads.items():
        with (output/name).open("x", encoding="utf-8", newline="") as stream:
            stream.write(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path,
                        help="new output directory (parents created); generated reports only")
    args = parser.parse_args(argv)
    summary, tables = build_report()
    write_report(args.output, summary, tables)
    print("P44E_DECISION_GATE: " + STATUS + "; stop_pending_human_authorization")


if __name__ == "__main__":
    main()
