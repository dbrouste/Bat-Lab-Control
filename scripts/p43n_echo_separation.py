"""P4.3n: read-only, descriptive synthetic echo diagnostic.

Default project: frozen export beside laboratory .venv.

Only frozen metadata is read; WAV/annotations are existence-checked, never hashed.
No detector imports, correction, tuning, biological inference or promotion.
"""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

import numpy as np

from scripts import p43l_synthetic_decoys as core

SOURCE_ROOT = Path(__file__).resolve().parents[1]
SEEDS = (20261125, 20261126, 20261127)
DELAYS_MS = (0.0, 0.05, 0.5, 2.0, 6.0)
DECAYS_MS = (2.0, 8.0, 32.0)
SR, DURATION_MS = 384000, 40.0
ACTIVE_MS = (4.0, 24.0)
TAPER_MS, EDGE_MS = 1.0, 3.0
AMPLITUDE, ECHO_GAIN, NOISE_SD = 0.6, 0.65, 0.02
F_AT_14_KHZ, SLOPE_KHZ_MS = 50.0, -0.8
FFT_SIZE, HOP = 1024, 128
BAND_KHZ, MATCH_KHZ = (20.0, 150.0), 0.75
MASK_RELATIVE_POWER = 0.01  # -20 dB relative to each component's global peak.
LABELS = ("original_only", "echo_only", "both_unresolved", "off_ridge", "unknown")
REGIONS = ("original_start", "original_end", "echo_start", "echo_end")
COLUMNS = (
    "case_id", "family", "delay_ms", "decay_ms", "echo_gain", "seed",
    "config_sha256", "signal_sha256", "original_sha256", "echo_sha256",
    "noise_sha256", "stft_sha256", "observations_sha256",
    "tf_power_overlap", "tf_mask_intersection_cells", "tf_mask_union_cells",
    "tf_mask_iou", "coactive_spectral_overlap_mean", "echo_to_original_band_energy_ratio",
    "clean_interference_energy_fraction",
    "frames", "coactive_frames", "pair_resolved_frames", "pair_unresolved_frames",
    "pair_unresolved_fraction", *(f"{label}_frames" for label in LABELS),
    *(f"{label}_fraction" for label in LABELS),
    *(f"{region}_json" for region in REGIONS), "trace_json",
)
compact, digest, array_digest = core._json, core._hash, core._array_hash


def configurations():
    """Predeclared 5 delay x 3 decay x 3 paired seed grid + 3 controls."""
    for delay in DELAYS_MS:
        for decay in DECAYS_MS:
            for seed in SEEDS:
                yield dict(case_id=f"d{delay}_tau{decay}_s{seed}", family="echo_grid",
                    delay_ms=delay, decay_ms=decay, echo_gain=ECHO_GAIN, seed=seed)
    for seed in SEEDS:
        yield dict(case_id=f"no_echo_s{seed}", family="no_echo_control",
            delay_ms=0.0, decay_ms=None, echo_gain=0.0, seed=seed)


def require_config(config):
    core.require(all(key in config for key in
        ("delay_ms", "decay_ms", "echo_gain", "seed")), "missing synthetic parameter")
    delay, gain, decay = config["delay_ms"], config["echo_gain"], config["decay_ms"]
    core.require(np.isfinite(delay) and 0 <= delay <= max(DELAYS_MS)
        and np.isfinite(gain) and 0 <= gain <= 1
        and (gain == 0 and decay is None or decay is not None
            and np.isfinite(decay) and decay > 0)
        and isinstance(config["seed"], int) and config["seed"] >= 0,
        "invalid synthetic parameter or unsupported delay")


def frequency(times_ms):
    return F_AT_14_KHZ + SLOPE_KHZ_MS*(np.asarray(times_ms) - 14.0)


def chirp(times_ms):
    """Analytic fractional delay, not a rounded sample shift; kHz*ms=cycles."""
    times_ms = np.asarray(times_ms)
    edge = np.minimum(times_ms - ACTIVE_MS[0], ACTIVE_MS[1] - times_ms)
    envelope = 0.5 - 0.5*np.cos(np.pi*np.clip(edge/TAPER_MS, 0, 1))
    x = times_ms - 14.0
    return AMPLITUDE*envelope*np.sin(2*np.pi*(F_AT_14_KHZ*x + SLOPE_KHZ_MS*x*x/2))


