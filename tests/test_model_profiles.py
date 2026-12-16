"""多模型方案：旧配置迁移、CRUD 与顶层同步、校验、不泄露 API Key、顶栏一键切换热生效。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from unipus_helper.model_profiles import (activate_model_profile, normalize_model_profiles,
                                          public_profile_summaries, validate_model_profiles)
from unipus_helper.native_ui import ConfigEditor, NativeBridge, load_config
from unipus_helper.workbench_controller import WorkbenchController

APP = QApplication.instance() or QApplication([])

TOP = {"api_key": "sk-one", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
       "max_tokens": 32768, "temperature": 0.3}


def profile(pid, name, key, url, model, **extra):
    data = {"id": pid, "name": name, "api_key": key, "base_url": url, "model": model,
            "max_tokens": 4096, "temperature": 0.5}
    data.update(extra)
    return data


THREE = [profile("p1", "DeepSeek 主力", "sk-one", "https://api.deepseek.com/v1", "deepseek-chat"),
         profile("p2", "Gemini Flash", "sk-two", "https://gemini.example.com/v1", "gemini-2.5-flash",
                 temperature=0.2),
         profile("p3", "GPT-4o", "sk-three", "https://openai.example.com/v1", "gpt-4o", max_tokens=8000)]


class ModelProfilePureTests(unittest.TestCase):
    def test_cold_start_config_uses_active_profile_from_hand_edited_file(self):
        from unipus_helper.app_runtime import Config
        raw = dict(TOP, username="u", password="p", model_profiles=THREE, active_model_id="p3")
        config = Config.from_dict(raw)
        self.assertEqual((config.api_key, config.base_url, config.model), ("sk-three", "https://openai.example.com/v1", "gpt-4o"))
        self.assertEqual(raw["model"], "deepseek-chat", "不修改传入的字典")
        legacy = Config.from_dict(dict(TOP, username="u", password="p"))
        self.assertEqual(legacy.model, "deepseek-chat")
        # 照着 config.example.json 手填顶层、方案列表留空：也迁移为默认方案，不丢配置
        copied = normalize_model_profiles(dict(TOP, model_profiles=[], active_model_id=""))
        self.assertEqual([p["id"] for p in copied["model_profiles"]], ["default"])
        self.assertEqual(copied["active_model_id"], "default")

    def test_legacy_config_migrates_to_default_profile_and_empty_stays_empty(self):
        migrated = normalize_model_profiles(dict(TOP, username="u"))
        self.assertEqual(migrated["active_model_id"], "default")
        self.assertEqual(len(migrated["model_profiles"]), 1)
        only = migrated["model_profiles"][0]
        self.assertEqual({k: only[k] for k in TOP}, TOP)
        self.assertEqual(only["name"], "deepseek-chat")
        self.assertEqual({k: migrated[k] for k in TOP}, TOP)
        empty = normalize_model_profiles({"api_key": "", "base_url": "", "model": ""})
        self.assertEqual(empty["model_profiles"], [])
        self.assertEqual(empty["active_model_id"], "")

    def test_cleaning_assigns_unique_ids_and_syncs_active_to_top(self):
        cfg = normalize_model_profiles({"model_profiles": [
            {"id": "x", "name": " A " * 30, "api_key": " k ", "base_url": " u ", "model": " m "},
            {"id": "x", "model": "second", "max_tokens": "bad", "temperature": "warm"}, "junk"],
            "active_model_id": "missing", "api_key": "stale"})
        ids = [p["id"] for p in cfg["model_profiles"]]
        self.assertEqual(len(set(ids)), 2)
        self.assertLessEqual(len(cfg["model_profiles"][0]["name"]), 40)
        self.assertEqual(cfg["model_profiles"][1]["max_tokens"], 32768)
        self.assertEqual(cfg["model_profiles"][1]["temperature"], 0.3)
        self.assertEqual(cfg["active_model_id"], "x", "启用方案缺失时取第一条")
        self.assertEqual((cfg["api_key"], cfg["model"]), ("k", "m"))

    def test_validation_messages(self):
        self.assertEqual(validate_model_profiles(THREE, "p2"), (True, ""))
        ok, message = validate_model_profiles([profile("p", "半截", "sk", "", "")], "p")
        self.assertFalse(ok)
        self.assertIn("半截", message)
        self.assertIn("API 地址", message)
        self.assertFalse(validate_model_profiles([dict(THREE[0], temperature=3)], "p1")[0])
        self.assertFalse(validate_model_profiles([dict(THREE[0], max_tokens=0)], "p1")[0])
        self.assertFalse(validate_model_profiles([dict(THREE[0], max_tokens="many")], "p1")[0])
        self.assertTrue(validate_model_profiles([profile("e", "空", "", "", "")], "e")[0], "全空方案允许保存")

    def test_activate_and_public_summaries_never_expose_key(self):
        cfg = normalize_model_profiles({"model_profiles": THREE, "active_model_id": "p1"})
        switched, chosen = activate_model_profile(cfg, "p3")
        self.assertEqual(chosen["name"], "GPT-4o")
        self.assertEqual((switched["model"], switched["api_key"], switched["max_tokens"]), ("gpt-4o", "sk-three", 8000))
        with self.assertRaises(ValueError):
            activate_model_profile(cfg, "nope")
        rows = public_profile_summaries(switched)
        self.assertEqual([r["id"] for r in rows], ["p1", "p2", "p3"])
        self.assertEqual([r["active"] for r in rows], [False, False, True])
        self.assertEqual(rows[1]["host"], "gemini.example.com")
        for row in rows:
            self.assertEqual(set(row), {"id", "name", "model", "host", "active", "configured"})
            self.assertNotIn("sk-", json.dumps(row))


class ModelProfileEditorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.json"

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_load_config_migrates_legacy_file(self):
        self.write(dict(TOP, username="u", password="p"))
        cfg = load_config(self.path)
        self.assertEqual(cfg["active_model_id"], "default")
        self.assertEqual(cfg["model"], "deepseek-chat")

    def test_save_profiles_syncs_top_and_rejects_invalid(self):
        self.write(dict(TOP))
        editor = ConfigEditor(self.path)
        messages = []
        editor.saved.connect(lambda message, ok: messages.append((message, ok)))
        editor.save({"model_profiles": THREE, "active_model_id": "p2"})
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(disk["active_model_id"], "p2")
        self.assertEqual((disk["model"], disk["api_key"], disk["temperature"]), ("gemini-2.5-flash", "sk-two", 0.2))
        self.assertEqual(len(disk["model_profiles"]), 3)
        editor.save({"model_profiles": [dict(THREE[0], base_url="")], "active_model_id": "p1"})
        self.assertFalse(messages[-1][1])
        self.assertIn("DeepSeek 主力", messages[-1][0])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["model"], "gemini-2.5-flash", "校验失败不落盘")

    def test_legacy_save_updates_active_profile(self):
        self.write({"model_profiles": THREE, "active_model_id": "p1", **TOP})
        editor = ConfigEditor(self.path)
        editor.save({"model": "deepseek-reasoner"})
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(disk["model"], "deepseek-reasoner")
        self.assertEqual(next(p for p in disk["model_profiles"] if p["id"] == "p1")["model"], "deepseek-reasoner")
        self.assertEqual(next(p for p in disk["model_profiles"] if p["id"] == "p2")["model"], "gemini-2.5-flash")
        # 空配置旧式保存 AI 字段：自动新建默认方案
        self.write({})
        fresh = ConfigEditor(self.path)
        fresh.save(dict(TOP))
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(disk["active_model_id"], "default")
        self.assertEqual(disk["model_profiles"][0]["model"], "deepseek-chat")

    def test_bridge_switch_hot_reloads_and_resets_api_status(self):
        self.write({"model_profiles": THREE, "active_model_id": "p1", **TOP, "username": "", "password": ""})
        config = SimpleNamespace(username="13800001234", password="secret", api_key="sk-one",
                                 base_url="https://api.deepseek.com/v1", model="deepseek-chat")
        bot = SimpleNamespace(config=config)
        solver = mock.Mock(spec=["config", "apply_config"])
        solver.config = config
        controller = WorkbenchController(driver=None, solver=solver, bot=bot, app_globals={})
        self.addCleanup(controller._closed.set)
        controller._api_status, controller._api_ok = "接口正常 · 0.3 s", True
        generation = controller._api_generation
        bridge = NativeBridge(controller)
        self.addCleanup(lambda: bridge.timer.stop())
        editor = ConfigEditor(self.path, on_saved=controller.apply_config)
        bridge.config_editor = editor
        bridge.refresh(force=True)
        self.assertEqual(bridge.state["activeModelName"], "DeepSeek 主力")
        self.assertNotIn("sk-", json.dumps(bridge.state["modelProfiles"]))
        self.assertTrue(bridge.switchModelProfile("p2"))
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((disk["active_model_id"], disk["model"]), ("p2", "gemini-2.5-flash"))
        self.assertEqual(bot.config.model, "gemini-2.5-flash")
        self.assertEqual(bot.config.username, "13800001234", "账号凭据保留")
        solver.apply_config.assert_called()
        self.assertEqual(controller._api_generation, generation + 1)
        self.assertEqual(controller._api_status, "未检测")
        self.assertEqual(bridge.state["activeModelId"], "p2")
        self.assertEqual(bridge.state["activeModelName"], "Gemini Flash")
        self.assertIn("Gemini Flash", bridge.notice)
        self.assertFalse(bridge.switchModelProfile("missing"))
        self.assertIn("不存在", bridge.notice)


class ModelProfileQmlTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtQuickControls2 import QQuickStyle
        QQuickStyle.setStyle("Basic")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.json"
        self.path.write_text(json.dumps({"model_profiles": THREE[:2], "active_model_id": "p1", **TOP}), encoding="utf-8")

    def load(self, qml, editor, bridge=None):
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine
        from unipus_helper.paths import QML_DIR
        engine = QQmlApplicationEngine()
        engine.addImportPath(str(QML_DIR))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        engine.rootContext().setContextProperty("configEditor", editor)
        if bridge is not None:
            engine.rootContext().setContextProperty("workbench", bridge)
            engine.rootContext().setContextProperty("taskModel", bridge.task_model)
        engine.load(QUrl.fromLocalFile(str(QML_DIR / qml)))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        self.addCleanup(engine.deleteLater)
        self.addCleanup(lambda: (window.setProperty("allowQuit", True), window.close()))
        return window, warnings

    @staticmethod
    def find(window, name):
        from PySide6.QtCore import QObject
        content = window.property("contentItem")
        pending = [content.parentItem() or content]  # 根项：包含 contentItem
        # 弹出层（Popup）的内容挂在 overlay 下，不一定在根项子树里，单独加入
        for popup in window.findChildren(QObject):
            if popup.metaObject().indexOfProperty("contentItem") >= 0 and popup.metaObject().indexOfProperty("opened") >= 0:
                popup_content = popup.property("contentItem")
                if popup_content is not None:
                    pending.append(popup_content)
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return window.findChild(QObject, name)

    def click(self, window, item):
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtTest import QTest
        self.assertIsNotNone(item)
        pt = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        QTest.qWait(40)

    def type_into(self, window, name, text):
        """模拟逐字输入（触发 onTextEdited，与用户打字一致）。"""
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QGuiApplication, QKeyEvent
        from PySide6.QtTest import QTest
        field = self.find(window, name)
        self.click(window, field)
        field.setProperty("text", "")
        for ch in text:
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QGuiApplication.sendEvent(window, QKeyEvent(kind, 0, Qt.KeyboardModifier.NoModifier, ch))
        QTest.qWait(20)

    def test_config_window_add_duplicate_activate_delete_and_save(self):
        from PySide6.QtTest import QTest
        editor = ConfigEditor(self.path)
        messages = []
        editor.saved.connect(lambda message, ok: messages.append((message, ok)))
        window, warnings = self.load("ConfigEditor.qml", editor)
        window.setProperty("width", 860)
        window.setProperty("height", 640)
        QTest.qWait(60)
        self.assertEqual(self.find(window, "field_model").property("text"), "deepseek-chat")
        # 新增一条并填写，设为当前
        self.click(window, self.find(window, "addModelProfile"))
        self.type_into(window, "field_profile_name", "GPT Mini")
        self.type_into(window, "field_model", "gpt-4o-mini")
        self.type_into(window, "field_base_url", "https://openai.example.com/v1")
        self.type_into(window, "field_api_key", "sk-new")
        key_field = self.find(window, "field_api_key")
        self.assertNotEqual(key_field.property("displayText"), "sk-new", "API Key 默认隐藏")
        self.click(window, self.find(window, "toggleApiKeyMask"))
        self.assertEqual(key_field.property("displayText"), "sk-new")
        self.click(window, self.find(window, "activateModelProfile_2"))
        # 复制当前编辑的一份，再删掉复制品
        self.click(window, self.find(window, "duplicateModelProfile"))
        profiles = window.property("profiles")
        profiles = profiles.toVariant() if hasattr(profiles, "toVariant") else profiles
        self.assertEqual(len(profiles), 4)
        self.click(window, self.find(window, "deleteModelProfile"))
        self.click(window, self.find(window, "saveButton"))
        self.assertTrue(messages and messages[-1][1], messages)
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual([p["name"] for p in disk["model_profiles"]], ["DeepSeek 主力", "Gemini Flash", "GPT Mini"])
        active = next(p for p in disk["model_profiles"] if p["id"] == disk["active_model_id"])
        self.assertEqual(active["model"], "gpt-4o-mini")
        self.assertEqual((disk["model"], disk["api_key"]), ("gpt-4o-mini", "sk-new"))
        # 半截方案保存被拦截
        self.find(window, "field_base_url").setProperty("text", "")
        window.updateProfile("base_url", "")
        self.click(window, self.find(window, "saveButton"))
        self.assertFalse(messages[-1][1])
        self.assertIn("API 地址", messages[-1][0])
        # 重新打开窗口丢弃未保存的修改
        window.setProperty("visible", False)
        window.setProperty("visible", True)
        QTest.qWait(40)
        self.assertEqual(self.find(window, "field_model").property("text"), "gpt-4o-mini")
        self.assertEqual(self.find(window, "field_base_url").property("text"), "https://openai.example.com/v1")
        self.assertEqual(warnings, [])

    def test_top_bar_model_switcher_switches_immediately(self):
        from PySide6.QtTest import QTest
        config = SimpleNamespace(username="13800001234", password="secret", api_key="sk-one",
                                 base_url="https://api.deepseek.com/v1", model="deepseek-chat")
        controller = WorkbenchController(driver=None, solver=None, bot=SimpleNamespace(config=config), app_globals={})
        self.addCleanup(controller._closed.set)
        controller._ready = True
        editor = ConfigEditor(self.path, on_saved=controller.apply_config)
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        bridge.config_editor = editor
        bridge.refresh(force=True)
        window, warnings = self.load("Main.qml", editor, bridge)
        window.setProperty("width", 1280)
        window.setProperty("height", 820)
        window.setProperty("currentPage", 0)
        QTest.qWait(80)
        name = self.find(window, "modelName")
        self.assertEqual(name.property("text"), "DeepSeek 主力")
        self.click(window, self.find(window, "modelSwitcher"))
        menu = self.find(window, "modelSwitcherMenu")
        self.assertTrue(menu.property("opened"))
        QTest.qWait(250)  # 等弹出动画结束、选项完成布局
        self.click(window, self.find(window, "modelOption_p2"))
        QTest.qWait(40)
        self.assertEqual(name.property("text"), "Gemini Flash")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["active_model_id"], "p2")
        self.assertEqual(controller.bot.config.model, "gemini-2.5-flash")
        self.assertIn("Gemini Flash", bridge.notice)
        # 「管理 / 新增模型配置…」直达配置窗口的模型分组
        self.click(window, self.find(window, "modelSwitcher"))
        self.click(window, self.find(window, "manageModelProfiles"))
        from PySide6.QtGui import QGuiApplication
        config_window = next(w for w in QGuiApplication.topLevelWindows() if w.objectName() == "configWindow" and w.isVisible())
        self.assertEqual(config_window.property("activeTab"), "models")
        config_window.close()
        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
