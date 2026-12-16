"""日誌面板：依等級上色，錯誤訊息中的行號可以雙擊跳到編輯器對應行。"""

from __future__ import annotations

import re
import time

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from .editor import editor_font

# 各等級的文字顏色
LEVEL_COLORS = {
    "debug": "#808080",
    "info": "#202020",
    "print": "#404040",
    "warning": "#B26A00",
    "error": "#C62828",
    "system": "#1565C0",   # 介面自己的訊息（開始、停止…）
}

# traceback 中「File "...main.py", line 12」的格式
_TRACEBACK_LINE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)')


class LogView(QPlainTextEdit):
    """日誌面板：唯讀、等寬字型，依等級上色；最多保留 MAX_LINES 行。雙擊錯誤訊息裡的行號可以跳到程式碼。"""
    # 使用者雙擊錯誤訊息中的行號時發出：(檔案路徑, 行號)
    location_activated = Signal(str, int)

    MAX_LINES = 5000

    def __init__(self, parent: QWidget | None = None):
        """建立空的日誌面板。"""
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(editor_font())
        self.setMaximumBlockCount(self.MAX_LINES)  # 超過時自動丟掉最舊的行
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setPlaceholderText("腳本的 log() 與 print() 輸出會顯示在這裡")

    def append_line(self, text: str, level: str = "info", stamp: float | None = None,
                    bold: bool = False) -> None:
        """加入一行（或多行）日誌。只有原本就在最底部時才自動捲到最新。"""
        bar = self.verticalScrollBar()
        # 使用者往上捲去看舊的日誌時，新訊息進來不要把畫面拉走（差幾個像素也算在底部）
        at_bottom = bar.value() >= bar.maximum() - 4

        fmt = QTextCharFormat()
        fmt.setForeground(QColor(LEVEL_COLORS.get(level, LEVEL_COLORS["info"])))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        prefix = time.strftime("[%H:%M:%S] ", time.localtime(stamp or time.time()))
        if level in ("warning", "error") and not text.startswith("Traceback"):
            prefix += {"warning": "[警告] ", "error": "[錯誤] "}[level]

        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        cursor.insertText(prefix + text, fmt)

        if at_bottom:
            bar.setValue(bar.maximum())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """雙擊 traceback 中的「File ..., line N」時，跳到對應的程式行。"""
        block = self.cursorForPosition(event.position().toPoint()).block()
        m = _TRACEBACK_LINE.search(block.text())
        if m:
            self.location_activated.emit(m.group("file"), int(m.group("line")))
            return
        super().mouseDoubleClickEvent(event)


def last_location_in(traceback_text: str, script_file: str) -> int:
    """從 traceback 文字中找出最後一個屬於 script_file 的行號，找不到回傳 0。"""
    import os

    target = os.path.normcase(os.path.abspath(script_file))
    line = 0
    for m in _TRACEBACK_LINE.finditer(traceback_text):
        if os.path.normcase(os.path.abspath(m.group("file"))) == target:
            line = int(m.group("line"))
    return line
