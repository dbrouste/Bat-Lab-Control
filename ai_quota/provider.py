"""Read-only Codex app-server adapter. Never starts a thread or model turn."""
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time

from .engine import Snapshot, Window


def executable():
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex unavailable")
    if os.name == "nt" and Path(cli).suffix.lower() in (".cmd", ".bat", ".ps1"):
        # Execute the native npm payload, never cmd.exe or a shell interpolation.
        candidates = list((Path(cli).parent / "node_modules/@openai/codex").glob(
            "node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
        if len(candidates) != 1:
            raise RuntimeError("Native Codex executable unavailable")
        cli = str(candidates[0])
    return cli


def parse_response(result, observed_at):
    """Only included Codex quota, never purchased credits or token estimates."""
    try:
        if not isinstance(result, dict):
            return None
        if "ordinaryUsageAllowed" in result and result["ordinaryUsageAllowed"] is not True:
            return None
        buckets = result.get("rateLimitsByLimitId")
        data = buckets.get("codex") if isinstance(buckets, dict) else result["rateLimits"]
        if not isinstance(data, dict) or data.get("limitId") not in (None, "codex"):
            return None
        if data.get("spendControlReached") or data.get("rateLimitReachedType"):
            return None
        windows = []
        for source, name in (("primary", "short"), ("secondary", "weekly")):
            w = data[source]
            used, reset = w["usedPercent"], w["resetsAt"]
            if type(used) not in (int, float) or not math.isfinite(used) or not 0 <= used <= 100:
                return None
            if type(reset) not in (int, float) or not math.isfinite(reset):
                return None
            windows.append(Window(name, 100 - used, reset))
        # Spend controls are additional constraints, not extra budget.
        individual = data.get("individualLimit")
        if individual is not None:
            remaining, reset = individual["remainingPercent"], individual["resetsAt"]
            if type(remaining) not in (int, float) or not math.isfinite(remaining) or not 0 <= remaining <= 100:
                return None
            if type(reset) not in (int, float) or not math.isfinite(reset):
                return None
            windows.append(Window("individual", remaining, reset))
        return Snapshot(observed_at, tuple(windows))
    except (KeyError, TypeError, ValueError):
        return None


def read_rpc(timeout=20):
    """Bounded stdio handshake and account/rateLimits/read; discard raw secrets."""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("GH_", "GITHUB_", "BATLAB_"))
           and not k.upper().endswith(("_TOKEN", "_SECRET", "_API_KEY", "_PASSWORD"))}
    p = subprocess.Popen([executable(), "app-server", "--listen", "stdio://"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env)
    lines = queue.Queue(maxsize=256)

    def reader():
        try:
            for line in p.stdout:
                lines.put_nowait(line)
        except (ValueError, queue.Full):
            pass

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.monotonic() + timeout

    def send(message):
        p.stdin.write(json.dumps(message) + "\n")
        p.stdin.flush()

    def response(identifier):
        for _ in range(256):
            line = lines.get(timeout=max(0.01, deadline - time.monotonic()))
            data = json.loads(line)
            if data.get("id") == identifier:
                if "error" in data:
                    raise RuntimeError("Quota RPC unavailable")
                return data["result"]
        raise RuntimeError("Quota RPC response limit")

    try:
        send({"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "batlab_quota", "version": "1.0"}}})
        response(1)
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read", "params": {}})
        return response(2)
    finally:
        p.stdin.close()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()


def collect(now=None, rpc=read_rpc):
    try:
        raw = rpc()
        return parse_response(raw, time.time() if now is None else now)
    except (OSError, RuntimeError, ValueError, queue.Empty):
        return None
