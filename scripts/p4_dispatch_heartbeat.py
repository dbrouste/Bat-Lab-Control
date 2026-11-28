"""Bounded hosted clock; only dispatch trusted main, never run lab/model code."""
import json
import os
import time
import urllib.request

REPOSITORY='dbrouste/Bat-Lab-Control'
PRODUCTION='p4-ten-minute-loop.yml'
HEARTBEAT='p4-heartbeat.yml'


def next_tick(now):
    # Same UTC grid as the native cron: 03,13,23,33,43,53.
    return ((int(now)-180)//600+1)*600+180


def request(method,path,payload=None):
    token=os.environ['GH_TOKEN']
    req=urllib.request.Request('https://api.github.com/repos/'+REPOSITORY+path,method=method,
        data=None if payload is None else json.dumps(payload).encode(),headers={
            'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json',
            'X-GitHub-Api-Version':'2022-11-28','User-Agent':'batlab-deterministic-heartbeat',
            'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=20) as response:
            raw=response.read()
            return json.loads(raw) if raw else None
    except Exception:
        # No raw response, headers, credential or untrusted remote text in logs.
        raise RuntimeError('heartbeat GitHub API request refused') from None


def dispatch_if_idle(api=request):
    if api('GET','/actions/workflows/'+HEARTBEAT).get('state')!='active':
        return 'stop'
    if api('GET','/actions/workflows/'+PRODUCTION).get('state')!='active':
        return 'stop'
    for status in ('in_progress','queued','waiting','pending','requested'):
        runs=api('GET','/actions/workflows/'+PRODUCTION+'/runs?branch=main&status='+status+'&per_page=1')
        count=runs.get('total_count')
        if type(count) is not int or count<0:raise ValueError('unknown production queue state')
        if count:return 'busy'
    api('POST','/actions/workflows/'+PRODUCTION+'/dispatches',{'ref':'main'})
    return 'dispatched'


def run(api=request,clock=time.time,sleep=time.sleep,monotonic=time.monotonic):
    # Explicit guard before any token or API access. No caller-selected ref.
    if (os.environ.get('GITHUB_REPOSITORY')!=REPOSITORY or os.environ.get('GITHUB_REF')!='refs/heads/main'
            or os.environ.get('GITHUB_EVENT_NAME')!='workflow_dispatch'):
        raise ValueError('heartbeat requires a trusted main workflow_dispatch')
    started=monotonic()
    deadline=started+3600
    for _ in range(6):
        target=next_tick(clock())
        while clock()<target:
            if monotonic()>deadline:raise RuntimeError('heartbeat clock exceeded bounded lifetime')
            sleep(min(30,max(.1,target-clock())))
        try:
            result=dispatch_if_idle(api)
        except (RuntimeError,ValueError):
            # Unknown/API-failed ticks never dispatch blindly or kill the clock.
            result='tick_refused_api_unavailable'
        print('P4_HEARTBEAT: '+json.dumps(dict(at=clock(),result=result)),flush=True)
        if result=='stop':return
    for attempt in range(3):
        if monotonic()>=started+3780:break
        try:
            if api('GET','/actions/workflows/'+HEARTBEAT).get('state')!='active':return
            # A lost POST reply may leave a pending successor. The heartbeat
            # concurrency group permits only one active and one pending clock.
            api('POST','/actions/workflows/'+HEARTBEAT+'/dispatches',{'ref':'main'})
            print('P4_HEARTBEAT: renewed bounded clock',flush=True)
            return
        except (RuntimeError,ValueError):
            print('P4_HEARTBEAT: renewal API unavailable; attempt '+str(attempt+1),flush=True)
            if attempt<2:sleep(10)
    raise RuntimeError('heartbeat renewal refused within bounded lifetime')


if __name__=='__main__':run()
