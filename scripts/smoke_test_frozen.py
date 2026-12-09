from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import torch
import whisper
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from PySide6.QtCore import QLibraryInfo, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickItem
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from unipus_helper.paths import PROJECT_ROOT, QML_DIR
from unipus_helper.native_ui import ConfigEditor, NativeBridge
from unipus_helper.single_instance import acquire_single_instance, release_single_instance


def main() -> int:
    root = Path(PROJECT_ROOT)
    report = {
        "frozen": bool(getattr(sys, "frozen", False)),
        "project_root": str(root),
        "qml_root": str(QML_DIR),
        "torch": torch.__version__,
        "whisper": getattr(whisper, "__version__", "available"),
        "selenium_chrome": bool(ChromeOptions and ChromeService),
        "single_instance": False,
        "qml_files": [],
    }
    required_files = [
        QML_DIR / "Main.qml",
        QML_DIR / "ConfigEditor.qml",
        QML_DIR / "qmldir",
        Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms" / "qwindows.dll",
    ]
    missing = [str(path) for path in required_files if not path.is_file()]
    if missing:
        raise RuntimeError(f"缺少界面资源：{missing}")

    QQuickStyle.setStyle("Basic")
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    engine = QQmlEngine()
    engine.addImportPath(str(QML_DIR))

    for name in ("Main.qml", "ConfigEditor.qml"):
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / name)))
        errors = [error.toString() for error in component.errors()]
        if errors or component.status() != QQmlComponent.Status.Ready:
            raise RuntimeError(f"{name} 加载失败：{errors}")
        report["qml_files"].append(name)

    smoke_config = root / "build" / "smoke-test-config.json"
    smoke_config.parent.mkdir(parents=True, exist_ok=True)
    smoke_config.write_text(json.dumps({"username": "", "password": ""}), encoding="utf-8")
    editor = ConfigEditor(smoke_config)
    report["config_editor"] = editor.values.get("answer_api_enabled") is False
    smoke_config.unlink()
    if not report["config_editor"]:
        raise RuntimeError("配置窗口默认设置检查失败")

    smoke_mutex = f"Local\\UnipusAI-Helper-Smoke-{uuid.uuid4().hex}"
    instance_handle = acquire_single_instance(smoke_mutex)
    if instance_handle is None:
        raise RuntimeError("无法获取单实例互斥锁")
    second_instance = acquire_single_instance(smoke_mutex)
    report["single_instance"] = second_instance is None
    release_single_instance(second_instance)
    release_single_instance(instance_handle)
    if not report["single_instance"]:
        raise RuntimeError("单实例互斥锁允许重复启动")

    smoke_task = {
        "id": "low-score-smoke",
        "title": "低分重做自检任务",
        "unit": "自检单元",
        "unitName": "自检单元",
        "section": "自检任务",
        "required": True,
        "scored": True,
        "score": 20,
        "scoreSource": "player",
        "scoreState": "available",
        "scoreReason": "",
        "score_abnormal": True,
        "redo_selectable": True,
        "redo_unavailable": False,
        "progress": None,
        "status": "done",
        "selected": False,
        "questionDetails": [],
    }

    class SmokeController:
        def __init__(self):
            self.selected = set()

        def snapshot(self):
            return {
                "version": "smoke-test",
                "ready": True,
                "busy": False,
                "operation": None,
                "status": "就绪",
                "error": "",
                "excludeUngraded": False,
                "debug": False,
                "tasks": [dict(smoke_task, selected=smoke_task["id"] in self.selected)],
                "logs": [],
                "account": "自检账号",
            }

        def select_tasks(self, mode, ids):
            if mode == "redo" and smoke_task["id"] in ids:
                self.selected.add(smoke_task["id"])
            return {"ok": True}

    smoke_controller = SmokeController()
    smoke_bridge = NativeBridge(smoke_controller)
    engine.rootContext().setContextProperty("configEditor", editor)
    engine.rootContext().setContextProperty("workbench", smoke_bridge)
    engine.rootContext().setContextProperty("taskModel", smoke_bridge.task_model)
    main_component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
    main_window = main_component.create(engine.rootContext())
    if main_window is None:
        errors = [error.toString() for error in main_component.errors()]
        raise RuntimeError(f"Main.qml 界面实例化失败：{errors}")
    QTest.qWait(80)
    # 启动默认显示账号管理页；确认它在，再切到课程任务页检查低分重做入口。
    account_page = main_window.findChild(QQuickItem, "accountManager")
    report["account_page"] = bool(account_page is not None and account_page.isVisible()
                                  and main_window.property("currentPage") == 2)
    if not report["account_page"]:
        raise RuntimeError("启动后没有默认显示账号管理页")
    main_window.setProperty("currentPage", 0)
    QTest.qWait(80)
    redo_button = main_window.findChild(QQuickItem, "selectLowScore")
    if redo_button is None or not redo_button.isEnabled():
        raise RuntimeError("低分重做入口不存在或未启用")
    QTest.mouseClick(main_window, Qt.MouseButton.LeftButton,
                     pos=redo_button.mapToScene(redo_button.boundingRect().center()).toPoint())
    QTest.qWait(80)
    main_window.close()
    smoke_bridge.timer.stop()
    report["low_score_redo"] = smoke_task["id"] in smoke_controller.selected
    if not report["low_score_redo"]:
        raise RuntimeError("低分重做入口点击后未选择自检任务")
    report["startup_entry"] = bool(getattr(sys, "frozen", False))
    if not report["startup_entry"]:
        raise RuntimeError("缺少轻量启动入口")

    if not report["selenium_chrome"]:
        raise RuntimeError("Selenium Chrome 依赖检查失败")

    print(json.dumps(report, ensure_ascii=False))
    engine.deleteLater()
    app.quit()
    return 0


def run_frozen_smoke_test() -> int:
    try:
        return main()
    except Exception as error:
        root = Path(getattr(sys, "executable", ".")).resolve().parent
        smoke_directory = root / "logs"
        smoke_directory.mkdir(parents=True, exist_ok=True)
        (smoke_directory / "frozen-smoke-error.txt").write_text(str(error), encoding="utf-8")
        print(f"EXE 自检失败：{error}", file=sys.stderr)
        raise
