"""P4.3o: descriptive association of fixed-seed synthetic descending FM chirps.

Run from the controller clone:
python -B -m scripts.p43o_crossing_ridge_association --project EXTERNAL_P43B --output NEW_EXTERNAL
Only frozen metadata/decisions are read. Audio and annotations are never opened.
NumPy and the standard library only; no production detector or real corpus.
"""
from __future__ import annotations

import argparse
import itertools
import json
import platform
from pathlib import Path

import numpy as np

from scripts import p43l_synthetic_decoys as core

SOURCE_ROOT = Path(__file__).resolve().parents[1]
SEEDS = (20261125, 20261126, 20261127)
METHODS = ("displacement", "constant_velocity")
GEOMETRIES = {
    "crossing_moderate": ((60.0, -0.45), (60.0, -1.05)),
    "crossing_fast": ((60.0, -0.25), (60.0, -1.65)),
    "noncrossing_divergent": ((55.0, -0.45), (69.0, -1.05)),
    "noncrossing_parallel": ((55.0, -0.65), (65.0, -0.65)),
}
B_GAINS = (0.35, 1.0, 1.8)
SUPPORTS = ("continuous", "gap_B")
SR, DURATION_MS = 384000, 40.0
ACTIVE_MS, GAP_MS = (4.0, 24.0), (12.0, 16.0)
TAPER_MS, AMPLITUDE, NOISE_SD = 1.0, 0.6, 0.02
FFT_SIZE, HOP = 1024, 128
MATCH_KHZ = 0.75
MISS_COST, EMISSION_PER_DB = 8.0, 0.25
RESIDUAL_SCALE_KHZ, MAX_RESIDUAL_KHZ = 1.0, 4.0
MAX_SPEED_KHZ_MS, MAX_GAP_MS = 2.0, 6.0
LABELS = ("A", "B", "ambiguous", "duplicate", "off_ridge", "missing")
GROUP_METRICS = ("coverage", "A_coverage", "B_coverage", "assignment_fraction",
    "identity_known_fraction", "unknown_track_frames", "adjacent_switches",
    "resolved_endpoint_switches", "gap_endpoint_switches", "reinitializations")
COLUMNS = ("case_id", "geometry", "b_gain", "support", "seed", "method",
    "config_json", "config_sha256", "signal_sha256", "A_sha256", "B_sha256",
    "noise_sha256", "stft_sha256", "observations_sha256", "assignments_sha256",
    "frames", "track_slots", "active_source_frames", "recovered_source_frames",
    "A_active_frames", "B_active_frames", "A_recovered_frames", "B_recovered_frames",
    "coactive_frames", "pair_resolved_frames", "pair_resolved_fraction",
    "coverage", "A_coverage", "B_coverage", "assignment_fraction", "identity_known_fraction",
    *(label+"_track_frames" for label in LABELS), "unknown_track_frames",
    "tracks_with_unknown_frames", "tracks_without_identity", "adjacent_switches",
    "resolved_endpoint_switches", "gap_endpoint_switches", "endpoint_comparisons",
    "reinitializations", "track_details_json", "trace_json")
compact, digest, array_digest = core._json, core._hash, core._array_hash


def configurations():
    """4 geometries x 3 B amplitudes x 2 supports x 3 paired noise seeds."""
    for geometry, gain, support, seed in itertools.product(
            GEOMETRIES, B_GAINS, SUPPORTS, SEEDS):
        yield dict(case_id=f"{geometry}_b{gain}_{support}_s{seed}", geometry=geometry,
            b_gain=gain, support=support, seed=seed)


def require_config(config):
    core.require(config.get("geometry") in GEOMETRIES
        and config.get("b_gain") in B_GAINS and config.get("support") in SUPPORTS
        and type(config.get("seed")) is int and config["seed"] in SEEDS,
        "only the predeclared fixed-seed synthetic grid is permitted")


def intervals(config, source):
    return ((ACTIVE_MS[0], GAP_MS[0]), (GAP_MS[1], ACTIVE_MS[1])) if (
        source == "B" and config["support"] == "gap_B") else (ACTIVE_MS,)


def frequency(times_ms, config, source):
    f, slope = GEOMETRIES[config["geometry"]][("A", "B").index(source)]
    return f + slope*(np.asarray(times_ms)-14.0)


