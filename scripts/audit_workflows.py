"""Audit control-repository workflows only; never inspect laboratory data."""
from pathlib import Path
import re
import sys

import yaml

MAIN_GUARD = "github.repository == 'dbrouste/Bat-Lab-Control' && github.ref == 'refs/heads/main'"
RUNNER_GUARD = MAIN_GUARD + " && contains(fromJSON('[\"schedule\",\"workflow_dispatch\",\"repository_dispatch\",\"push\"]'), github.event_name) && vars.BATLAB_P4_AUTONOMY_ENABLED == 'true'"
P5_RUNNER_GUARD = MAIN_GUARD + " && contains(fromJSON('[\"schedule\",\"workflow_dispatch\"]'), github.event_name) && vars.BATLAB_P5_FTD01_ENABLED == 'true'"


def audit_document(document):
    errors = []
    events = document.get('on')
    if not isinstance(events, dict):
        return ['explicit trigger mapping required']
    if set(events) & {'pull_request_target', 'workflow_run'}:
        errors.append('privileged external-code trigger forbidden')
    permissions = document.get('permissions')
    if not isinstance(permissions, dict):
        errors.append('explicit least-privilege permissions required')
    for job_id, job in (document.get('jobs') or {}).items():
        runners = job.get('runs-on', [])
        runners = [runners] if isinstance(runners, str) else runners
        hosted = runners in (['windows-latest'], ['ubuntu-latest'])
        dormant = job.get('if') == '${{ false }}'
        if not hosted:
            if 'self-hosted' not in runners:
                errors.append(job_id + ': unknown execution surface')
            if not dormant:
                guard = job.get('if', '')
                p5 = (guard == P5_RUNNER_GUARD and job_id == 'ft-d01'
                      and set(events) == {'schedule', 'workflow_dispatch'}
                      and events['workflow_dispatch'] in ('', None, {}))
                if guard != RUNNER_GUARD and not p5:
                    errors.append(job_id + ': active personal runner requires main and activation gates')
                if not set(events) <= {'schedule', 'workflow_dispatch', 'repository_dispatch', 'push'}:
                    errors.append(job_id + ': untrusted runner trigger')
        if 'pull_request' in events:
            if not hosted:
                errors.append(job_id + ': all PR code must use GitHub-hosted runners')
            if permissions != {'contents': 'read'} or job.get('permissions', permissions) != {'contents': 'read'}:
                errors.append(job_id + ': PR token must be read-only')
            inherited = str(document.get('env', {})) + str(document.get('defaults', {})) + str(job)
            if 'secrets.' in inherited or 'vars.BATLAB_' in inherited:
                errors.append(job_id + ': PR code cannot inherit lab secrets or paths')
        for step in job.get('steps', []):
            action = step.get('uses')
            if action and not re.fullmatch(r'actions/(checkout|setup-python)@[0-9a-f]{40}', action):
                errors.append(job_id + ': action must use an allowlisted immutable SHA')
            if action and action.startswith('actions/checkout@'):
                options = step.get('with', {})
                if options.get('persist-credentials') != 'false':
                    errors.append(job_id + ': checkout credentials must be detached')
                if not hosted and options.get('ref') != '${{ github.sha }}':
                    errors.append(job_id + ': runner checkout must freeze triggering SHA')
            if re.search(r'\$\{\{\s*(inputs\.|github\.event\.)', step.get('run', '')):
                errors.append(job_id + ': untrusted expression interpolated into shell')
    return errors


def main():
    root = Path(__file__).resolve().parents[1]
    count, failures = 0, []
    for path in sorted((root / '.github/workflows').glob('*.yml')):
        count += 1
        document = yaml.load(path.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
        failures.extend(path.name + ': ' + e for e in audit_document(document))
    for failure in failures:
        print(failure)
    print('WORKFLOW_AUDIT: workflows=%d failures=%d' % (count, len(failures)))
    return bool(failures) or not count


if __name__ == '__main__':
    sys.exit(main())
