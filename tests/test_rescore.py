import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from UnipusAI_Helper import AISolver
from unipus_helper.native_ui import task_score_presentation
from unipus_helper.task_grading import READ_GRADING_JS, confirm_task_score, keeps_confirmed_score
from unipus_helper.workbench_controller import WorkbenchController


COURSE = 'https://ucloud.unipus.cn/app/cmgt/resource-detail/123'


def task(name, unit='u1', section='Section', **fields):
    return {'id': name, 'l1_title': name, 'display': name, '_unit_id': unit, 'section': section,
            '_directory_url': COURSE, 'status': 'done', '_element': object(), **fields}


def unit_rows(*rows):
    return {'unit_id': 'u1', 'tree': [{'nodeId': 'u1', 'role': 'unit', 'children': [
        {'role': 'section', 'name': 'Section', 'children': [
            {'role': 'task', 'name': name, 'scoreTaskFlag': scored, 'score': score}
            for name, scored, score in rows
        ]},
    ]}]}


class ConfirmedScoreTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mock()
        self.driver.current_url = COURSE
        self.solver = Mock()
        self.solver._should_stop.return_value = False
        self.solver._is_fatal_driver_error.return_value = False
        self.solver._is_window_closed_error.return_value = False
        self.solver.config = SimpleNamespace(score_threshold=90)
        self.controller = WorkbenchController(driver=self.driver, solver=self.solver)

    def _logs(self, keyword):
        return [item['message'] for item in self.controller.snapshot()['logs'] if keyword in item['message']]

    def test_record_fetch_bypasses_browser_cache(self):
        self.assertIn("cache: 'no-store'", READ_GRADING_JS)

    def test_stale_record_does_not_overwrite_player_score_until_record_changes(self):
        current = task('Viewing', score=0, score_source='records', record_score=0, display='Viewing · 已有 0 分')
        confirm_task_score(current, 100, 'player')
        self.controller._tasks = [current]

        self.driver.execute_async_script.return_value = {'units': [unit_rows(('Viewing', True, 0))]}
        self.controller._refresh_task_grades(selected_tasks=[current])
        self.assertEqual((current['score'], current['score_source']), (100, 'player'))
        self.assertEqual(current['display'], 'Viewing · 已有 100 分')
        self.assertEqual(len(self._logs('学习记录仍为 0 分')), 1)
        self.assertFalse(self._logs('未取得数字成绩'))

        self.driver.execute_async_script.return_value = {'units': [unit_rows(('Viewing', True, 60))]}
        self.controller._refresh_task_grades(selected_tasks=[current])
        self.assertEqual((current['score'], current['score_source']), (60, 'records'))

    def test_rescan_keeps_page_score_only_while_record_is_unchanged(self):
        previous = task('Viewing', score=100, score_source='page', page_score_record=0, record_score=0)
        stale = task('Viewing', score=0, score_source='records', record_score=0, display='Viewing · 已有 0 分')
        self.controller._retain_scanned_scores([previous], [stale])
        self.assertEqual((stale['score'], stale['score_source']), (100, 'page'))
        self.assertEqual(stale['display'], 'Viewing · 已有 100 分')

        updated = task('Viewing', score=80, score_source='records', record_score=80)
        self.controller._retain_scanned_scores([previous], [updated])
        self.assertEqual((updated['score'], updated['score_source']), (80, 'records'))

    def test_keeps_confirmed_score_requires_confirmed_source(self):
        self.assertFalse(keeps_confirmed_score({'score': 5, 'score_source': 'records', 'page_score_record': 0}, 0))
        self.assertTrue(keeps_confirmed_score({'score': 5, 'score_source': 'page', 'page_score_record': None}, None))

    def test_rescore_requires_selection(self):
        self.controller._ready = True
        result = self.controller.start_action('rescore')
        self.assertFalse(result['ok'])
        self.assertIn('至少一项', result['error'])

    def test_rescore_reads_records_then_task_pages_for_selected_tasks(self):
        stale = task('Viewing', score=0, score_source='records', record_score=0, is_scored=True)
        ungraded = task('Reading', is_scored=False)
        unreadable = task('Quiz', score=50, score_source='records', record_score=50, is_scored=True)
        untouched = task('Other', score=30, score_source='records', record_score=30, is_scored=True)
        self.controller._tasks = [stale, ungraded, unreadable, untouched]
        self.controller._selected = {'Viewing', 'Reading', 'Quiz'}
        self.driver.execute_async_script.return_value = {'units': [unit_rows(
            ('Viewing', True, 0), ('Reading', False, None), ('Quiz', True, 50), ('Other', True, 30))]}
        page_scores = {'Viewing': (100.0, ''), 'Quiz': (None, '任务页面未显示分数')}
        self.solver.read_task_page_score.side_effect = lambda item, url: page_scores[item['l1_title']]

        self.controller._run_operation('rescore')

        self.assertEqual(self.controller.snapshot()['status'], '就绪')
        self.assertEqual([call.args[0]['l1_title'] for call in self.solver.read_task_page_score.call_args_list],
                         ['Viewing', 'Quiz'])
        self.assertEqual((stale['score'], stale['score_source'], stale['page_score_record']), (100.0, 'page', 0))
        self.assertFalse(stale['score_abnormal'])
        self.assertEqual(unreadable['score'], 50)
        self.assertEqual(untouched['score'], 30)
        update = self._logs('重新查分更新')
        self.assertEqual(len(update), 1)
        self.assertIn('0 分 → 100 分', update[0])
        self.assertIn('学习记录仍为 0 分，平台未同步', update[0])
        self.assertTrue(self._logs('未能从任务页面读到分数（任务页面未显示分数），保留当前 50 分'))
        self.assertTrue(self._logs('更新 1 项，一致 0 项，未读到 1 项，不计分跳过 1 项'))
        self.driver.get.assert_called_with(COURSE)

        # 之后再次补查，学习记录仍是旧的 0 分时继续保留页面分数
        self.controller._refresh_task_grades(selected_tasks=[stale])
        self.assertEqual(stale['score'], 100.0)

        presented = task_score_presentation({'score': 100.0, 'scoreSource': 'page', 'scored': True})
        self.assertIn('任务页面', presented[1])


