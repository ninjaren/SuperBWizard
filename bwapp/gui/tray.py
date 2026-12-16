"""
系統匣（通知區域）圖示與程式圖示。

有「Button Wizard 開著時執行」的排程時，關閉主視窗會縮到這裡，排程照常執行；
在圖示上按一下叫出主視窗，按右鍵可以停止腳本、暫停排程或結束程式。
"""

from __future__ import annotations

from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget


def app_icon() -> QIcon:
    """
    程式圖示：藍色圓角方塊上一個白色的「B」，再加一顆黃色星星（魔法精靈）。
    畫成幾種大小，視窗標題列、工作列、系統匣都會挑最接近的那一個，比較清楚。
    """
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1565C0"))
        radius = size * 0.22
        painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
        font = QFont("Segoe UI", 1)
        font.setBold(True)
        font.setPixelSize(max(8, round(size * 0.78)))
        painter.setFont(font)
        painter.setPen(QColor("white"))
        painter.drawText(QRectF(0, 0, size * 0.92, size), Qt.AlignmentFlag.AlignCenter, "B")
        # 右上角的星星（太小時省略，避免糊成一團）
        if size >= 24:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#FFC107"))
            star = size * 0.2
            cx, cy = size * 0.8, size * 0.2
            points = []
            for i in range(10):
                r = star if i % 2 == 0 else star * 0.45
                angle = -pi / 2 + i * pi / 5
                points.append((cx + r * cos(angle), cy + r * sin(angle)))
            painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        painter.end()
        icon.addPixmap(pix)
    return icon


class TrayIcon(QSystemTrayIcon):
    """
    系統匣圖示。選單裡的動作直接用主視窗的 QAction，狀態（能不能按、有沒有勾選）自動一致。

    show_window：叫出主視窗的函式；actions：右鍵選單的動作（None = 分隔線）。
    """

    def __init__(self, show_window, actions: list[QAction | None], parent: QWidget | None = None):
        """建立圖示與右鍵選單：第一項是粗體的「顯示 Button Wizard」，接著是主視窗傳進來的動作。"""
        super().__init__(app_icon(), parent)
        self._show_window = show_window
        menu = QMenu(parent)
        open_action = menu.addAction("顯示 Button Wizard")
        open_action.triggered.connect(show_window)
        font = open_action.font()
        font.setBold(True)                     # 粗體 = 按一下圖示的預設動作
        open_action.setFont(font)
        menu.addSeparator()
        for action in actions:
            menu.addSeparator() if action is None else menu.addAction(action)
        self.setContextMenu(menu)
        self._menu = menu                       # 保留參考，避免被回收
        self.activated.connect(self._on_activated)
        self.setToolTip("Button Wizard")

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """使用者按了系統匣圖示。"""
        # 左鍵按一下或按兩下都叫出主視窗；右鍵由 Qt 自動顯示選單
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_window()

    def notify(self, title: str, text: str, warning: bool = False) -> None:
        """在系統匣旁邊顯示通知（Windows 的通知中心也看得到）。"""
        icon = QSystemTrayIcon.MessageIcon.Warning if warning else QSystemTrayIcon.MessageIcon.Information
        self.showMessage(title, text, icon, 8000)