def synthesize(config):
    """Coherent component sum + paired Gaussian noise; decay over copied pulse."""
    require_config(config)
    times = np.arange(round(SR*DURATION_MS/1000), dtype=float)/SR*1000
    original = chirp(times)
    shifted = times - config["delay_ms"]
    echo = np.zeros_like(original)
    if config["echo_gain"] > 0:
        echo = config["echo_gain"]*np.exp(-np.maximum(shifted-ACTIVE_MS[0], 0)
            / config["decay_ms"])*chirp(shifted)
    noise = np.random.Generator(np.random.PCG64(config["seed"])).normal(
        0, NOISE_SD, len(times))
    return dict(times_ms=times, original=original, echo=echo, noise=noise,
        signal=original + echo + noise)


def spectrogram(signal):
    """Full-record STFT, preserving onset/offset frames; symmetric Hann, no pad."""
    core.require(np.ndim(signal) == 1 and len(signal) == round(SR*DURATION_MS/1000)
        and np.all(np.isfinite(signal)), "invalid synthetic signal")
    starts = np.arange(0, len(signal)-FFT_SIZE+1, HOP)
    frames = signal[starts[:, None] + np.arange(FFT_SIZE)]*np.hanning(FFT_SIZE)
    magnitude = np.abs(np.fft.rfft(frames, axis=1))
    freqs = np.fft.rfftfreq(FFT_SIZE, 1/SR)/1000
    band = (freqs >= BAND_KHZ[0]) & (freqs <= BAND_KHZ[1])
    times = (starts+(FFT_SIZE-1)/2)/SR*1000
    return times, freqs[band], magnitude[:, band]


def active(times, config):
    times = np.asarray(times)
    original = (times > ACTIVE_MS[0]) & (times < ACTIVE_MS[1])
    shifted = times - config["delay_ms"]
    echo = (shifted > ACTIVE_MS[0]) & (shifted < ACTIVE_MS[1]) & (config["echo_gain"] > 0)
    return original, echo


def overlap_metrics(original, echo, clean, coactive):
    """Oracle overlap, not mixture separation; absent echo is undefined."""
    po, pe, pc = original**2, echo**2, clean**2
    so, se = float(po.sum()), float(pe.sum())
    core.require(so > 0, "missing original component")
    result = dict(tf_power_overlap=None, tf_mask_intersection_cells=0,
        tf_mask_union_cells=0, tf_mask_iou=None, coactive_spectral_overlap_mean=None,
        echo_to_original_band_energy_ratio=se/so,
        clean_interference_energy_fraction=float((pc.sum()-so-se)/(so+se)))
    if se == 0:
        return result
    mo, me = po >= MASK_RELATIVE_POWER*po.max(), pe >= MASK_RELATIVE_POWER*pe.max()
    union, intersection = int((mo | me).sum()), int((mo & me).sum())
    per_frame = []
    for a, b in zip(po[coactive], pe[coactive]):
        if a.sum() > 0 and b.sum() > 0:
            per_frame.append(float(np.minimum(a/a.sum(), b/b.sum()).sum()))
    result.update(tf_power_overlap=float(np.minimum(po/so, pe/se).sum()),
        tf_mask_intersection_cells=intersection, tf_mask_union_cells=union,
        tf_mask_iou=intersection/union,
        coactive_spectral_overlap_mean=float(np.mean(per_frame)) if per_frame else None)
    return result


