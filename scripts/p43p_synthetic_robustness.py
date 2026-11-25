"""P4.3p: synthetic-only sensitivity of an illustrative local ridge diagnostic.

Run from the clone (NumPy + standard library; no installation needed):
python -B -m scripts.p43p_synthetic_robustness --project EXTERNAL_P43B --output NEW_EXTERNAL
Without --project, use the frozen export beside the laboratory's .venv.

Only frozen review metadata/decisions are read, via existing provenance helpers.
Real audio/annotation contents and production detectors are never opened/imported.
The candidate is a stipulated synthetic FM trajectory, NOT a detected call.
All sweeps, seeds, and descriptive disagreement rules are declared below.
"""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

import numpy as np

# Synthetic utilities and metadata validation only; no production V4 dependency.
from scripts import p43l_synthetic_decoys as core

SOURCE_ROOT = Path(__file__).resolve().parents[1]
STATUS = "p43p_synthetic_robustness_descriptive_only"
SEEDS = (20261125, 20261126, 20261127, 20261128, 20261129)
SR, DURATION_MS, HOP = 384000, 40.0, 128
ACTIVE_MS, EVALUATION_MS, BAND_KHZ = (4.0, 24.0), (5.5, 22.5), (20.0, 150.0)
TAPER_MS, F_AT_14_KHZ = 1.0, 60.0
SEARCH_KHZ, FLANK_KHZ = 1.5, (3.0, 8.0)
BASE = dict(window_samples=1024, noise_power=0.0004, slope_khz_ms=-0.8,
    amplitude=0.6, candidate_offset_khz=0.0)
SWEEPS = {
    "window_samples": (256, 512, 1024, 2048),
    "noise_power": (0.0, 0.0004, 0.01, 0.16, 1.0),
    "slope_khz_ms": (-2.0, -0.8, 0.0, 0.8, 2.0),
    "amplitude": (0.0, 0.03, 0.15, 0.6, 1.2),
    "candidate_offset_khz": (-4.0, -1.0, 0.0, 1.0, 4.0),
}
MAX_WINDOW = max(SWEEPS["window_samples"])
METRICS = ("observed_fraction", "median_contrast_db", "median_abs_residual_khz",
    "median_residual_khz", "p95_abs_residual_khz")
COLUMNS = ("case_id", "sweep", "value", "seed", *BASE,
    "config_json", "config_sha256", "signal_sha256", "call_sha256", "noise_sha256",
    "stft_power_sha256", "frames", "observed_frames", "unknown_frames", *METRICS,
    "unknown_reasons_json", "trace_json")
compact, digest, array_digest = core._json, core._hash, core._array_hash


def configurations():
    """One factor at a time, including duplicated paired baselines per sweep."""
    for sweep, values in SWEEPS.items():
        for index, value in enumerate(values):
            for seed in SEEDS:
                yield dict(case_id=f"{sweep}_{index:02d}_s{seed}", sweep=sweep,
                    value=value, seed=seed, parameters={**BASE, sweep: value})


def require_config(config):
    sweep = config.get("sweep")
    core.require(sweep in SWEEPS and config.get("value") in SWEEPS[sweep]
        and type(config.get("seed")) is int and config["seed"] in SEEDS
        and config.get("parameters") == {**BASE, sweep: config["value"]},
        "only the predeclared one-factor fixed-seed grid is permitted")


def frequency(times_ms, slope):
    return F_AT_14_KHZ + slope * (np.asarray(times_ms) - 14.0)


def synthesize(config):
    """Continuous analytic phase, cosine tapers, unclipped float samples.

    Noise power is the expected sample variance, not an SNR specification.
    Reusing a seed pairs the same standard-normal draws across every condition.
    """
    require_config(config)
    params = config["parameters"]
    t = np.arange(round(SR * DURATION_MS / 1000), dtype=float) / SR * 1000
    edge = np.minimum(t - ACTIVE_MS[0], ACTIVE_MS[1] - t)
    envelope = (1 - np.cos(np.pi * np.clip(edge / TAPER_MS, 0, 1))) / 2
    x = t - 14.0
    call = params["amplitude"] * envelope * np.sin(2 * np.pi * (
        F_AT_14_KHZ * x + params["slope_khz_ms"] * x*x / 2))
    noise = np.random.Generator(np.random.PCG64(config["seed"])).normal(
        0, 1, len(t)) * np.sqrt(params["noise_power"])
    return dict(call=call, noise=noise, signal=call+noise)