class PageScoreReaderTests(unittest.TestCase):
    def _solver(self):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.stop_requested = threading.Event()
        solver.publish_parser = MagicMock()
        solver._publish_scoped_groups = lambda groups: groups
        solver.publish_parser.collect_groups.return_value = [{'element': MagicMock()}, {'element': MagicMock()}]
        return solver

    def _read(self, items):
        solver = self._solver()
        solver.driver.execute_script.return_value = items
        with patch('unipus_helper.solver.task_flow.PublishFrameContext') as ctx:
            ctx.return_value.__enter__.return_value = SimpleNamespace(entered=True)
            return solver._read_publish_scope_score()

    def test_scope_score_combines_scored_groups_only(self):
        self.assertEqual(self._read([{'score': 100, 'scored': True}, {'score': None, 'scored': False}]), (100.0, ''))
        self.assertEqual(self._read([{'score': 80, 'scored': True}, {'score': 90, 'scored': True}]),
                         (85.0, '各题组 80 / 90，取平均'))

    def test_scope_score_refuses_partial_or_missing_scores(self):
        score, detail = self._read([{'score': 100, 'scored': True}, {'score': None, 'scored': True}])
        self.assertIsNone(score)
        self.assertIn('2 个计分题组中只有 1 个', detail)
        self.assertEqual(self._read([{'score': None, 'scored': False}]), (None, '任务范围内没有计分题组'))

    def test_read_task_page_score_opens_task_and_reads_scope_without_answering(self):
        solver = self._solver()
        solver._ensure_active_window = lambda: True
        solver._is_publish_page = lambda: True
        solver._publish_prepare_scope = MagicMock(return_value=True)
        solver._read_publish_scope_score = MagicMock(side_effect=[(None, '加载中'), (100.0, '')])
        with patch.object(AISolver, '_click_directory_task', return_value='clicked') as click, \
                patch.object(solver.stop_requested, 'wait', return_value=False):
            result = solver.read_task_page_score(task('Viewing'), COURSE)

        self.assertEqual(result, (100.0, ''))
        solver.driver.get.assert_called_once_with(COURSE)
        click.assert_called_once()
        solver._publish_prepare_scope.assert_called_once_with('Viewing', timeout=20.0, announce=False)
        self.assertIsNone(solver._publish_scope)

    def test_read_task_page_score_reports_unopenable_task(self):
        solver = self._solver()
        current = task('Viewing')
        current['_element'] = None
        score, detail = solver.read_task_page_score(current, COURSE)
        self.assertIsNone(score)
        self.assertIn('无法打开', detail)
        solver.driver.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
