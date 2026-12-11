"""保存配置后免重启热生效：Config.from_dict、各组件 apply_config、工作台协调与配置窗口。

不连接课程平台、不发起网络请求（OpenAI 客户端只构造不调用）。
"""

import json
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unipus_helper import app_runtime
from unipus_helper.app_runtime import Config
from unipus_helper.browser import get_spec
from unipus_helper.native_ui import ConfigEditor
from unipus_helper.solver import AISolver
from unipus_helper.ucampus_bot import UCampusBot
from unipus_helper.workbench_controller import WorkbenchController


def raw_config(**overrides):
    data = {
        "url": "https://uai.unipus.cn/sso/index.html", "username": "", "password": "",
        "token_full": "", "api_key": "", "base_url": "", "model": "",
        "max_tokens": 32768, "temperature": 0.3, "record_score_threshold": 70,
        "score_threshold": 80, "skip_record_mode": "off", "debug_mode": False,
        "tts_engine": "auto", "tts_voice": "", "tts_proxy": "", "browser": "edge",
        "screenshot": False, "answer_api_enabled": False, "study_pacing_enabled": False,
        "reading_speed_wpm": 220, "typing_speed_cpm": 180,
    }
    data.update(overrides)
    return data


AI = {"api_key": "sk-old", "base_url": "https://api.example.com/v1", "model": "model-a"}


def make_bot(config):
    """已通过「账号管理」登录的 bot：config.json 里没有账号密码，凭据由 activate_account 注入。"""
    bot = UCampusBot.__new__(UCampusBot)
    bot.config = replace(config, username="13800138000", password="secret")
    bot.browser = get_spec(bot.config.browser)
    bot.driver = None
    return bot


class HotReloadBase(unittest.TestCase):
    def setUp(self):
        self._debug = app_runtime.DEBUG_MODE
        self.addCleanup(setattr, app_runtime, "DEBUG_MODE", self._debug)

    def make_controller(self, **overrides):
        config = Config.from_dict(raw_config(**overrides))
        bot = make_bot(config)
        solver = AISolver(MagicMock(), bot.config)
        controller = WorkbenchController(bot=bot, solver=solver, app_globals={"APP_VERSION": "9.9.9"})
        self.addCleanup(controller._closed.set)
        return controller, bot, solver


class ConfigFromDictTests(HotReloadBase):
    def test_from_dict_matches_from_json_and_flips_debug_mode(self):
        data = raw_config(debug_mode=True, score_threshold="95", answer_api_enabled="off", **AI)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            from_json = Config.from_json(str(path))
        self.assertTrue(app_runtime.DEBUG_MODE)
        snapshot = dict(data)
        self.assertEqual(Config.from_dict(data), from_json)
        self.assertEqual(data, snapshot, "from_dict 不应修改传入的字典")
        self.assertEqual(from_json.score_threshold, 95.0)
        self.assertFalse(from_json.answer_api_enabled)
        Config.from_dict(raw_config(debug_mode=False))
        self.assertFalse(app_runtime.DEBUG_MODE)
        Config.from_dict(raw_config(debug_mode=True))
        self.assertTrue(app_runtime.DEBUG_MODE)

    def test_from_dict_keeps_validation_messages(self):
        with self.assertRaisesRegex(ValueError, "score_threshold 必须是 0–100 之间的分数"):
            Config.from_dict(raw_config(score_threshold=150))
        with self.assertRaisesRegex(ValueError, "阅读速度和输入速度必须是 30–600 之间的整数"):
            Config.from_dict(raw_config(typing_speed_cpm=10))


