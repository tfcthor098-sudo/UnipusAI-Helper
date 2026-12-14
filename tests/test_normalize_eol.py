"""scripts/normalize_eol.py：只把没有未提交改动的已跟踪文本文件转成 LF，转换后 git status 干净。"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'scripts' / 'normalize_eol.py'
PNG = b'\x89PNG\r\n\x1a\n\0\r\n'


@unittest.skipUnless(shutil.which('git'), '需要 git')
class NormalizeEolTests(unittest.TestCase):
    def setUp(self):
        self.repo = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git('init', '-q')
        for key, value in (('user.name', 'test'), ('user.email', 'test@example.com'),
                           ('core.autocrlf', 'true')):
            self.git('config', key, value)
        self.write('.gitattributes', b'* text=auto eol=lf\n')
        self.write('clean.py', b'a = 1\nb = 2\n')
        self.write('edited.py', b'x = 1\n')
        self.write('image.png', PNG)
        self.git('add', '.')
        self.git('commit', '-qm', 'init')
        # 模拟 Windows 上 checkout 出来的 CRLF 工作区，edited.py 另有未提交改动。
        self.write('clean.py', b'a = 1\r\nb = 2\r\n')
        self.write('edited.py', b'x = 1\r\ny = 2\r\n')

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, capture_output=True,
                              check=True).stdout.decode('utf-8')

    def write(self, name, data):
        (self.repo / name).write_bytes(data)

    def read(self, name):
        return (self.repo / name).read_bytes()

    def run_script(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, capture_output=True,
                                check=True, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        return result.stdout.decode('utf-8')

    def test_converts_clean_files_and_skips_edited_ones(self):
        output = self.run_script()
        self.assertIn('已转换 1 个文件为 LF', output)
        self.assertIn('跳过（有未提交改动）: edited.py', output)
        self.assertEqual(self.read('clean.py'), b'a = 1\nb = 2\n')
        self.assertEqual(self.read('edited.py'), b'x = 1\r\ny = 2\r\n')
        self.assertEqual(self.read('image.png'), PNG)
        # 只剩真正有改动的文件，转换过的文件不再被误报成「已修改」，暂存区也是空的。
        self.assertEqual(self.git('status', '--porcelain'), ' M edited.py\n')

    def test_dry_run_changes_nothing(self):
        output = self.run_script('--dry-run')
        self.assertIn('将转换 1 个文件为 LF', output)
        self.assertEqual(self.read('clean.py'), b'a = 1\r\nb = 2\r\n')


if __name__ == '__main__':
    unittest.main()
