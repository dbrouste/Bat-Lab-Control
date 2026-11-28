"""P4.3b synthetic only: matched positive V4 draft vs untouched manual reference."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from scripts.p30_freeze_inventory import sha256
from scripts.p43b_positive_paired_review import (
    NEW_CASES, NEW_WAVS, make_paired_project, safe_child,
)


def fixture(tmp):
    root = Path(tmp).resolve()
    old = root/"p42h"
    dataset = root/"dataset-v1"
    stage = root/"new-review"
    stage.mkdir()
    originals, data, manifest, queue, positives, histories = {}, {}, {}, [], [], []
    for wav_i in range(NEW_WAVS):
        wav_name = f"calibration/wav/synthetic{wav_i}.wav"
        old_rel = f"calibration/wav/token{wav_i}/synthetic{wav_i}.wav"
        old_wav = old/"analyser_workspace"/old_rel
        old_wav.parent.mkdir(parents=True, exist_ok=True)
        old_wav.write_bytes(b"TEST_SYNTHETIC_WAV_"+str(wav_i).encode())
        dataset_wav = dataset/wav_name
        dataset_wav.parent.mkdir(parents=True, exist_ok=True)
        dataset_wav.write_bytes(old_wav.read_bytes())
        old_json = old_wav.parent/f"token{wav_i}.json"
        old_snapshot = old/"analyser_workspace"/"calibration"/"annotations"/f"token{wav_i}.json"
        old_snapshot.parent.mkdir(parents=True, exist_ok=True)
        chirps = []
        for idx in range(4):
            rank = 55 + wav_i*4+idx
            manual = str(rank)
            case_id = f"p42g_{rank:03d}"
            chirps.append({
                "chirp_id":rank, "source":"manual", "status":"validated",
                "points":[{"t_ms":2+idx*5, "f_khz":75.0},
                          {"t_ms":3.2+idx*5, "f_khz":60.0}],
            })
            positives.append({
                "case_id":case_id,"queue":"duration_p42g",
                "review_category":"positive_preserved_near_boundary",
                "review_priority":rank,
                "input_dataset_wav":wav_name,
                "workspace_wav":old_rel,
                "manual_chirp_id":manual,
                "review_navigation_chirp_id":manual,
                "candidate_peak_time_ms":2.0+idx*5,
                "candidate_peak_freq_khz":80.0,
                "predicted_track_duration_ms":1.2,
                "original_v4_candidate_index":idx,
            })
            queue.append({
                "review_rank":str(rank),"calibration_wav":wav_name,
                "review_cohort":"positive_preserved_near_boundary",
                "manual_chirp_id":manual,
                "candidate_index":str(idx),
                "track_duration_ms":"1.2",
                "filter_keeps":"True",
            })
            histories.append({
                "case_id":case_id,"queue":"duration_p42g",
                "signal_classification":"artifact" if rank == 56 else "true_chirp",
                "annotation_assessment":"not_applicable" if rank == 56 else "correct",
                "confidence":"high","notes":"human review copy",
                "reviewer":"Reviewer","reviewed_utc":"2026-11-22T00:00:00Z",
                "evidence":"","other_cause":"","revision":"1",
            })
        json_data = {"schema_version":1,"review_only_not_ground_truth":True,
                     "files":{old_wav.name:{"chirps":chirps}}}
        old_json.write_text(json.dumps(json_data), encoding="utf-8")
        old_snapshot.write_bytes(old_json.read_bytes())
        manifest[old_rel] = {
            "partition":"calibration",
            "dataset_wav":old_rel,
            "dataset_json":f"calibration/annotations/token{wav_i}.json",
            "wav_sha256":sha256(old_wav),
            "json_sha256":sha256(old_json),
        }
        ann_json = dataset/"calibration"/"annotations"/f"ann{wav_i}.json"
        ann_json.parent.mkdir(parents=True, exist_ok=True)
        ann_json.write_text("{}")
        originals[wav_name] = (ann_json, json_data,
            {"manual_ids": [str(55+wav_i*4+k) for k in range(4)]})
    # Unreviewed negative queue members are irrelevant and are NEVER replayed.
    for rank in list(range(1,55))+list(range(75,95)):
        queue.append({
            "review_rank":str(rank), "calibration_wav":f"calibration/wav/negative{rank}.wav",
            "review_cohort":"negative_suppressed_unadjudicated",
            "manual_chirp_id":"","candidate_index":"0",
            "track_duration_ms":"0.5","filter_keeps":"False",
        })
    return old, dataset, stage, originals, manifest, queue, positives, histories


class Bench:
    @staticmethod
    def _manual_annotations(entry):
        return [[ref] for ref in entry["manual_ids"]]

    @staticmethod
    def match_candidates(seeds, manuals, geometry_mode=None):
        assert geometry_mode == "square_normals_v1"
        return [(i,i) for i in range(4)]


def seed_candidates(y, sr, detector):
    return ([{"index": i, "time_mid":.002+i*.005,
              "peak_freq_hz":80000.0} for i in range(4)], None, None)


def tracking(y, sr, candidate, bench, options):
    assert options["trim_echo_rebound"] is True
    t = .002 + candidate["index"]*.005
    return np.array([[t, 80000.0],[t+.0012, 60000.0]])


class PairedProjectTests(unittest.TestCase):
    def test_all_20_manual_and_predicted_tracks_paired_in_five_wavs(self):
        with tempfile.TemporaryDirectory() as temp:
            old,dataset,stage,originals,manifest,queue,positives,history = fixture(temp)
            with patch("scripts.p43b_positive_paired_review.load_calibration_annotation_sources",
                       return_value=originals):
                make_paired_project(stage,old,dataset,queue,positives,history,
                    manifest,None,Bench(),SimpleNamespace(read=lambda *a,**k:
                        (np.zeros(800),384000)),np,seed_candidates,tracking,
                    lambda source:(source, None))
            cases=json.loads((stage/"review_cases.json").read_text())
            self.assertEqual(len(cases),20)
            self.assertEqual(len(list((stage/"cases").glob("*.json"))),20)
            self.assertEqual(len(list((stage/"analyser_workspace"/"calibration"/"wav").glob("*/*.wav"))),5)
            case56=next(c for c in cases if c["case_id"]=="p42g_056")
            self.assertTrue(case56["pair_replay_verified"])
            self.assertEqual(case56["manual_chirp_id"],"56")
            self.assertNotEqual(case56["paired_v4_chirp_id"],"56")
            target=stage/"analyser_workspace"/case56["workspace_wav"]
            snapshot=json.loads((target.parent/(target.parent.name+".json")).read_text())
            chirps=snapshot["files"][target.name]["chirps"]
            auto=next(c for c in chirps if
                      str(c["chirp_id"]) == case56["paired_v4_chirp_id"])
            manual=next(c for c in chirps if str(c["chirp_id"])=="56")
            self.assertEqual(auto["source"],"automatic")
            self.assertEqual(auto["status"],"draft")
            self.assertTrue(auto["review_only_predicted_v4_trajectory"])
            self.assertEqual(auto["matched_manual_chirp_id"],"56")
            self.assertEqual(manual["source"],"manual")
            self.assertEqual(manual["status"],"validated")
            with (stage/"human_decisions.csv").open(encoding="utf-8-sig",newline="") as fd:
                rows=list(csv.DictReader(fd))
            self.assertEqual(len(rows),20)
            self.assertEqual(next(r for r in rows if r["case_id"]=="p42g_056")
                             ["signal_classification"],"artifact")
            self.assertEqual(len(list(stage.glob("*.analyser.csv"))),1)

    def test_replay_fails_closed_on_manual_pair_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            old,dataset,stage,originals,manifest,queue,positives,history=fixture(temp)
            broken=SimpleNamespace(
                _manual_annotations=Bench._manual_annotations,
                match_candidates=lambda *a,**k: [])
            with patch("scripts.p43b_positive_paired_review.load_calibration_annotation_sources",
                       return_value=originals):
                with self.assertRaises(ValueError):
                    make_paired_project(stage,old,dataset,queue,positives,history,
                        manifest,None,broken,SimpleNamespace(read=lambda *a,**k:
                            (np.zeros(800),384000)),np,seed_candidates,tracking,
                        lambda source:(source,None))

    def test_frozen_calibration_boundary_containment(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            for path in ("../reserved.wav","C:/test.wav","test/../../bad",""):
                with self.assertRaises(ValueError):
                    safe_child(root,path)
            self.assertEqual(safe_child(root,"calibration/wav/demo.wav"),
                             root/"calibration"/"wav"/"demo.wav")

    def test_existing_originals_not_mutated(self):
        with tempfile.TemporaryDirectory() as temp:
            old,dataset,stage,originals,manifest,queue,positives,history=fixture(temp)
            before={str(p):sha256(p) for p in old.rglob("*") if p.is_file()}
            with patch("scripts.p43b_positive_paired_review.load_calibration_annotation_sources",
                       return_value=originals):
                make_paired_project(stage,old,dataset,queue,positives,history,
                    manifest,None,Bench(),SimpleNamespace(read=lambda *a,**k:
                        (np.zeros(800),384000)),np,seed_candidates,tracking,
                    lambda source:(source,None))
            self.assertEqual(before,{str(p):sha256(p) for p in old.rglob("*")
                                     if p.is_file()})


if __name__ == "__main__":
    unittest.main()
