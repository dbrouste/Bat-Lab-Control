"""Fixed FT-D01 task scope and source snapshot validation."""
import ast
import hashlib
import os
from pathlib import Path
import re
import stat

TASK_ID = "FT-D01"
CONTROL = "dbrouste/Bat-Lab-Control"
TARGET = "dbrouste/Bat-Acoustic-Analyser"
UPSTREAM = "dbrouste/bat_full_spectrum_processing"
BASE = "develop"
BRANCH = "autonomy/ft-d01-exact-evidence-v1"
ISSUES = (
    (CONTROL, 130, "9427d5e74c353d6d91de8226f2a230cfc32965e92de0f43550275a5cc5e29fd3"),
    (TARGET, 25, "dfd6aabd2b2ab99d3823ebfeec50454ae4cbe3ecf7c0bf51a83dfe5dc708a9bd"),
)
ALLOWED = frozenset(
    ["bat_analyser/" + name + ".py" for name in (
        "manual_annotator", "annotation_dialog", "full_spectrum_bridge", "tracker_evidence",
        "window", "spectrogram_pipeline", "spectrogram_cache")]
    + ["tests/test_tracker_evidence.py", "tests/test_tracker_evidence_ui.py"]
)
REQUIRED = frozenset(("bat_analyser/tracker_evidence.py", "tests/test_tracker_evidence.py",
                      "tests/test_tracker_evidence_ui.py"))
HARNESS = "tests/test_ft_d01_controller_acceptance.py"
MAX_FILE = 512 * 1024
MAX_TOTAL = 8 * 1024 * 1024
MAX_FILES = 250
SPEC = """Implement FT-D01 in the stripped target repository. Optional checkbox OFF by
default switches the selected chirp's spectrogram to the exact unitless 0..1
evidence matrix consumed by V4 DP in bat_analysis.reassignment_tracking,
using the same executed source version, inputs and candidate-local window,
absolute axes, adaptive FFT/hop, smoothing, dB contrasts, clipping and SNR
weights. No alternate evidence formula or 65% blend. If the exact evidence
cannot be proved available, show unavailable. Identify candidate, parameters
and coverage without extrapolation. Preserve zoom, centering, selection,
annotations and trajectories, and restore the previous spectrogram on toggle
off. Do not rerun detection. Bound cache and invalidate on WAV, candidate,
configuration and version. No algorithm, threshold or upstream changes.
The upstream snapshot is pinned and must remain unchanged. Read-only capture
of V4's actual locals during a bounded diagnostic call is permitted only with
numeric identity, matching inputs/config/version, thread isolation and cleanup
proved. Stop with SCOPE_UNAVAILABLE if exact evidence cannot be delivered
within this scope. Never read or use real audio or other data. Add actual
unittest synthetic cases in both required test files for exact matrix and
axes (192/512 FFT), trajectory identity, no mutation, and off/on, selection,
cache limits and no additional detection in the native Qt selected-chirp view.
Locate the native view in window.py. Keep temporary files outside the source
tree, except in its designated worker temporary directory during execution.
Do not edit or create any paths except the fixed target allowlist."""
DEFINITION = {
    "id": TASK_ID, "description": SPEC, "priority": 130, "dependencies": [],
    "permissions": sorted(ALLOWED),
    "success": ["exact V4 evidence", "synthetic tests", "independent review",
                "matching CI", "verified protected merge"],
}


class Refused(ValueError):
    """Controller-owned refusal with a fixed diagnostic."""


def validate_request(value):
    if (type(value) is not dict or set(value) != {"task"}
            or type(value["task"]) is not str or value["task"] != TASK_ID):
        raise ValueError("expected exactly the FT-D01 task")
    return value


def sha(data):
    return hashlib.sha256(data).hexdigest()


def object_id(value):
    if type(value) is not str or not re.fullmatch("[0-9a-f]{40}", value):
        raise Refused("invalid Git object identity")
    return value


