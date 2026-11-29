"""Internal adapter for trusted PowerShell scripts, never routed from JSON."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_quota.provider import executable
from ai_quota.reasoning import Task, exec_argv
from ai_quota.runtime import admission, QuotaDeferred
from control_queue.executor import safe_env


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", choices=("read-only", "workspace-write"), required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    prompt = sys.stdin.read(12001)
    if not prompt or len(prompt) > 12000:
        raise ValueError("Prompt limit is 12000 characters")
    try:
        with admission("legacy-" + args.sandbox):
            result = subprocess.run(exec_argv(executable(), Task.REVIEW if args.sandbox == "read-only" else Task.MAINTENANCE,
                                     "--sandbox", args.sandbox, "--output-last-message", args.output, "-"),
                                    input=prompt, text=True, encoding="utf-8", env=safe_env())
            if result.returncode:
                raise RuntimeError("Codex worker failed")
            return 0
    except QuotaDeferred:
        return 75


if __name__ == "__main__":
    sys.exit(run())
