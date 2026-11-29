"""Projection of the immutable target workflow and its mandatory steps."""
import re

from scripts.p5_ft_d01_scope import Refused, sha


WORKFLOW_SHA256 = "efd1df59f8fa39ab11dbc6aaf0b8b63fe78d72e27f095b1ef1de71aa99bbdfb4"
REQUIRED_STEPS = ("Run tests", "Run UI tests in isolation")


def expected_jobs(source):
    if sha(source) != WORKFLOW_SHA256:
        raise Refused("fixed target tests workflow differs from trusted source")
    # The digest pins the complete YAML, including commands, conditions and runner.
    # Project only the fields used by the GitHub jobs API.
    lines = source.decode("utf-8").splitlines()
    jobs = lines[lines.index("jobs:") + 1:]
    job, = re.findall(r"^  ([\w-]+):$", "\n".join(jobs), re.M)
    versions, = re.findall(r"^        python-version: \[(.+)\]$", "\n".join(jobs), re.M)
    steps = [line.removeprefix("      - name: ") for line in jobs
             if line.startswith("      - name: ")]
    if any(steps.count(name) != 1 for name in REQUIRED_STEPS):
        raise Refused("missing or ambiguous required workflow step")
    return {f"{job} ({version})": REQUIRED_STEPS
            for version in (value.strip().strip('"') for value in versions.split(","))}


def passed_steps(job, required):
    steps = job.get("steps")
    if type(steps) is not list or any(type(step) is not dict for step in steps):
        return False
    for name in required:
        matches = [step for step in steps if step.get("name") == name]
        if (len(matches) != 1 or matches[0].get("status") != "completed"
                or matches[0].get("conclusion") != "success"):
            return False
    return True
