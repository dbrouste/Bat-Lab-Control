"""Trusted deterministic Codex effort and shared argv builder.

Callers retain their existing admission, isolation, timeout and process lifecycle.
No model calls, configuration discovery, or automatic retries occur here.
"""
from enum import Enum


class Task(str, Enum):
    DOCUMENTATION = "documentation"
    SIMPLE_EDIT = "simple-edit"
    MAINTENANCE = "maintenance"
    PLANNING = "planning"
    REVIEW = "review"
    SCIENCE = "science"
    ALGORITHM = "algorithm"
    REPAIR = "repair"


_EFFORT = {
    Task.DOCUMENTATION: "low", Task.SIMPLE_EDIT: "low",
    Task.MAINTENANCE: "medium", Task.PLANNING: "medium",
    Task.REVIEW: "high", Task.SCIENCE: "high",
    Task.ALGORITHM: "high", Task.REPAIR: "high",
}


def effort(task: Task) -> str:
    if not isinstance(task, Task):
        raise ValueError("reasoning task must be a trusted Task")
    return _EFFORT[task]


def exec_argv(cli: str, task: Task, *args: str) -> list[str]:
    # Only trusted callers construct args. Existing sandbox and profile flags
    # are retained; no permission overrides or model selection are added.
    return [cli, "exec", "-c", f'model_reasoning_effort="{effort(task)}"', *args]
