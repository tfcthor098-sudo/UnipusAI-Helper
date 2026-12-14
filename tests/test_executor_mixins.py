"""AnswerExecutor 按题型拆成 mixin 后的接线护栏（整理方案 01 的 4.3）。"""
import ast
import pathlib
import unittest

from unipus_helper.answer_executor import AnswerExecutor

EXECUTOR_DIR = pathlib.Path(__file__).resolve().parents[1] / 'unipus_helper' / 'executor'


def mixin_modules():
    return sorted(f for f in EXECUTOR_DIR.glob('*.py') if f.name != '__init__.py')


class ExecutorMixinWiringTests(unittest.TestCase):
    def test_mixins_do_not_shadow_each_other(self):
        # 本体和各 mixin 之间同名的方法或常量，按 MRO 只有排在前面的生效。
        owners = {}
        for cls in AnswerExecutor.__mro__[:-1]:
            for name in vars(cls):
                if not (name.startswith('__') and name.endswith('__')):
                    owners.setdefault(name, []).append(cls.__name__)
        self.assertEqual({k: v for k, v in owners.items() if len(v) > 1}, {})

    def test_every_mixin_is_a_base_of_answer_executor(self):
        defined = set()
        for path in mixin_modules():
            tree = ast.parse(path.read_text(encoding='utf-8'))
            defined |= {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
        self.assertTrue(defined)
        self.assertEqual(defined, {cls.__name__ for cls in AnswerExecutor.__bases__})

    def test_mixin_modules_do_not_name_answer_executor(self):
        # mixin 模块不能导入 answer_executor（循环导入），方法体里写 AnswerExecutor.xxx 会在运行到时 NameError。
        for path in mixin_modules():
            tree = ast.parse(path.read_text(encoding='utf-8'))
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            with self.subTest(module=path.name):
                self.assertFalse('AnswerExecutor' in names, f'{path.name} 里写了 AnswerExecutor，请改用 self/cls 或本 mixin 的类名')
                self.assertNotIn('unipus_helper.answer_executor', modules)


if __name__ == '__main__':
    unittest.main()
