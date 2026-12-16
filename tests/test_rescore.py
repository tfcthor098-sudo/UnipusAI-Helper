import contextlib
import io
import logging
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait

from UnipusAI_Helper import AISolver
from unipus_helper.native_ui import task_score_presentation
from unipus_helper.page_scripts import PAGE_SCORE_DIAGNOSE_JS, PAGE_SCORE_JS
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

    def test_rescore_writes_timeline_to_file_log(self):
        stale = task('Viewing', score=0, score_source='records', record_score=0, is_scored=True)
        unreadable = task('Quiz', score=50, score_source='records', record_score=50, is_scored=True)
        self.controller._tasks = [stale, unreadable]
        self.controller._selected = {'Viewing', 'Quiz'}
        self.controller.logger = logging.getLogger('UCampusBot')
        self.driver.execute_async_script.return_value = {'units': [unit_rows(
            ('Viewing', True, 0), ('Quiz', True, 50))]}
        page_scores = {'Viewing': (100.0, ''), 'Quiz': (None, '任务页面未显示分数')}
        self.solver.read_task_page_score.side_effect = lambda item, url: page_scores[item['l1_title']]

        with self.assertLogs('UCampusBot', logging.INFO) as captured:
            self.controller._run_operation('rescore')

        text = '\n'.join(captured.output)
        self.assertIn('开始重新查分：共 2 项任务', text)
        self.assertIn('重新查分成功：u1 / Section / Viewing -> 100 分（页面确认）', text)
        self.assertIn('重新查分未读到分数：u1 / Section / Quiz（任务页面未显示分数），保留当前 50 分', text)
        self.assertIn('重新查分完成：更新 1 项，一致 0 项，未读到 1 项，不计分跳过 0 项', text)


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


ROOT_ROUTE = 'https://ucontent.unipus.cn/_explorationpc_default/pc.html?iframe=1#/course-v2:abc/'
TASK_ROUTE = ROOT_ROUTE + 'courseware/u2/task1'
DIAG = {'url': TASK_ROUTE, 'readyState': 'complete', 'spinning': False, 'iframes': 1, 'readableIframes': 0,
        'iframeScoreSnippets': [], 'tips': ['div.course-page-tip:"作答详情"'],
        'bottomLeft': [{'tag': 'span.mark', 'ignored': True, 'x': 2, 'y': 97, 'text': '最高 70'}],
        'bodyTail': 'Write an essay.'}


class LegacyPageScoreFlowTests(unittest.TestCase):
    """旧版播放器（非 iPublish）只读查分：根路由重进一次、超时输出现场诊断。"""

    def _solver(self, url, reads):
        solver = object.__new__(AISolver)
        solver.driver = MagicMock()
        solver.driver.current_url = url
        solver.driver.execute_script.return_value = DIAG
        solver.stop_requested = threading.Event()
        solver._ensure_active_window = lambda: True
        solver._is_publish_page = lambda: False
        solver._read_task_score = MagicMock(side_effect=reads)
        solver.PAGE_SCORE_WAIT_SECONDS = 0
        solver.PAGE_SCORE_ROUTE_REOPEN_AFTER = 0
        return solver

    def _run(self, solver, click_side_effect=None):
        output = io.StringIO()
        with patch.object(AISolver, '_click_directory_task', side_effect=click_side_effect or
                          (lambda *a: 'clicked')) as click, \
                patch.object(solver.stop_requested, 'wait', return_value=False), \
                contextlib.redirect_stdout(output):
            result = solver.read_task_page_score(task('Writing task'), COURSE)
        return result, click, output.getvalue()

    def test_timeout_reports_page_diagnosis(self):
        solver = self._solver(TASK_ROUTE, lambda: None)
        with self.assertLogs('UCampusBot', logging.WARNING) as captured:
            result, click, printed = self._run(solver)

        self.assertEqual(result, (None, '任务页面未显示分数'))
        click.assert_called_once()
        solver.driver.get.assert_called_once_with(COURSE)  # 已进具体任务页，不重进
        solver.driver.execute_script.assert_called_once_with(PAGE_SCORE_DIAGNOSE_JS)
        log = '\n'.join(captured.output)
        self.assertIn('页面读分未命中（Writing task | 任务页面未显示分数）', log)
        self.assertIn('span.mark[忽略区]@2,97%:"最高 70"', log)
        self.assertIn('tail="Write an essay."', log)
        self.assertIn('查分现场诊断：route=/course-v2:abc/courseware/u2/task1', printed)
        self.assertIn('最高 70', printed)

    def test_root_route_reopens_task_once_then_reads_score(self):
        solver = self._solver(ROOT_ROUTE, [None, 70.0])

        def click(*_args):
            if click_mock.call_count == 2:
                solver.driver.current_url = TASK_ROUTE
            return 'clicked'

        with patch.object(AISolver, '_click_directory_task', side_effect=click) as click_mock, \
                patch.object(solver.stop_requested, 'wait', return_value=False), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            result = solver.read_task_page_score(task('Writing task'), COURSE)

        self.assertEqual(result, (70.0, ''))
        self.assertEqual(click_mock.call_count, 2)
        self.assertEqual(solver.driver.get.call_count, 2)
        self.assertIn('返回目录重新打开一次', printed.getvalue())
        solver.driver.execute_script.assert_not_called()

    def test_root_route_reopens_only_once(self):
        solver = self._solver(ROOT_ROUTE, lambda: None)
        with self.assertLogs('UCampusBot', logging.WARNING):
            result, click, printed = self._run(solver)
        self.assertEqual(result, (None, '任务页面未显示分数'))
        self.assertEqual(click.call_count, 2)
        self.assertEqual(printed.count('返回目录重新打开一次'), 1)

    def test_reopen_failure_returns_open_detail_without_diagnosis(self):
        solver = self._solver(ROOT_ROUTE, lambda: None)
        result, click, _ = self._run(solver, click_side_effect=['clicked', 'auth_failed'])
        self.assertEqual(result, (None, '登录状态已失效，未能重新登录'))
        solver.driver.execute_script.assert_not_called()

    def test_stop_skips_diagnosis(self):
        solver = self._solver(TASK_ROUTE, lambda: None)
        solver.stop_requested.set()
        with patch.object(AISolver, '_click_directory_task', return_value='clicked'):
            result = solver.read_task_page_score(task('Writing task'), COURSE)
        self.assertEqual(result, (None, '已停止'))
        solver.driver.execute_script.assert_not_called()


