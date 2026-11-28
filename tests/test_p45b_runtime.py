"""Production gating and one-shot restart behavior, no external data or model."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import base64
import io
import zipfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import p45b_runtime as runtime
from scripts.p4_technical import DeploymentBlocked
from scripts.p45b_sandbox import ScientificWorker
from ai_quota.engine import Decision
from ai_quota.engine import Manager,Policy,Project,Snapshot,Window
import time
from ai_quota.runtime import QuotaDeferred


class RuntimeTests(unittest.TestCase):
    def test_production_review_identity_covers_existing_source_files(self):
        root=Path(runtime.__file__).resolve().parents[1]
        self.assertEqual(len(runtime.code_identity(root)),64)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.api=SimpleNamespace(__file__=str(self.root/'source/scripts/entry.py'),request=Mock(),already_blocked=Mock(return_value=False))
        self.state=self.root/'state';self.state.mkdir()
        self.env=patch.dict(os.environ,{'BATLAB_CONTROL_STATE_DIR':str(self.state),'BATLAB_P45A_PROTOCOL':'fictional-protocol',
            'BATLAB_QUOTA_MODE':'active',
            'BATLAB_P45A_DATASET':'fictional-calibration','BATLAB_P45A_PROCESSING':'fictional-source',
            'BATLAB_P45A_GEOMETRY':'fictional-geometry'})
        self.env.start();self.addCleanup(self.env.stop)
        gate=patch.object(runtime,'require_technical_completion')
        gate.start();self.addCleanup(gate.stop)

    def test_blocker_precedes_all_state_data_policy_quota_or_process_operations(self):
        self.api.already_blocked.return_value=True
        with patch.object(runtime,'state_directory') as state,patch.object(runtime,'load_reference') as reference, \
             patch.object(runtime,'scientific_admission') as quota:
            runtime.run_cycle(self.api)
        state.assert_not_called();reference.assert_not_called();quota.assert_not_called();self.api.request.assert_not_called()

    def test_existing_attempt_never_replays_even_if_global_blocker_closed(self):
        work=self.state/'p45b-diagnostic-v1';work.mkdir();(work/'started.json').write_text('{}')
        with patch.object(runtime,'load_reference') as reference,patch.object(runtime,'scientific_admission') as quota:
            with self.assertRaisesRegex(DeploymentBlocked,'never replay'):runtime.run_cycle(self.api)
        reference.assert_not_called();quota.assert_not_called()

    def test_revocation_or_missing_exact_review_prevents_reference_read(self):
        with patch.object(runtime,'verified_approval',return_value=False),patch.object(runtime,'load_reference') as reference:
            with self.assertRaisesRegex(DeploymentBlocked,'revoked'):runtime.run_cycle(self.api)
        reference.assert_not_called()
        with patch.object(runtime,'verified_approval',return_value=True),patch.object(runtime,'require_policy'), \
             patch.object(runtime,'require_review',side_effect=DeploymentBlocked('review')),patch.object(runtime,'load_reference') as reference:
            with self.assertRaises(DeploymentBlocked):runtime.run_cycle(self.api)
        reference.assert_not_called()

    def test_unknown_real_quota_does_not_launch_scientific_process_or_reserve_attempt(self):
        bundle={'preflight':{'negative_wavs':184}}
        with patch.object(runtime,'verified_approval',return_value=True),patch.object(runtime,'require_policy'), \
             patch.object(runtime,'require_review',return_value={'source_sha256':'fictional'}), \
             patch.object(runtime,'load_reference',return_value=bundle),patch.object(runtime,'validate_bundle'), \
             patch.object(runtime,'scientific_admission',side_effect=QuotaDeferred(Decision(False,'UNKNOWN','unknown real telemetry'))), \
             patch('scripts.p45b_sandbox.ScientificWorker') as worker:
            with self.assertRaises(QuotaDeferred):runtime.run_cycle(self.api)
        worker.assert_not_called();self.assertFalse((self.state/'p45b-diagnostic-v1/started.json').exists())

    def test_revocation_after_native_probe_prevents_started_receipt_and_science(self):
        bundle={'preflight':{}}
        fake=Mock()
        fake.bootstrap.return_value='fictional source-only bootstrap passed'
        snapshot={'root':self.root/'frozen','index':self.root/'source-index.json','index_sha256':'a'*64}
        @contextmanager
        def admitted(_,**kwargs):yield SimpleNamespace(reservation='fictional')
        with patch.object(runtime,'verified_approval',side_effect=[True,True,False]),patch.object(runtime,'require_policy'), \
             patch.object(runtime,'require_review',return_value={'source_sha256':'fictional'}), \
             patch.object(runtime,'load_reference',return_value=bundle),patch.object(runtime,'validate_bundle'), \
             patch.object(runtime,'scientific_admission',admitted),patch('scripts.p45b_sources.export',return_value=snapshot), \
             patch('scripts.p45b_sandbox.ScientificWorker',return_value=fake):
            with self.assertRaisesRegex(DeploymentBlocked,'during isolation'):runtime.run_cycle(self.api)
        fake.probe.assert_called_once();fake.command.assert_not_called()
        self.assertFalse((self.state/'p45b-diagnostic-v1/started.json').exists())

    def test_local_gate_rechecks_real_reserve_without_new_ai_session_or_budget_override(self):
        policy=Policy(20,120,('short','weekly'),{'bat_lab':Project(24,600,1)})
        quota=Manager(self.state/'gate-quota.sqlite3',policy)
        now=time.time()
        fresh=Snapshot(now,(Window('short',99,now+18000),Window('weekly',59,now+600000)))
        previous=quota.acquire('bat_lab','fictional-completed-review',fresh,necessary=True,observation=False,now=now)
        self.assertTrue(previous.allowed)
        quota.finish(previous.reservation,'success')
        with patch.object(runtime,'collect',return_value=fresh),self.assertRaises(QuotaDeferred):
            runtime.scientific_quota_gate(quota,'preflight')
        fresh=Snapshot(time.time(),fresh.windows)
        before=quota.summary()['sessions']
        with patch.object(runtime,'collect',return_value=fresh):
            receipt=runtime.scientific_quota_gate(quota,'preflight')
        self.assertTrue(receipt['allowed']);self.assertFalse(receipt['ai_session_created'])
        self.assertEqual(quota.summary()['sessions'],before)
        # The real AI lane retains its original pacing and budgets.
        delayed=quota.acquire('bat_lab','fictional-next-model',fresh,necessary=True,observation=False,now=now+1)
        self.assertFalse(delayed.allowed)
        depleted=Snapshot(time.time(),(Window('short',20,now+18000),Window('weekly',59,now+600000)))
        with patch.object(runtime,'collect',return_value=depleted),self.assertRaises(QuotaDeferred):
            runtime.scientific_quota_gate(quota,'launch')
        with patch.object(runtime,'collect',return_value=None),self.assertRaises(QuotaDeferred):
            runtime.scientific_quota_gate(quota,'launch')

    def test_launch_gate_refusal_after_bootstrap_prevents_any_scientific_attempt(self):
        bundle={'preflight':{}}
        fake=Mock();fake.bootstrap.return_value='fictional source-only bootstrap passed'
        snapshot={'root':self.root/'frozen','index':self.root/'source-index.json','index_sha256':'a'*64}
        refusal=QuotaDeferred(Decision(False,'WAITING_FOR_QUOTA','personal reserve reached'))
        with patch.object(runtime,'verified_approval',return_value=True),patch.object(runtime,'require_policy'), \
             patch.object(runtime,'require_review',return_value={'source_sha256':'fictional'}), \
             patch.object(runtime,'load_reference',return_value=bundle),patch.object(runtime,'validate_bundle'), \
             patch.object(runtime,'scientific_quota_gate',side_effect=[{'allowed':True},refusal]) as gate, \
             patch('scripts.p45b_sources.export',return_value=snapshot),patch('scripts.p45b_sandbox.ScientificWorker',return_value=fake):
            with self.assertRaises(QuotaDeferred):runtime.run_cycle(self.api)
        self.assertEqual([call.args[1] for call in gate.call_args_list],['preflight','launch'])
        fake.bootstrap.assert_called_once();fake.command.assert_not_called()
        self.assertFalse((self.state/'p45b-diagnostic-v1/started.json').exists())

    def test_local_gate_never_ignores_active_or_uncertain_model_reservation(self):
        now=time.time();policy=Policy(20,120,('short','weekly'),{'bat_lab':Project(24,600,1)})
        quota=Manager(self.state/'busy-quota.sqlite3',policy)
        fresh=Snapshot(now,(Window('short',99,now+18000),Window('weekly',59,now+600000)))
        active=quota.acquire('bat_lab','fictional-active-model',fresh,necessary=True,observation=False,now=now)
        with patch.object(runtime,'collect',return_value=fresh),self.assertRaises(QuotaDeferred):
            runtime.scientific_quota_gate(quota,'preflight')
        self.assertEqual(quota.summary()['active'],1)
        quota.finish(active.reservation,'success')

    def test_revocation_during_final_quota_collection_prevents_started_and_launch(self):
        bundle={'preflight':{}}
        fake=Mock();fake.bootstrap.return_value='fictional bootstrap passed'
        snapshot={'root':self.root/'frozen','index':self.root/'source-index.json','index_sha256':'a'*64}
        approval=[True]
        def gate(quota,phase):
            if phase=='launch':approval[0]=False
            return {'allowed':True,'phase':phase,'ai_session_created':False}
        with patch.object(runtime,'verified_approval',side_effect=lambda _:approval[0]),patch.object(runtime,'require_policy'), \
             patch.object(runtime,'require_review',return_value={'source_sha256':'fictional'}), \
             patch.object(runtime,'load_reference',return_value=bundle),patch.object(runtime,'validate_bundle'), \
             patch.object(runtime,'scientific_quota_gate',side_effect=gate), \
             patch('scripts.p45b_sources.export',return_value=snapshot),patch('scripts.p45b_sandbox.ScientificWorker',return_value=fake):
            with self.assertRaisesRegex(DeploymentBlocked,'final quota'):runtime.run_cycle(self.api)
        fake.command.assert_not_called()
        self.assertFalse((self.state/'p45b-diagnostic-v1/started.json').exists())

    def test_scientific_profile_has_no_dataset_root_no_auth_and_no_network(self):
        worker=object.__new__(ScientificWorker)
        worker.repo=self.root/'source';worker.home=self.root/'config';worker.home.mkdir()
        worker.temp=self.root/'temp';worker.output=self.root/'output';worker.git_root=self.root/'git-runtime'
        worker.reads=[self.root/'dataset/calibration/wav/one.wav',self.root/'dataset/calibration/annotations/one.json']
        worker.configure()
        import tomllib
        config=tomllib.loads((worker.home/'config.toml').read_text())
        profile=config['permissions']['p45b-science']
        self.assertEqual(profile['filesystem'][':root'],'deny')
        self.assertNotIn(str(self.root/'dataset'),profile['filesystem'])
        self.assertEqual(profile['filesystem'][str(worker.repo)],'read')
        self.assertFalse(profile['network']['enabled'])
        self.assertFalse((worker.home/'auth.json').exists())
        with self.assertRaises(RuntimeError):worker.generate('forbidden model')

    def test_artifact_protocol_rejects_escape_links_duplicates_and_missing_result(self):
        def packed(extra=None):
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,'w') as archive:
                for name in ('summary.json','events.csv','events.json','records.csv','report.html'):
                    archive.writestr(name,'fictional')
                if extra is not None:archive.writestr(extra,'fictional')
            return runtime.ARTIFACT_MARKER+base64.b64encode(buffer.getvalue()).decode()
        output=self.root/'accepted'
        log=runtime.persist_artifact(output,'P45B_PROGRESS: fictional\n'+packed())
        self.assertNotIn(runtime.ARTIFACT_MARKER,log)
        self.assertEqual(len(list(output.iterdir())),5)
        for name in ('../escape.json','C:/escape.json','annotations.json','events.json'):
            with self.subTest(name=name),self.assertRaises(DeploymentBlocked):runtime.persist_artifact(self.root/'refused',packed(name))
        with self.assertRaises(DeploymentBlocked):runtime.persist_artifact(self.root/'missing','no artifact')
        with self.assertRaises(DeploymentBlocked):runtime.persist_artifact(self.root/'duplicate',packed()+'\n'+packed())
        link=zipfile.ZipInfo('representative-00.svg');link.external_attr=0o120777<<16
        with self.assertRaises(DeploymentBlocked):runtime.persist_artifact(self.root/'symlink',packed(link))


if __name__=='__main__':unittest.main()
