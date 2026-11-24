"""P4.3l: synthetic-only, descriptive stress tests of illustrative ridge choice.

Run: python -B -m scripts.p43l_synthetic_decoys --project EXTERNAL_P43B --output NEW_EXTERNAL
Without --project, use the frozen export beside the laboratory's .venv installation.
Reads frozen metadata and decisions, NEVER WAV/annotation contents, even for
hashing. No production detector imports. NumPy required; all parameters fixed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from scripts.p43a_review_audit import require, sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, REVIEW_CASES, REVIEW_RUN, canonical_flags, latest_decisions,
    read_csv, safe_project_path, validate_report_input,
)

SOURCE_ROOT = Path(__file__).resolve().parents[1]
IMMUTABLE_FILES = {"review_cases.json", "duration_p42g.analyser.csv",
    "analyser_workspace/manifest.csv"} | {
    f"cases/{key}.json" for key in REVIEW_CASES}
MANIFEST_COLUMNS = ("partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256")
SEEDS = (20261125, 20261126, 20261127)
SR = 384000
DURATION_MS = 40.0
FFT_SIZE = 1024
HOP = 128
BAND_KHZ = (20.0, 150.0)
EVALUATION_MS = (5.5, 22.5)
ACTIVE_MS = (4.0, 24.0)
TAPER_MS = 1.0
TARGET_AMPLITUDE = 0.6
NOISE_SD = 0.02
CONTRAST_DB = 12.0
MAX_CANDIDATES = 8
MIN_SEPARATION_BINS = 3
CONTINUITY_DB_PER_KHZ2 = 2.0
MATCH_KHZ = 0.75
CHOOSERS = ("frame_peak", "continuity_dp")
SWEEPS = (
    ("harmonic_gain", (0.0, 0.35, 0.7, 1.0, 1.5, 2.0)),
    ("echo_gain", (0.0, 0.35, 0.7, 1.0, 1.5, 2.0)),
    ("echo_delay_ms", (0.5, 1.0, 2.0, 4.0, 6.0)),
    ("crossing_gain", (0.0, 0.35, 0.7, 1.0, 1.5, 2.0)),
    ("tone_gain", (0.0, 0.35, 0.7, 1.0, 1.5, 2.0)),
)
LABELS = ("target", "decoy", "ambiguous", "off_ridge", "unknown")
COLUMNS = (
    "case_id", "sweep", "feature_value", "seed", "parameters_json", "config_sha256",
    "signal_sha256", "stft_sha256", "chooser", "selected_path_sha256", "frames",
    *tuple(f"{label}_frames" for label in LABELS),
    *tuple(f"{label}_fraction" for label in LABELS),
    "target_near_fraction", "median_target_error_khz", "p95_target_error_khz",
    "max_target_error_khz", "identity_switches", "longest_target_run",
    "decoy_counts_json", "frame_trace_json",
)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value):
    return hashlib.sha256(value).hexdigest()


def _array_hash(value):
    return _hash(np.asarray(value, dtype="<f8").tobytes(order="C"))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(
        c in "0123456789abcdef" for c in value)


def checked_path(project, rel):
    require(isinstance(rel, str) and "\\" not in rel,
        "unknown source file or backslash path")
    target = safe_project_path(project, rel)
    require(target == project / rel, "redirected source path")
    return target


def validate_locations(project, output):
    project, output = Path(project).resolve(), Path(output).resolve()
    require(not project.is_relative_to(SOURCE_ROOT) and not SOURCE_ROOT.is_relative_to(project),
        "project must be an external frozen calibration review")
    require(not output.exists() and not output.is_relative_to(SOURCE_ROOT)
        and not SOURCE_ROOT.is_relative_to(output) and not output.is_relative_to(project)
        and not project.is_relative_to(output),
        "output must be a NEW external directory disjoint from project and checkout")
    return project, output


def default_project():
    """Locate the runner export without its scrubbed BATLAB environment."""
    venv = Path(sys.prefix).resolve()
    require(venv.name == ".venv", "outside laboratory .venv; supply --project explicitly")
    return (venv.parent.parent.parent / "Python-data" / "lab-scientific-experiments"
        / ("p43b-positive-paired-review-" + REVIEW_RUN))


def validate_sources(project):
    """Check metadata/membership; acoustic digests remain unverified declarations."""
    require(project.is_dir() and project.name == "p43b-positive-paired-review-" + REVIEW_RUN,
        "only the frozen P4.3b calibration review is permitted")
    index_path = checked_path(project, "review_manifest.json")
    index_hash = sha256(index_path)
    index = _load_json(index_path)
    require(isinstance(index, dict), "invalid frozen review index")
    hashes = index.get("files")
    require(isinstance(hashes, dict) and set(hashes) == IMMUTABLE_FILES,
        "unknown or missing immutable source files")
    require(all(_digest(value) for value in hashes.values()), "invalid frozen hash")
    vetted = {"review_manifest.json": index_hash, **hashes}
    for rel, digest in sorted(vetted.items()):
        path = checked_path(project, rel)
        require(path.is_file() and sha256(path) == digest, "frozen metadata hash changed")
        if rel.endswith(".json"):
            _load_json(path)
    manifest = read_csv(project / "analyser_workspace/manifest.csv", MANIFEST_COLUMNS)
    require(len(manifest) == 5, "expected five frozen calibration recordings")
    declared, seen = [], set()
    for row in manifest:
        require(row["partition"] == "calibration", "non-calibration source")
        for field, prefix, suffix, fingerprint in (
            ("dataset_wav", "calibration/wav/", ".wav", "wav_sha256"),
            ("dataset_json", "calibration/annotations/", ".json", "json_sha256"),
        ):
            rel = row[field]
            require(rel.startswith(prefix) and rel.endswith(suffix)
                and _digest(row[fingerprint]), "unknown calibration source file")
            path = checked_path(project, "analyser_workspace/" + rel)
            require(path.is_file() and rel not in seen, "missing/duplicate declared source")
            seen.add(rel)
        declared.append({key: row[key] for key in MANIFEST_COLUMNS})
    # Existence checks only; no acoustic content reads.
    cases, wavs = validate_report_input(project)
    by_wav = {row["dataset_wav"]: row for row in manifest}
    queue = read_csv(project / "duration_p42g.analyser.csv",
        ("case_id", "partition", "chirp_id", "wav", "annotation"))
    require(all(row["annotation"] == by_wav[row["wav"]]["dataset_json"] for row in queue),
        "unknown queue annotation source")
    decision_path = checked_path(project, "human_decisions.csv")
    vetted["human_decisions.csv"] = sha256(decision_path)
    decisions = latest_decisions(read_csv(decision_path, BASE_COLUMNS), cases)
    flags = {key: canonical_flags(row.get("v4_tracking_status"),
        row.get("v4_tracking_flags"), row.get("v4_tracking_other"))
        for key, row in decisions.items()}
    start_flags = sorted(key for key, labels in flags.items() if "freq_start" in labels)
    require(len(start_flags) == 12, "expected twelve frozen human freq_start flags")
    provenance = {
        "review_run": REVIEW_RUN, "review_cases": len(cases),
        "source_calibration_wavs": len(wavs), "human_start_flags": len(start_flags),
        "case_ids": sorted(cases), "human_start_flag_case_ids": start_flags,
        "recording_membership": {wav: sorted(keys) for wav, keys in sorted(wavs.items())},
        "validated_metadata_sha256": dict(sorted(vetted.items())),
        "declared_acoustic_sources_not_opened": declared,
        "acoustic_content_hashes_verified": False,
        "calibration_used_for_synthesis_or_tuning": False,
    }
    return provenance, vetted


def base_parameters():
    return dict(harmonic_gain=0.0, echo_gain=0.0, echo_delay_ms=4.0,
        crossing_gain=0.0, tone_gain=0.0)


def configurations():
    """Paired seeds; one feature varies per sweep."""
    for sweep, levels in SWEEPS:
        for index, value in enumerate(levels):
            for seed in SEEDS:
                params = base_parameters()
                if sweep == "echo_delay_ms":
                    params["echo_gain"] = 1.5
                params[sweep] = value
                yield {"case_id": f"{sweep}_{index:02d}_s{seed}", "sweep": sweep,
                    "feature_value": value, "seed": seed, "parameters": params}


def target_frequency(ms):
    return 50.0 - 0.8 * (np.asarray(ms) - 14.0)


def components(params):
    result = [{"name": "target", "gain": 1.0, "f_at_14": 50.0,
        "slope": -0.8, "delay": 0.0, "active": ACTIVE_MS}]
    definitions = (
        ("harmonic", "harmonic_gain", 100.0, -1.6, 0.0, ACTIVE_MS),
        ("echo", "echo_gain", 50.0, -0.8, params["echo_delay_ms"], ACTIVE_MS),
        ("crossing_up_early", "crossing_gain", 58.0, 1.2, 0.0, ACTIVE_MS),
        ("crossing_up_late", "crossing_gain", 44.0, 0.7, 0.0, ACTIVE_MS),
        ("narrowband", "tone_gain", 50.0, 0.0, 0.0, (0.0, DURATION_MS)),
    )
    for name, field, frequency, slope, delay, active in definitions:
        if params[field] > 0:
            result.append({"name": name, "gain": params[field], "f_at_14": frequency,
                "slope": slope, "delay": delay, "active": active})
    return result


def synthesize(config):
    """Analytic chirps + seeded Gaussian noise; unclipped floats."""
    ms = np.arange(round(SR * DURATION_MS / 1000), dtype=float) / SR * 1000
    y = np.random.Generator(np.random.PCG64(config["seed"])).normal(0.0, NOISE_SD, len(ms))
    for component in components(config["parameters"]):
        shifted = ms - component["delay"]
        x = shifted - 14.0
        phase = 2 * np.pi * (component["f_at_14"] * x + 0.5 * component["slope"] * x*x)
        start, end = component["active"]
        edge = np.minimum(shifted - start, end - shifted)
        envelope = 0.5 - 0.5 * np.cos(np.pi * np.clip(edge / TAPER_MS, 0, 1))
        y += TARGET_AMPLITUDE * component["gain"] * envelope * np.sin(phase)
    return y


def spectrogram(y):
    require(np.ndim(y) == 1 and len(y) == round(SR * DURATION_MS / 1000)
        and np.all(np.isfinite(y)), "invalid synthetic signal")
    starts = np.arange(0, len(y) - FFT_SIZE + 1, HOP)
    window = np.hanning(FFT_SIZE)
    frames = y[starts[:, None] + np.arange(FFT_SIZE)] * window
    magnitude = np.abs(np.fft.rfft(frames, axis=1))
    freqs = np.fft.rfftfreq(FFT_SIZE, 1 / SR) / 1000
    # Symmetric Hann centre: (N-1)/2.
    times = (starts + (FFT_SIZE - 1) / 2) / SR * 1000
    use_times = (times >= EVALUATION_MS[0]) & (times <= EVALUATION_MS[1])
    use_band = (freqs >= BAND_KHZ[0]) & (freqs <= BAND_KHZ[1])
    return times[use_times], freqs[use_band], magnitude[use_times][:, use_band]


def candidates(freqs, magnitude):
    """Observed maxima only; no truth access."""
    require(magnitude.ndim == 2 and magnitude.shape[1] == len(freqs)
        and len(freqs) >= 5 and np.all(np.isfinite(magnitude))
        and np.all(magnitude >= 0), "invalid synthetic spectrogram")
    result = []
    for column in magnitude:
        floor = max(float(np.median(column)), 1e-12)
        peaks = [k for k in range(1, len(column)-1)
            if column[k] > column[k-1] and column[k] >= column[k+1]
            and 20*np.log10(max(float(column[k]), 1e-12)/floor) >= CONTRAST_DB]
        # Deterministic tie break: lower bin first.
        peaks.sort(key=lambda k: (-float(column[k]), k))
        selected = []
        bins = []
        for k in peaks:
            if any(abs(k - previous) < MIN_SEPARATION_BINS for previous in bins):
                continue
            a, b, c = np.log(np.maximum(column[k-1:k+2], 1e-12))
            denom = float(a - 2*b + c)
            offset = float(0.5*(a-c)/denom) if denom < -1e-12 else 0.0
            offset = float(np.clip(offset, -0.5, 0.5))
            frequency = float(freqs[k] + offset*(freqs[1]-freqs[0]))
            selected.append((frequency, float(20*np.log10(column[k]/floor))))
            bins.append(k)
            if len(selected) == MAX_CANDIDATES:
                break
        result.append(selected)
    return result


def choose_ridge(observed, method):
    require(method in CHOOSERS, "unknown illustrative chooser")
    if method == "frame_peak":
        return [frame[0][0] if frame else None for frame in observed]
    # Blind DP: sum(relative peak dB) - lambda*sum(delta_frequency_kHz**2).
    path = [None] * len(observed)
    start = 0
    while start < len(observed):
        if not observed[start]:
            start += 1
            continue
        end = start
        costs, parents = [], []
        while end < len(observed) and observed[end]:
            freqs = np.array([item[0] for item in observed[end]])
            emissions = np.array([item[1] for item in observed[end]])
            emissions -= emissions.max()
            if end == start:
                costs.append(emissions)
                parents.append(None)
            else:
                previous = np.array([item[0] for item in observed[end-1]])
                scores = costs[-1][:, None] - CONTINUITY_DB_PER_KHZ2 * (
                    previous[:, None] - freqs[None, :])**2
                parent = np.argmax(scores, axis=0)
                parents.append(parent)
                costs.append(emissions + scores[parent, np.arange(len(freqs))])
            end += 1
        selected = int(np.argmax(costs[-1]))
        for frame in range(end-1, start-1, -1):
            path[frame] = observed[frame][selected][0]
            if frame > start:
                selected = int(parents[frame-start][selected])
        start = end
    return path


def evaluate(times, path, params):
    """Evaluate blind choices; truth overlaps stay ambiguous."""
    require(len(times) == len(path) and len(times) > 0, "invalid evaluation grid")
    counts = Counter({label: 0 for label in LABELS})
    decoy_counts, trace, errors = Counter(), [], []
    switches, run, longest, previous = 0, 0, 0, None
    truth = components(params)
    for time, selected in zip(times, path):
        matches = []
        if selected is not None:
            require(np.isfinite(selected), "invalid selected frequency")
            errors.append(abs(float(selected) - float(target_frequency(time))))
            for component in truth:
                at = float(time) - component["delay"]
                if component["active"][0] <= at <= component["active"][1]:
                    frequency = component["f_at_14"] + component["slope"]*(at - 14.0)
                    if abs(selected - frequency) <= MATCH_KHZ:
                        matches.append(component["name"])
        if selected is None:
            label = "unknown"
        elif len(matches) > 1:
            label = "ambiguous"
        elif matches == ["target"]:
            label = "target"
        elif matches:
            label = "decoy"
            decoy_counts[matches[0]] += 1
        else:
            label = "off_ridge"
        counts[label] += 1
        identity = matches[0] if len(matches) == 1 else None
        if identity is not None and previous is not None and identity != previous:
            switches += 1
        previous = identity  # do not bridge an ambiguity or an unknown gap
        run = run + 1 if label == "target" else 0
        longest = max(longest, run)
        trace.append({"time_ms": float(time),
            "selected_khz": None if selected is None else float(selected),
            "label": label, "matches": matches})
    n = len(times)
    require(sum(counts.values()) == n, "synthetic denominator mismatch")
    return {
        "frames": n, **{f"{label}_frames": counts[label] for label in LABELS},
        **{f"{label}_fraction": counts[label]/n for label in LABELS},
        "target_near_fraction": sum("target" in item["matches"] for item in trace)/n,
        "median_target_error_khz": float(np.median(errors)) if errors else None,
        "p95_target_error_khz": float(np.percentile(errors, 95)) if errors else None,
        "max_target_error_khz": max(errors) if errors else None,
        "identity_switches": switches, "longest_target_run": longest,
        "decoy_counts_json": _json(dict(sorted(decoy_counts.items()))),
        "frame_trace_json": _json(trace),
    }


def run_suite():
    rows = []
    for config in configurations():
        y = synthesize(config)
        times, freqs, magnitude = spectrogram(y)
        observed = candidates(freqs, magnitude)
        shared = {key: config[key] for key in ("case_id", "sweep", "feature_value", "seed")}
        shared.update(parameters_json=_json(config["parameters"]),
            config_sha256=_hash(_json(config).encode()), signal_sha256=_array_hash(y),
            stft_sha256=_array_hash(magnitude))
        for chooser in CHOOSERS:
            path = choose_ridge(observed, chooser)
            rows.append({**shared, "chooser": chooser,
                "selected_path_sha256": _hash(_json(path).encode()),
                **evaluate(times, path, config["parameters"])})
    return rows


def csv_text(rows, columns=COLUMNS):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="raise", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def analyze(project):
    provenance, vetted = validate_sources(project)
    rows = run_suite()
    # Check all metadata again before publishing any result.
    for rel, digest in sorted(vetted.items()):
        require(sha256(checked_path(project, rel)) == digest,
            "source metadata changed during synthetic analysis")
    table = csv_text(rows)
    totals = []
    for sweep, _ in SWEEPS:
        for chooser in CHOOSERS:
            subset = [row for row in rows if row["sweep"] == sweep and row["chooser"] == chooser]
            totals.append({"sweep": sweep, "chooser": chooser, "rows": len(subset),
                "frames": sum(row["frames"] for row in subset),
                **{f"{label}_frames": sum(row[f"{label}_frames"] for row in subset)
                for label in LABELS}})
    summary = {
        "schema_version": 1, "status": "p43l_synthetic_decoys_descriptive_only",
        **dict.fromkeys(("p3_opened", "v4_modified", "scientific_merge_authorized",
        "real_wav_opened", "original_annotations_opened",
        "production_detector_imported_or_executed", "review_modified"), False),
        "provenance": provenance, "synthetic_cases": len(rows)//len(CHOOSERS),
        "result_rows": len(rows), "results_csv_sha256": _hash(table.encode("utf-8")),
        "counts_by_sweep_and_chooser": totals,
        "method": {
        "seeds": SEEDS, "rng": "numpy.Generator(PCG64)", "numpy_version": np.__version__,
        "sample_rate_hz": SR, "duration_ms": DURATION_MS,
        "active_target_ms": ACTIVE_MS, "cosine_edge_taper_ms": TAPER_MS,
        "target_amplitude": TARGET_AMPLITUDE, "gaussian_noise_sd": NOISE_SD,
        "target_frequency_khz": "50 - 0.8 * (t_ms - 14)",
        "component_phase_radians": "2*pi*(f_at_14*x + slope*x*x/2); x=t_ms-delay-14",
        "components_for_all_features_at_unity": components({
        key: value if key == "echo_delay_ms" else 1.0
        for key, value in base_parameters().items()}),
        "sweeps": dict(SWEEPS), "paired_noise_across_levels": True,
        "one_feature_at_a_time": True, "echo_delay_sweep_fixed_gain": 1.5,
        "default_echo_delay_ms": 4.0, "parameter_selection": False,
        "fft_size": FFT_SIZE, "hop_samples": HOP, "window": "numpy.hanning symmetric",
        "padding": False, "analysis_band_khz": BAND_KHZ,
        "evaluation_ms": EVALUATION_MS, "match_tolerance_khz": MATCH_KHZ,
        "contrast_db_above_band_median": CONTRAST_DB,
        "maximum_candidates_per_frame": MAX_CANDIDATES,
        "minimum_peak_separation_bins": MIN_SEPARATION_BINS,
        "peak_frequency": "three-bin log-parabolic interpolation",
        "choosers": CHOOSERS, "continuity_penalty_db_per_khz_squared": CONTINUITY_DB_PER_KHZ2,
        "continuity_objective": "sum(relative peak dB) - lambda * sum(delta kHz squared)",
        "continuity_gaps": "restart at empty candidate frames; no interpolation",
        "choice_uses_truth": False, "fractions_denominator": "all evaluation frames including unknown",
        "error_quantiles_denominator": "frames with a selected ridge, including decoys and ambiguity",
        "identity_switches": "adjacent frames with distinct uniquely matched component names",
        "hash_encoding": "arrays little-endian float64 C order; JSON sorted compact; CSV UTF-8 LF",
        },
        "limits": [
        "Illustrative synthetic choosers: this does not test the actual V4 detector.",
        "No V4 accuracy/recall/false-positive-rate, tuning or promotion claim.",
        "Fundamental identity stipulated, not inferred from brightness/continuity.",
        "Echoes share target slope; orientation cannot identify sources.",
        "Multiple matches ambiguous; absent peaks unknown; unmatched off_ridge.",
        "Crossing_gain scales two chirps together; no stress-family interactions tested.",
        "Exact echoes, fixed phases; no reverb, Doppler or biological realism.",
        "One linear descending target, one sample rate, three paired noise seeds.",
        "Overlapping frames/paired seeds are correlated, not independent trials.",
        "FFT resolution, pruning, tolerance and continuity penalty limit results.",
        "Float signals: no ADC clipping/quantisation, even above unit amplitude.",
        "Exact hashes need matching numerical environments (FFT/NumPy versions).",
        "Metadata hashes/membership verified; acoustic content hashes unverified.",
        "Manifest hashes check consistency, not independently signed provenance.",
        "Calibration metadata/flags: provenance only; no synthesis/tuning use.",
        ],
    }
    return summary, table


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path,
        help="frozen P4.3b export; default: laboratory .venv sibling data tree")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    project, output = validate_locations(
        args.project if args.project is not None else default_project(), args.output)
    summary, table = analyze(project)
    validate_locations(project, output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "synthetic_decoys.csv").write_text(table, encoding="utf-8", newline="")
    (output / "summary.json").write_text(
        json.dumps(summary, sort_keys=True, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    print("P43L_SYNTHETIC_DECOYS: " + _json({
        "status": summary["status"], "synthetic_cases": summary["synthetic_cases"],
        "result_rows": summary["result_rows"]}), flush=True)


if __name__ == "__main__":
    main()
