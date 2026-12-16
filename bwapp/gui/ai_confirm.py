"""
AI 接口的確認與還原對話框（docs/AI_INTERFACE_PLAN.md 第 4.2 節）。

- ConfirmDialog：執行 AI 改過的腳本、執行 AI 給的一段程式、AI 要設定排程之前，讓使用者看過再決定。
  顯示和上一次確認過的版本的差異（綠色是新增、紅色是刪除），使用者只要看改了哪裡。
  不擋住整個程式的事件迴圈（用 show() 而不是 exec()）：等使用者回答的時候，其他 AI 請求、排程計時都照常處理。
- RestoreDialog：從 ai_history\\ 選一份 AI 修改前的備份還原。
"""

from __future__ import annotations

import datetime as dt
import difflib
import html
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..ai.paths import history_dir
from ..scheduler import Schedule
from .editor import editor_font

TRUST_MINUTES = 30            # 「這個 AI 連線接下來都不用問」維持幾分鐘
AI_CONFIRM_TIMEOUT = 5 * 60   # AI 要求的確認最多等使用者幾秒，沒回應就當作「不要執行」

_ADDED = "#E6F4EA"            # 新增的行（淡綠色）
_REMOVED = "#FCE8E6"          # 刪除的行（淡紅色）
_HUNK = "#5F6368"             # 「第 N 行」標題（灰色）


