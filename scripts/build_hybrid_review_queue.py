"""Build a small human review queue from pinned morphological experiment output.

Local-only CSVs with original WAV/JSON provenance, never edits the corpus.
This is NOT a .analyser.csv scientific review package.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path


def selected(row):
    if row["variant"] == "w1.33_nms6":
        return float(row["height_hz"]) >= 20000.0
    if row["variant"] == "w1.0_nms20":
        return float(row["peak_freq_hz"]) >= 100000.0
    return False


def main():
    if len(sys.argv) != 4:
        raise SystemExit("usage: build_hybrid_review_queue.py MORPHOLOGY_DIR HYBRID_DIR OUTPUT_DIR")
    morph = Path(sys.argv[1]).resolve()
    hybrid = Path(sys.argv[2]).resolve()
    output = Path(sys.argv[3]).resolve()
    if output.exists():
        raise ValueError("Refusing to replace existing review project")
    morphology = json.loads((morph / "summary.json").read_text(encoding="utf-8"))
    combined = json.loads((hybrid / "summary.json").read_text(encoding="utf-8"))
    if (
        morphology.get("checked_wavs") != 240 or
        morphology.get("positive_reference_total") != 493 or
        combined.get("checked_wavs") != 240 or
        combined.get("positive_reference_total") != 493 or
        morphology.get("lab_sha") != combined.get("lab_sha") or
        morphology.get("detector_sha") != combined.get("detector_sha") or
        combined["hybrid_proposals"]["combined_height20_freq100k"].get("recovered_references") != 22 or
        combined["hybrid_proposals"]["combined_height20_freq100k"].get("additional_negative_candidates") != 13
    ):
        raise ValueError("Cannot reproduce pinned hybrid review provenance")
    with (morph / "candidate_morphology_individual.csv").open(
        encoding="utf-8-sig", newline=""
    ) as source:
        rows = list(csv.DictReader(source))
    queue = []
    identities = set()
    counts = Counter()
    for row in rows:
        if not selected(row):
            continue
        group = row["cohort"]
        if group == "recovered_annotated_positive":
            label = "review_manually_annotated_chirp"
            chirp_key = str(row["chirp_id"])
            if not chirp_key:
                raise ValueError("Missing positive reference ID")
        elif group == "additional_no_chirp_candidate":
            label = "review_candidate_on_no_chirp_wav"
            chirp_key = ""
            if row["chirp_id"]:
                raise ValueError("Unexpected reference in negative recording")
        else:
            raise ValueError("Unknown morphological cohort")
        key = (group, row["dataset_wav"],
               chirp_key if chirp_key else
               row["time_mid_s"] + "|" + row["peak_freq_hz"] + "|" + row["detector_branch"])
        if key in identities:
            raise ValueError("Duplicate review identity")
        identities.add(key)
        raw = "|".join(map(str, key)) + "|" + row["variant"]
        case_id = "morph_" + hashlib.sha256(raw.encode()).hexdigest()[:18]
        is_high = bool(chirp_key and float(row["snr_db"]) >= 35)
        queue.append({
            "case_id": case_id,
            "priority": 1 if is_high else 2 if chirp_key else 3,
            "case_category": label,
            "variant": row["variant"],
            "dataset_wav": row["dataset_wav"],
            "original_wav": row["original_wav"],
            "original_json": row["original_json"],
            "chirp_id": chirp_key,
            "manual_reference_snr_db": row["snr_db"],
            "candidate_time_ms": round(float(row["time_mid_s"]) * 1000, 5),
            "candidate_peak_khz": round(float(row["peak_freq_hz"]) / 1000, 3),
            "blob_frequency_span_khz": round(float(row["height_hz"]) / 1000, 3),
            "blob_width_ms": row["width_ms"],
            "blob_size_px": row["size"],
            "blob_slope_khz_per_ms": round(float(row["slope_hz_per_ms"]) / 1000, 3),
            "human_signal_class": "",
            "annotation_assessment": "",
            "reviewer": "",
            "notes": "",
        })
        counts["positive" if chirp_key else "no_chirp_candidate"] += 1
        counts["positive_high" if is_high else
               "positive_medium" if chirp_key else "negative"] += 1
    if (counts["positive"] != 22 or counts["positive_high"] != 6
            or counts["positive_medium"] != 16 or
            counts["no_chirp_candidate"] != 13):
        raise ValueError("Review queue does not match validated candidate screen counts")
    queue.sort(key=lambda row: (
        row["priority"], row["dataset_wav"],
        row["candidate_time_ms"], row["case_id"],
    ))
    output.mkdir(parents=True, exist_ok=False)
    with (output / "hybrid_cases_for_review.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as target:
        writer = csv.DictWriter(target, fieldnames=list(queue[0]))
        writer.writeheader()
        writer.writerows(queue)
    summary = {
        "schema_version": 1,
        "scope": "human review queue only, pinned calibration",
        "case_count": len(queue),
        "positive_high_snr": counts["positive_high"],
        "positive_medium_snr": counts["positive_medium"],
        "negative_extra_candidates": counts["no_chirp_candidate"],
        "negative_wavs_affected": len({
            row["dataset_wav"] for row in queue
            if row["case_category"] == "review_candidate_on_no_chirp_wav"
        }),
        "review_file": "hybrid_cases_for_review.csv",
        "import_note": ("This CSV is NOT an analyser scientific review project "
                        "and has no verified analyser_workspace or manifest; "
                        "do not import as .analyser.csv."),
        "limitations": ("Manual classification is required; positive "
                        "associations and negative candidate identity cannot "
                        "be accepted as biological truth automatically."),
    }
    (output / "summary.json").write_text(json.dumps(
        summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print("HYBRID_REVIEW_QUEUE_RESULT: " + json.dumps(
        summary, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
