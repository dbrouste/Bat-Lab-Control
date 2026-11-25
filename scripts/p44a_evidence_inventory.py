"""P4.4a source inventory and bounded synthetic witnesses; NumPy required.

Run: python -B -m scripts.p44a_evidence_inventory --output NEW_DIRECTORY
New output directory; existing parent. No input/project option.
Reads fourteen P4.3k-q sources/tests; compiles only numerical ASTs, no loaders.
"""
from __future__ import annotations

import argparse
import ast
import copy
import csv
import hashlib
import io
import itertools
import json
import math
from pathlib import Path
import platform
import re
import stat
import statistics
from collections import Counter
from types import SimpleNamespace

import numpy as np


SOURCE_ROOT = Path(__file__).resolve().parents[1]
STATUS = "p44a_evidence_inventory_descriptive_only"
SEEDS = (20261125, 20261126, 20261127)
STEMS = (
    "p43k_ridge_orientation", "p43l_synthetic_decoys",
    "p43m_harmonic_identifiability", "p43n_echo_separation",
    "p43o_crossing_ridge_association", "p43p_synthetic_robustness",
    "p43q_benchmark_protocol",
)
SOURCE_PATHS = tuple(p for stem in STEMS for p in (
    f"scripts/{stem}.py", f"tests/test_{stem}.py"))

# Qualitative source coding; unindexed cells are unknown.
AXES = {
    "geometry": ("Local geometry measures agreement.", "Equal brightness can conceal opposite derivatives."),
    "brightness": ("Contrast measures support.", "Bright interference/noise can mislead."),
    "continuity": ("Motion cost defines a path preference.", "Smoothness/optimality does not identify sources."),
    "harmonic_identity": ("Ratios need a source model.", "Equal observations can have different source meanings."),
    "echo_identity": ("Delayed copies model echoes.", "Shared support/zero-delay equivalence cannot identify reflections."),
    "crossing_identity": ("Linking needs distinct ridges.", "Merging/gaps/resets can change or conceal identity."),
    "missingness": ("Unknowns need explicit denominators.", "Missing evidence is neither negative nor numeric zero."),
    "resolution": ("STFT/search limit observability.", "Leakage, bins and pruning merge/remove evidence."),
    "fixed_design": ("Seeds/design bound comparisons.", "Paired noise/overlapping frames are not independent trials."),
    "label_coverage": ("Partial positives differ from exhaustive negatives.", "Unmatched detections remain unknown."),
    "group_leakage": ("Whole WAV groups stay in one partition.", "Splitting groups leaks correlated information."),
    "provenance": ("Schema/hash consistency is limited evidence.", "Validity does not authenticate source/labels/exhaustiveness."),
}

EVIDENCE = {key: {axis: (function, "test_" + test)
    for axis, function, test in map(str.split, rows.splitlines())}
    for key, rows in {
    "k": """geometry ridge_observation opposite_slope_at_identical_brightness_is_rejected
harmonic_identity ridge_observation harmonic_is_supported_without_fundamental_adjudication
echo_identity ridge_observation delayed_echo_has_supported_orientation_too
missingness _describe missing_fractions_null
resolution ridge_observation competing_ridges_are_unknown""",
    "l": """brightness choose_ridge clean_chirp_and_harmonic
continuity choose_ridge dp_bruteforce_and_gaps
harmonic_identity components clean_chirp_and_harmonic
echo_identity components echo_crossings_and_tone
crossing_identity components echo_crossings_and_tone
missingness evaluate unknown_off_ridge_and_ambiguity
resolution candidates reproducibility_and_trace
fixed_design configurations fixed_sweeps_and_paired_seeds""",
    "m": """harmonic_identity synthesize identical_observations_different_generator_meanings
continuity path_objective exact_ambiguity_and_exhaustive_objective
missingness evaluate unknown_off_ridge_overlap_and_gap_denominators
resolution run_suite measured_harmonics_and_independent_competitor
fixed_design configurations factories_and_fixed_design""",
    "n": """echo_identity zero_delay_witnesses zero_delay_observational_equivalence_is_measured
missingness evaluate assignment_ambiguity_missing_and_off_ridge
resolution spectrogram full_record_stft_and_blind_extraction
fixed_design configurations factorial_predeclared_grid_and_controls""",
    "o": """brightness link_cost blind_joint_cost_matches_exhaustive_reference_with_memory
continuity link_cost constructed_crossing_exposes_switches_across_ambiguity
crossing_identity link_ridges constructed_crossing_exposes_switches_across_ambiguity
missingness evaluate unknown_duplicate_off_ridge_denominators_and_invalid_input
resolution spectrogram actual_stft_and_extraction_have_no_truth_access
fixed_design configurations predeclared_grid_descending_geometry_and_paired_noise""",
    "p": """brightness local_support hand_calculated_local_support_ties_and_unknowns
missingness local_support silence_all_windows_is_unknown_never_negative
resolution spectrogram independent_stft_direct_single_frame_and_shared_centers
fixed_design configurations predeclared_one_factor_grid_and_common_times""",
    "q": """label_coverage validate_manifest partial_coverage_never_implies_negative_labels_or_precision
group_leakage validate_manifest all_predeclared_unsafe_protocols_are_refused
missingness validate_manifest partial_coverage_never_implies_negative_labels_or_precision
fixed_design synthetic_cases fixture_is_deterministic_fresh_and_balanced
provenance validate_manifest closed_schema_and_strict_counts_booleans""",
}.items()}

