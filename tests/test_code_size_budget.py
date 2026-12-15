"""代码体量预算护栏（规则见 AGENTS.md「代码体量与拆分」，预算表 scripts/size_budget.json）。

- 没登记的文件不超过 file_limit（1000）行，没登记的函数不超过 function_limit（150）行；
- 已超标的文件 / 函数登记在预算表里，不能超过各自的上限，并且必须写 reason；
- 上限只收不放：拆小以后登记的上限要跟着调低，回到默认上限以内就删掉那一条。

扫描和核对逻辑在 scripts/size_report.py，这里既用真实仓库跑一遍，也用构造的数据核对规则本身。
"""
from __future__ import annotations

import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_size_report():
    path = ROOT / 'scripts' / 'size_report.py'
    spec = importlib.util.spec_from_file_location('size_report', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


size_report = _load_size_report()


def _budget(files=None, functions=None):
    return {'file_limit': 1000, 'file_max_slack': 200, 'function_limit': 150,
            'function_max_slack': 60, 'files': files or {}, 'functions': functions or {}}


class RepositoryBudgetTests(unittest.TestCase):
    """真实仓库必须在预算内；失败信息里的每一条都写了该怎么处理。"""

    @classmethod
    def setUpClass(cls):
        cls.budget = size_report.load_budget()
        cls.file_sizes, cls.func_sizes = size_report.scan()

    def test_scan_covers_production_code_but_not_tests(self):
        self.assertIn('unipus_helper/solver/page_flow.py', self.file_sizes)  # 扫描本身没有失效
        self.assertIn('UnipusAI_Helper.py', self.file_sizes)
        self.assertIn('scripts/size_report.py', self.file_sizes)
        self.assertFalse([path for path in self.file_sizes if path.startswith('tests/')])
        self.assertIn('unipus_helper/solver/task_flow.py::TaskFlowMixin.process_selected_tabs',
                      self.func_sizes)

    def test_repository_is_within_budget(self):
        problems = size_report.check(self.budget, self.file_sizes, self.func_sizes)
        self.assertEqual(problems, [], '\n' + '\n'.join(problems))

    def test_budget_defaults(self):
        self.assertEqual(self.budget['file_limit'], 1000)
        self.assertEqual(self.budget['function_limit'], 150)


class BudgetRuleTests(unittest.TestCase):
    """核对规则本身：超标、登记、调高、拆小后收紧、删条目。"""

    def test_unregistered_file_over_default_limit_fails(self):
        problems = size_report.check(_budget(), {'a.py': 1001}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('a.py 有 1001 行，超过默认上限 1000 行', problems[0])
        self.assertIn('docs/SPLITTING.md', problems[0])

    def test_file_at_default_limit_passes(self):
        self.assertEqual(size_report.check(_budget(), {'a.py': 1000}, {}), [])

    def test_registered_file_within_its_limit_passes(self):
        budget = _budget(files={'a.py': {'limit': 1300, 'reason': '存量'}})
        self.assertEqual(size_report.check(budget, {'a.py': 1250}, {}), [])

    def test_registered_file_over_its_limit_fails(self):
        budget = _budget(files={'a.py': {'limit': 1300, 'reason': '存量'}})
        problems = size_report.check(budget, {'a.py': 1301}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('超过登记上限 1300 行', problems[0])

    def test_entry_without_reason_fails(self):
        budget = _budget(files={'a.py': {'limit': 1300, 'reason': ' '}})
        problems = size_report.check(budget, {'a.py': 1250}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('没写 reason', problems[0])

    def test_limit_must_shrink_after_file_gets_smaller(self):
        budget = _budget(files={'a.py': {'limit': 1500, 'reason': '存量'}})
        self.assertEqual(size_report.check(budget, {'a.py': 1300}, {}), [])  # 余量正好 200
        problems = size_report.check(budget, {'a.py': 1299}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('调低到不超过 1499 行', problems[0])

    def test_entry_back_under_default_limit_must_be_removed(self):
        budget = _budget(files={'a.py': {'limit': 1100, 'reason': '存量'}})
        problems = size_report.check(budget, {'a.py': 990}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('从预算表里删掉这条', problems[0])

    def test_entry_for_missing_file_must_be_removed(self):
        budget = _budget(files={'gone.py': {'limit': 1100, 'reason': '存量'}})
        problems = size_report.check(budget, {'a.py': 10}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn('已经不存在', problems[0])

    def test_function_rules_use_function_limits(self):
        key = 'a.py::A.run'
        self.assertIn('超过默认上限 150 行', size_report.check(_budget(), {}, {key: 151})[0])
        budget = _budget(functions={key: {'limit': 250, 'reason': '存量'}})
        self.assertEqual(size_report.check(budget, {}, {key: 190}), [])  # 余量正好 60
        self.assertIn('调低到不超过 249 行', size_report.check(budget, {}, {key: 189})[0])
        self.assertIn('超过登记上限 250 行', size_report.check(budget, {}, {key: 251})[0])


class ScanTests(unittest.TestCase):
    def test_function_lengths_use_qualified_names(self):
        source = ('def top():\n'
                  '    def inner():\n'
                  '        return 1\n'
                  '    return inner\n'
                  '\n'
                  'class A:\n'
                  '    async def run(self):\n'
                  '        pass\n'
                  '\n'
                  'class B:\n'
                  '    def run(self):\n'
                  '        x = 1\n'
                  '        return x\n')
        self.assertEqual(size_report.function_lengths(source),
                         {'top': 4, 'top.inner': 2, 'A.run': 2, 'B.run': 3})

    def test_scan_skips_tests_and_root_debug_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for rel, text in {'UnipusAI_Helper.py': 'x = 1\n',
                              'unipus_helper/sub/mod.py': 'def f():\n    pass\n',
                              'scripts/tool.py': 'y = 2\nz = 3\n',
                              'tests/test_x.py': 'pass\n',
                              'headless_debug.py': 'pass\n'}.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding='utf-8', newline='\n')
            file_sizes, func_sizes = size_report.scan(root)
        self.assertEqual(file_sizes, {'UnipusAI_Helper.py': 1, 'scripts/tool.py': 2,
                                      'unipus_helper/sub/mod.py': 2})
        self.assertEqual(func_sizes, {'unipus_helper/sub/mod.py::f': 2})


if __name__ == '__main__':
    unittest.main()
