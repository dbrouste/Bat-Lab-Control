"""Synthetic one-shot recovery and bounded failure receipts; no model calls."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from control_queue.development import DevelopmentQueue, resume_fingerprint
from control_queue.schema import digest
from scripts.p5_ft_d01 import Cycle, run_cycle
from scripts.p5_ft_d01_api import EvidenceWorker, LiveAPI, ModelCommandFailed, recovery_quiescent
from scripts.p5_ft_d01_api import RunnerWait
from scripts.p5_ft_d01_scope import DEFINITION, hashes
from test_p5_ft_d01 import API, Worker


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = API(self.root)
        self.queue = DevelopmentQueue(self.root / 'development.sqlite3')
        self.queue.register(DEFINITION)
        cycle = Cycle(self.api, self.queue, self.root, {})
        baseline = cycle.baseline()
        self.attempt = cycle.workdir()
        source, _ = cycle.stage_source(self.attempt, baseline)
        (source / 'bat_analyser/tracker_evidence.py').write_text('# partial synthetic edit')
        (self.attempt / 'generation.txt').write_bytes(b'')
        cycle.save('BLOCKED_HUMAN', generations=1,
                   reason='controller operation failed; inspect fixed stage')
        self.before = self.queue.get('FT-D01')
        self.request = {'expected': resume_fingerprint(self.before), 'attempt': self.attempt.name,
                        'source': digest(hashes(cycle.staged_files(source)))}
        self.api.reconcile_attempt = lambda directory: {'outcome': 'failure', 'descendants': 'stopped'}
        self.emit = patch('ai_quota.runtime.emit').start()
        self.addCleanup(patch.stopall)

    def test_one_generation_registers_candidate_without_tests_review_or_publication(self):
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        self.assertTrue(row['evidence']['candidate'])
        self.assertEqual(row['evidence']['generations'], 2)
        self.assertEqual(self.api.calls, ['generate'])
        self.assertEqual(row['attempts'], self.before['attempts'] + 1)
        self.assertEqual(row['evidence']['baseline'], self.before['evidence']['baseline'])
        self.assertTrue((self.attempt / 'source/bat_analyser/tracker_evidence.py').exists())
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'RESUME_REFUSED')
        self.assertEqual(run_cycle(self.api), 'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls, ['generate'])

    def test_nonzero_exit_records_code_and_fixed_diagnostics_without_secrets(self):
        error = ModelCommandFailed(17, '401 authentication failed Bearer SECRET sk-private')
        with patch.object(Worker, 'generate', side_effect=error):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        failure = row['evidence']['failure']
        receipt = self.root / 'FT-D01' / failure['directory'] / 'failure.json'
        body = receipt.read_text()
        self.assertEqual(failure['operation'], 'generation')
        self.assertEqual(failure['exit_code'], 17)
        self.assertEqual(failure['diagnostics'], ['authentication'])
        self.assertNotIn('SECRET', body)
        self.assertNotIn('sk-private', json.dumps(row))
        self.assertEqual(row['evidence']['generations'], 2)
        self.assertFalse(row['evidence'].get('candidate'))
        self.assertEqual(run_cycle(self.api), 'BLOCKED_HUMAN')

    def test_other_exception_has_distinct_type_without_message(self):
        with patch.object(Worker, 'generate', side_effect=FileNotFoundError(2, 'SECRET')):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        failure = self.queue.get('FT-D01')['evidence']['failure']
        self.assertEqual((failure['exception'], failure['errno']), ('FileNotFoundError', 2))
        self.assertNotIn('SECRET', json.dumps(failure))

    def test_reconciliation_refuses_drift_remote_ambiguity_or_live_descendants(self):
        for field in ('source', 'expected'):
            request = {**self.request, field: '0' * 64}
            self.assertEqual(run_cycle(self.api, resume_request=request), 'RESUME_REFUSED')
        self.api.head = 'a' * 40
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'RESUME_REFUSED')
        self.api.head = None
        self.api.reconcile_attempt = lambda directory: (_ for _ in ()).throw(RuntimeError('busy'))
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'RESUME_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'), self.before)
        self.assertEqual(self.api.calls, [])

    def test_queue_cas_rejects_changed_record_and_second_resume(self):
        self.queue.resume_ft_d01(self.request['expected'], {'candidate_only': True})
        with self.assertRaises(ValueError):
            self.queue.resume_ft_d01(self.request['expected'], {})
        self.assertEqual(self.queue.get('FT-D01')['attempts'], self.before['attempts'] + 1)
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        self.assertEqual(run_cycle(self.api), 'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls, [])  # Crash after CAS never starts a later generation.

    def test_concurrent_resume_has_exactly_one_winner(self):
        def resume():
            try:
                DevelopmentQueue(self.root/'development.sqlite3').resume_ft_d01(self.request['expected'], {'candidate_only': True})
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sum(workers.map(lambda _: resume(), range(2))), 1)

    def test_crash_replay_terminalizes_even_when_receipt_setup_fails(self):
        self.queue.resume_ft_d01(self.request['expected'], {'candidate_only':True})
        with patch.object(Cycle, 'workdir', side_effect=OSError('SECRET')):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        self.assertEqual(self.queue.get('FT-D01')['state'], 'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls, [])

    def test_initial_failure_terminalizes_even_when_all_receipt_storage_fails(self):
        with patch.object(Cycle, 'failure', side_effect=OSError('SECRET')), patch.object(Worker, 'generate', side_effect=RuntimeError('SECRET')):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        self.assertEqual(self.queue.get('FT-D01')['state'], 'BLOCKED_HUMAN')
        self.assertEqual(self.queue.get('FT-D01')['evidence']['generations'], 2)
        self.assertEqual(self.api.manager.summary()['active'], 0)

    def test_runner_deferral_terminalizes_even_when_receipt_setup_fails(self):
        with patch.object(Cycle, 'failure', side_effect=OSError('SECRET')), patch.object(Cycle, 'execute', side_effect=RunnerWait('synthetic')):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        self.assertEqual(self.api.calls, [])

    def test_timeout_records_receipt_and_preserves_uncertain_reservation(self):
        with patch.object(Worker, 'generate', side_effect=subprocess.TimeoutExpired('SECRET', 1)):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['failure']['exception'], 'TimeoutExpired')
        self.assertEqual(self.api.manager.summary()['active'], 1)

    def test_receipt_io_failure_never_masks_timeout_or_retains_raw_output(self):
        original = Path.open
        def open_path(path, *args, **kwargs):
            if path.name == 'failure.json':
                raise OSError('SECRET DISK ERROR')
            return original(path, *args, **kwargs)
        def fail(worker, prompt, output, **kwargs):
            output.write_text('RAW PRIVATE MESSAGE')
            raise subprocess.TimeoutExpired('SECRET ARGV', 1)
        with patch.object(Path, 'open', open_path), patch.object(Worker, 'generate', fail):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        self.assertEqual(row['evidence']['failure']['exception'], 'TimeoutExpired')
        self.assertEqual(row['evidence']['failure']['receipt_io_error'], 'OSError')
        self.assertEqual(self.api.manager.summary()['active'], 1)
        directory = self.root/'FT-D01'/row['evidence']['failure']['directory']
        self.assertFalse((directory/'codex-home/generation.txt').exists())
        self.assertNotIn('SECRET', json.dumps(row))

    def _interrupt(self, exc, *, deny_unlink=False):
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if deny_unlink and path.name == 'generation.txt':
                raise PermissionError(13, 'SECRET CLEANUP ERROR')
            return original(path, *args, **kwargs)
        def fail(worker, prompt, output, **kwargs):
            output.write_text('RAW PRIVATE MESSAGE')
            raise exc
        with patch.object(Path, 'unlink', unlink), patch.object(Worker, 'generate', fail):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        row = self.queue.get('FT-D01')
        failure = row['evidence']['failure']
        self.assertEqual(failure['exception'], type(exc).__name__)
        self.assertEqual(self.api.manager.summary()['active'], 1)
        self.assertNotIn('SECRET', json.dumps(row))
        output = self.root/'FT-D01'/failure['directory']/'codex-home/generation.txt'
        self.assertEqual(output.exists(), deny_unlink)
        if deny_unlink:
            self.assertEqual(failure['output_cleanup_errno'], 13)
            self.assertTrue(failure['output_confined'])

    def test_keyboard_interrupt_cleans_output_and_keeps_uncertain_reservation(self):
        self._interrupt(KeyboardInterrupt('SECRET'))

    def test_system_exit_unlink_failure_confines_output_without_masking_exit(self):
        self._interrupt(SystemExit('SECRET'), deny_unlink=True)

    def test_successful_model_with_unlink_failure_records_confined_cleanup_error(self):
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if path.name == 'generation.txt':
                raise PermissionError(13, 'SECRET')
            return original(path, *args, **kwargs)
        def success(worker, prompt, output, **kwargs):
            output.write_text('PRIVATE FINAL MESSAGE')
            return 'synthetic successful return'
        with patch.object(Path, 'unlink', unlink), patch.object(Worker, 'generate', success):
            self.assertEqual(run_cycle(self.api, resume_request=self.request), 'BLOCKED_HUMAN')
        failure = self.queue.get('FT-D01')['evidence']['failure']
        self.assertEqual(failure['exception'], 'PermissionError')
        self.assertEqual(failure['output_cleanup_errno'], 13)
        self.assertTrue(failure['output_confined'])
        self.assertEqual(self.api.manager.summary()['active'], 0)

    def test_os_error_attributes_are_numeric_only(self):
        error = OSError('SECRET')
        error.errno, error.winerror = 'SECRET', {'secret':'SECRET'}
        cycle = Cycle(self.api, self.queue, self.root, self.before['evidence'])
        cycle.failure(error, 'generation')
        failure = self.queue.get('FT-D01')['evidence']['failure']
        self.assertIsNone(failure['errno'])
        self.assertIsNone(failure['winerror'])
        self.assertNotIn('SECRET', json.dumps(failure))

    def test_source_is_rehashed_after_process_reconciliation(self):
        def reconcile(directory):
            (directory/'source/bat_analyser/tracker_evidence.py').write_text('# changed during check')
            return {'descendants': 'stopped'}
        self.api.reconcile_attempt = reconcile
        self.assertEqual(run_cycle(self.api, resume_request=self.request), 'RESUME_REFUSED')
        self.assertEqual(self.queue.get('FT-D01'), self.before)

    def test_recovery_quiescence_refuses_orphans_reused_parents_and_service_children(self):
        def row(pid, parent, born, name='synthetic.exe'):
            return dict(pid=pid, parent=parent, born=born, name=name, associated=False)
        rows = [row(1,0,0), row(2,1,30)]
        snapshot = {'own':2, 'items': rows}
        self.assertTrue(recovery_quiescent(snapshot, 10))
        rows.append(row(3,99,20,'cmd.exe'))
        self.assertFalse(recovery_quiescent(snapshot, 10))
        rows[-1] = row(3,2,20)  # Parent PID reused after child birth.
        self.assertFalse(recovery_quiescent(snapshot, 10))
        rows[-1] = row(3,1,20)
        self.assertTrue(recovery_quiescent(snapshot, 10))
        rows.append(row(4,1,1,'codex-windows-sandbox-service.exe'))
        rows[-2] = row(3,4,20)
        self.assertFalse(recovery_quiescent(snapshot, 10))
        rows.append(row(5,4,5,'older-intermediary.exe'))
        rows[-3] = row(3,5,20)
        self.assertFalse(recovery_quiescent(snapshot, 10))

    def test_preexisting_orphan_with_reused_parent_is_not_a_generation_descendant(self):
        def row(pid,parent,born):
            return dict(pid=pid,parent=parent,born=born,name='synthetic.exe',associated=False)
        snapshot={'own':2,'items':[row(1,99,1),row(2,1,30),row(3,4,5),row(4,1,20),row(5,3,21)]}
        self.assertTrue(recovery_quiescent(snapshot,10))
        snapshot['items'][-1]['born']=15  # The same ambiguity on a new child is refused.
        snapshot['items'][-1]['parent']=4
        self.assertFalse(recovery_quiescent(snapshot,10))

    def test_evidence_worker_retains_existing_signature_and_discards_raw_streams(self):
        worker = object.__new__(EvidenceWorker)
        worker.verified, worker.cli, worker.repo, worker.env = True, 'codex', self.root, {}
        worker.read_only = True
        result = subprocess.CompletedProcess([], 23, 'PRIVATE OUTPUT', 'unexpected argument SECRET')
        with patch('scripts.p5_ft_d01_api.subprocess.run', return_value=result):
            with self.assertRaises(ModelCommandFailed) as caught:
                worker.generate('synthetic', self.root/'output', review=True, timeout=1)
        self.assertEqual(caught.exception.returncode, 23)
        self.assertEqual(caught.exception.diagnostics, ['configuration'])
        self.assertNotIn('SECRET', str(caught.exception))
        self.assertFalse(hasattr(caught.exception, 'stderr'))

    def test_live_reconciliation_requires_closed_reservation_and_clear_processes(self):
        api = object.__new__(LiveAPI)
        api.quota = lambda: self.api.manager
        with self.assertRaisesRegex(Exception, 'reservation'):
            api.reconcile_attempt(self.attempt)
        with self.api.manager._transaction() as db:
            db.execute("INSERT INTO sessions VALUES ('synthetic','bat_lab','FT-D01:generation',1,2,'failure','NORMAL',NULL)")
        snapshot = {'own':2, 'items':[
            dict(pid=1,parent=0,born=0,name='root',associated=False),
            dict(pid=2,parent=1,born=3,name='controller',associated=False)]}
        completed = subprocess.CompletedProcess([], 0, json.dumps(snapshot), '')
        with patch.dict('os.environ', {'SystemRoot': str(self.root)}), patch('scripts.p5_ft_d01_api.subprocess.run', return_value=completed):
            self.assertEqual(api.reconcile_attempt(self.attempt)['outcome'], 'failure')
            completed.stdout = '{}'
            with self.assertRaisesRegex(Exception, 'descendants'):
                api.reconcile_attempt(self.attempt)