KERNELS = {key: tuple(rows.splitlines()) for key, rows in {
    "k": """ANGLE_SLOPE_SCALE_KHZ_MS ANGLE_ERROR_DEG SYNTHETIC_SEED
_angle _median _describe""",
    "l": """SR DURATION_MS FFT_SIZE HOP BAND_KHZ EVALUATION_MS ACTIVE_MS TAPER_MS TARGET_AMPLITUDE NOISE_SD CONTRAST_DB MAX_CANDIDATES MIN_SEPARATION_BINS CONTINUITY_DB_PER_KHZ2 CHOOSERS
_json _hash _array_hash base_parameters components synthesize spectrogram candidates choose_ridge target_frequency""",
    "m": """SR DURATION_MS NOISE_SD AMPLITUDE F0_KHZ SLOPE_KHZ_MS REFERENCE_MS SCORE_TIE_DB CHOOSERS
synthesize path_objective matched_candidate_observations ambiguity_witnesses""",
    "n": """SR DURATION_MS ACTIVE_MS TAPER_MS AMPLITUDE ECHO_GAIN NOISE_SD F_AT_14_KHZ SLOPE_KHZ_MS DELAYS_MS DECAYS_MS SEEDS
require_config chirp synthesize""",
    "o": """METHODS GEOMETRIES B_GAINS SUPPORTS SEEDS ACTIVE_MS GAP_MS MATCH_KHZ MISS_COST EMISSION_PER_DB RESIDUAL_SCALE_KHZ MAX_RESIDUAL_KHZ MAX_SPEED_KHZ_MS MAX_GAP_MS LABELS
require_config intervals frequency active validate_observations link_cost link_ridges evaluate""",
    "p": """SR DURATION_MS HOP ACTIVE_MS EVALUATION_MS BAND_KHZ MAX_WINDOW SEEDS TAPER_MS F_AT_14_KHZ SEARCH_KHZ FLANK_KHZ BASE SWEEPS
require_config frequency synthesize spectrogram local_support measure""",
    "q": """VERSION METRICS PROTECTIONS FIELDS ID
require synthetic_manifest validate_manifest synthetic_cases""",
}.items()}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _read_source(relative):
    require(relative in SOURCE_PATHS, "source outside the fourteen-file allowlist")
    target = SOURCE_ROOT / relative
    for path in (target.parent, target):
        info = path.lstat()
        require(not path.is_symlink() and not (
            getattr(info, "st_file_attributes", 0) & 0x400), "redirected source: " + relative)
    require(target.resolve(strict=True) == target, "source escaped checkout")
    require(stat.S_ISREG(target.stat().st_mode), "source is not a regular file")
    return target.read_bytes()


def _reference(relative, node):
    return f"{relative}:{node.lineno}"


def _symbols(tree):
    return {n.name: n for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _literal_constants(tree):
    result = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id.isupper():
                result[target.id] = value
            elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (tuple, list)):
                for name, item in zip(target.elts, value):
                    if isinstance(name, ast.Name) and name.id.isupper():
                        result[name.id] = item
    return {k: sorted(v) if isinstance(v, set) else v for k, v in sorted(result.items())}


