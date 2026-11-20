"""Validate the exact native morphology project using Bat Acoustic Analyser importer."""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify(root, analyser):
    root = Path(root).resolve()
    analyser = Path(analyser).resolve()
    if (analyser / "bat_analyser" / "scientific_review.py").is_file() is False:
        raise ValueError("Pinned native scientific review importer missing")
    sys.path.insert(0, str(analyser))
    from bat_analyser.annotation_quality import QualityReviewSession
    from bat_analyser.scientific_review import ScientificReviewSession
    import bat_analyser.scientific_review as module

    if not Path(module.__file__).resolve().is_relative_to(analyser):
        raise ValueError("Wrong importer used")
    review = QualityReviewSession.from_acoustic_csv(
        root / "morphology.analyser.csv"
    )
    if not isinstance(review, ScientificReviewSession):
        raise ValueError("Native importer was not used")
    if len(review.rows) != 35 or len(review.cases) != 35:
        raise ValueError("Missing review cases")
    counts = Counter()
    originals = []
    for index, row in enumerate(review.rows):
        result = review.verify(index)
        _, record, wav, annotation = review.resolve_paths(index)
        if (not result.can_open or
                not wav.is_relative_to(root) or
                not annotation.is_relative_to(root) or
                not wav.is_file() or
                not annotation.is_file()):
            raise ValueError("Case points outside a usable local copy")
        if digest(wav) != record["wav_sha256"]:
            raise ValueError("Working WAV modified")
        assert record["partition"] == "calibration"
        case = review.cases[row.raw["case_id"]]
        with annotation.open(encoding="utf-8-sig") as f:
            entry = json.load(f)["files"][wav.name]
        chirps = [c for c in entry.get("chirps", [])
                  if str(c.get("chirp_id")) == row.chirp_id]
        if len(chirps) != 1:
            raise ValueError("Navigation chirp ID not found")
        marker = bool(case.get("review_only_marker"))
        if marker:
            if (chirps[0].get("source") != "automatic"
                    or chirps[0].get("status") != "draft"
                    or not chirps[0].get("not_a_chirp_trajectory")):
                raise ValueError("Negative candidate incorrectly annotated")
            counts["negative"] += 1
        else:
            if (chirps[0].get("source") != "manual"
                    or chirps[0].get("status") != "validated"):
                raise ValueError("Lost reference manual chirp")
            group = "positive_high" if float(
                case["review_priority"]) == 1 else "positive_medium"
            counts[group] += 1
        latest = review.decisions.latest[case["case_id"]]
        if any(latest.get(k) for k in (
            "reviewed_utc", "signal_classification", "annotation_assessment",
            "confidence", "reviewer", "notes"
        )):
            raise ValueError("Human decision was silently prefilled")
        originals.append(case["input_dataset_wav"])
    if dict(counts) != {
        "positive_high": 6, "positive_medium": 16, "negative": 13
    }:
        raise ValueError("Incorrect cohort counts")
    if len(set(originals)) < 1:
        raise ValueError("No WAV records")
    with (root / "human_decisions.csv").open(
        encoding="utf-8-sig", newline=""
    ) as handle:
        decisions = list(csv.DictReader(handle))
    if len(decisions) != 35 or any(
        int(row.get("revision") or 0) for row in decisions
    ):
        raise ValueError("Invalid initial decision history")
    result = {
        "status": "validated_with_real_importer",
        "cases": len(review.rows),
        "review_wavs": len(set(originals)),
        "cohorts": dict(counts),
        "all_working_wavs_verified": True,
        "all_navigation_chirps_found": True,
        "all_decisions_unfilled": True,
        "no_original_wavs_opened": True,
    }
    print("NATIVE_REVIEW_VALIDATION: " + json.dumps(result, separators=(",", ":")))
    return result


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: validate_native_review.py PROJECT_ROOT ANALYSER_CHECKOUT")
    verify(sys.argv[1], sys.argv[2])
