"""账号管理：本地账号存储、按所选账号登录与切换。"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Property, Signal, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from unipus_helper.accounts import AccountStore, mask_username
from unipus_helper.native_ui import NativeBridge
from unipus_helper.paths import QML_DIR
from unipus_helper.workbench_controller import WorkbenchController


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "sub" / "accounts.json"

    def test_add_update_remove_persist(self):
        store = AccountStore(self.path)
        first = store.add(" 13800001111 ", "pw1", "本人")
        second = store.add("student02", "pw2")
        self.assertEqual(first["username"], "13800001111")

        reloaded = AccountStore(self.path)
        self.assertEqual([a["username"] for a in reloaded.accounts()], ["13800001111", "student02"])

        reloaded.update(first["id"], "13800001111", "", "室友")  # 密码留空 = 不修改
        account = AccountStore(self.path).get(first["id"])
        self.assertEqual(account["password"], "pw1")
        self.assertEqual(account["label"], "室友")

        self.assertTrue(reloaded.remove(second["id"]))
        self.assertFalse(reloaded.remove(second["id"]))
        self.assertEqual(len(AccountStore(self.path).accounts()), 1)

    def test_validation(self):
        store = AccountStore(self.path)
        with self.assertRaises(ValueError):
            store.add("", "pw")
        with self.assertRaises(ValueError):
            store.add("user", "")
        store.add("User", "pw")
        with self.assertRaises(ValueError):
            store.add("user", "pw")  # 账号不区分大小写去重
        other = store.add("other", "pw")
        with self.assertRaises(ValueError):
            store.update(other["id"], "USER", "", "")

    def test_legacy_import_happens_once(self):
        store = AccountStore(self.path)
        imported = store.import_legacy("legacy-user", "secret")
        self.assertEqual(imported["username"], "legacy-user")
        store.remove(imported["id"])
        self.assertIsNone(AccountStore(self.path).import_legacy("legacy-user", "secret"))
        self.assertEqual(AccountStore(self.path).accounts(), [])

    def test_legacy_import_skips_empty_credentials(self):
        store = AccountStore(self.path)
        self.assertIsNone(store.import_legacy("", ""))
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["legacy_imported"], True)

    def test_corrupt_file_is_treated_as_empty(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(AccountStore(self.path).accounts(), [])

    def test_mask_username(self):
        self.assertEqual(mask_username("13800001111"), "138••••1111")
        self.assertEqual(mask_username("abc"), "a••••c")


class _FakeBot:
    def __init__(self, login_ok=True):
        self.config = SimpleNamespace(username="", password="", model="")
        self.login_ok = login_ok
        self.activated = []
        self.release = threading.Event()
        self.release.set()

    def activate_account(self, username, password):
        self.release.wait(5)
        self.config = SimpleNamespace(username=username, password=password, model="")
        self.activated.append((username, password))
        return object(), SimpleNamespace(config=self.config, request_stop=lambda: None)

    def _login(self):
        return self.login_ok


class AccountLoginControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = AccountStore(Path(self.tmp.name) / "accounts.json")
        self.alice = self.store.add("alice-0001", "pw-a", "A")
        self.bob = self.store.add("bob-00002", "pw-b")

    def _controller(self, bot):
        controller = WorkbenchController(bot=bot)
        controller.account_store = self.store
        self.addCleanup(controller.close)
        return controller

    @staticmethod
    def _wait_idle(controller, timeout=5):
        deadline = time.monotonic() + timeout
        while controller.snapshot()["busy"] and time.monotonic() < deadline:
            time.sleep(0.02)

    def test_starts_logged_out(self):
        controller = self._controller(_FakeBot())
        state = controller.snapshot()
        self.assertFalse(state["ready"])
        self.assertEqual(state["status"], "未登录")
        self.assertEqual(state["account"], "未登录账号")
        self.assertIn("账号管理", controller.restart_browser()["error"])

    def test_login_selected_account_then_switch(self):
        bot = _FakeBot()
        controller = self._controller(bot)
        self.assertTrue(controller.login_account(self.alice["id"])["ok"])
        self._wait_idle(controller)
        state = controller.snapshot()
        self.assertTrue(state["ready"])
        self.assertEqual(state["activeAccountId"], self.alice["id"])
        self.assertEqual(bot.activated, [("alice-0001", "pw-a")])
        rows = {row["id"]: row for row in controller.account_rows()}
        self.assertTrue(rows[self.alice["id"]]["active"])
        self.assertNotEqual(rows[self.alice["id"]]["lastLogin"], "")
        self.assertFalse(rows[self.bob["id"]]["active"])

        self.assertEqual(controller.login_account(self.alice["id"]).get("notice"), "当前已登录该账号")
        self.assertEqual(len(bot.activated), 1)

        controller._tasks = [{"id": "t1"}]
        controller._selected = {"t1"}
        self.assertTrue(controller.login_account(self.bob["id"])["ok"])
        self._wait_idle(controller)
        self.assertEqual(bot.activated[-1], ("bob-00002", "pw-b"))
        self.assertEqual(controller.snapshot()["activeAccountId"], self.bob["id"])
        self.assertEqual(controller._tasks, [])  # 切换账号清空上一个账号的任务
        self.assertEqual(controller._selected, set())

    def test_failed_login_reports_error(self):
        controller = self._controller(_FakeBot(login_ok=False))
        controller.login_account(self.alice["id"])
        self._wait_idle(controller)
        state = controller.snapshot()
        self.assertFalse(state["ready"])
        self.assertEqual(state["status"], "登录失败")
        self.assertTrue(state["error"])

    def test_cannot_switch_or_edit_while_logging_in(self):
        bot = _FakeBot()
        bot.release.clear()
        controller = self._controller(bot)
        controller.login_account(self.alice["id"])
        try:
            self.assertFalse(controller.login_account(self.bob["id"])["ok"])
            self.assertFalse(controller.remove_account(self.alice["id"])["ok"])
            self.assertFalse(controller.update_account(self.alice["id"], "x", "", "")["ok"])
            self.assertTrue(controller.account_rows()[0]["loggingIn"])
        finally:
            bot.release.set()
        self._wait_idle(controller)

    def test_add_and_remove_through_controller(self):
        controller = self._controller(_FakeBot())
        self.assertFalse(controller.add_account("alice-0001", "x")["ok"])
        result = controller.add_account("carol-0003", "pw-c", "C")
        self.assertTrue(result["ok"])
        self.assertEqual(len(controller.account_rows()), 3)
        self.assertTrue(controller.remove_account(result["id"])["ok"])
        self.assertEqual(len(controller.account_rows()), 2)

    def test_password_never_exposed_in_rows(self):
        controller = self._controller(_FakeBot())
        for row in controller.account_rows():
            self.assertNotIn("password", row)


class AccountPageQmlTests(unittest.TestCase):
    def test_account_page_is_default_and_logs_in_selected_account(self):
        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QGuiApplication([])
        state = WorkbenchController().snapshot()
        rows = [
            {"id": "a", "username": "alice-0001", "maskedUsername": "ali••••0001", "label": "本人",
             "lastLogin": "2026-12-01 10:00", "active": False, "loggingIn": False},
            {"id": "b", "username": "bob-00002", "maskedUsername": "bob••••0002", "label": "",
             "lastLogin": "", "active": False, "loggingIn": False},
        ]

        class StaticController:
            def __init__(self):
                self.logins = []

            def snapshot(self):
                return copy.deepcopy(state)

            def account_rows(self):
                return copy.deepcopy(rows)

            def login_account(self, account_id):
                self.logins.append(account_id)
                state.update(busy=True, operation="login", status="正在登录")
                return {"ok": True}

        class StaticConfig(QObject):
            saved = Signal(str, bool)
            firstRun = Property(bool, lambda self: False, constant=True)
            values = Property("QVariantMap", lambda self: {}, constant=True)

        controller = StaticController()
        bridge = NativeBridge(controller)
        bridge.timer.stop()
        engine = QQmlApplicationEngine()
        engine.addImportPath(str(QML_DIR))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        engine.rootContext().setContextProperty("configEditor", StaticConfig(engine))
        engine.rootContext().setContextProperty("workbench", bridge)
        engine.rootContext().setContextProperty("taskModel", bridge.task_model)
        engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        self.addCleanup(engine.deleteLater)
        self.addCleanup(lambda: (window.setProperty("allowQuit", True), window.close()))
        QTest.qWait(60)

        self.assertEqual(window.property("currentPage"), 2)
        manager = window.findChild(QQuickItem, "accountManager")
        self.assertTrue(manager.isVisible())
        self.assertFalse(window.findChild(QQuickItem, "taskSurface").isVisible())
        self.assertEqual(window.findChild(QQuickItem, "accountList").property("count"), 2)
        # 最近登录过的账号被默认选中
        self.assertEqual(manager.property("selectedId"), "a")

        manager.setProperty("selectedId", "b")
        button = window.findChild(QQuickItem, "loginAccount")
        self.assertTrue(button.property("enabled"))
        button.clicked.emit()
        QTest.qWait(20)
        self.assertEqual(controller.logins, ["b"])
        self.assertTrue(window.property("goToTasksAfterLogin"))
        self.assertEqual(window.property("currentPage"), 2)  # 登录中留在账号管理页

        state.update(busy=False, operation=None, status="就绪", ready=True)  # 登录成功
        bridge.refresh(force=True)
        QTest.qWait(20)
        self.assertEqual(window.property("currentPage"), 0)
        self.assertFalse(window.property("goToTasksAfterLogin"))
        self.assertEqual([w for w in warnings if "AccountManager" in w], [])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