def _limits(tree, relative):
    found = []
    for node in ast.walk(tree):
        values = []
        if isinstance(node, ast.keyword) and node.arg in ("limits", "limitations"):
            values.append(node.value)
        if isinstance(node, ast.Dict):
            values.extend(value for key, value in zip(node.keys, node.values)
                if isinstance(key, ast.Constant) and key.value in ("limits", "limitations"))
        for value in values:
            require(isinstance(value, (ast.List, ast.Tuple)), "source limits must be literal sequences")
            for item in value.elts:
                require(isinstance(item, ast.Constant) and isinstance(item.value, str),
                    "nonliteral source limitation")
                found.append(dict(text=item.value, reference=_reference(relative, item)))
    require(found, "required source limitations absent: " + relative)
    return sorted(found, key=lambda x: int(x["reference"].rsplit(":", 1)[1]))


def collect_sources():
    snapshots, trees = {}, {}
    for relative in SOURCE_PATHS:
        try:
            raw = _read_source(relative)
            tree = ast.parse(raw.decode("utf-8-sig"), filename=relative)
        except (OSError, UnicodeError, SyntaxError) as exc:
            raise ValueError("required source unavailable/invalid: " + relative) from exc
        snapshots[relative], trees[relative] = raw, tree
    inventory = []
    for stem in STEMS:
        key = stem[3]
        source, tests = f"scripts/{stem}.py", f"tests/test_{stem}.py"
        functions, test_symbols = _symbols(trees[source]), _symbols(trees[tests])
        for function, test in EVIDENCE[key].values():
            require(function in functions and test in test_symbols,
                "required evidence anchor absent: " + stem + ":" + function + "/" + test)
        for function in KERNELS[key][1].split():
            require(function in functions, "required numerical function absent: " + function)
        inventory.append(dict(module="scripts." + stem, key=key,
            source=source, source_sha256=digest(snapshots[source]), source_bytes=len(snapshots[source]),
            test_module="tests.test_" + stem, tests=tests,
            tests_sha256=digest(snapshots[tests]), tests_bytes=len(snapshots[tests]),
            test_count=sum(name.startswith("test_") for name in test_symbols),
            tests_executed=False,
            function_references={name: _reference(source, node) for name, node in sorted(functions.items())},
            test_references={name: _reference(tests, node) for name, node in sorted(test_symbols.items())
                if name.startswith("test_")},
            literal_constants=_literal_constants(trees[source]),
            source_limitations=_limits(trees[source], source),
            compiled_functions=KERNELS[key][1].split(),
            entry_point_executed=False, real_world_effectiveness="unknown"))
    return inventory, trees, snapshots


def comparison_matrix(inventory):
    rows = []
    for module in inventory:
        indexed = EVIDENCE[module["key"]]
        for axis, (assumption, mechanism) in AXES.items():
            anchors = indexed.get(axis)
            rows.append(dict(module=module["module"], axis=axis,
                state="source_test_indexed" if anchors else "not_indexed_unknown",
                assumption=assumption, failure_mechanism=mechanism,
                source_reference=module["function_references"][anchors[0]] if anchors else module["source"],
                test_reference=module["test_references"][anchors[1]] if anchors else module["tests"],
                interpretation="declared qualitative source coding; not measured effectiveness",
                real_world_effectiveness="unknown"))
    return rows


def pairwise_comparison(matrix):
    modules = sorted({row["module"] for row in matrix})
    indexed = {module: {r["axis"] for r in matrix if r["module"] == module
        and r["state"] == "source_test_indexed"} for module in modules}
    result = []
    for left, right in itertools.combinations(modules, 2):
        a, b = indexed[left], indexed[right]
        result.append(dict(left=left, right=right, shared_axes=sorted(a & b),
            left_only_axes=sorted(a-b), right_only_axes=sorted(b-a),
            intersection_count=len(a & b), union_count=len(a | b),
            indexed_axis_jaccard=len(a & b)/len(a | b) if a | b else None))
    return result


