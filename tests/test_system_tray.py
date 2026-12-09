"""系统托盘常驻与「取消全部所选」按钮的离线测试，不连接课程平台。"""

import copy
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.system_tray import SystemTray
from unipus_helper.workbench_controller import WorkbenchController

# 托盘菜单（QMenu）依赖 QWidgets，必须是 QApplication。unittest discover 会先导入全部模块再运行，
# 在导入时创建可保证后续测试里的 ``QGuiApplication.instance() or ...`` 拿到的也是同一个 QApplication。
APP = QApplication.instance() or QApplication([])


class StaticConfig(QObject):
    saved = Signal(str, bool)
    firstRun = Property(bool, lambda self: False, constant=True)
    values = Property("QVariantMap", lambda self: {}, constant=True)


class SelectionController:
    def __init__(self, state):
        self.state = state
        self.cleared = []

    def snapshot(self):
        return copy.deepcopy(self.state)

    def select_tasks(self, mode, ids):
        self.cleared.append((mode, list(ids)))
        for task in self.state["tasks"]:
            if task["id"] in ids:
                task["selected"] = False
        return {"ok": True}


class SystemTrayTests(unittest.TestCase):
    def setUp(self):
        QQuickStyle.setStyle("Basic")
        self.app = QApplication.instance()
        if not isinstance(self.app, QApplication):
            self.skipTest("已有非 QWidgets 的 QGuiApplication 实例，无法创建托盘菜单")

    def load_window(self, controller):
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        engine = QQmlApplicationEngine()
        engine.addImportPath(str(QML_DIR))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        engine.rootContext().setContextProperty("configEditor", StaticConfig(engine))
        engine.rootContext().setContextProperty("workbench", bridge)
        engine.rootContext().setContextProperty("taskModel", bridge.task_model)
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        window.setProperty("currentPage", 0)  # 启动默认是账号管理页；这里模拟已登录后查看课程任务
        self.addCleanup(engine.deleteLater)
        self.addCleanup(lambda: (window.setProperty("allowQuit", True), window.close()))
        QTest.qWait(50)
        return window, bridge

    def make_state(self, selected_ids):
        state = WorkbenchController().snapshot()
        state["ready"] = True
        defaults = {"title": "Sample", "unit": "Unit 1", "unitName": "Unit one", "section": "S",
                    "required": True, "score": None, "score_abnormal": False, "progress": None,
                    "status": "todo", "scored": True}
        state["tasks"] = [dict(defaults, id=task_id, selected=task_id in selected_ids,
                               unit="Unit 1" if task_id != "c" else "Unit 2")
                          for task_id in ("a", "b", "c")]
        return state

    def test_closing_window_hides_to_tray_until_explicit_quit(self):
        window, _ = self.load_window(SelectionController(self.make_state(set())))
        with mock.patch.object(SystemTray, "supported", return_value=True), \
                mock.patch("unipus_helper.system_tray.QSystemTrayIcon.show"), \
                mock.patch("unipus_helper.system_tray.QSystemTrayIcon.showMessage") as message:
            tray = SystemTray(self.app, window, QIcon())
            self.addCleanup(tray.dispose)
            self.assertTrue(tray.active)
            self.assertFalse(self.app.quitOnLastWindowClosed())
            self.assertTrue(window.property("trayEnabled"))

            window.close()
            QTest.qWait(20)
            self.assertFalse(window.isVisible(), "关闭窗口应隐藏到托盘")
            message.assert_called_once()

            tray.show_window()
            self.assertTrue(window.isVisible())
            window.close()
            QTest.qWait(20)
            self.assertFalse(window.isVisible())
            message.assert_called_once()  # 托盘提示只弹一次

            with mock.patch.object(self.app, "quit") as quit_app:
                tray.quit()
            quit_app.assert_called_once()
            self.assertTrue(window.property("allowQuit"))
            tray.show_window()
            window.close()
            QTest.qWait(20)
            self.assertFalse(window.isVisible())

    def test_tray_unavailable_keeps_normal_close(self):
        window, _ = self.load_window(SelectionController(self.make_state(set())))
        with mock.patch.object(SystemTray, "supported", return_value=False):
            tray = SystemTray(self.app, window, QIcon())
        self.assertFalse(tray.active)
        self.assertFalse(window.property("trayEnabled"))

    def test_tray_tooltip_tracks_status(self):
        window, _ = self.load_window(SelectionController(self.make_state(set())))
        with mock.patch.object(SystemTray, "supported", return_value=True), \
                mock.patch("unipus_helper.system_tray.QSystemTrayIcon.show"):
            tray = SystemTray(self.app, window, QIcon())
            self.addCleanup(tray.dispose)
            tray.set_status("正在处理")
            self.assertEqual(tray.tray.toolTip(), "U校园助手 · 正在处理")

    def test_cancel_all_selected_button_clears_every_selected_task(self):
        controller = SelectionController(self.make_state({"a", "c"}))
        window, bridge = self.load_window(controller)
        bridge.chooseUnit("Unit 1")  # c 在其他单元，当前列表不可见
        QTest.qWait(30)
        button = window.findChild(QQuickItem, "cancelAllSelected")
        self.assertIsNotNone(button)
        self.assertTrue(button.isVisible())
        self.assertTrue(button.property("enabled"))
        button.clicked.emit()
        QTest.qWait(30)
        self.assertEqual(controller.cleared[-1][0], "none")
        self.assertEqual(set(controller.cleared[-1][1]), {"a", "b", "c"})
        self.assertEqual(bridge.summary["selected"], 0)
        self.assertFalse(button.isVisible())

    def test_bottom_bar_check_box_clears_selection_on_mouse_click(self):
        controller = SelectionController(self.make_state({"a", "c"}))
        window, bridge = self.load_window(controller)
        window.setWidth(1280)
        QTest.qWait(30)
        toggle = window.findChild(QQuickItem, "selectionToggle")
        self.assertIsNotNone(toggle)
        self.assertTrue(toggle.isVisible())
        center = toggle.mapToScene(QPointF(toggle.width() / 2, toggle.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center)
        QTest.qWait(30)
        self.assertEqual(controller.cleared[-1][0], "none")
        self.assertEqual(set(controller.cleared[-1][1]), {"a", "b", "c"})
        self.assertEqual(bridge.summary["selected"], 0)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
