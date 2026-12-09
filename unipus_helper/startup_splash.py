from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    from unipus_helper.single_instance import acquire_single_instance, release_single_instance
    instance_name = (f"Local\\UnipusAI-Helper-Smoke-{uuid.uuid4().hex}"
                     if "--smoke-test" in sys.argv else None)
    instance_handle = acquire_single_instance(instance_name) if instance_name else acquire_single_instance()
    if instance_handle is None:
        return 0
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    class StartupSplash(QWidget):
        def __init__(self):
            super().__init__()
            self.started = time.monotonic()
            self.setWindowTitle("U校园助手正在启动")
            self.setFixedSize(440, 180)
            self.setWindowFlags(Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.WindowStaysOnTopHint)
            screen = QGuiApplication.primaryScreen()
            if screen:
                self.move(screen.availableGeometry().center() - self.rect().center())

        def paintEvent(self, event):
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#10141d"))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
            painter.setPen(QColor("#e9eef6"))
            painter.setFont(QFont("Microsoft YaHei UI", 20, QFont.Weight.DemiBold))
            painter.drawText(30, 66, "U校园助手")
            painter.setPen(QColor("#94a0b2"))
            painter.setFont(QFont("Microsoft YaHei UI", 10))
            painter.drawText(31, 100, "正在初始化组件并启动课程浏览器…")
            painter.setPen(QPen(QColor("#283244"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(32, 135, 408, 135)
            painter.setPen(QPen(QColor("#6daaff"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            position = int((time.monotonic() * 120) % 330)
            painter.drawLine(32 + position, 135, 78 + position, 135)

    splash = StartupSplash()
    splash.show()
    animation = QTimer(splash)
    animation.timeout.connect(splash.update)
    animation.start(80)
    app.processEvents()
    try:
        import UnipusAI_Helper as application
        if application.start_application(lambda: splash.close(), single_instance_handle=instance_handle) == 2:
            return 0
    except Exception as exc:
        from PySide6.QtWidgets import QMessageBox
        splash.close()
        QMessageBox.critical(None, "UnipusAI-Helper 启动失败", str(exc)[:1000])
        return 1
    finally:
        animation.stop()
        splash.close()
        release_single_instance(instance_handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
