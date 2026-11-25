"""P4.4b: descriptive synthetic ridge linking; NumPy + standard library only.

python -B -m scripts.p44b_isolated_ridge_candidates --output NEW_DIRECTORY

No corpus, project, detector, P3, V4 or annotations. Constructed identity truth
reaches only evaluation. This measures peak association, not detection quality.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
from pathlib import Path

import numpy as np


STATUS = "p44b_isolated_ridge_candidates_descriptive_only"
SEEDS = (4401, 4402, 4403)
NOISE_SD = (0.01, 0.08)
SCENARIOS = (
    "separated", "harmonics", "echoes", "crossing",
    "harmonic_echo_crossing", "gap_crossing", "unresolved_overlap",
)
METHODS = ("causal_nearest", "offline_velocity_beam")
# Predeclared sensitivity grid, never selected using outcomes.
PARAMETERS = (
    {"parameter_id": "tight", "gate_khz": 0.8, "ambiguity_margin": 0.15},
    {"parameter_id": "wide", "gate_khz": 1.6, "ambiguity_margin": 0.4},
)
SR = 192000
DURATION_MS = 96.0
FFT_SIZE, HOP = 768, 384
FRAME_MS = 1000 * HOP / SR
HALF_WINDOW_MS = 500 * FFT_SIZE / SR
ANALYSIS_MS = (12.0, 84.0)
BAND_KHZ = (8.0, 55.0)
MAX_CANDIDATES = 6
PEAK_SNR_DB, PEAK_RELATIVE_DB = 10.0, 28.0
MIN_PEAK_DISTANCE_KHZ = 0.65
MATCH_KHZ = 0.65
BEAM_WIDTH = 48
MAX_MEMORY_MS = 12.0
MAX_SPEED_KHZ_MS = 0.8
MISS_COST, BIRTH_COST, EMISSION_WEIGHT = 1.2, 0.6, 0.25
SOURCES = ("A", "B")
METRICS = (
    "coverage", "resolvable_coverage", "A_coverage", "B_coverage",
    "assignment_fraction", "ambiguity_abstention_fraction", "missing_fraction",
    "adjacent_identity_switches", "bridged_identity_switches",
    "ambiguous_truth_fraction", "nuisance_fraction", "off_ridge_fraction",
)
LIMITATIONS = [
    "Synthetic identities only; no recordings, human labels or V4 performance claims.",
    "Two slots are a prior, not an estimated count; anchors are the first frame's two strongest peaks.",
    "Only direct fundamentals earn coverage; harmonics/echoes are competing components, not sources.",
    "Truth uses frequency proximity, not STFT energy decomposition; window smearing remains.",
    "Merged/missing peaks limit identity; abstentions and errors both reduce coverage.",
    "Offline sees the whole scene; latency and compute differ between methods.",
    "Pruning can hide ambiguity: retained-path consensus is not a probability or confidence interval.",
    "Three paired seeds, two noise levels: ranges/SD describe sensitivity, not population confidence intervals.",
    "All fixed settings are reported; gate and margin vary together, so their effects are confounded.",
    "Low coverage can conceal switches. Bridged switches include transitions across unknown frames.",
    "Fixed STFT, peak thresholds, tolerance, component models and memory limit restrict external validity.",
]


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(compact(value).encode("utf-8")).hexdigest()


def array_digest(value):
    return hashlib.sha256(np.asarray(value, dtype="<f8").tobytes()).hexdigest()


def configurations():
    for scenario, noise_sd, seed in itertools.product(SCENARIOS, NOISE_SD, SEEDS):
        yield {"case_id": f"{scenario}_n{noise_sd}_s{seed}",
               "scenario": scenario, "noise_sd": noise_sd, "seed": seed}


def require_config(config):
    if (config.get("scenario") not in SCENARIOS
            or config.get("noise_sd") not in NOISE_SD
            or type(config.get("seed")) is not int or config["seed"] not in SEEDS):
        raise ValueError("only the predeclared synthetic grid is allowed")


def source_specs(config):
    """Frequency in kHz at 48 ms, slope in kHz/ms, phase in radians."""
    require_config(config)
    name = config["scenario"]
    if name == "unresolved_overlap":
        geometry = ((24.0, -0.06, 0.0), (24.0, -0.06, 0.0))
    elif "crossing" in name:
        geometry = ((24.0, 0.14, 0.0), (24.0, -0.14, 0.7))
    elif name == "harmonics":
        geometry = ((16.0, 0.06, 0.0), (32.0, -0.06, 0.7))
    else:
        geometry = ((19.0, -0.08, 0.0), (31.0, -0.06, 0.7))
    return [dict(source=source, f0_khz=f, slope_khz_ms=slope, phase=phase,
                 gain=gain, intervals_ms=(
                     ((8.0, 42.0), (54.0, 88.0))
                     if name == "gap_crossing" and source == "B" else ((8.0, 88.0),)))
            for source, (f, slope, phase), gain in zip(SOURCES, geometry, (0.65, 0.52))]


def component_specs(config):
    """Echoes are delayed copies with the same generating source identity."""
    components = []
    for spec in source_specs(config):
        orders = (1, 2) if "harmonic" in config["scenario"] else (1,)
        delays = (0.0, 7.0) if "echo" in config["scenario"] else (0.0,)
        for order, delay in itertools.product(orders, delays):
            components.append(dict(spec, order=order, delay_ms=delay,
                kind=("fundamental" if order == 1 and delay == 0 else
                      "harmonic" if delay == 0 else "echo"),
                component_gain=(1.0 if order == 1 else 0.55) * (1.0 if delay == 0 else 0.6)))
    return components


def component_frequency(component, times_ms):
    x = np.asarray(times_ms) - component["delay_ms"] - 48.0
    return component["order"] * (component["f0_khz"] + component["slope_khz_ms"] * x)


def envelope(times_ms, intervals_ms):
    """One millisecond cosine edges; chirp phase remains continuous over gaps."""
    times_ms = np.asarray(times_ms, dtype=float)
    result = np.zeros_like(times_ms)
    for start, end in intervals_ms:
        edge = np.clip(np.minimum(times_ms - start, end - times_ms), 0, 1)
        result += (1 - np.cos(np.pi * edge)) / 2
    return result


def synthesize(config):
    """Actual phase-integrated waveform, component waveforms, and paired noise."""
    require_config(config)
    times = np.arange(round(SR * DURATION_MS / 1000), dtype=float) * 1000 / SR
    components = component_specs(config)
    waves = []
    for c in components:
        shifted = times - c["delay_ms"]
        x = shifted - 48.0
        phase = 2 * np.pi * c["order"] * (
            c["f0_khz"] * x + c["slope_khz_ms"] * x * x / 2) + c["phase"]
        waves.append(c["gain"] * c["component_gain"]
                     * envelope(shifted, c["intervals_ms"]) * np.sin(phase))
    noise = np.random.default_rng(config["seed"]).normal(0, 1, len(times))
    signal = np.sum(waves, axis=0) + config["noise_sd"] * noise
    return dict(times_ms=times, signal=signal, components=components,
                component_waves=waves, unit_noise=noise)


def spectrogram(signal):
    """Measured Hann STFT, no truth or source configuration argument."""
    signal = np.asarray(signal, dtype=float)
    if (signal.ndim != 1 or len(signal) != round(SR * DURATION_MS / 1000)
            or not np.isfinite(signal).all()):
        raise ValueError("expected one finite synthetic waveform of the fixed duration")
    starts = np.arange(0, len(signal) - FFT_SIZE + 1, HOP)
    times = (starts + FFT_SIZE / 2) * 1000 / SR
    keep = (times >= ANALYSIS_MS[0]) & (times <= ANALYSIS_MS[1])
    starts, times = starts[keep], times[keep]
    windows = signal[starts[:, None] + np.arange(FFT_SIZE)] * np.hanning(FFT_SIZE)
    magnitude = np.abs(np.fft.rfft(windows, axis=1))
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1 / SR) / 1000
    return times, frequencies, magnitude


def extract_candidates(frequencies, magnitude):
    """Log-parabolic maxima: (kHz, relative dB), median floor and fixed top-K."""
    f, m = np.asarray(frequencies), np.asarray(magnitude)
    if (f.ndim != 1 or len(f) < 3 or m.ndim != 2 or m.shape[1] != len(f)
            or not np.isfinite(f).all() or not np.all(np.diff(f) > 0)
            or not np.isfinite(m).all() or np.any(m < 0)):
        raise ValueError("invalid frequency axis or magnitude array")
    band = (f >= BAND_KHZ[0]) & (f <= BAND_KHZ[1])
    observed = []
    for row in m:
        floor = max(float(np.median(row[band])), 1e-12)
        peak = max(float(np.max(row[band])), 1e-12)
        threshold = max(floor * 10 ** (PEAK_SNR_DB / 20),
                        peak * 10 ** (-PEAK_RELATIVE_DB / 20), 1e-10)
        indices = np.flatnonzero((row[1:-1] > row[:-2])
                                 & (row[1:-1] >= row[2:])) + 1
        indices = [i for i in indices if band[i] and row[i] >= threshold]
        indices.sort(key=lambda i: (-float(row[i]), i))
        selected = []
        for i in indices:
            y = np.log(np.maximum(row[i-1:i+2], 1e-20))
            denominator = y[0] - 2 * y[1] + y[2]
            delta = 0.0 if abs(denominator) < 1e-12 else float(
                np.clip(0.5 * (y[0] - y[2]) / denominator, -0.5, 0.5))
            frequency = float(f[i] + delta * (f[i+1] - f[i]))
            if any(abs(frequency - p[0]) < MIN_PEAK_DISTANCE_KHZ for p in selected):
                continue
            selected.append((frequency, float(20 * np.log10(row[i] / peak))))
            if len(selected) == MAX_CANDIDATES:
                break
        observed.append(sorted(selected))
    return observed


def validate_observations(times, observed):
    times = np.asarray(times, dtype=float)
    if (times.ndim != 1 or len(times) != len(observed) or len(times) == 0
            or not np.isfinite(times).all() or np.any(np.diff(times) <= 0)):
        raise ValueError("times must be nonempty, finite and strictly increasing")
    for frame in observed:
        if len(frame) > MAX_CANDIDATES:
            raise ValueError("candidate cap exceeded")
        if any(len(p) != 2 or not np.isfinite(p).all() or p[1] > 1e-9 for p in frame):
            raise ValueError("expected finite (frequency, nonpositive relative dB) pairs")
    return times


def assignments(n):
    return np.asarray([(a, b) for a in range(-1, n) for b in range(-1, n)
                       if a < 0 or b < 0 or a != b], dtype=int)


def initial_state():
    # columns: last frequency, last time, velocity, velocity known, seen
    return np.zeros((1, 2, 5), dtype=float)


def anchor(frame):
    # No identity truth: fixed slots anchored by frequency of the two strongest peaks.
    chosen = sorted(sorted(range(len(frame)), key=lambda i: (-frame[i][1], i))[:2],
                    key=lambda i: frame[i][0])
    return np.asarray(chosen + [-1] * (2 - len(chosen)), dtype=int)


def transition_cost(states, time, frame, choices, parameters, velocity):
    """Joint one-to-one costs for every retained history and current assignment."""
    total = np.zeros((len(states), len(choices)))
    for slot in range(2):
        old = states[:, slot]
        dt = time - old[:, 1]
        known = (old[:, 4] > 0) & (dt <= MAX_MEMORY_MS)
        prediction = old[:, 0].copy()
        if velocity:
            prediction += np.where(old[:, 3] > 0, old[:, 2] * dt, 0)
        for j, choice in enumerate(choices[:, slot]):
            if choice < 0:
                total[:, j] += MISS_COST
                continue
            frequency, relative_db = frame[choice]
            residual = np.abs(frequency - prediction)
            gate = parameters["gate_khz"] * np.sqrt(np.maximum(dt / FRAME_MS, 1))
            speed_ok = np.abs(frequency - old[:, 0]) <= MAX_SPEED_KHZ_MS * np.maximum(dt, 1e-9)
            cost = np.where(known, (residual / gate) ** 2, BIRTH_COST)
            cost = np.where(known & ((residual > gate) | ~speed_ok), np.inf, cost)
            total[:, j] += cost + EMISSION_WEIGHT * min(-relative_db / PEAK_RELATIVE_DB, 1)
    return total


def advance(states, time, frame, chosen):
    result = states.copy()
    for slot in range(2):
        for i, choice in enumerate(chosen[:, slot]):
            if choice < 0:
                continue
            old = states[i, slot]
            dt = time - old[1]
            known = old[4] > 0 and 0 < dt <= MAX_MEMORY_MS
            frequency = frame[choice][0]
            result[i, slot] = (frequency, time, (frequency - old[0]) / dt if known else 0,
                               float(known), 1)
    return result


def consensus(paths):
    agreed = np.all(paths == paths[0], axis=0)
    return np.where(agreed, paths[0], -1), ~agreed


def link_ridges(times, observed, method, parameters):
    """Truth-blind one-to-one linking with consensus abstention.

    Causal: nearest displacement; update accepted assignments only.
    Offline: bounded last-two-point velocity beam; near-best complete paths vote.
    """
    times = validate_observations(times, observed)
    if method not in METHODS or parameters not in PARAMETERS:
        raise ValueError("unknown method or non-predeclared parameters")
    state = initial_state()
    first = anchor(observed[0])
    state = advance(state, times[0], observed[0], first[None, :])
    path = first[None, None, :]
    ambiguous = np.zeros((len(times), 2), dtype=bool)
    scores = np.zeros(1)
    pruning_steps = 0
    for frame_index in range(1, len(times)):
        time, frame = times[frame_index], observed[frame_index]
        choices = assignments(len(frame))
        costs = transition_cost(state, time, frame, choices, parameters,
                                method == "offline_velocity_beam")
        if method == "causal_nearest":
            near = choices[costs[0] <= np.min(costs[0]) + parameters["ambiguity_margin"] + 1e-12]
            chosen, ambiguous[frame_index] = consensus(near)
            state = advance(state, time, frame, chosen[None, :])
            path = np.concatenate((path, chosen[None, None, :]), axis=1)
        else:
            totals = scores[:, None] + costs
            flat = totals.ravel()
            # Stable order makes exact ties reproducible; ties are not silently called certain.
            order = np.argsort(flat, kind="stable")
            finite = order[np.isfinite(flat[order])]
            pruning_steps += int(len(finite) > BEAM_WIDTH)
            selected = finite[:BEAM_WIDTH]
            parents, children = np.unravel_index(selected, totals.shape)
            chosen = choices[children]
            state = advance(state[parents], time, frame, chosen)
            path = np.concatenate((path[parents], chosen[:, None, :]), axis=1)
            scores = flat[selected]
    if method == "offline_velocity_beam":
        near = scores <= np.min(scores) + parameters["ambiguity_margin"] + 1e-12
        output, ambiguous = consensus(path[near])
        near_count = int(np.sum(near))
    else:
        output, near_count = path[0], None
    return dict(indices=output, ambiguous=ambiguous, pruning_steps=pruning_steps,
                retained_paths=len(path), near_best_paths=near_count)


def full_support(component, time):
    shifted = time - component["delay_ms"]
    return any(start + HALF_WINDOW_MS <= shifted <= end - HALF_WINDOW_MS
               for start, end in component["intervals_ms"])


def overlaps_window(component, time):
    shifted = time - component["delay_ms"]
    return any(start - HALF_WINDOW_MS < shifted < end + HALF_WINDOW_MS
               for start, end in component["intervals_ms"])


def evaluate(times, observed, linked, components):
    """Post-link oracle geometry scoring: direct source-frame recall.

    Exactly one component must match. Nuisances earn no recovery; duplicates count
    once. Unresolved targets remain in the total coverage denominator.
    """
    indices, ambiguous = linked["indices"], linked["ambiguous"]
    eligible = {source: 0 for source in SOURCES}
    recovered = {source: 0 for source in SOURCES}
    labels = []
    counts = dict(ambiguous_truth=0, nuisance=0, off_ridge=0, missing=0, duplicate=0)
    resolvable = resolved_recovered = 0
    for t, frame, choices, abstentions in zip(times, observed, indices, ambiguous):
        active = [c for c in components if overlaps_window(c, t)]
        targets = {c["source"]: c for c in active
                   if c["kind"] == "fundamental" and full_support(c, t)}
        for source in targets:
            eligible[source] += 1
        resolvable_sources = {source for source, c in targets.items()
            if all(other is c or abs(float(component_frequency(c, t))
                   - float(component_frequency(other, t))) > 2 * MATCH_KHZ for other in active)}
        resolvable += len(resolvable_sources)
        frame_labels, seen = [], set()
        for choice, abstained in zip(choices, abstentions):
            if choice < 0:
                label = "abstained" if abstained else "missing"
            else:
                frequency = frame[int(choice)][0]
                matches = [c for c in active
                           if abs(float(component_frequency(c, t)) - frequency) <= MATCH_KHZ]
                if len(matches) > 1:
                    label = "ambiguous_truth"
                elif not matches:
                    label = "off_ridge"
                elif matches[0]["kind"] != "fundamental":
                    label = "nuisance"
                elif matches[0]["source"] not in targets:
                    label = "off_ridge"
                else:
                    label = matches[0]["source"]
                    if label in seen:
                        label = "duplicate"
                    else:
                        seen.add(label)
                        recovered[label] += 1
                        resolved_recovered += int(label in resolvable_sources)
            if label in counts:
                counts[label] += 1
            frame_labels.append(label)
        labels.append(frame_labels)
    adjacent = bridged = adjacent_comparisons = bridged_comparisons = 0
    for slot in range(2):
        last_known = previous = None
        for frame_labels in labels:
            current = frame_labels[slot]
            known = current in SOURCES
            if known and previous in SOURCES:
                adjacent_comparisons += 1
                adjacent += int(current != previous)
            if known and last_known is not None:
                bridged_comparisons += 1
                bridged += int(current != last_known)
            if known:
                last_known = current
            previous = current
    slots = 2 * len(times)
    target_count = sum(eligible.values())
    ratio = lambda a, b: a / b if b else None
    return dict(
        frames=len(times), target_source_frames=target_count,
        recovered_source_frames=sum(recovered.values()), resolvable_source_frames=resolvable,
        recovered_resolvable_source_frames=resolved_recovered,
        coverage=ratio(sum(recovered.values()), target_count),
        resolvable_coverage=ratio(resolved_recovered, resolvable),
        A_target_frames=eligible["A"], B_target_frames=eligible["B"],
        A_recovered_frames=recovered["A"], B_recovered_frames=recovered["B"],
        A_coverage=ratio(recovered["A"], eligible["A"]), B_coverage=ratio(recovered["B"], eligible["B"]),
        assignment_fraction=float(np.sum(indices >= 0)) / slots,
        ambiguity_abstention_fraction=float(np.sum(ambiguous)) / slots,
        missing_fraction=counts["missing"] / slots,
        ambiguous_truth_fraction=counts["ambiguous_truth"] / slots,
        nuisance_fraction=counts["nuisance"] / slots, off_ridge_fraction=counts["off_ridge"] / slots,
        duplicate_frames=counts["duplicate"],
        adjacent_identity_switches=adjacent, bridged_identity_switches=bridged,
        adjacent_identity_comparisons=adjacent_comparisons,
        bridged_identity_comparisons=bridged_comparisons,
        truth_ambiguous_assignments=counts["ambiguous_truth"],
        pruning_steps=linked["pruning_steps"], retained_paths=linked["retained_paths"],
        near_best_paths=linked["near_best_paths"],
        assignments_sha256=digest(indices.tolist()), labels_sha256=digest(labels))


def descriptive(values):
    valid = [float(x) for x in values if x is not None]
    return dict(n=len(valid), mean=float(np.mean(valid)) if valid else None,
                population_sd=float(np.std(valid)) if valid else None,
                minimum=min(valid) if valid else None, maximum=max(valid) if valid else None)


def uncertainty(rows, metric):
    # Repeated noise levels with the same seed are not independent replicates.
    seed_means = [descriptive([r[metric] for r in rows if r["seed"] == seed])["mean"]
                  for seed in SEEDS]
    return dict(all_cases=descriptive([r[metric] for r in rows]),
                seed_cluster_means=descriptive(seed_means))


def aggregate(rows):
    groups, paired = [], []
    for scenario, parameters in itertools.product(SCENARIOS, PARAMETERS):
        subset = [r for r in rows if r["scenario"] == scenario
                  and r["parameter_id"] == parameters["parameter_id"]]
        for method in METHODS:
            cases = [r for r in subset if r["method"] == method]
            groups.append(dict(scenario=scenario, parameter_id=parameters["parameter_id"],
                method=method, cases=len(cases),
                metrics={metric: uncertainty(cases, metric) for metric in METRICS}))
        differences = []
        for seed, noise in itertools.product(SEEDS, NOISE_SD):
            pair = {r["method"]: r for r in subset if r["seed"] == seed and r["noise_sd"] == noise}
            delta = {metric: (None if pair[METHODS[0]][metric] is None
                or pair[METHODS[1]][metric] is None else pair[METHODS[1]][metric] - pair[METHODS[0]][metric])
                for metric in METRICS}
            differences.append(dict(delta, seed=seed))
        paired.append(dict(scenario=scenario, parameter_id=parameters["parameter_id"],
            direction="offline_velocity_beam minus causal_nearest",
            metrics={metric: uncertainty(differences, metric) for metric in METRICS}))
    return groups, paired


def run_suite():
    rows = []
    for config in configurations():
        scene = synthesize(config)
        times, frequencies, magnitude = spectrogram(scene["signal"])
        observed = extract_candidates(frequencies, magnitude)
        evidence = dict(signal_sha256=array_digest(scene["signal"]),
                        unit_noise_sha256=array_digest(scene["unit_noise"]),
                        stft_sha256=array_digest(magnitude), observations_sha256=digest(observed),
                        extracted_candidates=sum(map(len, observed)),
                        capped_frames=sum(len(frame) == MAX_CANDIDATES for frame in observed))
        for parameters, method in itertools.product(PARAMETERS, METHODS):
            linked = link_ridges(times, observed, method, parameters)
            rows.append(dict(config, **parameters, method=method, **evidence,
                             **evaluate(times, observed, linked, scene["components"])))
    return rows


def build_report(rows):
    groups, paired = aggregate(rows)
    protocol = dict(seeds=SEEDS, noise_sd=NOISE_SD, scenarios=SCENARIOS,
        parameters=PARAMETERS, methods=METHODS, sample_rate_hz=SR, duration_ms=DURATION_MS,
        fft_size=FFT_SIZE, hop_samples=HOP, analysis_ms=ANALYSIS_MS,
        band_khz=BAND_KHZ, max_candidates=MAX_CANDIDATES,
        peak_snr_db=PEAK_SNR_DB, peak_relative_db=PEAK_RELATIVE_DB,
        min_peak_distance_khz=MIN_PEAK_DISTANCE_KHZ, match_tolerance_khz=MATCH_KHZ,
        beam_width=BEAM_WIDTH, max_memory_ms=MAX_MEMORY_MS,
        max_speed_khz_ms=MAX_SPEED_KHZ_MS, miss_cost=MISS_COST,
        birth_cost=BIRTH_COST, emission_weight=EMISSION_WEIGHT,
        synthesis={name: component_specs(dict(scenario=name, noise_sd=NOISE_SD[0], seed=SEEDS[0]))
                   for name in SCENARIOS})
    return dict(status=STATUS, p3_opened=False, v4_modified=False,
        scientific_merge_authorized=False, synthetic_only=True,
        ground_truth_origin="source identity and component trajectories from synthesis only",
        protocol=protocol, protocol_sha256=digest(protocol),
        source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        runtime=dict(numpy=np.__version__), limitations=LIMITATIONS,
        uncertainty="Descriptive case ranges/SD and three seed-cluster means; no inferential CI.",
        metric_definitions=dict(
            coverage="unique recovered direct-fundamental source-frames / all fully supported direct source-frames, including unresolved ones",
            resolvable_coverage="same ratio restricted to targets separated by >2*match tolerance from every competing component; null if no targets",
            adjacent_identity_switches="A/B changes in consecutive attributed frames of a fixed slot",
            bridged_identity_switches="A/B changes between successive known identities, also across unknown frames; includes adjacent switches",
            ambiguity_abstention_fraction="track slots withheld because near-best assignments disagree / all slots",
            ambiguous_truth_fraction="accepted slots near more than one synthesized component / all slots"),
        case_count=len(list(configurations())), row_count=len(rows),
        by_scenario=groups, paired_method_differences=paired, cases=rows)


def write_report(output, report):
    """Create only a new report directory, with exclusive file creation."""
    output = Path(output)
    output.mkdir(parents=False, exist_ok=False)
    with (output / "summary.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
    rows = report["cases"]
    columns = ["status", "p3_opened", "v4_modified", "scientific_merge_authorized", *rows[0]]
    with (output / "summary.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row, **{key: report[key] for key in columns[:4]}))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="new directory for synthetic summary.json and per-case summary.csv")
    args = parser.parse_args(argv)
    report = build_report(run_suite())
    write_report(args.output, report)
    print(compact(dict(status=STATUS, synthetic_cases=report["case_count"],
                       comparison_rows=report["row_count"], output=str(args.output))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