def evaluate(times, observed, config):
    """Post-extraction generator proximity, never physical source identity."""
    require_config(config)
    times = np.asarray(times, dtype=float)
    core.require(len(times) == len(observed) > 0 and np.all(np.isfinite(times))
        and np.all(np.diff(times) > 0), "invalid evaluation grid")
    ao, ae = active(times, config)
    fo, fe = frequency(times), frequency(times-config["delay_ms"])
    counts = dict.fromkeys(LABELS, 0)
    trace = []
    for i, (time, frame) in enumerate(zip(times, observed)):
        core.require(all(len(peak) == 2 and np.all(np.isfinite(peak)) for peak in frame),
            "invalid candidate")
        matches = [[key for key, present, freq in
            (("original", ao[i], fo[i]), ("echo", ae[i], fe[i]))
            if present and abs(peak[0]-freq) <= MATCH_KHZ] for peak in frame]
        selected = frame[0][0] if frame else None
        picked = matches[0] if frame else []
        label = ("unknown" if selected is None else "both_unresolved" if len(picked) == 2
            else picked[0]+"_only" if picked else "off_ridge")
        counts[label] += 1
        coactive = bool(ao[i] and ae[i])
        resolved = coactive and ["original"] in matches and ["echo"] in matches
        trace.append(dict(time_ms=float(time), candidates=frame, generator_matches=matches,
            selected_khz=selected, label=label, original_active=bool(ao[i]),
            echo_active=bool(ae[i]), coactive=coactive, pair_resolved=bool(resolved)))
    n, joint = len(times), sum(item["coactive"] for item in trace)
    resolved = sum(item["pair_resolved"] for item in trace)
    result = dict(frames=n, coactive_frames=joint, pair_resolved_frames=resolved,
        pair_unresolved_frames=joint-resolved,
        pair_unresolved_fraction=(joint-resolved)/joint if joint else None,
        **{f"{label}_frames": value for label, value in counts.items()},
        **{f"{label}_fraction": value/n for label, value in counts.items()})
    for region in REGIONS:
        component, edge = region.split("_")
        delay = config["delay_ms"] if component == "echo" else 0
        boundary = ACTIVE_MS[0 if edge == "start" else 1] + delay
        low, high = ((boundary, boundary+EDGE_MS) if edge == "start"
            else (boundary-EDGE_MS, boundary))
        eligible = [item for item in trace if item[component+"_active"]
            and low <= item["time_ms"] <= high]
        supported, exclusive, contrasts = [], [], []
        for item in eligible:
            matching = [peak[1] for peak, labels in zip(item["candidates"],
                item["generator_matches"]) if component in labels]
            if matching:
                supported.append(item)
                contrasts.append(max(matching))
            if [component] in item["generator_matches"]:
                exclusive.append(item)
        denominator = len(eligible)
        result[region+"_json"] = compact(dict(expected_frames=denominator,
            supported_frames=len(supported), exclusive_frames=len(exclusive),
            shared_only_frames=len(supported)-len(exclusive),
            supported_fraction=len(supported)/denominator if denominator else None,
            exclusive_fraction=len(exclusive)/denominator if denominator else None,
            median_contrast_db=float(np.median(contrasts)) if contrasts else None,
            boundary_ms=boundary if denominator else None,
            first_support_offset_ms=supported[0]["time_ms"]-boundary if supported else None,
            last_support_offset_ms=supported[-1]["time_ms"]-boundary if supported else None))
    result["trace_json"] = compact(trace)
    return result


def run_suite():
    rows = []
    for config in configurations():
        signals = synthesize(config)
        times, freqs, magnitude = spectrogram(signals["signal"])
        observed = core.candidates(freqs, magnitude)
        maps = [spectrogram(signals[key])[2] for key in ("original", "echo")]
        clean = spectrogram(signals["original"]+signals["echo"])[2]
        ao, ae = active(times, config)
        rows.append({**config, "config_sha256": digest(compact(config).encode()),
            **{key+"_sha256": array_digest(signals[key])
                for key in ("signal", "original", "echo", "noise")},
            "stft_sha256": array_digest(magnitude),
            "observations_sha256": digest(compact(observed).encode()),
            **overlap_metrics(*maps, clean, ao & ae), **evaluate(times, observed, config)})
    return rows