def _constant_value(node, resolve, core):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        values = [_constant_value(n, resolve, core) for n in node.elts]
        return tuple(values) if isinstance(node, ast.Tuple) else set(values) if isinstance(node, ast.Set) else values
    if isinstance(node, ast.Dict):
        return {_constant_value(k, resolve, core): _constant_value(v, resolve, core)
            for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _constant_value(node.operand, resolve, core)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.Name):
        return resolve(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "core":
        require(core is not None and node.attr in vars(core), "unknown core constant")
        return getattr(core, node.attr)
    if isinstance(node, ast.Subscript):
        return _constant_value(node.value, resolve, core)[_constant_value(node.slice, resolve, core)]
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "dict" and not node.args:
            require(all(k.arg is not None for k in node.keywords), "constant dictionary expansion forbidden")
            return {k.arg: _constant_value(k.value, resolve, core) for k in node.keywords}
        if isinstance(node.func, ast.Name) and node.func.id == "max" and len(node.args) == 1 and not node.keywords:
            return max(_constant_value(node.args[0], resolve, core))
        if (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re" and node.func.attr == "compile"
                and len(node.args) == 1 and not node.keywords):
            return re.compile(_constant_value(node.args[0], resolve, core))
    raise ValueError("constant expression outside closed grammar: " + ast.dump(node))


def _numerical_namespace(tree, key, core=None):
    """Allowlisted numerical ASTs; not a security sandbox."""
    namespace = dict(np=np, math=math, statistics=statistics, Counter=Counter,
        hashlib=hashlib, json=json, itertools=itertools, copy=copy, re=re,
        require=require, core=core)
    expressions = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    expressions[target.id] = node.value
                elif isinstance(target, (ast.Tuple, ast.List)):
                    for i, name in enumerate(target.elts):
                        if isinstance(name, ast.Name):
                            expressions[name.id] = ast.Subscript(value=node.value, slice=ast.Constant(i))
    resolving = set()

    def resolve(name):
        if name in namespace:
            return namespace[name]
        require(name in expressions and name not in resolving, "missing/cyclic source constant: " + name)
        resolving.add(name)
        namespace[name] = _constant_value(expressions[name], resolve, core)
        resolving.remove(name)
        return namespace[name]

    for name in KERNELS[key][0].split():
        resolve(name)
    functions = _symbols(tree)
    selected = [functions[name] for name in KERNELS[key][1].split()]
    forbidden = set(("open exec eval compile __import__ getattr setattr globals locals vars "
        "Path os sys socket subprocess load save loadtxt savetxt fromfile tofile read_bytes "
        "read_text write_bytes write_text analyze validate_sources checked_path default_project "
        "validate_locations").split())
    for function in selected:
        require(not function.decorator_list and not function.returns
            and not function.args.defaults and not function.args.kw_defaults,
            "function definition with executable defaults/annotations refused")
        for node in ast.walk(function):
            require(not isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)),
                "non-numerical statement in selected function")
            name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
            require(name not in forbidden and not name.startswith("__"),
                "non-numerical name in selected function: " + name)
            if isinstance(node, ast.arg):
                require(node.annotation is None, "function annotation refused")
    filename = next(f"scripts/{stem}.py" for stem in STEMS if stem[3] == key)
    exec(compile(ast.Module(body=selected, type_ignores=[]), filename, "exec"), namespace)
    if core is not None:
        namespace.update(compact=core._json, digest=core._hash, array_digest=core._array_hash)
    return SimpleNamespace(**namespace)


def numerical_kernels(trees):
    core = _numerical_namespace(trees[f"scripts/{STEMS[1]}.py"], "l")
    return {stem[3]: core if stem[3] == "l" else _numerical_namespace(
        trees[f"scripts/{stem}.py"], stem[3], core) for stem in STEMS}


