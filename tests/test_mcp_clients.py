"""MCP 接入页逻辑：定位源码/解释器、读写客户端 mcp_config.json，全部在临时目录里进行。"""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from unipus_helper import mcp_clients
from unipus_helper.mcp_clients import SERVER_NAME, McpConfigError


def _make_project(base: Path) -> Path:
    root = base / 'proj'
    (root / 'unipus_helper' / 'mcp').mkdir(parents=True)
    (root / 'unipus_helper' / 'mcp' / '__main__.py').write_text('', encoding='utf-8')
    (root / '.venv' / 'Scripts').mkdir(parents=True)
    (root / '.venv' / 'Scripts' / 'python.exe').write_text('', encoding='utf-8')
    return root


class SourceLocationTests(unittest.TestCase):
    def test_source_mode_root_is_package_parent(self):
        self.assertEqual(mcp_clients.find_source_root(), mcp_clients.PACKAGE_ROOT.parent)

    def test_frozen_exe_inside_dist_finds_project_and_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_project(Path(tmp))
            exe_dir = root / 'dist' / 'UnipusAI-Helper-Redo-FastStartup'
            exe_dir.mkdir(parents=True)
            found = mcp_clients.find_source_root(exe_dir)
            self.assertEqual(found, root.resolve())
            self.assertEqual(mcp_clients.find_python(found, frozen=True), found / '.venv' / 'Scripts' / 'python.exe')

    def test_frozen_without_source_or_venv_reports_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(mcp_clients.find_source_root(Path(tmp)))
            self.assertIsNone(mcp_clients.find_python(Path(tmp), frozen=True))

    def test_mcp_installed_reads_venv_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_project(Path(tmp))
            python = root / '.venv' / 'Scripts' / 'python.exe'
            self.assertFalse(mcp_clients.mcp_installed(python, frozen=True))
            pkg = root / '.venv' / 'Lib' / 'site-packages' / 'mcp'
            pkg.mkdir(parents=True)
            (pkg / '__init__.py').write_text('', encoding='utf-8')
            self.assertTrue(mcp_clients.mcp_installed(python, frozen=True))

    def test_entry_uses_pythonpath_because_antigravity_has_no_cwd(self):
        entry = mcp_clients.build_entry(Path('C:/p/python.exe'), Path('C:/proj'), Path('C:/proj/dist/config.json'))
        self.assertEqual(entry['args'][:4], ['-m', 'unipus_helper.mcp', '--transport', 'stdio'])
        self.assertEqual(entry['args'][4:], ['--config', str(Path('C:/proj/dist/config.json'))])
        self.assertEqual(entry['env']['PYTHONPATH'], str(Path('C:/proj')))
        self.assertNotIn('cwd', entry)
        self.assertNotIn('--config', mcp_clients.build_entry(Path('p'), Path('r'))['args'])


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / '.gemini' / 'config' / 'mcp_config.json'
        self.entry = {'command': 'py', 'args': ['-m', 'x'], 'env': {}}

    def _read(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def test_missing_and_empty_file_are_empty_config(self):
        self.assertEqual(mcp_clients.read_config(self.path), {})
        self.path.parent.mkdir(parents=True)
        self.path.write_text('  \n', encoding='utf-8')
        self.assertEqual(mcp_clients.read_config(self.path), {})
        result = mcp_clients.install_entry(self.path, self.entry)
        self.assertEqual(result, {'changed': True, 'backup': ''})  # 空文件不留备份
        self.assertEqual(self._read(), {'mcpServers': {SERVER_NAME: self.entry}})

    def test_install_keeps_other_servers_and_top_level_keys_and_backs_up(self):
        self.path.parent.mkdir(parents=True)
        original = {'mcpServers': {'other': {'url': 'http://x/mcp'}}, 'extra': 1}
        self.path.write_text(json.dumps(original), encoding='utf-8')
        result = mcp_clients.install_entry(self.path, self.entry)
        data = self._read()
        self.assertEqual(data['mcpServers']['other'], {'url': 'http://x/mcp'})
        self.assertEqual(data['extra'], 1)
        self.assertEqual(data['mcpServers'][SERVER_NAME], self.entry)
        self.assertTrue(result['backup'])
        self.assertEqual(json.loads(Path(result['backup']).read_text(encoding='utf-8')), original)
        self.assertNotIn(b'\r\n', self.path.read_bytes())

    def test_install_same_entry_twice_does_not_rewrite(self):
        mcp_clients.install_entry(self.path, self.entry)
        before = self.path.stat().st_mtime_ns
        self.assertEqual(mcp_clients.install_entry(self.path, self.entry), {'changed': False, 'backup': ''})
        self.assertEqual(self.path.stat().st_mtime_ns, before)
        self.assertEqual(list(self.path.parent.glob('*.bak-*')), [])

    def test_broken_json_is_never_overwritten(self):
        self.path.parent.mkdir(parents=True)
        for text in ('{"mcpServers": ', '[1, 2]', '{"mcpServers": []}'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding='utf-8')
                with self.assertRaises(McpConfigError):
                    mcp_clients.install_entry(self.path, self.entry)
                self.assertEqual(self.path.read_text(encoding='utf-8'), text)

    def test_remove_only_drops_our_entry(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({'mcpServers': {'other': {}, SERVER_NAME: self.entry}}), encoding='utf-8')
        self.assertTrue(mcp_clients.remove_entry(self.path)['changed'])
        self.assertEqual(self._read(), {'mcpServers': {'other': {}}})
        self.assertFalse(mcp_clients.remove_entry(self.path)['changed'])

    def test_backups_are_capped(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text('{}', encoding='utf-8')
        for index in range(8):
            (self.path.parent / f'mcp_config.json.bak-2026010{index}-000000').write_text('{}', encoding='utf-8')
        mcp_clients.install_entry(self.path, self.entry)
        self.assertEqual(len(list(self.path.parent.glob('mcp_config.json.bak-*'))), mcp_clients.BACKUP_KEEP)


class InspectAndApplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'mcp_config.json'
        spec = replace(mcp_clients.CLIENTS['antigravity-cli'], config_path=lambda: self.path, detect=lambda: None)
        patcher = mock.patch.dict(mcp_clients.CLIENTS, {'antigravity-cli': spec})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_install_then_inspect_ok_then_stale_then_remove(self):
        self.assertEqual(mcp_clients.inspect('antigravity-cli')['state'], 'absent')
        result = mcp_clients.apply('antigravity-cli', 'install')
        self.assertTrue(result['ok'], result)
        status = mcp_clients.inspect('antigravity-cli')
        self.assertEqual(status['state'], 'ok')
        self.assertEqual(json.loads(status['snippet'])['mcpServers'][SERVER_NAME],
                         json.loads(self.path.read_text(encoding='utf-8'))['mcpServers'][SERVER_NAME])
        data = json.loads(self.path.read_text(encoding='utf-8'))
        data['mcpServers'][SERVER_NAME]['command'] = 'D:/old/python.exe'
        self.path.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(mcp_clients.inspect('antigravity-cli')['state'], 'stale')
        self.assertTrue(mcp_clients.apply('antigravity-cli', 'remove')['ok'])
        self.assertEqual(mcp_clients.inspect('antigravity-cli')['state'], 'absent')

    def test_broken_config_reports_error_and_install_refuses(self):
        self.path.write_text('{oops', encoding='utf-8')
        status = mcp_clients.inspect('antigravity-cli')
        self.assertEqual(status['state'], 'error')
        self.assertFalse(status['canInstall'])
        result = mcp_clients.apply('antigravity-cli', 'install')
        self.assertFalse(result['ok'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{oops')

    def test_unknown_client_and_action_fail_softly(self):
        self.assertFalse(mcp_clients.apply('nope', 'install')['ok'])
        self.assertFalse(mcp_clients.apply('antigravity-cli', 'explode')['ok'])

    def test_client_options_only_antigravity_cli_for_now(self):
        self.assertEqual([item['value'] for item in mcp_clients.client_options()], ['antigravity-cli'])
        self.assertEqual(mcp_clients._antigravity_cli_path().parts[-3:], ('.gemini', 'config', 'mcp_config.json'))


if __name__ == '__main__':
    unittest.main()
