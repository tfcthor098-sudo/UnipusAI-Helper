"""「我的作业」：作业卡片解析、提交弹窗流程、工作台扫描与执行分流。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import UnipusAI_Helper as app
from test_task_safety import QuietTests, solver_stub
from unipus_helper import homework
from unipus_helper.homework import (build_homework_tasks, classify_dialog, is_homework_answer_url,
                                    build_api_homework_tasks, is_submitted_homework, parse_card_text,
                                    scan_homework, submit_homework)
from unipus_helper.workbench_controller import WorkbenchController

CARD_LISTENING = """听力5-Book 1
课后作业
个人作答
发布课程：2026新视野大学英语I
发布班级：智能车辆工程2612,物联网2611,机械类2615,财管2611
发布教师：陈春燕
提交截止：12/13 23:59
继续作答"""

CARD_READING = """大学英语I-仔细阅读总复习
课后作业
个人作答
发布课程：2026新视野大学英语I
发布班级：智能车辆工程2612
发布教师：陈春燕
提交截止：12/31 23:59
去作答"""

CARD_REVIEWED = """听力4-Book 1
课后作业
个人作答
已截止
发布课程：2026新视野大学英语I
发布班级：智能车辆工程2612
发布教师：陈春燕
提交时间：11/29 14:54
查看报告"""

API_PENDING = {'id': '1102788945531276782', 'name': '大学英语I-仔细阅读总复习', 'startStatus': 2,
               'courseName': '2026新视野大学英语I', 'teacherName': '陈春燕', 'endTime': 1798732799000,
               'workEndTime': 1798732799000, 'submitTime': 0, 'score': None, 'totalPoints': 100}
API_REVIEWED = {'id': '1018594564188465626', 'name': '听力5-Book 1', 'startStatus': 2,
                'courseName': '2026新视野大学英语I', 'teacherName': '陈春燕', 'endTime': 1797177599000,
                'submitTime': 1796802913000, 'score': 100.0, 'totalPoints': 100}


class CardParsingTests(unittest.TestCase):
    def test_parse_card_fields(self):
        card = parse_card_text(CARD_LISTENING)
        self.assertEqual(card['title'], '听力5-Book 1')
        self.assertEqual(card['button'], '继续作答')
        self.assertEqual(card['deadline'], '12/13 23:59')
        self.assertEqual(card['teacher'], '陈春燕')
        self.assertEqual(card['course'], '2026新视野大学英语I')
        self.assertEqual(card['tags'], ['课后作业', '个人作答'])

    def test_card_without_answer_button_is_ignored(self):
        self.assertIsNone(parse_card_text('听力5-Book 1\n课后作业\n提交截止：12/13 23:59\n查看详情'))
        self.assertIsNone(parse_card_text(''))

    def test_build_tasks_marks_status_and_duplicates(self):
        tasks = build_homework_tasks([CARD_LISTENING, CARD_READING, CARD_LISTENING.replace('12/13', '12/20')])
        self.assertEqual([t['status'] for t in tasks], ['doing', 'todo', 'doing'])
        self.assertEqual([t['_homework_occurrence'] for t in tasks], [0, 0, 1])
        first = tasks[0]
        self.assertEqual(first['kind'], 'homework')
        self.assertEqual(first['unit_label'], '我的作业')
        self.assertEqual(first['section'], '课后作业·个人作答｜截止 12/13 23:59')
        self.assertIsNone(first['score'])
        self.assertEqual(first['score_reason'], 'HOMEWORK')

    def test_reviewed_card_becomes_read_only_done_task(self):
        self.assertIsNone(parse_card_text(CARD_REVIEWED))  # 待作答解析要求有作答按钮
        task = build_homework_tasks([CARD_REVIEWED], 'reviewed')[0]
        self.assertEqual(task['status'], 'done')
        self.assertEqual(task['_homework_tab'], 'reviewed')
        self.assertEqual(task['_homework_submitted_at'], '11/29 14:54')
        self.assertEqual(task['section'], '已批阅｜课后作业·个人作答·已截止｜提交 11/29 14:54')
        self.assertEqual(task['score_reason'], 'HOMEWORK_REPORT')
        self.assertTrue(task['redo_unavailable'])
        self.assertTrue(is_submitted_homework(task))
        self.assertFalse(is_submitted_homework(build_homework_tasks([CARD_READING])[0]))

    def test_api_items_become_tasks_with_scores(self):
        pending, = build_api_homework_tasks([API_PENDING], 'pending', doing_titles={'大学英语I-仔细阅读总复习'})
        self.assertEqual(pending['status'], 'doing')
        self.assertEqual(pending['_homework_id'], '1102788945531276782')
        self.assertIsNone(pending['score'])
        self.assertEqual(pending['score_reason'], 'HOMEWORK')
        self.assertFalse(is_submitted_homework(pending))
        reviewed, unscored = build_api_homework_tasks(
            [API_REVIEWED, dict(API_REVIEWED, id='2', score=None, totalPoints=10, startStatus=3)], 'reviewed')
        self.assertEqual(reviewed['score'], 100.0)
        self.assertIsNone(reviewed['score_reason'])
        self.assertEqual(reviewed['status'], 'done')
        self.assertTrue(reviewed['redo_unavailable'])
        self.assertTrue(reviewed['section'].startswith('已批阅｜提交 '))
        self.assertEqual(unscored['_homework_occurrence'], 1)
        self.assertEqual(unscored['score_reason'], 'HOMEWORK_REPORT')
        self.assertTrue(unscored['section'].startswith('已批阅·已截止·满分 10｜'))
        scaled, = build_api_homework_tasks([dict(API_REVIEWED, score=7.77, totalPoints=10)], 'reviewed')
        self.assertEqual(scaled['score'], 77.7)
        self.assertTrue(scaled['section'].startswith('已批阅·原始 7.77/10｜'))

    def test_answer_url(self):
        self.assertTrue(is_homework_answer_url(
            'https://ucloud.unipus.cn/app/homework/my-homework/do/1018594564188465626?name=x'))
        self.assertFalse(is_homework_answer_url('https://ucloud.unipus.cn/app/homework/my-homework'))
        self.assertFalse(is_homework_answer_url('https://evil.example/app/homework/my-homework/do/1'))


class DialogClassificationTests(unittest.TestCase):
    """弹窗文案取自作答页前端脚本。"""

    def test_platform_messages(self):
        self.assertEqual(classify_dialog('还有 3 道题没有作答，确认要提交吗？'), 'unanswered')
        self.assertEqual(classify_dialog('还有 2 道题没有作答，且提交后小组成员不可修改，确认要提交吗？'),
                         'unanswered')
        self.assertEqual(classify_dialog('提交后答案将无法修改，确定提交吗？'), 'confirm')
        self.assertEqual(classify_dialog('当前为小组作业，提交后小组内所有成员将无法修改答案，确定提交吗？'),
                         'confirm')
        self.assertEqual(classify_dialog('提交成功'), 'success')
        self.assertEqual(classify_dialog('作业已在其他地方作答。'), 'blocked')
        self.assertEqual(classify_dialog('正在提交'), 'pending')
        self.assertEqual(classify_dialog('提交失败，请再次尝试'), 'blocked')
        self.assertEqual(classify_dialog('未达到 60% 的要求，请修改后再提交！'), 'blocked')
        self.assertEqual(classify_dialog('网络开小差了'), 'unknown')


class FakeListDriver:
    """模拟「我的作业」列表页：卡片查询、标签页切换和列表接口。"""

    def __init__(self, api=True):
        self.api = api
        self.hooked = False
        self.items = {0: [API_PENDING], 1: [], 2: [API_REVIEWED]}
        self.active = '待作答'
        self.current_url = homework.HOMEWORK_LIST_URL

    def get(self, url):
        self.current_url = url

    def execute_script(self, script, *args):
        if script == homework._LIST_STATE_JS:
            return {'cards': 1, 'empty': False, 'total': 1, 'hasNext': False, 'activeTab': self.active}
        if script == homework._CARD_TEXTS_JS:
            return [CARD_LISTENING if self.active == '待作答' else CARD_REVIEWED]
        if script == homework._SWITCH_TAB_JS:
            if args[0] == '批阅中':
                self.hooked = self.api
            self.active = args[0]
            return 'active'
        if script == homework._LIST_API_HOOK_JS:
            return self.hooked
        return None

    def execute_async_script(self, script, status, page, size):
        assert script == homework._LIST_API_FETCH_JS
        items = self.items[status]
        return {'status': 200, 'data': {'code': 1, 'value': {'total': len(items), 'dataList': items}}}


class ScanHomeworkTests(unittest.TestCase):
    def test_scan_uses_list_api_with_scores(self):
        tasks = scan_homework(FakeListDriver(), log=lambda *_: None)
        self.assertEqual([(t['l1_title'], t['_homework_tab'], t['score']) for t in tasks],
                         [('大学英语I-仔细阅读总复习', 'pending', None), ('听力5-Book 1', 'reviewed', 100.0)])

    def test_scan_falls_back_to_cards_without_api(self):
        logs = []
        with patch.object(homework, '_sleep', return_value=False),                 patch.object(homework, '_prepare_list_api', return_value=False):
            tasks = scan_homework(FakeListDriver(api=False), log=logs.append)
        self.assertTrue(any('改为读取页面卡片' in line for line in logs))
        self.assertEqual([(t['l1_title'], t['_homework_tab']) for t in tasks],
                         [('听力5-Book 1', 'pending'), ('听力4-Book 1', 'reviewing'), ('听力4-Book 1', 'reviewed')])
        self.assertTrue(all(t['score'] is None for t in tasks))


class FakeSubmitDriver:
    """按脚本区分：提交按钮查询、弹窗查询；弹窗按队列依次出现。"""

    def __init__(self, dialogs, disabled=False, body=''):
        self.button = Mock()
        self.dialogs = list(dialogs)
        self.disabled = disabled
        self.body = body
        self.current_url = 'https://ucloud.unipus.cn/app/homework/my-homework/do/1'

    def execute_script(self, script, *args):
        if script == homework._SUBMIT_BUTTON_JS:
            return {'el': self.button, 'disabled': self.disabled}
        if script == homework._VISIBLE_DIALOG_JS:
            return self.dialogs.pop(0) if self.dialogs else None
        return None

    def find_element(self, *_):
        return SimpleNamespace(text=self.body)


def dialog(text):
    return {'text': text, 'ok': Mock(), 'cancel': Mock()}


class SubmitFlowTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.stop.wait = MagicMock(return_value=False)
        self.logs = []

    def submit(self, driver):
        return submit_homework(driver, self.stop, self.logs.append, timeout=5)

    def test_confirm_then_success(self):
        confirm, success = dialog('提交后答案将无法修改，确定提交吗？'), dialog('提交成功')
        driver = FakeSubmitDriver([confirm, success])
        self.assertTrue(self.submit(driver))
        driver.button.click.assert_called_once()
        confirm['ok'].click.assert_called_once()
        confirm['cancel'].click.assert_not_called()

    def test_loading_dialog_waits_for_success(self):
        confirm = dialog('提交后答案将无法修改，确定提交吗？')
        driver = FakeSubmitDriver([confirm, dialog('正在提交'), dialog('正在提交'), dialog('提交成功')])
        self.assertTrue(self.submit(driver))
        confirm['ok'].click.assert_called_once()

    def test_answer_card_is_logged_before_submit(self):
        driver = FakeSubmitDriver([dialog('提交成功')])
        original = driver.execute_script

        def execute_script(script, *args):
            if script == homework._ANSWER_CARD_JS:
                self.assertFalse(driver.button.click.called)
                return {'total': 30, 'undone': 20}
            return original(script, *args)

        driver.execute_script = execute_script
        self.assertTrue(self.submit(driver))
        self.assertIn('    作业题卡检查：共 30 题，已作答 10 题，未作答 20 题', self.logs)

    def test_answer_card_missing_or_odd_is_silent(self):
        for card in (None, [], {'total': 0, 'undone': 0}, {'total': 'x'}):
            logs = []
            driver = MagicMock()
            driver.execute_script.return_value = card
            self.assertIsNone(homework.log_answer_card(driver, logs.append))
            self.assertEqual(logs, [])
        driver = MagicMock()
        driver.execute_script.side_effect = RuntimeError('boom')
        self.assertIsNone(homework.log_answer_card(driver, logs.append))

    def test_confirm_without_ok_button_is_not_waited_out(self):
        driver = FakeSubmitDriver([{'text': '提交后答案将无法修改，确定提交吗？', 'ok': None, 'cancel': None}])
        self.assertFalse(self.submit(driver))
        self.assertTrue(any('找不到「确定」' in line for line in self.logs))

    def test_unanswered_prompt_cancels_and_never_confirms(self):
        unanswered = dialog('还有 2 道题没有作答，确认要提交吗？')
        driver = FakeSubmitDriver([unanswered])
        self.assertFalse(self.submit(driver))
        unanswered['cancel'].click.assert_called_once()
        unanswered['ok'].click.assert_not_called()

    def test_disabled_button_is_not_clicked(self):
        driver = FakeSubmitDriver([], disabled=True)
        self.assertFalse(self.submit(driver))
        driver.button.click.assert_not_called()

    def test_unknown_dialog_is_left_alone(self):
        odd = dialog('网络异常，请稍后再试')
        driver = FakeSubmitDriver([odd])
        self.assertFalse(self.submit(driver))
        odd['ok'].click.assert_not_called()
        odd['cancel'].click.assert_not_called()

    def test_success_text_on_page_counts(self):
        driver = FakeSubmitDriver([], body='提交成功')
        self.assertTrue(self.submit(driver))

    def test_no_result_times_out_without_resubmitting(self):
        driver = FakeSubmitDriver([])
        with patch.object(homework.time, 'time', side_effect=[0, 1, 2, 3, 10, 11]):
            self.assertFalse(self.submit(driver))
        driver.button.click.assert_called_once()


class LegacyFlowSubmitOverrideTests(QuietTests):
    def test_override_replaces_generic_submit(self):
        solver = solver_stub()
        override = MagicMock(return_value=True)
        solver._page_submit_override = override
        self.assertTrue(app.AISolver._process_current_tab_content(solver, 'homework', 'hw', 0, 0))
        override.assert_called_once_with()
        solver.executor.submit.assert_not_called()
        solver._wait_for_submit_complete.assert_not_called()

    def test_failed_override_keeps_task_unfinished(self):
        solver = solver_stub()
        solver._page_submit_override = MagicMock(return_value=False)
        self.assertFalse(app.AISolver._process_current_tab_content(solver, 'homework', 'hw', 0, 0))
        self.assertEqual(solver._last_tab_outcome, 'error')
        solver.executor.submit.assert_not_called()

    def test_manual_submit_override_ends_tab_without_submitting(self):
        solver = solver_stub()
        solver._page_submit_override = MagicMock(return_value=homework.MANUAL_SUBMIT)
        self.assertFalse(app.AISolver._process_current_tab_content(solver, 'homework', 'hw', 0, 0))
        self.assertEqual(solver._last_tab_outcome, homework.MANUAL_SUBMIT)
        solver.executor.submit.assert_not_called()
        solver._wait_for_submit_complete.assert_not_called()

    def test_self_check_page_is_not_submitted_directly_for_homework(self):
        solver = solver_stub()
        solver._page_submit_override = MagicMock(return_value=homework.MANUAL_SUBMIT)
        run = SimpleNamespace(self_check_handled=True, normal_questions=[])
        self.assertIsNone(app.AISolver._submit_self_check_page(solver, run))
        solver.executor.submit.assert_not_called()


class ManualSubmitTests(unittest.TestCase):
    """作业作答完毕后不自动提交：不点「提交」、保留作答页、结果为 'filled'。"""

    def test_hold_never_clicks_submit(self):
        logs = []
        driver = FakeSubmitDriver([dialog('提交后答案将无法修改，确定提交吗？')])
        self.assertEqual(homework.hold_for_manual_submit(driver, logs.append), homework.MANUAL_SUBMIT)
        driver.button.click.assert_not_called()
        self.assertTrue(any('手动点击「提交」' in line for line in logs))

    def test_hold_warns_about_undone_questions(self):
        logs = []
        driver = Mock()
        driver.execute_script.return_value = {'total': 30, 'undone': 2}
        self.assertEqual(homework.hold_for_manual_submit(driver, logs.append), homework.MANUAL_SUBMIT)
        self.assertTrue(any('还有 2 题未作答' in line for line in logs))

    def answer(self, outcome):
        driver = Mock()
        driver.current_window_handle = 'origin'
        driver.window_handles = ['origin', 'hw-tab']
        solver = Mock()
        solver.driver = driver
        solver.processed_hashes = set()
        seen = {}

        def process(*_args):
            seen['hook'] = solver._page_submit_override
            solver._last_tab_outcome = outcome
            return False

        solver._process_current_tab_content.side_effect = process
        with patch.object(homework, 'open_homework', return_value=(True, 'hw-tab')), \
                patch.object(homework.window_guard, 'switch_to_window'), \
                patch.object(homework, 'submit_homework') as submit:
            result = homework.answer_homework(solver, {'l1_title': 'HW'}, log=lambda *_: None)
        submit.assert_not_called()
        return result, driver, seen

    def test_filled_homework_keeps_answer_tab_open(self):
        result, driver, seen = self.answer(homework.MANUAL_SUBMIT)
        self.assertEqual(result, 'filled')
        driver.close.assert_not_called()
        with patch.object(homework, 'log_answer_card'):
            self.assertEqual(seen['hook'](), homework.MANUAL_SUBMIT)

    def test_failed_homework_still_closes_answer_tab(self):
        result, driver, _ = self.answer('error')
        self.assertEqual(result, 'error')
        driver.close.assert_called_once()


class ControllerHomeworkTests(unittest.TestCase):
    def setUp(self):
        self.driver = Mock()
        self.solver = Mock()
        self.solver._should_stop.return_value = False
        self.solver._is_fatal_driver_error.return_value = False
        self.solver._is_window_closed_error.return_value = False
        self.solver.config = SimpleNamespace(score_threshold=80)
        self.solver.processed_hashes = set()
        self.controller = WorkbenchController(driver=self.driver, solver=self.solver)
        self.controller._ready = True
        self.addCleanup(self.controller._closed.set)

    def wait(self):
        self.controller._worker.join(5)
        self.assertFalse(self.controller._worker.is_alive())

    def logs(self, keyword):
        return [item['message'] for item in self.controller.snapshot()['logs'] if keyword in item['message']]

    def course_task(self, name, **fields):
        return {'id': name, 'l1_title': name, 'display': name, 'is_compulsory': True,
                'status': 'todo', **fields}

    def test_scan_homework_keeps_course_tasks_and_selects_nothing(self):
        course = self.course_task('task-0')
        self.controller._tasks = [course]
        self.controller._selected = {'task-0'}
        found = (build_homework_tasks([CARD_LISTENING, CARD_READING])
                 + build_homework_tasks([CARD_REVIEWED], 'reviewed'))
        found[-1]['score'] = 90.0
        with patch('unipus_helper.workbench_controller.scan_homework', return_value=found):
            self.assertTrue(self.controller.start_action('scan_homework')['ok'])
            self.wait()
        ids = [t['id'] for t in self.controller._tasks]
        self.assertEqual(ids, ['hw-0', 'hw-1', 'hw-2', 'task-0'])
        self.assertEqual(self.controller._selected, {'task-0'})
        rows = {row['id']: row for row in self.controller.snapshot()['tasks']}
        self.assertEqual(rows['hw-0']['unit'], '我的作业')
        self.assertIn('还没有提交', rows['hw-0']['scoreReason'])
        self.assertEqual(rows['hw-2']['score'], 90.0)
        self.assertFalse(rows['hw-2']['redo_selectable'])
        self.assertTrue(self.logs('待作答 2 项，批阅中 0 项，已批阅 1 项（读到分数 1 项）'))

    def test_course_scan_keeps_homework_and_its_selection(self):
        hw = build_homework_tasks([CARD_LISTENING])[0]
        hw['id'] = 'hw-0'
        self.controller._tasks = [hw]
        self.controller._selected = {'hw-0'}
        scanned = [self.course_task('Reading')]
        with patch.object(WorkbenchController, 'scan_tasks', return_value=scanned):
            self.controller.start_action('scan')
            self.wait()
        self.assertEqual([t['id'] for t in self.controller._tasks], ['hw-0', 'task-0'])
        self.assertEqual(self.controller._selected, {'hw-0', 'task-0'})

    def test_run_routes_homework_to_homework_flow(self):
        hw_ok, hw_fail = build_homework_tasks([CARD_LISTENING, CARD_READING])
        hw_ok['id'], hw_fail['id'] = 'hw-0', 'hw-1'
        course = self.course_task('task-0')
        self.controller._tasks = [hw_ok, hw_fail, course]
        self.controller._selected = {'hw-0', 'hw-1', 'task-0'}
        self.solver.process_selected_tabs.return_value = True
        outcomes = {'hw-0': 'done', 'hw-1': 'error'}
        with patch('unipus_helper.workbench_controller.answer_homework',
                   side_effect=lambda solver, task: outcomes[task['id']]) as answer, \
                patch.object(WorkbenchController, '_refresh_task_grades'):
            self.controller.start_action('run')
            self.wait()
        self.assertEqual([c.args[1]['id'] for c in answer.call_args_list], ['hw-0', 'hw-1'])
        course_batch = self.solver.process_selected_tabs.call_args.args[0]
        self.assertEqual([t['id'] for t in course_batch], ['task-0'])
        self.assertEqual(hw_ok['status'], 'done')
        self.assertEqual(hw_fail['status'], 'todo')
        self.assertIn('hw-1', self.controller._selected)
        self.assertNotIn('hw-0', self.controller._selected)
        self.assertTrue(self.logs('已提交作业：听力5-Book 1'))
        self.assertTrue(self.logs('作业未提交，保留勾选'))

    def test_filled_homework_is_not_marked_submitted(self):
        hw = build_homework_tasks([CARD_READING])[0]
        hw['id'] = 'hw-0'
        self.controller._tasks = [hw]
        self.controller._selected = {'hw-0'}
        with patch('unipus_helper.workbench_controller.answer_homework', return_value='filled'), \
                patch.object(WorkbenchController, '_refresh_task_grades'):
            self.controller.start_action('run')
            self.wait()
        self.assertEqual(hw['status'], 'doing')
        self.assertFalse(is_submitted_homework(hw))
        self.assertNotIn('hw-0', self.controller._selected)
        self.assertTrue(self.logs('作业已作答完毕，未自动提交：大学英语I-仔细阅读总复习'))
        self.assertFalse(self.logs('已提交作业'))

    def test_rescore_unsubmitted_homework_is_refused_upfront(self):
        hw = build_homework_tasks([CARD_LISTENING])[0]
        hw['id'] = 'hw-0'
        self.controller._tasks = [hw]
        self.controller._selected = {'hw-0'}
        result = self.controller.start_action('rescore')
        self.assertFalse(result['ok'])
        self.assertIn('没有提交', result['error'])
        self.assertIsNone(self.controller._worker)

    def test_rescore_reads_submitted_homework_report_and_course_tasks(self):
        reviewed = build_homework_tasks([CARD_REVIEWED], 'reviewed')[0]
        reviewed['id'] = 'hw-0'
        pending = build_homework_tasks([CARD_LISTENING])[0]
        pending['id'] = 'hw-1'
        course = self.course_task('task-0')
        self.controller._tasks = [reviewed, pending, course]
        self.controller._selected = {'hw-0', 'hw-1', 'task-0'}
        found = {'hw-0': ('reviewed', 95.0, {'id': '9'})}
        with patch('unipus_helper.workbench_controller.read_homework_scores', return_value=found) as read, \
                patch.object(WorkbenchController, '_rescore_tasks') as rescore:
            self.assertTrue(self.controller.start_action('rescore')['ok'])
            self.wait()
        self.assertEqual([t['id'] for t in read.call_args.args[1]], ['hw-0'])
        self.assertEqual(reviewed['_homework_id'], '9')
        self.assertEqual(reviewed['score'], 95.0)
        self.assertIsNone(reviewed['score_reason'])
        self.assertEqual([t['id'] for t in rescore.call_args.args[0]], ['task-0'])
        self.assertTrue(self.logs('作业分数：听力4-Book 1 95 分'))
        self.assertTrue(self.logs('已跳过 1 项还没提交的作业'))

    def test_run_skips_submitted_homework(self):
        reviewed = build_homework_tasks([CARD_REVIEWED], 'reviewed')[0]
        reviewed['id'] = 'hw-0'
        self.controller._tasks = [reviewed]
        self.controller._selected = {'hw-0'}
        result = self.controller.start_action('run')
        self.assertFalse(result['ok'])
        self.assertIn('已提交', result['error'])

        pending = build_homework_tasks([CARD_LISTENING])[0]
        pending['id'] = 'hw-1'
        self.controller._tasks = [reviewed, pending]
        self.controller._selected = {'hw-0', 'hw-1'}
        with patch('unipus_helper.workbench_controller.answer_homework', return_value='done') as answer:
            self.assertTrue(self.controller.start_action('run')['ok'])
            self.wait()
        self.assertEqual([c.args[1]['id'] for c in answer.call_args_list], ['hw-1'])
        self.assertTrue(self.logs('已跳过 1 项已提交的作业'))
        self.assertEqual(pending['_homework_tab'], 'submitted')
        self.assertTrue(pending['redo_unavailable'])

    def test_refresh_grades_ignores_homework(self):
        hw = build_homework_tasks([CARD_LISTENING])[0]
        hw['id'] = 'hw-0'
        self.controller._tasks = [hw]
        with patch.object(WorkbenchController, '_course_task_record_updates', return_value=iter(())) as updates:
            self.controller._refresh_task_grades()
        self.assertEqual(updates.call_args.args[0], [])


if __name__ == '__main__':
    unittest.main()
