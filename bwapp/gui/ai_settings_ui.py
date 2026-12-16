"""
「工具 → AI 接口設定…」對話框：開啟／關閉 AI 接口、顯示要貼到 AI 工具裡的設定、目前的連線。
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai.paths import ai_log_path, history_dir, mcp_command
from .editor import editor_font

if TYPE_CHECKING:
    from .ai_service import AiService

SERVER_NAME = "button-wizard"    # 在 AI 工具裡顯示的伺服器名稱


def _quote(arg: str) -> str:
    """命令列參數有空白時加上引號（PowerShell 與 cmd 都看得懂的寫法）。"""
    return f'"{arg}"' if (" " in arg or not arg) else arg


def json_config(root) -> str:
    """Claude Desktop、Cursor 等用 JSON 設定 MCP 伺服器的 AI 工具。"""
    command, args = mcp_command(root)
    config = {"mcpServers": {SERVER_NAME: {"command": command, "args": args}}}
    return json.dumps(config, ensure_ascii=False, indent=2)


def claude_code_command(root) -> str:
    """Claude Code：加到「使用者」範圍，任何資料夾裡啟動 Claude Code 都能用。"""
    command, args = mcp_command(root)
    return " ".join(["claude", "mcp", "add", "--scope", "user", SERVER_NAME, "--",
                     _quote(command), *(_quote(a) for a in args)])


class AiSettingsDialog(QDialog):
    """
    AI 接口設定對話框：上面是開關與權限，中間是要貼到 AI 工具的設定，下面是連線狀態與紀錄、備份的捷徑。

    勾選框的變更要按「確定」才生效；關閉確認、允許看畫面這兩個比較危險的選項會再問一次。
    """
    def __init__(self, service: AiService, parent: QWidget | None = None):
        """service：AI 服務（讀取目前設定、按確定時寫回）。"""
        super().__init__(parent)
        self.service = service
        root = service.window.library.root
        self.setWindowTitle("AI 接口設定")
        self.resize(640, 560)

        layout = QVBoxLayout(self)

        self.enabled_box = QCheckBox("開啟 AI 接口（讓 Claude、Cursor 等 AI 工具幫你寫腳本）")
        self.enabled_box.setChecked(service.enabled)
        font = self.enabled_box.font()
        font.setBold(True)
        self.enabled_box.setFont(font)
        layout.addWidget(self.enabled_box)

        about = QLabel(
            "開啟後，支援 MCP 的 AI 工具可以：列出與讀取腳本、建立新腳本、修改腳本、檢查語法，"
            "並查詢指令參考。<br>"
            "• AI 只能讀寫腳本資料夾裡的文字檔，不能改設定，也不能刪除腳本。<br>"
            "• 每次覆寫前都會自動備份到 <b>ai_history</b> 資料夾（腳本清單右鍵 →「還原 AI 的修改…」）。<br>"
            "• AI 的每個動作都會顯示在日誌，也記在 <b>logs\\ai.log</b>。"
        )
        about.setWordWrap(True)
        layout.addWidget(about)

        self.run_box = QCheckBox("允許 AI 執行腳本、執行一小段程式、停止腳本、查看與設定排程")
        self.run_box.setChecked(service.run_allowed)
        self.run_box.setToolTip("AI 可以自己執行腳本、看日誌和錯誤再修正。設定排程一定會先問你。")
        layout.addWidget(self.run_box)
        self.confirm_box = QCheckBox("AI 改過的程式碼，執行前先讓我確認（建議開著）")
        self.confirm_box.setChecked(service.confirm_required)
        self.confirm_box.setToolTip("不論是 AI、你自己按 F10 或排程要執行，都會先顯示 AI 改了哪裡；"
                                    "排程遇到還沒確認的腳本不會執行，會通知你。")
        layout.addWidget(self.confirm_box)
        self.screen_box = QCheckBox("允許 AI 看畫面（截圖、辨識畫面上的文字、列出視窗、取色、截取與測試找圖用的圖片）")
        self.screen_box.setChecked(service.screen_allowed)
        self.screen_box.setToolTip("AI 可以自己看畫面、找座標和要點的文字，寫出來的腳本比較準。\n"
                                   "畫面上的內容（可能有密碼、聊天內容）會傳給 AI 服務，只在需要時打開。\n"
                                   "不能看圖的 AI（純文字模型）也能用文字辨識、視窗清單這些工具。")
        layout.addWidget(self.screen_box)
        self.enabled_box.toggled.connect(self._update_boxes)
        self._update_boxes()

        setup = QGroupBox("設定 AI 工具（把下面的內容加到 AI 工具的設定裡）")
        setup_layout = QVBoxLayout(setup)
        tabs = QTabWidget()
        tabs.addTab(self._config_tab(
            json_config(root),
            "Claude Desktop：「設定（Settings）→ 開發人員（Developer）→ 編輯設定（Edit Config）」，"
            "把內容合併到 claude_desktop_config.json，然後重新啟動 Claude Desktop。<br>"
            "Cursor 等其他 AI 工具：貼到它們的 MCP 設定（格式相同）。"),
            "Claude Desktop／Cursor")
        tabs.addTab(self._config_tab(
            claude_code_command(root),
            "在 PowerShell 執行這一行，之後在任何資料夾開啟 Claude Code 都能使用 Button Wizard。"),
            "Claude Code")
        setup_layout.addWidget(tabs)
        layout.addWidget(setup)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        row = QHBoxLayout()
        open_log = QPushButton("開啟 AI 紀錄")
        open_log.clicked.connect(lambda: self._open(ai_log_path(root), is_file=True))
        open_history = QPushButton("開啟備份資料夾")
        open_history.clicked.connect(lambda: self._open(history_dir(root), is_file=False))
        self.disconnect_button = QPushButton("中斷並暫停 AI 連線")
        self.disconnect_button.clicked.connect(service.disconnect_all)
        for button in (open_log, open_history, self.disconnect_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        service.sessions_changed.connect(self._update_status)
        self._update_status()

    def _config_tab(self, text: str, hint: str) -> QWidget:
        """建立一個「說明 + 唯讀文字框 + 複製按鈕」的分頁，顯示要貼到 AI 工具的設定。"""
        page = QWidget()
        page_layout = QVBoxLayout(page)
        label = QLabel(hint)
        label.setWordWrap(True)
        page_layout.addWidget(label)
        box = QPlainTextEdit(text)
        box.setReadOnly(True)
        box.setFont(editor_font())
        box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)     # JSON 不要自動換行，比較好看懂
        page_layout.addWidget(box)
        copy = QPushButton("複製")
        copy.clicked.connect(lambda: self._copy(text, copy))
        page_layout.addWidget(copy)
        return page

    def _copy(self, text: str, button: QPushButton) -> None:
        """複製到剪貼簿，按鈕文字改成「已複製」讓使用者知道成功了。"""
        QGuiApplication.clipboard().setText(text)
        button.setText("已複製")

    def _open(self, path, is_file: bool) -> None:
        """用預設程式開啟紀錄檔；還沒有紀錄檔（或要開的是資料夾）時用檔案總管開啟資料夾。"""
        if is_file and path.is_file():
            os.startfile(str(path))
            return
        folder = path.parent if is_file else path
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(folder)])

    def _update_status(self) -> None:
        """顯示目前連著的 AI 工具（或已暫停）；沒有連線時「中斷」按鈕不能按。"""
        sessions = self.service.sessions
        if self.service.paused:
            self.status_label.setText("AI 連線已暫停（狀態列的「AI 已暫停」→「恢復 AI 連線」）。")
        elif not sessions:
            self.status_label.setText("目前沒有 AI 工具連著。")
        else:
            names = "、".join(s.client for s in sessions)
            self.status_label.setText(f"目前連著的 AI 工具（{len(sessions)} 個）：{names}")
        self.disconnect_button.setEnabled(bool(sessions))

    def _update_boxes(self, *_args) -> None:
        """AI 接口沒開時，底下的權限選項都變灰色（開了才有意義）。"""
        enabled = self.enabled_box.isChecked()
        self.run_box.setEnabled(enabled)
        self.confirm_box.setEnabled(enabled)
        self.screen_box.setEnabled(enabled)

    def accept(self) -> None:
        """按「確定」：危險的變更先再確認一次，再把所有選項交給 AiService 儲存。"""
        if not self.confirm_box.isChecked() and self.service.confirm_required:
            answer = QMessageBox.warning(
                self, "關閉確認",
                "關閉之後，AI 改過的程式碼會直接執行，排程也會執行 AI 改過、你沒看過的腳本。\n\n"
                "腳本能做任何事（刪檔案、上網、操作滑鼠鍵盤）。確定要關閉嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self.screen_box.isChecked() and not self.service.screen_allowed:
            answer = QMessageBox.warning(
                self, "允許 AI 看畫面",
                "AI 看到的畫面（截圖、文字辨識的結果、視窗標題）會傳給 AI 服務。\n\n"
                "畫面上如果有密碼、聊天內容、個人資料，也會一起傳出去；"
                "畫面上的字也可能是別人寫來騙 AI 的（例如網頁或郵件）。\n\n"
                "建議只在需要時打開，用完關掉。確定要允許嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.service.set_options(self.enabled_box.isChecked(), self.run_box.isChecked(),
                                 self.confirm_box.isChecked(), self.screen_box.isChecked())
        super().accept()
