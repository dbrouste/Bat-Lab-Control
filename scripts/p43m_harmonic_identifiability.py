"""P4.3m: SYNTHETIC-ONLY harmonic identity experiment, descriptive only.

Run from the controller checkout (NumPy plus Python standard library):
python -B -m scripts.p43m_harmonic_identifiability --project EXTERNAL_P43B --output NEW_EXTERNAL
Without --project, use the frozen export beside the laboratory's .venv installation.

Only frozen review metadata is read. Recordings/annotations are never opened,
including for hashing. Frozen hashes establish consistency, not authenticity.
The synthetic r1 reference is a generator convention, NOT an acoustic inference.
The independent-source twins deliberately have no stipulated common fundamental.
No production detector import, tuning, promotion, P3 access or V4 modification.
"""
from __future__ import annotations

import argparse
import json
import platform
from collections import Counter
from pathlib import Path

import numpy as np

# These helpers import only NumPy/stdlib and metadata-only review helpers.
# Reuse their real membership/hash checks, rather than invent provenance counts.
from scripts import p43l_synthetic_decoys as core

SOURCE_ROOT = Path(__file__).resolve().parents[1]
SEEDS = (20261125, 20261126, 20261127)
GAINS = (0.25, 1.0, 3.0)
INDEPENDENT_GAINS = (0.0, 2.0)
SR, DURATION_MS = core.SR, core.DURATION_MS
NOISE_SD = 0.02
AMPLITUDE = 0.4
F0_KHZ = 38.0
SLOPE_KHZ_MS = -0.25
REFERENCE_MS = 14.0
MATCH_KHZ = 0.75
SCORE_TIE_DB = 1e-9
CHOOSERS = core.CHOOSERS
LABELS = ("r1", "r2", "r3", "independent", "overlap", "off_ridge", "unknown")
COLUMNS = (
    "case_id", "family", "source_model", "seed", "gains_json", "config_sha256",
    "signal_sha256", "stft_sha256", "observations_sha256", "chooser", "path_sha256",
    "frames", *(f"{key}_frames" for key in LABELS),
    *(f"{key}_fraction" for key in LABELS), "synthetic_f0_reference_defined",
    "synthetic_f0_selection_fraction", "median_r1_error_khz", "p95_r1_error_khz",
    "path_objective_db", "path_step_squared_khz2", "candidate_metrics_json",
    "ratio_metrics_json", "trace_json",
)


compact, digest, array_digest = core._json, core._hash, core._array_hash


def configurations():
    """Paired noise across the fixed 3x3x2 amplitude grid; no fitted settings."""
    for second in GAINS:
        for third in GAINS:
            for independent in INDEPENDENT_GAINS:
                for seed in SEEDS:
                    yield dict(case_id=f"grid_{second}_{third}_{independent}_s{seed}",
                        family="amplitude_grid", source_model="harmonic_family_plus_independent",
                        seed=seed, gains=[1.0, second, third, independent])
    for seed in SEEDS:
        for model in ("harmonic_family", "independent_at_ratios"):
            yield dict(case_id=f"matched_{model}_s{seed}", family="matched_observations",
                source_model=model, seed=seed, gains=[1.0, 2.0, 3.0, 0.0])
        yield dict(case_id=f"missing_r1_s{seed}", family="missing_reference_control",
            source_model="harmonic_family", seed=seed, gains=[0.0, 1.0, 1.0, 0.0])


def tracks(times):
    x = np.asarray(times, dtype=float) - REFERENCE_MS
    fundamental = F0_KHZ + SLOPE_KHZ_MS*x
    return {"r1": fundamental, "r2": 2*fundamental, "r3": 3*fundamental,
        "independent": 92.0 + SLOPE_KHZ_MS*x}