def spectrogram(signal, window_samples):
    """Unpadded symmetric Hann; identical centre times for all window lengths.

    Power is |FFT|^2/sum(window)^2. Its ratio is window-normalization invariant;
    this is not a calibrated PSD. The maximum window sets a shared hop origin.
    """
    y = np.asarray(signal, dtype=float)
    core.require(window_samples in SWEEPS["window_samples"]
        and y.ndim == 1 and len(y) == round(SR*DURATION_MS/1000)
        and np.all(np.isfinite(y)), "invalid synthetic STFT input")
    anchor = np.arange(0, len(y)-MAX_WINDOW+1, HOP)
    times = (anchor+(MAX_WINDOW-1)/2)/SR*1000
    use = (times >= EVALUATION_MS[0]) & (times <= EVALUATION_MS[1])
    starts = anchor[use] + (MAX_WINDOW-window_samples)//2
    window = np.hanning(window_samples)
    frames = y[starts[:, None]+np.arange(window_samples)]*window
    power = np.abs(np.fft.rfft(frames, axis=1))**2 / window.sum()**2
    freqs = np.fft.rfftfreq(window_samples, 1/SR)/1000
    band = (freqs >= BAND_KHZ[0]) & (freqs <= BAND_KHZ[1])
    return times[use], freqs[band], power[:, band]


def local_support(times, freqs, power, candidate_khz):
    """Measure a local peak relative to flanking median power, without a cutoff.

    Strongest strict-left/non-strict-right local maximum within +/-1.5 kHz of
    each candidate; ties choose the lower bin. Flanks are 3..8 kHz away on
    BOTH sides. No interpolation, epsilon floor, missing-value fill, or truth
    matching. A measured noise peak is still an observation, not a true call.
    """
    t, f, p, c = (np.asarray(v, dtype=float) for v in
        (times, freqs, power, candidate_khz))
    core.require(t.ndim == f.ndim == c.ndim == 1 and len(t) == len(c) > 0
        and len(f) >= 5 and p.shape == (len(t), len(f))
        and all(np.all(np.isfinite(v)) for v in (t, f, p, c))
        and np.all(np.diff(t) > 0) and np.all(np.diff(f) > 0)
        and np.all(p >= 0), "invalid local support arrays")
    trace = []
    for time, column, candidate in zip(t, p, c):
        item = dict(time_ms=float(time), candidate_khz=float(candidate),
            peak_bin=None, peak_khz=None, residual_khz=None, contrast_db=None,
            flank_power=None, unknown_reason=None)
        delta = f-candidate
        left = (delta >= -FLANK_KHZ[1]) & (delta <= -FLANK_KHZ[0])
        right = (delta >= FLANK_KHZ[0]) & (delta <= FLANK_KHZ[1])
        if candidate-FLANK_KHZ[1] < f[0] or candidate+FLANK_KHZ[1] > f[-1] \
                or not left.any() or not right.any():
            item["unknown_reason"] = "incomplete_flanks"
        else:
            reference = float(np.median(column[left | right]))
            peaks = np.flatnonzero((column[1:-1] > column[:-2])
                & (column[1:-1] >= column[2:])
                & (np.abs(delta[1:-1]) <= SEARCH_KHZ)) + 1
            if reference <= 0:
                item["unknown_reason"] = "nonpositive_reference"
            elif not len(peaks):
                item["unknown_reason"] = "no_local_peak"
            else:
                k = int(peaks[np.argmax(column[peaks])])
                contrast = float(10*(np.log10(column[k])-np.log10(reference)))
                item.update(peak_bin=k, peak_khz=float(f[k]),
                    residual_khz=float(f[k]-candidate), contrast_db=contrast,
                    flank_power=reference)
        trace.append(item)
    return trace


def measure(trace):
    """Conditional statistics exclude unknowns; coverage uses ALL frame slots."""
    core.require(len(trace) > 0, "empty support trace")
    observed = [t for t in trace if t["unknown_reason"] is None]
    residuals = [t["residual_khz"] for t in observed]
    reasons = {}
    for t in trace:
        if t["unknown_reason"] is not None:
            reasons[t["unknown_reason"]] = reasons.get(t["unknown_reason"], 0)+1
    return dict(frames=len(trace), observed_frames=len(observed),
        unknown_frames=len(trace)-len(observed), observed_fraction=len(observed)/len(trace),
        median_contrast_db=float(np.median([t["contrast_db"] for t in observed])) if observed else None,
        median_abs_residual_khz=float(np.median(np.abs(residuals))) if observed else None,
        median_residual_khz=float(np.median(residuals)) if observed else None,
        p95_abs_residual_khz=float(np.percentile(np.abs(residuals), 95)) if observed else None,
        unknown_reasons_json=compact(reasons))


