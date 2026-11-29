import unittest
from scripts.p5_ft_d01_api import HttpFailure
class HttpDiagnostic(unittest.TestCase):
 def test_credential_free_context_and_legacy_constructor(self):
  e=HttpFailure(401,"dbrouste/Bat-Acoustic-Analyser")
  self.assertEqual(e.status,401)
  self.assertEqual(e.repo,"dbrouste/Bat-Acoustic-Analyser")
  self.assertNotIn("Bearer",str(e))
  self.assertIsNone(HttpFailure(0).repo)

 def fixture(self):
  from test_p5_ft_d01 import ControllerTests
  c=ControllerTests();c.setUp();self.addCleanup(c.doCleanups);return c
 def test_startup_failure_has_context_and_no_worker(self):
  from unittest.mock import patch
  c=self.fixture()
  with patch.object(c.api,'authorize',side_effect=HttpFailure(401,'dbrouste/Bat-Acoustic-Analyser')):
   self.assertEqual(c.cycle(),'BLOCKED_HUMAN')
  self.assertIn('HTTP 401',c.record()['last_error'])
  self.assertNotIn('generate',c.api.calls)
  self.assertEqual(c.api.manager.summary()['active'],0)
 def test_lost_pr_response_keeps_reconciliation_warning(self):
  from unittest.mock import patch
  c=self.fixture()
  with patch.object(c.api,'open_pr',side_effect=HttpFailure(0,'dbrouste/Bat-Acoustic-Analyser')):
   self.assertEqual(c.cycle(),'BLOCKED_HUMAN')
  self.assertEqual(c.record()['evidence']['intent'],'open PR')
  self.assertIn('remote write unconfirmed; reconcile',c.record()['last_error'])