def synthesize(config):
    """Sum analytic chirps (including simultaneous 1/2/3), independent phases.

    Phase offsets fixed, rather than estimated. Independent-at-ratios uses
    separate oscillators with the SAME frequencies/phases as the family twin.
    Equality is an intentional counterexample to identifying common source
    identity, not evidence that real independent chirps behave this way.
    """
    gains = config["gains"]
    core.require(len(gains) == 4 and all(np.isfinite(g) and g >= 0 for g in gains),
        "invalid synthetic amplitudes")
    times = np.arange(round(SR*DURATION_MS/1000), dtype=float)/SR*1000
    x = times - REFERENCE_MS
    edge = np.minimum(times - core.ACTIVE_MS[0], core.ACTIVE_MS[1] - times)
    envelope = 0.5 - 0.5*np.cos(np.pi*np.clip(edge/core.TAPER_MS, 0, 1))
    signal = np.random.Generator(np.random.PCG64(config["seed"])).normal(
        0.0, NOISE_SD, len(times))
    for gain, freq, slope, phase in zip(gains,
            (F0_KHZ, 2*F0_KHZ, 3*F0_KHZ, 92.0),
            (SLOPE_KHZ_MS, 2*SLOPE_KHZ_MS, 3*SLOPE_KHZ_MS, SLOPE_KHZ_MS),
            (0.0, 0.7, 1.3, 2.1)):
        signal += AMPLITUDE*gain*envelope*np.sin(2*np.pi*(freq*x + slope*x*x/2) + phase)
    return signal


def path_objective(observed, path):
    """Same objective as blind DP; gaps restart and have no emission score."""
    core.require(len(observed) == len(path), "path length mismatch")
    score, squared_steps, previous = 0.0, 0.0, None
    for frame, selected in zip(observed, path):
        if selected is None:
            core.require(not frame, "missing choice despite candidates")
            previous = None
            continue
        matches = [value for frequency, value in frame if frequency == selected]
        core.require(len(matches) == 1, "selected frequency not a unique candidate")
        score += matches[0] - max(value for _, value in frame)
        if previous is not None:
            step = (selected - previous)**2
            squared_steps += step
            score -= core.CONTINUITY_DB_PER_KHZ2*step
        previous = selected
    return float(score), float(squared_steps)


def evaluate(times, observed, path, config):
    """Generator-only evaluation AFTER blind selection; no acoustic labels."""
    core.require(len(times) == len(observed) == len(path) and len(times) > 0,
        "invalid evaluation grid")
    truth = tracks(times)
    active = [key for key, gain in zip(tuple(truth), config["gains"]) if gain > 0]
    counts, trace, errors = Counter(dict.fromkeys(LABELS, 0)), [], []
    recovered = {key: [] for key in active}
    contrasts = {key: [] for key in active}
    ratio_errors = {2: [], 3: []}
    for i, (time, frame, selected) in enumerate(zip(times, observed, path)):
        # Truth matching is evaluation only; candidate extraction scans the band.
        matched_candidates = {}
        for key in active:
            nearby = [(frequency, db) for frequency, db in frame
                if abs(frequency - truth[key][i]) <= MATCH_KHZ]
            if len(nearby) == 1:
                matched_candidates[key] = nearby[0][0]
                recovered[key].append(float(nearby[0][0]))
                contrasts[key].append(float(nearby[0][1]))
        for order in (2, 3):
            if "r1" in matched_candidates and f"r{order}" in matched_candidates:
                ratio_errors[order].append(abs(
                    matched_candidates[f"r{order}"]/matched_candidates["r1"] - order))
        matches = [] if selected is None else [key for key in active
            if abs(selected - truth[key][i]) <= MATCH_KHZ]
        label = ("unknown" if selected is None else "overlap" if len(matches) > 1
            else matches[0] if matches else "off_ridge")
        counts[label] += 1
        if selected is not None:
            errors.append(abs(float(selected) - float(truth["r1"][i])))
        trace.append(dict(time_ms=float(time), candidates=frame, selected_khz=selected,
            generator_matches=matches, label=label))
    n = len(times)
    defined = config["source_model"] != "independent_at_ratios"
    score, steps = path_objective(observed, path)
    core.require(sum(counts.values()) == n, "evaluation denominator mismatch")
    return dict(frames=n, **{f"{key}_frames": counts[key] for key in LABELS},
        **{f"{key}_fraction": counts[key]/n for key in LABELS},
        synthetic_f0_reference_defined=defined,
        synthetic_f0_selection_fraction=counts["r1"]/n if defined else None,
        median_r1_error_khz=float(np.median(errors)) if errors else None,
        p95_r1_error_khz=float(np.percentile(errors, 95)) if errors else None,
        path_objective_db=score, path_step_squared_khz2=steps,
        candidate_metrics_json=compact({key: dict(recovered_frames=len(recovered[key]),
            recovery_fraction=len(recovered[key])/n,
            median_contrast_db=float(np.median(contrasts[key])) if contrasts[key] else None)
            for key in active}),
        ratio_metrics_json=compact({str(order): dict(paired_frames=len(values),
            median_absolute_ratio_error=float(np.median(values)) if values else None,
            max_absolute_ratio_error=max(values) if values else None)
            for order, values in ratio_errors.items()}), trace_json=compact(trace))


