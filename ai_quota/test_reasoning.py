import unittest
from ai_quota.reasoning import Task, effort, exec_argv


class ReasoningTests(unittest.TestCase):
    def test_policy(self):
        self.assertEqual(effort(Task.SIMPLE_EDIT), "low")
        self.assertEqual(effort(Task.MAINTENANCE), "medium")
        for task in (Task.REVIEW, Task.SCIENCE, Task.ALGORITHM):
            self.assertEqual(effort(task), "high")
        for task in Task:
            self.assertIn(effort(task), ("low", "medium", "high"))

    def test_unknown_refused(self):
        with self.assertRaises(ValueError):
            effort("science")

    def test_preserve_isolation_flags(self):
        flags = ("--strict-config", "--ephemeral", "--ignore-rules",
                 "--skip-git-repo-check", "--output-last-message", "out", "-")
        argv = exec_argv("codex", Task.ALGORITHM, *flags)
        self.assertEqual(argv, ["codex", "exec", "-c",
                               'model_reasoning_effort="high"', *flags])

    def test_read_only(self):
        self.assertEqual(exec_argv("codex", Task.REVIEW, "--sandbox", "read-only", "-")[-3:],
                         ["--sandbox", "read-only", "-"])
