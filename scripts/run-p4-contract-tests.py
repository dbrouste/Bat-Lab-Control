"""Source-only P4 suites, each in a fresh interpreter to prevent module leakage."""
import os
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("GH_", "GITHUB_", "BATLAB_", "AWS_", "AZURE_", "GOOGLE_"))
        and not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for test in sorted((root / "tests").glob("test_p4*.py")):
        bootstrap = "import sys,runpy; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('unittest',run_name='__main__')"
        result = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(root), "discover",
                                 "-s", str(root / "tests"), "-p", test.name, "-v"],
                                cwd=root, env=env, timeout=180)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