def run_suite():
    rows = []
    for config in configurations():
        signal = synthesize(config)
        times, frequencies, magnitude = core.spectrogram(signal)
        observed = core.candidates(frequencies, magnitude)
        shared = {key: config[key] for key in ("case_id", "family", "source_model", "seed")}
        shared.update(gains_json=compact(config["gains"]),
            config_sha256=digest(compact(config).encode()), signal_sha256=array_digest(signal),
            stft_sha256=array_digest(magnitude), observations_sha256=digest(compact(observed).encode()))
        for chooser in CHOOSERS:
            path = core.choose_ridge(observed, chooser)
            rows.append({**shared, "chooser": chooser, "path_sha256": digest(compact(path).encode()),
                **evaluate(times, observed, path, config)})
    return rows


def matched_candidate_observations(kind):
    """Exact feature-space witnesses, independent of the noisy waveform suite.

    parallel_local_ratio: equal brightness, equal step cost; 2:1 only at t=14.
    harmonic_score_tie: persistent 2:1; brightness offset balances the larger
    step cost over the whole window. Both are constructed observations, not STFT.
    """
    core.require(kind in ("parallel_local_ratio", "harmonic_score_tie"), "unknown witness")
    times = np.linspace(13.0, 15.0, 9)
    low = 40.0 - 0.25*(times-14.0)
    if kind == "parallel_local_ratio":
        high, extra = low + 40.0, 0.0
    else:
        high = 2*low
        cost_difference = core.CONTINUITY_DB_PER_KHZ2*float(
            np.sum(np.diff(high)**2) - np.sum(np.diff(low)**2))
        extra = cost_difference/len(times)
    observed = [sorted([(float(a), 30.0), (float(b), 30.0+extra)],
        key=lambda item: (-item[1], item[0])) for a, b in zip(low, high)]
    return times, observed


def ambiguity_witnesses():
    result = []
    for kind in ("parallel_local_ratio", "harmonic_score_tie"):
        times, observed = matched_candidate_observations(kind)
        paths = [[operation(frequency for frequency, _ in frame) for frame in observed]
            for operation in (min, max)]
        objectives = [path_objective(observed, path)[0] for path in paths]
        optimum = core.choose_ridge(observed, "continuity_dp")
        optimum_score = path_objective(observed, optimum)[0]
        tied = abs(objectives[0]-objectives[1]) <= SCORE_TIE_DB
        core.require(tied and all(abs(score-optimum_score) <= SCORE_TIE_DB
            for score in objectives), "constructed ambiguity failed objective check")
        result.append(dict(case_id=kind, origin="analytic_candidate_features_not_STFT",
            time_ms=times.tolist(), observations=observed,
            all_low_path=paths[0], all_high_path=paths[1], lane_objectives_db=objectives,
            dp_optimum_db=optimum_score, two_distinct_optimal_paths=tied,
            midpoint_frequency_ratio=paths[1][4]/paths[0][4],
            ratio_is_persistent=kind == "harmonic_score_tie",
            frame_peak=core.choose_ridge(observed, "frame_peak"), continuity_dp=optimum,
            interpretation="Equal objective is not a posterior probability or an acoustic identity."))
    return result


