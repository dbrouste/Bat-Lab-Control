"""Source-only scientific contracts, integration and filesystem/network guards."""
import copy
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import p43q_benchmark_protocol as q


class ProtocolTests(unittest.TestCase):
    def test_fixture_is_deterministic_fresh_and_balanced(self):
        first, second = q.synthetic_manifest(), q.synthetic_manifest()
        self.assertEqual(first, second)
        self.assertEqual(q.validate_manifest(first), dict(records=4, wav_groups=4,
            available_reference_chirps=6, partial_positive_wavs=2, reviewed_negative_wavs=2))
        first["metrics"]["missing_observation"] = "corrupted"
        self.assertEqual(second["metrics"], q.METRICS)

    def test_all_predeclared_unsafe_protocols_are_refused(self):
        self.assertEqual(len(q.synthetic_cases()), 11)
        for name, accepted, manifest in q.synthetic_cases():
            with self.subTest(name=name):
                if accepted:
                    q.validate_manifest(manifest)
                else:
                    with self.assertRaises(ValueError):
                        q.validate_manifest(manifest)

    def test_closed_schema_and_strict_counts_booleans(self):
        for change in (
            lambda m: m.update(project="external"),
            lambda m: m.update(schema_version=True),
            lambda m: m.update(synthetic_only=1),
            lambda m: m["protections"].update(p3_use=0),
            lambda m: m["records"][0].update(annotation_path="human_decisions.csv"),
            lambda m: m["records"][0].update(reference_chirps=True),
            lambda m: m["records"][0].update(reference_chirps=-1),
            lambda m: m["records"][0].update(reference_chirps=3.5),
            lambda m: m["records"][1].update(exhaustive_review=1),
            lambda m: m["records"][0].update(wav_group="C:/protected/audio.wav"),
            lambda m: m["records"][1].update(record_id=m["records"][0]["record_id"]),
            lambda m: m["records"][2].update(wav_group=m["records"][0]["wav_group"],
                                              partition="development"),
            lambda m: m.update(records=[]),
        ):
            manifest = q.synthetic_manifest()
            change(manifest)
            with self.subTest(manifest=manifest):
                with self.assertRaises(ValueError):
                    q.validate_manifest(manifest)
        for invalid in (None, "human_decisions.csv", [], {}):
            with self.assertRaises(ValueError):
                q.validate_manifest(invalid)

    def test_partial_coverage_never_implies_negative_labels_or_precision(self):
        metrics = q.analyze()[0]["metrics"]
        self.assertEqual(metrics["partial_positive"]["denominator"], "available_manual_reference_chirps")
        self.assertIn("unknown", metrics["partial_positive"]["unmatched_detection"])
        self.assertEqual(metrics["reviewed_no_chirp"]["denominator"],
                         "exhaustively_reviewed_no_chirp_wavs")
        self.assertIn("undefined/null", metrics["zero_denominator"])
        self.assertIn("unknown", metrics["missing_observation"])
        summary = q.analyze()[0]
        self.assertFalse(summary["scientific_evaluation_run"])
        self.assertFalse(summary["scientific_merge_authorized"])

    def test_analysis_performs_no_filesystem_reads_or_discovery(self):
        with patch("builtins.open", side_effect=AssertionError("file read")), \
             patch("io.open", side_effect=AssertionError("path read")), \
             patch("os.open", side_effect=AssertionError("descriptor read")), \
             patch("os.scandir", side_effect=AssertionError("directory discovery")), \
             patch("os.listdir", side_effect=AssertionError("directory discovery")), \
             patch.object(Path, "stat", side_effect=AssertionError("metadata read")):
            one, two = q.analyze(), q.analyze()
        self.assertEqual(one, two)
        summary, table, example = one
        rows = list(csv.DictReader(io.StringIO(table)))
        self.assertEqual((len(rows), summary["accepted_protocols"], summary["rejected_protocols"]),
                         (11, 1, 10))
        self.assertEqual(summary["results_csv_sha256"], hashlib.sha256(table.encode()).hexdigest())
        self.assertEqual(summary["example_manifest_sha256"],
                         hashlib.sha256(q.canonical(example).encode()).hexdigest())

    def test_cli_under_audit_guard_never_reads_annotations_or_protected_roots(self):
        # Fresh interpreter covers imports, CLI and report generation. ALL runtime
        # opens must be Python source/stdlib or writes under the new output root.
        # Deny path discovery/network/process escape, not just known label names.
        source = Path(__file__).resolve().parents[1]
        guard = r'''
import json, os, pathlib, runpy, sys
source, output = map(pathlib.Path, sys.argv[1:])
source, output = source.resolve(), output.resolve()
stdlib = pathlib.Path(os.__file__).resolve().parent
sys.path.insert(0, str(source))
def inside(p, root):
    return p == root or root in p.parents
def audit(event, args):
    if event == 'open':
        name, mode, flags = args
        if isinstance(name, int):
            raise AssertionError('unexpected descriptor open')
        p = pathlib.Path(name).absolute()
        writing = bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        allowed = inside(p, output) if writing else (
            (inside(p, source / 'scripts') or inside(p, stdlib))
            and p.suffix in ('.py', '.pyc', '.pyd'))
        if not allowed:
            raise AssertionError('protected file access: ' + str(p))
    if event in ('os.listdir', 'os.scandir'):
        p = pathlib.Path(args[0]).absolute()
        if not (inside(p, source) or inside(p, stdlib)):
            raise AssertionError('external discovery: ' + str(p))
    if event.startswith(('socket.', 'subprocess.', 'os.system')):
        raise AssertionError('network/process forbidden')
sys.addaudithook(audit)
# Prove the guard is live for the exact vetoed dependency and protected inputs.
for name in ('human_decisions.csv', 'frozen_review.json', 'real.wav', 'annotations.json'):
    try:
        open(source.parent / 'protected' / name, 'rb')
    except AssertionError:
        pass
    else:
        raise AssertionError('guard failed')
sys.argv = ['p43q', '--output', str(output)]
runpy.run_module('scripts.p43q_benchmark_protocol', run_name='__main__')
'''
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report"
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
                ("BATLAB_", "GH_", "GITHUB_", "PYTHONPATH"))}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            result = subprocess.run([sys.executable, "-I", "-B", "-c", guard,
                str(source), str(output)], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            summary = json.loads((output / "summary.json").read_text())
            self.assertEqual(summary["status"], q.STATUS)
            self.assertEqual(q.validate_manifest(json.loads(
                (output / "protocol_example.json").read_text())), summary["fixture_inventory"])
            self.assertEqual({p.name for p in output.iterdir()}, {
                "summary.json", "protocol_example.json", "protocol_template.json", "protocol_cases.csv"})
            self.assertEqual((output / "protocol_cases.csv").read_bytes(), q.analyze()[1].encode())
            before = {p.name: p.read_bytes() for p in output.iterdir()}
            with self.assertRaises(FileExistsError):
                q.main(["--output", str(output)])
            self.assertEqual(before, {p.name: p.read_bytes() for p in output.iterdir()})

    def test_project_argument_rejected_and_no_external_helper_imported(self):
        with self.assertRaises(SystemExit) as err:
            q.main(["--project", "protected", "--output", "unused"])
        self.assertEqual(err.exception.code, 2)
        import ast
        tree = ast.parse(Path(q.__file__).read_text())
        imports = {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                   and n.module}
        imports.update(a.name.split('.')[0] for n in ast.walk(tree)
                       if isinstance(n, ast.Import) for a in n.names)
        self.assertTrue(imports <= {"__future__", "argparse", "copy", "csv", "hashlib", "io",
                                   "json", "re", "pathlib"}, imports)


if __name__ == "__main__":
    unittest.main()