class PageScoreScriptSourceTests(unittest.TestCase):
    def test_scripts_are_read_only_and_not_double_escaped(self):
        for name, script in (('PAGE_SCORE_JS', PAGE_SCORE_JS), ('PAGE_SCORE_DIAGNOSE_JS', PAGE_SCORE_DIAGNOSE_JS)):
            with self.subTest(script=name):
                self.assertNotIn('.click(', script)
                self.assertNotIn('\\\\d', script)
                self.assertNotIn('\\\\s', script)


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class PageScoreScriptBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-score-test-')))
        options = webdriver.ChromeOptions()
        options.add_argument('--headless=new')
        options.add_argument(f'--user-data-dir={profile}')
        options.add_argument('--disable-background-networking')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        options.add_argument('--window-size=1200,800')
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def load(self, html):
        self.driver.get('about:blank')
        self.driver.execute_script('document.open(); document.write(arguments[0]); document.close();',
                                   '<!doctype html><meta charset="utf-8"><body>' + html + '</body>')

    def score(self, html):
        self.load(html)
        return self.driver.execute_script(PAGE_SCORE_JS)

    def assertScores(self, cases):
        for html, expected in cases.items():
            with self.subTest(html=html):
                self.assertEqual(self.score(html), expected)

    def test_reads_legacy_player_score_texts(self):
        self.assertScores({
            '<div class="course-page-tip">最高分：70</div>': 70,
            '<footer>历史最高分 100</footer>': 100,
            '<p>首次作答得分为 0</p>': 0,
            '<div class="course-page-tip">当前得分：19分（仅记录第一次作答）</div>': 19,
            '<p>得分19分已提交</p>': 19,
            '<div class="score-bar">Score: 70/100</div>': 70,
            '<div class="result-box">Best score: 85</div>': 85,
            '<div class="course-page-tip">19/100</div>': 19,
            '<div class="course-page-tip">0 / 100 分</div>': 0,
            '<p>Write an essay.</p><footer style="position:fixed;left:12px;bottom:12px">0 分</footer>': 0,
            '<p>成绩为 19</p>': 19,
            '<p>得分（最高）：70</p>': 70,
            '<p>总分：88</p>': 88,
        })

    def test_ignores_rules_sidebar_and_out_of_range_numbers(self):
        self.assertScores({
            '<p>本题满分 100 分，共 10 题，答题时间 15 分钟，每题 2 分</p>': None,
            '<p>本题满分 100 分</p><div class="course-page-tip">最高分：19</div>': 19,
            '<p>He said it was a score of 20 years ago.</p>': None,
            '<div class="pc-slider-menu">得分：100 分</div><p>Read the passage.</p>': None,
            '<p>得分：150</p><p>本次得分：70</p>': 70,
            '<p>完成后可查看 19/100分 的说明</p>': None,  # 没有标签时至少不能把分母 100 当分数
            '<p>答题限时 10 分钟，至少 120 词</p>': None,
        })

    def test_reads_same_origin_iframe_and_spoken_score_layout(self):
        self.load('<p>Loading</p><iframe style="width:400px;height:120px" '
                  'srcdoc="<p>Task</p><p>得分：88</p>"></iframe>')
        WebDriverWait(self.driver, 5).until(lambda d: d.execute_script(
            "const f = document.querySelector('iframe');"
            "return !!(f.contentDocument && f.contentDocument.body && f.contentDocument.body.innerText);"))
        self.assertEqual(self.driver.execute_script(PAGE_SCORE_JS), 88)
        self.assertEqual(self.score('<span class="score_layout">80</span><span class="score_layout">90</span>'), 85)

    def test_diagnosis_lists_bottom_left_texts_with_ignored_flag(self):
        self.load('<p>Write an essay about your career skills.</p>'
                  '<div class="course-page-tip"><a class="course-page-tip-detail">作答详情</a></div>'
                  '<div style="position:fixed;left:12px;bottom:12px"><span class="corner-note">最高 70</span></div>'
                  '<div class="pc-menu" style="position:fixed;left:12px;bottom:60px"><span>历史 19</span></div>')
        self.assertIsNone(self.driver.execute_script(PAGE_SCORE_JS))
        diag = self.driver.execute_script(PAGE_SCORE_DIAGNOSE_JS)

        self.assertEqual(diag['readyState'], 'complete')
        self.assertIs(diag['spinning'], False)
        self.assertIn('about:blank', diag['url'])
        self.assertTrue(any('作答详情' in tip for tip in diag['tips']))
        corner = {item['text']: item for item in diag['bottomLeft']}
        self.assertIs(corner['最高 70']['ignored'], False)
        self.assertEqual(corner['最高 70']['tag'], 'span.corner-note')
        self.assertIs(corner['历史 19']['ignored'], True)
        self.assertIn('Write an essay', diag['bodyTail'])
        self.assertNotIn('历史 19', diag['bodyTail'])


if __name__ == '__main__':
    unittest.main()
