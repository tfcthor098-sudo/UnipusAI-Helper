from __future__ import annotations

import logging
import json
import os
import signal
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, Property,
                            QTimer, Qt, QUrl, Signal, Slot, QtMsgType, qInstallMessageHandler)
from PySide6.QtGui import QDesktopServices, QFont, QFontDatabase, QGuiApplication, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from shiboken6 import delete as delete_qt_object

from .model_profiles import (activate_model_profile, active_model_name, clean_profiles,
                             merge_top_into_active, normalize_model_profiles, public_profile_summaries,
                             validate_model_profiles)
from .mcp_panel import McpPanelBridge
from .log_sections import (SECTION_IDS, format_ai_diagnostic_bundle, format_entry_context,
                           format_plain_section_text, format_section_copy, format_selected_entries,
                           format_single_entry, format_timeline_copy, scrub_paths, section_entries,
                           section_summaries, section_title)
from .paths import PROJECT_ROOT, QML_DIR
from .record_skip import normalize_skip_record_mode
from .run_history import filter_entries_by_run, filter_incidents_by_run
from .system_tray import SystemTray
from .task_grading import score_text
from .workbench_controller import WorkbenchController


DEFAULT_CONFIG = {
    "username": "",
    "password": "",
    "url": "https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome",
    "token_full": "",
    "api_key": "",
    "base_url": "",
    "model": "",
    "max_tokens": 32768,
    "temperature": 0.3,
    "record_score_threshold": 70,
    "score_threshold": 80,
    "skip_record_mode": "off",
    "debug_mode": False,
    "tts_engine": "auto",
    "tts_voice": "",
    "tts_proxy": "",
    "browser": "edge",
    "screenshot": False,
    "answer_api_enabled": False,
    "study_pacing_enabled": False,
    "reading_speed_wpm": 220,
    "typing_speed_cpm": 180,
}


