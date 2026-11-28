"""Reject runner trust-boundary regressions and unsafe server-side policy."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit_workflows import audit_document, RUNNER_GUARD
from scripts.p4_policy import validate_protection


def protected():
    return dict(required_status_checks=dict(strict=True, checks=[
        dict(context=c, app_id=15368) for c in ('controller-safety', 'workflow-security')]),
        enforce_admins={'enabled': True}, required_linear_history={'enabled': True},
        required_conversation_resolution={'enabled': True}, allow_force_pushes={'enabled': False},
        allow_deletions={'enabled': False}, required_pull_request_reviews={'dismiss_stale_reviews': True})


class WorkflowSecurityTests(unittest.TestCase):
    def test_fork_code_never_uses_personal_runner_even_with_author_filter(self):
        doc = {'on': {'pull_request': {}}, 'permissions': {'contents': 'read'}, 'jobs': {
            'test': {'if': "github.actor == 'dbrouste'", 'runs-on': ['self-hosted'], 'steps': []}}}
        self.assertTrue(audit_document(doc))
        doc['jobs']['test']['runs-on'] = 'windows-latest'
        self.assertEqual(audit_document(doc), [])
        doc['jobs']['test']['env'] = {'TOKEN': '${{ secrets.PERSONAL_TOKEN }}'}
        self.assertTrue(audit_document(doc))
        del doc['jobs']['test']['env']
        doc['env'] = {'LAB': '${{ vars.BATLAB_REPO_PATH }}'}
        self.assertTrue(audit_document(doc))

    def test_boolean_bypass_of_main_guard_rejected(self):
        doc = {'on': {'workflow_dispatch': {}}, 'permissions': {'contents': 'read'}, 'jobs': {
            'test': {'if': RUNNER_GUARD, 'runs-on': ['self-hosted'], 'steps': []}}}
        self.assertEqual(audit_document(doc), [])
        doc['jobs']['test']['if'] += ' || true'
        self.assertTrue(audit_document(doc))

    def test_mutable_action_credentials_and_shell_injection_rejected(self):
        doc = {'on': {'pull_request': {}}, 'permissions': {'contents': 'read'}, 'jobs': {
            'test': {'runs-on': 'windows-latest', 'steps': [{'uses': 'actions/checkout@v4'},
                {'run': 'echo "${{ github.event.pull_request.title }}"'}]}}}
        self.assertGreaterEqual(len(audit_document(doc)), 3)

    def test_privileged_event_and_runner_without_gates_rejected(self):
        doc = {'on': {'pull_request_target': {}}, 'permissions': {'contents': 'read'}, 'jobs': {
            'test': {'runs-on': ['self-hosted'], 'steps': []}}}
        self.assertTrue(audit_document(doc))

    def test_server_policy_rejects_each_missing_or_weakened_guard(self):
        good = protected()
        self.assertTrue(validate_protection(good)['strict'])
        for key in good:
            broken = copy.deepcopy(good)
            del broken[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_protection(broken)
        for value in (False, None):
            broken = copy.deepcopy(good)
            broken['required_status_checks']['strict'] = value
            with self.assertRaises(ValueError): validate_protection(broken)
        broken = copy.deepcopy(good)
        broken['required_status_checks']['checks'][0]['app_id'] = 999
        with self.assertRaises(ValueError): validate_protection(broken)
        broken = copy.deepcopy(good)
        broken['required_pull_request_reviews']['bypass_pull_request_allowances'] = {'users': ['admin']}
        with self.assertRaises(ValueError): validate_protection(broken)


if __name__ == '__main__':
    unittest.main()