def matched_pairs(rows):
    result = []
    for seed in SEEDS:
        for chooser in CHOOSERS:
            pair = [next(row for row in rows if row["case_id"] == f"matched_{model}_s{seed}"
                and row["chooser"] == chooser)
                for model in ("harmonic_family", "independent_at_ratios")]
            fields = ("signal_sha256", "stft_sha256", "observations_sha256", "path_sha256")
            equal = all(pair[0][key] == pair[1][key] for key in fields)
            core.require(equal, "matched observation twin changed")
            result.append(dict(seed=seed, chooser=chooser, case_ids=[r["case_id"] for r in pair],
                identical_signal_observations_and_selection=equal,
                hashes={key: pair[0][key] for key in fields},
                common_fundamental_defined=[r["synthetic_f0_reference_defined"] for r in pair],
                acoustic_source_identity="undetermined_by_these_observations"))
    return result


def descriptive_groups(rows):
    groups = {}
    for row in rows:
        key = (row["family"], row["source_model"], row["gains_json"], row["chooser"])
        groups.setdefault(key, []).append(row)
    result = []
    for (family, model, gains, chooser), subset in sorted(groups.items()):
        values = [row["r1_fraction"] for row in subset]
        result.append(dict(family=family, source_model=model, gains=json.loads(gains),
            chooser=chooser, seeds=[row["seed"] for row in subset], rows=len(subset),
            frames=sum(row["frames"] for row in subset),
            generator_r1_selection_fraction_mean=float(np.mean(values)),
            seed_min=min(values), seed_max=max(values),
            seed_sd=float(np.std(values, ddof=1)) if len(values) > 1 else None,
            **{f"{key}_frames": sum(row[f"{key}_frames"] for row in subset) for key in LABELS}))
    return result


def csv_text(rows):
    return core.csv_text(rows, COLUMNS)


