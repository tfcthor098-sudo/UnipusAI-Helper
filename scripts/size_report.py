"""代码体量预算：扫描文件与函数行数，核对预算表，并列出拆分候选。

预算表在同目录的 ``size_budget.json``：
- 没登记的文件不超过 ``file_limit`` 行，没登记的函数不超过 ``function_limit`` 行；
- 已经超标的文件 / 函数登记在 ``files`` / ``functions`` 里，各有单独的 ``limit`` 和必填的 ``reason``；
- 上限只收不放：实际行数比登记上限少出 ``*_max_slack`` 行以上，或已经回到默认上限以内，就要调低或删掉这条。

``tests/test_code_size_budget.py`` 调用这里的 ``check()``，全量单测时自动核对。超预算时怎么办见
AGENTS.md「代码体量与拆分」，拆分流程见 docs/SPLITTING.md。

用法（在仓库任意目录）：
    python scripts/size_report.py              # 预算核对 + 拆分候选（行数 × 近 30 天修改次数）
    python scripts/size_report.py --days 14    # 改统计窗口
    python scripts/size_report.py --check      # 只做预算核对，有问题时返回 1
"""
from __future__ import annotations

import argparse
import ast
import json
import pathlib
import subprocess
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parents[1]
BUDGET_PATH = ROOT / 'scripts' / 'size_budget.json'
# 只管生产代码和脚本；tests/ 和根目录的本地调试脚本（headless_*.py 等）不在范围内。
SCAN_TARGETS = ('UnipusAI_Helper.py', 'unipus_helper', 'scripts')
HOW_TO_FIX = ('按 AGENTS.md「代码体量与拆分」处理：当次改动可以先在 scripts/size_budget.json '
              '登记或调高上限并写明 reason、交付时报告；拆分另起提交，流程见 docs/SPLITTING.md')


def source_files(root: pathlib.Path = ROOT) -> list[pathlib.Path]:
    files = []
    for target in SCAN_TARGETS:
        path = root / target
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(p for p in path.rglob('*.py') if '__pycache__' not in p.parts)
    return sorted(files)


def function_lengths(source: str) -> dict[str, int]:
    """返回 {限定名: 行数}，限定名形如 ``Class.method``、``outer.inner``；同名定义取最长的一个。"""
    lengths: dict[str, int] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                lengths[name] = max(lengths.get(name, 0), child.end_lineno - child.lineno + 1)
                visit(child, name + '.')
            elif isinstance(child, ast.ClassDef):
                visit(child, f'{prefix}{child.name}.')
            else:
                visit(child, prefix)

    visit(ast.parse(source), '')
    return lengths


def scan(root: pathlib.Path = ROOT) -> tuple[dict[str, int], dict[str, int]]:
    """返回 (文件行数, 函数行数)。文件键是相对仓库根的 posix 路径，函数键是 ``路径::限定名``。"""
    file_sizes: dict[str, int] = {}
    func_sizes: dict[str, int] = {}
    for path in source_files(root):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding='utf-8')
        file_sizes[rel] = len(text.splitlines())
        for name, length in function_lengths(text).items():
            func_sizes[f'{rel}::{name}'] = length
    return file_sizes, func_sizes


def load_budget(path: pathlib.Path = BUDGET_PATH) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def _check_kind(kind: str, unit: str, sizes: dict[str, int], entries: dict, default: int,
                max_slack: int) -> list[str]:
    problems = []
    for key, size in sorted(sizes.items()):
        if key in entries:
            limit = entries[key]['limit']
            if size > limit:
                problems.append(f'{kind} {key} 有 {size} 行，超过登记上限 {limit} 行。{HOW_TO_FIX}')
        elif size > default:
            problems.append(f'{kind} {key} 有 {size} 行，超过默认上限 {default} 行。{HOW_TO_FIX}')
    for key, entry in sorted(entries.items()):
        if not str(entry.get('reason', '')).strip():
            problems.append(f'预算表里 {kind} {key} 没写 reason：登记或调高上限都要写明原因')
        if key not in sizes:
            problems.append(f'预算表里的 {kind} {key} 已经不存在（改名或拆走了），删掉这条或改成新{unit}')
            continue
        size, limit = sizes[key], entry['limit']
        if size <= default:
            problems.append(f'{kind} {key} 已降到 {size} 行，回到默认上限 {default} 行以内，'
                            f'从预算表里删掉这条')
        elif limit - size > max_slack:
            problems.append(f'{kind} {key} 实际 {size} 行，登记上限 {limit} 行，余量超过 {max_slack} 行：'
                            f'上限只收不放，调低到不超过 {size + max_slack} 行')
    return problems


