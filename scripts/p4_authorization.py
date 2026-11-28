"""Pure authorization policy; no filesystem, network or execution."""
from dataclasses import dataclass
import hashlib

# Exact human authorization, pinned by the controller. Any edit/revocation
# invalidates the evidence rather than inheriting permission from issue closure.
APPROVAL_BODY_SHA256 = "b180ec36da9a60d19ab7c0d085bdda65d50a65a90bcddf77fafcd0e8938703e0"


def verified_approval(issue):
    return (type(issue) is dict and type(issue.get("number")) is int
            and issue["number"] == 124 and issue.get("state") == "open"
            and type(issue.get("user")) is dict
            and issue["user"].get("login") == "dbrouste"
            and type(issue.get("body")) is str
            and hashlib.sha256(issue["body"].encode()).hexdigest() == APPROVAL_BODY_SHA256)

@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str

_TECHNICAL = frozenset({"source_development", "synthetic_tests", "source_review"})
_FORBIDDEN = frozenset({"p3_access", "validation_access", "v4_modify",
                       "annotation_modify", "manifest_modify", "threshold_change",
                       "variant_benchmark"})

def authorize(task, action, *, approval_open=False, scientific_blocked=True,
              preflight_verified=False, independent_review=False, tests_verified=False):
    """Evidence flags must be supplied by trusted controller, never by Codex."""
    flags = (approval_open, scientific_blocked, preflight_verified, independent_review, tests_verified)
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
        return Decision(independent_review and tests_verified, "tests and independent review required")
    if action == "calibration_diagnostic":
        return Decision(not scientific_blocked and preflight_verified and independent_review,
                        "scientific gate and verified evidence required")
    return Decision(False, "unknown action")
