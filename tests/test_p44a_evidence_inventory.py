"""Source-only tests. No historical tests, projects, audio or labels are loaded."""
import ast
import contextlib
import copy
import csv
import io
import itertools
import json
from pathlib import Path
import runpy
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from scripts import p44a_evidence_inventory as s


class InventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables = s.analyze()
        cls.inventory, cls.trees, cls.raw = s.collect_sources()
        cls.kernels = s.numerical_kernels(cls.trees)

    def test_exact_required_modules_references_and_limits(self):
        self.assertEqual(len(self.inventory), 7)
        self.assertEqual({m['module'] for m in self.inventory}, {'scripts.'+x for x in s.STEMS})
        self.assertEqual(len(self.raw), 14)
        for module in self.inventory:
            self.assertFalse(module['tests_executed'])
            self.assertTrue(module['source_limitations'])
            self.assertEqual(module['source_sha256'], s.digest(self.raw[module['source']]))
            refs = list(module['function_references'].values()) + list(module['test_references'].values())
            for ref in refs:
                path, line = ref.rsplit(':', 1)
                self.assertIn(path, s.SOURCE_PATHS)
                self.assertGreater(int(line), 0)

    def test_every_missing_source_and_anchor_fails_closed(self):
        for missing in s.SOURCE_PATHS:
            def read(path):
                if path == missing:
                    raise FileNotFoundError(path)
                return self.raw[path]
            with self.subTest(missing=missing), patch.object(s, '_read_source', side_effect=read):
                self.assertRaises(ValueError, s.analyze)
        path = 'tests/test_'+s.STEMS[0]+'.py'
        broken = dict(self.raw, **{path: b'def unrelated(): pass\n'})
        with patch.object(s, '_read_source', side_effect=broken.__getitem__):
            self.assertRaisesRegex(ValueError, 'anchor absent', s.analyze)
        broken[path] = b'invalid python !'
        with patch.object(s, '_read_source', side_effect=broken.__getitem__):
            self.assertRaisesRegex(ValueError, 'unavailable/invalid', s.analyze)

    def test_comparison_matrix_and_independent_pairwise_counts(self):
        matrix = self.summary['comparison_matrix']
        self.assertEqual(len(matrix), 7*len(s.AXES))
        for row in matrix:
            if row['state'] == 'source_test_indexed':
                self.assertIn(':', row['source_reference'])
                self.assertIn(':', row['test_reference'])
            else:
                self.assertEqual(row['state'], 'not_indexed_unknown')
        pairs = self.summary['pairwise_comparison']
        self.assertEqual(len(pairs), 21)
        for pair in pairs:
            sets = [{r['axis'] for r in matrix if r['module'] == name
                and r['state'] == 'source_test_indexed'} for name in (pair['left'], pair['right'])]
            a, b = sets
            self.assertEqual(pair['shared_axes'], sorted(a & b))
            self.assertEqual(pair['union_count'], len(a | b))
            self.assertEqual(pair['indexed_axis_jaccard'], len(a & b)/len(a | b))

    def test_repeatability_csv_hashes_and_explicit_uncertainty(self):
        again, tables = s.analyze()
        self.assertEqual((again, tables), (self.summary, self.tables))
        for name, table in tables.items():
            self.assertEqual(s.digest(table.encode()), again['csv_files'][name]['sha256'])
            rows = list(csv.DictReader(io.StringIO(table)))
            self.assertEqual(len(rows), 84 if name == 'comparison_matrix.csv' else 46)
        self.assertEqual(again['status'], 'p44a_evidence_inventory_descriptive_only')
        for key in ('p3_opened', 'v4_modified', 'scientific_merge_authorized', 'real_wav_opened',
                    'human_labels_opened', 'external_project_opened', 'detector_performance_claimed'):
            self.assertIs(again[key], False)
        self.assertIsNone(again['uncertainty']['confidence_interval'])
        self.assertFalse(again['uncertainty']['independent_trials'])

    def test_waveform_stft_and_tone_effect_are_measured(self):
        core = self.kernels['l']
        case = next(s.synthetic_cases(self.kernels))
        y = core.synthesize(case)
        times, frequencies, magnitude = core.spectrogram(y)
        start = round(times[0]*core.SR/1000-(core.FFT_SIZE-1)/2)
        full = abs(np.fft.rfft(y[start:start+core.FFT_SIZE]*np.hanning(core.FFT_SIZE)))
        bins = np.fft.rfftfreq(core.FFT_SIZE, 1/core.SR)/1000
        np.testing.assert_array_equal(magnitude[0], full[(bins >= 20) & (bins <= 150)])
        for group in self.summary['seed_sensitivity']:
            self.assertEqual(group['seeds'], list(s.SEEDS))
            self.assertEqual(group['available'], 3)
            if group['tone_gain'] == 0:
                self.assertLess(group['max_distance_khz'], .05)
            else:
                self.assertGreater(group['min_distance_khz'], 3)

    def test_twins_echoes_crossings_and_unknowns(self):
        rows = self.summary['synthetic_measurements']
        for row in rows:
            m, name = row['measurement'], row['case_id']
            if name.startswith('twin_independent'):
                self.assertTrue(m['identical_to_family_twin'])
                self.assertFalse(m['common_fundamental_stipulated'])
            if name.startswith('zero_delay'):
                self.assertLessEqual(m['relative_l2_residual'], 1e-14)
            if name.startswith('window_') and 'amplitude_0.0' in name:
                self.assertEqual(m['unknown_frames'], m['frames'])
                self.assertIsNone(m['median_contrast_db'])
            if name == 'all_unknown':
                self.assertEqual(m['unknown'], 3)
                self.assertIsNone(m['joint_supported_fraction'])
            if name == 'crossing_fast':
                self.assertEqual(m['unknown_track_frames'], 2)
                self.assertEqual(m['gap_endpoint_switches'], 2 if row['method'] == 'displacement' else 0)
            if name == 'equal_centre_opposite_tangents':
                self.assertAlmostEqual(m['angle_error_deg'], 2*np.degrees(np.arctan(.8)))
        protocols = [r['measurement'] for r in rows if r['origin'] == 'fictional_protocol_object']
        self.assertEqual(sum(r['accepted'] for r in protocols), 1)
        self.assertEqual(len(protocols), 11)
        self.assertTrue(all(r['matches_predeclared_expectation'] for r in protocols))

    def test_objective_ties_against_exhaustive_independent_calculation(self):
        for kind in ('parallel_local_ratio', 'harmonic_score_tie'):
            _, observed = self.kernels['m'].matched_candidate_observations(kind)
            scores = []
            for indices in itertools.product((0, 1), repeat=len(observed)):
                selected = [frame[index] for frame, index in zip(observed, indices)]
                scores.append(sum(p[1]-max(v for _, v in frame) for p, frame in zip(selected, observed))
                    - 2*sum((b[0]-a[0])**2 for a, b in zip(selected, selected[1:])))
            low, high = [[op(f for f, _ in frame) for frame in observed] for op in (min, max)]
            for path in (low, high):
                self.assertAlmostEqual(self.kernels['m'].path_objective(observed, path)[0], max(scores))

    def test_no_legacy_imports_or_unselected_execution(self):
        trees = copy.deepcopy(self.trees)
        path = 'scripts/'+s.STEMS[1]+'.py'
        trees[path].body.extend(ast.parse("raise AssertionError('entry point executed')").body)
        s.numerical_kernels(trees)
        node = next(n for n in trees[path].body if isinstance(n, ast.FunctionDef) and n.name == 'synthesize')
        node.body.extend(ast.parse("open('forbidden')").body)
        self.assertRaisesRegex(ValueError, 'non-numerical name', s.numerical_kernels, trees)
        self.assertFalse(any('scripts.'+stem in sys.modules for stem in s.STEMS))

    def test_cli_module_only_reads_allowlist_and_writes_explicit_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.check_cli(Path(temporary)/'nested report')

    def check_cli(self, output, argument=None):
        real_open = io.open
        def guarded_open(path, mode='r', *args, **kwargs):
            path = Path(path)
            if mode == 'x':
                self.assertEqual(path.parent, output)
            else:
                self.assertIn(path, {s.SOURCE_ROOT/p for p in s.SOURCE_PATHS})
                self.assertIn(mode, ('r', 'rb'))
            return real_open(path, mode, *args, **kwargs)
        before = set(sys.modules)
        with patch('io.open', side_effect=guarded_open), \
                patch('builtins.open', side_effect=AssertionError('unexpected open')), \
                patch('os.scandir', side_effect=AssertionError('discovery')), \
                patch('os.listdir', side_effect=AssertionError('discovery')), \
                patch.object(sys, 'argv', ['p44a', '--output', str(argument or output)]), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            runpy.run_module(s.__name__, run_name='__main__')
        written = {p.name: p.read_text() for p in output.iterdir()}
        self.assertEqual(set(written), {'summary.json', *self.tables})
        self.assertEqual(json.loads(written['summary.json']), json.loads(s.canonical(self.summary)))
        for name, table in self.tables.items():
            self.assertEqual(written[name], table)
        self.assertFalse(any('scripts.'+stem in set(sys.modules)-before for stem in s.STEMS))
        with patch.object(s, 'analyze') as analyze:
            self.assertRaises(FileExistsError, s.main, ['--output', str(output)])
            analyze.assert_not_called()
        with contextlib.redirect_stderr(io.StringIO()), patch.object(s, 'analyze') as analyze:
            self.assertRaises(SystemExit, s.main, ['--project', 'forbidden', '--output', str(output)])
            analyze.assert_not_called()

    def test_output_paths_and_redirects(self):
        output = s.SOURCE_ROOT/'p44a-test-report'
        self.assertEqual(s._output_path(output), output)
        for path in (s.SOURCE_ROOT, s.SOURCE_ROOT/'scripts/report', s.SOURCE_ROOT/'../outside',
                     s.SOURCE_ROOT/'tests/report', s.SOURCE_ROOT/'P3/report',
                     s.SOURCE_ROOT/'v4/report', s.SOURCE_ROOT/'.git/report'):
            self.assertRaises(ValueError, s._output_path, path)
        output = s.SOURCE_ROOT/'new-parent'/'report'
        for mode, attributes in ((stat.S_IFLNK, 0), (stat.S_IFDIR, 0x400)):
            visited = []
            def lstat(path):
                visited.append(path)
                redirected = path == output.parent
                return SimpleNamespace(st_mode=mode if redirected else stat.S_IFDIR,
                    st_file_attributes=attributes if redirected else 0)
            with patch.object(Path, 'lstat', lstat), self.assertRaisesRegex(ValueError, 'redirected'):
                s._output_path(output)
            self.assertNotIn(output, visited)

    def test_external_nested_output_roundtrip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)/'nested reports'
            parent.mkdir()
            for argument in (parent/'absolute', Path('relative')):
                with patch('os.getcwd', return_value=str(parent)):
                    self.check_cli(parent/argument, argument)

    def test_two_file_size_limit(self):
        paths = [s.SOURCE_ROOT/'scripts/p44a_evidence_inventory.py', Path(__file__)]
        self.assertLessEqual(sum(p.stat().st_size for p in paths), 45000)


if __name__ == '__main__':
    unittest.main()
