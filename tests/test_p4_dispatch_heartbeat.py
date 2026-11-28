"""Fictional API/clock only; no wait, network, provider session or lab access."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import p4_dispatch_heartbeat as heartbeat


class HeartbeatTests(unittest.TestCase):
    def test_ten_minute_grid(self):
        for now,expected in ((0,180),(179,180),(180,780),(181,780),(779,780),(780,1380)):
            self.assertEqual(heartbeat.next_tick(now),expected)
            self.assertEqual(heartbeat.next_tick(now+600)-heartbeat.next_tick(now),600)

    def test_active_or_pending_cycle_prevents_dispatch(self):
        for busy in range(5):
            responses=[{'state':'active'},{'state':'active'}]+[{'total_count':int(i==busy)} for i in range(busy+1)]
            api=Mock(side_effect=responses)
            self.assertEqual(heartbeat.dispatch_if_idle(api),'busy')
            self.assertTrue(all(c.args[0]=='GET' for c in api.call_args_list))

    def test_only_main_dispatch_and_disable_stops(self):
        api=Mock(side_effect=[{'state':'active'},{'state':'active'}]+[{'total_count':0}]*5+[None])
        self.assertEqual(heartbeat.dispatch_if_idle(api),'dispatched')
        self.assertEqual(api.call_args.args,('POST','/actions/workflows/p4-ten-minute-loop.yml/dispatches',{'ref':'main'}))
        api=Mock(return_value={'state':'disabled_manually'})
        self.assertEqual(heartbeat.dispatch_if_idle(api),'stop');api.assert_called_once()

    def test_untrusted_ref_has_no_api_or_token_access(self):
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':heartbeat.REPOSITORY,'GITHUB_REF':'refs/heads/untrusted',
                                   'GITHUB_EVENT_NAME':'workflow_dispatch'}),patch.dict(os.environ,clear=False):
            api=Mock()
            with self.assertRaises(ValueError):heartbeat.run(api)
            api.assert_not_called()

    def test_six_bounded_ticks_then_renew_without_real_sleep(self):
        now=[0.0]
        def sleep(seconds):self.assertLessEqual(seconds,30);now[0]+=seconds
        calls=[]
        def api(method,path,payload=None):
            calls.append((method,path,payload))
            return {'state':'active'} if '/runs?' not in path and method=='GET' else {'total_count':0} if method=='GET' else None
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':heartbeat.REPOSITORY,'GITHUB_REF':'refs/heads/main',
                                   'GITHUB_EVENT_NAME':'workflow_dispatch'}):
            heartbeat.run(api,lambda:now[0],sleep,lambda:now[0])
        posts=[c for c in calls if c[0]=='POST']
        self.assertEqual(len(posts),7)
        self.assertEqual(posts[-1][1],'/actions/workflows/p4-heartbeat.yml/dispatches')
        self.assertTrue(all(c[2]=={'ref':'main'} for c in posts))

    def test_transient_failed_tick_does_not_dispatch_and_clock_still_renews(self):
        now=[0.0];calls=[];first=[True];renewals=[0]
        def sleep(seconds):self.assertLessEqual(seconds,30);now[0]+=seconds
        def api(method,path,payload=None):
            if first[0]:first[0]=False;raise RuntimeError('fictional transient failure')
            calls.append((method,path,payload))
            if method=='POST' and path=='/actions/workflows/p4-heartbeat.yml/dispatches':
                renewals[0]+=1
                if renewals[0]<3:raise RuntimeError('fictional renewal timeout')
            return {'total_count':0} if '/runs?' in path else {'state':'active'} if method=='GET' else None
        with patch.dict(os.environ,{'GITHUB_REPOSITORY':heartbeat.REPOSITORY,'GITHUB_REF':'refs/heads/main',
                                   'GITHUB_EVENT_NAME':'workflow_dispatch'}):
            heartbeat.run(api,lambda:now[0],sleep,lambda:now[0])
        production=[c for c in calls if c[0]=='POST' and 'p4-ten-minute-loop' in c[1]]
        self.assertEqual(len(production),5)
        self.assertEqual(renewals[0],3)
        self.assertLess(now[0],3780)


if __name__=='__main__':unittest.main()
