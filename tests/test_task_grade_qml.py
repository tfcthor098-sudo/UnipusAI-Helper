"""验证任务分数列可区分实分和缺少分数，不连接课程平台。"""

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

from unipus_helper.native_ui import NativeBridge, task_score_presentation
from unipus_helper.paths import QML_DIR
from unipus_helper.workbench_controller import WorkbenchController


class TaskGradeQmlTests(unittest.TestCase):
    def test_presentation_never_shows_invalid_values_or_changes_actual_zero(self):
        for value in (None, True, float("nan"), -1, 101, "92"):
            with self.subTest(value=value):
                label, _, has_score = task_score_presentation({"score": value, "scored": True})
                self.assertEqual(label, "暂无分数")
                self.assertFalse(has_score)
        label, hint, has_score = task_score_presentation({"score": 0, "scored": False,
                                                        "scoreSource": "records", "scoreReason": "旧缺分原因"})
        self.assertEqual(label, "0 分")
        self.assertIn("平台学习记录", hint)
        self.assertIn("不计分", hint)
        self.assertNotIn("旧缺分原因", hint)
        self.assertTrue(has_score)

    def test_qml_grade_column_shows_absence_reasons_then_refreshes_with_actual_score(self):
        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QGuiApplication([])
        state = WorkbenchController().snapshot()
        state["ready"] = True
        task_defaults = {"title": "Sample task", "unit": "Unit 3", "unitName": "Sample unit",
                         "section": "Sample section", "required": True, "score": None,
                         "score_abnormal": False, "progress": None, "status": "done", "selected": False}
        state["tasks"] = [
            dict(task_defaults, id="zero", scored=True, score=0, scoreSource="records"),
            dict(task_defaults, id="ungraded", scored=False),
            dict(task_defaults, id="waiting", scored=True, scoreReason="学习记录未返回此任务的分数字段。"),
            dict(task_defaults, id="failed", scored=True, scoreState="unavailable"),
            dict(task_defaults, id="unknown", scored=None),
        ]

        class StaticController:
            def snapshot(self):
                return copy.deepcopy(state)

        class StaticConfig(QObject):
            saved = Signal(str, bool)
            firstRun = Property(bool, lambda self: False, constant=True)
            values = Property("QVariantMap", lambda self: {}, constant=True)

        bridge = NativeBridge(StaticController())
        bridge.timer.stop()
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
        self.addCleanup(engine.deleteLater)
        self.addCleanup(window.close)
        QTest.qWait(80)

        self.assertIsNotNone(window.findChild(QQuickItem, "rescoreTasks"))
        task_list = window.findChild(QQuickItem, "taskList")
        content = task_list.property("contentItem")

        def displayed_score(task_id):
            label_name = f"scoreLabel_{task_id}"
            for row in content.childItems():
                label = row.findChild(QQuickItem, label_name)
                if label is not None:
                    return label.property("text")
            self.fail(f"Missing {label_name}")

        expected = {"zero": "0 分", "ungraded": "不计分", "waiting": "暂无分数",
                    "failed": "读取失败", "unknown": "待确认"}
        for task_id, text in expected.items():
            self.assertEqual(displayed_score(task_id), text)
        self.assertIn("平台学习记录", bridge.task_model.rows[0]["scoreHint"])
        self.assertTrue(bridge.task_model.rows[0]["hasScore"])
        self.assertFalse(bridge.task_model.rows[2]["hasScore"])

        self.assertEqual(bridge.task_model.rows[2]["scoreHint"], "学习记录未返回此任务的分数字段。")
        waiting_row = next(row for row in content.childItems()
                           if row.findChild(QQuickItem, "questionDetails_waiting") is not None)
        button = waiting_row.findChild(QQuickItem, "questionDetails_waiting")
        position = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
        QTest.qWait(100)
        dialog = window.findChild(QObject, "taskQuestionDialog")
        reason = dialog.findChild(QQuickItem, "taskScoreReason")
        self.assertTrue(dialog.property("opened"))
        self.assertTrue(reason.property("visible"))
        self.assertEqual(reason.property("text"), "缺分原因：学习记录未返回此任务的分数字段。")

        state["tasks"][2].update(score=85.5, scoreSource="player")
        bridge.refresh()
        QTest.qWait(80)
        self.assertEqual(displayed_score("waiting"), "85.5 分")
        self.assertIn("答题页面", bridge.task_model.rows[2]["scoreHint"])
        self.assertFalse(reason.property("visible"))
        self.assertFalse(warnings, "\n".join(warnings))


if __name__ == "__main__":
    unittest.main()
