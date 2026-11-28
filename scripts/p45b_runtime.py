"""Single-task P4.5b supervisor, persistent one-shot reservation and live gates."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid
import base64
import io
import re
import zipfile
from contextlib import contextmanager

from ai_quota.runtime import state_directory, QuotaDeferred, manager
from ai_quota.provider import collect
from ai_quota.engine import decide, Decision
from control_queue.development import cycle_lock, DevelopmentQueue
from scripts.p4_authorization import authorize, verified_approval
from scripts.p4_technical import require_policy, DeploymentBlocked, PREFLIGHT
from scripts.p45b_scope import load_reference, strict_json, validate_bundle
from scripts.p45a_v4_reference_benchmark import canonical, read_verified_bytes, MAX_METADATA_BYTES

REVIEWED_FILES = ('scripts/p45b_scope.py','scripts/p45b_diagnostic.py','scripts/p45b_runtime.py',
    'scripts/p45b_sandbox.py','scripts/p45b_features.py','scripts/p45b_preflight.py',
    'scripts/p4_authorization.py','scripts/p4_policy.py','scripts/p4_technical.py',
    'scripts/p4_source_worker.py','scripts/run-p4-cadence.py')
REVIEWED_FILES += ('scripts/p45a_v4_reference_benchmark.py','ai_quota/engine.py','ai_quota/provider.py',
                  'ai_quota/runtime.py','control_queue/development.py','control_queue/controller.py')
REVIEWED_FILES += ('scripts/p45b_io.py',)
REVIEWED_FILES += ('scripts/p45b_sources.py',)
ARTIFACT_MARKER='P45B_ARTIFACT_V1:'
MAX_ARTIFACT_BYTES=96*1024*1024


def persist_artifact(output,text):
    """Bounded, flat artifact protocol; never extract untrusted paths or links."""
    lines=[line for line in text.splitlines() if line.startswith(ARTIFACT_MARKER)]
    if len(lines)!=1 or len(lines[0])>MAX_ARTIFACT_BYTES*2:
        raise DeploymentBlocked('missing or oversized scientific artifact')
    raw=base64.b64decode(lines[0][len(ARTIFACT_MARKER):],validate=True)
    if len(raw)>MAX_ARTIFACT_BYTES:raise DeploymentBlocked('scientific artifact exceeds size bound')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries=archive.infolist()
        names=[entry.filename for entry in entries]
        required={'summary.json','events.csv','events.json','records.csv','report.html'}
        if (not required<=set(names) or len(names)!=len(set(names)) or len(names)>32
                or sum(e.file_size for e in entries)>MAX_ARTIFACT_BYTES):
            raise DeploymentBlocked('scientific artifact schema or total size refused')
        for entry in entries:
            if (entry.filename not in required and not re.fullmatch(r'representative-[0-9]{2}[.]svg',entry.filename)
                    or entry.is_dir() or entry.file_size>MAX_ARTIFACT_BYTES
                    or (entry.external_attr>>16)&0o170000==0o120000):
                raise DeploymentBlocked('scientific artifact entry refused')
        output=Path(output)
        if output.exists():raise DeploymentBlocked('scientific output already exists')
        output.mkdir()
        for entry in entries:
            with (output/entry.filename).open('xb') as handle:handle.write(archive.read(entry))
    return '\n'.join(line for line in text.splitlines() if not line.startswith(ARTIFACT_MARKER))+'\n'


def code_identity(root):
    h=hashlib.sha256()
    for name in REVIEWED_FILES:
        h.update(name.encode()+b'\0'+(Path(root)/name).read_bytes())
    return h.hexdigest()


def require_review(root):
    review=strict_json((Path(root)/'docs/p4/production-review.json').read_bytes())
    if (review.get('approved') is not True or review.get('source_sha256') != code_identity(root)
            or review.get('reviewer') != 'independent_review' or not review.get('reviewed_commit')):
        raise DeploymentBlocked('exact scientific source requires independent approval')
    return review


def require_technical_completion(state):
    try:
        row=DevelopmentQueue(Path(state)/'development.sqlite3').get(PREFLIGHT['id'])
    except (KeyError,OSError):
        raise DeploymentBlocked('technical preflight task has no verified completion') from None
    if row['state']!='COMPLETED' or not row['evidence'].get('merge_commit'):
        raise DeploymentBlocked('technical preflight task not completed in protected main')


def scientific_quota_gate(quota,phase):
    """Real reserve gate for local computation; never create a provider session."""
    if quota.policy.reserve_percent!=20 or quota.policy.overdrive(time.time()):
        raise DeploymentBlocked('P45b requires the 20 percent reserve with no overdrive')
    if os.environ.get('BATLAB_QUOTA_MODE')!='active':
        raise DeploymentBlocked('active quota policy required for scientific admission')
    snapshot=collect()
    now=time.time()
    decision=decide(quota.policy,snapshot,now)
    quota.record_snapshot(snapshot)
    # An uncertain model worker is never ignored or cleared by this local lane.
    summary=quota.summary()
    if decision.allowed and summary['active']:
        decision=Decision(False,'BUSY','active or uncertain AI reservation',retry_at=now+600)
    if decision.allowed and summary['last_finished'] is not None and snapshot.observed_at<=summary['last_finished']:
        decision=Decision(False,'UNKNOWN','fresh quota reading required after previous session',retry_at=now+600)
    receipt=dict(phase=phase,allowed=decision.allowed,mode=decision.mode,reason=decision.reason,
        checked_at=now,reserve_percent=20,ai_session_created=False,retry_at=decision.retry_at)
    if snapshot is not None:
        receipt.update(observed_at=snapshot.observed_at,windows=[dict(name=w.name,
            remaining_percent=w.remaining_percent,resets_at=w.resets_at) for w in snapshot.windows])
    print('P45B_QUOTA_GATE: '+json.dumps(receipt,sort_keys=True),flush=True)
    if not decision.allowed:raise QuotaDeferred(decision)
    return receipt


@contextmanager
def scientific_admission(quota):
    # The caller already holds the shared kernel lock. The exclusive started
    # receipt below reserves the scientific attempt, rather than an AI session.
    yield scientific_quota_gate(quota,'preflight')


def run_cycle(api):
    root=Path(api.__file__).resolve().parents[1]
    # Never reach a historic task selector, receipt, model generator or benchmark.
    blocker=api.already_blocked()
    if blocker:
        print('P45B_SCIENTIFIC_PAUSED: blocker remains open',flush=True)
        return
    state=state_directory()
    with cycle_lock(state/'p4-development.lock') as locked:
        if not locked:
            print('P45B_WAIT: another supervisor owns the lock',flush=True); return
        work=state/'p45b-diagnostic-v1'
        if (work/'completed.json').is_file():
            print('P45B_COMPLETED: no replay',flush=True); return
        if (work/'started.json').exists():
            raise DeploymentBlocked('P45b attempt already reserved; reconcile partial execution, never replay')
        require_technical_completion(state)
        issue=api.request('GET','/issues/124')
        if not verified_approval(issue): raise DeploymentBlocked('P45b authorization revoked')
        require_policy(api)
        review=require_review(root)
        required=('BATLAB_P45A_PROTOCOL','BATLAB_P45A_DATASET','BATLAB_P45A_PROCESSING','BATLAB_P45A_GEOMETRY')
        if any(not os.environ.get(k) for k in required): raise DeploymentBlocked('explicit scoped roots unavailable')
        # Fixed prior artifact location, not a caller-selected payload or directory search.
        bundle=load_reference(Path(os.environ['BATLAB_P45A_PROTOCOL']),state/'p45a/report/summary.json')
        validate_bundle(bundle)
        decision=authorize('p45b','calibration_diagnostic',approval_open=True,scientific_blocked=False,
                           preflight_verified=True,independent_review=True,tests_verified=True)
        if not decision.allowed: raise DeploymentBlocked(decision.reason)
        quota=manager()
        if quota.policy.reserve_percent!=20 or quota.policy.overdrive(time.time()):
            raise DeploymentBlocked('P45b requires the 20 percent reserve with no overdrive')
        with scientific_admission(quota) as quota_preflight:
            # Repeat live authorization after quota RPC and before process launch.
            if not verified_approval(api.request('GET','/issues/124')) or api.already_blocked():
                raise DeploymentBlocked('scientific authorization changed before launch')
            work.mkdir(exist_ok=True)
            from scripts.p45b_sources import export
            snapshot=export(Path(os.environ['BATLAB_P45A_PROCESSING']),Path(os.environ['BATLAB_P45A_GEOMETRY']),
                            work/('frozen-code-'+uuid.uuid4().hex))
            bundle['frozen_source_index']=str(snapshot['index'])
            bundle['frozen_source_index_sha256']=snapshot['index_sha256']
            bundle['controller_source_sha256']=review['source_sha256']
            bundle_raw=(canonical(bundle)+'\n').encode()
            bundle_path=work/'calibration-evidence.json'
            # Each pre-execution bootstrap may be retried without scientific
            # replay; only started.json reserves an irreversible real attempt.
            bundle_path=work/('calibration-evidence-'+uuid.uuid4().hex+'.json')
            with bundle_path.open('xb') as handle: handle.write(bundle_raw)
            digest=hashlib.sha256(bundle_raw).hexdigest()
            from scripts.p45b_sandbox import ScientificWorker
            worker=ScientificWorker(root,work/('scientific-process-'+uuid.uuid4().hex),bundle_path=bundle_path,bundle=bundle,
                dataset=Path(os.environ['BATLAB_P45A_DATASET']),processing=snapshot['root']/'processing',
                geometry=snapshot['root']/'geometry')
            worker.probe(review=True)
            bootstrap=worker.bootstrap(snapshot['root']/'processing',snapshot['root']/'geometry',snapshot['index'],snapshot['index_sha256'],
                                       bundle.get('reference_environment',{}).get('packages',{}))
            (work/'bootstrap.log').write_text(bootstrap,encoding='utf-8')
            if not verified_approval(api.request('GET','/issues/124')) or api.already_blocked():
                raise DeploymentBlocked('scientific authorization changed during isolation probe')
            quota_launch=scientific_quota_gate(quota,'launch')
            if not verified_approval(api.request('GET','/issues/124')) or api.already_blocked():
                raise DeploymentBlocked('scientific authorization changed during final quota collection')
            started=dict(task='p45b-diagnostic-v1',run_id=os.environ.get('GITHUB_RUN_ID'),
                started_at=time.time(),scientific_reservation=uuid.uuid4().hex,
                quota_preflight=quota_preflight,quota_launch=quota_launch,ai_session_created=False,source_review=review,
                scoped_bundle_sha256=digest,scope=bundle['preflight'],isolation_probe='passed')
            with (work/'started.json').open('x',encoding='utf-8') as handle: json.dump(started,handle)
            try:
                result=worker.command([sys.executable,'-I','-X','utf8','-B','-c',
                    "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('scripts.p45b_runtime',run_name='__main__')",
                    str(root),'--worker',str(bundle_path),digest,os.environ['BATLAB_P45A_DATASET'],
                    str(snapshot['root']/'processing'),str(snapshot['root']/'geometry'),str(worker.output/'report')],timeout=2400)
                log=persist_artifact(worker.output/'report',result)
                (work/'process.log').write_text(log,encoding='utf-8')
                report=strict_json((worker.output/'report/summary.json').read_bytes())
                if (report.get('negative_wavs'),report.get('negative_events'),report.get('matched_references')) != (184,653,153):
                    raise DeploymentBlocked('scientific result failed completion contract')
                events=strict_json((worker.output/'report/events.json').read_bytes())
                if hashlib.sha256(canonical(events).encode()).hexdigest()!=report['event_result_sha256']:
                    raise DeploymentBlocked('event result identity differs from summary')
                if code_identity(root)!=review['source_sha256']:
                    raise DeploymentBlocked('scientific source changed during execution')
                with (work/'completed.json').open('x',encoding='utf-8') as handle:
                    json.dump(dict(status=report['status'],run_id=os.environ.get('GITHUB_RUN_ID'),
                        event_result_sha256=report['event_result_sha256'],report=str(worker.output/'report')),handle)
                print('P45B_VERIFIED: '+report['event_result_sha256'],flush=True)
            finally:
                worker.close()


def worker_main(args):
    if len(args)!=6: raise SystemExit('fixed scientific worker arguments required')
    bundle_path,digest,dataset,processing,geometry,output=args
    from scripts.p45b_io import read_leaf,Reader
    bundle=strict_json(read_leaf(Path(bundle_path),digest,MAX_METADATA_BYTES))
    validate_bundle(bundle)
    from scripts.p45b_diagnostic import execute
    reader=Reader(bundle,Path(dataset),Path(processing),Path(geometry))
    # MXC owns its private temporary filesystem. No host path is made writable.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='p45b-report-') as scratch:
        os.environ['MPLCONFIGDIR']=str(Path(scratch)/'matplotlib')
        report_dir=Path(scratch)/'report'
        report=execute(bundle,Path(dataset),Path(processing),Path(geometry),report_dir,reader=reader)
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(report_dir.iterdir()):
                archive.write(file,file.name)
        raw=buffer.getvalue()
        if len(raw)>MAX_ARTIFACT_BYTES:raise ValueError('bounded scientific artifact exceeded')
        print(ARTIFACT_MARKER+base64.b64encode(raw).decode('ascii'),flush=True)
    print('P45B_WORKER_RESULT: '+report['event_result_sha256'],flush=True)


if __name__=='__main__':
    if sys.argv[1:2] != ['--worker']: raise SystemExit('controller-owned entrypoint required')
    worker_main(sys.argv[2:])