def run_suite():
    rows = []
    for config in configurations():
        params = config["parameters"]
        scene = synthesize(config)
        times, freqs, power = spectrogram(scene["signal"], params["window_samples"])
        candidate = frequency(times, params["slope_khz_ms"])+params["candidate_offset_khz"]
        trace = local_support(times, freqs, power, candidate)
        rows.append({k: config[k] for k in ("case_id", "sweep", "value", "seed")} | {
            **params, "config_json": compact(config),
            "config_sha256": digest(compact(config).encode()),
            **{k+"_sha256": array_digest(scene[k]) for k in ("signal", "call", "noise")},
            "stft_power_sha256": array_digest(power), **measure(trace), "trace_json": compact(trace)})
    return rows


def describe(values):
    """Sample variance across defined seeds only; no independence/CI claim."""
    finite = [float(v) for v in values if v is not None]
    core.require(all(np.isfinite(finite)), "nonfinite descriptive metric")
    return dict(defined_seeds=len(finite), unknown_seeds=len(values)-len(finite),
        mean=float(np.mean(finite)) if finite else None,
        minimum=min(finite) if finite else None, maximum=max(finite) if finite else None,
        sample_variance=float(np.var(finite, ddof=1)) if len(finite) > 1 else None,
        sample_sd=float(np.std(finite, ddof=1)) if len(finite) > 1 else None)


def descriptive_groups(rows):
    """Compare only matched seeds; sign changes are not significance tests.

    Instability means an observed peak bin or missingness differs between seeds,
    or a paired median contrast effect has both positive and negative signs.
    There is no magnitude cutoff, tuned classification, or stability guarantee.
    """
    groups = []
    for sweep, values in SWEEPS.items():
        baseline = {r["seed"]: r for r in rows
            if r["sweep"] == sweep and r["value"] == BASE[sweep]}
        for value in values:
            subset = sorted([r for r in rows if r["sweep"] == sweep and r["value"] == value],
                key=lambda r: r["seed"])
            core.require(len(subset) == len(SEEDS) and {r["seed"] for r in subset} == set(SEEDS)
                and set(baseline) == set(SEEDS), "incomplete/duplicate paired seed group")
            traces = [json.loads(r["trace_json"]) for r in subset]
            core.require(all([t["time_ms"] for t in trace] ==
                [t["time_ms"] for t in traces[0]] for trace in traces), "unmatched frame grids")
            unknown_disagreement = peak_disagreement = 0
            for frame in zip(*traces):
                unknown = [t["unknown_reason"] is not None for t in frame]
                unknown_disagreement += int(any(unknown) and not all(unknown))
                peaks = {t["peak_bin"] for t in frame if t["unknown_reason"] is None}
                peak_disagreement += int(len(peaks) > 1)
            paired = {}
            for metric in METRICS:
                changes = [r[metric]-baseline[r["seed"]][metric]
                    if r[metric] is not None and baseline[r["seed"]][metric] is not None
                    else None for r in subset]
                paired[metric] = describe(changes)
            contrast = paired["median_contrast_db"]
            reversal = bool(contrast["minimum"] is not None
                and contrast["minimum"] < 0 < contrast["maximum"])
            reasons = (["seed_missingness_disagreement"] if unknown_disagreement else [])
            if peak_disagreement:
                reasons.append("seed_peak_bin_disagreement")
            if reversal:
                reasons.append("paired_contrast_effect_sign_reversal")
            total_observed = sum(r["observed_frames"] for r in subset)
            groups.append(dict(sweep=sweep, value=value, seeds=list(SEEDS),
                metrics={m: describe([r[m] for r in subset]) for m in METRICS},
                paired_minus_baseline=paired, baseline_value=BASE[sweep],
                unknown_pattern_disagreement_frames=unknown_disagreement,
                peak_bin_disagreement_frames=peak_disagreement,
                evidence_incomplete=any(r["unknown_frames"] for r in subset),
                evidence_unstable=bool(reasons), instability_reasons=reasons,
                evidence_state="unavailable" if not total_observed else
                    "unstable" if reasons else "no_disagreement_observed"))
    return groups


def csv_text(rows):
    return core.csv_text(rows, COLUMNS)


