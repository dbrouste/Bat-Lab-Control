"""Source-only tests; CLI reports use disposable synthetic output directories."""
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
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings

from scripts import p44e_decision_gate as s

ROOT = Path(s.__file__).absolute().parents[1]


def oracle(refs, obs):
    def visit(i, used):
        if i == len(refs):
            return 0
        best = visit(i+1, used)
        for j, o in enumerate(obs):
            if j not in used and abs(refs[i]["time_s"]-o["time_s"]) <= .015 and abs(refs[i]["frequency_khz"]-o["frequency_khz"]) <= .5:
                best = max(best, 1+visit(i+1, used | {j}))
        return best
    return visit(0, set())


class DecisionGateTests(unittest.TestCase):
    def test_factories_and_policy_cases(self):
        p = s.synthetic_protocol()
        self.assertEqual(p, s.synthetic_protocol())
        self.assertEqual(s.validate_protocol(p), dict(records=28, sessions=14, available_references=56))
        self.assertEqual(s.SEEDS, (44451, 44452, 44453))
        self.assertEqual((s.BOOTSTRAP_SEED, s.BOOTSTRAP_REPLICATES), (44454, 1000))
        self.assertEqual(p["preregistration"]["sha256"], s.seal(p))
        self.assertEqual(s.synthetic_outcomes(p), s.synthetic_outcomes(p))
        for seed in (True, 1, 44451.0):
            self.assertRaises(ValueError, s.synthetic_protocol, seed)
        self.assertRaises(ValueError, s.synthetic_outcomes, p, "unregistered")
        self.assertEqual(len(list(s.policy_cases())), 28)
        for name, p, o in s.policy_cases():
            with self.subTest(case=name):
                r = s.evaluate(p, o)
                self.assertFalse(r["policy_valid"])
                self.assertEqual(r["outcome"], "stop")
                self.assertIsNone(r["metrics"])
                self.assertIsNone(r["pairs"])
                self.assertTrue(all(r[k] is False for k in s.PROTECTIONS))

    def test_reports_and_module_cli_without_source_inputs(self):
        with contextlib.ExitStack() as stack:
            for target in ("builtins.open", "io.open", "os.open", "os.scandir", "os.listdir",
                           "pathlib.Path.stat", "pathlib.Path.lstat", "socket.socket", "subprocess.Popen"):
                stack.enter_context(patch(target, side_effect=AssertionError(target)))
            summary, tables = s.build_report()
            self.assertEqual((summary, tables), s.build_report())
        self.assertEqual(summary["status"], "p44e_decision_gate_descriptive_only")
        self.assertTrue(all(summary[k] is False for k in s.PROTECTIONS))
        self.assertEqual(summary["outcome"], "stop_pending_human_authorization")
        for name, data in tables.items():
            self.assertEqual(summary["csv_sha256"][name], hashlib.sha256(data.encode()).hexdigest())
        for row in csv.DictReader(io.StringIO(tables["fictional_metrics.csv"])):
            if row["scenario"] == "all_missing":
                self.assertEqual(row["candidate_estimate"], "")
        expected = {"summary.json": json.dumps(summary, sort_keys=True, indent=2)+"\n", **tables}
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp, contextlib.redirect_stdout(io.StringIO()):
            output = Path(tmp)/"nested"/".absolute"
            with patch.object(sys, "argv", ["p44e", "--output", str(output)]), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                runpy.run_module("scripts.p44e_decision_gate", run_name="__main__")
            relative = output.parent/"relative"
            s.main(["--output", str(relative.relative_to(Path.cwd()))])
            for directory in (output, relative):
                for existing in (directory, directory/"summary.json"):
                    self.assertRaises(FileExistsError, s.write_report, existing, summary, tables)
                self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()},
                                 {k: v.encode("utf-8") for k, v in expected.items()})
        for args in ([], ["--project", "forbidden", "--output", "p44e_demo"], ["--out", "p44e_demo"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                s.main(args)
        self.assertLessEqual(len(Path(s.__file__).read_bytes())+len(Path(__file__).read_bytes()), 45000)

    def test_external_output_and_path_guards(self):
        summary, tables = s.build_report()
        output = ROOT.parent/".synthetic_report"
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFDIR)) as metadata, \
             patch.object(Path, "mkdir") as mkdir, patch.object(Path, "open") as opened:
            s.write_report(output, summary, tables)
            mkdir.assert_called_once_with(parents=True, exist_ok=False)
            self.assertEqual(opened.call_count, 5)
            mkdir.reset_mock()
            opened.reset_mock()
            for mode, attributes in ((stat.S_IFLNK, 0), (stat.S_IFDIR, 0x400), (stat.S_IFREG, 0)):
                metadata.return_value = SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
                self.assertRaisesRegex(ValueError, "ancestor", s.write_report, output, summary, tables)
            mkdir.assert_not_called()
            opened.assert_not_called()

    def test_semantics_even_after_resealing(self):
        for field, value in (("partition", "P3"), ("record_id", "../real.wav"),
                             ("duration_s", True), ("duration_s", float("nan")),
                             ("duration_s", 10**999), ("references", []),
                             ("exhaustive_review", True)):
            p = s.synthetic_protocol()
            p["records"][4][field] = value
            if field != "duration_s":
                p["preregistration"]["sha256"] = s.seal(p)
            with self.subTest(field=field, value=value):
                self.assertRaises(ValueError, s.validate_protocol, p)
        for field in ("session_id", "record_group", "review_id", "references"):
            p = s.synthetic_protocol()
            p["records"][4][field] = copy.deepcopy(p["records"][0][field])
            p["preregistration"]["sha256"] = s.seal(p)
            self.assertRaises(ValueError, s.validate_protocol, p)
        for bad in (None, {}, "project"):
            self.assertEqual(s.evaluate(bad, {})["outcome"], "stop")
        p = s.synthetic_protocol()
        o = s.synthetic_outcomes(p)
        for events in (None, [s.event("synthetic_x", 1, 24)]*2,
                       [s.event(f"synthetic_x_{i}", 1, 24) for i in range(51)]):
            q = copy.deepcopy(o)
            q["results"][0]["events"] = events
            self.assertIsNone(s.evaluate(p, q)["metrics"])
        p["records"][4]["duration_s"] = 11
        p["preregistration"]["sha256"] = s.seal(p)
        self.assertRaisesRegex(ValueError, "different preregistration", s.measure, p, o)

    def test_independent_matching_oracle(self):
        refs = [s.event("synthetic_a", 1, 24), s.event("synthetic_b", 1.02, 24)]
        obs = [s.event("synthetic_c", 1.01, 24), s.event("synthetic_d", .99, 24)]
        self.assertEqual(s.match_events(refs, obs), [(0, 1), (1, 0)])
        rng = random.Random(5445)
        for _ in range(60):
            refs, obs = [[s.event(f"synthetic_{i}", rng.randrange(5)*.01, 24+rng.randrange(2))
                          for i in range(rng.randrange(5))] for _ in range(2)]
            self.assertEqual(len(s.match_events(refs, obs)), oracle(refs, obs))
        ref = [s.event("synthetic_r", 0, 24)]
        for t, f, n in ((.015, 24.5, 1), (math.nextafter(.015, 1), 24.5, 0),
                        (.015, math.nextafter(24.5, 25), 0)):
            self.assertEqual(len(s.match_events(ref, [s.event("synthetic_o", t, f)])), n)
        self.assertRaises(ValueError, s.match_events, ref*51, [])

    def test_measured_counts_partial_annotations_and_missingness(self):
        p = s.synthetic_protocol()
        o = s.synthetic_outcomes(p)
        records = {r["record_id"]: r for r in p["records"]}
        for r in o["results"]:
            refs = records[r["record_id"]]["references"]
            r["events"] = [] if r["arm"] == s.ARMS[0] else copy.deepcopy(refs)+[s.event("synthetic_extra", 8, 60)]
        pairs, (pos, neg) = s.measure(p, o)
        for m, d in ((pos, 48), (neg, 12)):
            self.assertEqual((m["baseline_numerator"], m["candidate_numerator"], m["paired_denominator"]), (0, d, d))
            self.assertEqual(m["delta_ci95_session_bootstrap"], [1, 1])
        self.assertTrue(all(r["candidate_unmatched_positive_unknown_attribution"] == 1 for r in pairs if r["coverage"] == s.COVERAGES[0]))
        self.assertNotIn("precision", pos)
        o["results"][1].update(state="unknown", events=None, reason="synthetic_unobserved")
        pairs, (pos, neg) = s.measure(p, o)
        self.assertEqual((pos["planned_denominator"], pos["paired_denominator"], pos["unknown_pair_denominator"]), (48, 44, 4))
        self.assertIsNone(pairs[0]["candidate_numerator"])
        self.assertEqual(pairs[0]["baseline_observed_numerator"], 0)
        self.assertEqual(s.evaluate(p, o)["outcome"], "stop")

    def test_cluster_uncertainty_and_no_fabrication(self):
        rows = [dict(session_id=name, coverage=s.COVERAGES[0], pair_state="complete",
                     planned_denominator=d, denominator=d, baseline_numerator=b, candidate_numerator=c)
                for name, b, c, d in (("synthetic_a", 0, 1, 1), ("synthetic_b", 3, 0, 3))]
        m = s.aggregate(rows, s.COVERAGES[0])
        self.assertEqual(m["candidate_minus_baseline"], -.5)  # Ratio of sums, not mean of ratios.
        self.assertEqual(m["delta_ci95_session_bootstrap"], [-1, 1])
        self.assertEqual(m, s.aggregate(rows[::-1], s.COVERAGES[0]))
        p = s.synthetic_protocol()
        for scenario in ("all_missing", "single_session"):
            r = s.evaluate(p, s.synthetic_outcomes(p, scenario))
            self.assertEqual(r["outcome"], "stop")
            for m in r["metrics"]:
                self.assertIsNone(m["delta_ci95_session_bootstrap"])
                if scenario == "all_missing":
                    for field in ("baseline_numerator", "candidate_estimate", "candidate_minus_baseline"):
                        self.assertIsNone(m[field])
                    self.assertEqual(m["unknown_pair_records"], 12)

    def test_all_registered_decisions_require_human(self):
        for seed in s.SEEDS:
            p = s.synthetic_protocol(seed)
            for scenario in s.SCENARIOS:
                r = s.evaluate(p, s.synthetic_outcomes(p, scenario))
                self.assertEqual(r["outcome"], "go_seek_human_authorization" if scenario == "gain" else "stop")
                self.assertTrue(r["human_authorization_required"])
                self.assertEqual(r["real_scientific_readiness"], "not_established")
                self.assertTrue(all(r[k] is False for k in s.PROTECTIONS))
