"""P4.3k: fixed, read-only local ridge orientation/curvature diagnostic.

Run with ``python -B -m scripts.p43k_ridge_orientation --project ... --output ...``.
External paths only; new output disjoint from the frozen P4.3b review.
Fit nine independent STFT peaks in a fixed vertical band, never steered
along the proposed trajectory. Compare slope and second derivative on
identical frame times. Brightness only gates observability. No P3 access.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from scripts.p43a_review_audit import require, sha256
from scripts.p43d_v4_review_report import (
    BASE_COLUMNS, REVIEW_CASES, REVIEW_RUN, canonical_flags, latest_decisions,
    read_csv, safe_project_path, validate_report_input,
)
from scripts.p43e_v4_start_geometry import _track, _interpolate
from scripts.p43f_v4_start_acoustic import (
    FFT_SIZE, HOP_SIZE, HALF_BAND_KHZ, _load_frozen_pair, _read_around_pair,
    spectrogram_window,
)
from scripts.p43i_v4_continuity import (
    REGIONS, SAMPLES_PER_REGION, MIN_CONTRAST_DB, longest_run, track_support,
)

SOURCE_ROOT = Path(__file__).resolve().parents[1]
PATCH_HALF_FRAMES = 4
SEARCH_HALF_BAND_KHZ = 8.0
ANALYSIS_BAND_KHZ = (20.0, 150.0)
COMPETING_PEAK_MARGIN_DB = 3.0
PEAK_SEPARATION_BINS = 3
MAX_FIT_RMS_BINS = 1.0
ANGLE_ERROR_DEG = 12.0
CURVATURE_ERROR_KHZ_MS2 = 2.0
ANGLE_SLOPE_SCALE_KHZ_MS = 1.0
MIN_PAIRED_OBSERVATIONS = 3
SUPPORT_DIFFERENCE = 0.25
SYNTHETIC_SEED = 20261125
IMMUTABLE_FILES = {
    "review_cases.json", "duration_p42g.analyser.csv",
    "analyser_workspace/manifest.csv",
} | {f"cases/{key}.json" for key in REVIEW_CASES}
MANIFEST_COLUMNS = (
    "partition", "dataset_wav", "dataset_json", "wav_sha256", "json_sha256",
)
METRICS = (
    "observed", "unknown", "orientation_supported_fraction",
    "curvature_supported_fraction", "joint_supported_fraction",
    "median_angle_error_deg", "median_curvature_error_khz_ms2",
    "unknown_reasons",
)
PAIRED_METRICS = (
    "paired_observed", "paired_joint_support_difference_v4_minus_manual",
    "paired_median_angle_error_difference_v4_minus_manual_deg",
    "paired_median_curvature_error_difference_v4_minus_manual_khz_ms2",
)
COLUMNS = (
    "case_id", "wav_group", "human_freq_start_flag", "sample_rate_hz",
    "interpretation", "manual_longest_joint_run", "v4_longest_joint_run",
) + tuple(f"{who}_{region}_{metric}" for region in REGIONS
          for who in ("manual", "v4") for metric in METRICS) + tuple(
    f"{region}_{metric}" for region in REGIONS for metric in PAIRED_METRICS
) + tuple(f"{who}_{region}_own_time_power_supported_fraction"
          for who in ("manual", "v4") for region in REGIONS)


def _checked_path(project, relative):
    """Confine to external review; reject symlink/junction redirection."""
    target = safe_project_path(project, relative)
    require(target == project / relative, "redirected source path")
    return target


def _digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def validate_sources(project):
    """Preflight references before existing helpers open them.

    Never follow historical source_wav/source_json or read GUI sidecars.
    """
    require(project.is_dir() and project.name ==
            "p43b-positive-paired-review-" + REVIEW_RUN,
            "only the frozen P4.3b calibration review is permitted")
    index_path = _checked_path(project, "review_manifest.json")
    index_hash = sha256(index_path)
    index = json.loads(index_path.read_text(encoding="utf-8-sig"))
    hashes = index.get("files")
    require(isinstance(hashes, dict) and set(hashes) == IMMUTABLE_FILES,
            "unknown or missing immutable source files")
    require(all(_digest(v) for v in hashes.values()), "invalid frozen hash")
    for relative in sorted(IMMUTABLE_FILES | {"human_decisions.csv"}):
        _checked_path(project, relative)
    manifest_path = project / "analyser_workspace/manifest.csv"
    require(sha256(manifest_path) == hashes["analyser_workspace/manifest.csv"],
            "frozen manifest hash changed")
    manifest = read_csv(manifest_path, MANIFEST_COLUMNS)
    require(len(manifest) == 5, "expected five frozen calibration WAVs")
    seen, sources = set(), {}
    vetted = dict(hashes, **{"review_manifest.json": index_hash})
    for row in manifest:
        require(row["partition"] == "calibration", "non-calibration source")
        for field, prefix, suffix, fingerprint in (
            ("dataset_wav", "calibration/wav/", ".wav", "wav_sha256"),
            ("dataset_json", "calibration/annotations/", ".json", "json_sha256"),
        ):
            relative = row[field]
            require(relative.startswith(prefix) and relative.endswith(suffix)
                    and "\\" not in relative and _digest(row[fingerprint]),
                    "unknown calibration source file")
            relative = "analyser_workspace/" + relative
            _checked_path(project, relative)
            require(relative not in seen, "duplicate calibration source file")
            seen.add(relative)
            sources[relative] = row[fingerprint]
    # Existing helpers validate hashes, membership, decisions and paired IDs.
    cases, wavs = validate_report_input(project)
    # Cohort membership must pass before any acoustic source is hashed/opened.
    for relative, digest in sources.items():
        require(sha256(_checked_path(project, relative)) == digest,
                "frozen calibration source hash changed")
    vetted.update(sources)
    decisions_hash = sha256(project / "human_decisions.csv")
    decisions = latest_decisions(
        read_csv(project / "human_decisions.csv", BASE_COLUMNS), cases)
    vetted["human_decisions.csv"] = decisions_hash
    flags = {key: canonical_flags(row.get("v4_tracking_status"),
             row.get("v4_tracking_flags"), row.get("v4_tracking_other"))
             for key, row in decisions.items()}
    require(sum("freq_start" in f for f in flags.values()) == 12,
            "expected twelve completed human freq_start flags")
    by_wav = {row["dataset_wav"]: row for row in manifest}
    require(set(wavs) == set(by_wav), "unexpected source WAV membership")
    pairs = {key: _load_frozen_pair(project, case, by_wav)
             for key, case in cases.items()}
    return cases, wavs, flags, pairs, vetted


def _median(values):
    return round(statistics.median(values), 6) if values else None


def _angle(slope):
    # Signed frequency-vs-time tangent, with an explicit physical axis scale.
    return math.degrees(math.atan(float(slope) / ANGLE_SLOPE_SCALE_KHZ_MS))


def ridge_observation(points, freq_hz, times, magnitude, time_ms):
    """Return measured local errors or (None, reason) for unknown evidence.

    Centre frequency locates the fixed band. All nine frames must be observed.
    """
    import numpy as np

    centre_f = _interpolate(points, time_ms)
    if centre_f is None:
        return None, "outside_track"
    time_s = time_ms / 1000
    if time_s < times[0] or time_s > times[-1]:
        return None, "outside_stft"
    centre = int(np.argmin(abs(times - time_s)))
    left, right = centre - PATCH_HALF_FRAMES, centre + PATCH_HALF_FRAMES + 1
    if left < 0 or right > len(times):
        return None, "outside_stft"
    patch_times = times[left:right] * 1000
    proposed = [_interpolate(points, float(t)) for t in patch_times]
    if any(value is None for value in proposed):
        return None, "outside_track"
    low, high = centre_f - SEARCH_HALF_BAND_KHZ, centre_f + SEARCH_HALF_BAND_KHZ
    band_low, band_high = ANALYSIS_BAND_KHZ
    if low < band_low or high > min(band_high, freq_hz[-1] / 1000):
        return None, "outside_band"
    band = np.flatnonzero((freq_hz / 1000 >= low) & (freq_hz / 1000 <= high))
    background = np.flatnonzero((freq_hz / 1000 >= band_low) &
                               (freq_hz / 1000 <= band_high))
    if len(band) < 5 or len(background) < 5:
        return None, "outside_band"
    df = float(freq_hz[1] - freq_hz[0]) / 1000
    peaks = []
    for frame in range(left, right):
        column = magnitude[:, frame]
        peak = int(band[int(np.argmax(column[band]))])
        if peak in (int(band[0]), int(band[-1])):
            return None, "edge_peak"
        amplitude = float(column[peak])
        floor = max(float(np.median(column[background])), 1e-12)
        if amplitude <= 1e-12 or 20 * math.log10(amplitude / floor) < MIN_CONTRAST_DB:
            return None, "low_contrast"
        # Distinct local maxima, excluding main-lobe bins.
        competitors = [int(k) for k in band[1:-1]
                       if abs(int(k) - peak) >= PEAK_SEPARATION_BINS
                       and column[k] > column[k-1] and column[k] >= column[k+1]]
        if competitors and 20 * math.log10(
                amplitude / max(float(max(column[competitors])), 1e-12)
        ) < COMPETING_PEAK_MARGIN_DB:
            return None, "ambiguous_peaks"
        # Log-parabolic sub-bin peak; no ridge smoothing.
        a, b, c = np.log(np.maximum(column[peak-1:peak+2], 1e-12))
        denominator = float(a - 2*b + c)
        offset = float(0.5 * (a-c) / denominator) if denominator < -1e-12 else 0.0
        if abs(offset) > 0.5:
            return None, "ambiguous_peaks"
        peaks.append(float(freq_hz[peak]) / 1000 + offset * df)
    x = patch_times - patch_times[PATCH_HALF_FRAMES]
    design = np.column_stack((np.ones(len(x)), x, 0.5*x*x))
    observed = np.linalg.lstsq(design, peaks, rcond=None)[0]
    drawn = np.linalg.lstsq(design, proposed, rcond=None)[0]
    residual = float(np.sqrt(np.mean((design @ observed - peaks)**2)))
    if residual > MAX_FIT_RMS_BINS * df:
        return None, "nonquadratic_patch"
    # A ridge away from the curve is an observed positional mismatch.
    centre_offset = float(observed[0] - drawn[0])
    angle_error = abs(_angle(observed[1]) - _angle(drawn[1]))
    curvature_error = abs(float(observed[2] - drawn[2]))
    position_ok = abs(centre_offset) <= HALF_BAND_KHZ
    orientation_ok = angle_error <= ANGLE_ERROR_DEG
    curvature_ok = curvature_error <= CURVATURE_ERROR_KHZ_MS2
    return {
        "observed_slope_khz_ms": float(observed[1]),
        "drawn_slope_khz_ms": float(drawn[1]),
        "observed_curvature_khz_ms2": float(observed[2]),
        "drawn_curvature_khz_ms2": float(drawn[2]),
        "centre_offset_khz": centre_offset, "fit_rms_khz": residual,
        "angle_error_deg": angle_error, "curvature_error_khz_ms2": curvature_error,
        "orientation_supported": orientation_ok, "curvature_supported": curvature_ok,
        "joint_supported": bool(position_ok and orientation_ok and curvature_ok),
    }, None


def _describe(observations, reasons):
    valid = [x for x in observations if x is not None]
    result = {"observed": len(valid), "unknown": len(observations) - len(valid),
              "unknown_reasons": json.dumps(dict(sorted(Counter(reasons).items())),
                                            separators=(",", ":"))}
    for kind in ("orientation", "curvature", "joint"):
        result[kind + "_supported_fraction"] = (
            round(sum(x[kind + "_supported"] for x in valid) / len(valid), 6)
            if valid else None)
    result["median_angle_error_deg"] = _median([x["angle_error_deg"] for x in valid])
    result["median_curvature_error_khz_ms2"] = _median([
        x["curvature_error_khz_ms2"] for x in valid])
    return result


def paired_orientation(manual, auto, freq_hz, times, magnitude):
    """Manual thirds, identical probe times; paired differences exclude missing."""
    import numpy as np

    require(len(freq_hz) >= 5 and len(times) >= 1
            and magnitude.shape == (len(freq_hz), len(times))
            and np.isfinite(freq_hz).all() and np.isfinite(times).all()
            and np.isfinite(magnitude).all() and (magnitude >= 0).all()
            and (np.diff(freq_hz) > 0).all() and (np.diff(times) > 0).all(),
            "invalid observed STFT")
    tracks = (_track(manual, "manual"), _track(auto, "v4"))
    duration = tracks[0][-1][0] - tracks[0][0][0]
    results, runs = {}, [[], []]
    for idx, region in enumerate(REGIONS):
        samples, reasons = [[], []], [[], []]
        for i in range(SAMPLES_PER_REGION):
            fraction = (idx + (i + 0.5) / SAMPLES_PER_REGION) / 3
            time_ms = tracks[0][0][0] + fraction * duration
            for j, points in enumerate(tracks):
                measured, reason = ridge_observation(points, freq_hz, times, magnitude, time_ms)
                samples[j].append(measured)
                if reason:
                    reasons[j].append(reason)
                runs[j].append(measured is not None and measured["joint_supported"])
        for j, who in enumerate(("manual", "v4")):
            results.update({f"{who}_{region}_{k}": v for k, v in
                            _describe(samples[j], reasons[j]).items()})
        paired = [(m, a) for m, a in zip(*samples) if m is not None and a is not None]
        results[f"{region}_paired_observed"] = len(paired)
        results[f"{region}_paired_joint_support_difference_v4_minus_manual"] = (
            round(sum(int(a["joint_supported"]) - int(m["joint_supported"])
                      for m, a in paired) / len(paired), 6) if paired else None)
        for metric, label in (("angle_error_deg", "angle_error_difference_v4_minus_manual_deg"),
                              ("curvature_error_khz_ms2",
                               "curvature_error_difference_v4_minus_manual_khz_ms2")):
            results[f"{region}_paired_median_{label}"] = _median([
                a[metric] - m[metric] for m, a in paired])
    results["manual_longest_joint_run"] = longest_run(runs[0])
    results["v4_longest_joint_run"] = longest_run(runs[1])
    delta = results["start_paired_joint_support_difference_v4_minus_manual"]
    if results["start_paired_observed"] < MIN_PAIRED_OBSERVATIONS:
        interpretation = "unresolved"
    elif delta >= SUPPORT_DIFFERENCE:
        interpretation = "v4_start_more_orientation_curvature_supported"
    elif delta <= -SUPPORT_DIFFERENCE:
        interpretation = "manual_start_more_orientation_curvature_supported"
    else:
        interpretation = "similar_start_orientation_curvature_support"
    results["interpretation"] = interpretation
    return results


def analyze(project):
    """Read vetted external copies only; return results without writing files."""
    import soundfile as sf

    project = Path(project).resolve()
    cases, wavs, flags, pairs, vetted = validate_sources(project)
    rows = []
    for group_index, wav in enumerate(sorted(wavs), 1):
        path = _checked_path(project, "analyser_workspace/" + wav)
        with sf.SoundFile(path, mode="r") as audio:
            for key in sorted(wavs[wav]):
                manual, auto = pairs[key]
                y, sr, origin = _read_around_pair(audio, manual, auto)
                freq, times, mag = spectrogram_window(y, sr, origin)
                evidence = paired_orientation(manual, auto, freq, times, mag)
                # P4.3i brightness context.
                for who, track in (("manual", manual), ("v4", auto)):
                    power, _ = track_support(track, freq, times, mag)
                    evidence.update({f"{who}_{r}_own_time_power_supported_fraction":
                                     power[r]["fraction"] for r in REGIONS})
                rows.append({"case_id": key, "wav_group": f"W{group_index:02d}",
                             "human_freq_start_flag": "freq_start" in flags[key],
                             "sample_rate_hz": sr, **evidence})
    require({r["case_id"] for r in rows} == set(cases) and len(rows) == 20,
            "frozen case cardinality changed")
    flagged = [r for r in rows if r["human_freq_start_flag"]]
    require(len(flagged) == 12 and len(wavs) == 5, "frozen cohort totals changed")
    # Detect concurrent source changes; reread only approved inputs.
    for relative, digest in sorted(vetted.items()):
        require(sha256(_checked_path(project, relative)) == digest,
                "source changed during read-only analysis")
    summary = {
        "schema_version": 1, "status": "p43k_orientation_descriptive_only",
        "review_cases": len(rows), "source_calibration_wavs": len(wavs),
        "human_start_flags": len(flagged),
        "decision_csv_sha256": vetted["human_decisions.csv"],
        "review_manifest_sha256": vetted["review_manifest.json"],
        "calibration_copy_manifest_sha256": vetted["analyser_workspace/manifest.csv"],
        "interpretations_among_flagged": dict(sorted(Counter(
            r["interpretation"] for r in flagged).items())),
        "anonymized_wav_clusters": [{"wav_group": f"W{i:02d}",
            "cases": len(wavs[wav]),
            "human_start_flags": sum("freq_start" in flags[k] for k in wavs[wav])}
            for i, wav in enumerate(sorted(wavs), 1)],
        "observation_totals": {f"{who}_{region}": {
            "observed": sum(r[f"{who}_{region}_observed"] for r in rows),
            "unknown": sum(r[f"{who}_{region}_unknown"] for r in rows)}
            for who in ("manual", "v4") for region in REGIONS},
        "method": {
            "stft_window": "hann", "fft_size": FFT_SIZE, "hop_samples": HOP_SIZE,
            "supported_sample_rate_hz": [300000, 2000000],
            "maximum_pair_audio_window_s": 2.0,
            "stft_boundary_padding": False, "patch_frames": 2*PATCH_HALF_FRAMES+1,
            "patch_duration_ms": "8 * 64 / sample_rate_hz * 1000 (centre span)",
            "samples_per_manual_time_third": SAMPLES_PER_REGION,
            "analysis_band_khz": ANALYSIS_BAND_KHZ,
            "fixed_vertical_search_half_band_khz": SEARCH_HALF_BAND_KHZ,
            "minimum_peak_contrast_db": MIN_CONTRAST_DB,
            "competing_peak_margin_db": COMPETING_PEAK_MARGIN_DB,
            "distinct_peak_minimum_separation_bins": PEAK_SEPARATION_BINS,
            "peak_estimate": "strongest bin, three-bin log-parabolic interpolation",
            "fit": "unweighted quadratic on actual frame times in ms, frequency in kHz",
            "maximum_quadratic_fit_rms_bins": MAX_FIT_RMS_BINS,
            "angle_slope_scale_khz_per_ms": ANGLE_SLOPE_SCALE_KHZ_MS,
            "maximum_tangent_angle_error_deg": ANGLE_ERROR_DEG,
            "maximum_second_derivative_error_khz_ms2": CURVATURE_ERROR_KHZ_MS2,
            "joint_support_maximum_centre_offset_khz": HALF_BAND_KHZ,
            "minimum_paired_start_observations": MIN_PAIRED_OBSERVATIONS,
            "descriptive_fraction_difference": SUPPORT_DIFFERENCE,
            "power_context": "P4.3i within each own track; not matched-time orientation",
            "fixed_before_analysis": True, "no_parameter_selection": True,
            "randomness_in_analysis": False, "synthetic_test_seed": SYNTHETIC_SEED,
        },
        "limits": [
            "Orientation/curvature support cannot distinguish a fundamental from a harmonic or echo.",
            "The 20 selected positives cluster in five calibration WAVs; no independent performance claim.",
            "No recall, false-positive rate, species inference, detector tuning or promotion was evaluated.",
            "The fixed band uses proposed centre frequency; competing/edge/weak peaks and incomplete patches remain unknown.",
            "Fast chirps leaving the 16 kHz band, crossings, unresolved ridges and nonquadratic bends can be unobservable.",
            "Second derivative is a local quadratic proxy in kHz/ms^2, not invariant geometric curvature; corners are scale dependent.",
            "STFT smearing and frequency resolution limit derivatives; overlapping patches are correlated, not independent trials.",
            "Fractions exclude unknowns; paired differences use only joint observations on manual time thirds.",
            "A supported orientation alone can occur at a frequency offset; joint support also requires local position and curvature.",
            "A similar result includes both unsupported; an unresolved result never means no defect.",
            "Fixed descriptive cutoffs have no calibrated error probability; human flags are strata, never adjudicated.",
            "Manifest hashes check the supplied frozen export, not an independently signed provenance authority.",
        ],
        "p3_opened": False, "v4_modified": False, "review_modified": False,
        "scientific_merge_authorized": False,
    }
    return summary, rows


def validate_locations(project, output):
    project, output = Path(project).resolve(), Path(output).resolve()
    require(not project.is_relative_to(SOURCE_ROOT)
            and not SOURCE_ROOT.is_relative_to(project),
            "project must be an external frozen calibration review")
    require(not output.exists() and not output.is_relative_to(SOURCE_ROOT)
            and not SOURCE_ROOT.is_relative_to(output)
            and not output.is_relative_to(project) and not project.is_relative_to(output),
            "output must be a NEW external directory disjoint from review and checkout")
    return project, output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    project, output = validate_locations(args.project, args.output)
    report, rows = analyze(project)
    output.mkdir(parents=True, exist_ok=False)
    (output / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8")
    with (output / "ridge_orientation.csv").open(
            "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    print("P43K_ORIENTATION: " + json.dumps({
        "status": report["status"], "cases": report["review_cases"],
        "wavs": report["source_calibration_wavs"],
        "human_start_flags": report["human_start_flags"],
    }, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
