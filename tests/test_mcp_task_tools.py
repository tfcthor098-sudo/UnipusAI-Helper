"""MCP 1c：start_task_job / open_task 的分流与结果解读（假 solver），以及外部作答期间截图借用浏览器、恢复 iframe。"""
import contextlib
import io
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from unipus_helper.ai_client import OpenAICompatibleClient
from unipus_helper.app_runtime import Config
from unipus_helper.mcp import tools_task
from unipus_helper.mcp.results import McpToolError
from unipus_helper.mcp.session import McpSessionManager
from unipus_helper.mcp.stdio_guard import LogSink


class FakeDriver:
    current_url = 'https://ucontent.unipus.cn/_explorationpc_default/pc.html'

    def __init__(self):
        self.calls = []

    def execute_script(self, script, *args):
        self.calls.append(script)
        return False


class FakeSolver:
    def __init__(self, ai_ready=True, batch_result=True, on_run=None):
        self.stop_requested = threading.Event()
        self.config = Config.from_dict({})
        self.ai_client = OpenAICompatibleClient(SimpleNamespace(api_key='', base_url='', model='', max_tokens=512,
                                                               temperature=0.2))
        self.ai_ready = ai_ready
        self.batch_result = batch_result
        self.on_run = on_run
        self.seen = {}
        self.applied = []
        self._last_tab_outcome = ''

    def _ai_available(self):
        return self.ai_ready

    def _should_stop(self):
        return self.stop_requested.is_set()

    def apply_config(self, config):
        self.applied.append(config.answer_api_enabled)
        self.config = config

    def process_selected_tabs(self, tabs, on_task_done=None, on_task_skipped=None, on_task_skip_finished=None):
        task = tabs[0]
        self.seen = {'redo': task.get('redo_requested'), 'official': self.config.answer_api_enabled,
                     'client': self.ai_client.client}
        if self.on_run:
            return self.on_run(self, task, on_task_done, on_task_skipped)
        task['session_score'] = 92.5
        on_task_done(task)
        return self.batch_result


def make_session(solver):
    session = McpSessionManager(sink=LogSink())
    session.driver, session.solver = FakeDriver(), solver
    return session


def final(session, job_id, timeout=10):
    deadline = time.monotonic() + timeout
    job = session.jobs.get(job_id)
    while not job.finished and time.monotonic() < deadline:
        time.sleep(0.02)
    return session.jobs.snapshot(job)


COURSE = {'kind': 'course', 'l1_title': 'Reading in detail', 'status': 'done', 'score': 60, '_element': object(),
          '_directory_url': 'https://ucloud.unipus.cn/app/cmgt/resource-detail/1'}


