"""Materialize declared LF source bytes in a disposable Actions checkout.

Git may reuse unchanged CRLF files when .gitattributes first gains eol=lf.
Only tracked controller Python/YAML is touched; logical content must equal
the checked-out Git object before any rewrite. Never run against a corpus.
"""
from pathlib import Path
import os
import subprocess


def normalize(root):
    root = Path(root).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")
           and k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    names = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--", "*.py", "*.yml"], env=env)
    for raw_name in names.split(b"\0"):
        if not raw_name:
            continue
        name = raw_name.decode("utf-8")
        path = root / name
        if not path.resolve().is_relative_to(root):
            raise ValueError("tracked source redirected outside checkout")
        for item in (path, *path.parents):
            if item == root.parent:
                break
            if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                raise ValueError("tracked source uses a redirected path")
        original = path.read_bytes()
        normalized = original.replace(b"\r\n", b"\n")
        expected = subprocess.check_output(["git", "-C", str(root), "show", "HEAD:" + name], env=env)
        if normalized != expected:
            raise ValueError("source differs from checked-out Git object")
        if original != normalized:
            path.write_bytes(normalized)


if __name__ == "__main__":
    normalize(Path(__file__).resolve().parents[1])