# ---------------------------------------------------------------------------
# 差異
# ---------------------------------------------------------------------------
def _decode(data: bytes) -> list[str]:
    """檔案內容轉成一行一行的文字（和編輯器一樣：UTF-8，失敗時用系統的編碼）。"""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("mbcs", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _file_order(rel: str) -> tuple[int, str]:
    """排序用的鍵：main.py 放最前面，其他檔案依路徑排序。"""
    return (0 if rel == "main.py" else 1, rel)       # main.py 放最前面


def _line(prefix: str, text: str, color: str | None) -> str:
    """差異裡的一行 HTML：前綴（行號或 +／-）加上內容，可以加背景色；空行用 &nbsp; 撐住高度。"""
    style = f' style="background:{color}"' if color else ""
    return f"<div{style}>{html.escape(prefix + text) or '&nbsp;'}</div>"


def diff_html(old: dict[str, bytes] | None, new: dict[str, bytes]) -> tuple[str, int]:
    """
    兩組 .py 檔的差異，回傳 (HTML, 有改到的檔案數)。old 是 None（沒有確認過的版本）時顯示整份新的程式碼。
    """
    parts: list[str] = []
    changed = 0
    names = sorted(set(new) | set(old or {}), key=_file_order)
    for rel in names:
        before = None if old is None else old.get(rel)
        after = new.get(rel)
        if before == after:
            continue
        changed += 1
        if after is None:
            parts.append(f"<h3>{html.escape(rel)}（刪除了這個檔案）</h3>")
            continue
        new_lines = _decode(after)
        if before is None:
            label = "（整份程式碼）" if old is None else "（新增的檔案）"
            parts.append(f"<h3>{html.escape(rel)}{label}</h3>")
            body = "".join(_line(f"{n:>4}  ", text, None if old is None else _ADDED)
                           for n, text in enumerate(new_lines, 1))
            parts.append(f'<div style="font-family:monospace">{body}</div>')
            continue
        parts.append(f"<h3>{html.escape(rel)}</h3>")
        rows: list[str] = []
        # autojunk=False：不要把常出現的行（空行、縮排）當成雜訊忽略，程式碼的差異才會準確
        matcher = difflib.SequenceMatcher(None, _decode(before), new_lines, autojunk=False)
        for group in matcher.get_grouped_opcodes(3):          # 改到的地方，上下各多顯示 3 行
            first = group[0]
            rows.append(f'<div style="color:{_HUNK}">── 第 {first[3] + 1} 行附近 ──</div>')
            for tag, i1, i2, j1, j2 in group:
                if tag == "equal":
                    rows.extend(_line("   ", t, None) for t in new_lines[j1:j2])
                    continue
                if tag in ("replace", "delete"):
                    rows.extend(_line(" - ", t, _REMOVED) for t in _decode(before)[i1:i2])
                if tag in ("replace", "insert"):
                    rows.extend(_line(" + ", t, _ADDED) for t in new_lines[j1:j2])
        parts.append(f'<div style="font-family:monospace">{"".join(rows)}</div>')
    if not parts:
        parts.append("<p>（和確認過的版本一樣，沒有差異）</p>")
    return "".join(parts), changed


def code_html(code: str) -> str:
    """一段程式碼（run_code 的內容），加上行號。"""
    body = "".join(_line(f"{n:>4}  ", text, None) for n, text in enumerate(code.split("\n"), 1))
    return f'<div style="font-family:monospace">{body}</div>'


def schedules_html(old: list[Schedule], new: list[Schedule]) -> str:
    """排程的「原本」與「改成」，用好讀的文字列出來。"""
    def items(schedules: list[Schedule]) -> str:
        """把一組排程列成 HTML 清單項目：白話說明、執行方式、是否停用。"""
        if not schedules:
            return "<li>（沒有排程）</li>"
        rows = []
        for s in schedules:
            mode = "Windows 工作排程器" if s.mode == "windows" else "Button Wizard 開著時"
            state = "" if s.enabled else "（停用）"
            rows.append(f"<li>{html.escape(s.describe())}　<span style='color:{_HUNK}'>{mode}{state}</span></li>")
        return "".join(rows)
    return f"<h3>原本</h3><ul>{items(old)}</ul><h3>改成</h3><ul>{items(new)}</ul>"


# ---------------------------------------------------------------------------
# 確認對話框
# ---------------------------------------------------------------------------
class ConfirmDialog(QDialog):
    """
    看過內容再決定要不要做。accepted（按了確定）、timed_out（等太久自動取消）、trust_checked（勾了「接下來都不用問」）。

    置頂、閃爍工作列；Button Wizard 縮在系統匣時也會跳出來（它沒有父視窗在畫面上，也能單獨顯示）。
    開著的時候其他視窗不能操作（ApplicationModal），但不會卡住事件迴圈。
    """

    def __init__(self, parent: QWidget | None, *, title: str, heading: str, detail: str, body: str,
                 accept_text: str = "執行", reject_text: str = "不要執行", trust_option: bool = False,
                 timeout: int | None = None):
        """
        title／heading／detail：視窗標題、粗體標題、說明文字；body：要讓使用者看的內容（HTML）。
        accept_text／reject_text：兩個按鈕的文字；trust_option：顯示「接下來都不用問」勾選框；
        timeout：幾秒沒回答就自動選「不要執行」（None = 一直等）。
        """
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(760, 620)
        self.timed_out = False
        self._remaining = timeout

        layout = QVBoxLayout(self)
        head = QLabel(heading)
        font = head.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 1)
        head.setFont(font)
        head.setWordWrap(True)
        layout.addWidget(head)
        info = QLabel(detail)
        info.setWordWrap(True)
        layout.addWidget(info)

        self.body = QTextBrowser()
        self.body.setFont(editor_font())
        self.body.setHtml(body)
        self.body.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        layout.addWidget(self.body, 1)

        self.trust_box: QCheckBox | None = None
        if trust_option:
            self.trust_box = QCheckBox(f"這個 AI 連線接下來 {TRUST_MINUTES} 分鐘都不用再問我（直接執行它改的程式碼）")
            layout.addWidget(self.trust_box)

        row = QHBoxLayout()
        self.countdown = QLabel()
        row.addWidget(self.countdown, 1)
        buttons = QDialogButtonBox()
        self.accept_button = buttons.addButton(accept_text, QDialogButtonBox.ButtonRole.AcceptRole)
        self.reject_button = buttons.addButton(reject_text, QDialogButtonBox.ButtonRole.RejectRole)
        self.reject_button.setDefault(True)             # 不小心按 Enter 時，是「不要執行」
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        if timeout is not None:
            self._timer.start()
            self._show_remaining()

    @property
    def trust_checked(self) -> bool:
        """使用者有沒有勾「這個 AI 連線接下來都不用再問」。"""
        return self.trust_box is not None and self.trust_box.isChecked()

    def present(self) -> None:
        """顯示在最上面並閃爍工作列，提醒使用者有東西在等他決定。"""
        self.show()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self, 0)

    def _tick(self) -> None:
        """每秒倒數一次；時間到就當作使用者選「不要執行」，並記下是逾時（回給 AI 的原因不同）。"""
        if self._remaining is None:
            return
        self._remaining -= 1
        if self._remaining <= 0:
            self.timed_out = True
            self.reject()
            return
        self._show_remaining()

    def _show_remaining(self) -> None:
        """更新倒數文字（分:秒）。"""
        minutes, seconds = divmod(max(0, self._remaining or 0), 60)
        self.countdown.setText(f"沒有回答的話，{minutes}:{seconds:02d} 後自動選「不要執行」")

    def done(self, result: int) -> None:
        """對話框關閉（不論按哪個按鈕或逾時）時停止倒數計時。"""
        self._timer.stop()
        super().done(result)