class StartTaskJobTests(unittest.TestCase):
    def setUp(self):
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__, None, None, None)

    def test_course_task_runs_selected_tab_with_redo_flag(self):
        solver = FakeSolver()
        session = make_session(solver)
        session.remember_tasks('t', [dict(COURSE)])
        data = tools_task.start_task_job(session, 't001', redo=True, use_official_api=True, wait_seconds=5)
        self.assertEqual(data['state'], 'done', data)
        result = data['result']
        self.assertEqual((result['outcome'], result['score'], result['answer_source']), ('done', 92.5, 'local'))
        self.assertEqual(solver.seen['redo'], True)
        self.assertNotIn('redo_requested', session.get_task('t001'))
        # 官方答案接口：job 内临时开启，结束还原，不写回配置
        self.assertEqual(solver.seen['official'], True)
        self.assertEqual(solver.applied, [True, False])
        self.assertEqual(session.get_task('t001')['score'], 92.5)

    def test_batch_abort_reports_browser_error(self):
        session = make_session(FakeSolver(batch_result=False))
        session.remember_tasks('t', [dict(COURSE)])
        data = tools_task.start_task_job(session, 't001', wait_seconds=5)
        self.assertEqual((data['state'], data['error_code']), ('failed', 'browser_aborted'))

    def test_local_without_model_is_rejected_up_front(self):
        session = make_session(FakeSolver(ai_ready=False))
        session.remember_tasks('t', [dict(COURSE)])
        with self.assertRaises(McpToolError) as ctx:
            tools_task.start_task_job(session, 't001', answer_source='local')
        self.assertEqual(ctx.exception.code, 'no_local_model')
        with self.assertRaises(McpToolError) as ctx:
            tools_task.start_task_job(session, 't001', answer_source='gpt')
        self.assertEqual(ctx.exception.code, 'bad_argument')

    def test_homework_only_fills_and_submitted_is_rejected(self):
        solver = FakeSolver()
        session = make_session(solver)
        session.remember_tasks('hw', [{'kind': 'homework', 'l1_title': '作业一', '_homework_tab': 'pending'},
                                      {'kind': 'homework', 'l1_title': '作业二', '_homework_tab': 'submitted'}])
        with patch('unipus_helper.homework.answer_homework', return_value='filled') as answer:
            data = tools_task.start_task_job(session, 'hw001', wait_seconds=5)
        answer.assert_called_once()
        self.assertEqual(data['result']['outcome'], 'filled')
        self.assertIn('手动', data['result']['note'])
        self.assertEqual(session.get_task('hw001')['status'], 'doing')
        for task_id, redo in (('hw002', False), ('hw001', True)):
            with self.assertRaises(McpToolError) as ctx:
                tools_task.start_task_job(session, task_id, redo=redo)
            self.assertEqual(ctx.exception.code, 'homework_submitted' if task_id == 'hw002' else 'bad_argument')

    def test_external_answers_flow_through_bridge_and_client_is_restored(self):
        def on_run(solver, task, done, _skipped):
            answer = solver.ai_client.ask('Q: pick one', retry_count=1, stop_requested=solver.stop_requested)
            task['session_score'] = 100 if answer == 'A' else 0
            done(task)
            return True

        solver = FakeSolver(ai_ready=False, on_run=on_run)
        original = solver.ai_client.client
        session = make_session(solver)
        session.remember_tasks('t', [dict(COURSE)])
        data = tools_task.start_task_job(session, 't001', answer_source='external', wait_seconds=5)
        self.assertEqual(data['state'], 'awaiting_answer')
        self.assertIn('Q: pick one', data['request']['prompt'])
        tools_task.submit_answer(session, data['job_id'], data['request']['request_id'], 'A')
        result = final(session, data['job_id'])['result']
        self.assertEqual((result['score'], result['external_answers']), (100, 1))
        self.assertIs(solver.ai_client.client, original)
        self.assertFalse(solver.ai_client.enabled)

    def test_screenshot_may_borrow_browser_only_while_waiting_and_frame_is_restored(self):
        gate = threading.Event()

        def on_run(solver, task, done, _skipped):
            gate.wait(5)  # 模拟 solver 正在操作页面
            solver.ai_client.ask('Q', retry_count=1, stop_requested=solver.stop_requested)
            done(task)
            return True

        session = make_session(FakeSolver(on_run=on_run))
        session.remember_tasks('t', [dict(COURSE)])
        data = tools_task.start_task_job(session, 't001', answer_source='external', wait_seconds=0)
        with self.assertRaises(McpToolError) as ctx:
            with session.browser_op(read_only=True):
                pass
        self.assertEqual(ctx.exception.code, 'busy')
        gate.set()
        deadline = time.monotonic() + 5
        while session.jobs.get(data['job_id']).state != 'awaiting_answer' and time.monotonic() < deadline:
            time.sleep(0.02)
        with patch('unipus_helper.publish.frame.PublishPlayer.reset') as reset:
            with session.browser_op(read_only=True) as driver:
                self.assertIs(driver, session.driver)
            reset.assert_called_once()
        with self.assertRaises(McpToolError) as ctx:
            with session.browser_op():  # 点击/填写类仍然 busy
                pass
        self.assertEqual(ctx.exception.code, 'busy')
        request = tools_task.get_job_status(session, data['job_id'], 0)['request']
        tools_task.submit_answer(session, data['job_id'], request['request_id'], 'A')
        self.assertEqual(final(session, data['job_id'])['state'], 'done')


class OpenTaskTests(unittest.TestCase):
    def test_course_open_and_redo_on_legacy_player(self):
        solver = FakeSolver()
        solver._ensure_active_window = lambda: True
        solver._open_task_for_page_score = lambda task, name, url: ''
        solver._is_publish_page = lambda: False
        solver._prepare_completed_task_redo = lambda: True
        session = make_session(solver)
        session.remember_tasks('t', [dict(COURSE)])
        data = tools_task.open_task(session, 't001', redo=True, wait_seconds=5)
        self.assertEqual((data['state'], data['result']['redo'], data['result']['player']),
                         ('done', 'clicked', 'explorationpc'))
        solver._open_task_for_page_score = lambda task, name, url: '未能在课程目录中打开该任务'
        failed = tools_task.open_task(session, 't001', wait_seconds=5)
        self.assertEqual(failed['error_code'], 'open_failed')

    def test_homework_open_refuses_submitted(self):
        session = make_session(FakeSolver())
        session.remember_tasks('hw', [{'kind': 'homework', 'l1_title': '作业二', '_homework_tab': 'submitted'}])
        data = tools_task.open_task(session, 'hw001', wait_seconds=5)
        self.assertEqual(data['error_code'], 'homework_submitted')


if __name__ == '__main__':
    unittest.main()
