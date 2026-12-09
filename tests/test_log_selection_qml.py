"""离屏验证运行日志的鼠标框选、点选、快捷键复制，不连接课程平台。"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, QPoint, QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QWheelEvent
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.workbench_controller import WorkbenchController


def make_controller():
    config = SimpleNamespace(username="13800001234", password="secret-pass", api_key="sk-test-key",
                             token_full="", model="demo-model", base_url="https://api.example.com/v1",
                             browser="edge", answer_api_enabled=False, skip_record_mode="skip",
                             score_threshold=80)
    controller = WorkbenchController(bot=SimpleNamespace(config=config), app_globals={"APP_VERSION": "9.9.9"})
    controller._ready = True
    return controller


class StaticConfig(QObject):
    saved = Signal(str, bool)
    firstRun = Property(bool, lambda self: False, constant=True)
    values = Property("QVariantMap", lambda self: {}, constant=True)


class LogSelectionQmlTests(unittest.TestCase):
    def setUp(self):
        QQuickStyle.setStyle("Basic")
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.controller = make_controller()
        self.addCleanup(self.controller._closed.set)
        for index in range(60):
            self.controller._add_log(f"任务日志 {index:02d}", section="task_info")
        self.bridge = NativeBridge(self.controller)
        self.bridge.timer.stop()
        self.bridge.chooseLogSection("task_info")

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
        self.window.setProperty("width", 1200)
        self.window.setProperty("height", 820)
        self.window.setProperty("currentPage", 1)
        self.addCleanup(self.window.close)
        self.addCleanup(self.engine.deleteLater)
        QTest.qWait(120)
        self.view = self.window.findChild(QQuickItem, "allActivity")

    # ---- 辅助 ----
    def ids(self):
        return self.bridge.log_model.allIds()

    def selected(self):
        value = self.view.selectedIdList()
        value = value.toVariant() if hasattr(value, "toVariant") else value
        return [int(item) for item in value]

    def find_item(self, name):
        """ListView 的 delegate 不一定是 QObject 子对象，沿可视树查找。"""
        pending = list(self.view.property("contentItem").childItems())
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return None

    def row_point(self, log_id):
        row = self.find_item(f"log_{log_id}")
        self.assertIsNotNone(row, f"日志行 {log_id} 未实例化")
        return row.mapToScene(QPointF(row.width() * 0.45, row.height() / 2)).toPoint()

    def view_point(self, y):
        return self.view.mapToScene(QPointF(self.view.width() * 0.45, y)).toPoint()

    def selection_button(self, name):
        """选区按钮在顶部操作栏放得下时显示在栏内，否则浮在日志列表左下角。"""
        toolbar = self.window.findChild(QQuickItem, name)
        floating = self.window.findChild(QQuickItem, name + "Floating")
        visible = [item for item in (toolbar, floating) if item.isVisible()]
        self.assertEqual(len(visible), 1, f"{name} 应恰好显示一处")
        return visible[0]

    def assert_toolbar_fits(self):
        copy_logs = self.window.findChild(QQuickItem, "copyLogs")
        right = copy_logs.mapToScene(QPointF(copy_logs.width(), 0)).x()
        self.assertLessEqual(right, self.window.property("width"), "顶部操作栏超出窗口")

    def click(self, log_id, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, modifiers, self.row_point(log_id))
        QTest.qWait(30)

    def drag(self, start, end, *, hold_ms=0, steps=6):
        QTest.mousePress(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        for step in range(1, steps + 1):
            point = start + (end - start) * step / steps
            QTest.mouseMove(self.window, point)
            QTest.qWait(15)
        if hold_ms:
            QTest.qWait(hold_ms)
        QTest.mouseRelease(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        QTest.qWait(40)

    def scroll_to_top(self):
        self.view.positionViewAtBeginning()
        self.view.setProperty("followTail", False)
        QTest.qWait(60)

    # ---- 用例 ----
    def test_drag_selects_range_and_survives_new_logs(self):
        self.scroll_to_top()
        ids = self.ids()
        self.drag(self.row_point(ids[0]), self.row_point(ids[4]))
        self.assertEqual(self.selected(), ids[:5])
        self.assertFalse(self.view.property("followTail"))
        self.assertFalse(self.window.findChild(QQuickItem, "logRubberBand").property("visible"))

        copy_button = self.selection_button("copySelectedLogs")
        self.assertEqual(copy_button.property("text"), "复制所选（5 条）")

        # 后台追加日志时选区和视图位置保持不变
        content_y = self.view.property("contentY")
        for index in range(5):
            self.controller._add_log(f"新日志 {index}", section="task_info")
        self.bridge.refresh()
        QTest.qWait(80)
        self.assertEqual(self.selected(), ids[:5])
        self.assertEqual(self.view.property("count"), 65)
        self.assertAlmostEqual(self.view.property("contentY"), content_y, delta=1)

        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         copy_button.mapToScene(QPointF(copy_button.width() / 2, copy_button.height() / 2)).toPoint())
        QTest.qWait(40)
        lines = self.app.clipboard().text().splitlines()
        self.assertEqual(len(lines), 5)
        self.assertTrue(lines[0].endswith("[信息] 任务日志 00"))
        self.assertEqual(self.bridge.notice, "已复制选中的 5 条日志")
        self.assertFalse(self.warnings, "\n".join(self.warnings))

    def test_click_shift_ctrl_and_shortcuts(self):
        self.scroll_to_top()
        ids = self.ids()
        self.click(ids[1])
        self.assertEqual(self.selected(), [ids[1]])
        self.click(ids[4], Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.selected(), ids[1:5])
        self.click(ids[2], Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.selected(), [ids[1], ids[3], ids[4]])
        self.click(ids[7], Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.selected(), [ids[1], ids[3], ids[4], ids[7]])

        QTest.keyClick(self.window, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(30)
        lines = self.app.clipboard().text().splitlines()
        self.assertEqual([line.split("] ", 1)[1] for line in lines],
                         ["任务日志 01", "任务日志 03", "任务日志 04", "任务日志 07"])

        QTest.keyClick(self.window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(30)
        self.assertEqual(self.view.property("selectedCount"), 60)
        QTest.keyClick(self.window, Qt.Key.Key_Escape)
        QTest.qWait(30)
        self.assertEqual(self.view.property("selectedCount"), 0)

        # 点击列表下方空白处清空选择
        self.click(ids[0])
        self.assertEqual(self.view.property("selectedCount"), 1)
        self.bridge.chooseLogSection("startup")
        QTest.qWait(60)
        self.assertEqual(self.view.property("selectedCount"), 0)
        self.assertFalse(self.warnings, "\n".join(self.warnings))

    def test_selection_actions_never_overflow_toolbar(self):
        for width, height, where in ((960, 640, "Floating"), (1800, 900, "")):
            self.window.setProperty("width", width)
            self.window.setProperty("height", height)
            QTest.qWait(80)
            self.view.selectAll()
            QTest.qWait(60)
            self.assert_toolbar_fits()
            self.assertIs(self.selection_button("copySelectedLogs"),
                          self.window.findChild(QQuickItem, "copySelectedLogs" + where))
            button = self.selection_button("clearLogSelection")
            QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint())
            QTest.qWait(40)
            self.assertEqual(self.view.property("selectedCount"), 0)
            self.assertTrue(self.view.hasActiveFocus())
        self.assertFalse(self.warnings, "\n".join(self.warnings))

    def test_click_blank_area_clears_selection(self):
        self.bridge.chooseLogSection("startup")
        self.controller._add_log("账号登录成功", "success", section="startup")
        self.bridge.refresh()
        QTest.qWait(60)
        log_id = self.ids()[0]
        self.click(log_id)
        self.assertEqual(self.view.property("selectedCount"), 1)
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         self.view_point(self.view.height() - 20))
        QTest.qWait(30)
        self.assertEqual(self.view.property("selectedCount"), 0)

    def test_drag_to_bottom_edge_auto_scrolls_across_screens(self):
        self.scroll_to_top()
        ids = self.ids()
        start_y = self.view.property("contentY")
        self.drag(self.row_point(ids[0]), self.view_point(self.view.height() - 4), hold_ms=900)
        self.assertGreater(self.view.property("contentY"), start_y + 200)
        selected = self.selected()
        self.assertEqual(selected[0], ids[0])
        self.assertGreater(len(selected), 20)
        self.assertEqual(selected, ids[:len(selected)])

    def test_mouse_wheel_still_scrolls_over_selection_layer(self):
        self.scroll_to_top()
        start_y = self.view.property("contentY")
        point = QPointF(self.view_point(self.view.height() / 2))
        for _ in range(3):
            event = QWheelEvent(point, point, QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QGuiApplication.sendEvent(self.window, event)
            QTest.qWait(30)
        QTest.qWait(200)
        self.assertGreater(self.view.property("contentY"), start_y + 50)
        self.assertEqual(self.view.property("selectedCount"), 0)

    def test_task_result_section_tab_and_copy(self):
        self.controller._operation = "run"
        self.controller._add_log("已跳过（跟读/录音任务，保留未完成）：口语测试", "warning")
        self.controller._add_log("已完成：阅读理解，得分 100", "success")
        self.controller._operation = None
        self.bridge.refresh()
        QTest.qWait(60)

        sections_row = self.window.findChild(QQuickItem, "logSections")
        self.assertIsNotNone(sections_row)
        tab = next((item for item in sections_row.childItems()
                    if item.objectName() == "logSection_task_result"), None)
        self.assertIsNotNone(tab)
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         tab.mapToScene(QPointF(tab.width() / 2, tab.height() / 2)).toPoint())
        QTest.qWait(60)
        self.assertEqual(self.bridge.activeLogSection, "task_result")
        self.assertEqual(self.view.property("count"), 2)

        ids = self.ids()
        self.click(ids[0])
        QTest.keyClick(self.window, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        QTest.qWait(30)
        self.assertIn("[提醒] 已跳过（跟读/录音任务，保留未完成）：口语测试", self.app.clipboard().text())

        copy_logs = self.window.findChild(QQuickItem, "copyLogs")
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         copy_logs.mapToScene(QPointF(copy_logs.width() / 2, copy_logs.height() / 2)).toPoint())
        QTest.qWait(40)
        copied = self.app.clipboard().text()
        self.assertIn("提醒 1 条，成功 1 条", copied)
        self.assertIn("已完成：阅读理解，得分 100", copied)
        self.assertFalse(self.warnings, "\n".join(self.warnings))

    def test_incident_copy_button_is_not_blocked_by_selection_layer(self):
        self.controller._operation = "run"
        self.controller._add_log("点击下一题失败", "error")
        self.controller._operation = None
        self.bridge.chooseLogSection("issue")
        QTest.qWait(80)
        incident_id = self.controller.snapshot()["incidents"][-1]["id"]
        button = self.find_item(f"copyIncident_{incident_id}")
        self.assertIsNotNone(button)
        self.assertTrue(button.property("visible"))
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint())
        QTest.qWait(40)
        self.assertIn(f"异常诊断报告 #{incident_id}", self.app.clipboard().text())
        self.assertEqual(self.view.property("selectedCount"), 0)
        self.assertFalse(self.warnings, "\n".join(self.warnings))


if __name__ == "__main__":
    unittest.main()