def active(times_ms, config, source):
    t = np.asarray(times_ms)
    return np.logical_or.reduce([(t > start) & (t < end)
        for start, end in intervals(config, source)])


def synthesize(config):
    """Identity A/B exists by construction; phase stays continuous across silence."""
    require_config(config)
    t = np.arange(round(SR*DURATION_MS/1000), dtype=float)/SR*1000
    scene = dict(times_ms=t)
    x = t-14.0
    for source, (f, slope), gain, phase in zip(("A", "B"),
            GEOMETRIES[config["geometry"]], (1.0, config["b_gain"]), (0.0, 0.7)):
        envelope = np.zeros_like(t)
        for start, end in intervals(config, source):
            edge = np.minimum(t-start, end-t)
            envelope += (1-np.cos(np.pi*np.clip(edge/TAPER_MS, 0, 1)))/2
        scene[source] = AMPLITUDE*gain*envelope*np.sin(
            2*np.pi*(f*x+slope*x*x/2)+phase)
    scene["noise"] = np.random.Generator(np.random.PCG64(config["seed"])).normal(
        0, NOISE_SD, len(t))
    scene["signal"] = scene["A"]+scene["B"]+scene["noise"]
    return scene


def spectrogram(signal):
    """Same fixed STFT/band/interior evaluation grid as P4.3l; no truth steering."""
    return core.spectrogram(signal)


def validate_observations(times, observed):
    t = np.asarray(times, dtype=float)
    core.require(t.ndim == 1 and len(t) == len(observed) > 0
        and np.all(np.isfinite(t)) and np.all(np.diff(t) > 0), "invalid time grid")
    for frame in observed:
        core.require(len(frame) <= core.MAX_CANDIDATES and all(len(p) == 2
            and np.all(np.isfinite(p)) and p[0] > 0 for p in frame), "invalid candidates")
    return t


def link_cost(time, peak, history, brightest, method):
    """Motion residual squared + brightness cost; no generator or slope sign prior."""
    core.require(method in METHODS, "unknown nonproduction linking cost")
    if peak is None:
        return MISS_COST
    emission = EMISSION_PER_DB*(brightest-peak[1])
    if not history:
        return emission
    prediction = history[-1][1]
    if method == "constant_velocity" and len(history) >= 2:
        velocity = (history[-1][1]-history[-2][1])/(history[-1][0]-history[-2][0])
        velocity = float(np.clip(velocity, -MAX_SPEED_KHZ_MS, MAX_SPEED_KHZ_MS))
        prediction += velocity*(time-history[-1][0])
    residual = abs(peak[0]-prediction)
    return float("inf") if residual > MAX_RESIDUAL_KHZ else (
        residual/RESIDUAL_SCALE_KHZ)**2+emission


def link_ridges(times, observed, method):
    """Greedy joint two-slot assignment; no reused peaks, -1 means missing.

    Births follow brightness/order; ties use lexicographic indices. History
    expires after 6 ms. Restarted slot identity is not guaranteed.
    """
    times = validate_observations(times, observed)
    core.require(method in METHODS, "unknown nonproduction linking cost")
    histories, ever_seen, result = [[], []], [False, False], []
    for time, frame in zip(times, observed):
        expired = [bool(h and time-h[-1][0] > MAX_GAP_MS) for h in histories]
        for slot in range(2):
            if expired[slot]:
                histories[slot] = []
        brightest = max((p[1] for p in frame), default=0.0)
        costs = [[link_cost(time, None if j == -1 else frame[j], h, brightest, method)
            for j in range(-1, len(frame))] for h in histories]
        options = [(costs[0][a+1]+costs[1][b+1], a, b)
            for a, b in itertools.product(range(-1, len(frame)), repeat=2)
            if a == -1 or b == -1 or a != b]
        options.sort()
        cost, a, b = options[0]
        chosen, restarts = (a, b), []
        for slot, index in enumerate(chosen):
            restart = index >= 0 and not histories[slot] and ever_seen[slot]
            restarts.append(bool(restart))
            if index >= 0:
                histories[slot] = (histories[slot]+[(float(time), frame[index][0])])[-2:]
                ever_seen[slot] = True
        result.append(dict(indices=list(chosen), reinitialized=restarts,
            expired=expired, cost=float(cost),
            assignment_margin=float(options[1][0]-cost) if len(options) > 1 else None))
    return result


