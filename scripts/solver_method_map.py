"""列出 AISolver（本体 + 各 mixin）的方法定义在哪个文件哪一行。

mixin 里的 ``self.xxx()`` 可能定义在 ``unipus_helper/solver/`` 下的任何一个文件里，IDE 往往跳不过去。
这里直接读源码（不导入应用，秒出结果），输出「方法名  文件:行号  类名」。

用法（在仓库任意目录）：
    python scripts/solver_method_map.py                 # 全部方法
    python scripts/solver_method_map.py writing tab_    # 名字里含任一片段的方法
"""
from __future__ import annotations

import ast
import pathlib
import sys

SOLVER_DIR = pathlib.Path(__file__).resolve().parents[1] / 'unipus_helper' / 'solver'


def _solver_class_names() -> list[str]:
    """AISolver 本体加上它的基类（按 solver.py 里的继承顺序）。"""
    tree = ast.parse((SOLVER_DIR / 'solver.py').read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == 'AISolver':
            return ['AISolver', *(ast.unparse(base) for base in node.bases)]
    raise SystemExit('solver/solver.py 里没找到 AISolver')


def method_map() -> list[tuple[str, str, str]]:
    """返回 [(方法名, 相对路径:行号, 类名)]，按方法名排序。"""
    wanted = set(_solver_class_names())
    rows = []
    for path in sorted(SOLVER_DIR.glob('*.py')):
        location = path.relative_to(SOLVER_DIR.parents[1]).as_posix()
        for node in ast.parse(path.read_text(encoding='utf-8')).body:
            if isinstance(node, ast.ClassDef) and node.name in wanted:
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        rows.append((item.name, f'{location}:{item.lineno}', node.name))
    return sorted(rows)


def main(argv: list[str]) -> int:
    rows = [row for row in method_map() if not argv or any(part in row[0] for part in argv)]
    width = max((len(name) for name, _, _ in rows), default=0)
    for name, location, cls in rows:
        print(f'{name:<{width}}  {location}  {cls}')
    if not rows:
        print('没有匹配的方法')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
