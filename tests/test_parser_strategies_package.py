"""parser_strategies 拆成包后的护栏（整理方案 01 的 4.4）。"""
import ast
import importlib
import pathlib
import unittest

import unipus_helper.parser_strategies as parser_strategies

PACKAGE_DIR = pathlib.Path(parser_strategies.__file__).resolve().parent


def submodules():
    return sorted(f for f in PACKAGE_DIR.glob('*.py') if f.name != '__init__.py')


def defined_classes(path):
    return [n.name for n in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(n, ast.ClassDef)]


class ParserStrategiesPackageTests(unittest.TestCase):
    def test_every_strategy_is_exported_from_package_root(self):
        # 原来的 from unipus_helper.parser_strategies import XxxStrategy 必须继续可用，拿到的是同一个类。
        seen = {}
        for path in submodules():
            module = importlib.import_module(f'unipus_helper.parser_strategies.{path.stem}')
            for name in defined_classes(path):
                with self.subTest(strategy=name):
                    self.assertNotIn(name, seen, f'{name} 在 {seen.get(name)} 和 {path.name} 里重复定义')
                    seen[name] = path.name
                    self.assertIs(getattr(parser_strategies, name, None), getattr(module, name))
                    self.assertIn(name, parser_strategies.__all__)
        self.assertEqual(sorted(seen), sorted(parser_strategies.__all__))

    def test_submodules_do_not_import_from_package_root(self):
        # 子模块从包根取名字时，包可能才初始化一半；互相引用要直接导入兄弟模块。
        for path in submodules():
            modules = {n.module for n in ast.walk(ast.parse(path.read_text(encoding='utf-8')))
                       if isinstance(n, ast.ImportFrom)}
            with self.subTest(module=path.name):
                self.assertNotIn('unipus_helper.parser_strategies', modules)


if __name__ == '__main__':
    unittest.main()
