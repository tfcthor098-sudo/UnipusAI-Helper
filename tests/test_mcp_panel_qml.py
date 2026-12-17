"""「MCP 接入」页：导航可达、状态徽章、点击写入/移除真正改动（临时目录里的）客户端配置。"""
import copy
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from unipus_helper import mcp_clients
from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.workbench_controller import WorkbenchController


class StaticConfig(QObject):
    saved = Signal(str, bool)
    firstRun = Property(bool, lambda self: False, constant=True)
    values = Property("QVariantMap", lambda self: {}, constant=True)


class McpPanelQmlTests(unittest.TestCase):
    def setUp(self):
        QQuickStyle.setStyle("Basic")
        self.app = QGuiApplication.instance() or QGuiApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "mcp_config.json"
        self.path.write_text(json.dumps({"mcpServers": {"other": {"url": "http://127.0.0.1:1/mcp"}}}), encoding="utf-8")
        spec = replace(mcp_clients.CLIENTS["antigravity-cli"], config_path=lambda: self.path, detect=lambda: None)
        patcher = mock.patch.dict(mcp_clients.CLIENTS, {"antigravity-cli": spec})
        patcher.start()
        self.addCleanup(patcher.stop)

        state = WorkbenchController().snapshot()

        class StaticController:
            def snapshot(self):
                return copy.deepcopy(state)

        self.bridge = NativeBridge(StaticController())
        self.bridge.timer.stop()
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(str(QML_DIR))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        self.engine.rootContext().setContextProperty("configEditor", StaticConfig(self.engine))
        self.engine.rootContext().setContextProperty("workbench", self.bridge)
        self.engine.rootContext().setContextProperty("taskModel", self.bridge.task_model)
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        self.window.setProperty("width", 1280)
        self.window.setProperty("height", 820)
        self.addCleanup(self.engine.deleteLater)
        self.addCleanup(lambda: (self.window.setProperty("allowQuit", True), self.window.close()))
        QTest.qWait(100)

    def find_visual(self, name):
        pending = [self.window.property("contentItem")]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return None

    def click(self, name):
        item = self.find_visual(name)
        self.assertIsNotNone(item, name)
        self.assertTrue(item.isVisible() and item.isEnabled(), name)
        pt = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        QTest.qWait(80)

    def text_of(self, name):
        return self.find_visual(name).property("text")

    def test_nav_to_mcp_page_install_and_remove_through_buttons(self):
        self.assertFalse(self.find_visual("mcpPanel").isVisible())
        self.click("mcpPage")
        self.assertEqual(self.window.property("currentPage"), 4)
        self.assertTrue(self.find_visual("mcpPanel").isVisible())
        self.assertEqual(self.text_of("pageTitle"), "MCP 接入")
        self.assertEqual(self.text_of("mcpStateText"), "未接入")
        self.assertFalse(self.find_visual("mcpRemove").isEnabled())
        self.assertIn("unipus_helper.mcp", self.text_of("mcpSnippet"))

        self.click("mcpInstall")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn(mcp_clients.SERVER_NAME, data["mcpServers"])
        self.assertIn("other", data["mcpServers"])  # 其他服务原样保留
        self.assertEqual(self.text_of("mcpStateText"), "已接入")
        self.assertIn("已写入", self.text_of("mcpMessage"))
        self.assertEqual(self.text_of("mcpInstall"), "重新写入配置")

        self.click("mcpRemove")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn(mcp_clients.SERVER_NAME, data["mcpServers"])
        self.assertEqual(self.text_of("mcpStateText"), "未接入")
        relevant = [w for w in self.warnings if "McpPanel" in w]
        self.assertEqual(relevant, [])

    def test_copy_snippet_puts_json_on_clipboard(self):
        self.click("mcpPage")
        self.click("mcpCopySnippet")
        copied = json.loads(QGuiApplication.clipboard().text())
        self.assertIn(mcp_clients.SERVER_NAME, copied["mcpServers"])
        self.assertEqual(self.text_of("mcpMessage"), "已复制到剪贴板。")

    def test_broken_config_shows_error_and_disables_install(self):
        self.path.write_text("{broken", encoding="utf-8")
        self.bridge.mcp.refresh()
        self.click("mcpPage")
        self.assertEqual(self.text_of("mcpStateText"), "配置文件有问题")
        self.assertFalse(self.find_visual("mcpInstall").isEnabled())
        self.assertTrue(self.find_visual("mcpProblems").isVisible())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")


if __name__ == "__main__":
    unittest.main()