def evaluate(times, observed, linked, config):
    """Post-link generator proximity; merged/duplicate peaks stay unknown.

    Coverage counts distinct exclusive sources. Gap endpoint changes do not
    count hidden switches. Track slots have arbitrary initial identities.
    """
    require_config(config)
    times = validate_observations(times, observed)
    core.require(len(linked) == len(times), "assignment length mismatch")
    truth = {s: frequency(times, config, s) for s in ("A", "B")}
    support = {s: active(times, config, s) for s in ("A", "B")}
    counts = dict.fromkeys(LABELS, 0)
    recovered = dict.fromkeys(("A", "B"), 0)
    details = [dict(known_frames=0, unknown_frames=0, adjacent_switches=0,
        resolved_endpoint_switches=0, gap_endpoint_switches=0, endpoint_comparisons=0,
        first_identity=None, last_identity=None) for _ in range(2)]
    previous = [None, None]
    trace, joint, pair_resolved = [], 0, 0
    for i, (time, frame, assignment) in enumerate(zip(times, observed, linked)):
        indices = assignment["indices"]
        core.require(len(indices) == 2 and all(type(j) is int and -1 <= j < len(frame)
            for j in indices) and (indices[0] == -1 or indices[1] == -1
            or indices[0] != indices[1]), "invalid one-to-one assignment")
        selected = [None if j == -1 else frame[j][0] for j in indices]
        matches = [[s for s in ("A", "B") if support[s][i]
            and abs(f-truth[s][i]) <= MATCH_KHZ] if f is not None else [] for f in selected]
        labels = ["missing" if f is None else "ambiguous" if len(m) > 1
            else m[0] if m else "off_ridge" for f, m in zip(selected, matches)]
        if labels[0] == labels[1] and labels[0] in ("A", "B"):
            labels = ["duplicate", "duplicate"]
        for slot, label in enumerate(labels):
            counts[label] += 1
            d = details[slot]
            if label in ("A", "B"):
                recovered[label] += 1
                d["known_frames"] += 1
                if d["first_identity"] is None:
                    d["first_identity"] = label
                d["last_identity"] = label
                if previous[slot] is not None:
                    last_i, last_label = previous[slot]
                    d["endpoint_comparisons"] += 1
                    if label != last_label:
                        d["resolved_endpoint_switches"] += 1
                        key = "adjacent_switches" if last_i == i-1 else "gap_endpoint_switches"
                        d[key] += 1
                previous[slot] = (i, label)
            else:
                d["unknown_frames"] += 1
        coactive = bool(support["A"][i] and support["B"][i])
        resolved = set(labels) == {"A", "B"}
        joint += int(coactive)
        pair_resolved += int(coactive and resolved)
        trace.append(dict(time_ms=float(time), candidates=frame, **assignment,
            selected_khz=selected, generator_matches=matches, labels=labels,
            active_sources=[s for s in ("A", "B") if support[s][i]]))
    n = len(times)
    active_n = {s: int(support[s].sum()) for s in ("A", "B")}
    denominator = sum(active_n.values())
    known = counts["A"]+counts["B"]
    return dict(frames=n, track_slots=2*n, active_source_frames=denominator,
        recovered_source_frames=sum(recovered.values()),
        **{s+"_active_frames": active_n[s] for s in active_n},
        **{s+"_recovered_frames": recovered[s] for s in recovered},
        coactive_frames=joint, pair_resolved_frames=pair_resolved,
        pair_resolved_fraction=pair_resolved/joint if joint else None,
        coverage=known/denominator if denominator else None,
        **{s+"_coverage": recovered[s]/active_n[s] if active_n[s] else None for s in active_n},
        assignment_fraction=(2*n-counts["missing"])/(2*n), identity_known_fraction=known/(2*n),
        **{label+"_track_frames": counts[label] for label in LABELS},
        unknown_track_frames=2*n-known,
        tracks_with_unknown_frames=sum(d["unknown_frames"] > 0 for d in details),
        tracks_without_identity=sum(d["known_frames"] == 0 for d in details),
        **{key: sum(d[key] for d in details) for key in ("adjacent_switches",
            "resolved_endpoint_switches", "gap_endpoint_switches", "endpoint_comparisons")},
        reinitializations=sum(sum(a["reinitialized"]) for a in linked),
        track_details_json=compact(details), trace_json=compact(trace))