def analyze(project):
    provenance, vetted = core.validate_sources(project)
    rows = run_suite()
    for rel, fingerprint in sorted(vetted.items()):
        core.require(core.sha256(core.checked_path(project, rel)) == fingerprint,
            "source metadata changed during synthetic analysis")
    table = csv_text(rows)
    groups = descriptive_groups(rows)
    summary = dict(schema_version=1, status=STATUS,
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "original_annotations_opened", "review_modified",
            "production_detector_imported_or_executed", "automatic_waveform_correction"), False),
        provenance=provenance, synthetic_cases=len(rows), result_rows=len(rows),
        results_csv="synthetic_robustness.csv", results_csv_sha256=digest(table.encode()),
        descriptive_groups=groups,
        unstable_configurations=[dict(sweep=g["sweep"], value=g["value"],
            reasons=g["instability_reasons"]) for g in groups if g["evidence_unstable"]],
        method=dict(seeds=SEEDS, sweeps=SWEEPS, baseline=BASE, one_factor_at_a_time=True,
            rng="numpy.Generator(PCG64)", paired_noise_draws=True,
            numpy_version=np.__version__, python_version=platform.python_version(),
            sample_rate_hz=SR, duration_ms=DURATION_MS, active_ms=ACTIVE_MS,
            taper_ms=TAPER_MS, f_at_14_khz=F_AT_14_KHZ,
            phase_cycles="60*x + slope*x*x/2; x=t_ms-14; kHz*ms=cycles; initial phase=0",
            noise_power="expected sample variance; independent Gaussian samples before STFT",
            stft="symmetric Hann; no padding; |rfft|^2/sum(window)^2, not calibrated PSD",
            hop_samples=HOP, common_time_anchor_window=MAX_WINDOW,
            window_ms={str(n): n/SR*1000 for n in SWEEPS["window_samples"]},
            bin_width_khz={str(n): SR/n/1000 for n in SWEEPS["window_samples"]},
            band_khz=BAND_KHZ, evaluation_ms=EVALUATION_MS,
            candidate="stipulated generator frequency plus swept offset; oracle-conditioned, not detection",
            peak_search_radius_khz=SEARCH_KHZ, flank_absolute_distance_khz=FLANK_KHZ,
            peak="strongest local maximum; strict left, non-strict right; lower-bin ties",
            contrast_db="10*log10(peak_power/median(both flanks)); no cutoff",
            residual_khz="observed peak minus stipulated candidate, without sub-bin interpolation",
            unknown="incomplete flanks, nonpositive reference or no local maximum; null, never zero/negative",
            metric_denominators="observed_fraction: all frames; contrast/residuals: observed frames only",
            instability="any cross-seed peak-bin/missingness disagreement or paired contrast sign reversal",
            paired_comparison="condition minus same sweep baseline, matching seed; summaries conditional on both defined",
            hash_encoding="LE float64 C arrays; sorted compact JSON; UTF-8 LF CSV",
            production_threshold_selected=False, calibration_used_for_synthesis_or_tuning=False),
        uncertainty=dict(type="descriptive seed range, sample variance/SD; no confidence intervals",
            seeds_per_group=len(SEEDS), independent_trials=False,
            reason="Shared noise draws across conditions and overlapping STFT frames are correlated.",
            missing="Unknowns are excluded from conditional metrics and counted separately; missingness may bias means.",
            scope="Finite synthetic grid only; no biological, population or real-corpus uncertainty estimate."),
        limits=[
            "SYNTHETIC ONLY: generic local support diagnostic, not V4 or a production detector evaluation.",
            "One-factor sweeps do not measure interactions; five seeds, one phase, one duration/envelope only.",
            "No production support threshold, optimized hyperparameters, accuracy, recall or promotion claim.",
            "Oracle-conditioned candidates make no discovery claim; an observed noise peak is not source evidence.",
            "Unknown does not mean absent/negative; all-unknown groups are unavailable, not proven stable.",
            "Instability flags describe observed disagreements without significance or practical-effect cutoffs.",
            "No disagreement in five seeds is not a robustness guarantee; bin equality can conceal sub-bin changes.",
            "Long windows smear FM energy; coarse bins, fixed search/flanks and leakage affect support/missingness.",
            "Slope sweeps also alter the frequency span; zero slope is a tone; zero amplitude is a noise-only control.",
            "Relative flank contrast is neither a probability nor a call-presence classifier; flanks can contain leakage.",
            "Window-normalized power is not a PSD; noiseless flanks can be tiny and contrast large.",
            "Float signals are unclipped and unquantized; noise is white Gaussian, not field interference.",
            "Exact hashes require matching numerical environments; portable tests compare within one environment.",
            "Existing helpers validate metadata hashes/membership; acoustic hashes remain unopened declarations.",
            "Frozen manifest consistency is not signed authenticity; decisions are snapshotted and rechecked.",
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
    (output/"synthetic_robustness.csv").write_text(table, encoding="utf-8", newline="")
    (output/"summary.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print("P43P_SYNTHETIC_ROBUSTNESS: "+compact({k: summary[k]
        for k in ("status", "synthetic_cases", "result_rows")}), flush=True)


if __name__ == "__main__":
    main()