def synthetic_cases(kernels):
    """Fresh waveform/feature fixtures; bounded subset."""
    core = kernels["l"]
    for seed in SEEDS:
        for tone in (0.0, 3.0):
            params = core.base_parameters()
            params["tone_gain"] = tone
            yield dict(module="l", case_id=f"tone_{tone}_s{seed}",
                origin="synthetic_waveform_STFT", seed=seed, parameters=params)
        for model in ("harmonic_family", "independent_at_ratios"):
            yield dict(module="m", case_id=f"twin_{model}_s{seed}",
                origin="synthetic_waveform_STFT", seed=seed,
                source_model=model, gains=[1.0, 2.0, 3.0, 0.0])
    for kind in ("parallel_local_ratio", "harmonic_score_tie"):
        yield dict(module="m", case_id=kind, origin="analytic_candidate_features_not_STFT")
    yield dict(module="k", case_id="equal_centre_opposite_tangents",
        origin="analytic_geometry_not_STFT", slopes_khz_ms=[-0.8, 0.8])
    yield dict(module="k", case_id="all_unknown", origin="analytic_missing_features")
    for decay in kernels["n"].DECAYS_MS:
        yield dict(module="n", case_id=f"zero_delay_decay_{decay}",
            origin="synthetic_waveform", delay_ms=0.0, decay_ms=decay,
            echo_gain=kernels["n"].ECHO_GAIN, seed=SEEDS[0])
    yield dict(module="o", case_id="crossing_fast", origin="analytic_candidate_features_not_STFT",
        geometry="crossing_fast", b_gain=1.0, support="continuous", seed=SEEDS[0])
    for window in kernels["p"].SWEEPS["window_samples"]:
        for amplitude in (0.0, 0.6):
            params = {**kernels["p"].BASE, "window_samples": window,
                "noise_power": 0.0, "amplitude": amplitude}
            yield dict(module="p", case_id=f"window_{window}_amplitude_{amplitude}",
                origin="synthetic_waveform_STFT", seed=SEEDS[0], parameters=params)
    for name, expected, manifest in kernels["q"].synthetic_cases():
        yield dict(module="q", case_id=name, origin="fictional_protocol_object",
            expected_accept=expected, manifest=manifest)


def _fingerprints(core, signal, magnitude, candidates):
    return dict(signal_sha256=core._array_hash(signal), stft_sha256=core._array_hash(magnitude),
        candidates_sha256=digest(canonical(candidates).encode()))


def run_probes(kernels):
    rows, twin_cache = [], {}
    core = kernels["l"]
    witnesses = {w["case_id"]: w for w in kernels["m"].ambiguity_witnesses()}
    for case in synthetic_cases(kernels):
        key, name = case["module"], case["case_id"]
        kernel = kernels[key]
        result, method = {}, None
        if key == "k":
            if "slopes_khz_ms" in case:
                angles = [kernel._angle(s) for s in case["slopes_khz_ms"]]
                error = abs(angles[0]-angles[1])
                result = dict(angles_deg=angles, angle_error_deg=error,
                    fixed_angle_limit_deg=kernel.ANGLE_ERROR_DEG,
                    exceeds_fixed_angle_limit=error > kernel.ANGLE_ERROR_DEG)
            else:
                result = kernel._describe([None, None, None], ["low_contrast"]*3)
        elif key == "l":
            signal = kernel.synthesize(case)
            times, frequencies, magnitude = kernel.spectrogram(signal)
            candidates = kernel.candidates(frequencies, magnitude)
            for chooser in core.CHOOSERS:
                path = core.choose_ridge(candidates, chooser)
                offsets = [abs(f-float(core.target_frequency(t))) for t, f in zip(times, path) if f is not None]
                value = dict(frames=len(times), selected_frames=len(offsets),
                    unknown_frames=len(times)-len(offsets),
                    median_distance_to_generator_khz=float(np.median(offsets)) if offsets else None,
                    **_fingerprints(core, signal, magnitude, candidates), path=path)
                rows.append(_probe_row(case, value, chooser))
            continue
        elif key == "m":
            if "source_model" in case:
                signal = kernel.synthesize(case)
                _, frequency, magnitude = core.spectrogram(signal)
                observed = core.candidates(frequency, magnitude)
                fingerprints = _fingerprints(core, signal, magnitude, observed)
                twin_cache[(case["seed"], case["source_model"])] = fingerprints
                result = dict(**fingerprints, common_fundamental_stipulated=case["source_model"] == "harmonic_family")
                if case["source_model"] == "independent_at_ratios":
                    result["identical_to_family_twin"] = fingerprints == twin_cache[(case["seed"], "harmonic_family")]
            else:
                result = witnesses[name]
        elif key == "n":
            scene = kernel.synthesize(case)
            modulation = 1 + kernel.ECHO_GAIN*np.exp(-np.maximum(
                scene["times_ms"]-kernel.ACTIVE_MS[0], 0)/case["decay_ms"])
            single = scene["original"]*modulation + scene["noise"]
            result = dict(relative_l2_residual=float(np.linalg.norm(scene["signal"]-single)
                / np.linalg.norm(scene["signal"])), equivalence_tolerance=1e-14,
                signal_sha256=core._array_hash(scene["signal"]),
                single_envelope_sha256=core._array_hash(single))
        elif key == "o":
            times = np.arange(10., 19.)
            a, b = [kernel.frequency(times, case, source) for source in ("A", "B")]
            observed = [[(float(fa), 40.), (float(fb), 40.)] if fa != fb else [(float(fa), 40.)]
                for fa, fb in zip(a, b)]
            for method in kernel.METHODS:
                linked = kernel.link_ridges(times, observed, method)
                rows.append(_probe_row(case, kernel.evaluate(times, observed, linked, case), method))
            continue
        elif key == "p":
            window, amplitude = case["parameters"]["window_samples"], case["parameters"]["amplitude"]
            if amplitude == 0:
                signal = np.zeros(round(kernel.SR*kernel.DURATION_MS/1000))
            else:
                # Use the original grid's call component, discarding noise.
                config = dict(sweep="window_samples", value=window, seed=SEEDS[0],
                    parameters={**kernel.BASE, "window_samples": window})
                signal = kernel.synthesize(config)["call"]
            times, frequencies, power = kernel.spectrogram(signal, window)
            candidate = kernel.frequency(times, case["parameters"]["slope_khz_ms"])
            trace = kernel.local_support(times, frequencies, power, candidate)
            result = dict(**kernel.measure(trace), fft_bin_khz=kernel.SR/window/1000,
                window_ms=window/kernel.SR*1000, signal_sha256=core._array_hash(signal), trace=trace)
        elif key == "q":
            try:
                totals = kernel.validate_manifest(case["manifest"])
                accepted, reason = True, "valid fictional proposal"
            except ValueError as exc:
                totals, accepted, reason = {}, False, str(exc)
            result = dict(accepted=accepted, expected_accept=case["expected_accept"],
                reason=reason, fictional_inventory=totals,
                matches_predeclared_expectation=accepted is case["expected_accept"])
        rows.append(_probe_row(case, result, method))
    return rows


