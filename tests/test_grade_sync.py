import logging
import unittest
from unittest.mock import Mock

from unipus_helper.task_grading import READ_GRADING_JS
from unipus_helper.workbench_controller import WorkbenchController


COURSE = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/123'
PLAYER = 'https://ucontent.unipus.cn/courseware/demo'


def task(name, unit='u1', section='Section', course=COURSE, **fields):
    return {'id': name, 'l1_title': name, 'display': name, '_unit_id': unit, 'section': section,
            '_directory_url': course, 'status': 'done', **fields}


def unit_rows(*rows):
    return {'unit_id': 'u1', 'tree': [{'nodeId': 'u1', 'role': 'unit', 'children': [
        {'role': 'section', 'name': 'Section', 'children': [
            {'role': 'task', 'name': name, 'scoreTaskFlag': scored, 'score': score}
            for name, scored, score in rows
        ]},
    ]}]}


class GradeSyncTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mock()
        self.driver.current_url = COURSE
        self.solver = Mock()
        self.solver._should_stop.return_value = False
        self.controller = WorkbenchController(driver=self.driver, solver=self.solver)

    def test_missing_score_reasons_are_available_in_snapshot_and_debug_logs(self):
        self.controller.logger = Mock()
        names = ['Empty', 'Bad format', 'Reading', 'No match', 'Duplicate', 'Group', 'Timed out']
        self.controller._tasks = [task(name, unit='u2' if name == 'Timed out' else 'u1') for name in names]
        unit = unit_rows(('Empty', True, None), ('Bad format', True, '7/10'), ('Reading', False, None),
                         ('Duplicate', True, None), ('Duplicate', True, 70))
        unit['tree'][0]['children'][0]['children'].append({
            'role': 'node', 'name': 'Group', 'children': [
                {'name': 'Part 1', 'scoreTaskFlag': True, 'score': 80},
                {'name': 'Part 2', 'scoreTaskFlag': True, 'score': None},
            ],
        })
        self.driver.execute_async_script.return_value = {
            'units': [unit], 'errors': [{'unit_id': 'u2', 'error': 'RECORD_TIMEOUT'}],
        }

        self.controller._refresh_task_grades(selected_tasks=[self.controller._tasks[5]])

        expected = ['SCORE_MISSING', 'SCORE_FORMAT', 'NOT_SCORED', 'RECORD_NOT_FOUND',
                    'RECORD_AMBIGUOUS', 'CHILD_SCORES_MISSING', 'RECORD_TIMEOUT']
        snapshot = self.controller.snapshot()
        self.assertEqual([item['score_reason'] for item in self.controller._tasks], expected)
        self.assertTrue(all(item['scoreReason'] for item in snapshot['tasks']))
        diagnostics = [item['message'] for item in snapshot['logs'] if '[' in item['message']]
        self.assertEqual(len(diagnostics), 1)
        self.assertIn('[CHILD_SCORES_MISSING]', diagnostics[0])
        self.assertIn('Group', diagnostics[0])
        self.assertTrue(any('确认分数 0 项，不计分 1 项，缺少数字成绩 5 项，暂未读取成功 1 项' in item['message']
                            for item in snapshot['logs']))
        calls = self.controller.logger.log.call_args_list
        self.assertEqual(len(calls), len(names))
        for name, code, call in zip(names, expected, calls):
            self.assertEqual(call.args[0], logging.DEBUG)
            self.assertIn(f'[{code}]', call.args[2])
            self.assertIn(name, call.args[2])
            self.assertTrue(call.kwargs['extra']['score_diagnostic'])

    def test_rescan_records_auth_failure_and_recovery_to_zero_clears_reason(self):
        self.controller.logger = Mock()
        self.controller.scan_tasks = Mock(side_effect=[[task('Quiz')], [task('Quiz')]])
        self.driver.execute_async_script.side_effect = [
            {'units': [], 'error': 'RECORD_AUTH'},
            {'units': [unit_rows(('Quiz', True, 0))]},
        ]

        def scan(**kwargs):
            tasks = self.controller.scan_tasks_stub(**kwargs)
            self.controller._enrich_task_grading(tasks)
            return tasks

        self.controller.scan_tasks_stub = self.controller.scan_tasks
        self.controller.scan_tasks = scan
        self.controller._run_operation('scan')
        failed = self.controller.snapshot()['tasks'][0]
        self.assertIn('登录', failed['scoreReason'])
        self.assertTrue(any('[RECORD_AUTH]' in call.args[2] for call in self.controller.logger.log.call_args_list))
        self.assertFalse(any('[RECORD_AUTH]' in item['message'] for item in self.controller.snapshot()['logs']))

        self.controller._run_operation('scan')
        updated = self.controller.snapshot()['tasks'][0]
        self.assertEqual(updated['score'], 0)
        self.assertIsNone(updated['scoreReason'])

    def test_grade_sync_preserves_status_selection_and_unavailable_scores(self):
        done = task('Zero', score=90, score_source='player', _question_progress=([{'status': 'done'}], ''))
        pending = task('Pending', score=85, score_source='player')
        no_score = task('Read', is_scored=False)
        unavailable = task('Other', unit='u2')
        wrong_section = task('Zero', section='Elsewhere', score=72)
        self.controller._tasks = [done, pending, no_score, unavailable, wrong_section]
        self.controller._selected = {'Pending'}
        self.driver.execute_async_script.return_value = {
            'units': [unit_rows(('Zero', True, 0), ('Pending', True, None), ('Read', False, None))], 'failed': 1,
        }

        self.controller._refresh_task_grades(selected_tasks=[pending])

        self.driver.execute_async_script.assert_called_once_with(READ_GRADING_JS, '123', ['u1', 'u2'])
        self.assertEqual((done['score'], done['score_source']), (0, 'records'))
        self.assertEqual((pending['score'], pending['score_source']), (85, 'player'))
        self.assertIsNone(pending['score_state'])
        self.assertIsNone(no_score.get('score'))
        self.assertFalse(no_score['is_scored'])
        self.assertEqual(unavailable['score_state'], 'unavailable')
        self.assertEqual(wrong_section['score'], 72)
        shown = self.controller.snapshot()['tasks']
        self.assertEqual(shown[0]['questionDetails'], [{'status': 'done'}])
        self.assertEqual(shown[0]['scoreSource'], 'records')
        self.assertTrue(shown[1]['selected'])
        self.assertEqual(shown[3]['scoreState'], 'unavailable')
        logs = self.controller.snapshot()['logs']
        self.assertTrue(any('[SCORE_MISSING]' in row['message'] and '已保留此前的 85 分' in row['message']
                            for row in logs))

    def test_background_grade_lookup_restores_the_original_window(self):
        self.controller._tasks = [task('Quiz')]
        self.driver.current_url = PLAYER
        self.driver.current_window_handle = 'original'
        self.driver.switch_to.new_window.side_effect = lambda _: setattr(
            self.driver, 'current_window_handle', 'temporary')
        self.driver.get.side_effect = lambda url: setattr(self.driver, 'current_url', url)
        self.driver.execute_async_script.return_value = {'units': [unit_rows(('Quiz', True, 91.5))]}

        self.controller._refresh_task_grades()

        self.driver.get.assert_called_once_with(COURSE)
        self.driver.close.assert_called_once_with()
        self.driver.switch_to.window.assert_called_once_with('original')
        self.assertEqual(self.controller._tasks[0]['score'], 91.5)

    def test_read_failure_preserves_scores_and_marks_unavailable(self):
        current = task('Quiz', score=70, score_source='player')
        self.controller._tasks = [current]
        self.driver.execute_async_script.side_effect = RuntimeError('records unavailable')

        self.controller._refresh_task_grades()

        self.assertEqual((current['score'], current['score_source'], current['score_state']),
                         (70, 'player', 'unavailable'))
        self.assertIn('保留已有成绩', self.controller.snapshot()['logs'][-1]['message'])

    def test_failed_batch_or_manual_stop_does_not_refresh_records(self):
        current = task('Quiz')
        self.controller._tasks = [current]
        self.controller._selected = {'Quiz'}
        self.solver.process_selected_tabs.return_value = False
        self.controller._run_operation('run')
        self.assertEqual(self.controller.snapshot()['status'], '需要检查')
        self.driver.execute_async_script.assert_not_called()

        self.solver.process_selected_tabs.return_value = True
        self.controller._stop_requested.set()
        self.controller._run_operation('run')
        self.assertEqual(self.controller.snapshot()['status'], '已停止')
        self.driver.execute_async_script.assert_not_called()

    def test_successful_batch_refreshes_scores(self):
        self.controller._tasks = [task('Quiz', status='doing'), task('Extra')]
        self.controller._selected = {'Quiz'}

        def finish_batch(*args, **kwargs):
            kwargs['on_task_done'](self.controller._tasks[0])
            return True

        self.solver.process_selected_tabs.side_effect = finish_batch
        self.driver.execute_async_script.return_value = {'units': [unit_rows(('Quiz', True, 95), ('Extra', True, 86))]}

        self.controller._run_operation('run')

        snapshot = self.controller.snapshot()
        self.assertEqual([item['score'] for item in snapshot['tasks']], [95, 86])
        grade_changes = [item['message'] for item in snapshot['logs'] if '补查成绩更新' in item['message']]
        self.assertEqual(grade_changes, ['补查成绩更新：u1 / Section / Quiz，95 分。'])

    def test_rescan_only_retains_missing_scores_for_exact_unique_matches(self):
        known = task('Quiz', score=71, score_source='records')
        original = task('Quiz')
        other_course = task('Quiz', course=COURSE.replace('123', '345'))
        self.controller._retain_scanned_scores([known], [original, other_course])
        self.assertEqual(original['score'], 71)
        self.assertNotIn('score', other_course)

        ambiguous = task('Quiz')
        self.controller._retain_scanned_scores([known, dict(known)], [ambiguous])
        self.assertNotIn('score', ambiguous)

    def test_scan_marks_platform_score_source(self):
        current = task('Quiz')
        self.driver.execute_async_script.return_value = {'units': [unit_rows(('Quiz', True, 66))]}

        self.controller._enrich_task_grading([current])

        self.assertEqual((current['score'], current['score_source']), (66, 'records'))


if __name__ == '__main__':
    unittest.main()