def zero_delay_witnesses():
    """Measure single-envelope equivalence; tolerance covers rounding, not noise."""
    witnesses = []
    for decay in DECAYS_MS:
        config = dict(delay_ms=0.0, decay_ms=decay, echo_gain=ECHO_GAIN, seed=SEEDS[0])
        scene = synthesize(config)
        modulation = 1 + ECHO_GAIN*np.exp(-np.maximum(scene["times_ms"]-ACTIVE_MS[0], 0)/decay)
        single = scene["original"]*modulation + scene["noise"]
        residual = float(np.linalg.norm(scene["signal"]-single)/np.linalg.norm(scene["signal"]))
        core.require(residual <= 1e-14, "zero-delay equivalence witness failed")
        witnesses.append(dict(decay_ms=decay, relative_l2_residual=residual,
            equivalence_tolerance=1e-14, signal_sha256=array_digest(scene["signal"]),
            single_source_sha256=array_digest(single),
            interpretation="Echo + original is equivalent to one amplitude-modulated chirp."))
    return witnesses


def descriptive_groups(rows):
    result = []
    keys = ("family", "delay_ms", "decay_ms")
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in keys), []).append(row)
    for identity, subset in groups.items():
        metrics = {}
        region_metrics = {region+"_"+kind: (region+"_json", field)
            for region in REGIONS for kind, field in
            (("support_fraction", "supported_fraction"), ("exclusive_fraction", "exclusive_fraction"))}
        for key in ("tf_power_overlap", "tf_mask_iou", "echo_to_original_band_energy_ratio",
                "pair_unresolved_fraction", "both_unresolved_fraction", *region_metrics):
            values = [(json.loads(r[region_metrics[key][0]])[region_metrics[key][1]]
                if key in region_metrics else r[key]) for r in subset]
            finite = [v for v in values if v is not None]
            metrics[key] = dict(defined_seeds=len(finite), mean=float(np.mean(finite)) if finite else None,
                seed_min=min(finite) if finite else None, seed_max=max(finite) if finite else None,
                seed_sd=float(np.std(finite, ddof=1)) if len(finite) > 1 else None)
        result.append(dict(zip(keys, identity),
            seeds=[r["seed"] for r in subset], metrics=metrics))
    return result


def csv_text(rows):
    return core.csv_text(rows, COLUMNS)