def run_suite():
    rows = []
    for config in configurations():
        scene = synthesize(config)
        times, freqs, magnitude = spectrogram(scene["signal"])
        observed = core.candidates(freqs, magnitude)
        shared = {**config, "config_json": compact(config),
            "config_sha256": digest(compact(config).encode()),
            **{key+"_sha256": array_digest(scene[key]) for key in ("signal", "A", "B", "noise")},
            "stft_sha256": array_digest(magnitude),
            "observations_sha256": digest(compact(observed).encode())}
        for method in METHODS:
            linked = link_ridges(times, observed, method)
            rows.append({**shared, "method": method,
                "assignments_sha256": digest(compact(linked).encode()),
                **evaluate(times, observed, linked, config)})
    return rows


def describe(values):
    finite = [v for v in values if v is not None]
    return dict(defined_seeds=len(finite), mean=float(np.mean(finite)) if finite else None,
        seed_min=min(finite) if finite else None, seed_max=max(finite) if finite else None,
        seed_sd=float(np.std(finite, ddof=1)) if len(finite) > 1 else None)


def descriptive_groups(rows):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in ("geometry", "b_gain", "support", "method")), []).append(row)
    return [dict(zip(("geometry", "b_gain", "support", "method"), key),
        seeds=[r["seed"] for r in subset],
        metrics={k: describe([r[k] for r in subset]) for k in GROUP_METRICS})
        for key, subset in sorted(groups.items())]


def paired_differences(rows):
    result = []
    for geometry, gain, support in itertools.product(GEOMETRIES, B_GAINS, SUPPORTS):
        subset = [r for r in rows if (r["geometry"], r["b_gain"], r["support"])
            == (geometry, gain, support)]
        by_key = {(r["seed"], r["method"]): r for r in subset}
        result.append(dict(geometry=geometry, b_gain=gain, support=support,
            direction="constant_velocity minus displacement; paired seeds",
            metrics={k: describe([by_key[seed, METHODS[1]][k]-by_key[seed, METHODS[0]][k]
                if all(by_key[seed, m][k] is not None for m in METHODS) else None
                for seed in SEEDS]) for k in GROUP_METRICS}))
    return result


def csv_text(rows):
    return core.csv_text(rows, COLUMNS)