class ControllerHotReloadTests(HotReloadBase):
    def test_login_credentials_survive_hot_reload(self):
        controller, bot, solver = self.make_controller(**AI)
        result = controller.apply_config(raw_config(screenshot=True, **dict(AI, model="model-b")))
        self.assertTrue(result["ok"])
        self.assertEqual(result["message"], "配置已保存并立即生效")
        self.assertEqual((bot.config.username, bot.config.password), ("13800138000", "secret"))
        self.assertIs(solver.config, bot.config)
        self.assertEqual(solver.config.model, "model-b")
        self.assertTrue(solver.config.screenshot)

    def test_ai_client_updates_in_place_and_keeps_context(self):
        controller, bot, solver = self.make_controller()
        client = solver.ai_client
        self.assertFalse(client.enabled)
        self.assertEqual(controller.snapshot()["apiStatus"], "未配置 API")
        client.conversation_history.append({"role": "user", "content": "q"})
        client.material_messages.append({"role": "user", "content": "passage"})

        controller.apply_config(raw_config(**AI))
        self.assertIs(solver.ai_client, client)
        self.assertTrue(client.enabled)
        self.assertIsNotNone(client.client)
        self.assertEqual(len(client.conversation_history), 1)
        self.assertEqual(len(client.material_messages), 1)
        self.assertIs(solver._processed_audio_context, client.material_messages)
        snapshot = controller.snapshot()
        self.assertEqual((snapshot["apiStatus"], snapshot["model"]), ("未检测", "model-a"))

        first = client.client
        controller._api_status, controller._api_ok = "接口正常 · 0.3 s", True
        controller.apply_config(raw_config(temperature=0.9, max_tokens=4096, **AI))
        self.assertIs(client.client, first, "只改生成参数不重建客户端")
        self.assertEqual((client.config.temperature, client.config.max_tokens), (0.9, 4096))
        self.assertEqual(controller.snapshot()["apiStatus"], "接口正常 · 0.3 s",
                         "接口没变时保留上次检测结果")

        controller.apply_config(raw_config(**dict(AI, model="model-b")))
        self.assertIs(client.client, first)
        self.assertEqual(controller.snapshot()["apiStatus"], "未检测")
        self.assertEqual(controller.snapshot()["model"], "model-b")

        controller.apply_config(raw_config(**dict(AI, api_key="sk-new", model="model-b")))
        self.assertIsNot(client.client, first)
        self.assertEqual(client.client.api_key, "sk-new")

        controller.apply_config(raw_config())
        self.assertFalse(client.enabled)
        self.assertIsNone(client.client)
        self.assertEqual(controller.snapshot()["apiStatus"], "未配置 API")

    def test_video_handler_client_follows_config(self):
        controller, bot, solver = self.make_controller()
        self.assertIsNone(solver.video_handler.analyzer_client)
        controller.apply_config(raw_config(**AI))
        self.assertIs(solver.video_handler.config, solver.config)
        self.assertIsNotNone(solver.video_handler.analyzer_client)
        controller.apply_config(raw_config())
        self.assertIsNone(solver.video_handler.analyzer_client)

    def test_study_pacing_toggles_reading_hook_and_typing_interval(self):
        controller, bot, solver = self.make_controller()
        self.assertIsNone(getattr(solver.ai_client, "reading_pause", None))
        controller.apply_config(raw_config(study_pacing_enabled=True, reading_speed_wpm=300,
                                           typing_speed_cpm=240))
        self.assertEqual(solver.ai_client.reading_pause, solver._wait_for_reading_passage)
        self.assertAlmostEqual(solver.executor.typing_interval, 60 / 240)
        self.assertAlmostEqual(solver.publish_executor.typing_interval, 60 / 240)
        self.assertEqual(solver.config.reading_speed_wpm, 300)
        controller.apply_config(raw_config(study_pacing_enabled=False))
        self.assertIsNone(solver.ai_client.reading_pause)
        self.assertEqual(solver.executor.typing_interval, 0.0)
        self.assertEqual(solver.publish_executor.typing_interval, 0.0)

    def test_tts_settings_apply_to_shared_engine(self):
        controller, bot, solver = self.make_controller()
        tts = solver.tts_engine
        self.assertIs(solver.executor.tts, tts)
        self.assertIs(solver.publish_executor.tts, tts)
        tts._cache["k"] = ("mp3", b"data")
        tts._edge_failures = 2
        controller.apply_config(raw_config(tts_engine="SAPI", tts_voice="Zira",
                                           tts_proxy="http://127.0.0.1:7890"))
        self.assertEqual((tts.engine, tts.voice, tts.proxy), ("sapi", "Zira", "http://127.0.0.1:7890"))
        self.assertEqual(tts._cache, {})
        self.assertEqual(tts._edge_failures, 0)
        tts._cache["k"] = ("wav", b"data")
        controller.apply_config(raw_config(tts_engine="sapi", tts_voice="Zira",
                                           tts_proxy="http://127.0.0.1:7890"))
        self.assertIn("k", tts._cache, "TTS 设置没变时保留音频缓存")

    def test_answer_api_toggle(self):
        controller, bot, solver = self.make_controller()
        api = solver.answer_api
        api.stats["used"] = 3
        self.assertFalse(api.enabled)
        controller.apply_config(raw_config(answer_api_enabled=True, answer_api_timeout=500,
                                           answer_api_cache=False))
        self.assertTrue(api.enabled)
        self.assertEqual(api.reason, "尚未准备")
        self.assertEqual(api.timeout, 120.0)
        self.assertFalse(api.cache.enabled)
        self.assertTrue(controller.snapshot()["answerApiEnabled"])
        api.active = True
        controller.apply_config(raw_config(answer_api_enabled=False))
        self.assertFalse(api.enabled)
        self.assertFalse(api.active)
        self.assertEqual(api.reason, "已在配置里关闭官方答案接口")
        self.assertEqual(api.stats["used"], 3)
        self.assertFalse(controller.snapshot()["answerApiEnabled"])

    def test_answer_api_dependency_failure_stays_disabled(self):
        controller, bot, solver = self.make_controller(answer_api_enabled=True)
        solver.answer_api._disable_for_dependency("缺少 pycryptodome")
        controller.apply_config(raw_config(answer_api_enabled=True))
        self.assertFalse(solver.answer_api.enabled)
        self.assertEqual(solver.answer_api.reason, "缺少 pycryptodome")

    def test_score_threshold_recolours_tasks_immediately(self):
        controller, bot, solver = self.make_controller()
        controller._tasks = [{"id": "t1", "l1_title": "Task", "status": "done", "is_scored": True,
                              "score": 90, "score_state": "confirmed", "score_source": "record"}]
        task = controller.snapshot()["tasks"][0]
        self.assertFalse(task["score_abnormal"])
        controller.apply_config(raw_config(score_threshold=95))
        task = controller.snapshot()["tasks"][0]
        self.assertTrue(task["score_abnormal"])
        self.assertTrue(task["redo_selectable"])

    def test_screenshot_and_skip_record_mode(self):
        controller, bot, solver = self.make_controller()
        self.assertEqual(solver._skip_record_mode(), "off")
        controller.apply_config(raw_config(screenshot=True, skip_record_mode="all"))
        self.assertTrue(solver.config.screenshot)
        self.assertEqual(solver._skip_record_mode(), "all")

    def test_browser_switch_message_depends_on_running_browser(self):
        controller, bot, solver = self.make_controller()
        result = controller.apply_config(raw_config(browser="chrome"))
        self.assertEqual(bot.browser.key, "chrome")
        self.assertEqual(result["message"], "配置已保存并立即生效")

        bot.driver = MagicMock()
        controller.driver = bot.driver
        result = controller.apply_config(raw_config(browser="edge"))
        self.assertEqual(bot.browser.key, "edge")
        self.assertIn("重启浏览器", result["message"])

    def test_login_url_change_waits_for_next_login_when_logged_in(self):
        controller, bot, solver = self.make_controller()
        controller._ready = True
        result = controller.apply_config(raw_config(url="https://example.com/login"))
        self.assertEqual(bot.config.url, "https://example.com/login")
        self.assertIn("下次登录", result["message"])

    def test_busy_message_and_no_solver_before_login(self):
        controller, bot, solver = self.make_controller()
        controller._operation = "run"
        self.assertIn("进行中的步骤完成后", controller.apply_config(raw_config(model=""))["message"])
        controller._operation = None
        controller.solver = None
        controller.apply_config(raw_config(**AI))
        self.assertEqual(bot.config.model, "model-a")
        self.assertEqual(bot.config.username, "13800138000")

    def test_stale_api_probe_result_is_discarded(self):
        controller, bot, solver = self.make_controller(**AI)
        started, release = threading.Event(), threading.Event()

        def slow_probe(config):
            started.set()
            release.wait(5)
            return 100

        controller._api_request = slow_probe
        controller.test_api()
        self.assertTrue(started.wait(5))
        controller.apply_config(raw_config(**dict(AI, model="model-b")))
        self.assertFalse(controller.snapshot()["apiTesting"])
        release.set()
        for worker in [t for t in threading.enumerate() if t.name == "workbench-api"]:
            worker.join(5)
        self.assertEqual(controller.snapshot()["apiStatus"], "未检测")

    def test_solver_built_during_login_gets_latest_config(self):
        controller, bot, solver = self.make_controller()
        stale = AISolver(MagicMock(), bot.config)
        controller.apply_config(raw_config(screenshot=True, **AI))
        with controller._lock:
            controller._sync_solver_config(stale)
        self.assertIs(stale.config, bot.config)
        self.assertTrue(stale.ai_client.enabled)

    def test_fallback_for_bot_without_apply_config(self):
        from types import SimpleNamespace
        old = replace(Config.from_dict(raw_config()), username="u1", password="p1")
        bot = SimpleNamespace(config=old)
        solver = SimpleNamespace(config=old)
        controller = WorkbenchController(bot=bot, solver=solver)
        self.addCleanup(controller._closed.set)
        controller.apply_config(raw_config(model="m", api_key="k", base_url="https://b"))
        self.assertEqual((bot.config.username, bot.config.password, bot.config.model), ("u1", "p1", "m"))
        self.assertIs(solver.config, bot.config)


class ConfigEditorCallbackTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtGui import QGuiApplication
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "config.json"
        self.path.write_text(json.dumps(raw_config(**AI)), encoding="utf-8")

    def test_save_calls_callback_with_written_file(self):
        calls, messages, changes = [], [], []
        editor = ConfigEditor(self.path, on_saved=lambda data: calls.append(data) or {
            "ok": True, "message": "配置已保存并立即生效"})
        editor.saved.connect(lambda message, ok: messages.append((message, ok)))
        editor.valuesChanged.connect(lambda: changes.append(1))
        editor.save({"model": "model-b", "token_full": "'tok'"})
        self.assertEqual(calls[0]["model"], "model-b")
        self.assertEqual(calls[0]["token_full"], "tok", "回调拿到的是落盘后的内容")
        self.assertEqual(messages, [("配置已保存并立即生效", True)])
        self.assertEqual(changes, [1])

    def test_callback_failure_keeps_saved_file(self):
        def boom(data):
            raise ValueError("bad")

        messages = []
        editor = ConfigEditor(self.path, on_saved=boom)
        editor.saved.connect(lambda message, ok: messages.append((message, ok)))
        editor.save({"model": "model-c"})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["model"], "model-c")
        self.assertFalse(messages[0][1])
        self.assertIn("热更新失败", messages[0][0])

    def test_without_callback_keeps_restart_hint(self):
        messages = []
        editor = ConfigEditor(self.path)
        editor.saved.connect(lambda message, ok: messages.append(message))
        editor.save({})
        self.assertTrue(editor.completed)
        self.assertEqual(messages, ["配置已保存，重新启动后生效"])

    def test_reload_reads_disk_and_notifies(self):
        changes = []
        editor = ConfigEditor(self.path)
        editor.valuesChanged.connect(lambda: changes.append(1))
        self.path.write_text(json.dumps(raw_config(model="disk-model")), encoding="utf-8")
        editor.reload()
        self.assertEqual(editor.values["model"], "disk-model")
        self.assertEqual(changes, [1])


