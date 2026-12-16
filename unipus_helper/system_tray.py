"""系统托盘：关闭主窗口时隐藏到托盘，只有从托盘菜单选择「退出」才真正结束程序。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon


APP_TITLE = "U校园助手"


class SystemTray(QObject):
    """把主窗口挂到系统托盘。

    主窗口（Main.qml）在 ``trayEnabled`` 为真且 ``allowQuit`` 为假时拦截关闭事件并隐藏自身；
    真正退出必须走 :meth:`quit`，它先放行关闭再调用 ``app.quit()``。
    """

    def __init__(self, app, window, icon: QIcon, parent=None):
        super().__init__(parent)
        self.app = app
        self.window = window
        self._hint_shown = False
        self._status = ""
        self._notification_callback = None
        self.tray = None
        if not self.supported(app):
            return
        app.setQuitOnLastWindowClosed(False)
        self.menu = QMenu()
        self.show_action = self.menu.addAction("显示主窗口")
        self.show_action.triggered.connect(self.show_window)
        self.menu.addSeparator()
        self.quit_action = self.menu.addAction("退出")
        self.quit_action.triggered.connect(self.quit)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._activated)
        self.tray.messageClicked.connect(self._on_message_clicked)
        self.set_status("")
        self.tray.show()
        window.setProperty("trayEnabled", True)
        window.hiddenToTray.connect(self._notify_hidden)

    @staticmethod
    def supported(app) -> bool:
        return isinstance(app, QApplication) and QSystemTrayIcon.isSystemTrayAvailable()

    @property
    def active(self) -> bool:
        return self.tray is not None

    def set_status(self, status: str):
        if not self.active or status == self._status and self.tray.toolTip():
            return
        self._status = status
        self.tray.setToolTip(f"{APP_TITLE} · {status}" if status else APP_TITLE)

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def show_window(self):
        self.window.show()
        if self.window.windowState() & Qt.WindowState.WindowMinimized:
            self.window.showNormal()
        self.window.raise_()
        self.window.requestActivate()

    def _on_message_clicked(self):
        self.show_window()
        callback, self._notification_callback = self._notification_callback, None
        if callable(callback):
            try:
                callback()
            except Exception:  # noqa: BLE001
                pass

    def notify_run_finished(self, run: dict, on_click=None):
        """任务轮次结束且主窗口不在前台时发送桌面通知，点击可唤起并展开该轮明细。"""
        if not self.active or not isinstance(run, dict):
            return
        try:
            if self.window.isVisible() and self.window.isActive():
                return
        except Exception:  # noqa: BLE001
            pass
        status = run.get("status", "done")
        title = (f"{APP_TITLE} · 任务处理中断，请检查" if status == "error"
                 else f"{APP_TITLE} · 任务处理已停止" if status == "stopped"
                 else f"{APP_TITLE} · 任务处理完成")
        tasks = run.get("tasks") or []
        names = [str(item.get("title") or "").strip() for item in tasks[:3] if item.get("title")]
        summary = str(run.get("summaryText") or "").strip()
        tail = f" 等 {len(tasks)} 项" if len(tasks) > 3 else ""
        detail = f"：{'、'.join(names)}{tail}" if names else ""
        body = f"{run.get('title', '本轮任务')}\n{summary}{detail}\n点击通知打开「任务处理」查看明细。"
        icon = (QSystemTrayIcon.MessageIcon.Warning if status in ("error", "stopped")
                else QSystemTrayIcon.MessageIcon.Information)
        self._notification_callback = on_click
        self.tray.showMessage(title, body, icon, 6000)

    def _notify_hidden(self):
        if self._hint_shown or not self.active:
            return
        self._hint_shown = True
        self.tray.showMessage(f"{APP_TITLE}仍在运行",
                              "窗口已隐藏到系统托盘，正在进行的任务不会中断。"
                              "单击托盘图标可重新打开，右键选择「退出」才会完全关闭。",
                              QSystemTrayIcon.MessageIcon.Information, 4000)

    def quit(self):
        """放行主窗口关闭并结束事件循环（托盘「退出」、Ctrl+C、定时关闭都走这里）。"""
        self.window.setProperty("allowQuit", True)
        if self.active:
            self.tray.hide()
        (self.app or QGuiApplication.instance()).quit()

    def dispose(self):
        if self.active:
            self.tray.hide()
            self.tray.setContextMenu(None)
            self.menu.deleteLater()
            self.tray.deleteLater()
            self.tray = None