def check(budget: dict, file_sizes: dict[str, int], func_sizes: dict[str, int]) -> list[str]:
    """按预算表核对，返回问题列表（每条是一句完整说明）；空列表表示全部在预算内。"""
    return (_check_kind('文件', '路径', file_sizes, budget.get('files', {}),
                        budget['file_limit'], budget['file_max_slack'])
            + _check_kind('函数', '限定名', func_sizes, budget.get('functions', {}),
                          budget['function_limit'], budget['function_max_slack']))


def commit_counts(days: int, root: pathlib.Path = ROOT) -> Counter | None:
    """近 ``days`` 天每个文件被多少个提交改过；没有 git 时返回 None。"""
    try:
        output = subprocess.run(
            ['git', 'log', f'--since={days} days ago', '--name-only', '--format=', '--', *SCAN_TARGETS],
            cwd=root, capture_output=True, text=True, encoding='utf-8', check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return Counter(line.strip() for line in output.splitlines() if line.strip())


def report(days: int, top: int) -> int:
    budget = load_budget()
    file_sizes, func_sizes = scan()
    problems = check(budget, file_sizes, func_sizes)
    print('== 预算核对 ==')
    print('\n'.join(f'- {p}' for p in problems) if problems else '全部在预算内。')

    counts = commit_counts(days)
    longest: dict[str, tuple[int, str]] = {}
    for key, length in func_sizes.items():
        rel, name = key.split('::', 1)
        if length > longest.get(rel, (0, ''))[0]:
            longest[rel] = (length, name)
    files = budget.get('files', {})

    def heat(rel: str) -> tuple[int, int]:
        changes = counts.get(rel, 0) if counts is not None else 0
        return file_sizes[rel] * changes, file_sizes[rel]

    print(f'\n== 拆分候选（行数 × 近 {days} 天修改次数，前 {top} 个）==')
    if counts is None:
        print('（没找到 git，只按行数排序）')
    print(f'{"行数":>6} {"上限":>6} {"余量":>6} {"修改":>4}  文件  [最长函数]')
    for rel in sorted(file_sizes, key=heat, reverse=True)[:top]:
        limit = files.get(rel, {}).get('limit', budget['file_limit'])
        changes = '-' if counts is None else counts.get(rel, 0)
        length, name = longest.get(rel, (0, ''))
        print(f'{file_sizes[rel]:>6} {limit:>6} {limit - file_sizes[rel]:>6} {changes:>4}  {rel}'
              + (f'  [{name} {length} 行]' if name else ''))

    near = budget['function_limit'] * 2 // 3
    print(f'\n== {near} 行以上的函数 ==')
    funcs = budget.get('functions', {})
    for key, length in sorted(func_sizes.items(), key=lambda item: -item[1]):
        if length < near:
            break
        limit = funcs.get(key, {}).get('limit', budget['function_limit'])
        print(f'{length:>6} / {limit:<4} {key}')
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description='代码体量预算核对与拆分候选')
    parser.add_argument('--check', action='store_true', help='只做预算核对，有问题时返回 1')
    parser.add_argument('--days', type=int, default=30, help='统计修改次数的天数（默认 30）')
    parser.add_argument('--top', type=int, default=15, help='列出多少个拆分候选（默认 15）')
    args = parser.parse_args(argv)
    if args.check:
        problems = check(load_budget(), *scan())
        print('\n'.join(problems) if problems else '全部在预算内。')
        return 1 if problems else 0
    return report(args.days, args.top)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