def _probe_row(case, measurement, method=None):
    require(measurement, "empty measurement is not evidence")
    return dict(module="scripts." + next(s for s in STEMS if s[3] == case["module"]),
        case_id=case["case_id"], origin=case["origin"], method=method,
        seed=case.get("seed"), config_sha256=digest(canonical(case).encode()),
        measurement=measurement, real_world_effectiveness="unknown")


def seed_sensitivity(probes):
    groups = []
    for tone, method in itertools.product((0.0, 3.0), ("frame_peak", "continuity_dp")):
        subset = [p for p in probes if p["case_id"].startswith(f"tone_{tone}_") and p["method"] == method]
        values = [p["measurement"]["median_distance_to_generator_khz"] for p in subset]
        observed = [v for v in values if v is not None]
        groups.append(dict(tone_gain=tone, method=method, seeds=[p["seed"] for p in subset],
            conditions=len(subset), available=len(observed), unknown=len(values)-len(observed),
            mean_distance_khz=statistics.mean(observed) if observed else None,
            min_distance_khz=min(observed) if observed else None,
            max_distance_khz=max(observed) if observed else None,
            sample_sd_khz=statistics.stdev(observed) if len(observed) > 1 else None))
    return groups


def csv_text(rows):
    require(bool(rows), "empty report table")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows({k: canonical(v) if isinstance(v, (dict, list)) else v
        for k, v in row.items()} for row in rows)
    return stream.getvalue()


