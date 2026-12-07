import unittest
from types import SimpleNamespace

from UnipusAI_Helper import AISolver
from unipus_helper.workbench_controller import WorkbenchController


class WorkbenchQuestionProgressTests(unittest.TestCase):
    def test_task_snapshot_reports_each_question_without_affecting_task_status(self):
        controller = WorkbenchController()
        task = {'id': 'task-1', 'status': 'doing'}
        other_task = {'id': 'task-2', 'status': 'todo'}
        controller._tasks = [task, other_task]
        solver = object.__new__(AISolver)

        def process_tab(*args):
            questions = [SimpleNamespace(number=1, text='First question'),
                         SimpleNamespace(number=2, text='Second question')]
            first_key, second_key = solver._track_questions(questions, '第 1 页')
            solver._track_question(first_key, 'done', '提交已确认')
            solver._track_question(second_key, 'partial', '已验证 9/10 个空')
            live = controller.snapshot()['tasks'][0]
            self.assertEqual([item['status'] for item in live['questionDetails']], ['done', 'partial'])
            live['questionDetails'][0]['status'] = 'pending'
            return 'error'

        solver._process_selected_tab = process_tab
        self.assertEqual(solver._run_tracked_tab(task, 0, 2, '', ''), 'error')
        first_task, second_task = controller.snapshot()['tasks']
        self.assertEqual(first_task['status'], 'doing')
        self.assertEqual(first_task['questionDetails'][0]['status'], 'done')
        self.assertIn('未读取', first_task['questionCoverage'])
        self.assertEqual(second_task['questionDetails'], [])
        self.assertIsNone(solver._question_progress)


if __name__ == '__main__':
    unittest.main()
