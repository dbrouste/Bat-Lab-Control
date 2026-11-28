"""P4.5b source-only trajectory descriptors; no filesystem or detector access."""
import math
from statistics import median


def trajectory_features(points):
    """Input pairs (seconds, Hz); no extrapolation or inferred missing values."""
    if points is None:
        return dict.fromkeys(("duration_ms", "bandwidth_khz", "slope_khz_per_ms",
                              "median_abs_curvature_khz_per_ms2", "max_gap_ms"))
    rows = [(float(t), float(f)) for t, f in points]
    if len(rows) < 2 or any(not math.isfinite(t) or not math.isfinite(f)
                            or f < 0 for t, f in rows):
        raise ValueError("invalid trajectory")
    gaps = [(b[0] - a[0]) * 1000 for a, b in zip(rows, rows[1:])]
    if any(g <= 0 for g in gaps):
        raise ValueError("non-increasing trajectory time")
    slopes = [(b[1] - a[1]) / 1000 / g
              for a, b, g in zip(rows, rows[1:], gaps)]
    curvature = [abs(b-a) / ((g+h)/2)
                 for a,b,g,h in zip(slopes, slopes[1:], gaps, gaps[1:])]
    freqs = [f for _, f in rows]
    duration = sum(gaps)
    return {
        "duration_ms": duration,
        "bandwidth_khz": (max(freqs)-min(freqs))/1000,
        "slope_khz_per_ms": (freqs[-1]-freqs[0])/1000/duration,
        "median_abs_curvature_khz_per_ms2": median(curvature) if curvature else None,
        "max_gap_ms": max(gaps),
    }


def classify_event(coverage, candidate_index, tracked_reference_indices, track_state):
    """Never label unmatched candidates in partially annotated positives negative."""
    if type(candidate_index) is not int or candidate_index < 0:
        raise ValueError("invalid candidate index")
    if track_state not in ("tracked", "no_track", "unknown"):
        raise ValueError("invalid track state")
    if coverage == "exhaustive_no_chirp":
        if tracked_reference_indices:
            raise ValueError("negative record has reference matches")
        return "negative_event"
    if coverage == "partial_positive":
        if track_state == "tracked" and candidate_index in tracked_reference_indices:
            return "matched_positive_track"
        return "unknown_attribution"
    raise ValueError("record outside diagnostic scope")
