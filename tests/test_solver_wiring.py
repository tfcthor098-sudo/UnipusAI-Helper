"""AISolver 的 mixin 接线护栏（整理方案 02 的 A）。

- 方法体里按全局名写了 ``AISolver.xxx`` 的模块，导入后模块里的 ``AISolver`` 必须就是这个类：
  漏了 ``AISolver = None`` 占位会 NameError，加了占位却没登记进 ``solver/solver.py`` 末尾的赋值列表
  会是 None，两种情况都只在真实运行到那条路径时才报错。
- 已加载的 ``unipus_helper`` 模块里不能留着值为 None 的 ``AISolver`` 占位。
- ``AISolver`` 和各 mixin 之间不能有同名属性：按 MRO 只有排在前面的生效，另一份会悄悄变成死代码。
- ``scripts/solver_method_map.py`` 列出的方法与运行时的类一致。
- 测试桩 ``solver_stub()`` 的 ``REAL_METHODS`` 名单里的方法经 ``self`` 调用时走真实实现（方案 02 的 B'）。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import io
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock

import UnipusAI_Helper  # 导入整个应用，保证 solver.py 末尾的赋值已经执行
from unipus_helper.solver import AISolver
from test_task_safety import REAL_METHODS, solver_stub

PACKAGE_DIR = pathlib.Path(__file__).resolve().parents[1] / 'unipus_helper'
DEFINING_MODULE = 'unipus_helper.solver.solver'


def _module_name(path: pathlib.Path) -> str:
    parts = path.relative_to(PACKAGE_DIR.parent).with_suffix('').parts
    return '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)


def modules_using_aisolver_name() -> list[str]:
    """源码里出现 ``AISolver.xxx`` 属性访问的模块（按 AST 判断，注释和字符串不算）。"""
    found = []
    for path in sorted(PACKAGE_DIR.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        if any(isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
               and node.value.id == 'AISolver' for node in ast.walk(tree)):
            found.append(_module_name(path))
    return [name for name in found if name != DEFINING_MODULE]


class SolverWiringTests(unittest.TestCase):
    def test_modules_calling_aisolver_by_name_see_the_class(self):
        modules = modules_using_aisolver_name()
        self.assertIn('unipus_helper.solver.page_flow', modules)  # 扫描本身没有失效
        for name in modules:
            with self.subTest(module=name):
                module = importlib.import_module(name)
                self.assertIs(
                    getattr(module, 'AISolver', None), AISolver,
                    f'{name} 里写了 AISolver.xxx：模块顶层要有 AISolver = None 占位，'
                    f'并把模块加进 solver/solver.py 末尾的赋值列表；或者改用 self.xxx')

    def test_no_loaded_module_keeps_a_none_placeholder(self):
        placeholders = [name for name, module in list(sys.modules.items())
                        if name.startswith('unipus_helper') and module is not None
                        and 'AISolver' in vars(module)]
        self.assertIn('unipus_helper.solver.task_flow', placeholders)
        for name in placeholders:
            with self.subTest(module=name):
                self.assertIs(vars(sys.modules[name])['AISolver'], AISolver,
                              f'{name} 的 AISolver 占位没有被 solver/solver.py 赋值')

    def test_mixins_do_not_shadow_each_other(self):
        owners: dict[str, list[str]] = {}
        for cls in AISolver.__mro__[:-1]:
            for attr in vars(cls):
                if not (attr.startswith('__') and attr.endswith('__')):
                    owners.setdefault(attr, []).append(cls.__name__)
        shadowed = {attr: classes for attr, classes in owners.items() if len(classes) > 1}
        self.assertEqual(shadowed, {}, '这些名字在多个类里都有定义，按 MRO 只有第一个生效')


class SolverStubRealMethodsTests(unittest.TestCase):
    """test_task_safety.solver_stub() 的 REAL_METHODS：名单里的方法经 self 调用时走真实实现（方案 02 的 B'）。"""

    def test_listed_names_are_aisolver_methods(self):
        for name in REAL_METHODS:
            with self.subTest(method=name):
                self.assertTrue(callable(getattr(AISolver, name, None)))

    def test_listed_methods_run_real_code_through_self(self):
        solver = solver_stub()
        solver._last_tab_outcome = 'skipped'
        self.assertEqual(solver._tab_failure_status(), 'skipped_no_answer')
        question = UnipusAI_Helper.Question(1, 'Why did prices rise?', UnipusAI_Helper.QuestionType.TEXT,
                                            None, inputs=[object()])
        question.whole_text_answer = True
        self.assertEqual(solver._ensure_writing_length(question, 'Costs rose.', ''), 'Costs rose.')
        solver._ensure_writing_length.assert_called_once_with(question, 'Costs rose.', '')

    def test_single_test_can_still_fake_a_listed_method(self):
        solver = solver_stub()
        solver._tab_failure_status.side_effect = None
        solver._tab_failure_status.return_value = 'auth_failed'
        self.assertEqual(solver._tab_failure_status(), 'auth_failed')

    def test_unlisted_methods_are_still_swallowed_by_the_mock(self):
        # 对照：没登记的方法照旧被 MagicMock 接住，真实逻辑不执行。
        self.assertIsInstance(solver_stub()._harvest_vocabulary(), MagicMock)


def _load_method_map_script():
    path = PACKAGE_DIR.parent / 'scripts' / 'solver_method_map.py'
    spec = importlib.util.spec_from_file_location('solver_method_map', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SolverMethodMapScriptTests(unittest.TestCase):
    """scripts/solver_method_map.py 只读源码，这里拿运行时的类核对它没有漏方法、没有标错类。"""

    def setUp(self):
        self.script = _load_method_map_script()

    def test_static_map_matches_runtime_classes(self):
        static = {(name, cls) for name, _, cls in self.script.method_map()}
        runtime = {(name, cls.__name__) for cls in AISolver.__mro__[:-1]
                   for name, value in vars(cls).items()
                   if isinstance(value, (types.FunctionType, staticmethod, classmethod, property))}
        self.assertEqual(static, runtime)

    def test_filter_prints_file_and_line(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(self.script.main(['_ensure_writing_length']), 0)
        line, = output.getvalue().splitlines()
        self.assertRegex(line, r'^_ensure_writing_length\s+unipus_helper/solver/reading_context\.py:\d+'
                               r'\s+ReadingContextMixin$')


if __name__ == '__main__':
    unittest.main()
