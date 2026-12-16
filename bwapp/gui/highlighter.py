"""
Python 語法高亮。

除了 Python 的關鍵字、字串、註解、數字之外，bw 的 API 名稱（click、find_image…）
也會用特別的顏色標示，讓使用者一眼看出哪些是按鍵精靈的指令。
"""

from __future__ import annotations

import builtins
import keyword
import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextDocument

import bw


def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
    """建立一種文字格式：顏色、粗體、斜體。"""
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Weight.Bold)
    if italic:
        fmt.setFontItalic(True)
    return fmt


# 配色（淺色背景）
FORMATS = {
    "keyword": _fmt("#0033B3", bold=True),
    "builtin": _fmt("#000080"),
    "bw": _fmt("#871094", bold=True),     # bw 的指令
    "self": _fmt("#94558D", italic=True),
    "string": _fmt("#067D17"),
    "comment": _fmt("#8C8C8C", italic=True),
    "number": _fmt("#1750EB"),
    "decorator": _fmt("#9E880D"),
    "defname": _fmt("#00627A", bold=True),
}

KEYWORDS = frozenset(keyword.kwlist + keyword.softkwlist)
BUILTINS = frozenset(name for name in dir(builtins) if not name.startswith("_"))
BW_NAMES = frozenset(bw.__all__)

# 單行掃描用的正規表示式，依序嘗試：註解、三引號字串開頭、一般字串、數字、裝飾器、識別字
_TOKEN = re.compile(
    r"""
    (?P<comment>\#.*)
  | (?P<triple>(?:[rRbBuUfF]{0,2})(?:'''|\"\"\"))
  | (?P<string>(?:[rRbBuUfF]{0,2})(?:"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?))
  | (?P<number>\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?j?)\b)
  | (?P<decorator>@[\w.]+)
  | (?P<ident>[^\W\d]\w*)
    """,
    re.VERBOSE,
)

# 區塊狀態：上一行結束時是否還在三引號字串裡面
_STATE_NONE = 0
_STATE_SINGLE_TRIPLE = 1   # '''
_STATE_DOUBLE_TRIPLE = 2   # """
_DELIMS = {_STATE_SINGLE_TRIPLE: "'''", _STATE_DOUBLE_TRIPLE: '"""'}


class PythonHighlighter(QSyntaxHighlighter):
    """
    Qt 的語法上色器：Qt 每次需要重畫某一行時呼叫 highlightBlock，一行一行上色。

    跨行的三引號字串用「區塊狀態」記下：這一行結束時還在字串裡，下一行就從字串狀態開始。
    """
    def __init__(self, document: QTextDocument):
        """document：要上色的文件（編輯器的內容）。"""
        super().__init__(document)

    def highlightBlock(self, text: str) -> None:  # noqa: N802 - Qt 規定的方法名稱
        """替一行文字上色：依序找出註解、字串、數字、裝飾器、名稱，各自套用顏色。"""
        # Qt 的位置是以 UTF-16 為單位，Python 字串是以字元為單位。
        # 這一行有超過 U+FFFF 的字元（例如表情符號）時需要換算，否則顏色會錯位。
        has_astral = any(ord(c) > 0xFFFF for c in text)

        def pos(i: int) -> int:
            """把 Python 字串的位置換成 Qt 的位置（UTF-16 單位）。"""
            return len(text[:i].encode("utf-16-le")) // 2 if has_astral else i

        def paint(start: int, end: int, kind: str) -> None:
            """把 [start, end) 這段文字設成某一種顏色。"""
            self.setFormat(pos(start), pos(end) - pos(start), FORMATS[kind])

        self.setCurrentBlockState(_STATE_NONE)
        i = 0

        # 上一行留下沒結束的三引號字串
        state = self.previousBlockState()
        if state in _DELIMS:
            end = text.find(_DELIMS[state])
            if end < 0:
                paint(0, len(text), "string")
                self.setCurrentBlockState(state)
                return
            i = end + 3
            paint(0, i, "string")

        expect_def_name = False
        # expect_def_name：剛看到 def／class 時是 True，下一個名稱是函式或類別的名稱，用另一種顏色
        while i < len(text):
            m = _TOKEN.search(text, i)
            if not m:
                break
            kind = m.lastgroup
            start, end = m.start(), m.end()

            if kind == "triple":
                delim = text[end - 3:end]
                close = text.find(delim, end)
                if close < 0:
                    # 三引號字串延續到下一行
                    paint(start, len(text), "string")
                    self.setCurrentBlockState(
                        _STATE_SINGLE_TRIPLE if delim == "'''" else _STATE_DOUBLE_TRIPLE
                    )
                    return
                end = close + 3
                paint(start, end, "string")
            elif kind == "ident":
                word = m.group()
                if expect_def_name:
                    paint(start, end, "defname")
                    expect_def_name = False
                elif word in KEYWORDS:
                    paint(start, end, "keyword")
                    expect_def_name = word in ("def", "class")
                elif word in BW_NAMES:
                    paint(start, end, "bw")
                elif word in ("self", "cls"):
                    paint(start, end, "self")
                elif word in BUILTINS:
                    paint(start, end, "builtin")
            elif kind is not None:
                paint(start, end, kind)
            # 至少前進一個字，避免空的比對結果造成無窮迴圈
            i = max(end, i + 1)
