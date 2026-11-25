"""Synthetic-only checks; CLI writes stay in memory."""
import ast
import contextlib
import copy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import random
import runpy
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings

from scripts import p44c_calibration_readiness as s

ROOT = Path(s.__file__).absolute().parents[1]
DIR = SimpleNamespace(st_mode=stat.S_IFDIR)


def put(obj, path, value):
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value


def reseal(p):
    p["preregistration"]["protocol_sha256"] = s.seal_protocol(p)


def oracle(refs, obs):
    """Independent exhaustive maximum matching, only for tiny fixtures."""
    def visit(i, used):
        if i == len(refs):
            return 0
        best = visit(i + 1, used)
        for j, o in enumerate(obs):
            if (j not in used and abs(refs[i]["time_s"] - o["time_s"]) <= 0.015
                    and abs(refs[i]["frequency_khz"] - o["frequency_khz"]) <= 0.5):
                best = max(best, 1 + visit(i + 1, used | {j}))
        return best
    return visit(0, set())


class ReadinessTests(unittest.TestCase):
    def assert_fields(self, row, **expected):
        self.assertEqual({key: row[key] for key in expected}, expected)

    def test_factories_and_cases(self):
        p, q = s.synthetic_protocol(), s.synthetic_protocol()
        self.assertEqual(p, q)
        self.assertEqual((s.SEED, s.BOOTSTRAP_SEED, s.BOOTSTRAP_REPLICATES), (44403, 44404, 1000))
        self.assertEqual(s.validate_protocol(p), dict(wavs=14, sessions=7, reference_events=16, validation_wavs=12))
        self.assertEqual(s.synthetic_outcomes(p), s.synthetic_outcomes(q))
        self.assertEqual(p["preregistration"]["protocol_sha256"], s.seal_protocol(p))
        self.assertEqual(p["baseline"]["sha256"], s.digest(s.BASELINE_SPEC))
        p["records"][0]["reference_events"].clear()
        self.assertEqual(q, s.synthetic_protocol())
        for name, accepted, p, o in s.synthetic_cases():
            with self.subTest(case=name):
                if accepted:
                    s.measure(p, o)
                else:
                    self.assertRaises(ValueError, s.measure, p, o)
        self.assertRaises(ValueError, s.synthetic_outcomes, q, "unregistered")

    def test_protocol_types_bounds_paths(self):
        changes = [
            (("schema_version",), True), (("synthetic_only",), 1),
            (("protections", "p3_opened"), 0), (("baseline", "frozen"), 1), (("records",), []),
            (("preregistration", "design", "uncertainty", "replicates"), True),
        ]
        changes += [(("records", 0, key), value) for key, value in (
            ("record_id", "../input.wav"),
            ("partition", "P3"), ("coverage", []), ("duration_s", True),
            ("duration_s", float("nan")), ("duration_s", 10 ** 999), ("duration_s", 3601),
            ("reference_events", []), ("exhaustive_review", 0))]
        changes += [(("records", 1, "exhaustive_review"), 1)]
        for path, value in changes:
            p = s.synthetic_protocol()
            put(p, path, value)
            with self.subTest(path=path, value=value):
                self.assertRaises(ValueError, s.validate_protocol, p)
        for invalid in (None, "input.json", {}):
            self.assertRaises(ValueError, s.validate_protocol, invalid)
        p = s.synthetic_protocol()
        p["records"] *= 36
        self.assertRaises(ValueError, s.validate_protocol, p)

    def test_resealed_leakage_and_coverage(self):
        for key in ("session_id", "wav_group", "record_id", "review_id", "reference_events", "content"):
            p = s.synthetic_protocol()
            if key == "content":
                for field in ("synthetic_content_token", "synthetic_content_sha256"):
                    p["records"][2][field] = p["records"][0][field]
            else:
                p["records"][2][key] = copy.deepcopy(p["records"][0][key])
            reseal(p)
            with self.subTest(key=key):
                self.assertRaises(ValueError, s.validate_protocol, p)
        for i, value in ((0, True), (1, False)):
            p = s.synthetic_protocol()
            p["records"][i]["exhaustive_review"] = value
            reseal(p)
            self.assertRaises(ValueError, s.validate_protocol, p)

    def test_outcome_schema_and_binding(self):
        p = s.synthetic_protocol()
        for events in (None, [s.event("synthetic_x", True, 24)],
                       [s.event("synthetic_x", 1, 24)] * 2,
                       [s.event(f"synthetic_x_{i}", 1, 24) for i in range(s.MAX_EVENTS + 1)]):
            o = s.synthetic_outcomes(p)
            o["results"][0]["events"] = events
            self.assertRaises(ValueError, s.validate_outcomes, p, o)
        o = s.synthetic_outcomes(p)
        p["records"][2]["duration_s"] = 20
        reseal(p)
        self.assertRaisesRegex(ValueError, "different preregistration", s.validate_outcomes, p, o)

    def test_matching_oracle_and_boundaries(self):
        refs = [s.event("synthetic_a", 1, 24), s.event("synthetic_b", 1.02, 24)]
        obs = [s.event("synthetic_x", 1.01, 24), s.event("synthetic_y", 0.99, 24)]
        self.assertEqual(s.match_events(refs, obs), [(0, 1), (1, 0)])
        self.assertEqual(len(s.match_events(refs, obs[:1])), 1)
        self.assertRaises(ValueError, s.match_events, refs * 51, obs)
        ref = [s.event("synthetic_r", 0, 24)]
        for time, freq, expected in ((0.015, 24.5, 1), (math.nextafter(0.015, 1), 24.5, 0),
                                     (0.015, math.nextafter(24.5, 25), 0)):
            self.assertEqual(len(s.match_events(ref, [s.event("synthetic_o", time, freq)])), expected)
        rng = random.Random(905)
        for _ in range(60):
            refs, obs = [[s.event(f"synthetic_x_{i}", rng.randrange(5) * 0.01, 24 + rng.randrange(2))
                          for i in range(rng.randrange(5))] for _ in range(2)]
            matches = s.match_events(refs, obs)
            self.assertEqual(len(matches), oracle(refs, obs))
            self.assertEqual(len({i for i, j in matches}), len(matches))
            self.assertEqual(len({j for i, j in matches}), len(matches))

    def test_pair_arithmetic_and_attribution(self):
        p = s.synthetic_protocol()
        o = s.synthetic_outcomes(p, "complete")
        by_id = {r["record_id"]: r for r in p["records"]}
        for row in o["results"]:
            refs = by_id[row["record_id"]]["reference_events"]
            row["events"] = [] if row["arm"] == s.ARMS[0] else (
                copy.deepcopy(refs) + [s.event("synthetic_extra", 8, 60)])
        pairs, metrics = s.measure(p, o)
        for metric, denominator in zip(metrics, (15, 6)):
            self.assert_fields(metric, paired_denominator=denominator, baseline_numerator=0,
                candidate_numerator=denominator, candidate_minus_baseline=1, delta_ci95_session_bootstrap=[1, 1])
        for row in pairs:
            if row["coverage"] == "partial_positive":
                self.assertEqual(row["candidate_unmatched_positive_events_unknown_attribution"], 1)
        self.assertNotIn("precision", metrics[0])
        o["results"][0].update(state="unknown", events=None, reason="synthetic_not_observed")
        pairs, metrics = s.measure(p, o)
        m = metrics[0]
        self.assert_fields(m, eligible_denominator=15, paired_denominator=13,
                           unknown_pair_denominator=2, candidate_numerator=13, candidate_only_wavs=1)
        self.assert_fields(pairs[0], candidate_observed_numerator=2, candidate_numerator=None)

    def test_missingness_and_cluster_bootstrap(self):
        p = s.synthetic_protocol()
        pairs, (pos, neg) = s.measure(p, s.synthetic_outcomes(p))
        self.assert_fields(pos, complete_pair_wavs=4, unknown_pair_wavs=2, paired_denominator=11)
        self.assertEqual((pos["baseline_only_wavs"], pos["both_unknown_wavs"], neg["candidate_only_wavs"]), (1, 1, 1))
        self.assertTrue(any(r["baseline_missing_reason"] == "absent_outcome" for r in pairs))
        for scenario, reason in (("all_missing", "zero_paired_denominator"),
                                 ("single_session", "fewer_than_two_paired_sessions")):
            _, metrics = s.measure(p, s.synthetic_outcomes(p, scenario))
            for m in metrics:
                self.assert_fields(m, delta_ci95_session_bootstrap=None, uncertainty_reason=reason)
                if scenario == "all_missing":
                    self.assert_fields(m, candidate_minus_baseline=None, baseline_numerator=None, unknown_pair_wavs=6)
        rows = [dict(session_id=session, coverage="partial_positive", pair_state="complete",
            baseline_state="known", candidate_state="known", planned_denominator=d,
            denominator=d, baseline_numerator=b, candidate_numerator=c)
            for session, b, c, d in (("synthetic_a", 0, 1, 1), ("synthetic_b", 3, 0, 3))]
        m = s.aggregate(rows, "partial_positive")
        # Pooled ratios; aa, ab, ba, bb cluster draws.
        self.assert_fields(m, candidate_minus_baseline=-0.5, delta_ci95_session_bootstrap=[-1, 1])
        self.assertEqual(m, s.aggregate(rows[::-1], "partial_positive"))
        rows[1]["session_id"] = "synthetic_a"
        self.assertIsNone(s.aggregate(rows, "partial_positive")["delta_ci95_session_bootstrap"])

    def test_reports_without_inputs_or_network(self):
        with contextlib.ExitStack() as stack:
            for target in ("builtins.open", "io.open", "os.open", "os.listdir", "os.scandir",
                           "pathlib.Path.stat", "pathlib.Path.lstat", "subprocess.Popen", "socket.socket"):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            one, two = s.build_report(), s.build_report()
        self.assertEqual(one, two)
        summary, tables = one
        self.assert_fields(summary, status="p44c_calibration_readiness_descriptive_only",
            scientific_evaluation_run=False, source_inputs_read=0,
            fail_closed_examples=dict(total=24, accepted=4, rejected=20),
            outcome_sha256=s.digest(summary["outcome_example"]))
        self.assertTrue(all(summary[key] is False for key in s.PROTECTIONS))
        self.assertFalse(summary["readiness"]["real_data_evaluation_authorized"])
        for name, table in tables.items():
            self.assertEqual(summary["csv_sha256"][name], hashlib.sha256(table.encode()).hexdigest())
        for row in csv.DictReader(io.StringIO(tables["synthetic_pairs.csv"])):
            if row["pair_state"] == "unknown":
                self.assert_fields(row, candidate_minus_baseline="", denominator="")
        for text in ("separately approved access and protocol", "not a trusted timestamp", "missingness may be informative"):
            self.assertIn(text, json.dumps(summary, allow_nan=False))

    def test_module_cli_in_memory(self):
        captured = {}

        class Capture(io.StringIO):
            def __init__(self, path):
                super().__init__()
                self.path = path

            def __exit__(self, *args):
                data = self.getvalue()
                captured[self.path.name] = json.loads(data) if self.path.suffix == ".json" else data
                return super().__exit__(*args)

        def fake_open(path, mode, **kwargs):
            self.assertEqual((path.parent, mode, kwargs), (output, "x", dict(encoding="utf-8", newline="")))
            return Capture(path)

        summary, tables = s.build_report()
        for argument in (ROOT / "p44c_report_test", ROOT.parent / "p44c_report_test",
                         ROOT / "scripts" / "p44c_report_test", ROOT / "control",
                         Path("synthetic reports") / "run-01"):
            output = Path(s.os.path.abspath(argument))
            captured.clear()
            with self.subTest(output=argument), \
                 patch.object(sys, "argv", ["p44c", "--output", str(argument)]), \
                 patch.object(Path, "lstat", return_value=DIR) as metadata, \
                 patch.object(Path, "mkdir") as mkdir, \
                 patch.object(Path, "open", autospec=True, side_effect=fake_open), \
                 contextlib.redirect_stdout(io.StringIO()), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                runpy.run_module("scripts.p44c_calibration_readiness", run_name="__main__")
                mkdir.assert_called_once_with(exist_ok=False)
                self.assertEqual(metadata.call_count, len(output.parents))
                self.assertEqual(captured, {"summary.json": summary, **tables})

    def test_output_refusals(self):
        summary, tables = s.build_report()
        for output in ("../p44c_report_test", ROOT / "scripts" / ".." / "report"):
            with patch.object(Path, "lstat", side_effect=AssertionError("metadata access")), self.assertRaises(ValueError):
                s.write_report(output, summary, tables)
        output = ROOT / "p44c_report_test"
        with patch.object(Path, "lstat", return_value=DIR), \
             patch.object(Path, "mkdir", side_effect=FileExistsError), \
             patch.object(Path, "open", side_effect=AssertionError("overwrite")), self.assertRaises(FileExistsError):
            s.write_report(output, summary, tables)
        for ancestor, mode, flags in ((output.parent, stat.S_IFDIR, 0x400),
                                      (output.parent.parent, stat.S_IFDIR, 0x400),
                                      (output.parent, stat.S_IFLNK, 0),
                                      (output.parent.parent, stat.S_IFLNK, 0),
                                      (output.parent, stat.S_IFREG, 0)):
            visited = []

            def metadata(path):
                visited.append(path)
                return SimpleNamespace(st_mode=mode if path == ancestor else stat.S_IFDIR,
                                       st_file_attributes=flags if path == ancestor else 0)

            with self.subTest(ancestor=ancestor, mode=mode, flags=flags), \
                 patch.object(Path, "lstat", autospec=True, side_effect=metadata), \
                 patch.object(Path, "mkdir", side_effect=AssertionError("redirected write")), self.assertRaises(ValueError):
                s.write_report(output, summary, tables)
            self.assertEqual(visited, list(reversed(output.parents))[:visited.index(ancestor) + 1])
        for argv in ([], ["--project", "forbidden", "--output", "p44c_report_test"],
                     ["--input", "forbidden", "--output", "p44c_report_test"], ["--out", "p44c_report_test"]):
            with patch.object(s, "build_report", side_effect=AssertionError("report work")), \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
                s.main(argv)
            self.assertEqual(err.exception.code, 2)

    def test_imports_and_size(self):
        source, tests = Path(s.__file__).read_bytes(), Path(__file__).read_bytes()
        self.assertLessEqual(len(source) + len(tests), 45000)
        tree = ast.parse(source)
        imports = {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        imports.update(a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names)
        self.assertEqual(imports, set("__future__ argparse copy csv hashlib io json math os pathlib random re stat".split()))
        self.assertFalse(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                             and n.func.id in ("eval", "exec", "__import__") for n in ast.walk(tree)))


if __name__ == "__main__":
    unittest.main()