class ConfigEditorQmlTests(unittest.TestCase):
    def test_reopened_window_discards_unsaved_edits(self):
        from PySide6.QtCore import QObject, QUrl
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtTest import QTest
        from unipus_helper.paths import QML_DIR

        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QGuiApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.json"
        path.write_text(json.dumps(raw_config(**AI)), encoding="utf-8")
        editor = ConfigEditor(path)
        engine = QQmlApplicationEngine()
        engine.addImportPath(str(QML_DIR))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        engine.rootContext().setContextProperty("configEditor", editor)
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "ConfigEditor.qml")))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        self.addCleanup(engine.deleteLater)
        self.addCleanup(window.close)
        QTest.qWait(50)
        def find(name):
            pending = [window.property("contentItem")]
            while pending:
                item = pending.pop()
                if item.objectName() == name:
                    return item
                pending.extend(item.childItems())
            return window.findChild(QObject, name)

        model = find("field_model")
        debug = find("field_debug_mode")
        self.assertEqual(model.property("text"), "model-a")
        model.setProperty("text", "typed-but-not-saved")
        window.setProperty("notice", "旧提示")
        window.setProperty("visible", False)
        path.write_text(json.dumps(raw_config(debug_mode=True, **dict(AI, model="disk-model"))),
                        encoding="utf-8")
        window.setProperty("visible", True)
        QTest.qWait(50)
        self.assertEqual(model.property("text"), "disk-model")
        self.assertTrue(debug.property("checked"))
        self.assertEqual(window.property("notice"), "")
        self.assertEqual(warnings, [])
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
