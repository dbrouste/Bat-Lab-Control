"""Read-only Codex app-server telemetry. No thread, turn, credits or model calls."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time

from .engine import Snapshot, Window, number

MAX_ATTEMPTS = 3
WINDOW_MINUTES = {300: "short", 10080: "weekly"}


class TelemetryError(RuntimeError):
    """Only fixed reason codes and numeric RPC metadata may leave the adapter."""
    def __init__(self, reason, *, phase="read", rpc_code=None):
        self.reason, self.phase = reason, phase
        self.rpc_code = rpc_code if type(rpc_code) is int else None
        super().__init__(reason)


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat().replace("+00:00", "Z")


def executable():
    cli = shutil.which("codex")
    if not cli:
        raise TelemetryError("cli_unavailable", phase="launch")
    if os.name == "nt" and Path(cli).suffix.lower() in (".cmd", ".bat", ".ps1"):
        candidates = list((Path(cli).parent / "node_modules/@openai/codex").glob(
            "node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
        if len(candidates) != 1:
            raise TelemetryError("native_cli_unavailable", phase="launch")
        cli = str(candidates[0])
    return cli


def _percentage(value):
    if type(value) is not int or not 0 <= value <= 100:
        raise TelemetryError("invalid_percentage", phase="validation")
    return value


def _reset(value, observed_at, duration=None):
    # Unix seconds only: never guess milliseconds or local time.
    if type(value) is not int or not 946684800 <= value < 4102444800:
        raise TelemetryError("invalid_reset_timestamp", phase="validation")
    if value <= observed_at:
        raise TelemetryError("elapsed_reset_requires_new_observation", phase="validation")
    if duration is not None and value - observed_at > duration * 60 + 60:
        raise TelemetryError("reset_beyond_window", phase="validation")
    return float(value)


def validate_response(result, observed_at):
    """Validate admission-relevant GetAccountRateLimitsResponse fields (0.172)."""
    if not number(observed_at) or not 946684800 <= observed_at < 4102444800:
        raise TelemetryError("invalid_observation_timestamp", phase="validation")
    if not isinstance(result, dict):
        raise TelemetryError("invalid_result", phase="validation")
    if result.get("ordinaryUsageAllowed") is not True:
        raise TelemetryError("ordinary_usage_not_verified", phase="validation")
    buckets = result.get("rateLimitsByLimitId")
    # null is the documented single-bucket representation. An existing map is
    # authoritative: never substitute unrelated buckets or credit balances.
    if buckets is None:
        data = result.get("rateLimits")
    elif isinstance(buckets, dict):
        data = buckets.get("codex")
    else:
        raise TelemetryError("invalid_bucket_map", phase="validation")
    if not isinstance(data, dict) or data.get("limitId") not in (None, "codex"):
        raise TelemetryError("codex_bucket_missing", phase="validation")
    spend = data.get("spendControlReached")
    if spend is not None and type(spend) is not bool:
        raise TelemetryError("invalid_spend_control", phase="validation")
    if spend is True or data.get("rateLimitReachedType") is not None:
        raise TelemetryError("backend_usage_restricted", phase="validation")
    windows = {}
    for source in ("primary", "secondary"):
        w = data.get(source)
        if not isinstance(w, dict):
            raise TelemetryError("missing_window", phase="validation")
        duration = w.get("windowDurationMins")
        if type(duration) is not int or duration not in WINDOW_MINUTES:
            raise TelemetryError("unidentified_window_duration", phase="validation")
        name = WINDOW_MINUTES[duration]
        if name in windows:
            raise TelemetryError("duplicate_window_duration", phase="validation")
        windows[name] = Window(name, 100 - _percentage(w.get("usedPercent")),
                               _reset(w.get("resetsAt"), observed_at, duration))
    ordered = [windows[name] for name in ("short", "weekly")]
    individual = data.get("individualLimit")
    if individual is not None:
        if not isinstance(individual, dict):
            raise TelemetryError("invalid_individual_limit", phase="validation")
        ordered.append(Window("individual", _percentage(individual.get("remainingPercent")),
                              _reset(individual.get("resetsAt"), observed_at)))
    return Snapshot(float(observed_at), tuple(ordered))


def parse_response(result, observed_at):
    """Compatibility entry point: invalid/unknown telemetry is always None."""
    try:
        return validate_response(result, observed_at)
    except TelemetryError:
        return None


def _rpc_error(error, phase):
    code = error.get("code") if isinstance(error, dict) else None
    # Classify privately; never log backend messages, data, URLs or account IDs.
    message = str(error.get("message", "")).lower() if isinstance(error, dict) else ""
    reason = ("rpc_authentication" if any(s in message for s in ("auth", "login", "unauthorized"))
              else "rpc_unsupported" if code == -32601 else "rpc_error")
    return TelemetryError(reason, phase=phase, rpc_code=code)


def read_rpc(timeout=10):
    """Bounded stdio handshake; raw RPC/stderr never persisted or printed."""
    if not number(timeout) or not 0 < timeout <= 20:
        raise ValueError("timeout must be in (0, 20]")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GH_", "GITHUB_", "BATLAB_"))
           and not k.upper().endswith(("_TOKEN", "_SECRET", "_API_KEY", "_PASSWORD"))}
    try:
        p = subprocess.Popen([executable(), "app-server", "--listen", "stdio://"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env)
    except OSError:
        raise TelemetryError("launch_failed", phase="launch") from None
    lines = queue.Queue(maxsize=256)

    def reader():
        try:
            for _ in range(256):
                line = p.stdout.readline(65537)
                if not line:
                    lines.put_nowait(None)
                    return
                if len(line) > 65536:
                    lines.put_nowait(False)
                    return
                lines.put_nowait(line)
        except (OSError, ValueError, queue.Full):
            pass

    worker = threading.Thread(target=reader, daemon=True)
    worker.start()
    deadline = time.monotonic() + timeout

    def send(message, phase):
        try:
            p.stdin.write(json.dumps(message) + "\n")
            p.stdin.flush()
        except (OSError, ValueError):
            raise TelemetryError("rpc_write_failed", phase=phase) from None

    def response(identifier, phase):
        for _ in range(256):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TelemetryError("rpc_timeout", phase=phase)
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                raise TelemetryError("rpc_timeout", phase=phase) from None
            if line is None:
                raise TelemetryError("rpc_eof", phase=phase)
            if line is False:
                raise TelemetryError("rpc_response_too_large", phase=phase)
            try:
                data = json.loads(line)
            except (ValueError, TypeError):
                raise TelemetryError("rpc_invalid_json", phase=phase) from None
            if not isinstance(data, dict):
                raise TelemetryError("rpc_invalid_envelope", phase=phase)
            if "id" not in data:
                if type(data.get("method")) is not str:
                    raise TelemetryError("rpc_invalid_envelope", phase=phase)
                continue
            if type(data["id"]) is not int or data["id"] != identifier:
                raise TelemetryError("rpc_unexpected_id", phase=phase)
            if "error" in data:
                raise _rpc_error(data["error"], phase)
            if "result" not in data:
                raise TelemetryError("rpc_missing_result", phase=phase)
            return data["result"]
        raise TelemetryError("rpc_response_limit", phase=phase)

    try:
        send({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "batlab_quota", "version": "1.1"}}}, "initialize")
        if not isinstance(response(1, "initialize"), dict):
            raise TelemetryError("rpc_invalid_initialize", phase="initialize")
        send({"method": "initialized"}, "initialize")
        send({"id": 2, "method": "account/rateLimits/read", "params": {}}, "read")
        return response(2, "read")
    finally:
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=2)
        p.stdout.close()
        worker.join(timeout=1)


def emit_diagnostic(value):
    print("QUOTA_TELEMETRY: " + json.dumps(value, sort_keys=True), flush=True)


def collect(now=None, rpc=read_rpc, *, attempts=MAX_ATTEMPTS, sleep=time.sleep,
            diagnostic=emit_diagnostic):
    """At most three reads with 1/2 s backoff; no cached renewal fallback."""
    if type(attempts) is not int or not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError("attempts must be in [1, 3]")
    for attempt in range(1, attempts + 1):
        start, monotonic_start = time.time(), time.monotonic()
        detail = {"attempt": attempt, "method": "account/rateLimits/read"}
        try:
            raw = rpc()
            received = time.time()
            elapsed = time.monotonic() - monotonic_start
            if abs((received - start) - elapsed) > 2:
                raise TelemetryError("wall_clock_changed", phase="validation")
            snap = validate_response(raw, received if now is None else now)
            detail.update(status="valid", phase="validation", rpc_id=2,
                          elapsed_ms=round(elapsed * 1000), observed_at_utc=utc(snap.observed_at),
                          windows=[{"name": w.name, "remaining_percent": w.remaining_percent,
                                    "duration_minutes": {"short": 300, "weekly": 10080}.get(w.name),
                                    "resets_at_utc": utc(w.resets_at)} for w in snap.windows])
            diagnostic(detail)
            return snap
        except (OSError, RuntimeError, ValueError, queue.Empty) as exc:
            error = exc if isinstance(exc, TelemetryError) else TelemetryError("read_failed")
            retry = attempt < attempts and error.reason not in (
                "rpc_authentication", "rpc_unsupported", "cli_unavailable", "native_cli_unavailable",
                "ordinary_usage_not_verified", "backend_usage_restricted")
            detail.update(status="unknown", phase=error.phase, reason=error.reason,
                          rpc_id={"initialize": 1, "read": 2}.get(error.phase),
                          elapsed_ms=round((time.monotonic() - monotonic_start) * 1000),
                          rpc_code=error.rpc_code, retry_seconds=attempt if retry else None)
            diagnostic(detail)
            if not retry:
                return None
            sleep(attempt)
    return None