def analyze(project):
    provenance, vetted = core.validate_sources(project)
    rows = run_suite()
    witnesses = zero_delay_witnesses()
    for rel, fingerprint in sorted(vetted.items()):
        core.require(core.sha256(core.checked_path(project, rel)) == fingerprint,
            "source metadata changed during synthetic analysis")
    table = csv_text(rows)
    summary = dict(schema_version=1, status="p43n_echo_separation_descriptive_only",
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
            "real_wav_opened", "original_annotations_opened", "review_modified",
            "production_detector_imported_or_executed", "automatic_waveform_correction"), False),
        provenance=provenance, synthetic_cases=len(rows), result_rows=len(rows),
        no_echo_controls=sum(r["family"] == "no_echo_control" for r in rows),
        results_csv="echo_separation.csv", results_csv_sha256=digest(table.encode()),
        unresolved_echo_original_ambiguity=any(r["pair_unresolved_frames"] > 0 for r in rows),
        acoustic_source_identity="not_inferred_even_when_two_generator_ridges_are_resolved",
        zero_delay_single_source_witnesses=witnesses, descriptive_groups=descriptive_groups(rows),
        method=dict(seeds=SEEDS, rng="numpy.Generator(PCG64)", numpy_version=np.__version__,
            python_version=platform.python_version(), sample_rate_hz=SR, duration_ms=DURATION_MS,
            delay_grid_ms=DELAYS_MS, amplitude_decay_grid_ms=DECAYS_MS,
            echo_gain_at_copied_onset=ECHO_GAIN, original_amplitude=AMPLITUDE,
            noise_sd=NOISE_SD, paired_noise_across_conditions=True,
            original_active_ms=ACTIVE_MS, taper_ms=TAPER_MS, edge_window_ms=EDGE_MS,
            original_frequency_khz="50 - 0.8*(t_ms-14)",
            phase_cycles="50*x - 0.8*x*x/2; x=t_ms-14",
            echo="0.65*exp(-max(t_ms-delay_ms-4,0)/tau_ms)*original(t_ms-delay_ms)",
            delay_implementation="analytic fractional samples",
            echo_phase="coherent copy; no independent phase",
            fft_size=FFT_SIZE, hop_samples=HOP, window="symmetric numpy.hanning", padding=False,
            fft_bin_khz=SR/FFT_SIZE/1000, window_duration_ms=1000*FFT_SIZE/SR,
            hop_ms=1000*HOP/SR, band_khz=BAND_KHZ,
            candidate_contrast_db=core.CONTRAST_DB, maximum_candidates=core.MAX_CANDIDATES,
            candidate_minimum_separation_bins=core.MIN_SEPARATION_BINS,
            candidate_frequency="3-bin log-parabolic positive local maxima",
            representative_ridge="brightest/frame; no linking/correction",
            peak_tie_break="lower bin first", generator_matching_tolerance_khz=MATCH_KHZ,
            candidate_extraction_uses_generator_truth=False,
            tf_overlap="sum(min(P_original/sum(P_original), P_echo/sum(P_echo))); full band/time",
            tf_mask_relative_component_power=MASK_RELATIVE_POWER,
            tf_mask_iou="intersection/union cells; each component's global peak",
            echo_to_original_band_energy_ratio="sum(P_echo)/sum(P_original); noise-free STFT band",
            coactive_spectral_overlap="mean normalized-power intersection/coactive centre frame",
            interference="(sum(P_clean_mix)-sum(P_original)-sum(P_echo))/(sum(P_original)+sum(P_echo))",
            pair_resolved="coactive centre frame: original-exclusive AND echo-exclusive peaks",
            pair_unresolved_denominator="coactive centre frames, including missing/weak peaks",
            label_fraction_denominator="all unpadded STFT frames, including background",
            support="any candidate near active generator; shared included",
            support_denominator="active edge-window centre frames per component",
            support_offsets="first/last matching centre minus boundary, within edge window",
            component_overlap_uses_noise_free_generator_arrays=True,
            absent_echo_metrics="null overlaps/fractions, zero echo support denominators",
            hash_encoding="LE float64 C arrays; sorted compact JSON; UTF-8 LF CSV",
            calibration_used_for_synthesis_or_tuning=False),
        uncertainty=dict(type="descriptive seed min/max/sample SD only; no confidence intervals",
            seeds_per_condition=len(SEEDS), independent_trials=False,
            reason="Paired seeds/conditions and overlapping frames are correlated.",
            scope="Fixed-grid noise sensitivity; no population/propagation/biological uncertainty."),
        limits=[
            "SYNTHETIC ONLY: no V4 performance, real echo detection, recall, correction or promotion claim.",
            "One copy decays across the chirp, not a reverberant impulse-response tail.",
            "Fixed delay/decay/gain/phase/slope/taper/band/window/noise and three seeds.",
            "Zero delay equals a changed single-chirp envelope (measured witnesses); no inversion/correction run.",
            "Near-zero delay can share one peak; shared support NEVER identifies original/echo.",
            "Arbitrarily weak co-located echoes inherit original support; inspect exclusive support.",
            "Unresolved includes weak/missing echoes and merged ridges; not a posterior probability.",
            "Two resolved tracks cannot distinguish reflection from independent sources.",
            "Oracle component overlap is NOT separation recovered from the mixture.",
            "Normalized overlap/masks ignore attenuation; support measures noisy observability.",
            "Separate start/end centre-frame supports use tolerances; offsets are not boundary estimates.",
            "Hann leakage, within-window sweep, pruning, contrast and match tolerance affect ambiguity.",
            "Analytic fractional delays avoid interpolation error; no room response/Doppler/clipping/quantisation.",
            "Helpers verify frozen metadata hashes/membership; acoustic content hashes NOT verified.",
            "Manifest consistency is not signed authenticity; human decisions are mutable snapshots.",
        ])
    return summary, table


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path,
        help="external frozen P4.3b project; default: laboratory .venv sibling data tree")
    parser.add_argument("--output", type=Path, required=True, help="NEW external report directory")
    args = parser.parse_args(argv)
    project, output = core.validate_locations(
        args.project if args.project is not None else core.default_project(), args.output)
    summary, table = analyze(project)
    core.validate_locations(project, output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "echo_separation.csv").write_text(table, encoding="utf-8", newline="")
    (output / "summary.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print("P43N_ECHO_SEPARATION: " + compact({key: summary[key]
        for key in ("status", "synthetic_cases", "result_rows")}), flush=True)


if __name__ == "__main__":
    main()