def issue_matches(issue, number, digest):
    return (type(issue) is dict and type(issue.get("number")) is int
            and issue["number"] == number and issue.get("state") == "open"
            and isinstance(issue.get("user"), dict)
            and issue["user"].get("login") == "dbrouste"
            and type(issue.get("body")) is str and sha(issue["body"].encode()) == digest)


def safe_name(path):
    if type(path) is not str or len(path) > 180:
        raise Refused("invalid source path")
    for part in path.split("/"):
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part.endswith(".")
                or part.startswith(".") or part.split(".")[0].upper() in
                {"CON", "AUX", "PRN", "NUL", *(f"COM{i}" for i in range(10)),
                 *(f"LPT{i}" for i in range(10))}):
            raise Refused("invalid source path")
    return path


def selected(path, upstream=False):
    if upstream:
        return bool(re.fullmatch(r"bat_analysis/[A-Za-z_][A-Za-z0-9_]*\.py", path))
    return (path in {"main.py", "requirements.txt"}
            or bool(re.fullmatch(r"bat_analyser/[A-Za-z_][A-Za-z0-9_]*\.py", path))
            or bool(re.fullmatch(r"tests/test_[A-Za-z0-9_]+\.py", path)))


def synthetic_test(data):
    """Admit source tests with explicit synthetic provenance or in-memory inputs."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return False
    synthetic = bool(re.search(r"\bsynthetic\b", ast.get_docstring(tree) or "", re.I))
    constructors = {"arange", "array", "chirp", "linspace", "ones", "sin", "zeros", "zeros_like"}
    external = re.compile(
        r"(?:corpus|fixtures|datasets|recordings|manifest)(?:[/\\]|$)"
        r"|\.(?:wav|flac|mp3|ogg|npz|npy|csv|parquet)$", re.I)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and external.search(node.value)):
            return False
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in {"open", "read_csv", "read_bytes", "read_text", "load", "glob", "rglob"}:
                return False
            synthetic |= name in constructors
    return synthetic


def checked_stat(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
        raise Refused("linked or special source path")
    return info


def check_directory(path, *, anchor=None):
    path = Path(os.path.abspath(path))
    if anchor is not None:
        anchor = Path(os.path.abspath(anchor))
        if not path.is_relative_to(anchor):
            raise Refused("source path escapes trusted state")
    for part in (*reversed(path.parents), path):
        if anchor is not None and not part.is_relative_to(anchor):
            continue
        if not stat.S_ISDIR(checked_stat(part).st_mode):
            raise Refused("invalid source ancestor")
    return path


def inventory(root, *, worker_temp=False, anchor=None):
    root = check_directory(root, anchor=anchor)
    files, seen, total = {}, set(), 0
    pending = [root]
    while pending:
        directory = pending.pop()
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            info = checked_stat(path)
            if worker_temp and name == ".worker-temp" and stat.S_ISDIR(info.st_mode):
                if any(path.iterdir()):
                    raise Refused("unexpected worker temporary artifacts")
                continue
            safe_name(name)
            if name.casefold() in seen or len(seen) >= MAX_FILES:
                raise Refused("source boundary exceeded")
            seen.add(name.casefold())
            if stat.S_ISDIR(info.st_mode):
                if name not in {"bat_analyser", "tests", "bat_analysis", "upstream", "upstream/bat_analysis"}:
                    raise Refused("unexpected source directory")
                if not any(path.iterdir()):
                    raise Refused("unexpected empty source directory")
                pending.append(path)
                continue
            total += info.st_size
            if info.st_size > MAX_FILE or total > MAX_TOTAL:
                raise Refused("source size exceeded")
            with path.open("rb") as stream:
                data = stream.read(MAX_FILE + 1)
            if len(data) != info.st_size:
                raise Refused("source changed during inventory")
            files[name] = data
    return files


def hashes(files):
    return {path: sha(data) for path, data in files.items()}


def patch_paths(baseline, current):
    if baseline.keys() - current.keys():
        raise Refused("source deletion outside task contract")
    changed = {path for path, digest in current.items() if baseline.get(path) != digest}
    if not changed <= ALLOWED:
        raise Refused("out-of-scope source change")
    return changed
