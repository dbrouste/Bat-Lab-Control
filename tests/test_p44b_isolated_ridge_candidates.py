"""Synthetic/source-only checks; reports stay in memory.

Run: python -B -m unittest tests.test_p44b_isolated_ridge_candidates
"""
from __future__ import annotations

import ast
import contextlib
import csv
import io
import itertools
import json
import math
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from scripts import p44b_isolated_ridge_candidates as s


def config(scenario="separated", seed=s.SEEDS[0], noise_sd=s.NOISE_SD[0]):
    return next(c for c in s.configurations() if c["scenario"] == scenario
                and c["seed"] == seed and c["noise_sd"] == noise_sd)


def oracle_cost(history, time, frame, choice, parameters, velocity):
    """Independent scalar reference."""
    total = 0
    for points, selected in zip(history, choice):
        if selected < 0:
            total += s.MISS_COST
            continue
        frequency, db = frame[selected]
        total += s.EMISSION_WEIGHT * min(-db / s.PEAK_RELATIVE_DB, 1)
        if not points or time - points[-1][0] > s.MAX_MEMORY_MS:
            total += s.BIRTH_COST
            continue
        last_time, last_frequency = points[-1]
        dt = time - last_time
        predicted = last_frequency
        if velocity and len(points) > 1 and last_time - points[-2][0] <= s.MAX_MEMORY_MS:
            slope = (last_frequency - points[-2][1]) / (last_time - points[-2][0])
            predicted += slope * dt
        gate = parameters["gate_khz"] * math.sqrt(max(dt / s.FRAME_MS, 1))
        residual = abs(frequency - predicted)
        if residual > gate or abs(frequency - last_frequency) > s.MAX_SPEED_KHZ_MS * dt:
            return math.inf
        total += (residual / gate) ** 2
    return total


def oracle_append(history, time, frame, choice):
    result = [list(points) for points in history]
    for slot, selected in enumerate(choice):
        if selected >= 0:
            result[slot].append((time, frame[selected][0]))
    return result


class SyntheticScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = s.run_suite()
        cls.report = s.build_report(cls.rows)

    def test_grid_and_reproducibility(self):
        self.assertEqual(s.SEEDS, (4401, 4402, 4403))
        self.assertEqual(len(self.rows), 168)
        for c in s.configurations():
            for component in s.component_specs(c):
                f = s.component_frequency(component, [0, s.DURATION_MS])
                self.assertTrue(np.all((f > 0) & (f < s.SR / 2000)))
        self.assertEqual({(c["scenario"], c["noise_sd"], c["seed"]) for c in s.configurations()},
                         set(itertools.product(s.SCENARIOS, s.NOISE_SD, s.SEEDS)))
        for c in s.configurations():
            for field in ("signal_sha256", "stft_sha256", "observations_sha256"):
                self.assertEqual(len({r[field] for r in self.rows if r["case_id"] == c["case_id"]}), 1)
        for seed in s.SEEDS:
            self.assertEqual(len({r["unit_noise_sha256"] for r in self.rows if r["seed"] == seed}), 1)
        self.assertEqual(s.run_suite(), self.rows)

    def test_waveforms_echoes_and_noise(self):
        c = config("harmonic_echo_crossing")
        scene = s.synthesize(c)
        t = scene["times_ms"]
        self.assertEqual(len(scene["components"]), 8)
        for spec, wave in zip(scene["components"], scene["component_waves"]):
            self.assertGreater(float(np.linalg.norm(wave)), 1)
            if spec["delay_ms"]:
                direct_index = next(i for i, other in enumerate(scene["components"])
                    if other["source"] == spec["source"] and other["order"] == spec["order"]
                    and other["delay_ms"] == 0)
                delay = round(spec["delay_ms"] * s.SR / 1000)
                np.testing.assert_allclose(wave[delay:],
                    scene["component_waves"][direct_index][:-delay] * 0.6,
                    atol=2e-12, rtol=0)
        np.testing.assert_array_equal(scene["signal"],
            np.sum(scene["component_waves"], axis=0) + c["noise_sd"] * scene["unit_noise"])
        gap = s.synthesize(config("gap_crossing"))
        b = gap["component_waves"][1]
        self.assertTrue(np.all(b[(t >= 42) & (t <= 54)] == 0))
        self.assertGreater(float(np.linalg.norm(b[t < 40])), 1)
        for bad in (dict(c, seed=0), dict(c, scenario="real"), dict(c, noise_sd=0.123)):
            with self.assertRaises(ValueError):
                s.synthesize(bad)

    def test_stft_peak_measurement_and_zero_signal(self):
        t = np.arange(round(s.SR * s.DURATION_MS / 1000)) / s.SR
        signal = np.sin(2 * np.pi * 24000 * t)
        times, f, magnitude = s.spectrogram(signal)
        observed = s.extract_candidates(f, magnitude)
        self.assertEqual(len(times), 37)
        np.testing.assert_array_equal(np.diff(times), np.full(36, 2.0))
        self.assertTrue(all(len(frame) == 1 and abs(frame[0][0] - 24) < 1e-6
                            for frame in observed))
        _, _, zero = s.spectrogram(np.zeros_like(signal))
        empty = s.extract_candidates(f, zero)
        self.assertTrue(all(not frame for frame in empty))
        for method in s.METHODS:
            linked = s.link_ridges(times, empty, method, s.PARAMETERS[0])
            measured = s.evaluate(times, empty, linked, s.component_specs(config()))
            self.assertEqual(measured["coverage"], 0)
            self.assertEqual(measured["missing_fraction"], 1)
            self.assertEqual(measured["assignment_fraction"], 0)
        for bad in (np.zeros(3), np.zeros((len(signal), 1)), signal * np.nan):
            with self.assertRaises(ValueError):
                s.spectrogram(bad)
        with self.assertRaises(ValueError):
            s.extract_candidates(f, -magnitude)

    def test_peak_cap_spacing_and_relative_threshold(self):
        f = np.arange(0, 64.25, 0.25)
        m = np.ones((1, len(f)))
        for i, frequency in enumerate(range(10, 40, 3)):
            m[0, int(frequency / 0.25)] = 100 - i
        peaks = s.extract_candidates(f, m)[0]
        self.assertEqual(len(peaks), s.MAX_CANDIDATES)
        self.assertTrue(all(b[0] - a[0] >= s.MIN_PEAK_DISTANCE_KHZ
                            for a, b in zip(peaks, peaks[1:])))

    def test_linkers_cannot_access_truth_or_files(self):
        scene = s.synthesize(config("crossing"))
        with contextlib.ExitStack() as stack:
            for name in ("synthesize", "source_specs", "component_specs", "component_frequency",
                         "full_support", "overlaps_window", "evaluate"):
                stack.enter_context(patch.object(s, name, side_effect=AssertionError("truth leak")))
            stack.enter_context(patch.object(Path, "open", side_effect=AssertionError("file")))
            times, f, magnitude = s.spectrogram(scene["signal"])
            observed = s.extract_candidates(f, magnitude)
            for method, parameters in itertools.product(s.METHODS, s.PARAMETERS):
                linked = s.link_ridges(times, observed, method, parameters)
                for frame, choices in zip(observed, linked["indices"]):
                    positive = [i for i in choices if i >= 0]
                    self.assertEqual(len(positive), len(set(positive)))
                self.assertTrue(np.all(linked["indices"][linked["ambiguous"]] == -1))
        tree = ast.parse(Path(s.__file__).read_text(encoding="utf-8"))
        imports = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imports.update(node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom))
        self.assertLessEqual(set(imports),
                             {"__future__", "argparse", "csv", "hashlib", "itertools", "json", "pathlib", "numpy"})

    def test_causal_exhaustive_reference(self):
        times = [12.0, 14.0]
        observed = [[(18.0, 0.0), (32.0, -2.0)],
                    [(18.2, -1.0), (31.7, 0.0), (42.0, -10.0)]]
        histories = [[(12.0, 18.0)], [(12.0, 32.0)]]
        choices = list(itertools.product(range(-1, 3), repeat=2))
        choices = [x for x in choices if x[0] < 0 or x[1] < 0 or x[0] != x[1]]
        for parameters in s.PARAMETERS:
            costs = [oracle_cost(histories, times[1], observed[1], c, parameters, False)
                     for c in choices]
            near = np.asarray([choice for choice, cost in zip(choices, costs)
                if cost <= min(costs) + parameters["ambiguity_margin"] + 1e-12])
            expected = np.asarray([near[0, slot] if np.all(near[:, slot] == near[0, slot])
                                   else -1 for slot in range(2)])
            actual = s.link_ridges(times, observed, s.METHODS[0], parameters)
            np.testing.assert_array_equal(actual["indices"][1], expected)

    def test_beam_exhaustive_reference(self):
        times = [12.0, 14.0, 16.0, 18.0]
        observed = [[(18.0, 0.0), (21.0, -1.0)], [(18.6, 0.0), (20.5, -1.0)],
                    [(19.2, 0.0), (20.0, -1.0)], [(19.5, -1.0), (19.8, 0.0)]]
        paths = [(0.0, [[(12.0, 18.0)], [(12.0, 21.0)]], [(0, 1)])]
        p = s.PARAMETERS[0]
        options = [x for x in itertools.product(range(-1, 2), repeat=2)
                   if x[0] < 0 or x[1] < 0 or x[0] != x[1]]
        for time, frame in zip(times[1:], observed[1:]):
            extended = []
            for cost, history, path in paths:
                for choice in options:
                    new_cost = cost + oracle_cost(history, time, frame, choice, p, True)
                    if math.isfinite(new_cost):
                        extended.append((new_cost, oracle_append(history, time, frame, choice),
                                         path + [choice]))
            paths = extended
        best = min(cost for cost, _, _ in paths)
        near = np.asarray([path for cost, _, path in paths
                           if cost <= best + p["ambiguity_margin"] + 1e-12])
        agreed = np.all(near == near[0], axis=0)
        expected = np.where(agreed, near[0], -1)
        with patch.object(s, "BEAM_WIDTH", 512):
            linked = s.link_ridges(times, observed, s.METHODS[1], p)
        self.assertEqual(linked["pruning_steps"], 0)
        self.assertEqual(linked["near_best_paths"], len(near))
        np.testing.assert_array_equal(linked["indices"], expected)
        np.testing.assert_array_equal(linked["ambiguous"], ~agreed)

    def test_exact_ties_abstain_and_memory_expires(self):
        for method in s.METHODS:
            linked = s.link_ridges([12, 14], [[(18, 0), (20, 0)], [(19, 0)]],
                                   method, s.PARAMETERS[1])
            np.testing.assert_array_equal(linked["indices"][1], [-1, -1])
            self.assertTrue(linked["ambiguous"][1].all())
            linked = s.link_ridges([12, 14, 30],
                [[(18, 0), (30, 0)], [], [(40, 0), (50, 0)]], method, s.PARAMETERS[0])
            self.assertTrue(linked["ambiguous"][2].all())
        for times, observed in (([], []), ([2, 1], [[], []]), ([1], [[(2, 1)]])):
            with self.assertRaises(ValueError):
                s.link_ridges(times, observed, s.METHODS[0], s.PARAMETERS[0])
        with self.assertRaises(ValueError):
            s.link_ridges([1], [[]], "detector", s.PARAMETERS[0])

    def test_switch_denominators(self):
        components = s.component_specs(config())
        for c, frequency in zip(components, (10.0, 20.0)):
            c.update(f0_khz=frequency, slope_khz_ms=0)
        observed = [[(10, 0), (20, 0)]] * 4
        linked = dict(indices=np.asarray([[0, 1], [1, 0], [-1, -1], [0, 1]]),
            ambiguous=np.asarray([[False, False], [False, False], [True, True], [False, False]]),
            pruning_steps=0, retained_paths=1, near_best_paths=None)
        measured = s.evaluate([12, 14, 16, 18], observed, linked, components)
        self.assertEqual(measured["coverage"], 0.75)
        self.assertEqual(measured["adjacent_identity_switches"], 2)
        self.assertEqual(measured["bridged_identity_switches"], 4)
        self.assertEqual(measured["adjacent_identity_comparisons"], 2)

    def test_no_credit_for_unattributed_peaks(self):
        components = s.component_specs(config("unresolved_overlap"))
        observed = [[(24, 0)]]
        linked = dict(indices=np.asarray([[0, -1]]), ambiguous=np.zeros((1, 2), dtype=bool),
                      pruning_steps=0, retained_paths=1, near_best_paths=None)
        m = s.evaluate([48], observed, linked, components)
        self.assertEqual(m["coverage"], 0)
        self.assertIsNone(m["resolvable_coverage"])
        components = s.component_specs(config("harmonics"))
        harmonic = next(c for c in components if c["source"] == "A" and c["order"] == 2)
        frequency = float(s.component_frequency(harmonic, 12))
        m = s.evaluate([12], [[(frequency, 0)]], linked, components)
        self.assertEqual(m["nuisance_fraction"], 0.5)
        components = s.component_specs(config())
        f = float(s.component_frequency(components[0], 12))
        linked["indices"] = np.asarray([[0, 1]])
        m = s.evaluate([12], [[(f, 0), (f + 0.01, -1)]], linked, components)
        self.assertEqual(m["recovered_source_frames"], 1)
        self.assertEqual(m["duplicate_frames"], 1)

    def test_controls_and_crossing_tradeoffs(self):
        clean = [r for r in self.rows if r["scenario"] == "separated"]
        self.assertTrue(all(r["coverage"] > 0.95 and r["bridged_identity_switches"] == 0 for r in clean))
        unresolved = [r for r in self.rows if r["scenario"] == "unresolved_overlap"]
        self.assertTrue(all(r["coverage"] == 0 and r["resolvable_coverage"] is None for r in unresolved))
        crossing = [r for r in self.rows if r["scenario"] == "crossing" and r["parameter_id"] == "tight"]
        local = sum(r["bridged_identity_switches"] for r in crossing if r["method"] == s.METHODS[0])
        offline = sum(r["bridged_identity_switches"] for r in crossing if r["method"] == s.METHODS[1])
        self.assertGreater(local, 0)
        self.assertLess(offline, local)
        self.assertTrue(any(r["pruning_steps"] > 0 for r in self.rows))
        self.assertTrue(any(r["ambiguity_abstention_fraction"] > 0.1 for r in self.rows))
        for r in self.rows:
            self.assertAlmostEqual(r["assignment_fraction"] + r["missing_fraction"]
                                   + r["ambiguity_abstention_fraction"], 1)
            self.assertLessEqual(r["recovered_source_frames"], r["target_source_frames"])

    def test_uncertainty_and_paired_deltas(self):
        self.assertEqual(len(self.report["by_scenario"]), 28)
        self.assertEqual(len(self.report["paired_method_differences"]), 14)
        group = next(g for g in self.report["by_scenario"] if g["scenario"] == "gap_crossing"
            and g["parameter_id"] == "wide" and g["method"] == s.METHODS[1])
        stat = group["metrics"]["coverage"]
        values = [r["coverage"] for r in self.rows if all(r[k] == group[k]
                  for k in ("scenario", "parameter_id", "method"))]
        self.assertEqual(stat["all_cases"]["n"], 6)
        self.assertAlmostEqual(stat["all_cases"]["mean"], sum(values) / 6)
        self.assertAlmostEqual(stat["all_cases"]["population_sd"], float(np.std(values)))
        self.assertEqual(stat["seed_cluster_means"]["n"], 3)
        self.assertEqual(s.descriptive([None, None])["n"], 0)
        paired = next(p for p in self.report["paired_method_differences"]
                      if p["scenario"] == "crossing" and p["parameter_id"] == "tight")
        values = {method: [r["bridged_identity_switches"] for r in self.rows
            if r["scenario"] == "crossing" and r["parameter_id"] == "tight" and r["method"] == method]
            for method in s.METHODS}
        self.assertAlmostEqual(paired["metrics"]["bridged_identity_switches"]["all_cases"]["mean"],
                               float(np.mean(np.subtract(values[s.METHODS[1]], values[s.METHODS[0]]))))

    def test_cli_in_memory(self):
        class KeepOpen(io.StringIO):
            def close(self):
                pass

        files = {}

        def capture(path, mode, **kwargs):
            self.assertEqual(mode, "x")
            self.assertIn(path.name, ("summary.json", "summary.csv"))
            self.assertNotIn(path.name, files)
            files[path.name] = KeepOpen(newline="")
            return files[path.name]

        with patch.object(s, "run_suite", return_value=self.rows), \
                patch.object(Path, "mkdir") as mkdir, patch.object(Path, "open", capture), \
                contextlib.redirect_stdout(io.StringIO()) as stdout:
            with patch.object(s, "build_report", return_value=self.report):
                self.assertEqual(s.main(["--output", "p44b_virtual_output"]), 0)
        mkdir.assert_called_once_with(parents=False, exist_ok=False)
        report = json.loads(files["summary.json"].getvalue())
        rows = list(csv.DictReader(io.StringIO(files["summary.csv"].getvalue())))
        self.assertEqual(len(rows), 168)
        self.assertEqual(report["row_count"], 168)
        self.assertEqual(report["status"], s.STATUS)
        self.assertEqual(report["protocol_sha256"], s.digest(report["protocol"]))
        for field in ("p3_opened", "v4_modified", "scientific_merge_authorized"):
            self.assertIs(report[field], False)
            self.assertTrue(all(row[field] == "False" for row in rows))
        self.assertIn("not a probability", " ".join(report["limitations"]))
        for source, serialized in zip(self.rows, rows):
            self.assertAlmostEqual(source["coverage"], float(serialized["coverage"]))
        with patch.object(Path, "mkdir", side_effect=FileExistsError), \
                patch.object(Path, "open", side_effect=AssertionError("overwrite")):
            with self.assertRaises(FileExistsError):
                s.write_report("p44b_virtual_output", self.report)
        for argv in ([], ["--project", "forbidden", "--output", "unused"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                s.main(argv)

    def test_two_source_files_fit_byte_limit(self):
        self.assertLessEqual(Path(s.__file__).stat().st_size + Path(__file__).stat().st_size, 45000)


if __name__ == "__main__":
    unittest.main()
