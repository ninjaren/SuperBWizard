"""
程式碼編輯器：行號、語法高亮、自動縮排、目前行／執行行／錯誤行的背景標示。
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from .highlighter import PythonHighlighter

INDENT = "    "  # 一層縮排 = 4 個空白（Python 慣例）

# 各種行背景色
COLOR_CURRENT_LINE = QColor("#FFFBE6")   # 游標所在行：淡黃
COLOR_EXEC_LINE = QColor("#C8F0C8")      # 腳本正在執行的行：淡綠
COLOR_ERROR_LINE = QColor("#FFD6D6")     # 發生錯誤的行：淡紅


def editor_font() -> QFont:
    """等寬字型：優先使用 Cascadia Mono / Consolas，中文由系統自動補上（微軟正黑體等）。"""
    families = set(QFontDatabase.families())
    for name in ("Cascadia Mono", "Consolas", "Courier New"):
        if name in families:
            font = QFont(name, 11)
            break
    else:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(11)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


class _LineNumberArea(QWidget):
    """編輯器左側顯示行號的區域。"""

    def __init__(self, editor: CodeEditor):
        """editor：所屬的編輯器（行號的內容與畫法都由編輯器決定）。"""
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:  # noqa: N802
        """建議寬度：跟著編輯器的行數變化。"""
        return QSize(self._editor.line_number_width(), 0)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        """重畫時交給編輯器畫行號（它才知道目前顯示哪幾行）。"""
        self._editor.paint_line_numbers(event)


class CodeEditor(QPlainTextEdit):
    """
    腳本編輯器：在 QPlainTextEdit 上加了行號、語法上色、目前行／執行行／錯誤行的背景標示，
    以及寫 Python 常用的編輯功能（Tab 縮排、自動縮排、Ctrl+/ 註解、Backspace 刪一層縮排）。
    """
    # 游標所在行號改變時發出（從 1 開始），給狀態列顯示用
    cursor_line_changed = Signal(int, int)

    def __init__(self, parent: QWidget | None = None):
        """設定等寬字型、不自動換行、Tab 寬度 4 個空白，並接上行號區與游標事件。"""
        super().__init__(parent)
        self.setFont(editor_font())
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self._highlighter = PythonHighlighter(self.document())
        self._exec_line = 0
        self._error_line = 0

        self._line_area = _LineNumberArea(self)
        self.blockCountChanged.connect(self._update_margin)
        self.updateRequest.connect(self._update_line_area)
        self.cursorPositionChanged.connect(self._on_cursor_moved)
        self._update_margin()
        self._refresh_selections()

    # -----------------------------------------------------------------------
    # 行號
    # -----------------------------------------------------------------------
    def line_number_width(self) -> int:
        """行號區要多寬：至少 3 位數，行數更多時跟著變寬。"""
        digits = max(3, len(str(self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margin(self, _count: int = 0) -> None:
        """行數改變時，把文字區左邊留出行號區的寬度。"""
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _update_line_area(self, rect: QRect, dy: int) -> None:
        """文字區捲動或重畫時，行號區跟著捲動（dy）或重畫對應的範圍。"""
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        """編輯器大小改變時，行號區的高度跟著改變。"""
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_width(), cr.height()))

    def paint_line_numbers(self, event: QPaintEvent) -> None:
        """畫行號：只畫看得見的那幾行。執行中的行畫綠色 ▶，錯誤的行畫紅色 ✖。"""
        painter = QPainter(self._line_area)
        painter.fillRect(event.rect(), QColor("#F3F3F3"))
        block = self.firstVisibleBlock()
        number = block.blockNumber() + 1
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        width = self._line_area.width() - 6
        height = self.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if number == self._exec_line:
                    painter.setPen(QColor("#1B7F1B"))
                    text = "▶ " + str(number)
                elif number == self._error_line:
                    painter.setPen(QColor("#C62828"))
                    text = "✖ " + str(number)
                else:
                    painter.setPen(QColor("#999999"))
                    text = str(number)
                painter.drawText(0, top, width, height, Qt.AlignmentFlag.AlignRight, text)
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1

    # -----------------------------------------------------------------------
    # 行背景標示
    # -----------------------------------------------------------------------
    def _line_selection(self, line: int, color: QColor) -> QTextEdit.ExtraSelection | None:
        """建立「整行背景色」的標示（ExtraSelection）；行號不存在時回傳 None。"""
        block = self.document().findBlockByNumber(line - 1)
        if not block.isValid():
            return None
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(color)
        sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        sel.cursor = QTextCursor(block)
        return sel

    def _refresh_selections(self) -> None:
        """重新套用所有行背景標示：目前行、錯誤行、執行行。"""
        selections = []
        current = self._line_selection(self.textCursor().blockNumber() + 1, COLOR_CURRENT_LINE)
        if current:
            selections.append(current)
        # 後加入的會蓋在上面：錯誤行、執行行比目前行重要
        for line, color in ((self._error_line, COLOR_ERROR_LINE), (self._exec_line, COLOR_EXEC_LINE)):
            if line:
                sel = self._line_selection(line, color)
                if sel:
                    selections.append(sel)
        self.setExtraSelections(selections)
        self._line_area.update()

    def _on_cursor_moved(self) -> None:
        """游標移動：更新目前行的標示，並通知狀態列顯示行號、欄號。"""
        self._refresh_selections()
        cursor = self.textCursor()
        self.cursor_line_changed.emit(cursor.blockNumber() + 1, cursor.positionInBlock() + 1)

    def set_exec_line(self, line: int) -> None:
        """標示腳本正在執行的行（0 = 清除），並捲動到看得見的位置。"""
        if line == self._exec_line:
            return
        self._exec_line = line
        self._refresh_selections()
        if line:
            self._ensure_line_visible(line)

    def set_error_line(self, line: int) -> None:
        """標示發生錯誤的行（0 = 清除）。"""
        self._error_line = line
        self._refresh_selections()
        if line:
            self._ensure_line_visible(line)

    def _ensure_line_visible(self, line: int) -> None:
        """那一行不在畫面上時，捲動到讓它出現在畫面中間附近。"""
        block = self.document().findBlockByNumber(line - 1)
        if not block.isValid():
            return
        # 只捲動畫面，不移動使用者的游標
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        if top < 0 or top > self.viewport().height() - self.fontMetrics().height():
            bar = self.verticalScrollBar()
            bar.setValue(max(0, line - 1 - self.viewport().height() // max(1, self.fontMetrics().height()) // 2))

    def go_to_line(self, line: int) -> None:
        """把游標移到指定行的開頭。"""
        block = self.document().findBlockByNumber(line - 1)
        if block.isValid():
            self.setTextCursor(QTextCursor(block))
            self.centerCursor()
            self.setFocus()

    # -----------------------------------------------------------------------
    # 編輯功能
    # -----------------------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """
        攔下幾個按鍵做程式編輯器的行為，其他按鍵交給原本的處理。

        Tab：插入 4 個空白（有選取時整段縮排）；Shift+Tab：減少縮排；Enter：自動縮排；
        Backspace：刪一層縮排；Ctrl+/：切換註解。
        """
        key = event.key()
        mods = event.modifiers()
        cursor = self.textCursor()

        if key == Qt.Key.Key_Tab and not mods & Qt.KeyboardModifier.ControlModifier:
            if cursor.hasSelection():
                self._indent_selection(+1)
            else:
                cursor.insertText(INDENT)
            return
        if key == Qt.Key.Key_Backtab:
            self._indent_selection(-1)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not mods & Qt.KeyboardModifier.ShiftModifier:
            self._newline_with_indent()
            return
        if key == Qt.Key.Key_Backspace and not cursor.hasSelection() and self._backspace_indent():
            return
        if key == Qt.Key.Key_Slash and mods & Qt.KeyboardModifier.ControlModifier:
            self.toggle_comment()
            return
        super().keyPressEvent(event)

    def _newline_with_indent(self) -> None:
        """換行時保留上一行的縮排；上一行以冒號結尾（if、for、def…）時再多縮一層。"""
        cursor = self.textCursor()
        line = cursor.block().text()[: cursor.positionInBlock()]
        indent = line[: len(line) - len(line.lstrip(" "))]
        stripped = line.split("#", 1)[0].rstrip()
        if stripped.endswith(":"):
            indent += INDENT
        cursor.insertText("\n" + indent)
        self.ensureCursorVisible()

    def _backspace_indent(self) -> bool:
        """游標前面全是空白時，Backspace 一次刪除一層縮排。有處理回傳 True。"""
        cursor = self.textCursor()
        before = cursor.block().text()[: cursor.positionInBlock()]
        if not before or before.strip(" "):
            return False
        # 刪到上一個 4 的倍數的位置（例如 6 個空白刪 2 個，8 個刪 4 個）
        remove = len(before) % len(INDENT) or len(INDENT)
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, remove)
        cursor.removeSelectedText()
        return True

    def _selected_blocks(self) -> tuple[int, int]:
        """選取範圍涵蓋的第一行與最後一行（從 0 起算）；沒有選取時是游標所在的那一行。"""
        cursor = self.textCursor()
        doc = self.document()
        start = doc.findBlock(cursor.selectionStart()).blockNumber()
        end_block = doc.findBlock(cursor.selectionEnd())
        end = end_block.blockNumber()
        # 選取範圍剛好結束在下一行開頭時，不算那一行
        if cursor.hasSelection() and cursor.selectionEnd() == end_block.position() and end > start:
            end -= 1
        return start, end

    def _indent_selection(self, direction: int) -> None:
        """選取的每一行增加（+1）或減少（-1）一層縮排。"""
        start, end = self._selected_blocks()
        cursor = self.textCursor()
        cursor.beginEditBlock()
        for number in range(start, end + 1):
            block = self.document().findBlockByNumber(number)
            c = QTextCursor(block)
            if direction > 0:
                c.insertText(INDENT)
            else:
                text = block.text()
                remove = min(len(INDENT), len(text) - len(text.lstrip(" ")))
                c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, remove)
                c.removeSelectedText()
        cursor.endEditBlock()

    def toggle_comment(self) -> None:
        """Ctrl+/：選取的行全部已註解就取消註解，否則全部加上註解。"""
        start, end = self._selected_blocks()
        blocks = [self.document().findBlockByNumber(n) for n in range(start, end + 1)]
        code_blocks = [b for b in blocks if b.text().strip()]
        if not code_blocks:
            return
        all_commented = all(b.text().lstrip().startswith("#") for b in code_blocks)
        # 註解符號放在所有行共同的最小縮排位置，讓 # 對齊
        min_indent = min(len(b.text()) - len(b.text().lstrip(" ")) for b in code_blocks)
        cursor = self.textCursor()
        cursor.beginEditBlock()
        for block in code_blocks:
            text = block.text()
            indent = len(text) - len(text.lstrip(" "))
            c = QTextCursor(block)
            if all_commented:
                c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.MoveAnchor, indent)
                # 取消註解：「# 」連同後面的空白一起刪，只有「#」就只刪一個字
                width = 2 if text[indent:indent + 2] == "# " else 1
                c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, width)
                c.removeSelectedText()
            else:
                c.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.MoveAnchor, min_indent)
                c.insertText("# ")
        cursor.endEditBlock()

    def insert_code(self, code: str) -> None:
        """
        插入一段程式碼（可以多行），自動套用目前行的縮排：
        - 目前行是空白行：直接插在這一行。
        - 目前行已有內容：插在下一行。
        """
        cursor = self.textCursor()
        cursor.clearSelection()
        text = cursor.block().text()
        indent = text[: len(text) - len(text.lstrip(" "))]
        lines = code.splitlines() or [""]
        body = "\n".join(indent + line if line else "" for line in lines)
        cursor.beginEditBlock()
        if text.strip():
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            # 上一行以冒號結尾時，插入的程式碼要多縮一層
            if text.split("#", 1)[0].rstrip().endswith(":"):
                body = "\n".join(INDENT + line if line else "" for line in body.split("\n"))
            cursor.insertText("\n" + body)
        else:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(body)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.setFocus()