def analyze(project):
    provenance, vetted = core.validate_sources(project)
    rows = run_suite()
    for rel, fingerprint in sorted(vetted.items()):
        core.require(core.sha256(core.checked_path(project, rel)) == fingerprint,
            "source metadata changed during synthetic analysis")
    table = csv_text(rows)
    summary = dict(schema_version=1, status="p43o_crossing_ridge_association_descriptive_only",
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "original_annotations_opened", "review_modified",
            "production_detector_imported_or_executed", "automatic_waveform_correction"), False),
        provenance=provenance, synthetic_cases=len({r["case_id"] for r in rows}),
        result_rows=len(rows), results_csv="crossing_ridge_association.csv",
        results_csv_sha256=digest(table.encode()), descriptive_groups=descriptive_groups(rows),
        paired_cost_differences=paired_differences(rows),
        method=dict(seeds=SEEDS, rng="numpy.Generator(PCG64)",
            numpy_version=np.__version__, python_version=platform.python_version(),
            geometries=GEOMETRIES, b_gain_grid=B_GAINS, supports=SUPPORTS,
            sample_rate_hz=SR, duration_ms=DURATION_MS, active_ms=ACTIVE_MS,
            B_gap_ms=GAP_MS, taper_ms=TAPER_MS, amplitude_A=AMPLITUDE,
            noise_sd=NOISE_SD, phases_rad=(0.0, 0.7), paired_noise_across_conditions=True,
            phase_cycles="f_at_14*x + slope*x*x/2; x=t_ms-14; kHz*ms=cycles",
            ground_truth="A/B generator identity, nominal frequency and positive centre-time envelope",
            fft_size=FFT_SIZE, hop_samples=HOP, window="symmetric numpy.hanning", padding=False,
            fft_bin_khz=SR/FFT_SIZE/1000, window_ms=FFT_SIZE/SR*1000,
            hop_ms=HOP/SR*1000, band_khz=core.BAND_KHZ, evaluation_ms=core.EVALUATION_MS,
            candidate_contrast_db=core.CONTRAST_DB, maximum_candidates=core.MAX_CANDIDATES,
            minimum_peak_separation_bins=core.MIN_SEPARATION_BINS,
            candidates="3-bin log-parabolic positive local maxima; brightest then lower bin",
            linkers=METHODS, track_slots=2,
            motion_cost="((observed_khz-predicted_khz)/residual_scale_khz)**2",
            displacement_prediction="last observed frequency",
            velocity_prediction="last frequency + clipped last-two-observation slope * elapsed ms",
            residual_scale_khz=RESIDUAL_SCALE_KHZ, max_residual_khz=MAX_RESIDUAL_KHZ,
            max_speed_khz_ms=MAX_SPEED_KHZ_MS, max_gap_ms=MAX_GAP_MS,
            emission_cost="0.25*(frame_max_contrast_db-candidate_contrast_db)",
            missing_assignment_cost=MISS_COST, birth_cost="emission only",
            optimization="greedy exhaustive joint per frame; no candidate reuse; no global optimum claim",
            tie_break="lexicographic indices; -1 missing; births follow candidate brightness order",
            identity_input_to_extraction_or_linking=False, generator_match_khz=MATCH_KHZ,
            unknown="missing, off_ridge, multiple generator matches, or duplicate source assignments",
            coverage="distinct exclusively matched active sources / active source-centre frames",
            assignment_denominator="two track slots times all evaluation frames",
            switches="per slot, differing exclusive A/B labels at adjacent or gap-separated endpoints",
            gap_switches="included in resolved_endpoint_switches; unobserved intervening changes unknown",
            resets="history expires >6 ms since last observation; slot may be reinitialized",
            assignment_margin="second-best minus best joint frame cost; NOT a probability",
            hash_encoding="LE float64 C arrays; sorted compact JSON; UTF-8 LF CSV",
            calibration_used_for_synthesis_or_tuning=False),
        uncertainty=dict(type="descriptive paired seed min/max/sample SD; no confidence intervals",
            seeds_per_condition=len(SEEDS), independent_trials=False,
            reason="Overlapping frames and paired noise/conditions are correlated.",
            unresolved_identity="Crossing proximity, missing peaks and resets retain unknown labels.",
            scope="Fixed-grid noise sensitivity only; not population or biological uncertainty."),
        limits=[
            "SYNTHETIC ONLY: no real-corpus, production detector, V4 accuracy or promotion claim.",
            "Generator A/B is stipulated source identity; frequency proximity does not identify real sources.",
            "Four geometries, three gains, two supports, fixed phases/noise/STFT and three seeds only.",
            "Two track slots assume known source count; filled slots can be false or ambiguous.",
            "Greedy joint linking can swap at crossings; velocity prediction can drift over gaps.",
            "No identity interpolation through unresolved frames; zero endpoint switches is not proof of continuity.",
            "Endpoint switches omit any hidden even-numbered changes; not the true total switches.",
            "Track slot identity after expiry is not guaranteed; reset counts are separate.",
            "STFT windows smear support edges; labels use centre-time positive support, including taper.",
            "FFT leakage, peak pruning, relative brightness and 0.75 kHz tolerance affect coverage/ambiguity.",
            "Coverage excludes ambiguous and duplicate matches; assignment fraction alone is not recovery.",
            "Float signals are unclipped/unquantised; high amplitude sums may exceed one.",
            "Exact numerical hashes require the same NumPy/FFT/platform environment.",
            "Existing helpers verify frozen metadata hashes/membership; acoustic hashes are declarations only.",
            "Manifest consistency is not signed authenticity; human decisions are snapshotted and rechecked.",
        ])
    return summary, table


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path,
        help="external frozen P4.3b project; default: laboratory .venv sibling export")
    parser.add_argument("--output", type=Path, required=True, help="NEW external report directory")
    args = parser.parse_args(argv)
    project, output = core.validate_locations(
        args.project if args.project is not None else core.default_project(), args.output)
    summary, table = analyze(project)
    core.validate_locations(project, output)
    output.mkdir(parents=True, exist_ok=False)
    (output/"crossing_ridge_association.csv").write_text(table, encoding="utf-8", newline="")
    (output/"summary.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print("P43O_CROSSING_RIDGE_ASSOCIATION: "+compact({k: summary[k]
        for k in ("status", "synthetic_cases", "result_rows")}), flush=True)


if __name__ == "__main__":
    main()
