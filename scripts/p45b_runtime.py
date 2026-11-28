"""Single-task P4.5b supervisor, persistent one-shot reservation and live gates."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import uuid

from ai_quota.runtime import state_directory, admission, QuotaDeferred, manager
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
                  'ai_quota/runtime.py','ai_quota/telemetry.py','control_queue/development.py','control_queue/controller.py')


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
        with admission('p45b-diagnostic-v1:one-shot',quota=quota) as reservation:
            # Repeat live authorization after quota RPC and before process launch.
            if not verified_approval(api.request('GET','/issues/124')) or api.already_blocked():
                raise DeploymentBlocked('scientific authorization changed before launch')
            work.mkdir(exist_ok=True)
            bundle_raw=(canonical(bundle)+'\n').encode()
            bundle_path=work/'calibration-evidence.json'
            if bundle_path.exists():
                if bundle_path.read_bytes()!=bundle_raw:
                    raise DeploymentBlocked('prepared calibration bundle changed; explicit reconciliation required')
            else:
                with bundle_path.open('xb') as handle: handle.write(bundle_raw)
            digest=hashlib.sha256(bundle_raw).hexdigest()
            from scripts.p45b_sandbox import ScientificWorker
            worker=ScientificWorker(root,work/('scientific-process-'+uuid.uuid4().hex),bundle_path=bundle_path,bundle=bundle,
                dataset=Path(os.environ['BATLAB_P45A_DATASET']),processing=Path(os.environ['BATLAB_P45A_PROCESSING']),
                geometry=Path(os.environ['BATLAB_P45A_GEOMETRY']))
            worker.probe(review=True)
            if not verified_approval(api.request('GET','/issues/124')) or api.already_blocked():
                raise DeploymentBlocked('scientific authorization changed during isolation probe')
            started=dict(task='p45b-diagnostic-v1',run_id=os.environ.get('GITHUB_RUN_ID'),
                started_at=time.time(),quota_reservation=reservation.reservation,source_review=review,
                scoped_bundle_sha256=digest,scope=bundle['preflight'],isolation_probe='passed')
            with (work/'started.json').open('x',encoding='utf-8') as handle: json.dump(started,handle)
            try:
                result=worker.command([sys.executable,'-I','-B','-c',
                    "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('scripts.p45b_runtime',run_name='__main__')",
                    str(root),'--worker',str(bundle_path),digest,os.environ['BATLAB_P45A_DATASET'],
                    os.environ['BATLAB_P45A_PROCESSING'],os.environ['BATLAB_P45A_GEOMETRY'],str(worker.output/'report')],timeout=2400)
                (work/'process.log').write_text(result,encoding='utf-8')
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
    bundle=strict_json(read_verified_bytes(Path(bundle_path),digest,MAX_METADATA_BYTES))
    validate_bundle(bundle)
    from scripts.p45b_diagnostic import execute
    report=execute(bundle,Path(dataset),Path(processing),Path(geometry),Path(output))
    print('P45B_WORKER_RESULT: '+report['event_result_sha256'],flush=True)


if __name__=='__main__':
    if sys.argv[1:2] != ['--worker']: raise SystemExit('controller-owned entrypoint required')
    worker_main(sys.argv[2:])
