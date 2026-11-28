"""Validate server-enforced publication guards; never print credentials."""
import json
import os
import urllib.request

REQUIRED_CHECKS = frozenset({'controller-safety', 'workflow-security'})


def validate_protection(protection):
    status = protection.get('required_status_checks') or {}
    checks = {c.get('context'): c.get('app_id') for c in status.get('checks', [])}
    if status.get('strict') is not True or any(checks.get(c) != 15368 for c in REQUIRED_CHECKS):
        raise ValueError('strict checks from the GitHub Actions app required')
    for key in ('enforce_admins', 'required_linear_history', 'required_conversation_resolution'):
        if (protection.get(key) or {}).get('enabled') is not True:
            raise ValueError('required protection missing: ' + key)
    for key in ('allow_force_pushes', 'allow_deletions'):
        if (protection.get(key) or {}).get('enabled') is not False:
            raise ValueError('unsafe or unknown protection: ' + key)
    reviews = protection.get('required_pull_request_reviews')
    if not isinstance(reviews, dict) or reviews.get('dismiss_stale_reviews') is not True:
        raise ValueError('pull requests and stale-review dismissal required')
    bypass = reviews.get('bypass_pull_request_allowances') or {}
    if any(bypass.get(k) for k in ('users', 'teams', 'apps')):
        raise ValueError('pull-request bypass forbidden')
    return {'required_checks': sorted(REQUIRED_CHECKS), 'strict': True, 'admin_enforcement': True}


def main():
    token = os.environ.get('GH_P4_POLICY_READ_TOKEN')
    if not token:
        raise SystemExit('POLICY_PROBE: missing dedicated read credential')
    req = urllib.request.Request('https://api.github.com/repos/dbrouste/Bat-Lab-Control/branches/main/protection',
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                 'X-GitHub-Api-Version': '2022-11-28'})
    # Fixed diagnostics only. HTTP response headers/body never enter logs.
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            receipt = validate_protection(json.load(response))
    except Exception:
        raise SystemExit('POLICY_PROBE: credential or policy validation refused') from None
    print('POLICY_PROBE: ' + json.dumps(receipt, sort_keys=True))


if __name__ == '__main__':
    main()
