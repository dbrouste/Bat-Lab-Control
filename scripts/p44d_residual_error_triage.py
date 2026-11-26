"""P4.4d: synthetic-only, descriptive residual error triage (NumPy + stdlib).

Run from this source checkout:
    python -B -m scripts.p44d_residual_error_triage --output NEW_REPORT_DIRECTORY
No project argument, file inputs, audio decoding, labels, or detector imports.
Candidate paths are fictional inputs, not estimated detections.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import itertools
import json
import math
import os
from pathlib import Path
import platform
import statistics

import numpy as np


STATUS = "p44d_residual_error_triage_descriptive_only"
SEEDS = (44041, 44042, 44043)
SCENARIOS = (
    "control", "crossing", "echo", "harmonic_dominance",
    "frequency_start_high", "frequency_start_low",
    "frequency_end_high", "frequency_end_low", "noise",
    "unresolved_overlap", "silence", "noise_only",
)
SR, DURATION_MS = 192000, 72.0
WINDOWS, HOP = (512, 1024), 192
ACTIVE_MS, EVALUATION_MS, BAND_KHZ = (8.0, 56.0), (12.0, 52.0), (10.0, 68.0)
TAPER_MS, F0_KHZ, SLOPE_KHZ_MS = 1.5, 24.0, -0.14
BASE_NOISE_SD, NOISE_SD = 0.015, 0.7
OFFSET_KHZ, END_FRACTION, SEARCH_KHZ = 3.0, 0.25, 6.0
PEAK_DB, MIN_SEPARATION_KHZ = 12.0, 0.75
MIN_COVERAGE, MIN_SUPPORTED_FRAMES = 0.6, 12
ECHO_LAGS_MS = tuple(np.arange(2.0, 12.01, 0.5).tolist())
WEIGHTS = dict(endpoint=35.0, crossing=20.0, echo=15.0, harmonic=20.0, noise=10.0)
CSV_COLUMNS = (
    "case_id", "scenario", "seed", "window_samples", "category", "priority_rank",
    "priority_points", "unknown_reasons_json", "coverage", "supported_frames",
    "start_residual_khz", "end_residual_khz", "median_abs_residual_khz",
    "p90_abs_residual_khz", "median_peak_contrast_db", "crossing_evidence",
    "echo_abs_correlation", "echo_lag_ms", "harmonic_dominance_fraction",
    "signal_sha256", "config_sha256", "contributions_json", "sort_key_json",
)
LIMITATIONS = [
    "Synthetic only: no recordings, human labels, P3/V4 access, real failure claims or merge authorization.",
    "Scores/weights are unvalidated review heuristics, not causal attribution or probabilities.",
    "Peaks can follow competitors; residuals reference fictional candidates, not real detections.",
    "Boundary offsets are frequencies near time endpoints; no timing detector is evaluated.",
    "Identical sources are unidentifiable by synthetic design audit, not detected acoustically.",
    "Weak/missing peaks stay unknown, never zero errors or negative labels; conditional errors can hide misses.",
    "Only two Hann windows and fixed settings; no outcome-based tuning or external validity model.",
    "Periodicity can mimic echo; evidence terms share peaks. No bilateral convergence evidence earns zero crossing points.",
    "Three paired seeds/window ranges and SD are sensitivity summaries, not population confidence intervals.",
    "Quantization, leakage, chirp smearing and interference limit frequency interpretation.",
    "No propagation, clipping, biological variation, microphone or reverberation model.",
    "Exact repeatability is environment-specific; FFT/RNG versions can change cross-platform bits.",
]


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(compact(value).encode("utf-8")).hexdigest()


def array_digest(value):
    return hashlib.sha256(np.asarray(value, dtype="<f8").tobytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def configurations():
    """Paired seeds across the fixed scenario grid."""
    for scenario, seed in itertools.product(SCENARIOS, SEEDS):
        yield dict(case_id=f"{scenario}_s{seed}", scenario=scenario, seed=seed)


def require_config(config):
    require(isinstance(config, dict) and set(config) == {"case_id", "scenario", "seed"}
            and config["scenario"] in SCENARIOS and type(config["seed"]) is int
            and config["seed"] in SEEDS
            and config["case_id"] == f"{config['scenario']}_s{config['seed']}",
            "only the fixed synthetic configuration grid is allowed")


def frequency(times_ms):
    return F0_KHZ + SLOPE_KHZ_MS * (np.asarray(times_ms) - 32.0)


def candidate_frequency(times_ms, scenario):
    """Stipulated candidate errors."""
    require(scenario in SCENARIOS, "unknown synthetic scenario")
    times = np.asarray(times_ms, dtype=float)
    offset = np.zeros_like(times)
    width = (EVALUATION_MS[1] - EVALUATION_MS[0]) * END_FRACTION
    if scenario.startswith("frequency_start_"):
        offset = OFFSET_KHZ * np.clip(1 - (times - EVALUATION_MS[0]) / width, 0, 1)
    if scenario.startswith("frequency_end_"):
        offset = OFFSET_KHZ * np.clip(1 - (EVALUATION_MS[1] - times) / width, 0, 1)
    if scenario.endswith("_low"):
        offset = -offset
    return frequency(times) + offset


def component_specs(config):
    require_config(config)
    name = config["scenario"]
    direct = dict(role="direct", f0_khz=24.0, slope_khz_ms=-0.14,
                  gain=0.65, delay_ms=0.0, phase=0.0)
    if name in ("silence", "noise_only"):
        return []
    components = [direct]
    if name == "crossing":
        components.append(dict(role="competitor", f0_khz=24.0, slope_khz_ms=0.28,
                               gain=0.9, delay_ms=0.0, phase=0.7))
    if name == "echo":
        components.append({**direct, "role": "delayed_copy", "gain": 0.585, "delay_ms": 8.0})
    if name == "harmonic_dominance":
        components.append(dict(role="second_harmonic", f0_khz=48.0, slope_khz_ms=-0.28,
                               gain=1.3, delay_ms=0.0, phase=0.0))
    if name == "unresolved_overlap":
        components.append({**direct, "role": "indistinguishable_second_source"})
    return components


def component_waveform(times_ms, spec):
    """Quadratic phase in cycles (kHz * ms); no clipping."""
    local = np.asarray(times_ms) - spec["delay_ms"]
    edge = np.minimum(local - ACTIVE_MS[0], ACTIVE_MS[1] - local)
    envelope = (1 - np.cos(np.pi * np.clip(edge / TAPER_MS, 0, 1))) / 2
    x = local - 32.0
    phase = 2 * np.pi * (spec["f0_khz"] * x + spec["slope_khz_ms"] * x*x / 2)
    return spec["gain"] * envelope * np.sin(phase + spec["phase"])


def synthesize(config):
    specs = component_specs(config)
    times = np.arange(round(SR * DURATION_MS / 1000), dtype=float) * 1000 / SR
    components = [component_waveform(times, spec) for spec in specs]
    clean = sum(components, np.zeros(len(times)))
    name = config["scenario"]
    sd = 0.0 if name == "silence" else NOISE_SD if name in ("noise", "noise_only") else BASE_NOISE_SD
    draws = np.random.Generator(np.random.PCG64(config["seed"])).standard_normal(len(times))
    noise = sd * draws
    audit = ["exact_source_identity_nonidentifiability"] if name == "unresolved_overlap" else []
    return dict(signal=clean + noise, clean=clean, noise=noise, noise_sd=sd,
                components=components, specs=specs, design_unknown_reasons=audit)


def spectrogram(signal, window_samples):
    y = np.asarray(signal, dtype=float)
    require(window_samples in WINDOWS and y.shape == (round(SR * DURATION_MS / 1000),)
            and np.all(np.isfinite(y)), "invalid synthetic spectrogram input")
    # Common centres, half a sample before integer anchors; no padding.
    anchors = np.arange(max(WINDOWS) // 2, len(y) - max(WINDOWS) // 2 + 1, HOP)
    times = (anchors - 0.5) * 1000 / SR
    use = (times >= EVALUATION_MS[0]) & (times <= EVALUATION_MS[1])
    starts = anchors[use] - window_samples // 2
    window = np.hanning(window_samples)
    frames = y[starts[:, None] + np.arange(window_samples)] * window
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2 / window.sum() ** 2
    freqs = np.fft.rfftfreq(window_samples, 1 / SR) / 1000
    band = (freqs >= BAND_KHZ[0]) & (freqs <= BAND_KHZ[1])
    return times[use], freqs[band], power[:, band]


def peak_indices(column):
    """Strict-left/non-strict-right maxima; ties choose low bins."""
    return np.flatnonzero((column[1:-1] > column[:-2]) & (column[1:-1] >= column[2:])) + 1


def spectral_trace(times, freqs, power, candidate):
    t, f, p, c = (np.asarray(x, dtype=float) for x in (times, freqs, power, candidate))
    require(t.ndim == f.ndim == c.ndim == 1 and len(t) == len(c) > 0 and len(f) >= 5
            and p.shape == (len(t), len(f)) and np.all(np.diff(t) > 0)
            and np.all(np.diff(f) > 0) and all(np.all(np.isfinite(x)) for x in (t, f, p, c))
            and np.all(p >= 0), "invalid spectral trace arrays")
    trace = []
    for time, column, cand in zip(t, p, c):
        item = dict(time_ms=float(time), candidate_khz=float(cand), peak_khz=None,
                    residual_khz=None, peak_contrast_db=None, pair_separation_khz=None,
                    harmonic_ratio_db=None, unknown_reason=None)
        floor = float(np.median(column))
        if cand - SEARCH_KHZ < f[0] or 2*cand + 1.5 > f[-1]:
            item["unknown_reason"] = "incomplete_search_band"
        elif floor <= 0:
            item["unknown_reason"] = "nonpositive_spectral_reference"
        else:
            peaks = peak_indices(column)
            local = peaks[np.abs(f[peaks] - cand) <= SEARCH_KHZ]
            # Strongest first, lower bin breaks ties.
            local = local[np.lexsort((local, -column[local]))]
            if not len(local):
                item["unknown_reason"] = "no_local_peak"
            else:
                best = int(local[0])
                db = float(10 * math.log10(column[best] / floor))
                item["peak_contrast_db"] = db
                supported = [int(k) for k in local if column[k] / floor >= 10**(PEAK_DB/10)]
                if db < PEAK_DB:
                    item["unknown_reason"] = "weak_peak"
                else:
                    item.update(peak_khz=float(f[best]), residual_khz=float(f[best] - cand))
                    other = next((k for k in supported if abs(f[k] - f[best]) >= MIN_SEPARATION_KHZ), None)
                    if other is not None:
                        item["pair_separation_khz"] = float(abs(f[other] - f[best]))
                direct = column[np.abs(f - cand) <= 1.5]
                harmonic = column[np.abs(f - 2*cand) <= 1.5]
                if len(direct) and len(harmonic) and direct.max() > 0 and harmonic.max() > 0:
                    item["harmonic_ratio_db"] = float(10 * math.log10(harmonic.max() / direct.max()))
        trace.append(item)
    return trace


def echo_correlation(signal):
    """Absolute normalized correlation, per-arm demeaning, earliest lag ties."""
    y = np.asarray(signal, dtype=float)
    require(y.shape == (round(SR * DURATION_MS / 1000),) and np.all(np.isfinite(y)),
            "invalid synthetic echo input")
    curve = []
    for lag in ECHO_LAGS_MS:
        shift = round(lag * SR / 1000)
        a, b = y[shift:].copy(), y[:-shift].copy()
        a -= a.mean()
        b -= b.mean()
        denominator = float(np.sqrt(np.dot(a, a) * np.dot(b, b)))
        value = float(np.clip(abs(np.dot(a, b)) / denominator, 0, 1)) if denominator > 0 else None
        curve.append(dict(lag_ms=lag, abs_correlation=value))
    valid = [point for point in curve if point["abs_correlation"] is not None]
    best = min(valid, key=lambda point: (-point["abs_correlation"], point["lag_ms"])) if valid else None
    return dict(echo_lag_ms=best["lag_ms"] if best else None,
                echo_abs_correlation=best["abs_correlation"] if best else None,
                echo_curve=curve)


def median_or_none(values):
    return float(np.median(values)) if len(values) else None


def summarize_trace(trace):
    require(len(trace) > 0, "empty trace")
    observed = [x for x in trace if x["unknown_reason"] is None]
    residuals = [abs(x["residual_khz"]) for x in observed]
    low, high = EVALUATION_MS
    width = (high - low) * END_FRACTION
    start = [x["residual_khz"] for x in observed if x["time_ms"] <= low + width]
    end = [x["residual_khz"] for x in observed if x["time_ms"] >= high - width]
    pairs = [x for x in observed if x["pair_separation_khz"] is not None]
    # Bilateral resolved pairs only; missing pairs are not zero separation.
    center = (low + high) / 2
    inner = [x["pair_separation_khz"] for x in pairs if abs(x["time_ms"] - center) <= 6]
    outer = [x["pair_separation_khz"] for x in pairs if abs(x["time_ms"] - center) >= 9]
    left = sum(x["time_ms"] < center - 9 for x in pairs)
    right = sum(x["time_ms"] > center + 9 for x in pairs)
    convergence = max(0.0, float(np.median(outer) - np.median(inner))) \
        if len(inner) >= 2 and left >= 2 and right >= 2 else None
    crossing = len(pairs) / len(trace) * min(1.0, convergence / 3.0) if convergence is not None else 0.0
    ratios = [x["harmonic_ratio_db"] for x in observed if x["harmonic_ratio_db"] is not None]
    reasons = {}
    for x in trace:
        if x["unknown_reason"] is not None:
            reason = x["unknown_reason"]
            reasons[reason] = reasons.get(reason, 0) + 1
    return dict(frames=len(trace), supported_frames=len(observed), coverage=len(observed)/len(trace),
                start_supported_frames=len(start), end_supported_frames=len(end),
                start_residual_khz=median_or_none(start), end_residual_khz=median_or_none(end),
                median_abs_residual_khz=median_or_none(residuals),
                p90_abs_residual_khz=float(np.percentile(residuals, 90)) if residuals else None,
                median_peak_contrast_db=median_or_none([x["peak_contrast_db"] for x in trace
                                                      if x["peak_contrast_db"] is not None]),
                split_peak_fraction=len(pairs)/len(trace), convergence_khz=convergence,
                crossing_evidence=crossing, harmonic_ratio_median_db=median_or_none(ratios),
                harmonic_dominance_fraction=sum(x > 0 for x in ratios)/len(ratios) if ratios else None,
                frame_unknown_reasons=reasons)


def prioritize(metrics, design_unknown_reasons=()):
    """Weighted evidence, abstaining on missing required support/measurements.

    All terms clip to [0,1]. Crossing=0 means no bilateral convergence evidence;
    its nullable raw convergence remains reported. No residual is zero-imputed.
    """
    reasons = list(design_unknown_reasons)
    if metrics["supported_frames"] < MIN_SUPPORTED_FRAMES or metrics["coverage"] < MIN_COVERAGE:
        reasons.append("insufficient_supported_frames")
    if min(metrics["start_supported_frames"], metrics["end_supported_frames"]) < 3:
        reasons.append("insufficient_endpoint_support")
    required = ("start_residual_khz", "end_residual_khz", "median_peak_contrast_db",
                "harmonic_dominance_fraction", "echo_abs_correlation")
    if any(metrics[key] is None for key in required):
        reasons.append("missing_required_measurement")
    if reasons:
        return dict(category="unresolvable_unknown", priority_points=None,
                    unknown_reasons=sorted(set(reasons)), contributions=None)
    clip = lambda x: max(0.0, min(1.0, x))
    evidence = dict(
        endpoint=clip(max(abs(metrics["start_residual_khz"]), abs(metrics["end_residual_khz"])) / OFFSET_KHZ),
        crossing=clip(metrics["crossing_evidence"]),
        echo=clip((metrics["echo_abs_correlation"] - 0.15) / 0.35),
        harmonic=clip(metrics["harmonic_dominance_fraction"]),
        noise=clip((30.0 - metrics["median_peak_contrast_db"]) / 24.0),
    )
    contributions = {key: round(value * WEIGHTS[key], 6) for key, value in evidence.items()}
    points = round(sum(contributions.values()), 6)
    return dict(category="review_priority" if points >= 10 else "low_observed_discrepancy",
                priority_points=points, unknown_reasons=[], contributions=contributions)


def rank_rows(rows):
    """Rank resolved rows; reject duplicate IDs. Order is in protocol()."""
    identities = [(r["case_id"], r["window_samples"]) for r in rows]
    require(len(identities) == len(set(identities)), "duplicate row identity")
    resolved = [r for r in rows if r["category"] != "unresolvable_unknown"]
    for row in rows:
        row["priority_rank"], row["sort_key"] = None, None
    for rank, row in enumerate(sorted(resolved, key=lambda r: (-r["priority_points"], r["case_id"], r["window_samples"])), 1):
        row["priority_rank"] = rank
        row["sort_key"] = [-row["priority_points"], row["case_id"], row["window_samples"]]
    return sorted(rows, key=lambda r: (r["priority_rank"] is None,
                  r["priority_rank"] or 0, r["case_id"], r["window_samples"]))


def run_suite():
    rows = []
    for config in configurations():
        scene = synthesize(config)
        echo = echo_correlation(scene["signal"])
        for window in WINDOWS:
            times, freqs, power = spectrogram(scene["signal"], window)
            candidate = candidate_frequency(times, config["scenario"])
            trace = spectral_trace(times, freqs, power, candidate)
            metrics = {**summarize_trace(trace), **echo}
            decision = prioritize(metrics, scene["design_unknown_reasons"])
            rows.append({**config, "window_samples": window, **metrics, **decision,
                         "signal_sha256": array_digest(scene["signal"]),
                         "noise_sha256": array_digest(scene["noise"]),
                         "stft_power_sha256": array_digest(power),
                         "config_sha256": digest({**config, "window_samples": window}),
                         "construction": dict(components=scene["specs"], noise_sd=scene["noise_sd"],
                             design_unknown_reasons=scene["design_unknown_reasons"]), "trace": trace})
    return rank_rows(rows)


def sensitivity(rows):
    """Conditional spread; retain abstentions in counts."""
    groups = []
    for scenario, window in itertools.product(SCENARIOS, WINDOWS):
        subset = [r for r in rows if r["scenario"] == scenario and r["window_samples"] == window]
        scores = [r["priority_points"] for r in subset if r["priority_points"] is not None]
        category_counts = {category: sum(r["category"] == category for r in subset)
                           for category in ("review_priority", "low_observed_discrepancy", "unresolvable_unknown")}
        groups.append(dict(scenario=scenario, window_samples=window, seed_count=len(subset),
                           resolved_seed_count=len(scores), category_counts=category_counts,
                           priority_mean=statistics.mean(scores) if scores else None,
                           priority_min=min(scores) if scores else None,
                           priority_max=max(scores) if scores else None,
                           priority_sample_sd=statistics.stdev(scores) if len(scores) > 1 else None,
                           coverage_min=min(r["coverage"] for r in subset),
                           coverage_max=max(r["coverage"] for r in subset)))
    window_pairs = []
    for case_id in sorted({r["case_id"] for r in rows}):
        pair = sorted((r for r in rows if r["case_id"] == case_id), key=lambda r: r["window_samples"])
        a, b = pair
        scores = (a["priority_points"], b["priority_points"])
        window_pairs.append(dict(case_id=case_id, windows=list(WINDOWS),
                                 category_changed=a["category"] != b["category"],
                                 priority_delta_large_minus_small=scores[1]-scores[0] if None not in scores else None))
    return dict(interpretation="Paired fixed-seed and window sensitivity, not confidence intervals.",
                by_scenario_window=groups, paired_window_differences=window_pairs)


def protocol():
    return dict(seeds=list(SEEDS), scenarios=list(SCENARIOS), sample_rate_hz=SR,
                duration_ms=DURATION_MS, windows_samples=list(WINDOWS), hop_samples=HOP,
                active_ms=list(ACTIVE_MS), evaluation_ms=list(EVALUATION_MS), band_khz=list(BAND_KHZ),
                taper_ms=TAPER_MS, fundamental_at_32_ms_khz=F0_KHZ, slope_khz_per_ms=SLOPE_KHZ_MS,
                base_noise_sd=BASE_NOISE_SD, elevated_noise_sd=NOISE_SD,
                candidate_boundary_offset_khz=OFFSET_KHZ, endpoint_fraction=END_FRACTION,
                search_halfwidth_khz=SEARCH_KHZ, peak_threshold_db=PEAK_DB,
                minimum_pair_separation_khz=MIN_SEPARATION_KHZ, minimum_coverage=MIN_COVERAGE,
                minimum_supported_frames=MIN_SUPPORTED_FRAMES, echo_lags_ms=list(ECHO_LAGS_MS),
                weights=WEIGHTS, review_threshold_points=10.0, score_rounding_decimals=6,
                echo_zero_correlation=0.15, echo_full_correlation=0.5,
                noise_zero_contrast_db=30.0, noise_full_contrast_db=6.0,
                convergence_full_khz=3.0, inner_convergence_radius_ms=6.0,
                outer_convergence_radius_ms=9.0, endpoint_minimum_frames=3,
                direct_and_harmonic_halfwidth_khz=1.5,
                spectral_power="abs(rfft(symmetric_Hann * frame))**2 / sum(Hann)**2; not calibrated PSD",
                floor="per-frame full-band median power; zero reference is unknown",
                rank_order="rounded points descending, case_id lexical ascending, window_samples ascending",
                unknown_policy="excluded from priority ranks; no forced labels or zero imputation")


def build_report(rows=None):
    if rows is None:
        rows = run_suite()
    settings = protocol()
    return dict(status=STATUS, synthetic_only=True, p3_opened=False, v4_modified=False,
                scientific_merge_authorized=False, real_labels_read=False, real_labels_created=False,
                real_audio_opened=False, protocol=settings, protocol_sha256=digest(settings),
                environment=dict(python=platform.python_version(), numpy=np.__version__),
                limitations=LIMITATIONS, uncertainty=sensitivity(rows), rows=rows,
                counts=dict(total=len(rows), ranked=sum(r["priority_rank"] is not None for r in rows),
                            unresolvable_unknown=sum(r["category"] == "unresolvable_unknown" for r in rows)),
                result_sha256=digest(rows))


def csv_text(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        flat = {key: row[key] for key in CSV_COLUMNS if not key.endswith("_json")}
        for key in ("unknown_reasons", "contributions", "sort_key"):
            flat[key + "_json"] = compact(row[key])
        writer.writerow(flat)
    return stream.getvalue()


def validate_output(output):
    """Explicit new report directory; never overwrite or traverse links."""
    root = Path(__file__).resolve().parents[1]
    destination = Path(os.path.abspath(output))
    for ancestor in reversed((destination, *destination.parents)):
        require(not ancestor.is_symlink()
                and not getattr(ancestor, "is_junction", lambda: False)(),
                "--output cannot traverse symbolic links or junctions")
    require(not destination.exists(),
            "--output must be a new directory")
    if root in destination.parents:
        relative = destination.relative_to(root)
        require(not any(part.startswith(".") for part in relative.parts)
                and relative.parts[0].lower() not in {"scripts", "tests", "control"},
                "--output must use a dedicated report directory")
    require(destination.parent.is_dir(), "--output parent directory must already exist")
    return destination


def write_report(destination, report):
    # Exclusive creation; interrupted reports remain partial, never overwritten.
    destination.mkdir(exist_ok=False)
    for name, payload in (("summary.json", json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"),
                          ("summary.csv", csv_text(report["rows"]))):
        with (destination / name).open("x", encoding="utf-8", newline="") as stream:
            stream.write(payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, help="new report directory (parent must exist)")
    args = parser.parse_args(argv)
    try:
        destination = validate_output(args.output)
    except ValueError as exc:
        parser.error(str(exc))
    report = build_report()
    write_report(destination, report)
    print(compact({**report["counts"], **{key: report[key] for key in
                  ("status", "p3_opened", "v4_modified", "scientific_merge_authorized")}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
