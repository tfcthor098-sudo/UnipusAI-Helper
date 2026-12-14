"""把工作区里已跟踪文本文件的 CRLF 换成 LF，配合 .gitattributes 的 ``eol=lf``。

只改工作区，不改索引内容和提交（索引本来就是 LF）。有未提交改动的文件一律跳过，留给改它的人处理。
拉到 .gitattributes 之后，旧工作副本里的文件不会自动变成 LF，跑一次本脚本即可。

用法（在仓库任意目录）：
    python scripts/normalize_eol.py --dry-run   # 只列出会转换和会跳过的文件
    python scripts/normalize_eol.py
"""
from __future__ import annotations

import os
import subprocess
import sys


def _git(*args: str) -> bytes:
    return subprocess.run(['git', *args], capture_output=True, check=True).stdout


def _names(output: bytes) -> set[bytes]:
    return {name for name in output.split(b'\0') if name}


def main(argv: list[str]) -> int:
    dry_run = '--dry-run' in argv
    os.chdir(_git('rev-parse', '--show-toplevel').decode('utf-8').strip())
    dirty = (_names(_git('diff', '--name-only', '-z'))
             | _names(_git('diff', '--cached', '--name-only', '-z')))
    converted, skipped = [], []
    for entry in _git('ls-files', '--eol', '-z').split(b'\0'):
        if not entry:
            continue
        info, _, path = entry.partition(b'\t')
        index_eol, work_eol = info.split()[:2]
        if index_eol != b'i/lf' or work_eol not in (b'w/crlf', b'w/mixed'):
            continue
        name = path.decode('utf-8')
        if path in dirty:
            skipped.append(name)
            continue
        if not dry_run:
            with open(name, 'rb') as handle:
                data = handle.read()
            with open(name, 'wb') as handle:
                handle.write(data.replace(b'\r\n', b'\n'))
        converted.append(name)
    if converted and not dry_run:
        # 文件变短后索引里缓存的大小对不上，git status 会把它们误报成「已修改」（diff 为空）。
        # 这些文件转换前没有未提交改动、转换后内容与索引一致，重新 add 只刷新缓存，不改索引内容。
        subprocess.run(['git', 'add', '--pathspec-from-file=-', '--pathspec-file-nul'],
                       input=b'\0'.join(name.encode('utf-8') for name in converted),
                       capture_output=True, check=True)
    action = '将转换' if dry_run else '已转换'
    print(f'{action} {len(converted)} 个文件为 LF')
    for name in skipped:
        print(f'跳过（有未提交改动）: {name}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
