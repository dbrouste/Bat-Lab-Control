"""Deterministic control-plane tests; no model, RPC, corpus, or scientific run."""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
commands = [
    ["-m", "unittest", "ai_quota.test_engine", "ai_quota.test_provider", "ai_quota.test_telemetry", "ai_quota.test_runtime", "ai_quota.test_overdrive", "ai_quota.test_reasoning", "-v"],
    ["-m", "unittest", "discover", "-s", "tests", "-p", "test_control_queue.py", "-v"],
]
if __name__ == "__main__":
    for command in commands:
        result = subprocess.run([sys.executable, "-B", *command], cwd=root)
        if result.returncode:
            sys.exit(result.returncode)
