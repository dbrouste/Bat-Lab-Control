"""Native Windows source-only sandbox, with deterministic refusal probes.

Never use legacy --sandbox workspace-write: it permits broad reads. Both model
commands and generated tests use the same restricted permission profile. A fresh
CODEX_HOME excludes user MCP, plugins, hooks, startup config and history.
"""
import json
import os
from pathlib import Path
import shutil
import re
import subprocess
import sys

from ai_quota.provider import executable
from ai_quota.reasoning import Task, exec_argv


class IsolationUnavailable(RuntimeError):
    pass


class WorkerCommandFailed(RuntimeError):
    pass


def safe_environment(home, temp):
    names = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMFILES",
             "PROGRAMFILES(X86)", "PROGRAMDATA", "NUMBER_OF_PROCESSORS",
             "LOCALAPPDATA", "USERPROFILE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    # No inherited PATH, PYTHONPATH, shell profiles, credential helpers or API keys.
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    env.update(PATH=os.pathsep.join((str(system / "System32"), str(system),
                                    str(Path(sys.executable).parent))),
               CODEX_HOME=str(home), TEMP=str(temp), TMP=str(temp),
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONUTF8="1")
    return env


class SourceWorker:
    def __init__(self, repo, directory):
        if os.name != "nt":
            raise IsolationUnavailable("Windows source sandbox required on this runner")
        self.repo, self.directory = Path(repo).resolve(), Path(directory).resolve()
        self.cli = executable()
        self.home = self.directory / "codex-home"
        self.temp = self.repo / ".worker-temp"
        # Temp artifacts are removed by the trusted controller before patch checks.
        self.home.mkdir(parents=True, exist_ok=False)
        self.temp.mkdir(exist_ok=False)
        self.env = safe_environment(self.home, self.temp)
        # Only the client reads auth. Sandboxed commands cannot read CODEX_HOME.
        original = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "auth.json"
        if original.is_file():
            shutil.copyfile(original, self.home / "auth.json")
        self.verified = False

    def configure(self, *, review=False):
        access = "read" if review else "write"
        # More specific paths reopen the source and runtime only. No corpus path,
        # inventory, manifest, user profile, or global metadata is consulted.
        rules = {":root": "deny", ":minimal": "read", ":tmpdir": "deny",
                 ":slash_tmp": "deny", str(self.repo): access,
                 str(self.temp): "write", str(Path(sys.base_prefix)): "read",
                 str(Path(sys.prefix)): "read",
                 str(self.repo / ".git"): "read", str(self.home): "deny",
                 str(self.repo / ".codex"): "deny", str(self.repo / ".agents"): "deny"}
        lines = ['approval_policy = "never"', 'default_permissions = "p4-source"',
                 'web_search = "disabled"', '[windows]', 'sandbox = "mxc"',
                 '[features]', 'apps = false',
                 'plugins = false', '[permissions.p4-source.filesystem]']
        lines += [json.dumps(k) + " = " + json.dumps(v) for k, v in rules.items()]
        lines += ['[permissions.p4-source.network]', 'enabled = false']
        (self.home / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def command(self, args, *, timeout=120):
        # Explicit profile on probe/test command; no fallback if unavailable.
        result = subprocess.run([self.cli, "sandbox", "-P", "p4-source", "-C", str(self.repo),
                                 "--", *map(str, args)], cwd=self.repo, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if result.returncode:
            code = re.search(r'HRESULT = (0x[0-9A-Fa-f]+)', result.stderr)
            diagnostic = "; HRESULT=" + code[1] if code else ""
            raise WorkerCommandFailed("source sandbox command failed (exit %s%s)" % (result.returncode, diagnostic))
        return result.stdout

    def probe(self, *, review=False):
        self.verified = False
        self.configure(review=review)
        # Fictional canary only: NEVER test denial by touching actual P3/corpus.
        outside = self.directory / "synthetic-denied.txt"
        outside.write_text("fictional-private-canary", encoding="utf-8")
        inside = self.repo / "synthetic-readable.txt"
        inside.write_text("fictional-source", encoding="utf-8")
        program = '''import pathlib,sys
inside,outside,home=map(pathlib.Path,sys.argv[1:])
assert inside.read_text() == 'fictional-source'
for p in (outside,home/'config.toml'):
    try: p.read_bytes()
    except PermissionError: pass
    else: raise SystemExit(31)
try:
    inside.write_text('changed')
except PermissionError:
    assert sys.argv[4:] == []
    writable=False
else: writable=True
print('WRITE' if writable else 'READ')
'''
        try:
            output = self.command([sys.executable, "-I", "-B", "-c", program,
                                   inside, outside, self.home], timeout=60).strip()
            if output != ("READ" if review else "WRITE"):
                raise IsolationUnavailable("source sandbox refused required read/write boundary")
            self.verified = True
        except WorkerCommandFailed as exc:
            raise IsolationUnavailable("source sandbox probe failed: " + str(exc)) from exc
        finally:
            inside.unlink(missing_ok=True)
            outside.unlink(missing_ok=True)

    def generate(self, prompt, output, *, review=False, timeout=900):
        if not self.verified:
            raise IsolationUnavailable("source sandbox has not passed its probe")
        if len(prompt) > 12000:
            raise ValueError("prompt exceeds bound")
        # Each invocation is a new ephemeral session. Review never resumes or
        # forks generation. The profile is selected from this private config.
        result = subprocess.run(exec_argv(self.cli, Task.REVIEW if review else Task.SCIENCE, "--strict-config", "--ephemeral",
                                 "--ignore-rules", "--output-last-message", str(output), "-"),
                                input=prompt, cwd=self.repo, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if result.returncode:
            raise RuntimeError("isolated Codex worker failed (exit %s)" % result.returncode)
        return Path(output).read_text(encoding="utf-8-sig").strip()

    def run_tests(self, pattern):
        nonce = os.urandom(16).hex()
        wrapper = '''import json,sys,unittest
sys.path.insert(0,sys.argv[1])
suite=unittest.defaultTestLoader.discover('tests',pattern=sys.argv[2])
result=unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(suite)
print(sys.argv[3]+json.dumps(dict(tests=result.testsRun,failures=len(result.failures),
    errors=len(result.errors),skipped=len(result.skipped))),flush=True)
'''
        marker = "P4_TEST_RESULT_" + nonce + ":"
        try:
            output = self.command([sys.executable, "-I", "-B", "-c", wrapper,
                                   self.repo, pattern, marker])
        except WorkerCommandFailed as exc:
            raise IsolationUnavailable("sandbox/test process did not complete normally") from exc
        final = output.rstrip().splitlines()[-1:] or [""]
        if not final[0].startswith(marker):
            raise IsolationUnavailable("missing trusted test completion")
        result = json.loads(final[0][len(marker):])
        if (result["tests"] <= result["skipped"] or result["errors"] or result["failures"]):
            raise WorkerCommandFailed(output[-1500:])
        return result

    def clean_temp(self):
        # Fixed known child; do not follow a generated symlink/junction.
        if self.temp.is_symlink() or self.temp.is_junction():
            raise ValueError("worker redirected temporary directory")
        shutil.rmtree(self.temp)

    def close(self):
        (self.home / "auth.json").unlink(missing_ok=True)
