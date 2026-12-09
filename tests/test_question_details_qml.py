"""验证题目详情的入口、状态和刷新，不连接课程平台。"""

import copy
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.workbench_controller import WorkbenchController


class QuestionDetailsQmlTests(unittest.TestCase):
    def test_question_details_remain_live_when_completed_task_disappears_from_filter(self):
        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QGuiApplication([])
        state = WorkbenchController().snapshot()
        state["ready"] = True
        task = {
            "id": "task-example", "title": "Example task", "unit": "Unit 3", "unitName": "Example unit",
            "section": "Example section", "required": True, "scored": True, "score": None,
            "score_abnormal": False, "progress": None, "status": "doing", "selected": False,
            "questionDetails": [], "questionCoverage": "",
        }
        state["tasks"] = [task]

        class StaticController:
            def snapshot(self):
                return copy.deepcopy(state)

        class StaticConfig(QObject):
            saved = Signal(str, bool)
            firstRun = Property(bool, lambda self: False, constant=True)
            values = Property("QVariantMap", lambda self: {}, constant=True)

        bridge = NativeBridge(StaticController())
        bridge.timer.stop()
        bridge.chooseFilter("pending")
        engine = QQmlApplicationEngine()
        engine.addImportPath(str(QML_DIR))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        settings = StaticConfig(engine)
        engine.rootContext().setContextProperty("configEditor", settings)
        engine.rootContext().setContextProperty("workbench", bridge)
        engine.rootContext().setContextProperty("taskModel", bridge.task_model)
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        window.setProperty("currentPage", 0)  # 启动默认是账号管理页；这里模拟已登录后查看课程任务
        self.addCleanup(window.close)
        self.addCleanup(engine.deleteLater)
        QTest.qWait(80)

        task_list = window.findChild(QQuickItem, "taskList")
        self.assertEqual(task_list.property("count"), 1)
        content = task_list.property("contentItem")
        row = next(child for child in content.childItems() if child.findChild(QQuickItem, "questionDetails_task-example"))
        button = row.findChild(QQuickItem, "questionDetails_task-example")
        position = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
        QTest.qWait(100)
        dialog = window.findChild(QObject, "taskQuestionDialog")
        self.assertTrue(dialog.property("opened"))
        self.assertEqual(dialog.findChild(QQuickItem, "questionDetailsList").property("count"), 0)
        self.assertEqual(bridge.task_model.rows[0]["chosen"], False)

        statuses = ("done", "filled", "partial", "pending", "unknown")
        task["questionDetails"] = [
            {"label": f"第 {number} 题", "text": f"Example {number}", "status": status, "detail": "示例原因"}
            for number, status in enumerate(statuses, 1)
        ]
        task["questionCoverage"] = "仅覆盖已识别的题目。"
        bridge.refresh()
        QTest.qWait(80)
        detail_list = dialog.findChild(QQuickItem, "questionDetailsList")
        self.assertEqual(detail_list.property("count"), 5)
        self.assertEqual(dialog.findChild(QQuickItem, "questionProgressCount").property("text"), "已完成 1 / 已识别 5 题")
        self.assertEqual(dialog.findChild(QQuickItem, "questionCoverage").property("text"), "仅覆盖已识别的题目。")
        detail_rows = [item for item in detail_list.property("contentItem").childItems()
                       if item.objectName().startswith("questionDetailRow_")]
        self.assertEqual([item.property("stateLabel") for item in detail_rows],
                         ["已完成", "已填写·提交待确认", "部分填写", "未完成", "待确认"])

        task["status"] = "done"
        for entry in task["questionDetails"]:
            entry["status"] = "done"
        bridge.refresh()
        QTest.qWait(80)
        self.assertEqual(task_list.property("count"), 0)
        self.assertTrue(dialog.property("opened"))
        self.assertEqual(dialog.findChild(QQuickItem, "questionProgressCount").property("text"), "已完成 5 / 已识别 5 题")
        QTest.keyClick(window, Qt.Key.Key_Escape)
        QTest.qWait(100)
        self.assertFalse(dialog.property("opened"))
        self.assertFalse(warnings, "\n".join(warnings))


if __name__ == "__main__":
    unittest.main()