def analyze():
    inventory, trees, snapshots = collect_sources()
    matrix = comparison_matrix(inventory)
    probes = run_probes(numerical_kernels(trees))
    tables = {"comparison_matrix.csv": csv_text(matrix), "synthetic_measurements.csv": csv_text(probes)}
    for relative, raw in snapshots.items():
        require(_read_source(relative) == raw, "source changed during inventory: " + relative)
    summary = dict(schema_version=1, status=STATUS, synthetic_only=True,
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "human_labels_opened", "external_project_opened",
            "external_dataset_opened", "production_detector_imported_or_executed",
            "scientific_evaluation_run"), False),
        real_world_effectiveness="unknown", detector_performance_claimed=False,
        modules=inventory, comparison_matrix=matrix, pairwise_comparison=pairwise_comparison(matrix),
        synthetic_measurements=probes, seed_sensitivity=seed_sensitivity(probes),
        counts=dict(modules=len(inventory), source_files=len(snapshots),
            indexed_cells=sum(r["state"] == "source_test_indexed" for r in matrix),
            comparison_cells=len(matrix), synthetic_measurement_rows=len(probes)),
        csv_files={name: dict(sha256=digest(table.encode("utf-8"))) for name, table in tables.items()},
        method=dict(seeds=SEEDS, rng="numpy.Generator(PCG64)",
            python_version=platform.python_version(), numpy_version=np.__version__,
            source_read_allowlist=SOURCE_PATHS,
            historical_imports_executed=False, historical_tests_executed=False,
            numerical_execution="Allowlisted function ASTs; closed constant grammar; NumPy/stdlib only.",
            matrix_coding="Qualitative axes require source AND test anchors.",
            not_indexed_meaning="Unknown; never proof of absent risk.",
            pairwise_formula="count(intersection of indexed axes) / count(union of indexed axes)",
            pairwise_meaning="Source coding similarity only; no ranking.",
            probe_design="Bounded subset of P4.3k-q designs.",
            kernel_function_allowlists={key: value[1].split() for key, value in KERNELS.items()}),
        uncertainty=dict(independent_trials=False, confidence_interval=None,
            type="Descriptive finite-seed sensitivity only; no population inference.",
            reason="Paired seeds/conditions and overlapping STFT frames are correlated.",
            coding="Source interpretation, not validated capabilities.",
            missingness="Unknowns counted separately; conditional summaries may be biased.",
            real_world_effectiveness="unknown"),
        limitations=[
            "No real audio/labels, frozen project or external dataset opened.",
            "Historical cohort/results text is inventoried, never verified.",
            "Source hashes identify code, not data authenticity/scientific validity.",
            "Historical tests/entry points are inventoried, never executed.",
            "k: angle/null probes only; no STFT ridge/curvature pipeline.",
            "l: six chirp/tone waveforms; no stress-family interactions.",
            "m: constructed twins/ties, not prevalence estimates.",
            "n: zero-delay equivalence only; no separation grid/inversion.",
            "o: one feature-space crossing; no waveform extraction/real identities.",
            "p: noiseless chirp/silence, four windows, stipulated candidates.",
            "q: fictional protocol validity cannot authenticate/authorize real benchmarks.",
            "Fixed phases/linear chirps/384 kHz/40 ms/white noise; no biological/room realism.",
            "No clipping/quantisation; leakage/bins/search/pruning/ties constrain results.",
            "Exact hashes need matching Python/NumPy/FFT; no timestamps/absolute paths emitted.",
            "No detector performance, threshold tuning or scientific promotion claim.",
        ])
    canonical(summary)
    return summary, tables


def _output_path(path):
    absolute = Path(path).absolute()
    require(".." not in absolute.parts, "output traversal refused")
    parts = absolute.relative_to(SOURCE_ROOT).parts if absolute.is_relative_to(SOURCE_ROOT) else (absolute.name,)
    require(absolute != SOURCE_ROOT and not absolute.name.startswith(".")
        and not any(p.casefold() in ("scripts", "tests", "p3", "v4")
            or p.startswith(".") for p in parts)
        and not any(p.casefold() in ("p3", "v4") for p in absolute.parts), "reserved output directory")
    # Inspect ancestors before descendants; never resolve through links/junctions.
    for part in (*reversed(absolute.parents), absolute):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if part == absolute:
                return absolute
            raise
        require(not stat.S_ISLNK(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & 0x400), "redirected output path refused")
    raise FileExistsError(absolute)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True, help="new report directory (parent must exist)")
    args = parser.parse_args(argv)
    output = _output_path(args.output)
    summary, tables = analyze()
    output.mkdir(exist_ok=False)
    for filename, content in {**tables, "summary.json": json.dumps(
            summary, sort_keys=True, indent=2, allow_nan=False) + "\n"}.items():
        with (output / filename).open("x", encoding="utf-8", newline="") as stream:
            stream.write(content)
    print(STATUS + ": " + canonical(summary["counts"]))


if __name__ == "__main__":
    main()