# ---------------------------------------------------------------------------
# 從備份還原
# ---------------------------------------------------------------------------
def list_backups(root: Path, name: str) -> list[tuple[str, dt.datetime | None, list[str]]]:
    """腳本的備份（新的在前面）：(資料夾名稱, 時間, 裡面的檔案相對路徑)。"""
    base = history_dir(root) / name
    if not base.is_dir():
        return []
    result = []
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        try:
            # 備份資料夾的名稱是「年月日-時分秒-毫秒」，前 15 個字就是日期與時間
            when = dt.datetime.strptime(folder.name[:15], "%Y%m%d-%H%M%S")
        except ValueError:
            when = None
        files = sorted((p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()),
                       key=_file_order)
        if files:
            result.append((folder.name, when, files))
    return result


class RestoreDialog(QDialog):
    """選一份備份、看它和現在的差異，按「還原」把那個檔案換回去（現在的內容會先備份起來）。"""

    def __init__(self, parent: QWidget | None, root: Path, name: str, folder: Path):
        """root：腳本資料夾；name：腳本名稱；folder：腳本自己的資料夾。左邊列出每一份備份的每個檔案，右邊顯示差異。"""
        super().__init__(parent)
        self.setWindowTitle(f"還原 AI 的修改：{name}")
        self.resize(820, 600)
        self.root, self.name, self.folder = root, name, folder
        self.restored: list[str] = []          # 還原了哪些檔案

        layout = QVBoxLayout(self)
        intro = QLabel("AI 每次覆寫檔案之前都會先備份。選一份備份，下面會顯示「備份 → 現在」的差異"
                       "（紅色是還原後會回來的內容、綠色是還原後會消失的內容）。")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMaximumWidth(260)
        row.addWidget(self.list)
        self.body = QTextBrowser()
        self.body.setFont(editor_font())
        self.body.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        row.addWidget(self.body, 1)
        layout.addLayout(row, 1)

        buttons = QDialogButtonBox()
        self.restore_button = QPushButton("還原這個版本")
        buttons.addButton(self.restore_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton("關閉", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        self.restore_button.clicked.connect(self._restore)
        layout.addWidget(buttons)

        for stamp, when, files in list_backups(root, name):
            label = when.strftime("%m/%d %H:%M:%S") if when else stamp
            for rel in files:
                item = QListWidgetItem(f"{label}　{rel}")
                item.setData(Qt.ItemDataRole.UserRole, (stamp, rel))
                self.list.addItem(item)
        self.list.currentItemChanged.connect(self._show)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.body.setHtml("<p>這個腳本沒有 AI 修改前的備份。</p>")
            self.restore_button.setEnabled(False)

    def _selected(self) -> tuple[str, str] | None:
        """目前選取的 (備份資料夾名稱, 檔案相對路徑)；沒有選取時回傳 None。"""
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _show(self, *_args) -> None:
        """顯示選取的備份和現在檔案的差異。"""
        selected = self._selected()
        if selected is None:
            return
        stamp, rel = selected
        backup = history_dir(self.root) / self.name / stamp / rel
        current = self.folder / rel
        old = {rel: backup.read_bytes()} if backup.is_file() else {}
        new = {rel: current.read_bytes()} if current.is_file() else {}
        body, _ = diff_html(old, new)
        self.body.setHtml(body)

    def _restore(self) -> None:
        """把選取的檔案換回備份的內容；換之前把現在的內容也備份起來，還原這件事本身也能反悔。"""
        selected = self._selected()
        if selected is None:
            return
        stamp, rel = selected
        backup = history_dir(self.root) / self.name / stamp / rel
        target = self.folder / rel
        answer = QMessageBox.question(
            self, "還原", f"要把「{self.name}」的 {rel} 換回 {stamp} 的備份嗎？\n\n"
                          "現在的內容會先備份起來，之後也可以再換回來。")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if target.is_file():
                keep = history_dir(self.root) / self.name / (
                    dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3] + "-before-restore") / rel
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, keep)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, target)
        except OSError as e:
            QMessageBox.warning(self, "無法還原", str(e))
            return
        self.restored.append(rel)
        self._show()
        QMessageBox.information(self, "已還原", f"已經把 {rel} 換回 {stamp} 的備份。")
