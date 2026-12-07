from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.simulate_score import FIXTURE_TYPE, simulate_score


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'simulate_score.py'
EXAMPLE = ROOT / 'scripts' / 'score_fixture.example.json'


def choice(question_id, points, correct='A'):
    return {'id': question_id, 'type': 'single_choice', 'points': points, 'verified': True,
            'correct': correct, 'options': ['A', 'B', 'C']}


def fixture(questions, earned=0, maximum=0):
    return {'fixture_type': FIXTURE_TYPE, 'fixed_score': {'earned_points': earned, 'max_points': maximum},
            'questions': questions}


class OfflineScoreSimulationTests(unittest.TestCase):
    def test_exact_target_uses_weighted_subset_and_only_actual_distractors(self):
        data = fixture([choice('first', 5, 'A'), choice('second', 2, 'B'), choice('third', 3, 'C')], 90, 90)
        original = deepcopy(data)
        result = simulate_score(data, '93')

        self.assertEqual(result['achieved_percent'], 93)
        self.assertTrue(result['exact_target_reachable'])
        self.assertEqual(result['simulated_changes'], [
            {'id': 'first', 'correct': 'A', 'simulated_choice': 'B', 'deducted_points': 5},
            {'id': 'second', 'correct': 'B', 'simulated_choice': 'A', 'deducted_points': 2},
        ])
        self.assertEqual(data, original)

    def test_unreachable_target_reports_neighbors_and_prefer_less_deduction_on_tie(self):
        data = fixture([choice('six', 6), choice('four', 4)], 90, 90)
        result = simulate_score(data, '95')

        self.assertFalse(result['exact_target_reachable'])
        self.assertEqual(result['nearest_at_or_above_percent'], 96)
        self.assertEqual(result['nearest_at_or_below_percent'], 94)
        self.assertEqual(result['achieved_percent'], 96)
        self.assertEqual(result['simulated_changes'][0]['id'], 'four')

    def test_fractional_points_and_targets_are_compared_exactly(self):
        data = fixture([choice('decimal', Decimal('0.07'))], Decimal('0.73'), Decimal('0.73'))
        result = simulate_score(data, '91.25')

        self.assertTrue(result['exact_target_reachable'])
        self.assertEqual(result['achieved_points'], 0.73)
        self.assertEqual(result['achieved_percent'], 91.25)

    def test_fixed_scores_are_unchanged_and_can_bound_the_target(self):
        data = fixture([choice('one', 3)], 3, 7)
        below = simulate_score(data, 0)
        above = simulate_score(data, 100)

        self.assertEqual(below['achievable_percent_range'], [30, 60])
        self.assertIsNone(below['nearest_at_or_below_percent'])
        self.assertEqual(below['achieved_percent'], 30)
        self.assertIsNone(above['nearest_at_or_above_percent'])
        self.assertEqual(above['achieved_percent'], 60)
        self.assertFalse(above['simulated_changes'])

    def test_rejects_blanks_and_unverified_or_malformed_choice_fixtures(self):
        for fields in ({'type': 'fill_blank'}, {'verified': False}, {'verified': 1}, {'points': 0},
                       {'options': ['A']}, {'options': ['A', ' a ']}, {'correct': 'D'}, {'correct': ['A', 'B']}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                simulate_score(fixture([{**choice('one', 1), **fields}]), 90)
        for data in ({'target_accuracy': 90}, fixture([choice('same', 1), choice('same', 1)]),
                     fixture([], -1, 1), fixture([], 2, 1), fixture([], 0, 0)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                simulate_score(data, 90)

    def test_invalid_target_rejected(self):
        for target in ('NaN', 'Infinity', -1, 101, True, '90.00001', ''):
            with self.subTest(target=target), self.assertRaises(ValueError):
                simulate_score(fixture([choice('one', 1)]), target)

    def test_cli_runs_standalone_without_writing_fixture(self):
        before = EXAMPLE.read_bytes()
        with tempfile.TemporaryDirectory() as temp_cwd:
            process = subprocess.run([sys.executable, '-I', str(SCRIPT), str(EXAMPLE), '--target', '90'],
                                     cwd=temp_cwd, capture_output=True, text=True, check=True)
        result = json.loads(process.stdout)
        self.assertEqual(result['achieved_percent'], 90)
        self.assertTrue(result['exact_target_reachable'])
        self.assertEqual(result['simulated_changes'][0]['id'], 'example-3')
        self.assertEqual(EXAMPLE.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