def config_bool(value, default=False):
    """布尔配置归一化：兼容 JSON 布尔、0/1 与 "false"/"off" 这类字符串。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("", "none", "null"):
        return default
    return text not in ("0", "false", "no", "off", "disabled", "disable")


def load_config(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        merged = dict(DEFAULT_CONFIG)
        merged.update(cfg)
        merged["answer_api_enabled"] = config_bool(merged["answer_api_enabled"])
        return normalize_model_profiles(merged)
    return normalize_model_profiles(DEFAULT_CONFIG)


def save_config(path, data: dict):
    out = dict(data)
    token = out.get("token_full", "")
    if token and isinstance(token, str):
        token = token.strip()
        if (token.startswith("'") and token.endswith("'")) or (
            token.startswith('"') and token.endswith('"')
        ):
            token = token[1:-1].strip()
        out["token_full"] = token

    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    return True


class ConfigEditor(QObject):
    saved = Signal(str, bool)
    valuesChanged = Signal()

    def __init__(self, path, first_run=False, on_saved=None):
        """on_saved(data) 在写盘成功后调用（主界面传入热更新回调），返回提示文案或 {"ok", "message"}。"""
        super().__init__()
        self.path = path
        self.first_run = first_run
        self.completed = False
        self._on_saved = on_saved
        self.cfg = load_config(path)

    @Property("QVariantMap", notify=valuesChanged)
    def values(self):
        return self.cfg

    @Slot()
    def reload(self):
        """重新从磁盘读取配置：复用的隐藏配置窗口再次打开时丢掉上次未保存的修改。"""
        try:
            self.cfg = load_config(self.path)
        except (OSError, ValueError) as exc:
            self.saved.emit(f"读取配置失败：{exc}", False)
            return
        self.valuesChanged.emit()

    @Property(bool, constant=True)
    def firstRun(self):
        return self.first_run

    @Slot("QVariantMap")
    def save(self, values):
        data = dict(self.cfg)
        data.update(values)
        data.pop("target_accuracy", None)
        with_profiles = isinstance(values.get("model_profiles"), list)
        if with_profiles:  # 新版配置窗口：整份方案列表 + 当前启用方案
            ok, message = validate_model_profiles(values["model_profiles"], str(values.get("active_model_id") or ""))
            if not ok:
                self.saved.emit(message, False)
                return
            data["model_profiles"] = clean_profiles(values["model_profiles"])
            data = normalize_model_profiles(data)
            if not data["model_profiles"]:  # 删光方案 = 不用 AI（只用官方答案接口）
                data.update(api_key="", base_url="", model="")
        for key in DEFAULT_CONFIG:
            if key in ("debug_mode", "screenshot", "answer_api_enabled", "study_pacing_enabled"):
                continue
            if key in data:
                data[key] = str(data[key]).strip()
        ai_fields = (("api_key", "API Key"), ("base_url", "API 地址"), ("model", "模型名称"))
        filled_ai = [key for key, _ in ai_fields if data.get(key)]
        if 0 < len(filled_ai) < len(ai_fields):
            missing_ai = [label for key, label in ai_fields if not data.get(key)]
            self.saved.emit("如需启用 AI，请补全：" + "、".join(missing_ai), False)
            return
        data["debug_mode"] = bool(data.get("debug_mode", False))
        data["screenshot"] = bool(data.get("screenshot", False))
        data["answer_api_enabled"] = config_bool(data.get("answer_api_enabled"))
        data["study_pacing_enabled"] = config_bool(data.get("study_pacing_enabled", False), False)
        try:
            data["max_tokens"] = int(data["max_tokens"])
        except (ValueError, TypeError):
            data["max_tokens"] = 32768
        try:
            data["temperature"] = float(data["temperature"])
        except (ValueError, TypeError):
            data["temperature"] = 0.3
        for key, label in (("reading_speed_wpm", "阅读速度"),
                           ("typing_speed_cpm", "输入速度")):
            try:
                data[key] = int(data[key])
                if not 30 <= data[key] <= 600:
                    raise ValueError
            except (ValueError, TypeError):
                self.saved.emit(f"{label}必须是 30–600 之间的整数", False)
                return
        for key, label in (("record_score_threshold", "录音、朗读达标分"),
                           ("score_threshold", "其余题型达标分")):
            try:
                data[key] = float(data[key])
                if not 0 <= data[key] <= 100:
                    raise ValueError
            except (ValueError, TypeError):
                self.saved.emit(f"{label}必须是 0–100 之间的分数", False)
                return
        try:
            data["skip_record_mode"] = normalize_skip_record_mode(data.get("skip_record_mode", "off"))
        except ValueError as exc:
            self.saved.emit(str(exc), False)
            return
        if not with_profiles:  # 旧式调用只改顶层字段：同步进当前启用方案
            data = merge_top_into_active(data, values)
        try:
            save_config(self.path, data)
        except Exception as exc:
            self.saved.emit(f"保存失败：{exc}", False)
            return
        self.cfg = data
        self.completed = True
        message, ok = ("配置已保存", True) if self.first_run else self._apply_saved()
        self.saved.emit(message, ok)
        self.valuesChanged.emit()

    @Slot(str, result=str)
    def activateModelProfile(self, profile_id):
        """一键切换模型方案并立即热生效；成功返回提示文案，失败返回以「!」开头的错误。"""
        try:
            new_cfg, profile = activate_model_profile(load_config(self.path), str(profile_id or ""))
            save_config(self.path, new_cfg)
        except (OSError, ValueError) as exc:
            return f"!切换模型失败：{exc}"
        self.cfg = new_cfg
        message, ok = self._apply_saved()
        self.valuesChanged.emit()
        name = profile.get("name") or profile.get("model") or "未命名方案"
        return f"已切换模型为「{name}」并立即生效" if ok else f"!已切换为「{name}」，{message}"

    def _apply_saved(self):
        """写盘成功后热更新运行中的程序；失败时配置已落盘，提示重启后生效。"""
        if not callable(self._on_saved):
            return "配置已保存，重新启动后生效", True
        try:
            # 读回刚写入的文件，与冷启动 Config.from_json 看到的内容完全一致。
            with open(self.path, "r", encoding="utf-8") as f:
                written = json.load(f)
            result = self._on_saved(written)
        except Exception as exc:  # noqa: BLE001
            return f"配置已保存，热更新失败（重启后生效）：{exc}", False
        if isinstance(result, dict):
            return (str(result.get("message") or "配置已保存并立即生效"), bool(result.get("ok", True)))
        return (str(result) if result else "配置已保存并立即生效"), True


def setup_first_run():
    QQuickStyle.setStyle("Basic")
    app = QGuiApplication.instance() or QApplication(sys.argv[:1])
    configure_ui_font(app)
    editor = ConfigEditor(PROJECT_ROOT / "config.json", first_run=True)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("configEditor", editor)
    engine.load(QUrl.fromLocalFile(str(QML_DIR / "ConfigEditor.qml")))
    if not engine.rootObjects():
        raise RuntimeError("配置界面加载失败")
    app.exec()
    delete_qt_object(engine)
    return app, editor.completed


def show_environment_repair(checker):
    app = QGuiApplication.instance() or QApplication(sys.argv[:1])
    dialog = QMessageBox()
    dialog.setIcon(QMessageBox.Icon.Warning)
    dialog.setWindowTitle("补齐运行环境")
    dialog.setText("\n".join(issue.strip() for issue in checker.issues))
    actions = {}
    if not checker.browser.detect_install_path() and checker.browser.supports_auto_install:
        actions[dialog.addButton(f"安装 {checker.browser.display_name}", QMessageBox.ButtonRole.ActionRole)] = "1"
    if any("ffmpeg" in issue.casefold() for issue in checker.issues):
        if not checker.ffmpeg_path:
            actions[dialog.addButton("下载 FFmpeg", QMessageBox.ButtonRole.ActionRole)] = "2"
        actions[dialog.addButton("选择已安装的 FFmpeg", QMessageBox.ButtonRole.ActionRole)] = "4"
    actions[dialog.addButton("安装说明", QMessageBox.ButtonRole.HelpRole)] = "5"
    dialog.addButton(QMessageBox.StandardButton.Close)
    dialog.exec()
    return actions.get(dialog.clickedButton(), "Q")


def choose_ffmpeg_path():
    app = QGuiApplication.instance() or QApplication(sys.argv[:1])
    path, _ = QFileDialog.getOpenFileName(None, "选择 FFmpeg", "", "FFmpeg (ffmpeg.exe)")
    return path


def show_environment_help(message: str):
    app = QGuiApplication.instance() or QApplication(sys.argv[:1])
    QMessageBox.information(None, "安装说明", message)


def configure_ui_font(app):
    families = set(QFontDatabase.families())
    preferred = (("Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "Source Han Sans SC")
                 if sys.platform == "win32" else
                 ("PingFang SC", "Noto Sans SC", "Source Han Sans SC", "Microsoft YaHei UI"))
    family = next((name for name in preferred if name in families), app.font().family())
    font = QFont(family, 10, QFont.Weight.Medium)
    font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    app.setFont(font)
    return family


class TaskListModel(QAbstractListModel):
    fields = ("taskId", "title", "isRequired", "status", "chosen", "scored", "statusName",
              "sectionHeader", "selectable", "scoreText", "scoreHint", "hasScore", "scoreAbnormal",
              "redoUnavailable", "questionDetails", "inActiveRound", "queuedNext")
    roles = {Qt.UserRole + i + 1: name.encode() for i, name in enumerate(fields)}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def roleNames(self):
        return self.roles

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        name = self.roles.get(role)
        return self.rows[index.row()].get(name.decode()) if name else None

    def update(self, rows):
        if self.rows and not rows:
            self.beginRemoveRows(QModelIndex(), 0, len(self.rows) - 1)
            self.rows = []
            self.endRemoveRows()
            return
        if rows and not self.rows:
            self.beginInsertRows(QModelIndex(), 0, len(rows) - 1)
            self.rows = rows
            self.endInsertRows()
            return
        if [r["taskId"] for r in rows] != [r["taskId"] for r in self.rows]:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()
            return
        for i, row in enumerate(rows):
            previous = self.rows[i]
            roles = [role for role, name in self.roles.items()
                     if previous.get(name.decode()) != row.get(name.decode())]
            if roles:
                self.rows[i] = row
                self.dataChanged.emit(self.index(i), self.index(i), roles)


class LogListModel(QAbstractListModel):
    """当前日志分区的增量模型。

    250ms 轮询追加日志时只做 beginInsertRows / beginRemoveRows / dataChanged，
    不销毁已有 delegate，正在进行的鼠标框选手势也不会被打断。
    行身份以日志全局递增 id（logId）为准。
    """
    fields = ("logId", "time", "level", "message", "source", "incidentId", "section")
    roles = {Qt.UserRole + i + 1: name.encode() for i, name in enumerate(fields)}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self._positions = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def roleNames(self):
        return self.roles

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        name = self.roles.get(role)
        return self.rows[index.row()].get(name.decode()) if name else None

    @staticmethod
    def _row(entry):
        return {"logId": int(entry.get("id", 0)), "time": entry.get("time", ""),
                "level": entry.get("level", "info"), "message": str(entry.get("message", "")),
                "source": entry.get("source", "") or "", "incidentId": int(entry.get("incidentId") or 0),
                "section": entry.get("section", "") or ""}

    def _reindex(self):
        self._positions = {row["logId"]: i for i, row in enumerate(self.rows)}

    def update(self, entries):
        new_rows = [self._row(entry) for entry in entries]
        new_ids = [row["logId"] for row in new_rows]
        new_set = set(new_ids)
        # 1) 删除已不在本区的行（上限裁剪、切换分区），按连续区间从后往前删
        removed = [i for i, row in enumerate(self.rows) if row["logId"] not in new_set]
        ranges = []
        for i in removed:
            if ranges and ranges[-1][1] == i - 1:
                ranges[-1][1] = i
            else:
                ranges.append([i, i])
        for start, end in reversed(ranges):
            self.beginRemoveRows(QModelIndex(), start, end)
            del self.rows[start:end + 1]
            self.endRemoveRows()
        # 2) 剩余旧行必须是新列表的前缀，否则（顺序异常）整体重置
        kept = [row["logId"] for row in self.rows]
        if kept != new_ids[:len(kept)]:
            self.beginResetModel()
            self.rows = new_rows
            self.endResetModel()
            self._reindex()
            return
        # 3) 内容变化（如诊断报告提示行补全摘要）只发 dataChanged
        for i, row in enumerate(new_rows[:len(kept)]):
            previous = self.rows[i]
            roles = [role for role, name in self.roles.items()
                     if previous.get(name.decode()) != row.get(name.decode())]
            if roles:
                self.rows[i] = row
                self.dataChanged.emit(self.index(i), self.index(i), roles)
        # 4) 新日志追加到尾部
        if len(new_rows) > len(kept):
            self.beginInsertRows(QModelIndex(), len(kept), len(new_rows) - 1)
            self.rows.extend(new_rows[len(kept):])
            self.endInsertRows()
        self._reindex()

    @Slot(int, result=int)
    def idAt(self, row):
        return self.rows[row]["logId"] if 0 <= row < len(self.rows) else -1

    @Slot(int, result=int)
    def indexOfId(self, log_id):
        return self._positions.get(int(log_id), -1)

    @Slot(int, int, result="QVariantList")
    def idsBetween(self, first, last):
        if not self.rows:
            return []
        first, last = sorted((first, last))
        first = max(0, first)
        last = min(len(self.rows) - 1, last)
        return [row["logId"] for row in self.rows[first:last + 1]]

    @Slot(result="QVariantList")
    def allIds(self):
        return [row["logId"] for row in self.rows]

    @Slot("QVariantList", result="QVariantList")
    def existingIds(self, ids):
        result = []
        for value in ids or ():
            try:
                log_id = int(value)
            except (TypeError, ValueError):
                continue
            if log_id in self._positions:
                result.append(log_id)
        return result


def task_section_label(section, title):
    parts = []
    for part in section.split("/"):
        part = part.strip()
        if part and (not parts or part.casefold() != parts[-1].casefold()):
            parts.append(part)
    if parts and parts[-1].casefold() == title.strip().casefold():
        parts.pop()
    return " / ".join(parts)


def task_score_presentation(task):
    value = task.get("score")
    if type(value) in (int, float) and 0 <= value <= 100:
        hint = {
            "records": "分数来自平台学习记录。",
            "player": "分数来自答题页面。",
            "page": "分数来自任务页面（重新查分）；平台学习记录可能尚未同步。",
        }.get(task.get("scoreSource"), "已读取到分数。")
        if task["scored"] is False:
            hint += "平台将此任务标为不计分。"
        return f"{score_text(value)} 分", hint, True
    reason = (task.get("scoreReason") or "").strip()
    if task["scored"] is False:
        return "不计分", reason or "平台将此任务标为不计分，没有可记录的数值。", False
    if task.get("scoreState") == "unavailable":
        return "读取失败", reason or "未能读取平台分数，可返回课程目录后重新扫描。", False
    if task["scored"] is None:
        return "待确认", reason or "尚未确认任务是否计分，也未读到数值。", False
    return "暂无分数", reason or "暂未读到此任务的分数，可在平台学习记录中核对。", False


class NativeBridge(QObject):
    changed = Signal()
    unitsChanged = Signal()
    noticeChanged = Signal()
    accountsChanged = Signal()
    runFinished = Signal("QVariantMap")

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._state = {}
        self._raw_state = None
        self._log_section = "startup"
        self._log_run_id = -1
        self._unread_runs = 0
        self._seen_summary_seq = 0
        self._last_finished_run = {}
        self._units = []
        self._summary = {}
        self._unit = "all"
        self._filter = "all"
        self._query = ""
        self._notice = ""
        self._accounts = []
        self.config_editor = None  # 主界面由 mainloop 注入，用于模型方案快切与摘要
        self.task_model = TaskListModel(self)
        self.log_model = LogListModel(self)
        self.mcp_panel = McpPanelBridge(self)
        self.refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    @Property("QVariantMap", notify=changed)
    def state(self):
        return self._state

    @Property("QVariantList", notify=unitsChanged)
    def units(self):
        return self._units

    @Property("QVariantMap", notify=changed)
    def summary(self):
        return self._summary

    @Property(str, notify=changed)
    def activeUnit(self):
        return self._unit

    @Property(str, notify=changed)
    def activeFilter(self):
        return self._filter

    @Property(str, notify=changed)
    def activeLogSection(self):
        return self._log_section

    @Property(int, notify=changed)
    def activeLogRunId(self):
        return self._log_run_id

    @Property(int, notify=changed)
    def unreadRunCount(self):
        return self._unread_runs

    @Property("QVariantMap", notify=changed)
    def lastFinishedRun(self):
        return self._last_finished_run

    @Property(str, notify=noticeChanged)
    def notice(self):
        return self._notice

    @Property("QVariantList", notify=accountsChanged)
    def accounts(self):
        return self._accounts

    @Property(QObject, constant=True)
    def logModel(self):
        return self.log_model

    @Property(QObject, constant=True)
    def mcp(self):
        return self.mcp_panel

    def _result(self, result):
        if not result.get("ok"):
            self._notice = result.get("error", "操作未完成，请重试")
            self.noticeChanged.emit()
        elif result.get("notice"):
            self._notice = result["notice"]
            self.noticeChanged.emit()
        self.refresh(force=True)

    @Slot(str, str, str, result=str)
    def addAccount(self, username, password, label):
        """成功返回空字符串，失败返回错误提示（由对话框就地显示）。"""
        result = self.controller.add_account(username, password, label)
        self.refresh(force=True)
        return "" if result.get("ok") else result.get("error", "保存失败")

    @Slot(str, str, str, str, result=str)
    def updateAccount(self, account_id, username, password, label):
        result = self.controller.update_account(account_id, username, password, label)
        self.refresh(force=True)
        return "" if result.get("ok") else result.get("error", "保存失败")

    @Slot(str)
    def removeAccount(self, account_id):
        self._result(self.controller.remove_account(account_id))

    @Slot(str, result=bool)
    def loginAccount(self, account_id):
        result = self.controller.login_account(account_id)
        self._result(result)
        return bool(result.get("ok"))

    @Slot()
    def dismissNotice(self):
        self._notice = ""
        self.noticeChanged.emit()

    @Slot()
    def resetFilters(self):
        self._filter = "all"
        self._query = ""
        self.refresh(force=True)

    @Slot(str)
    def chooseUnit(self, unit):
        self._unit = unit
        self.refresh(force=True)

    @Slot(str)
    def chooseFilter(self, value):
        self._filter = value
        self.refresh(force=True)

    @Slot(str)
    def search(self, query):
        self._query = query.casefold().strip()
        self.refresh(force=True)

    @Slot(str, bool)
    def selectTask(self, task_id, chosen):
        self._result(self.controller.set_selection([task_id], chosen))

    @Slot(str)
    def selectVisible(self, mode):
        self._result(self.controller.select_tasks(mode, [r["taskId"] for r in self.task_model.rows]))

    @Slot()
    def toggleVisible(self):
        rows = [r for r in self.task_model.rows if r["selectable"]]
        self._result(self.controller.toggle_selection([r["taskId"] for r in rows]))

    @Slot()
    def clearSelection(self):
        self._result(self.controller.select_tasks("none", [t["id"] for t in self._state["tasks"]]))

    @Slot(bool)
    def excludeUngraded(self, value):
        self._result(self.controller.set_exclude_ungraded(value))

    @Slot(str, result=bool)
    def start(self, action):
        result = self.controller.start_action(action)
        self._result(result)
        return bool(result.get("ok"))

    @Slot()
    def stop(self):
        self._result(self.controller.stop())

    @Slot()
    def clearNextQueue(self):
        if hasattr(self.controller, "clear_next_queue"):
            self._result(self.controller.clear_next_queue())

    @Slot(str, result=bool)
    def switchModelProfile(self, profile_id):
        """顶栏一键切换模型方案：写盘并热更新，主界面只看到不含 API Key 的方案摘要。"""
        editor = self.config_editor
        if editor is None or not hasattr(editor, "activateModelProfile"):
            self._set_notice("当前环境不支持切换模型")
            return False
        message = editor.activateModelProfile(str(profile_id or ""))
        self._set_notice(message.lstrip("!"))
        self.refresh(force=True)
        return not message.startswith("!")

    @Slot()
    def restartBrowser(self):
        self._result(self.controller.restart_browser())

    @Slot()
    def testApi(self):
        self._result(self.controller.test_api())

    @Slot(str)
    def chooseLogSection(self, section):
        if section == "task":
            section = "task_info"
        if section in SECTION_IDS:
            self._log_section = section
            self.refresh(force=True)

    @Slot(int)
    def chooseLogRun(self, run_id):
        self._log_run_id = int(run_id)
        self.refresh(force=True)

    @Slot()
    def markRunsRead(self):
        if self._unread_runs:
            self._unread_runs = 0
            self.changed.emit()

    @Slot("QVariantList", str, result=bool)
    def redoRunTasks(self, task_ids, action_label="重做处理"):
        if not hasattr(self.controller, "start_run_for_ids"):
            self._set_notice("当前环境不支持轮次重做")
            return False
        result = self.controller.start_run_for_ids(list(task_ids or ()), action_label=action_label or "重做处理")
        self._result(result)
        return bool(result.get("ok"))

    @Slot("QVariantList", result=bool)
    def rescoreRunTasks(self, task_ids):
        if not hasattr(self.controller, "start_rescore_for_ids"):
            self._set_notice("当前环境不支持轮次查分")
            return False
        result = self.controller.start_rescore_for_ids(list(task_ids or ()))
        self._result(result)
        return bool(result.get("ok"))

    def _run_meta(self, run_id):
        if run_id is None or int(run_id) < 0:
            return None
        target = int(run_id)
        for run in (self._raw_state or {}).get("logRuns", []):
            if int(run.get("id", -1)) == target:
                return run
        return None

    def _scoped_logs_and_incidents(self, run_id=None):
        raw = self._raw_state or {}
        target = self._log_run_id if run_id is None else int(run_id)
        logs = filter_entries_by_run(raw.get("logs", []), target)
        incidents = filter_incidents_by_run(raw.get("incidents", []), target)
        return logs, incidents, raw.get("version", ""), self._run_meta(target)

    def _section_copy_text(self, section, run_id=None):
        logs, incidents, version, run_meta = self._scoped_logs_and_incidents(run_id)
        return format_section_copy(section, logs, incidents, version=version, run=run_meta)

    @Slot()
    def copyLogs(self):
        logs, incidents, _version, run_meta = self._scoped_logs_and_incidents()
        count = len(section_entries(logs, self._log_section))
        self._set_clipboard(self._section_copy_text(self._log_section))
        prefix = f"第 {run_meta['id']} 轮 · " if run_meta and run_meta.get("id", 0) > 0 else ""
        notice = f"已复制{prefix}「{section_title(self._log_section)}」日志（{count} 条）"
        if self._log_section == "issue" and incidents:
            notice += f"，含 {len(incidents)} 份诊断报告"
        self._set_notice(notice)

    @Slot(int)
    def copyIncident(self, incident_id):
        raw = self._raw_state or {}
        incident = next((item for item in raw.get("incidents", []) if item.get("id") == incident_id), None)
        if incident is None:
            self._set_notice("诊断报告已过期，请复制「异常与后续处理」区日志")
        else:
            self._set_clipboard(incident.get("report", ""))
            self._set_notice(f"已复制异常诊断报告 #{incident['number']}，可直接粘贴给 AI 分析")

    @Slot("QVariantList", result=int)
    def copySelectedLogs(self, log_ids):
        logs, _incidents, _version, _run = self._scoped_logs_and_incidents()
        text, count = format_selected_entries(self._log_section, logs, log_ids)
        if count:
            self._set_clipboard(text)
            self._set_notice(f"已复制选中的 {count} 条日志")
        else:
            self._set_notice("所选日志已过期或不在当前分区，请重新选择")
        return count

    # ---- 运行日志：更多复制方式、导出与打开日志目录 ----
    def _logs_and_incidents(self):
        raw = self._raw_state or {}
        return raw.get("logs", []), raw.get("incidents", []), raw.get("version", "")

    def _set_notice(self, text):
        self._notice = text
        self.noticeChanged.emit()

    @staticmethod
    def _set_clipboard(text):
        QGuiApplication.clipboard().setText(text)

    @Slot(result=str)
    def getSectionPlainText(self):
        """文本模式按需拉取当前分区纯文本（不在 250ms 轮询里拼接）。"""
        logs, _incidents, _version, _run = self._scoped_logs_and_incidents()
        return format_plain_section_text(self._log_section, logs)

    @Slot(int, bool, result=bool)
    def copySingleLog(self, log_id, message_only=False):
        logs, _incidents, _version, _run = self._scoped_logs_and_incidents()
        text, found = format_single_entry(self._log_section, logs, log_id, message_only=message_only)
        if found:
            self._set_clipboard(text)
            self._set_notice("已复制该条日志正文" if message_only else "已复制该条日志")
        else:
            self._set_notice("该条日志已过期或不在当前分区")
        return found

    @Slot("QVariantList", result=int)
    def copySelectedMessages(self, log_ids):
        logs, _incidents, _version, _run = self._scoped_logs_and_incidents()
        text, count = format_selected_entries(self._log_section, logs, log_ids, message_only=True)
        if count:
            self._set_clipboard(text)
            self._set_notice(f"已复制选中的 {count} 条日志正文")
        else:
            self._set_notice("所选日志已过期或不在当前分区，请重新选择")
        return count

    @Slot(int, int, result=int)
    def copyLogContext(self, log_id, radius=10):
        logs, _incidents, _version = self._logs_and_incidents()
        radius = max(1, int(radius or 10))
        text, count = format_entry_context(logs, log_id, before=radius, after=radius)
        if count:
            self._set_clipboard(text)
            self._set_notice(f"已复制目标行前后共 {count} 条上下文日志（跨分区）")
        else:
            self._set_notice("该条日志已过期，无法复制上下文")
        return count

    @Slot(int, result=int)
    @Slot(int, bool, result=int)
    def copyAllTimeline(self, limit=0, include_all_runs=False):
        run_id = -1 if include_all_runs else self._log_run_id
        logs, incidents, version, run_meta = self._scoped_logs_and_incidents(run_id)
        limit = int(limit or 0)
        text, count = format_timeline_copy(logs, incidents, version=version,
                                           limit=limit if limit > 0 else None, run=run_meta)
        if not count:
            self._set_notice("当前暂无可复制的日志")
            return 0
        self._set_clipboard(text)
        prefix = f"第 {run_meta['id']} 轮 · " if run_meta and run_meta.get("id", 0) > 0 else ""
        self._set_notice(f"已复制{prefix}最近 {count} 条日志（全部分区，按时间）" if limit > 0
                         else f"已复制{prefix}全部分区日志（{count} 条，按时间）")
        return count

    def _ai_bundle_text(self, run_id=None):
        logs, incidents, _version, run_meta = self._scoped_logs_and_incidents(run_id)
        context = self.controller.diagnostic_context()
        return format_ai_diagnostic_bundle(
            logs, incidents, environment=context.get("environment", ()),
            progress=context.get("progress", ""), status=context.get("status", ""),
            operation=context.get("operation"), version=context.get("version", ""),
            log_file=context.get("log_file", ""), run=run_meta)

    @Slot(result=bool)
    def copyAiBundle(self):
        run_meta = self._run_meta(self._log_run_id)
        self._set_clipboard(self._ai_bundle_text())
        prefix = f"第 {run_meta['id']} 轮 " if run_meta and run_meta.get("id", 0) > 0 else ""
        self._set_notice(f"已复制{prefix}AI 排查包（含环境、时间线日志与诊断报告），可直接粘贴给 AI")
        return True

    @Slot(int, str, result=bool)
    def copyRunLogs(self, run_id, mode="timeline"):
        """无需展开直接复制指定轮次的日志或 AI 排查包（不混入其他轮次）。"""
        logs, incidents, version, run_meta = self._scoped_logs_and_incidents(int(run_id))
        label = f"第 {run_id} 轮" if int(run_id) > 0 else "系统基础"
        if mode == "ai":
            self._set_clipboard(self._ai_bundle_text(int(run_id)))
            self._set_notice(f"已复制「{label}」AI 排查包（仅本轮，不混其他轮次）")
            return True
        if mode == "section":
            count = len(section_entries(logs, self._log_section))
            if not count:
                self._set_notice(f"「{label}」在当前分区暂无日志")
                return False
            self._set_clipboard(self._section_copy_text(self._log_section, int(run_id)))
            self._set_notice(f"已复制「{label}」· {section_title(self._log_section)}（{count} 条）")
            return True
        text, count = format_timeline_copy(logs, incidents, version=version, run=run_meta)
        if not count:
            self._set_notice(f"「{label}」暂无可复制的日志")
            return False
        self._set_clipboard(text)
        self._set_notice(f"已复制「{label}」日志（{count} 条，仅本轮）")
        return True

    def _choose_export_path(self, default_path, file_filter):
        """弹出保存对话框；单独成方法，测试里替换掉，避免阻塞在原生对话框。"""
        path, _selected = QFileDialog.getSaveFileName(None, "导出运行日志", str(default_path), file_filter)
        return path

    @staticmethod
    def _open_local_path(path):
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @Slot(str, result=bool)
    def exportLogs(self, scope="timeline"):
        logs, incidents, version, run_meta = self._scoped_logs_and_incidents()
        if scope == "ai":
            text, suffix, file_filter = self._ai_bundle_text(), "md", "Markdown (*.md);;所有文件 (*)"
        elif scope == "section":
            text = self._section_copy_text(self._log_section)
            suffix, file_filter = "log", "日志文件 (*.log *.txt);;所有文件 (*)"
        else:
            text, _count = format_timeline_copy(logs, incidents, version=version, run=run_meta)
            suffix, file_filter = "log", "日志文件 (*.log *.txt);;所有文件 (*)"
        folder = Path(self.controller.logs_directory())
        default = folder / f"UnipusAI-Helper-logs-{datetime.now():%Y%m%d-%H%M%S}.{suffix}"
        path = self._choose_export_path(default, file_filter)
        if not path:
            return False
        try:
            Path(path).write_bytes(text.encode("utf-8"))
        except OSError as exc:
            self._set_notice(f"导出日志失败：{exc}")
            return False
        self._set_notice(f"已导出日志到 {scrub_paths(path)}")
        return True

    @Slot(result=bool)
    def openLogsFolder(self):
        folder = Path(self.controller.logs_directory())
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._set_notice(f"无法创建日志目录：{exc}")
            return False
        if not self._open_local_path(folder):
            self._set_notice(f"无法打开日志目录：{scrub_paths(folder)}")
            return False
        self._set_notice(f"已打开日志目录：{scrub_paths(folder)}")
        return True

    def _section_view(self, state):
        log_runs = state.get("logRuns", [])
        if self._log_run_id >= 0 and log_runs and not any(int(r.get("id", -1)) == self._log_run_id for r in log_runs):
            self._log_run_id = -1
        logs = filter_entries_by_run(state.get("logs", []), self._log_run_id)
        incidents = filter_incidents_by_run(state.get("incidents", []), self._log_run_id)
        rows = [dict(row, source=section_title(row.get("section"))
                     if self._log_section == "issue" and row.get("section") != "issue" else "",
                     incidentId=row.get("incidentId", 0))
                for row in section_entries(logs, self._log_section)]
        return dict(state, logs=rows, logSections=section_summaries(logs, incidents))

    @Slot()
    def refresh(self, force=False):
        accounts = self.controller.account_rows() if hasattr(self.controller, "account_rows") else []
        if accounts != self._accounts:
            self._accounts = accounts
            self.accountsChanged.emit()
        state = self.controller.snapshot()
        if not force and state == self._raw_state:
            return
        self._raw_state = state
        state = self._section_view(state)
        cfg = getattr(self.config_editor, "cfg", None) or {}
        state["modelProfiles"] = public_profile_summaries(cfg)
        state["activeModelId"] = str(cfg.get("active_model_id") or "")
        state["activeModelName"] = active_model_name(cfg) if cfg else state.get("model") or "未配置"
        self.log_model.update(state["logs"])
        tasks = state["tasks"]
        units = []
        for unit in dict.fromkeys(t["unit"] for t in tasks):
            group = [t for t in tasks if t["unit"] == unit]
            units.append({"name": unit, "title": group[0]["unitName"], "total": len(group),
                          "done": sum(t["status"] == "done" for t in group)})
        if units != self._units:
            self._units = units
            self.unitsChanged.emit()
        if self._unit != "all" and not any(u["name"] == self._unit for u in self._units):
            self._unit = "all"
        scoped = [t for t in tasks if self._unit == "all" or t["unit"] == self._unit]
        counts = {"all": len(scoped), "pending": sum(t["status"] != "done" for t in scoped),
                  "done": sum(t["status"] == "done" for t in scoped),
                  "redo": sum(bool(t.get("redo_selectable")) for t in scoped),
                  "required": sum(t["required"] for t in scoped)}
        scores = {task["id"]: task_score_presentation(task) for task in scoped}
        visible = [t for t in scoped if (
            self._query in (f'{t["title"]} {t["section"]} {t["unit"]} {scores[t["id"]][0]} ' + (
                "不计分" if t["scored"] is False else "计分未知" if t["scored"] is None else "计分")).casefold()) and (
            self._filter == "all" or self._filter == "pending" and t["status"] != "done"
            or self._filter == "done" and t["status"] == "done"
            or self._filter == "redo" and bool(t.get("redo_selectable", t.get("score_abnormal")))
            or self._filter == "required" and t["required"])]
        statuses = {"done": "已完成", "doing": "进行中", "todo": "未开始", "unknown": "待确认"}
        queue_mode = bool(state.get("canQueueNext"))
        # 处理进行中：勾选框表示「下一轮」，本轮任务锁定；空闲时保持原有勾选语义
        picked = (lambda t: bool(t.get("queuedNext"))) if queue_mode else (lambda t: bool(t["selected"]))
        can_pick = ((lambda t: bool(t.get("queueable"))) if queue_mode
                    else (lambda t: not (state["excludeUngraded"] and t["scored"] is False)))
        rows = [dict(t, taskId=t["id"], chosen=picked(t), isRequired=t["required"],
                     inActiveRound=bool(t.get("inActiveRound")), queuedNext=bool(t.get("queuedNext")),
                     statusName=("低分·无法重做" if t.get("redo_unavailable") else
                                 "低分·入口未确认" if t.get("redo_unconfirmed") else
                                 "低分" if t.get("score_abnormal") and t["status"] == "done" else
                                 statuses.get(t["status"], "待确认")),
                     redoUnavailable=bool(t.get("redo_unavailable")),
                     questionDetails=t.get("questionDetails", []),
                     scoreText=score_label, scoreHint=score_hint, hasScore=has_score,
                     scoreAbnormal=has_score and bool(t.get("score_abnormal")),
                     selectable=can_pick(t))
                 for t in visible for score_label, score_hint, has_score in (scores[t["id"]],)]
        previous_group = None
        for row in rows:
            section = task_section_label(row["section"], row["title"])
            group = (row["unit"], section)
            label = " / ".join(part for part in (row["unit"], section) if part) if self._unit == "all" else section
            row["sectionHeader"] = label if group != previous_group else ""
            previous_group = group
        self.task_model.update(rows)
        selected = [t for t in tasks if t["selected"]]
        selectable = [t for t in visible if can_pick(t)]
        selected_visible = sum(t["selected"] for t in visible)
        queued = [t for t in tasks if t.get("queuedNext")]
        queued_visible = sum(bool(t.get("queuedNext")) for t in visible)
        self._summary = {
            "counts": counts, "visible": len(visible), "selected": len(selected),
            "selectedUnits": len(set(t["unit"] for t in selected)),
            "selectableVisible": len(selectable),
            "selectedVisible": selected_visible, "selectedHidden": len(selected) - selected_visible,
            "selectedCompleted": sum(t["selected"] and t["status"] == "done" for t in scoped),
            "allChecked": bool(selectable) and all(picked(t) for t in selectable),
            "someChecked": any(picked(t) for t in selectable),
            "canQueueNext": queue_mode, "queuedNext": len(queued),
            "queuedVisible": queued_visible, "queuedHidden": len(queued) - queued_visible,
            "activeRound": sum(bool(t.get("inActiveRound")) for t in tasks),
            "total": len(tasks),
            "unitTitle": scoped[0]["unitName"] if self._unit != "all" and scoped else "",
        }
        seq = int(state.get("runSummarySeq") or 0)
        newly_finished = None
        if seq > self._seen_summary_seq:
            self._seen_summary_seq = seq
            finished_id = int(state.get("lastFinishedRunId") or 0)
            newly_finished = next((r for r in state.get("taskRuns", []) if int(r.get("id", -1)) == finished_id), None)
            if newly_finished is not None:
                self._last_finished_run = newly_finished
                self._unread_runs += 1
        elif self._last_finished_run:
            fid = int(self._last_finished_run.get("id", -1))
            refreshed = next((r for r in state.get("taskRuns", []) if int(r.get("id", -1)) == fid), None)
            if refreshed is not None:
                self._last_finished_run = refreshed
        self._state = state
        self.changed.emit()
        if newly_finished is not None:
            self.runFinished.emit(newly_finished)


class NativeModernGUI(WorkbenchController):
    def mainloop(self, *, screenshot=None, close_after=None, on_ready=None):
        QQuickStyle.setStyle("Basic")
        app = QGuiApplication.instance() or QApplication(sys.argv[:1])
        app.setApplicationName("UnipusAI-Helper")
        app.setOrganizationName("UnipusAI-Helper")
        app.setWindowIcon(QIcon(str(QML_DIR / "icons" / "app.svg")))
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
        configure_ui_font(app)
        log_path = PROJECT_ROOT / "logs" / "native-ui.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        qt_logger = logging.getLogger("UnipusAI.Native")
        qt_logger.setLevel(logging.WARNING)
        qt_logger.propagate = False
        log_file = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=1, encoding="utf-8")
        log_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        qt_logger.addHandler(log_file)

        def qt_message(kind, context, message):
            if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
                qt_logger.warning("%s:%s %s", context.file or "Qt", context.line, message)
                print(f"Qt: {message}", file=sys.stderr)

        previous_handler = qInstallMessageHandler(qt_message)
        engine = QQmlApplicationEngine()
        bridge = NativeBridge(self)

        def on_config_saved(data):
            result = self.apply_config(data)
            bridge.refresh(force=True)
            return result

        config_editor = ConfigEditor(PROJECT_ROOT / "config.json", on_saved=on_config_saved)
        bridge.config_editor = config_editor
        engine.rootContext().setContextProperty("configEditor", config_editor)
        engine.rootContext().setContextProperty("workbench", bridge)
        engine.rootContext().setContextProperty("taskModel", bridge.task_model)
        engine.rootContext().setContextProperty("logModel", bridge.log_model)
        pulse = QTimer()
        pulse.timeout.connect(lambda: None)
        pulse.start(100)
        signals = [signal.SIGINT]
        if hasattr(signal, "SIGBREAK"):
            signals.append(signal.SIGBREAK)
        previous_signals = {sig: signal.getsignal(sig) for sig in signals}
        quit_request = [app.quit]
        tray = None
        for sig in signals:
            signal.signal(sig, lambda *_: quit_request[0]())
        app.aboutToQuit.connect(bridge.timer.stop)
        app.aboutToQuit.connect(self.close)
        deferred = []
        def schedule(milliseconds, callback):
            timer = QTimer(bridge)
            timer.setSingleShot(True)
            timer.timeout.connect(callback)
            timer.start(milliseconds)
            deferred.append(timer)
        try:
            engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
            if not engine.rootObjects():
                raise RuntimeError(f"QML 界面加载失败，诊断日志：{log_path}")
            engine.setIncubationController(None)
            window = engine.rootObjects()[0]
            tray = SystemTray(app, window, app.windowIcon())
            quit_request[0] = tray.quit
            if not tray.active:
                app.setQuitOnLastWindowClosed(True)
            else:
                tray.set_status(bridge.state.get("status", ""))
                bridge.changed.connect(lambda: tray.set_status(bridge.state.get("status", "")))
                bridge.runFinished.connect(
                    lambda run: tray.notify_run_finished(
                        run, on_click=lambda rid=int(run.get("id", 0)): window.openTaskRunFromTray(rid)))
            if on_ready is not None:
                on_ready()
            if screenshot:
                def capture():
                    destination = Path(screenshot).resolve()
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if not window.grabWindow().save(str(destination)):
                        qt_logger.warning("截图保存失败：%s", destination)
                schedule(1000, capture)
            if close_after:
                schedule(close_after, tray.quit)
            result = app.exec()
        finally:
            pulse.stop()
            bridge.timer.stop()
            for timer in deferred:
                timer.stop()
            if tray is not None:
                tray.dispose()
            app.aboutToQuit.disconnect(bridge.timer.stop)
            app.aboutToQuit.disconnect(self.close)
            for sig, previous in previous_signals.items():
                signal.signal(sig, previous)
            self.close()
            delete_qt_object(engine)
            delete_qt_object(bridge)
            qInstallMessageHandler(previous_handler)
            qt_logger.removeHandler(log_file)
            log_file.close()
        return result

    def show_startup_error(self, error):
        def show():
            with self._lock:
                self._ready = False
                self._error = f"浏览器启动失败：{str(error)[:220]}"
                self._status = "启动失败"
            self._add_log(self._error, "error", section="startup", exc=error)
        self.after(0, show)
