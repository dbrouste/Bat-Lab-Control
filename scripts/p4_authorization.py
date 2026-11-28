"""Pure authorization policy; no filesystem, network or execution."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str

_TECHNICAL = frozenset({"source_development", "synthetic_tests", "source_review"})
_FORBIDDEN = frozenset({"p3_access", "validation_access", "v4_modify",
                       "annotation_modify", "manifest_modify", "threshold_change",
                       "variant_benchmark"})

def authorize(task, action, *, approval_open=False, scientific_blocked=True,
              preflight_verified=False, independent_review=False):
    """Evidence flags must be supplied by trusted controller, never by Codex."""
    flags = (approval_open, scientific_blocked, preflight_verified, independent_review)
    if any(type(flag) is not bool for flag in flags):
        return Decision(False, "invalid evidence")
    if type(task) is not str or type(action) is not str:
        return Decision(False, "invalid task or action")
    if action in _FORBIDDEN:
        return Decision(False, "protected scope")
    if task != "p45b" or not approval_open:
        return Decision(False, "no explicit task approval")
    if action in _TECHNICAL:
        return Decision(True, "authorized source-only work")
    if action == "technical_merge":
        return Decision(independent_review, "independent review required")
    if action == "calibration_diagnostic":
        return Decision(not scientific_blocked and preflight_verified and independent_review,
                        "scientific gate and verified evidence required")
    return Decision(False, "unknown action")
