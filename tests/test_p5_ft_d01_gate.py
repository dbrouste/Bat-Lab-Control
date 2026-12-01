"""Test-only entry point: real queues/locks, fake workers, no model calls."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from control_queue.development import DevelopmentQueue, resume_fingerprint
from scripts.p5_ft_d01 import Cycle, run_cycle
from scripts.p5_ft_d01_acceptance import digest, RECEIPT_VERSION
from scripts.p5_ft_d01_api import LiveAPI
from scripts.p5_ft_d01_scope import DEFINITION, hashes
from scripts.p4_source_worker import WorkerCommandFailed
from test_p5_ft_d01 import API


class GateTests(unittest.TestCase):
    def test_correction_reader_blocks_claim_before_deadline_check(self):
        import sqlite3,threading
        from scripts.p5_ft_d01 import WAIT_LIMIT
        before,request=self.rejected_candidate()
        reader=sqlite3.connect(self.queue.database,isolation_level=None)
        reader.execute('BEGIN');reader.execute('SELECT evidence FROM development_tasks').fetchall()
        started=threading.Event()
        with patch('time.time',return_value=time.time()) as clock,ThreadPoolExecutor(max_workers=1) as pool:
            proof=self.correction_proof()
            def claim():
                started.set();return self.queue.repair_ft_d01(request,proof)
            future=pool.submit(claim)
            try:
                self.assertTrue(started.wait(2));time.sleep(.05);self.assertFalse(future.done())
                clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
            finally:reader.rollback();reader.close()
            with self.assertRaises(ValueError):future.result(timeout=5)
        self.assertEqual(self.queue.get('FT-D01'),before)

    def test_correction_observation_setup_delay_cannot_launch_child(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from scripts.p5_ft_d01_scope import Refused
        from scripts.p5_ft_d01_acceptance import observe
        import tempfile
        source=self.root/'observation-delay'/'source';source.mkdir(parents=True)
        artifacts=source.parent/'observations';artifacts.mkdir()
        cycle=Cycle(self.api,self.queue,self.root,{'started':time.time(),'repair_once':{'claimed':True}})
        worker=SimpleNamespace(artifacts=artifacts,before_observation=cycle.repair_deadline,run_observation=Mock())
        original=tempfile.mkdtemp
        with patch('time.time',return_value=time.time()) as clock:
            def delayed(*args,**kwargs):
                result=original(*args,**kwargs);clock.return_value=cycle.e['started']+WAIT_LIMIT+1;return result
            with patch('scripts.p5_ft_d01_acceptance.tempfile.mkdtemp',delayed):
                with self.assertRaises(Refused):observe(worker,source,'reference')
        worker.run_observation.assert_not_called()

    def test_correction_observation_authorization_expiry_prevents_child(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();generate=Worker.generate;observations=[]
        with patch('time.time',return_value=time.time()) as clock:
            def corrected(worker,prompt,output,*,review=False):
                result=generate(worker,prompt,output,review=review)
                if not review:
                    path=worker.path/'bat_analyser/window.py';path.write_text(path.read_text()+'\n# fictional correction')
                return result
            def accept_after_delay(worker,source,snapshot,*,authorize):
                def delayed():clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                with patch.object(self.api,'authorize',delayed):authorize()
                observations.append('must not launch')
                raise AssertionError('authorization expired before child')
            with patch.object(Worker,'generate',corrected),patch('scripts.p5_ft_d01.accept',accept_after_delay):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        self.assertEqual(observations,[])
        e=self.queue.get('FT-D01')['evidence'];self.assertFalse(e.get('reviewed'))
        self.assertEqual((e['generations'],e['reviews']),(3,1))

    def test_correction_approval_rechecks_deadline_after_sqlite_lock_wait(self):
        import sqlite3,threading
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();generate=Worker.generate;approve=DevelopmentQueue.approve_ft_d01_repair
        with patch('time.time',return_value=time.time()) as clock:
            def corrected(worker,prompt,output,*,review=False):
                result=generate(worker,prompt,output,review=review)
                if not review:
                    path=worker.path/'bat_analyser/window.py';path.write_text(path.read_text()+'\n# fictional correction')
                return result
            def delayed(queue,expected):
                reader=sqlite3.connect(queue.database,isolation_level=None)
                reader.execute('BEGIN');reader.execute('SELECT evidence FROM development_tasks').fetchall()
                started=threading.Event()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    def approval():started.set();return approve(queue,expected)
                    future=pool.submit(approval)
                    try:
                        self.assertTrue(started.wait(2));time.sleep(.05);self.assertFalse(future.done())
                        clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                    finally:reader.rollback();reader.close()
                    return future.result(timeout=5)
            with patch.object(Worker,'generate',corrected),patch.object(DevelopmentQueue,'approve_ft_d01_repair',delayed):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence'];self.assertFalse(e.get('reviewed'))
        self.assertNotEqual(e['candidate_stage'],'approved')

    def test_correction_requires_complete_journal_bound_recovery_identity(self):
        before,request=self.rejected_candidate();original=before['evidence']
        changed=dict(original['resume_once'],source='f'*64)
        for recovery in ({'candidate_only':True},changed):
            self.reset_fixture_evidence(original)
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={'resume_once':recovery})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_late_generation_or_review_cannot_continue_or_approve(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();original=Worker.generate
        with patch('time.time',return_value=time.time()) as clock:
            def late_generation(worker,prompt,output,*,review=False):
                result=original(worker,prompt,output,review=review)
                if not review:
                    path=worker.path/'bat_analyser/window.py';path.write_text(path.read_text()+'\n# fictional correction')
                    clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                return result
            with patch.object(Worker,'generate',late_generation), \
                    patch('scripts.p5_ft_d01.accept',side_effect=AssertionError('no acceptance after deadline')):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertEqual((e['generations'],e['reviews']),(3,1))
        self.assertFalse(e.get('reviewed'))

    def test_correction_late_review_cannot_approve(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();original=Worker.generate
        with patch('time.time',return_value=time.time()) as clock:
            def late_review(worker,prompt,output,*,review=False):
                result=original(worker,prompt,output,review=review)
                if not review:
                    path=worker.path/'bat_analyser/window.py';path.write_text(path.read_text()+'\n# fictional correction')
                else:clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                return result
            with patch.object(Worker,'generate',late_review):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertEqual((e['generations'],e['reviews']),(3,2))
        self.assertNotEqual(e['candidate_stage'],'approved');self.assertFalse(e.get('reviewed'))

    def test_correction_final_rehash_expiry_cannot_approve(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();generate=Worker.generate;restore=Cycle.restore
        with patch('time.time',return_value=time.time()) as clock:
            def corrected(worker,prompt,output,*,review=False):
                result=generate(worker,prompt,output,review=review)
                if not review:
                    path=worker.path/'bat_analyser/window.py';path.write_text(path.read_text()+'\n# fictional correction')
                return result
            def delayed(cycle,*args):
                result=restore(cycle,*args)
                if cycle.e.get('candidate_stage')=='reviewed_pending':
                    clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                return result
            with patch.object(Worker,'generate',corrected),patch.object(Cycle,'restore',delayed):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertNotEqual(e['candidate_stage'],'approved');self.assertFalse(e.get('reviewed'))

    def test_correction_started_cannot_postdate_closed_generation(self):
        before,request=self.rejected_candidate();original=before['evidence']
        closed=original['test_once']['reconciled']['finished']
        for started in ((closed+original['reference_retry']['previous_test']['at'])/2,
                        original['test_once']['at']+1):
            self.reset_fixture_evidence(original)
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={'started':started})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_expiry_during_worker_setup_admits_no_model(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();original=Worker.probe
        with patch('time.time',return_value=time.time()) as clock:
            def delayed(worker,*,review=False):
                original(worker,review=review)
                if not review:clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
            with patch.object(Worker,'probe',delayed):
                self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertEqual((e['generations'],e['reviews']),(2,1))
        self.assertEqual(self.api.calls,[])
        self.assertEqual(e['started'],before['evidence']['started'])
        self.assertEqual(self.api.manager.summary()['active'],0)

    def test_correction_full_quota_preflight_keeps_nonce_on_cadence_or_budget_refusal(self):
        from dataclasses import replace
        before,request=self.rejected_candidate();policy=self.api.manager.policy
        with patch('time.time',return_value=before['evidence']['test_once']['at']+100):
            self.assertEqual(run_cycle(self.api,repair_request=request),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),before)
        self.api.manager.policy=replace(policy,projects={k:replace(v,max_sessions_24h=1)
                                                        for k,v in policy.projects.items()})
        self.assertEqual(run_cycle(self.api,repair_request=request),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),before)
        self.assertEqual(self.api.calls,[])
        self.assertEqual(self.api.manager.summary()['active'],0)

    def test_correction_cas_requires_explicit_rejection_and_no_unknown_publication_fields(self):
        before,request=self.rejected_candidate();original=before['evidence']
        for change in ({'reviewed':None},{'previous_head':'e'*40},{'dispatch_at':1},
                       {'ci_runs':[]},{'new_ambiguous_field':False}):
            self.reset_fixture_evidence(original)
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={**original,**change})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def reset_fixture_evidence(self, evidence):
        # Test database only: isolate malformed subcases, including absent keys.
        with self.queue.transaction() as db:
            db.execute("UPDATE development_tasks SET evidence=? WHERE id='FT-D01'",
                       (json.dumps(evidence),))

    def correction_proof(self):
        return {'at':time.time(),'reconciled':self.api.reconcile_candidate(None)}

    def test_correction_stalled_remote_check_cannot_refresh_observations(self):
        before,request=self.rejected_candidate();original=self.api.base
        with patch('time.time',return_value=time.time()) as clock:
            def delayed():
                result=original();clock.return_value+=121;return result
            with patch.object(self.api,'base',delayed):
                self.assertEqual(run_cycle(self.api,repair_request=request),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),before)
        self.assertEqual(self.api.calls,[])

    def test_correction_cas_refuses_falsy_markers_and_publication_evidence(self):
        before,request=self.rejected_candidate();original=before['evidence']
        for change in ({'failure':False},{'failure':{}},{'failure':[]},{'repair_once':{}},
                       {'repair_once':None},{'repair_once':[]},{'intended_head':'e'*40},
                       {'merge':'e'*40},{'publications':{}},{'reviewed':0}):
            self.reset_fixture_evidence(original)
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={**original,**change})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_reconciliation_must_be_later_than_current_claim(self):
        before,request=self.rejected_candidate()
        with patch('time.time',return_value=before['evidence']['test_once']['at']+1):
            proof=self.correction_proof();proof['at']=before['evidence']['test_once']['at']
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(request,proof)
        self.assertEqual(self.queue.get('FT-D01'),before)

    def test_correction_stalled_rehash_cannot_refresh_old_observations(self):
        before,request=self.rejected_candidate();original=Cycle.restore;calls=[]
        with patch('time.time',return_value=time.time()) as clock:
            def delayed(cycle,*args):
                result=original(cycle,*args);calls.append(args[0])
                if len(calls)==3:clock.return_value+=121
                return result
            with patch.object(Cycle,'restore',delayed):
                self.assertEqual(run_cycle(self.api,repair_request=request),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),before)
        self.assertEqual(self.api.calls,[])

    def test_correction_cas_refuses_equal_times_and_different_prior_reservation(self):
        before,request=self.rejected_candidate();original=before['evidence']
        same_time=json.loads(json.dumps(original['reference_retry']))
        same_time['previous_test']['at']=original['test_once']['at']
        other=json.loads(json.dumps(original['reference_retry']))
        other['previous_test']['reconciled']['reservation']='e'*32
        for retry in (same_time,other):
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={**original,'reference_retry':retry})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):
                self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_uses_committed_claim_even_if_next_queue_read_fails(self):
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate();original=DevelopmentQueue.get;reads=[]
        def only_initial_read(queue,*args):
            reads.append(args)
            if len(reads)>1:raise OSError('fictional read outage after claim')
            return original(queue,*args)
        with patch.object(DevelopmentQueue,'get',only_initial_read), \
                patch.object(Worker,'generate',side_effect=RuntimeError('fictional generation error')):
            self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertEqual(len(reads),1)
        self.assertEqual(e['repair_once']['previous']['tests'],before['evidence']['tests'])
        self.assertIsNone(e['tests']);self.assertIsNone(e['acceptance_checkpoint']);self.assertIsNone(e['review_outcome'])
        self.assertEqual(e['failure']['operation'],'generation')

    def test_correction_cas_requires_fresh_closed_remote_absent_proof(self):
        before,request=self.rejected_candidate()
        proofs=[]
        for at in (1,time.time()-121,time.time()+1):
            proof=self.correction_proof();proof['at']=at;proofs.append(proof)
        for key,value in (('remote','present'),('finished',None),('reservation','e'*32)):
            proof=self.correction_proof();proof['reconciled'][key]=value;proofs.append(proof)
        for proof in proofs:
            with self.assertRaises(ValueError):self.queue.repair_ft_d01(request,proof)
            self.assertEqual(self.queue.get('FT-D01'),before)

    def test_correction_cas_rechecks_deadline_after_snapshot_rebuild(self):
        from scripts.p5_ft_d01 import WAIT_LIMIT
        before,request=self.rejected_candidate();original=Cycle.review_snapshot
        with patch('time.time',return_value=time.time()) as clock:
            proof=self.correction_proof()
            def delayed(cycle,*args):
                result=original(cycle,*args)
                clock.return_value=before['evidence']['started']+WAIT_LIMIT+1
                return result
            with patch.object(Cycle,'review_snapshot',delayed):
                with self.assertRaises(ValueError):self.queue.repair_ft_d01(request,proof)
        self.assertEqual(self.queue.get('FT-D01'),before)

    def rejected_candidate(self):
        from test_p5_ft_d01 import Worker
        from scripts.p5_ft_d01_api import ObservationCommandFailed
        with patch('scripts.p5_ft_d01.accept', side_effect=ObservationCommandFailed(1,'reference')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        request=resume_fingerprint(self.queue.get('FT-D01'))
        with patch.object(Worker,'generate',return_value='{"approved":false,"reason":"synthetic provenance and callback handoff defects"}'):
            self.assertEqual(run_cycle(self.api,test_request=request),'BLOCKED_HUMAN')
        row=self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['reviews'],1)
        self.api.calls.clear()
        # Advance the fake clock past the real 600-second cadence; retain policy.
        patch('ai_quota.engine.time.time',return_value=time.time()+605).start()
        return row,resume_fingerprint(row)

    def test_explicit_correction_generates_once_tests_reviews_and_preserves_history(self):
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate()
        original=Worker.generate
        def corrected(worker,prompt,output,*,review=False):
            result=original(worker,prompt,output,review=review)
            if not review:
                self.assertIn('synthetic provenance and callback handoff defects',prompt)
                path=worker.path/'bat_analyser/window.py'
                path.write_text(path.read_text()+'\n# fictional correction\n')
            return result
        with patch.object(Worker,'generate',corrected), \
                patch.object(Cycle,'publish',side_effect=AssertionError('no publication')):
            self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        after=self.queue.get('FT-D01');e=after['evidence'];old=before['evidence']
        self.assertEqual((e['generations'],e['reviews']),(3,2))
        self.assertEqual(self.api.calls,['generate','review'])
        self.assertEqual(e['candidate_stage'],'approved')
        self.assertTrue(e['reviewed'])
        self.assertNotEqual(e['candidate_dir'],old['candidate_dir'])
        self.assertNotEqual(e['candidate'],old['candidate'])
        for key in ('candidate','candidate_dir','tests','acceptance_checkpoint','review_outcome','test_once','generations','reviews'):
            self.assertEqual(e['repair_once']['previous'][key],old[key])
        self.assertEqual((e['baseline'],e['baseline_dir'],e['started']),
                         (old['baseline'],old['baseline_dir'],old['started']))
        self.assertEqual(after['attempts'],before['attempts']+1)
        self.assertEqual(run_cycle(self.api,repair_request=resume_fingerprint(after)),'TEST_REFUSED')
        self.assertEqual(run_cycle(self.api),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,['generate','review'])

    def test_correction_cannot_be_requested_through_test_entry(self):
        before,request=self.rejected_candidate()
        self.assertEqual(run_cycle(self.api,test_request=request),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),before)
        self.assertEqual(self.api.calls,[])

    def test_correction_rejects_mixed_malformed_and_stale_requests(self):
        before,request=self.rejected_candidate()
        for kwargs in ({'repair_request':request,'test_request':request},
                       {'repair_request':request,'resume_request':'{}'},
                       {'repair_request':None,'test_request':42},
                       {'repair_request':{}},{'repair_request':'x'*65},
                       {'repair_request':'0'*64}):
            self.assertIn(run_cycle(self.api,**kwargs),('REQUEST_REFUSED','TEST_REFUSED'))
            self.assertEqual(self.queue.get('FT-D01'),before)
        self.assertEqual(self.api.calls,[])

    def test_correction_refuses_missing_receipts_budget_or_ambiguous_history(self):
        before,request=self.rejected_candidate()
        for change in ({'reviews':2},{'generations':3},{'repair_once':{'already':True}},
                       {'tests':None},{'acceptance_checkpoint':{}},
                       {'review_outcome':{'approved':True,'reason':'fictional'}},
                       {'reference_retry':None},{'intent':'unconfirmed publication'}):
            original=before['evidence']
            self.reset_fixture_evidence(original)
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],
                              evidence={**original,**change})
            current=self.queue.get('FT-D01')
            self.assertEqual(run_cycle(self.api,repair_request=resume_fingerprint(current)),'TEST_REFUSED')
            self.assertEqual(self.queue.get('FT-D01'),current)
        self.assertEqual(self.api.calls,[])

    def test_correction_claim_concurrency_has_one_winner(self):
        before,request=self.rejected_candidate()
        def claim(_):
            try:
                DevelopmentQueue(self.root/'development.sqlite3').repair_ft_d01(request,self.correction_proof())
                return True
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(claim,range(2))),1)
        after=self.queue.get('FT-D01')
        self.assertEqual(after['attempts'],before['attempts']+1)
        self.assertEqual(after['evidence']['generations'],2)

    def test_correction_generation_failure_keeps_old_receipts_and_cannot_retry(self):
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate()
        with patch.object(Worker,'generate',side_effect=RuntimeError('fictional private stream')):
            self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        after=self.queue.get('FT-D01');e=after['evidence']
        self.assertEqual((e['generations'],e['reviews']),(3,1))
        self.assertEqual(e['candidate'],before['evidence']['candidate'])
        self.assertEqual(e['failure']['operation'],'generation')
        self.assertNotIn('fictional private stream',json.dumps(e))
        self.assertEqual(e['repair_once']['previous']['tests'],before['evidence']['tests'])
        self.assertEqual(run_cycle(self.api,repair_request=resume_fingerprint(after)),'TEST_REFUSED')

    def test_correction_rejects_unchanged_candidate_without_retesting(self):
        from test_p5_ft_d01 import Worker
        before,request=self.rejected_candidate()
        with patch.object(Worker,'generate',return_value='fictional unchanged output'), \
                patch('scripts.p5_ft_d01.accept',side_effect=AssertionError('no repeated acceptance')):
            self.assertEqual(run_cycle(self.api,repair_request=request),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertEqual((e['generations'],e['reviews']),(3,1))
        self.assertNotEqual(e['candidate_stage'],'approved')

    def test_interrupted_correction_never_restarts_even_with_bad_request(self):
        before,request=self.rejected_candidate()
        self.queue.repair_ft_d01(request,self.correction_proof())
        self.assertEqual(run_cycle(self.api,repair_request={}),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,[])
        self.assertEqual(self.queue.get('FT-D01')['evidence']['failure']['operation'],'interrupted_validation')

    def test_correction_refuses_acceptance_without_supplemental_suites(self):
        before,request=self.rejected_candidate()
        tests={'acceptance':before['evidence']['tests']['acceptance']}
        self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],
                          evidence={'tests':tests,'acceptance_checkpoint':tests})
        current=self.queue.get('FT-D01')
        self.assertEqual(run_cycle(self.api,repair_request=resume_fingerprint(current)),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),current)
        self.assertEqual(self.api.calls,[])

    def test_correction_cas_rejects_malformed_truthy_history(self):
        before,request=self.rejected_candidate()
        for change in ({'reference_retry':True},{'reference_retry':{'unexpected':True}},
                       {'test_once':'truthy'},{'candidate_dir':'unknown'},
                       {'candidate':['truthy']},{'reviews':True},
                       {'baseline':'truthy'},{'resume_once':True}):
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],
                              evidence={**before['evidence'],**change})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):
                self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_preclaim_correction_quota_refusal_is_bounded_and_preserves_nonce(self):
        before,request=self.rejected_candidate()
        for percent in (0,None):
            self.api.percent=percent
            self.assertEqual(run_cycle(self.api,repair_request=request),'TEST_REFUSED')
            self.assertEqual(self.queue.get('FT-D01'),before)
            with self.queue.transaction() as db:
                data=json.loads(db.execute("SELECT detail FROM journal WHERE kind='TEST_REFUSED' ORDER BY seq DESC LIMIT 1").fetchone()[0])
            self.assertEqual((data['phase'],data['exception'],data['reason']),('quota','QuotaDeferred','quota_unavailable'))
            self.assertTrue((self.root/'FT-D01'/data['directory']/'test-refusal.json').is_file())
        self.assertEqual(self.api.calls,[])

    def test_padded_oversized_review_cannot_approve_without_durable_decision(self):
        from test_p5_ft_d01 import Worker
        from scripts.p5_ft_d01 import review_approved
        reply=json.dumps({'approved':True,'reason':' '*2001+'fictional approval'})
        self.assertFalse(review_approved(reply))
        self.assertFalse(review_approved(json.dumps({'approved':True,'reason':'   '})))
        with patch.object(Worker,'generate',return_value=reply):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertNotEqual(e['candidate_stage'],'approved')
        self.assertFalse(e.get('reviewed'))
        self.assertIsNone(e.get('review_outcome'))

    def test_correction_cas_binds_receipt_to_rebuilt_source_snapshot(self):
        before,request=self.rejected_candidate()
        tests=json.loads(json.dumps(before['evidence']['tests']))
        tests['acceptance']['snapshot']='f'*64
        self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],
                          evidence={'tests':tests,'acceptance_checkpoint':tests})
        current=self.queue.get('FT-D01')
        with self.assertRaises(ValueError):
            self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
        self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_cas_refuses_replayed_claim_and_float_checkpoint(self):
        before,request=self.rejected_candidate()
        original=before['evidence']
        retry=json.loads(json.dumps(original['reference_retry']))
        retry['previous_test']=original['test_once']
        checkpoint=json.loads(json.dumps(original['tests']))
        checkpoint['test_tracker_evidence.py']=float(checkpoint['test_tracker_evidence.py'])
        for change in ({'reference_retry':retry},{'acceptance_checkpoint':checkpoint}):
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],evidence={**original,**change})
            current=self.queue.get('FT-D01')
            with self.assertRaises(ValueError):
                self.queue.repair_ft_d01(resume_fingerprint(current),self.correction_proof())
            self.assertEqual(self.queue.get('FT-D01'),current)

    def test_correction_future_or_nonfinite_times_never_consume_claim(self):
        before,request=self.rejected_candidate()
        for started,retry in ((time.time()+1,0),(float('inf'),0),(float('nan'),0),
                              (before['evidence']['started'],time.time()+1),
                              (before['evidence']['started'],float('inf'))):
            self.queue.update('FT-D01','BLOCKED_HUMAN',error=before['last_error'],
                              retry_at=retry,evidence={**before['evidence'],'started':started})
            current=self.queue.get('FT-D01');fingerprint=resume_fingerprint(current)
            self.assertEqual(run_cycle(self.api,repair_request=fingerprint),'TEST_REFUSED')
            self.assertEqual(resume_fingerprint(self.queue.get('FT-D01')),fingerprint)
            with self.assertRaises(ValueError):
                self.queue.repair_ft_d01(fingerprint,self.correction_proof())
        self.assertEqual(self.api.calls,[])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = API(self.root)
        self.queue = DevelopmentQueue(self.root/'development.sqlite3')
        self.queue.register(DEFINITION)
        cycle = Cycle(self.api, self.queue, self.root, {})
        baseline = cycle.baseline()
        directory = cycle.workdir()
        source, worker = cycle.stage_source(directory, baseline)
        worker.generate('synthetic fixture', directory/'ignored')
        files = cycle.staged_files(source)
        saved = cycle.workdir()
        cycle.write_snapshot(saved/'receipt', files)
        started=time.time()-10
        recovery={'expected':'a'*64,'attempt':'c'*32,'source':'b'*64,'at':started+2,'candidate_only':True,
                  'reconciled':{'reservation':'c'*32,'finished':started+1,'outcome':'failure','descendants':'stopped','remote':'absent'}}
        cycle.save('BLOCKED_HUMAN', reason='single recovery candidate registered; no further recovery cycles authorized',
                   generations=2, started=started, resume_once=recovery,
                   candidate=hashes(files), candidate_dir=saved.name, candidate_stage='test')
        with self.queue.transaction() as db:self.queue.event(db,'FT-D01','RESUME_ONCE',recovery,recovery['at'])
        self.before = self.queue.get('FT-D01')
        self.expected = resume_fingerprint(self.before)
        self.api.calls.clear()
        closed = {'reservation':'d'*32,'finished':time.time(),'outcome':'success','descendants':'stopped','remote':'absent'}
        self.api.reconcile_candidate = lambda path: dict(closed)
        def accepted(worker, source, snapshot, *, authorize):
            authorize()
            return {'version':RECEIPT_VERSION,'snapshot':digest(snapshot),'reference':'a'*64,'native':'b'*64}
        patch('scripts.p5_ft_d01.accept', side_effect=accepted).start()
        patch('ai_quota.runtime.emit').start()
        patch('builtins.print').start()
        self.addCleanup(patch.stopall)

    def test_validation_only_never_generates_or_publishes(self):
        with patch.object(Cycle,'generate',side_effect=AssertionError('no generation')), patch.object(Cycle,'publish',side_effect=AssertionError('no publication')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['candidate_stage'],'approved')
        self.assertEqual(row['evidence']['generations'],2)
        self.assertEqual(row['evidence']['reviews'],1)
        self.assertTrue(row['evidence']['review_outcome']['approved'])
        self.assertEqual(row['evidence']['candidate'],self.before['evidence']['candidate'])
        self.assertEqual(self.api.calls,['review'])
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.assertEqual(run_cycle(self.api),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,['review'])

    def test_failed_acceptance_stops_with_receipt_and_no_repair(self):
        with patch('scripts.p5_ft_d01.accept',side_effect=WorkerCommandFailed('synthetic refusal')), patch.object(Cycle,'generate',side_effect=AssertionError('no repair')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['failure']['operation'],'acceptance')
        self.assertEqual(row['evidence']['candidate_stage'],'repair')
        self.assertEqual(row['evidence']['generations'],2)
        self.assertEqual(self.api.calls,[])

    def test_supplemental_failure_preserves_completed_acceptance(self):
        from test_p5_ft_d01 import Worker
        with patch.object(Worker,'run_tests',side_effect=[{'tests':4,'errors':0,'failures':0,'skipped':0},WorkerCommandFailed('private stdout')]):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertIn('acceptance',e['acceptance_checkpoint'])
        self.assertEqual(e['acceptance_checkpoint']['test_tracker_evidence.py'],4)
        self.assertEqual(e['failure']['operation'],'supplemental_tests')
        self.assertNotIn('private stdout',json.dumps(e))
        self.assertEqual(self.api.calls,[])

    def test_review_refusal_retains_private_structured_feedback_and_no_generation(self):
        from test_p5_ft_d01 import Worker
        with patch.object(Worker,'generate',return_value='{"approved":false,"reason":"synthetic UI correction needed"}'):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        row=self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['review_outcome']['reason'],'synthetic UI correction needed')
        self.assertEqual(row['evidence']['candidate_stage'],'repair')
        self.assertEqual(row['evidence']['generations'],2)

    def test_changed_source_during_reconciliation_refuses_without_transition(self):
        def changed(directory):
            (directory/'receipt/bat_analyser/window.py').write_text('# changed')
            return {'outcome':'success'}
        self.api.reconcile_candidate = changed
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),self.before)
        self.assertEqual(self.api.calls,[])

    def test_concurrent_claim_has_one_winner_and_preserves_generation_count(self):
        def claim(_):
            try:
                DevelopmentQueue(self.root/'development.sqlite3').test_ft_d01(self.expected,{'at':1})
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(claim,range(2))),1)
        self.assertEqual(self.queue.get('FT-D01')['evidence']['generations'],2)
        self.assertEqual(self.queue.get('FT-D01')['attempts'],self.before['attempts']+1)

    def test_drift_after_claim_is_caught_before_tests(self):
        original=DevelopmentQueue.test_ft_d01
        def claim(queue,expected,reconciliation):
            original(queue,expected,reconciliation)
            path=self.root/'FT-D01'/self.before['evidence']['candidate_dir']/'receipt/bat_analyser/window.py'
            path.write_text('# drift after claim')
        with patch.object(DevelopmentQueue,'test_ft_d01',claim),patch('scripts.p5_ft_d01.accept') as accepted:
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
            accepted.assert_not_called()
        self.assertEqual(self.api.calls,[])

    def test_queue_read_failure_after_claim_terminalizes(self):
        original=DevelopmentQueue.get
        calls=0
        def get(queue,identity):
            nonlocal calls
            calls+=1
            if calls==2:raise OSError('private failure')
            return original(queue,identity)
        with patch.object(DevelopmentQueue,'get',get):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertTrue(e['test_once'])
        self.assertEqual(e['failure']['operation'],'validation_claim')
        self.assertEqual(self.api.calls,[])

    def test_interrupted_test_claim_terminalizes_before_same_request_replay(self):
        self.queue.test_ft_d01(self.expected,{'at':1})
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,[])

    def test_invalid_environment_requests_do_not_prevent_interrupted_claim_stop(self):
        self.queue.test_ft_d01(self.expected,{'at':1})
        for resume,test in [('{'+'x'*300,self.expected),(None,'x'*300),('{',None)]:
            with self.subTest(resume=resume,test=test):
                self.queue.update('FT-D01','RUNNING',evidence={'failure':None})
                self.assertEqual(run_cycle(self.api,resume_request=resume,test_request=test),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,[])

    def test_invalid_request_also_cannot_hold_an_ordinary_interrupted_cycle(self):
        self.queue.update('FT-D01','RUNNING',evidence={'resume_once':None})
        self.assertEqual(run_cycle(self.api,test_request='x'*300),'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls,[])

    def test_json_null_or_scalars_never_fall_through_to_normal_execution(self):
        self.queue.update('FT-D01','READY')
        for request in ('null','[]','true','42','"other"'):
            with patch.object(Cycle,'execute',side_effect=AssertionError('no fallthrough')):
                self.assertEqual(run_cycle(self.api,resume_request=request),'REQUEST_REFUSED')
        self.assertEqual(self.api.calls,[])

    def test_successful_review_close_failure_never_registers_approval(self):
        from test_p5_ft_d01 import Worker
        with patch.object(Worker,'close',side_effect=OSError('private')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertNotEqual(e['candidate_stage'],'approved')
        self.assertFalse(e.get('reviewed'))

    def test_original_snapshot_drift_after_review_never_registers_approval(self):
        original=Cycle.test_and_review
        def validate(cycle,baseline,files):
            original(cycle,baseline,files)
            path=self.root/'FT-D01'/self.before['evidence']['candidate_dir']/'receipt/bat_analyser/window.py'
            path.write_text('# late drift')
        with patch.object(Cycle,'test_and_review',validate):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        e=self.queue.get('FT-D01')['evidence']
        self.assertNotEqual(e['candidate_stage'],'approved')
        self.assertFalse(e.get('reviewed'))

    def test_request_drift_remote_ambiguity_and_deadline_refuse(self):
        self.assertEqual(run_cycle(self.api,test_request='0'*64),'TEST_REFUSED')
        self.api.head = 'a'*40
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.api.head = None
        self.queue.update('FT-D01','BLOCKED_HUMAN',error=self.before['last_error'],evidence={'started':1})
        self.assertEqual(run_cycle(self.api,test_request=resume_fingerprint(self.queue.get('FT-D01'))),'TEST_REFUSED')
        self.assertEqual(self.api.calls,[])

    def test_review_timeout_keeps_uncertain_reservation(self):
        self.api.timeout=True
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        row=self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['failure']['exception'],'TimeoutExpired')
        self.assertEqual(row['evidence']['generations'],2)
        self.assertEqual(self.api.manager.summary()['active'],1)

    def test_observation_timeout_is_not_masked_by_worker_close(self):
        from test_p5_ft_d01 import Worker
        import subprocess
        with patch('scripts.p5_ft_d01.accept',side_effect=subprocess.TimeoutExpired('private',1)),patch.object(Worker,'close',side_effect=OSError('private')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        self.assertEqual(self.queue.get('FT-D01')['evidence']['failure']['exception'],'TimeoutExpired')
        self.assertEqual(self.api.calls,[])

    def test_candidate_reconciliation_requires_both_closed_generation_reservations(self):
        api=object.__new__(LiveAPI);api.quota=lambda:self.api.manager
        directory=self.root/'FT-D01'/self.before['evidence']['candidate_dir']
        with self.assertRaises(Exception):api.reconcile_candidate(directory)
        with self.api.manager._transaction() as db:
            db.execute("INSERT INTO sessions VALUES ('old','bat_lab','FT-D01:generation',1,2,'failure','NORMAL',NULL)")
            db.execute("INSERT INTO sessions VALUES ('new','bat_lab','FT-D01:generation',3,4,'success','NORMAL',NULL)")
        from subprocess import CompletedProcess
        snapshot={'own':2,'items':[dict(pid=1,parent=0,born=0,name='root',associated=False),dict(pid=2,parent=1,born=5,name='controller',associated=False)]}
        with patch.dict('os.environ',{'SystemRoot':str(self.root)}),patch('scripts.p5_ft_d01_api.subprocess.run',return_value=CompletedProcess([],0,json.dumps(snapshot),'')):
            self.assertEqual(api.reconcile_candidate(directory)['outcome'],'success')

    def test_observation_failure_receipt_identifies_fixed_child_and_exit_code(self):
        from scripts.p5_ft_d01_api import EvidenceWorker,ObservationCommandFailed
        from subprocess import CompletedProcess
        worker=object.__new__(EvidenceWorker)
        worker.verified,worker.cli,worker.repo,worker.env=True,'codex',self.root,{}
        worker.read_only=True
        with patch('scripts.p5_ft_d01_api.subprocess.run',return_value=CompletedProcess([],9,None,None)):
            with self.assertRaises(ObservationCommandFailed) as caught:
                worker.run_observation(['python','-I','-B','driver.py','native'])
        cycle=Cycle(self.api,self.queue,self.root,self.before['evidence'])
        cycle.failure(caught.exception,'acceptance')
        failure=self.queue.get('FT-D01')['evidence']['failure']
        self.assertEqual((failure['exit_code'],failure['observation']),(9,'native'))

    def test_preclaim_refusal_records_exact_phase_without_changing_state(self):
        from scripts.p5_ft_d01_api import RunnerWait
        self.api.runner_error=RunnerWait('host worker inventory unavailable or busy')
        self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),self.before)
        with self.queue.transaction() as db:
            data=json.loads(db.execute("SELECT detail FROM journal WHERE kind='TEST_REFUSED' ORDER BY seq DESC LIMIT 1").fetchone()[0])
        self.assertEqual((data['phase'],data['reason']),('runner','host_busy'))
        self.assertTrue((self.root/'FT-D01'/data['directory']/'test-refusal.json').is_file())

    def test_preclaim_http_refusal_has_status_but_no_raw_error(self):
        from scripts.p5_ft_d01_api import HttpFailure
        with patch.object(self.api,'authorize',side_effect=HttpFailure(403,'dbrouste/Bat-Lab-Control')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),self.before)
        with self.queue.transaction() as db:
            data=json.loads(db.execute("SELECT detail FROM journal WHERE kind='TEST_REFUSED' ORDER BY seq DESC LIMIT 1").fetchone()[0])
        self.assertEqual((data['phase'],data['http_status']),('authorization',403))

    def test_refusal_receipt_io_failure_does_not_unlock_or_leak_message(self):
        from scripts.p5_ft_d01_api import RunnerWait
        self.api.runner_error=RunnerWait('SECRET')
        with patch.object(Cycle,'workdir',side_effect=OSError('SECRET')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'),self.before)
        with self.queue.transaction() as db:
            data=json.loads(db.execute("SELECT detail FROM journal WHERE kind='TEST_REFUSED' ORDER BY seq DESC LIMIT 1").fetchone()[0])
        self.assertEqual(data['receipt_error'],'OSError')
        self.assertNotIn('SECRET',json.dumps(data))

    def test_claim_value_errors_distinguish_contention_from_changed_state(self):
        for message,reason in [('shared development worker busy','development_busy'),('FT-D01 test state changed or is ambiguous','task_changed')]:
            with patch.object(DevelopmentQueue,'test_ft_d01',side_effect=ValueError(message)):
                self.assertEqual(run_cycle(self.api,test_request=self.expected),'TEST_REFUSED')
            with self.queue.transaction() as db:
                data=json.loads(db.execute("SELECT detail FROM journal WHERE kind='TEST_REFUSED' ORDER BY seq DESC LIMIT 1").fetchone()[0])
            self.assertEqual((data['phase'],data['reason']),('claim',reason))
        self.assertEqual(self.queue.get('FT-D01'),self.before)

    def test_private_artifact_policy_keeps_all_denials_and_source_read_only(self):
        import tomllib
        from scripts.p5_ft_d01_api import EvidenceWorker
        worker=object.__new__(EvidenceWorker)
        worker.directory=self.root/'policy';worker.directory.mkdir()
        worker.repo=worker.directory/'source';worker.repo.mkdir()
        worker.home=worker.directory/'codex-home';worker.home.mkdir()
        worker.temp=worker.repo/'.worker-temp';worker.temp.mkdir()
        worker.env={'TEMP':str(worker.temp),'TMP':str(worker.temp)};worker.verified=True
        worker.configure(review=True)
        data=tomllib.loads((worker.home/'config.toml').read_text())
        fs=data['permissions']['p4-source']['filesystem']
        for name in (':root',':tmpdir',':slash_tmp'):self.assertEqual(fs[name],'deny')
        self.assertEqual(fs[str(worker.repo)],'read')
        self.assertEqual(fs[str(worker.home)],'deny')
        self.assertEqual(fs[str(worker.directory/'upstream')],'read')
        self.assertEqual(fs[str(worker.directory/'observations')],'write')
        self.assertFalse(data['permissions']['p4-source']['network']['enabled'])
        self.assertEqual(worker.env['TEMP'],str(worker.temp))
        self.assertEqual(worker.env['TMP'],str(worker.temp))
        self.assertFalse(worker.verified)
        self.assertIsNone(worker.read_only)
        self.assertIs(worker._configured_review, True)

    def test_observation_tests_and_review_reject_a_verified_write_profile(self):
        from scripts.p5_ft_d01_api import EvidenceWorker,IsolationUnavailable
        worker=object.__new__(EvidenceWorker);worker.verified=True;worker.read_only=False
        with patch('scripts.p5_ft_d01_api.subprocess.run') as run:
            with self.assertRaises(IsolationUnavailable):worker.run_observation([])
            with self.assertRaises(IsolationUnavailable):worker.run_tests('test.py')
            with self.assertRaises(IsolationUnavailable):worker.generate('fixed',self.root/'output',review=True)
            run.assert_not_called()

    def test_python_artifact_bootstrap_preserves_argv_and_temp_environment(self):
        import os,subprocess,sys
        from scripts.p5_ft_d01_api import EvidenceWorker
        worker=object.__new__(EvidenceWorker);worker.artifacts=self.root/'observations';worker.artifacts.mkdir()
        before={k:os.environ.get(k) for k in ('TEMP','TMP','TMPDIR')}
        program="import sys,tempfile,json;print(json.dumps({'argv':sys.argv,'temp':tempfile.gettempdir()}))"
        args=worker.artifact_args([sys.executable,'-I','-B','-c',program,'with space','last'])
        result=subprocess.run(args,capture_output=True,text=True,check=True)
        data=json.loads(result.stdout)
        self.assertEqual(data['argv'],['-c','with space','last'])
        self.assertEqual(Path(data['temp']),worker.artifacts)
        self.assertEqual(before,{k:os.environ.get(k) for k in before})
        script=self.root/'script.py';script.write_text(program)
        result=subprocess.run(worker.artifact_args([sys.executable,'-I','-B',script,'arg']),capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(result.stdout)['argv'],[str(script),'arg'])

    def test_observe_accepts_only_owned_artifact_root_and_cleans_its_child(self):
        from types import SimpleNamespace
        from scripts.p5_ft_d01_acceptance import observe
        source=self.root/'observe'/'source';source.mkdir(parents=True)
        artifacts=source.parent/'observations';artifacts.mkdir()
        def run(args):Path(args[-1]).write_text('{"synthetic":true}')
        worker=SimpleNamespace(artifacts=artifacts,run_observation=run)
        self.assertEqual(observe(worker,source,'reference'),{'synthetic':True})
        self.assertEqual(list(artifacts.iterdir()),[])
        worker.artifacts=self.root/'other-artifacts';worker.artifacts.mkdir()
        with self.assertRaises(WorkerCommandFailed):observe(worker,source,'reference')

    def test_observation_cleanup_does_not_mask_child_exit(self):
        from types import SimpleNamespace
        from scripts.p5_ft_d01_acceptance import observe
        from scripts.p5_ft_d01_api import ObservationCommandFailed
        source=self.root/'cleanup'/'source';source.mkdir(parents=True)
        artifacts=source.parent/'observations';artifacts.mkdir()
        def run(args):
            Path(args[-1]).parent.rmdir()
            raise ObservationCommandFailed(1,'reference')
        worker=SimpleNamespace(artifacts=artifacts,run_observation=run)
        with self.assertRaises(ObservationCommandFailed) as caught:observe(worker,source,'reference')
        self.assertEqual((caught.exception.returncode,caught.exception.observation),(1,'reference'))

    def test_reference_retry_is_explicit_bounded_and_preserves_original_receipt(self):
        from scripts.p5_ft_d01_api import ObservationCommandFailed
        with patch('scripts.p5_ft_d01.accept',side_effect=ObservationCommandFailed(1,'reference')):
            self.assertEqual(run_cycle(self.api,test_request=self.expected),'BLOCKED_HUMAN')
        first=self.queue.get('FT-D01');failure=first['evidence']['failure']
        request=resume_fingerprint(first)
        with patch('scripts.p5_ft_d01.accept',side_effect=ObservationCommandFailed(1,'reference')):
            self.assertEqual(run_cycle(self.api,test_request=request),'BLOCKED_HUMAN')
        after=self.queue.get('FT-D01');e=after['evidence']
        self.assertEqual(e['generations'],2)
        self.assertEqual(e['candidate'],self.before['evidence']['candidate'])
        self.assertEqual(e['reference_retry']['failure'],failure)
        self.assertTrue((self.root/'FT-D01'/failure['directory']/'failure.json').is_file())
        self.assertEqual(run_cycle(self.api,test_request=resume_fingerprint(after)),'TEST_REFUSED')
        self.assertEqual(self.api.calls,[])
