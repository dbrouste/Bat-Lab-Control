import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from ai_quota.engine import Decision, Manager, Policy, Project, Snapshot, Window, decide

NOW = 1000000
POLICY = Policy(20, 120, ("short", "weekly"), {"a": Project(2), "b": Project(2)})

def snapshot(short=100, weekly=100, at=NOW):
    return Snapshot(at, (Window("short", short, at+18000), Window("weekly", weekly, at+604800)))

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/"state.db"
        self.manager = Manager(self.path, POLICY)

    def acquire(self, project="a", snap=None, **kwargs):
        return self.manager.acquire(project, "task", snap or snapshot(),
            necessary=kwargs.pop("necessary", True), observation=kwargs.pop("observation", False),
            now=kwargs.pop("now", NOW), **kwargs)

    def test_unknown(self):
        for snap in (None, snapshot(at=NOW-121), snapshot(at=NOW+1),
                     Snapshot(NOW, (Window("short", 100, NOW+100),)),
                     snapshot(short=float("nan")),
                     Snapshot(NOW, (Window("short", 100, NOW), Window("weekly", 100, NOW+100)))):
            self.assertEqual(decide(POLICY,snap,NOW).mode,"UNKNOWN")

    def test_reserve(self):
        d = decide(POLICY,snapshot(short=20),NOW)
        self.assertFalse(d.allowed)
        self.assertEqual(d.mode,"WAITING_FOR_QUOTA")
        self.assertEqual(d.retry_at,NOW+18000)

    def test_mode_and_priority(self):
        self.assertEqual(decide(POLICY,snapshot(short=50),NOW).mode,"ECONOMY")
        self.assertEqual(decide(POLICY,snapshot(short=35),NOW).mode,"RESTRICTED")
        self.assertFalse(self.acquire(snap=snapshot(short=35)).allowed)
        self.assertFalse(self.acquire(snap=snapshot(short=21),priority=1).allowed)
        self.assertTrue(self.acquire(snap=snapshot(short=21),priority=2).allowed)

    def test_local_and_observation(self):
        self.assertEqual(self.acquire(necessary=False).mode,"LOCAL_ONLY")
        d = self.acquire(observation=True)
        self.assertFalse(d.allowed)
        self.assertIsNone(d.reservation)
        self.assertEqual(self.manager.summary()["sessions"],0)

    def test_concurrent(self):
        other = Manager(self.path,POLICY)
        def go(m,p):
            return m.acquire(p,"task",snapshot(),necessary=True,observation=False,now=NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(go,self.manager,"a")
            b = pool.submit(go,other,"b")
            results = [a.result(),b.result()]
        self.assertEqual(sum(d.allowed for d in results),1)
        self.assertIn("BUSY",[d.mode for d in results])

    def test_fresh_read_and_cadence(self):
        first = self.acquire()
        self.manager.finish(first.reservation,"success",tokens=123,now=NOW+1)
        self.assertEqual(self.acquire(project="b",now=NOW+2).mode,"UNKNOWN")
        self.assertFalse(self.acquire(project="b",snap=snapshot(at=NOW+2),now=NOW+2).allowed)
        self.assertTrue(self.acquire(project="b",snap=snapshot(at=NOW+4000),now=NOW+4000).allowed)
        self.assertEqual(self.manager.summary()["reported_tokens"],123)

    def test_project_budget(self):
        for t in (NOW,NOW+4000):
            d=self.acquire(snap=snapshot(at=t),now=t)
            self.assertTrue(d.allowed)
            self.manager.finish(d.reservation,"success",now=t+1)
        d=self.acquire(snap=snapshot(at=NOW+8000),now=NOW+8000)
        self.assertFalse(d.allowed)
        self.assertEqual(d.retry_at,NOW+86400)

    def test_config(self):
        p=Policy.from_toml(Path(__file__).with_name("example.toml"))
        self.assertEqual(p.reserve_percent,20)

    def test_malformed_python_inputs_fail_closed(self):
        for snap in (Snapshot("now", ()), Snapshot(NOW, None),
                     Snapshot(NOW, (None,)), snapshot(short=True), snapshot(short="100")):
            self.assertEqual(decide(POLICY, snap, NOW).mode, "UNKNOWN")
        self.assertEqual(decide(POLICY, snapshot(), float("nan")).mode, "UNKNOWN")
        for priority in (True, "1", -1, 3):
            with self.assertRaises(ValueError):
                self.acquire(priority=priority)

    def test_project_priority_and_avoided_call_accounting(self):
        policy = Policy(20, 120, ("short", "weekly"), {"a": Project(2, priority=1)})
        m = Manager(self.path, policy)
        for _ in range(3):
            d = m.acquire("a", "test", snapshot(short=35), necessary=True, observation=True, now=NOW)
            self.assertEqual(d.reason, "observation: would admit")
        self.assertEqual(m.summary()["avoided_ai_calls"], 3)
        self.assertEqual(m.summary()["decisions"]["observation: would admit"], 1)
        self.assertEqual(m.summary()["active"], 0)

if __name__ == "__main__":
    unittest.main()
