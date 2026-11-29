"""Fixed commands only. No request-supplied executable, path, prompt or shell."""
import os
from pathlib import Path
import subprocess
import sys

from ai_quota.provider import executable
from ai_quota.reasoning import Task, exec_argv

ROOT = Path(__file__).resolve().parents[1]
REVIEW_PROMPT = (
    "Review controller code in the current repository for three concrete technical risks. "
    "Do not edit files, run commands, access audio, P3, V4, labels, personal data or network. "
    "Return file references, a concise diagnosis and proposed deterministic tests."
)


def safe_env():
    return {k: v for k, v in os.environ.items()
            if not k.upper().startswith(("GH_", "GITHUB_", "BATLAB_", "AWS_", "AZURE_", "GOOGLE_"))
            and not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}


def execute(data, report_dir):
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=False)
    task = data["task"]
    env = safe_env()
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    if task == "control-tests":
        command = [sys.executable, "-B", "scripts/run-control-tests.py"]
        cwd = ROOT
        prompt = None
    elif task == "lab-tests":
        # Reuse existing ValidateSet and suite mapping in run-tests.ps1.
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                   str(ROOT / "scripts/run-tests.ps1"), "-Suite", data["parameters"]["suite"]]
        env["BATLAB_REPO_PATH"] = os.environ["BATLAB_REPO_PATH"]
        cwd, prompt = ROOT, None
    elif task == "ai-review":
        # Admission MUST be performed by Queue before reaching this adapter.
        command = exec_argv(executable(), Task.REVIEW, "--sandbox", "read-only", "--output-last-message",
                   str(report_dir / "review.md"), "-")
        cwd, prompt = ROOT, REVIEW_PROMPT
    else:
        raise ValueError("unknown task")
    with (report_dir / "process.log").open("w", encoding="utf-8") as log:
        # GitHub job timeout is the external bound. If it kills us, durable RUNNING
        # remains: do not claim a possibly surviving child has stopped.
        return subprocess.run(command, cwd=cwd, env=env, input=prompt, text=True,
                              encoding="utf-8", stdout=log, stderr=log, shell=False).returncode
