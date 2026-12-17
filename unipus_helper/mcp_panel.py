"""「MCP 接入」页的 Qt 桥：把 mcp_clients 的状态与写入操作暴露给 QML（McpPanel.qml）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from . import mcp_clients


class McpPanelBridge(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._client_id = next(iter(mcp_clients.CLIENTS))
        self._status = {}
        self._message = ''
        self._message_ok = True
        self._loaded = False

    @Property('QVariantList', constant=True)
    def clients(self):
        return mcp_clients.client_options()

    @Property(str, notify=changed)
    def clientId(self):
        return self._client_id

    @Property('QVariantMap', notify=changed)
    def status(self):
        if not self._loaded:
            self._reload()
        return self._status

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(bool, notify=changed)
    def messageOk(self):
        return self._message_ok

    def _reload(self):
        try:
            self._status = mcp_clients.inspect(self._client_id)
        except Exception as exc:  # 界面不能因为检测失败而崩溃
            self._status = {'state': 'error', 'configError': f'检测失败：{exc}', 'problems': [], 'canInstall': False}
        self._loaded = True

    def _say(self, text, ok=True):
        self._message, self._message_ok = text, ok

    @Slot()
    def refresh(self):
        self._reload()
        self._say('')
        self.changed.emit()

    @Slot(str)
    def chooseClient(self, client_id):
        if client_id not in mcp_clients.CLIENTS or client_id == self._client_id:
            return
        self._client_id = client_id
        self.refresh()

    def _apply(self, action):
        result = mcp_clients.apply(self._client_id, action)
        self._reload()
        self._say(result['message'], result['ok'])
        self.changed.emit()

    @Slot()
    def install(self):
        self._apply('install')

    @Slot()
    def remove(self):
        self._apply('remove')

    @Slot(str)
    def copyText(self, text):
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        self._say('已复制到剪贴板。')
        self.changed.emit()

    @Slot()
    def openConfigFolder(self):
        path = Path(self.status.get('configPath') or '')
        folder = path.parent
        if not str(path) or not folder.is_dir():
            self._say(f'文件夹不存在：{folder}', False)
            self.changed.emit()
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
