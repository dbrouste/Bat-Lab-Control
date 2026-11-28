"""Fictional calibration extraction, immutable reference projection and reporting."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import p45b_scope as scope, p45b_diagnostic as d, p45b_preflight as preflight
from scripts import p45a_v4_reference_benchmark as prior


def fixture():
    records,rows=[],[]
    for i in range(186):
        partition='calibration' if i<185 else 'validation'
        coverage='exhaustive_no_chirp' if i<184 else 'partial_positive' if i==184 else 'unknown'
        identity='fictional-%d'%i
        record=dict(record_id=identity,partition=partition,session_id=partition+('-empty' if 95<=i<184 else '-active'),
            recording_group=identity,session_evidence_ref='fictional-session-log',review_ref='fictional-review',
            wav=partition+'/wav/'+identity+'.wav',wav_sha256=prior.digest(identity),
            annotation=partition+'/annotations/'+identity+'.json',annotation_sha256=prior.digest(identity+'ann'),
            annotation_key=identity+'.wav',coverage=coverage,exhaustive_review=i<184,duration_s=.1)
        records.append(record)
        count=7 if i<83 else 6 if i<95 else 0 if i<184 else 154
        rows.append(dict(record_id=identity,partition=partition,session_id=record['session_id'],coverage=coverage,
            duration_s=.1,state='known' if i<185 else 'excluded',events=count,matched=153 if i==184 else 0,
            details=[dict(candidate_index=j,reference_index=j,state='tracked') for j in range(153)] if i==184 else []))
    protocol=dict(schema_version=1,authorization=dict(issue=112,approved_by='fictional',approved_utc='2026-11-27T00:00:00Z',
        session_provenance_ref='fictional-log'),baseline=dict(detector_sha=prior.DETECTOR_SHA,geometry_sha=prior.GEOMETRY_SHA,
        options=copy.deepcopy(prior.OPTIONS)),records=records)
    result=prior.digest(rows)
    report=dict(status=prior.STATUS,protocol_sha256=scope.PROTOCOL_SHA,baseline=copy.deepcopy(protocol['baseline']),
        rows=rows,result_sha256=result,**dict.fromkeys(('p3_opened','v4_modified','annotations_modified','manifest_modified',
            'scientific_merge_authorized','variant_comparison_run'),False))
    return protocol,report,result


def bundle_fixture():
    protocol,report,pin=fixture()
    with patch.object(scope,'RESULT',pin),patch.object(preflight,'_RESULT_SHA',pin):
        return scope.project(protocol,report)


class ScopeTests(unittest.TestCase):
    def test_projection_authenticates_reference_excludes_validation_and_keeps_empty_negatives(self):
        protocol,report,pin=fixture()
        with patch.object(scope,'RESULT',pin),patch.object(preflight,'_RESULT_SHA',pin), \
             patch.object(Path,'open',side_effect=AssertionError('pure projection did IO')):
            bundle=scope.project(protocol,report)
            scope.validate_bundle(bundle)
        self.assertEqual(len(bundle['sources']),185)
        self.assertEqual(sum(s['expected_events']==0 for s in bundle['sources'].values()),89)
        self.assertNotIn('validation',json.dumps(bundle))
        self.assertEqual(bundle['preflight']['negative_events'],653)
        self.assertEqual(bundle['preflight']['matched_references'],153)
        forged=copy.deepcopy(report);forged['rows'][0]['events']+=1
        with patch.object(scope,'RESULT',pin),self.assertRaises(ValueError): scope.project(protocol,forged)

    def test_unsafe_source_path_refused_before_filesystem(self):
        for path in ('validation/wav/a.wav','calibration/wav/p3/a.wav','calibration/wav/validation/a.wav',
                     'calibration/wav/../a.wav','calibration/wav/NUL.wav','calibration/wav/a.wav:ads'):
            with patch.object(scope,'unredirected') as io,self.assertRaises(ValueError): scope.scoped_path(Path('dataset'),path)
            io.assert_not_called()

    def test_source_mapping_cannot_disagree_with_approved_evidence(self):
        bundle=bundle_fixture()
        pin=bundle['protocol']['reference_result_sha256']
        for key,value in [('wav','validation/wav/x.wav'),('coverage','partial_positive'),('wav_sha256','f'*64)]:
            broken=copy.deepcopy(bundle);broken['sources']['fictional-0']['record'][key]=value
            with patch.object(preflight,'_RESULT_SHA',pin),patch.object(scope,'read_verified_bytes') as read, self.assertRaises(ValueError):
                scope.verify_files(broken,Path('dataset'))
            read.assert_not_called()

    def test_all_allowlisted_hashes_are_checked_without_directory_enumeration(self):
        bundle=bundle_fixture();pin=bundle['protocol']['reference_result_sha256']
        with tempfile.TemporaryDirectory() as tmp,patch.object(preflight,'_RESULT_SHA',pin), \
             patch.object(scope,'read_verified_bytes',return_value=b'fictional') as read, \
             patch.object(Path,'glob',side_effect=AssertionError('inventory')):
            receipt=scope.verify_files(bundle,Path(tmp))
        self.assertEqual(receipt['records'],185)
        self.assertEqual(read.call_count,370)
        self.assertTrue(all('calibration' in str(call.args[0]) and 'validation' not in str(call.args[0]) for call in read.call_args_list))


class AcousticTests(unittest.TestCase):
    def setUp(self):
        self.sr=384000
        self.y=.3*np.sin(2*np.pi*40000*np.arange(int(self.sr*.1))/self.sr)
        self.candidate=dict(time_mid=.05,peak_freq_hz=40000,duration=.002,t_start=.049,t_end=.051)
        self.curve=np.array([[.049,40000],[.05,40000],[.051,40000]])

    def test_measured_energy_rms_width_and_explicit_no_track_missingness(self):
        features=d.acoustic_features(self.y,self.sr,self.candidate,self.curve)
        self.assertAlmostEqual(features['rms_amplitude_fs'],.3/np.sqrt(2),places=3)
        self.assertAlmostEqual(features['energy_fs2_s'],.3**2/2*.002,delta=2e-6)
        self.assertGreater(features['ridge_fwhm_khz'],0)
        self.assertGreaterEqual(features['spectral_flatness'],0)
        missing=d.acoustic_features(self.y,self.sr,self.candidate,None)
        self.assertIsNone(missing['ridge_fwhm_khz'])
        self.assertIsNotNone(missing['peak_amplitude_fs'])

    def test_positive_unmatched_candidate_never_becomes_negative(self):
        row=dict(record_id='positive',coverage='partial_positive',session_id='fictional',duration_s=.1)
        source=dict(record=row,expected_events=2,pairs=[[0,0]])
        detector=SimpleNamespace(detect_candidates_snr_blobs=Mock(return_value=[self.candidate,self.candidate]))
        bench=SimpleNamespace(match_candidates=Mock(return_value=[(0,0)]),track_reassigned_candidate=Mock(return_value=self.curve))
        events=d.extract_record(self.y,self.sr,source,detector,bench,[object()])
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['matched_reference_id'],'positive:reference:0')
        bench.track_reassigned_candidate.assert_called_once()
        self.assertEqual(detector.detect_candidates_snr_blobs.call_args.kwargs,{'slope_filter_mode':'adaptive_v4'})
        self.assertTrue(bench.track_reassigned_candidate.call_args.kwargs['trim_echo_rebound'])

    def test_reference_count_or_pairing_drift_stops_before_tracking(self):
        source=dict(record=dict(record_id='p',coverage='partial_positive',session_id='fictional',duration_s=.1),expected_events=1,pairs=[[0,0]])
        detector=SimpleNamespace(detect_candidates_snr_blobs=Mock(return_value=[self.candidate]))
        bench=SimpleNamespace(match_candidates=Mock(return_value=[]),track_reassigned_candidate=Mock())
        with self.assertRaises(ValueError):d.extract_record(self.y,self.sr,source,detector,bench,[object()])
        bench.track_reassigned_candidate.assert_not_called()
        source['expected_events']=2
        with self.assertRaises(ValueError):d.extract_record(self.y,self.sr,source,detector,bench,[object()])
        bench.match_candidates.assert_called_once()

    def test_tracking_exception_is_an_observed_missing_track_not_a_fabricated_curve(self):
        source=dict(record=dict(record_id='n',coverage='exhaustive_no_chirp',session_id='fictional',duration_s=.1),expected_events=1,pairs=[])
        detector=SimpleNamespace(detect_candidates_snr_blobs=Mock(return_value=[self.candidate]))
        bench=SimpleNamespace(track_reassigned_candidate=Mock(side_effect=RuntimeError('fictional')))
        events=d.extract_record(self.y,self.sr,source,detector,bench,[])
        self.assertEqual(events[0]['pipeline_stage'],'track_exception')
        self.assertIsNone(events[0]['trajectory']);self.assertIsNone(events[0]['duration_ms'])

    def test_session_with_zero_events_remains_in_descriptive_denominator(self):
        bundle=bundle_fixture()
        stats=d.summarize([],bundle['sources'])
        group=next(g for g in stats if g['session']=='calibration-empty')
        self.assertEqual(group['records'],89);self.assertEqual(group['events'],0)
        self.assertEqual(group['features']['duration_ms']['n'],0)
        self.assertIsNone(group['features']['duration_ms']['median'])

    def test_report_roundtrip_keeps_zero_event_recordings_and_exact_event_provenance(self):
        bundle=bundle_fixture()
        events=[]
        for identity,source in bundle['sources'].items():
            row=source['record'];pairs={i:j for i,j in source['pairs']}
            selected=range(source['expected_events']) if row['coverage']=='exhaustive_no_chirp' else pairs
            for i in selected:
                event=dict(event_id=identity+':candidate:'+str(i),record_id=identity,session=row['session_id'],
                    coverage=row['coverage'],candidate_index=i,matched_reference_id=identity+':reference:'+str(pairs[i]) if i in pairs else None,
                    pipeline_stage='no_final_track',tracking_failure=None,trajectory=None,missing={})
                event.update(dict.fromkeys(d.FEATURES))
                events.append(event)
        events[0].update(duration_ms=2,trajectory=[[.01,40000],[.012,30000]])
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,MPLCONFIGDIR=str(Path(tmp)/'matplotlib')):
            output=Path(tmp)/'report'
            result=d.write_report(output,events,bundle,{'records':185})
            self.assertEqual(result['negative_wavs_without_events'],89)
            self.assertEqual(len(json.loads((output/'events.json').read_text())),806)
            import csv
            with (output/'records.csv').open(newline='') as handle:rows=list(csv.DictReader(handle))
            self.assertEqual(len(rows),185)
            self.assertEqual(sum(r['reference_candidate_events']=='0' for r in rows),89)
            self.assertIn('calibration uniquement',(output/'report.html').read_text(encoding='utf-8'))
            repeated=d.write_report(Path(tmp)/'repeated',events,bundle,{'records':185})
            self.assertEqual(result['event_result_sha256'],repeated['event_result_sha256'])
            self.assertEqual((output/'representative-00.svg').read_bytes(),(Path(tmp)/'repeated/representative-00.svg').read_bytes())
            with self.assertRaises(ValueError):d.write_report(output,events,bundle,{})
            events[0]['session']='forged'
            with self.assertRaisesRegex(ValueError,'provenance'):d.write_report(Path(tmp)/'forged',events,bundle,{})


if __name__=='__main__':unittest.main()