def analyze(project):
    provenance, vetted = core.validate_sources(project)
    rows = run_suite()
    witnesses = ambiguity_witnesses()
    pairs = matched_pairs(rows)
    for rel, fingerprint in sorted(vetted.items()):
        core.require(core.sha256(core.checked_path(project, rel)) == fingerprint,
            "source metadata changed during synthetic analysis")
    table = csv_text(rows)
    summary = dict(schema_version=1, status="p43m_harmonic_identifiability_descriptive_only",
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "original_annotations_opened", "review_modified",
            "production_detector_imported_or_executed"), False),
        provenance=provenance, synthetic_cases=len({r["case_id"] for r in rows}),
        result_rows=len(rows), results_csv="harmonic_identifiability.csv",
        results_csv_sha256=digest(table.encode()), matched_observation_pairs=pairs,
        feature_ambiguity_witnesses=witnesses, descriptive_groups=descriptive_groups(rows),
        method=dict(seeds=SEEDS, rng="numpy.Generator(PCG64)", numpy_version=np.__version__,
            python_version=platform.python_version(), sample_rate_hz=SR, duration_ms=DURATION_MS,
            active_ms=core.ACTIVE_MS, cosine_taper_ms=core.TAPER_MS,
            amplitude_scale=AMPLITUDE, noise_sd=NOISE_SD, paired_noise_across_cases=True,
            gain_grid=dict(r1=[1.0], r2=GAINS, r3=GAINS, independent=INDEPENDENT_GAINS),
            r1_frequency_khz="38 - 0.25*(t_ms-14)", r2_frequency="2*r1", r3_frequency="3*r1",
            independent_frequency_khz="92 - 0.25*(t_ms-14)", phase_offsets_rad=[0, 0.7, 1.3, 2.1],
            phase_formula="2*pi*(f_at_14*x+slope*x*x/2)+offset; x=t_ms-14 (kHz*ms=cycles)",
            fft_size=core.FFT_SIZE, hop_samples=core.HOP, window="symmetric numpy.hanning",
            fft_bin_khz=SR/core.FFT_SIZE/1000, padding=False,
            evaluation_ms=core.EVALUATION_MS, band_khz=core.BAND_KHZ,
            candidate_contrast_db=core.CONTRAST_DB, maximum_candidates=core.MAX_CANDIDATES,
            candidate_minimum_separation_bins=core.MIN_SEPARATION_BINS,
            candidate_frequency="3-bin log-parabolic interpolation; positive local maxima",
            chooser_tie_break="candidate order: descending brightness then lower bin; DP first maximum",
            candidate_extraction_or_choice_uses_generator_truth=False,
            choosers=CHOOSERS, dp_lambda_db_per_khz2=core.CONTINUITY_DB_PER_KHZ2,
            objective="sum(peak dB minus frame maximum dB) - lambda*sum(delta kHz squared)",
            gaps="restart DP at empty frames; no interpolation", score_tie_db=SCORE_TIE_DB,
            generator_match_khz=MATCH_KHZ, fraction_denominator="all evaluation frames",
            ratio_denominator="frames with uniquely recovered r1 and r2/r3 candidates",
            error_denominator="selected frames vs nominal r1, even when absent or independent",
            hash_encoding="little-endian float64 C arrays; compact sorted JSON; UTF-8 LF CSV",
            waveform_cases_exclude_feature_witnesses=True, calibration_used_for_synthesis_or_tuning=False),
        uncertainty=dict(type="descriptive seed sensitivity only; no confidence interval",
            seeds_per_condition=len(SEEDS), independent_trials=False,
            reason="Overlapping STFT frames and paired seeds/conditions are correlated.",
            scope="Seed min/max/SD describe this fixed grid, not population or biological uncertainty."),
        limits=[
            "SYNTHETIC ONLY: no real acoustic fundamental identity, V4 accuracy, recall or promotion claim.",
            "r1/r2/r3 identify generator frequency tracks; harmonic order is stipulated only in family scenes.",
            "Independent-at-ratios twins have no common source fundamental; blank f0 CSV values mean undefined.",
            "Matched twins are exact constructed equivalences; frequency ratios alone do not prove common source.",
            "Feature witnesses are analytic observations, separate from measured waveform/STFT results.",
            "An equal objective is ambiguity of this objective, not a probability or proof of biological ambiguity.",
            "Continuity penalises faster harmonic slopes more strongly; low-frequency preference is not identity evidence.",
            "Fixed linear descending chirps, phases, noise SD, duration, band, sample rate and three seeds only.",
            "No propagation, reverb, Doppler, nonlinear transduction or biological realism is modeled.",
            "Float signals are not clipped/quantised; high amplitudes may exceed one.",
            "FFT resolution/leakage, candidate pruning and 0.75 kHz matching tolerance affect results.",
            "Generator association/ratios are post-selection evaluation, never inputs to blind choice.",
            "Missing r1 control cannot establish an acoustic fundamental or uniqueness of a subharmonic hypothesis.",
            "Exact numerical hashes require matching NumPy/FFT/platform environment.",
            "Frozen metadata hashes/membership verified with existing helpers; acoustic content hashes NOT verified.",
            "Manifest consistency is not independently signed authenticity; decisions are snapshotted, not immutable.",
        ])
    return summary, table


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path,
        help="external frozen P4.3b project; default: laboratory .venv sibling data tree")
    parser.add_argument("--output", required=True, type=Path, help="NEW external report directory")
    args = parser.parse_args(argv)
    project, output = core.validate_locations(
        args.project if args.project is not None else core.default_project(), args.output)
    summary, table = analyze(project)
    core.validate_locations(project, output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "harmonic_identifiability.csv").write_text(table, encoding="utf-8", newline="")
    (output / "summary.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("P43M_HARMONIC_IDENTIFIABILITY: " + compact({key: summary[key]
        for key in ("status", "synthetic_cases", "result_rows")}), flush=True)


if __name__ == "__main__":
    main()
