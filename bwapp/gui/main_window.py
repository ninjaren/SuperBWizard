"""
主視窗：左邊腳本清單、中間程式碼編輯器、下方日誌，上方工具列控制執行。

也負責排程：每 5 秒問一次排程引擎有沒有該執行的腳本，放進等待佇列，
沒有其他腳本在執行（也沒有在錄製、抓座標）時依序執行。有排程時關閉視窗會縮到系統匣，排程照常執行。
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSplitter,
    QStyle,
    QSystemTrayIcon,
    QToolButton,
    QWidget,
)

from bw.keycodes import parse_hotkey

from .. import __version__
from .. import package as script_package
from ..ai import tools as ai_tools
from ..ai.state import python_files
from ..library import MAIN_FILE, ScriptInfo, ScriptLibrary
from ..recorder import CodegenOptions, InputRecorder, RecorderError
from ..scheduler import Entry, Schedule, ScheduleEngine, autostart, describe_when, windows_tasks
from .ai_confirm import (
    AI_CONFIRM_TIMEOUT,
    ConfirmDialog,
    RestoreDialog,
    code_html,
    diff_html,
    list_backups,
    schedules_html,
)
from .ai_service import AiRun, AiService, Session
from .ai_settings_ui import AiSettingsDialog
from .bridge import HotkeyBridge, HotkeyError, RunnerBridge, RunnerMessage
from .editor import CodeEditor
from .log_view import LogView, last_location_in
from .package_ui import ExportDialog, ImportDialog, default_folder
from .picker import PickResult, PickResultDialog, ScreenPicker
from .recorder_ui import RecordingIndicator, RecordResultDialog, record_icon
from .schedule_ui import ScheduleDialog, ScheduleOverviewDialog
from .snippets import SNIPPETS
from .tray import TrayIcon, app_icon
from .window_spy import WindowSpyDialog

# 執行狀態 → (狀態列文字, 文字顏色)
STATUS_TEXT = {
    "idle": ("待命", "#606060"),
    "starting": ("啟動中…", "#1565C0"),
    "running": ("執行中", "#1B7F1B"),
    "paused": ("已暫停", "#B26A00"),
    "finished": ("執行完畢", "#606060"),
    "stopped": ("已停止", "#606060"),
    "error": ("發生錯誤", "#C62828"),
    "killed": ("沒有回應，已強制終止", "#C62828"),
}

# 腳本結束時在日誌中顯示的文字
EXIT_TEXT = {
    "finished": "執行完畢",
    "stopped": "已停止",
    "error": "因錯誤而結束",
    "killed": "沒有回應停止要求，已強制終止",
}

DEFAULT_RUN_STOP_KEY = "F10"
DEFAULT_PAUSE_KEY = "F9"

SCHEDULE_CHECK_MS = 5000   # 每幾毫秒檢查一次排程（排程的精確度是分鐘，5 秒足夠）


@dataclass
class RunRequest:
    """
    等待佇列裡的一個執行要求。

    source：誰要求的——"user"（使用者按執行／F10）、"schedule"（排程）、
    "external"（其他程式，例如 Windows 工作排程器的 run --via-app）、"ai"（AI 工具，run 是它的 AiRun）。
    排程與其他程式是「沒人看著」的執行：遇到 AI 改過、還沒確認的腳本不執行，改成通知使用者。
    """

    name: str
    reason: str | None          # 日誌顯示的原因（例如「排程：每天 08:30」）；None = 使用者按執行
    source: str
    run: AiRun | None = None

    @property
    def unattended(self) -> bool:
        """是不是「沒人看著」的執行（排程、其他程式）：這種執行不能跳確認對話框等人回答。"""
        return self.source in ("schedule", "external")


def _read_script(path: Path) -> str:
    """讀取腳本。優先用 UTF-8（容許 BOM）；失敗時改用系統編碼，避免舊檔案打不開。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except UnicodeDecodeError:
        with open(path, encoding="mbcs", errors="replace") as f:
            return f.read()


def _format_stamp(text: Any) -> str:
    """ai_state.json 裡的時間（ISO 格式）寫成「12/15 14:30」。"""
    try:
        when = dt.datetime.fromisoformat(str(text))
    except ValueError:
        return "不知道什麼時候"
    return f"{when.month}/{when.day} {when.hour:02d}:{when.minute:02d}"


class MainWindow(QMainWindow):
    """
    主視窗：左邊腳本清單、右邊編輯器與日誌，加上選單、工具列、狀態列與系統匣。

    同時也是整個程式的「指揮中心」：管理執行佇列（同一時間只執行一個腳本）、排程、熱鍵、
    錄製器、抓取工具，並替 AI 接口（self.ai）執行腳本、確認修改。
    """
    def __init__(
        self,
        library: ScriptLibrary,
        settings: QSettings,
        enable_hotkeys: bool = True,
        parent: QWidget | None = None,
        enable_tray: bool = True,
    ):
        """
        library：腳本庫；settings：設定檔（settings.ini）；enable_hotkeys／enable_tray：測試時關掉，
        避免搶走真正的 F10 熱鍵、在系統匣多出圖示。
        """
        super().__init__(parent)
        self.library = library
        self.settings = settings
        self.current: ScriptInfo | None = None
        self._minimized_for_run = False
        self._picker_mode = ""
        self._picking = False             # 抓座標／框選中（含結果對話框），排程要等一下
        self._showing_record_result = False
        self._run_reason: str | None = None   # 目前執行的腳本是誰啟動的（None = 使用者按執行）
        self._queue: list[RunRequest] = []       # 等待執行的腳本（排程、其他程式、AI 要求的）
        self._confirm_dialogs: list[ConfirmDialog] = []   # 開著的確認對話框（開著時不執行任何腳本）
        self._active_run: AiRun | None = None     # 正在執行的腳本是 AI 要求的時候，它的 AiRun
        self._dialog_requests: dict[int, RunRequest] = {}   # 確認對話框（id）→ 它在確認的執行要求
        self._warned_schedules: set[str] = set()   # 已經提醒過的排程格式錯誤
        self._quitting = False           # 真的要結束程式（不是縮到系統匣）
        self.quit_app_on_close = False   # 主視窗關閉時結束整個程式（由 app.run 設定；測試時不設定）
        self.engine = ScheduleEngine()
        self.tray: TrayIcon | None = None
        self.ai = AiService(self)        # AI 接口（MCP）：連線、權限與工具，見 ai_service.py
        script_package.cleanup_staging(library)   # 上次匯入腳本包到一半（程式當掉）留下的暫存資料夾
        self.spy: WindowSpyDialog | None = None   # 視窗偵測工具（第一次打開時才建立，之後重複使用）

        self.bridge = RunnerBridge(self)
        self.bridge.message.connect(self._on_runner_message)
        self.hotkeys = HotkeyBridge(self)
        self.hotkeys.run_stop_pressed.connect(self.toggle_run)
        self.hotkeys.pause_pressed.connect(self.toggle_pause)
        self.picker = ScreenPicker(self)
        self.picker.finished.connect(self._on_pick_finished)
        self.recorder = InputRecorder()
        self._warned_hotkeys: set[str] = set()   # 已經提醒過設定錯誤的熱鍵，避免重複提醒
        self._indicator: RecordingIndicator | None = None
        self._record_starting = False   # 已按下錄製、等視窗縮小後才真正開始

        self._build_widgets()
        self._build_actions()
        self._build_menus_and_toolbar()
        self._restore_settings()
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._build_tray()
        self.refresh_scripts(select=self.settings.value("last_script", "", str))
        self._update_run_state()
        if enable_hotkeys:
            self._start_hotkeys()
        self._start_schedules()
        self.ai.sessions_changed.connect(self._update_ai_status)
        self._update_ai_status()

    # =======================================================================
    # 介面建立
    # =======================================================================
    def _build_widgets(self) -> None:
        self.setWindowTitle("Button Wizard")
        self.setWindowIcon(app_icon())
        self.resize(1100, 720)

        # 左：腳本清單
        self.script_list = QListWidget()
        self.script_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.script_list.customContextMenuRequested.connect(self._show_script_menu)
        self.script_list.currentItemChanged.connect(self._on_script_selected)
        self.script_list.setMinimumWidth(160)

        # 中：編輯器；下：日誌
        self.editor = CodeEditor()
        self.editor.document().modificationChanged.connect(self._update_title)
        self.editor.cursor_line_changed.connect(
            lambda line, col: self.cursor_label.setText(f"第 {line} 行，第 {col} 欄")
        )
        self.log = LogView()
        self.log.location_activated.connect(self._on_log_location)

        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.addWidget(self.editor)
        self.right_splitter.addWidget(self.log)
        self.right_splitter.setStretchFactor(0, 3)
        self.right_splitter.setStretchFactor(1, 1)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.addWidget(self.script_list)
        self.main_splitter.addWidget(self.right_splitter)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([200, 900])
        self.setCentralWidget(self.main_splitter)

        # 狀態列
        self.status_label = QLabel()
        self.hotkey_label = QLabel()
        self.cursor_label = QLabel()
        self.schedule_label = QLabel()
        self.schedule_label.setToolTip("排程 → 排程總覽 可以看到所有排程")
        self.statusBar().addWidget(self.status_label)
        self.statusBar().addWidget(self.hotkey_label)
        # AI 連線狀態：有 AI 工具連著時才顯示，按一下可以開設定或中斷連線
        self.ai_button = QToolButton()
        self.ai_button.setAutoRaise(True)
        self.ai_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ai_button.setVisible(False)
        self.statusBar().addPermanentWidget(self.ai_button)
        self.statusBar().addPermanentWidget(self.schedule_label)
        self.statusBar().addPermanentWidget(self.cursor_label)

    def _icon(self, standard: QStyle.StandardPixmap) -> QIcon:
        """取得 Qt 內建的標準圖示（不用另外附圖檔）。"""
        return self.style().standardIcon(standard)

    def _action(self, text: str, slot, shortcut: str | None = None,
                icon: QStyle.StandardPixmap | None = None, tip: str | None = None) -> QAction:
        """建立一個選單／工具列共用的動作：文字、要呼叫的函式、快捷鍵、圖示與說明。"""
        act = QAction(text, self)
        if icon is not None:
            act.setIcon(self._icon(icon))
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
        if tip:
            act.setToolTip(tip)
            act.setStatusTip(tip)
        act.triggered.connect(slot)
        return act

    def _build_actions(self) -> None:
        """建立所有動作（新增、執行、停止、抓座標、錄製、排程……），選單、工具列、右鍵選單都共用這些動作。"""
        icons = QStyle.StandardPixmap
        self.act_new = self._action("新增腳本", self.new_script, "Ctrl+N", icons.SP_FileIcon, "建立一個新腳本")
        self.act_save = self._action("儲存", self.save_current, "Ctrl+S", icons.SP_DialogSaveButton,
                                     "儲存目前的腳本（Ctrl+S）")
        self.act_rename = self._action("重新命名…", self.rename_script, "F2")
        self.act_delete = self._action("刪除…", self.delete_script, None, icons.SP_TrashIcon)
        self.act_open_folder = self._action("開啟腳本資料夾", self.open_script_folder, None, icons.SP_DirOpenIcon,
                                            "在檔案總管中開啟目前腳本的資料夾")
        self.act_refresh = self._action("重新整理清單", lambda: self.refresh_scripts(), "F5", icons.SP_BrowserReload)
        self.act_import = self._action("匯入腳本包…", lambda: self.import_package(), None, None,
                                       "匯入別人分享的 .bwpack 腳本包（或壓縮成 zip 的腳本資料夾）")
        self.act_export = self._action("匯出腳本包…", self.export_package, None, None,
                                       "把一個或多個腳本打包成一個 .bwpack 檔，方便分享或搬到另一台電腦")
        self.act_quit = self._action("結束", self.quit_app, "Ctrl+Q")

        self.act_run = self._action("執行", self.run_script, None, icons.SP_MediaPlay)
        self.act_pause = self._action("暫停", self.toggle_pause, None, icons.SP_MediaPause)
        self.act_stop = self._action("停止", self.stop_script, None, icons.SP_MediaStop)
        self.act_record = self._action("錄製", self.toggle_recording, "Ctrl+R", None,
                                       "錄下鍵盤滑鼠操作並產生腳本（再按一次 F10 停止錄製）")
        self.act_record.setIcon(record_icon())

        self.act_pick = self._action("抓座標／顏色", lambda: self.start_picker("point"), "Ctrl+Shift+P",
                                     icons.SP_ArrowUp, "在螢幕上點一下，取得座標、顏色與視窗資訊")
        self.act_capture = self._action("截取找圖用的圖片", lambda: self.start_picker("region"), "Ctrl+Shift+I",
                                        icons.SP_DesktopIcon, "在螢幕上框選範圍，存成找圖用的圖片")
        self.act_read_text = self._action("框選讀文字", lambda: self.start_picker("text"), "Ctrl+Shift+T",
                                          icons.SP_FileDialogDetailedView,
                                          "在螢幕上框選範圍，辨識裡面的文字，產生讀字、找字、點文字的程式碼")
        self.act_spy = self._action("視窗偵測工具", self.show_window_spy, "Ctrl+Shift+W", icons.SP_ComputerIcon,
                                    "滑鼠移到視窗或按鈕上，即時顯示標題、類別、控制項與視窗內座標，"
                                    "並產生背景操作的程式碼")

        self.act_minimize = QAction("執行時最小化", self, checkable=True)
        self.act_minimize.setToolTip("執行腳本時自動把這個視窗縮小，避免擋住要操作的畫面")
        self.act_trace = QAction("顯示執行行", self, checkable=True)
        self.act_trace.setToolTip("執行時在編輯器標示目前執行到哪一行（腳本會稍微變慢）")
        self.act_clear_log = self._action("清除日誌", self.log.clear, None, icons.SP_DialogResetButton)

        self.act_edit_schedule = self._action("排程…", lambda: self.edit_schedules(), None, None,
                                              "設定目前的腳本在什麼時候自動執行")
        self.act_schedule_overview = self._action("排程總覽…", self.show_schedule_overview, None, None,
                                                  "列出所有腳本的排程與下一次執行的時間")
        self.act_pause_schedules = QAction("暫停所有排程", self, checkable=True)
        self.act_pause_schedules.setToolTip("暫停「Button Wizard 開著時執行」的排程（交給工作排程器的不受影響）")
        self.act_pause_schedules.toggled.connect(self._on_pause_schedules)
        self.act_close_to_tray = QAction("有排程時，關閉視窗改為縮到系統匣", self, checkable=True)
        self.act_close_to_tray.setToolTip("Button Wizard 要開著，排程才會執行；"
                                          "縮到系統匣後在圖示上按右鍵 →「結束」才會結束")
        self.act_autostart = QAction("登入 Windows 時自動啟動（縮在系統匣）", self, checkable=True)
        self.act_autostart.setToolTip("每次登入 Windows 時自動開啟 Button Wizard 並縮在系統匣，排程就會照常執行")
        self.act_autostart.triggered.connect(self.set_autostart)
        self.act_about = self._action("關於 Button Wizard", self.show_about)
        self.act_ai_settings = self._action("AI 接口設定…", self.show_ai_settings, None, None,
                                            "讓 Claude、Cursor 等 AI 工具讀寫你的腳本")
        self.act_ai_disconnect = self._action("中斷並暫停 AI 連線", lambda: self.ai.disconnect_all(), None, None,
                                              "停止 AI 啟動的腳本、中斷所有 AI 連線，並暫停到你按「恢復 AI 連線」為止")
        self.act_ai_resume = self._action("恢復 AI 連線", lambda: self.ai.resume())
        self.act_ai_resume.setVisible(False)
        self.act_ai_review = self._action("檢視 AI 的修改…", lambda: self.review_ai_changes(), None, None,
                                          "看 AI 改了哪裡，確認之後執行時就不會再問")
        self.act_ai_restore = self._action("還原 AI 的修改…", lambda: self.restore_ai_changes(), None, None,
                                           "從 AI 修改前的備份還原檔案")

    def _build_menus_and_toolbar(self) -> None:
        """把動作放進選單列與工具列。"""
        menu_file = self.menuBar().addMenu("檔案(&F)")
        for act in (self.act_new, self.act_save, None, self.act_rename, self.act_delete,
                    self.act_open_folder, self.act_refresh, None, self.act_import, self.act_export, None,
                    self.act_quit):
            menu_file.addSeparator() if act is None else menu_file.addAction(act)

        menu_run = self.menuBar().addMenu("執行(&R)")
        for act in (self.act_run, self.act_pause, self.act_stop, None, self.act_record, None,
                    self.act_minimize, self.act_trace):
            menu_run.addSeparator() if act is None else menu_run.addAction(act)

        self.insert_menu = self._build_insert_menu()
        menu_tools = self.menuBar().addMenu("工具(&T)")
        menu_tools.addAction(self.act_pick)
        menu_tools.addAction(self.act_capture)
        menu_tools.addAction(self.act_read_text)
        menu_tools.addAction(self.act_spy)
        menu_tools.addSeparator()
        menu_tools.addMenu(self.insert_menu)
        menu_tools.addAction(self.act_clear_log)
        menu_tools.addSeparator()
        menu_tools.addAction(self.act_ai_settings)

        menu_schedule = self.menuBar().addMenu("排程(&S)")
        for act in (self.act_edit_schedule, self.act_schedule_overview, None, self.act_pause_schedules, None,
                    self.act_close_to_tray, self.act_autostart):
            menu_schedule.addSeparator() if act is None else menu_schedule.addAction(act)
        # 「登入時自動啟動」的勾選狀態以登錄的實際內容為準（使用者可能在工作管理員裡停用）
        menu_schedule.aboutToShow.connect(self._refresh_autostart_check)

        menu_help = self.menuBar().addMenu("說明(&H)")
        menu_help.addAction(self.act_about)

        bar = self.addToolBar("主要工具列")
        bar.setObjectName("main_toolbar")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for act in (self.act_new, self.act_save, None, self.act_run, self.act_pause, self.act_stop,
                    self.act_record, None, self.act_pick, self.act_capture, self.act_read_text):
            bar.addSeparator() if act is None else bar.addAction(act)
        insert_button = QToolButton()
        insert_button.setText("插入指令")
        insert_button.setIcon(self._icon(QStyle.StandardPixmap.SP_FileDialogListView))
        insert_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        insert_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        insert_button.setMenu(self.insert_menu)
        bar.addWidget(insert_button)
        bar.addSeparator()
        # 開關型的選項用核取方塊顯示，一眼就看得出目前是開還是關
        for act in (self.act_minimize, self.act_trace):
            box = QCheckBox(act.text())
            box.setToolTip(act.toolTip())
            box.setChecked(act.isChecked())
            box.toggled.connect(act.setChecked)
            act.toggled.connect(box.setChecked)
            bar.addWidget(box)

    def _build_insert_menu(self) -> QMenu:
        """「插入指令」選單：依分類列出常用程式碼片段（見 snippets.py），點了就插入編輯器。"""
        menu = QMenu("插入指令", self)
        for category, items in SNIPPETS:
            sub = menu.addMenu(category)
            for label, code in items:
                act = sub.addAction(label)
                act.setToolTip(code)
                # c=code：把這一圈的程式碼「凍結」在 lambda 裡，否則所有選項都會插入最後一段
                act.triggered.connect(lambda _=False, c=code: self.insert_code(c))
            sub.setToolTipsVisible(True)
        return menu

    # =======================================================================
    # 設定
    # =======================================================================
    def _restore_settings(self) -> None:
        """還原上次的視窗位置、分隔線位置與各個勾選選項。"""
        s = self.settings
        geometry = s.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        for key, splitter in (("window/main_splitter", self.main_splitter),
                              ("window/right_splitter", self.right_splitter)):
            state = s.value(key)
            if state is not None:
                splitter.restoreState(state)
        self.act_minimize.setChecked(s.value("run/minimize", False, bool))
        self.act_trace.setChecked(s.value("run/trace_lines", True, bool))
        self.act_close_to_tray.setChecked(s.value("tray/close_to_tray", True, bool))
        self.act_pause_schedules.blockSignals(True)
        self.act_pause_schedules.setChecked(s.value("schedule/paused", False, bool))
        self.act_pause_schedules.blockSignals(False)

    def _save_settings(self) -> None:
        """把視窗狀態與選項寫回 settings.ini（關閉程式時呼叫）。"""
        s = self.settings
        s.setValue("window/geometry", self.saveGeometry())
        s.setValue("window/main_splitter", self.main_splitter.saveState())
        s.setValue("window/right_splitter", self.right_splitter.saveState())
        s.setValue("run/minimize", self.act_minimize.isChecked())
        s.setValue("run/trace_lines", self.act_trace.isChecked())
        s.setValue("tray/close_to_tray", self.act_close_to_tray.isChecked())
        s.setValue("schedule/paused", self.act_pause_schedules.isChecked())
        s.setValue("last_script", self.current.name if self.current else "")
        s.sync()

    def _start_hotkeys(self) -> None:
        """註冊全域熱鍵（預設 F10 執行／停止、F9 暫停）。被其他程式佔用時，退而改用只在本視窗有效的快捷鍵。"""
        run_key, pause_key = self._hotkey_names()
        try:
            self.hotkeys.start(run_key, pause_key)
            self.hotkey_label.setText(f"熱鍵：{run_key} 執行／停止，{pause_key} 暫停／繼續")
            self.act_run.setToolTip(f"執行目前的腳本（{run_key}）")
            self.act_stop.setToolTip(f"停止執行中的腳本（{run_key}）")
            self.act_pause.setToolTip(f"暫停／繼續（{pause_key}）")
        except HotkeyError as e:
            # 全域熱鍵被其他程式佔用：改用只在本視窗有效的快捷鍵，並提醒使用者
            self.log.append_line(f"{e}。改用只在本視窗有效的快捷鍵。", "warning")
            self.act_run.setShortcut(QKeySequence(run_key))
            self.act_pause.setShortcut(QKeySequence(pause_key))
            self.hotkey_label.setText(f"（全域熱鍵無法使用）{run_key} 執行，{pause_key} 暫停")

    # =======================================================================
    # 腳本清單
    # =======================================================================
    def refresh_scripts(self, select: str | None = None) -> None:
        """重新讀取腳本清單，並選取指定名稱（沒指定則保留目前選取）。"""
        if select is None and self.current:
            select = self.current.name
        self.script_list.blockSignals(True)
        self.script_list.clear()
        target_item = None
        for info in self.library.list():
            item = QListWidgetItem(info.name)
            item.setData(Qt.ItemDataRole.UserRole, info.name)
            tip = info.title if info.title != info.name else ""
            if info.description:
                tip = f"{tip}\n{info.description}".strip()
            schedules = [s for s in info.schedules if s.enabled]
            if schedules:
                tip = (tip + "\n排程：" + "；".join(s.describe() for s in schedules)).strip()
            item.setData(Qt.ItemDataRole.UserRole + 1, bool(schedules))
            ai_note = self._ai_note(info)
            item.setData(Qt.ItemDataRole.UserRole + 2, ai_note is not None)
            if ai_note:
                tip = (tip + "\n" + ai_note).strip()
            item.setToolTip(tip or info.name)
            self.script_list.addItem(item)
            if info.name == select:
                target_item = item
        self.script_list.blockSignals(False)
        self._mark_running_item()
        self._reload_schedules()

        if target_item is None and self.script_list.count() and self.current is None:
            target_item = self.script_list.item(0)
        if target_item is not None:
            self.script_list.setCurrentItem(target_item)
        elif self.current and self.library.get(self.current.name) is None:
            # 目前的腳本已經不存在（例如被刪除）
            self._load_script(None)

    def _item_for(self, name: str) -> QListWidgetItem | None:
        """找出清單中代表這個腳本的項目；找不到回傳 None。"""
        for i in range(self.script_list.count()):
            item = self.script_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == name:
                return item
        return None

    def _mark_running_item(self) -> None:
        """在清單中標示正在執行的腳本。"""
        running = self.bridge.script_path if self.bridge.is_running else None
        for i in range(self.script_list.count()):
            item = self.script_list.item(i)
            name = item.data(Qt.ItemDataRole.UserRole)
            is_running = running is not None and running.parent.name == name
            scheduled = bool(item.data(Qt.ItemDataRole.UserRole + 1))
            unreviewed = bool(item.data(Qt.ItemDataRole.UserRole + 2))
            # 名稱前的小圖示：▶ 執行中、🤖 AI 改過還沒確認、⏰ 有啟用的排程
            item.setText(("▶ " if is_running else "") + ("🤖 " if unreviewed else "")
                         + ("⏰ " if scheduled else "") + name)
            font = item.font()
            font.setBold(is_running)
            item.setFont(font)

    def _on_script_selected(self, item: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        """使用者在清單選了別的腳本：有沒存的修改先詢問，取消的話選取回原本的項目。"""
        name = item.data(Qt.ItemDataRole.UserRole) if item else None
        if self.current and name == self.current.name:
            return
        if not self._confirm_discard():
            # 使用者取消：選取回原本的項目
            self.script_list.blockSignals(True)
            self.script_list.setCurrentItem(previous)
            self.script_list.blockSignals(False)
            return
        self._load_script(self.library.get(name) if name else None)

    def _load_script(self, info: ScriptInfo | None) -> None:
        """把腳本載入編輯器（None = 清空並設成唯讀），清掉執行行、錯誤行的標示。"""
        self.current = info
        self.editor.set_exec_line(0)
        self.editor.set_error_line(0)
        if info is None:
            self.editor.setPlainText("")
            self.editor.setReadOnly(True)
        else:
            self.editor.setReadOnly(False)
            self.editor.setPlainText(_read_script(info.main_file))
        self.editor.document().setModified(False)
        self._update_title()
        self._update_run_state()

    def _show_script_menu(self, pos) -> None:
        """腳本清單的右鍵選單：在腳本上按右鍵時多出執行、排程、AI 修改、改名、刪除等項目。"""
        menu = QMenu(self)
        menu.addAction(self.act_new)
        if self.script_list.itemAt(pos) is not None:
            menu.addAction(self.act_run)
            menu.addAction(self.act_edit_schedule)
            name = self.script_list.itemAt(pos).data(Qt.ItemDataRole.UserRole)
            self.act_ai_review.setEnabled(bool(self.script_list.itemAt(pos).data(Qt.ItemDataRole.UserRole + 2)))
            self.act_ai_restore.setEnabled(bool(list_backups(self.library.root, name)))
            menu.addAction(self.act_ai_review)
            menu.addAction(self.act_ai_restore)
            menu.addSeparator()
            menu.addAction(self.act_rename)
            menu.addAction(self.act_delete)
            menu.addAction(self.act_open_folder)
            menu.addAction(self.act_export)
        menu.addSeparator()
        menu.addAction(self.act_import)
        menu.addAction(self.act_refresh)
        menu.exec(self.script_list.viewport().mapToGlobal(pos))

    # =======================================================================
    # 檔案操作
    # =======================================================================
    def _is_dirty(self) -> bool:
        """編輯器裡有沒有還沒儲存的修改。"""
        return self.current is not None and self.editor.document().isModified()

    def _confirm_discard(self) -> bool:
        """有未儲存的修改時詢問使用者。可以繼續回傳 True。"""
        if not self._is_dirty():
            return True
        answer = QMessageBox.question(
            self, "尚未儲存",
            f"腳本「{self.current.name}」有未儲存的修改，要儲存嗎？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_current()
        return answer == QMessageBox.StandardButton.Discard

    def save_current(self) -> bool:
        """儲存目前的腳本。成功（或不需要儲存）回傳 True。"""
        if self.current is None:
            return True
        if not self.editor.document().isModified():
            return True
        try:
            with open(self.current.main_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(self.editor.toPlainText())
        except OSError as e:
            QMessageBox.critical(self, "儲存失敗", f"無法儲存腳本：\n{e}")
            return False
        self.editor.document().setModified(False)
        self.statusBar().showMessage("已儲存", 2000)
        return True

    def new_script(self) -> None:
        """新增腳本：詢問名稱（預設是不重複的「新腳本」），建立後選取它。"""
        if not self._confirm_discard():
            return
        name, ok = QInputDialog.getText(self, "新增腳本", "腳本名稱：", text=self._unique_name("新腳本"))
        if not ok or not name:
            return
        try:
            info = self.library.create(name)
        except (ValueError, FileExistsError, OSError) as e:
            QMessageBox.warning(self, "無法建立腳本", str(e))
            return
        self.editor.document().setModified(False)  # 已確認過，不要再問一次
        self.refresh_scripts(select=info.name)

    def _unique_name(self, base: str) -> str:
        """產生不和現有腳本重複的名稱：新腳本、新腳本2、新腳本3……"""
        existing = {info.name for info in self.library.list()}
        if base not in existing:
            return base
        n = 2
        while f"{base}{n}" in existing:
            n += 1
        return f"{base}{n}"

    def _selected_name(self) -> str | None:
        """清單中目前選取的腳本名稱。"""
        item = self.script_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _is_script_running(self, name: str) -> bool:
        """這個腳本是不是正在執行。"""
        path = self.bridge.script_path
        return self.bridge.is_running and path is not None and path.parent.name == name

    def rename_script(self) -> None:
        """重新命名選取的腳本；執行中的不能改。工作排程器的工作、等待佇列、AI 紀錄都跟著換成新名稱。"""
        name = self._selected_name()
        if not name:
            return
        if self._is_script_running(name):
            QMessageBox.information(self, "無法重新命名", "腳本執行中，請先停止。")
            return
        if not self._confirm_discard():
            return
        new, ok = QInputDialog.getText(self, "重新命名", "新的名稱：", text=name)
        if not ok or not new or new == name:
            return
        try:
            info = self.library.rename(name, new)
        except (ValueError, FileExistsError, OSError) as e:
            QMessageBox.warning(self, "無法重新命名", str(e))
            return
        # 工作排程器的工作是用腳本名稱命名、執行的，要換成新的名稱
        if any(s.mode == "windows" for s in info.schedules):
            self._sync_windows_task(name, [])
            self._sync_windows_task(info.name, info.schedules)
        for request in self._queue:
            if request.name == name:
                request.name = info.name
        self.ai.state.rename(name, info.name)
        self.current = None
        self.refresh_scripts(select=info.name)

    def delete_script(self) -> None:
        """刪除選取的腳本（移到資源回收筒）。一併刪除它在工作排程器的工作、佇列裡的執行要求與 AI 紀錄。"""
        name = self._selected_name()
        if not name:
            return
        if self._is_script_running(name):
            QMessageBox.information(self, "無法刪除", "腳本執行中，請先停止。")
            return
        info = self.library.get(name)
        has_task = info is not None and any(s.mode == "windows" for s in info.schedules)
        extra = "\n\n這個腳本交給 Windows 工作排程器的排程也會一起刪除。" if has_task else ""
        answer = QMessageBox.question(
            self, "刪除腳本",
            f"要刪除腳本「{name}」嗎？\n\n整個腳本資料夾（含圖片）會移到資源回收筒，之後可以從回收筒還原。{extra}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.library.delete(name)
        except OSError as e:
            QMessageBox.warning(self, "無法刪除", str(e))
            return
        if has_task:
            self._sync_windows_task(name, [])
        for request in [r for r in self._queue if r.name == name]:
            self._queue.remove(request)
            if request.run is not None:
                request.run.finish("not_run", message=f"「{name}」被使用者刪除了，沒有執行")
        self.ai.state.forget(name)
        self.editor.document().setModified(False)
        self.current = None
        self.refresh_scripts(select="")
        if self.current is None and self.script_list.count():
            self.script_list.setCurrentRow(0)

    # -----------------------------------------------------------------------
    # 腳本包（匯出、匯入，見 bwapp/package.py）
    # -----------------------------------------------------------------------
    def export_package(self) -> None:
        dialog = ExportDialog(self.library, self._selected_name(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selected:
            return
        if self.current is not None and self.current.name in dialog.selected and self._is_dirty():
            answer = QMessageBox.question(
                self, "匯出腳本包", f"「{self.current.name}」有還沒儲存的修改，要先儲存再匯出嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Yes and not self.save_current():
                return
        path, _ = QFileDialog.getSaveFileName(self, "匯出腳本包", str(default_folder() / dialog.default_file_name()),
                                              f"腳本包 (*{script_package.PACKAGE_SUFFIX})")
        if not path:
            return
        self.export_package_to(dialog.selected, Path(path), dialog.include_schedules)

    def export_package_to(self, names: list[str], path: Path, include_schedules: bool = True) -> bool:
        """匯出（選好檔案之後；測試直接呼叫這個）。"""
        if path.suffix.lower() != script_package.PACKAGE_SUFFIX:
            path = path.with_name(path.name + script_package.PACKAGE_SUFFIX)
        try:
            result = script_package.export_scripts(self.library, names, path, include_schedules)
        except (script_package.PackageError, OSError) as e:
            QMessageBox.warning(self, "無法匯出", str(e))
            return False
        self.log.append_line(f"已匯出 {len(result.scripts)} 個腳本（{result.files} 個檔案，"
                             f"{script_package.describe_size(result.bytes)}）到 {result.path}", "system")
        self.statusBar().showMessage(f"已匯出到 {result.path}", 8000)
        return True

    def import_package(self, path: str | Path | None = None) -> bool:
        """匯入腳本包：選檔案 → 檢查 → 確認對話框（要匯入哪些、名稱、同名怎麼辦）→ 匯入。"""
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, "匯入腳本包", str(default_folder()),
                f"腳本包 (*{script_package.PACKAGE_SUFFIX} *.zip);;所有檔案 (*)")
            if not path:
                return False
        try:
            pkg = script_package.read_package(path)
        except script_package.PackageError as e:
            QMessageBox.warning(self, "無法匯入", str(e))
            return False
        busy = {info.name for info in self.library.list() if self._is_script_running(info.name)}
        if self._is_dirty():
            busy.add(self.current.name)
        dialog = ImportDialog(self.library, pkg, busy, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        return self.import_items(pkg, dialog.items())

    def import_items(self, pkg: script_package.Package, items: list[script_package.ImportItem]) -> bool:
        """確認之後真的匯入（測試直接呼叫這個）。"""
        old = {item.target: self.library.get(item.target) for item in items if item.replace}
        try:
            result = script_package.import_scripts(self.library, pkg, items)
        except (script_package.PackageError, OSError) as e:
            QMessageBox.warning(self, "無法匯入", str(e))
            self.refresh_scripts()
            return False
        for name in result.replaced:
            # 被取代的舊腳本：交給工作排程器的排程、等待佇列、AI 的紀錄都跟著清掉（新的排程已經停用）
            info = old.get(name)
            if info is not None and any(s.mode == "windows" for s in info.schedules):
                self._sync_windows_task(name, [])
            for request in [r for r in self._queue if r.name == name]:
                self._queue.remove(request)
                if request.run is not None:
                    request.run.finish("not_run", message=f"「{name}」被匯入的腳本取代了，沒有執行")
            self.ai.state.forget(name)
            if self.current is not None and self.current.name == name:
                self.editor.document().setModified(False)
                self.current = None          # 讓下面重新選取時重新載入編輯器
        for item in items:
            renamed = f"（同名，改名為「{item.target}」）" if item.target != item.source else ""
            replaced = "（取代了原本的腳本，舊的在資源回收筒）" if item.target in result.replaced else ""
            self.log.append_line(f"已從腳本包匯入「{item.target}」{renamed}{replaced}", "system")
        self.refresh_scripts(select=result.imported[0] if result.imported else None)
        notes = [f"已匯入 {len(result.imported)} 個腳本：{'、'.join(result.imported)}。"]
        if result.disabled_schedules:
            notes.append(f"匯入的 {result.disabled_schedules} 個排程已先停用：看過程式碼、確定沒問題後，"
                         "在腳本清單上按右鍵 →「排程…」打開。")
        notes.append("腳本就是程式，執行前請先看過內容。")
        QMessageBox.information(self, "匯入完成", "\n\n".join(notes))
        return True

    def open_script_folder(self) -> None:
        """用檔案總管開啟目前腳本的資料夾（沒有選腳本時開啟整個腳本資料夾）。"""
        folder = self.current.folder if self.current else self.library.root
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    # =======================================================================
    # 執行控制
    # =======================================================================
    def run_script(self) -> None:
        """執行目前的腳本（工具列的「執行」、F10）：先存檔，再走 _begin（需要時先確認 AI 的修改）。"""
        if self.bridge.is_running:
            return
        if self._confirm_dialogs:
            self._confirm_dialogs[-1].present()     # 已經有確認對話框在等回答
            return
        if self.current is None:
            QMessageBox.information(self, "沒有腳本", "請先在左邊選擇或新增一個腳本。")
            return
        if not self.save_current():
            return
        self._begin(RunRequest(self.current.name, None, "user"))

    # -----------------------------------------------------------------------
    # 開始執行：AI 改過、還沒確認的腳本要先確認（docs/AI_INTERFACE_PLAN.md 第 4.2 節）
    # -----------------------------------------------------------------------
    def _begin(self, request: RunRequest) -> bool:
        """開始一個執行要求。回傳 True = 已經開始執行，或正在等使用者確認（佇列要等一下）。"""
        run = request.run
        # run_code 的暫存腳本不在腳本庫裡，直接用 AiRun 帶來的資訊
        info = run.info if run is not None and run.is_code else self.library.get(request.name)
        if info is None:
            self.log.append_line(f"找不到腳本「{request.name}」，{request.reason or ''}沒有執行", "error")
            if run is not None:
                run.finish("not_run", message=f"找不到腳本「{request.name}」")
            return False
        if self._needs_confirm(request, info):
            if request.unattended:
                self._refuse_unconfirmed(request)
                return False
            self._ask_to_run(request, info)
            return True
        return self._launch(request, info)

    def _needs_confirm(self, request: RunRequest, info: ScriptInfo) -> bool:
        """
        這次執行前要不要先讓使用者確認：使用者關掉確認、或暫時信任這個 AI 連線就不用；
        AI 給的一段程式一定要；其他看腳本有沒有 AI 改過、還沒確認的內容。
        """
        if not self.ai.confirm_required:
            return False
        run = request.run
        if run is not None and self.ai.is_trusted(run.session):
            return False                    # 使用者允許這個 AI 連線暫時不用再問
        if run is not None and run.is_code:
            return True                     # AI 給的一段程式：一定要先看過
        return self.ai.state.needs_confirm(info.name, info.folder)

    def _refuse_unconfirmed(self, request: RunRequest) -> None:
        """排程或其他程式要執行 AI 改過、還沒確認的腳本：不執行，通知使用者。"""
        text = (f"「{request.name}」被 AI 改過、還沒確認，{request.reason}沒有執行。"
                "請先在 Button Wizard 確認（選這個腳本按執行，或在清單上按右鍵 →「檢視 AI 的修改…」）")
        self.log.append_line(text, "warning")
        if self.tray is not None:
            self.tray.notify("排程沒有執行", f"「{request.name}」被 AI 改過，請先確認再讓排程執行。", warning=True)

    def _launch(self, request: RunRequest, info: ScriptInfo) -> bool:
        """真正開始執行腳本；是 AI 要求的就記下它的 AiRun，執行過程的訊息才會轉給它。啟動失敗時通知 AI。"""
        if not self._start_script(info, request.reason):
            if request.run is not None:
                request.run.finish("not_run", message="無法啟動腳本，原因見 Button Wizard 的日誌")
            return False
        if request.run is not None:
            self._active_run = request.run
            request.run.on_started()
        return True

    def _ask_to_run(self, request: RunRequest, info: ScriptInfo) -> None:
        """跳出確認對話框（不會卡住事件迴圈），使用者回答之後才執行或放棄。"""
        run = request.run
        asker = f"AI（{run.session.client}）" if run is not None else ""
        if run is not None and run.is_code:
            heading = f"{asker}想執行一段程式"
            detail = ("這段程式沒有存成腳本。看過沒問題再按「執行」：它會像一般的腳本一樣操作滑鼠鍵盤，"
                      "按 F10 可以停止。")
            body = code_html(run.code or "")
        else:
            entry = self.ai.state.entry(info.name) or {}
            who = entry.get("client") or "AI"
            when = _format_stamp(entry.get("changed"))
            old = self.ai.state.approved_files(info.name)
            body, _ = diff_html(old, python_files(info.folder))
            heading = f"「{info.name}」被 AI 改過，還沒確認"
            if old is None:
                detail = f"這個腳本是 {who} 在 {when} 建立的，下面是整份程式碼。"
            else:
                detail = (f"{who} 在 {when} 修改了這個腳本。下面是和上一次確認過的版本的差異"
                          "（綠色是新增、紅色是刪除）。")
            if run is not None:
                detail += f"<br>{asker}要求執行它。"
            detail += "<br>按「執行」表示你看過了；之後內容沒有再改，就不會再問。"
        dialog = ConfirmDialog(self, title="確認執行", heading=heading, detail=detail, body=body,
                               trust_option=run is not None,
                               timeout=AI_CONFIRM_TIMEOUT if run is not None else None)
        self._confirm_dialogs.append(dialog)
        self._dialog_requests[id(dialog)] = request
        if run is not None:
            run.state = "confirming"
            run.pause_clock()                 # 等使用者確認的時間不算在 AI 給的時間限制裡
            self.ai.record(f"等使用者確認是否執行「{info.name}」", run.session.client)
        dialog.finished.connect(lambda result, d=dialog: self._run_confirmed(request, info, d, result))
        dialog.present()

    def _run_confirmed(self, request: RunRequest, info: ScriptInfo, dialog: ConfirmDialog, result: int) -> None:
        """
        使用者回答了確認對話框：同意就把目前內容記為確認過的版本並執行；不同意（或逾時、被取消）就告訴 AI 原因。

        最後用 singleShot(0) 讓佇列在事件迴圈的下一輪繼續，不在對話框的訊號處理中直接啟動下一個。
        """
        if dialog in self._confirm_dialogs:
            self._confirm_dialogs.remove(dialog)
        self._dialog_requests.pop(id(dialog), None)
        dialog.deleteLater()
        run = request.run
        # 使用者按了執行，但 AI 在那之前已經取消了：一樣不執行
        accepted = result == QDialog.DialogCode.Accepted and not (run is not None and run.cancelled)
        if accepted:
            if run is None or not run.is_code:
                self.ai.state.approve(info.name, info.folder)
                self.refresh_scripts()
            if run is not None:
                if dialog.trust_checked:
                    self.ai.trust(run.session)
                self.ai.record(f"使用者同意執行「{info.name}」", run.session.client)
                run.start_clock()
            if self.bridge.is_running:
                self._queue.insert(0, request)    # 不太可能發生：對話框開著時有腳本被啟動了，排到最前面
            else:
                self._launch(request, info)
        elif run is not None:
            status = "cancelled" if run.cancelled else ("no_response" if dialog.timed_out else "rejected")
            run.finish(status)
        else:
            self.log.append_line(f"沒有執行「{info.name}」", "system")
        QTimer.singleShot(0, self._run_queue)

    # -----------------------------------------------------------------------
    # AI 要求的執行（ai_service.AiRun 呼叫）
    # -----------------------------------------------------------------------
    def queue_ai_run(self, run: AiRun) -> None:
        """把 AI 要求的執行排進佇列；目前沒有在忙就馬上開始。"""
        request = RunRequest(run.info.name, run.reason, "ai", run)
        self._queue.append(request)
        run.start_clock()                     # 排隊等待的時間也算在時間限制裡
        if self._is_busy():
            self.log.append_line(f"{run.reason}要求執行「{run.info.name}」，等目前的工作結束後執行", "system")
        self._run_queue()

    def drop_ai_run(self, run: AiRun) -> None:
        """把 AI 要求的執行從佇列移除（逾時或被取消時）。"""
        self._queue = [r for r in self._queue if r.run is not run]

    def cancel_ai_confirm(self, run: AiRun) -> None:
        """AI 取消了呼叫：關閉這次執行還開著的確認對話框（等同選「不要執行」）。"""
        for dialog in list(self._confirm_dialogs):
            request = self._dialog_requests.get(id(dialog))
            if request is not None and request.run is run:
                dialog.reject()

    def ai_stop_script(self) -> dict[str, Any]:
        """stop_script 工具：停止正在執行的腳本，回報停的是哪一個。"""
        if not self.bridge.is_running:
            return {"stopped": False, "message": "目前沒有腳本在執行"}
        path = self.bridge.script_path
        name = self._active_run.info.name if self._active_run else (path.parent.name if path else "")
        self.stop_script()
        return {"stopped": True, "name": name, "message": f"已要求停止「{name}」"}

    def ai_status(self) -> dict[str, Any]:
        """get_status 工具：正在執行什麼、佇列、等使用者回答的對話框、錄製中、排程暫停、還沒確認的腳本、權限。"""
        running = None
        if self.bridge.is_running:
            path = self.bridge.script_path
            name = self._active_run.info.name if self._active_run else (path.parent.name if path else "")
            running = {"name": name, "status": self.bridge.status, "started_by": self._run_reason or "使用者"}
        unreviewed = [info.name for info in self.library.list()
                      if self.ai.state.needs_confirm(info.name, info.folder)]
        return {
            "running": running,
            "queue": [{"name": r.name, "reason": r.reason or "使用者"} for r in self._queue],
            "waiting_for_user": [d.windowTitle() for d in self._confirm_dialogs],
            "recording": self.recorder.is_recording,
            "schedules_paused": self.act_pause_schedules.isChecked(),
            "unreviewed_ai_changes": unreviewed,
            "permissions": self.ai.permissions(),
        }

    def ai_confirm_schedules(self, session: Session, info: ScriptInfo,
                             schedules: list[Schedule]) -> ai_tools.PendingResult:
        """AI 要設定排程：一定先讓使用者確認（排程會在沒人看著時執行腳本）。"""
        pending = ai_tools.PendingResult()
        dialog = ConfirmDialog(
            self, title="確認排程", heading=f"AI（{session.client}）想修改「{info.name}」的排程",
            detail="排程會在沒人看著的時候執行腳本，請確認時間是不是你要的。",
            body=schedules_html(info.schedules, schedules), accept_text="套用", reject_text="不要套用",
            timeout=AI_CONFIRM_TIMEOUT)
        self._confirm_dialogs.append(dialog)
        pending.on_cancel = dialog.reject

        def answered(result: int) -> None:
            """使用者回答了排程確認：同意就套用（並同步工作排程器），把結果交回 AI。"""
            if dialog in self._confirm_dialogs:
                self._confirm_dialogs.remove(dialog)
            dialog.deleteLater()
            if result == QDialog.DialogCode.Accepted:
                error = self._apply_schedules(info.name, schedules)
                if error:
                    pending.resolve(ai_tools.ToolResult.error(f"無法儲存排程：{error}"))
                else:
                    self.ai.record(f"使用者同意了「{info.name}」的排程", session.client)
                    pending.resolve(ai_tools.ToolResult(
                        {"name": info.name, "applied": True, "schedules": [s.to_dict() for s in schedules]},
                        text=f"使用者同意了，已經套用「{info.name}」的 {len(schedules)} 個排程："
                             + "；".join(s.describe() for s in schedules)))
            else:
                text = ("使用者沒有回應確認對話框，排程沒有改變" if dialog.timed_out
                        else "使用者拒絕了這個排程設定，排程沒有改變。不要重試，請問使用者想怎麼設定。")
                self.ai.record(f"「{info.name}」的排程沒有套用（{'沒有回應' if dialog.timed_out else '使用者拒絕'}）",
                               session.client)
                pending.resolve(ai_tools.ToolResult.error(text))
            QTimer.singleShot(0, self._run_queue)

        dialog.finished.connect(answered)
        dialog.present()
        return pending

    # -----------------------------------------------------------------------
    # 檢視、還原 AI 的修改
    # -----------------------------------------------------------------------
    def _ai_note(self, info: ScriptInfo) -> str | None:
        """腳本清單的提示：AI 改過、還沒確認時回傳說明，否則 None。"""
        if not self.ai.state.needs_confirm(info.name, info.folder):
            return None
        entry = self.ai.state.entry(info.name) or {}
        who = entry.get("client") or "AI"
        return f"🤖 {who} 在 {_format_stamp(entry.get('changed'))} 修改，還沒確認"

    def review_ai_changes(self, name: str | None = None) -> None:
        """右鍵 →「檢視 AI 的修改…」：顯示和確認過的版本的差異；按「標記為已確認」後執行時就不會再問。"""
        name = name or self._selected_name()
        info = self.library.get(name) if name else None
        if info is None:
            return
        if not self.ai.state.needs_confirm(info.name, info.folder):
            QMessageBox.information(self, "檢視 AI 的修改", f"「{info.name}」沒有需要確認的 AI 修改。")
            return
        old = self.ai.state.approved_files(info.name)
        body, _ = diff_html(old, python_files(info.folder))
        dialog = ConfirmDialog(self, title="檢視 AI 的修改", heading=f"AI 對「{info.name}」的修改",
                               detail="綠色是新增、紅色是刪除。按「標記為已確認」之後，執行時就不會再問。",
                               body=body, accept_text="標記為已確認", reject_text="關閉")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.ai.state.approve(info.name, info.folder)
            self.ai.record(f"使用者確認了 AI 對「{info.name}」的修改")
            self.refresh_scripts()

    def restore_ai_changes(self, name: str | None = None) -> None:
        """右鍵 →「還原 AI 的修改…」：從 ai_history 選一份 AI 修改前的備份換回來（見 RestoreDialog）。"""
        name = name or self._selected_name()
        info = self.library.get(name) if name else None
        if info is None:
            return
        if self.current is not None and self.current.name == name and not self._confirm_discard():
            return
        dialog = RestoreDialog(self, self.library.root, info.name, info.folder)
        dialog.exec()
        if dialog.restored:
            self.ai.record(f"使用者從備份還原了「{info.name}」的 {', '.join(dialog.restored)}")
            if self.current is not None and self.current.name == name:
                self._load_script(self.library.get(name))
            self.refresh_scripts()

    def _start_script(self, info: ScriptInfo, reason: str | None) -> bool:
        """
        開始執行腳本。reason：誰啟動的（例如「排程：每天 08:30」），None = 使用者自己按執行。
        排程啟動時不會先存檔：執行的是已經存檔的內容，編輯器裡還沒存的修改會提醒一下。
        """
        is_shown = self.current is not None and self.current.name == info.name
        if is_shown:
            self.editor.set_error_line(0)
            self.editor.set_exec_line(0)
        title = f"=== {reason}：開始執行「{info.name}」 ===" if reason else f"=== 開始執行「{info.name}」 ==="
        self.log.append_line(title, "system", bold=True)
        if reason and is_shown and self._is_dirty():
            self.log.append_line("編輯器裡的修改還沒存檔，這次執行的是已經存檔的版本", "warning")
        try:
            self.bridge.start(info.main_file, trace_lines=self.act_trace.isChecked())
        except Exception as e:  # noqa: BLE001 - 任何啟動失敗都要告訴使用者
            self.log.append_line(f"無法啟動腳本：{e}", "error")
            return False
        self._run_reason = reason
        self._update_run_state()
        # 選了「執行時縮小視窗」：記下是我們縮的，腳本結束時才知道要把視窗叫回來
        if self.act_minimize.isChecked() and self.isVisible() and not self.isMinimized():
            self._minimized_for_run = True
            self.showMinimized()
        return True

    def stop_script(self) -> None:
        """要求正在執行的腳本停止（不會卡住介面；結果由 exit 訊息通知）。"""
        if self.bridge.is_running:
            self.log.append_line("正在停止…", "system")
            self.bridge.stop()

    def toggle_run(self) -> None:
        """F10：錄製中就停止錄製；沒在執行就開始，執行中就停止。"""
        if self.recorder.is_recording or self._record_starting:
            self.stop_recording()
            return
        if self.bridge.is_running:
            self.stop_script()
        else:
            self.run_script()

    def toggle_pause(self) -> None:
        """F9：錄製中就暫停／繼續錄製；執行中就暫停／繼續腳本。"""
        if self.recorder.is_recording:
            self.recorder.toggle_pause()
            if self._indicator is not None:
                self._indicator.refresh()
            return
        if self.bridge.is_running:
            self.bridge.toggle_pause()

    def _shows_running_script(self) -> bool:
        """編輯器目前顯示的是不是正在執行的那個腳本。"""
        path = self.bridge.script_path
        return (self.current is not None and path is not None
                and self.current.main_file.resolve() == path)

    def _on_runner_message(self, msg: RunnerMessage) -> None:
        """
        處理執行中腳本送來的訊息（在主執行緒）：
        log → 日誌；error → 日誌並標示錯誤行；line → 標示執行行；status → 暫停／繼續；
        exit → 腳本結束：更新介面、需要時把視窗叫回來或用系統匣通知，再執行佇列裡的下一個。
        """
        if self._active_run is not None:
            self._active_run.on_message(msg)        # AI 要求的執行：收集日誌與錯誤，結束時交回給 AI
        if msg.kind == "log":
            level, text = msg.data
            self.log.append_line(text, level, msg.time)
        elif msg.kind == "error":
            self.log.append_line(msg.data.rstrip(), "error", msg.time)
            path = self.bridge.script_path
            if path is not None and self._shows_running_script():
                line = last_location_in(msg.data, str(path))
                if line:
                    self.editor.set_error_line(line)
        elif msg.kind == "line":
            if self._shows_running_script():
                self.editor.set_exec_line(msg.data)
        elif msg.kind == "status":
            if msg.data == "paused":
                self.log.append_line("=== 已暫停 ===", "system", msg.time)
            elif msg.data == "resumed":
                self.log.append_line("=== 繼續執行 ===", "system", msg.time)
            self._update_run_state()
        elif msg.kind == "exit":
            self.log.append_line(f"=== {EXIT_TEXT.get(msg.data, msg.data)} ===", "system", msg.time, bold=True)
            self.editor.set_exec_line(0)
            self._update_run_state()
            name = self.bridge.script_path.parent.name if self.bridge.script_path else ""
            failed = msg.data in ("error", "killed")
            if self.isHidden() and self.tray is not None:
                # 縮在系統匣時（通常是排程執行的）：不要突然跳出視窗，用通知告訴使用者
                self._minimized_for_run = False
                if failed:
                    self.tray.notify("腳本發生錯誤", f"「{name}」{EXIT_TEXT.get(msg.data, msg.data)}，"
                                     "按一下系統匣圖示查看日誌。", warning=True)
            elif self._minimized_for_run or failed:
                self._minimized_for_run = False
                self.showNormal()
                self.activateWindow()
            self._run_reason = None
            run, self._active_run = self._active_run, None
            if run is not None:
                run.on_exit(msg.data)
            # 等目前的訊息處理完再執行下一個排好的腳本
            QTimer.singleShot(0, self._run_queue)

    def _update_run_state(self) -> None:
        """依目前狀態（閒置、執行中、暫停、錄製中）更新按鈕能不能按、文字，以及狀態列與清單的標示。"""
        running = self.bridge.is_running
        status = self.bridge.status
        recording = self.recorder.is_recording or self._record_starting
        self.act_run.setEnabled(not running and not recording and self.current is not None)
        self.act_record.setEnabled(not running)
        self.act_record.setText("停止錄製" if recording else "錄製")
        self.act_pause.setEnabled(running and status in ("running", "paused"))
        self.act_pause.setText("繼續" if status == "paused" else "暫停")
        self.act_stop.setEnabled(running)
        has_script = self.current is not None
        for act in (self.act_save, self.act_rename, self.act_delete, self.act_capture):
            act.setEnabled(has_script)
        self.insert_menu.setEnabled(has_script)
        text, color = STATUS_TEXT.get(status, (status, "#606060"))
        name = self.bridge.script_path.parent.name if self.bridge.script_path else ""
        label = f"{text}：{name}" if running and name else text
        if recording:
            text, color, label = "錄製中", "#D32F2F", "錄製中"
        self.status_label.setText(f'<span style="color:{color}; font-weight:bold">● {label}</span>')
        self._mark_running_item()
        if hasattr(self, "schedule_label"):
            self._update_tray_tooltip()

    def _update_title(self, *_args) -> None:
        """視窗標題顯示目前的腳本名稱；有沒存的修改時加上 *。"""
        if self.current is None:
            self.setWindowTitle("Button Wizard")
        else:
            mark = " *" if self.editor.document().isModified() else ""
            self.setWindowTitle(f"{self.current.name}{mark} - Button Wizard")

    def _on_log_location(self, file: str, line: int) -> None:
        """日誌中雙擊錯誤位置：如果是目前的腳本就跳到那一行。"""
        if self.current and os.path.normcase(os.path.abspath(file)) == os.path.normcase(
                str(self.current.main_file.resolve())):
            self.editor.go_to_line(line)

    # =======================================================================
    # 插入指令與抓取工具
    # =======================================================================
    def insert_code(self, code: str) -> None:
        """在編輯器游標處插入程式碼（沒有開著腳本時不做事）。"""
        if self.current is None:
            return
        self.editor.insert_code(code)

    def start_picker(self, mode: str) -> None:
        """隱藏主視窗後開始抓取（不然主視窗會出現在截圖裡）。"""
        if mode == "region" and self.current is None:
            QMessageBox.information(self, "沒有腳本", "截取的圖片會存到腳本資料夾，請先選擇一個腳本。")
            return
        self._picker_mode = mode
        self._picking = True
        self.hide()
        # 等視窗真的消失（Windows 有淡出動畫）再截圖
        QTimer.singleShot(350, lambda: self.picker.start(mode))

    def show_window_spy(self) -> None:
        """打開視窗偵測工具（不擋住主視窗；已經開著就帶到前面）。"""
        if self.spy is None:
            self.spy = WindowSpyDialog(self)
            self.spy.insert_requested.connect(self._insert_from_spy)
        self.spy.show()
        self.spy.raise_()
        self.spy.activateWindow()

    def _insert_from_spy(self, code: str) -> None:
        """視窗偵測工具按「插入」：把產生的程式碼插入目前的腳本。"""
        if self.current is None:
            QMessageBox.information(self.spy, "沒有腳本", "請先在腳本清單選一個腳本，再插入程式碼。")
            return
        self.insert_code(code)
        self.statusBar().showMessage("已插入程式碼", 3000)

    def _on_pick_finished(self, result: PickResult | None) -> None:
        """
        抓座標／框選結束：叫回主視窗，有結果就顯示結果對話框（可以插入程式碼、存圖片）。

        不論結果如何，最後都讓等著的排程繼續（抓取期間排程會先等一下）。
        """
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            if result is None:
                return
            folder = self.current.folder if self.current else None
            dialog = PickResultDialog(result, folder, self)
            dialog.insert_requested.connect(self.insert_code)
            dialog.exec()
        finally:
            self._picking = False
            QTimer.singleShot(0, self._run_queue)

    # =======================================================================
    # 錄製
    # =======================================================================
    def toggle_recording(self) -> None:
        """工具列的「錄製」按鈕：沒在錄就開始，正在錄就停止。"""
        if self.recorder.is_recording or self._record_starting:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        """開始錄製：先把主視窗縮小，等動畫結束後才真正開始（見 _begin_recording）。"""
        if self.bridge.is_running:
            QMessageBox.information(self, "無法錄製", "腳本執行中，請先停止腳本再錄製。")
            return
        self._record_starting = True
        self._update_run_state()
        self.showMinimized()
        # 等視窗縮小（Windows 有動畫）後才開始，避免錄到縮小過程中的操作
        QTimer.singleShot(400, self._begin_recording)

    def _begin_recording(self) -> None:
        """真正開始錄製：啟動鍵盤滑鼠勾子，顯示「錄製中」小視窗。失敗時（例如勾子裝不上）還原視窗並說明原因。"""
        if not self._record_starting:
            return  # 等待期間已經被取消
        self._record_starting = False
        try:
            self.recorder.start()
        except RecorderError as e:
            self._restore_window()
            QMessageBox.warning(self, "無法錄製", str(e))
            self._update_run_state()
            return
        run_key, pause_key = self._hotkey_names()
        self._indicator = RecordingIndicator(self.recorder, run_key, pause_key, self.hotkeys.active)
        self._indicator.show()
        self.log.append_line("=== 開始錄製 ===", "system", bold=True)
        self._update_run_state()

    def stop_recording(self) -> None:
        """停止錄製：還原視窗，顯示錄製結果對話框（調整選項、插入或存成新腳本），並記住使用者選的選項。"""
        if self._record_starting:   # 還沒真正開始就取消
            self._record_starting = False
            self._restore_window()
            self._update_run_state()
            QTimer.singleShot(0, self._run_queue)
            return
        recording = self.recorder.stop()
        self._close_indicator()
        self._restore_window()
        self._update_run_state()
        self.log.append_line(f"=== 錄製結束（{recording.duration:.1f} 秒）===", "system", bold=True)

        insert = self._insert_recorded if self.current is not None else None
        dialog = RecordResultDialog(recording, self._hotkey_vks(), self._load_record_options(),
                                    insert, self._create_recorded_script, self)
        self._showing_record_result = True
        try:
            dialog.exec()
        finally:
            self._showing_record_result = False
            QTimer.singleShot(0, self._run_queue)
        self._save_record_options(dialog.options())

    def _insert_recorded(self, code: str) -> bool:
        """把錄製產生的程式碼插入目前的腳本；沒有開著腳本時回傳 False。"""
        if self.current is None:
            return False
        self.editor.insert_code(code)
        self.editor.setFocus()
        return True

    def _create_recorded_script(self, code: str) -> bool:
        """把錄製產生的程式碼存成一個新腳本（詢問名稱），成功回傳 True。"""
        if not self._confirm_discard():
            return False
        name, ok = QInputDialog.getText(self, "存成新腳本", "腳本名稱：", text=self._unique_name("錄製"))
        if not ok or not name.strip():
            return False
        try:
            info = self.library.create(name.strip(), code)
        except (ValueError, FileExistsError, OSError) as e:
            QMessageBox.warning(self, "無法建立腳本", str(e))
            return False
        self.editor.document().setModified(False)  # 已確認過，不要再問一次
        self.refresh_scripts(select=info.name)
        return True

    def _hotkey_names(self) -> tuple[str, str]:
        """
        settings.ini 裡設定的熱鍵。寫錯（例如不認識的按鍵名稱）時改用預設值並在日誌提醒，
        否則熱鍵註冊時會丟出 ValueError，程式一啟動就當掉。
        """
        names = []
        for key, default in (("hotkeys/run_stop", DEFAULT_RUN_STOP_KEY), ("hotkeys/pause", DEFAULT_PAUSE_KEY)):
            value = self.settings.value(key, default, str)
            try:
                parse_hotkey(value)
            except ValueError as e:
                if key not in self._warned_hotkeys:
                    self._warned_hotkeys.add(key)
                    self.log.append_line(f"settings.ini 的熱鍵設定 {key}={value!r} 有誤（{e}），改用預設的 {default}",
                                         "warning")
                value = default
            names.append(value)
        return names[0], names[1]

    def _hotkey_vks(self) -> frozenset[int]:
        """停止／暫停錄製的熱鍵本身不要錄進腳本。"""
        vks = set()
        for key in self._hotkey_names():
            try:
                vks.add(parse_hotkey(key)[1])
            except ValueError:
                pass
        return frozenset(vks)

    def _load_record_options(self) -> CodegenOptions:
        """讀取上次錄製時選的產生程式碼選項（延遲方式、是否錄移動、合併打字、點文字）。"""
        s = self.settings
        return CodegenOptions(
            delay_mode=s.value("record/delay_mode", "recorded", str),
            record_moves=s.value("record/moves", False, bool),
            merge_text=s.value("record/merge_text", True, bool),
            use_click_text=s.value("record/click_text", True, bool),
        )

    def _save_record_options(self, options: CodegenOptions) -> None:
        """記住這次錄製選的選項，下次沿用。"""
        self.settings.setValue("record/delay_mode", options.delay_mode)
        self.settings.setValue("record/moves", options.record_moves)
        self.settings.setValue("record/merge_text", options.merge_text)
        self.settings.setValue("record/click_text", options.use_click_text)

    def _close_indicator(self) -> None:
        """關閉「錄製中」小視窗。"""
        if self._indicator is not None:
            self._indicator.close()
            self._indicator = None

    def _restore_window(self) -> None:
        """把主視窗還原並帶到最前面。"""
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # =======================================================================
    # 排程
    # =======================================================================
    def _start_schedules(self) -> None:
        """開始定期檢查排程，並安排「Button Wizard 啟動時」的排程。"""
        self.engine.reset(dt.datetime.now())
        self.schedule_timer = QTimer(self)
        self.schedule_timer.setInterval(SCHEDULE_CHECK_MS)
        self.schedule_timer.timeout.connect(self._check_schedules)
        self.schedule_timer.start()
        if not self.act_pause_schedules.isChecked():
            for entry in self.engine.startup_entries():
                QTimer.singleShot(entry.schedule.delay * 1000,
                                  lambda e=entry: self._enqueue(e.script, f"排程：{e.schedule.describe()}"))
        self._update_schedule_label()

    def _reload_schedules(self) -> None:
        """重新讀取所有腳本的排程（腳本清單重新整理、修改排程後）。"""
        entries = []
        for info in self.library.list():
            for error in info.schedule_errors:
                key = f"{info.name}:{error}"
                if key not in self._warned_schedules:
                    self._warned_schedules.add(key)
                    self.log.append_line(f"腳本「{info.name}」的{error}，這個排程不會執行", "warning")
            entries += [Entry(info.name, i, schedule) for i, schedule in enumerate(info.schedules)]
        self.engine.set_entries(entries)
        self._update_schedule_label()

    def _check_schedules(self, now: dt.datetime | None = None) -> None:
        """計時器每 5 秒呼叫一次：把時間到了的排程放進等待佇列。"""
        now = now or dt.datetime.now()
        due, missed = self.engine.poll(now)
        if not self.act_pause_schedules.isChecked():
            for item in missed:
                self.log.append_line(
                    f"錯過了「{item.entry.script}」的排程（{item.entry.schedule.describe()}，"
                    f"原本是 {item.when:%m/%d %H:%M}），可能是電腦在睡眠，這次不補執行", "warning")
            for item in due:
                self._enqueue(item.entry.script, f"排程：{item.entry.schedule.describe()}")
        self._update_schedule_label(now)

    def _on_pause_schedules(self, paused: bool) -> None:
        """勾選／取消「暫停所有排程」：暫停時清掉佇列裡等著的排程；恢復時從現在重新計時（暫停期間的不補跑）。"""
        if paused:
            self._queue = [r for r in self._queue if r.source != "schedule"]
            self.log.append_line("已暫停所有「Button Wizard 開著時」的排程", "system")
        else:
            # 從現在重新開始算：暫停期間的時間點不補執行
            self.engine.reset(dt.datetime.now())
            self.log.append_line("已恢復排程", "system")
        self.settings.setValue("schedule/paused", paused)
        self._update_schedule_label()

    def _is_busy(self) -> bool:
        """有其他事情在進行，排好的腳本要先等一下。"""
        return (self.bridge.is_running or self.recorder.is_recording or self._record_starting
                or self._showing_record_result or self._picking or self.picker.active
                or bool(self._confirm_dialogs))

    def _enqueue(self, name: str, reason: str, source: str = "schedule") -> str:
        """把腳本排進等待佇列，回傳結果的說明（給日誌與 run --via-app 使用）。"""
        if self._is_script_running(name):
            text = f"「{name}」上一次還沒執行完，略過這次（{reason}）"
            self.log.append_line(text, "warning")
            return text
        # 同一個腳本已經在排隊（不是 AI 要求的）：不重複排，避免排程累積成一長串
        if any(r.name == name and r.run is None for r in self._queue):
            return f"「{name}」已經在等待執行了"
        self._queue.append(RunRequest(name, reason, source))
        if self._is_busy():
            text = f"「{name}」的{reason}時間到了，等目前的工作結束後執行"
            self.log.append_line(text, "system")
            return text
        self._run_queue()
        return f"已交給開著的 Button Wizard 執行「{name}」"

    def _run_queue(self) -> None:
        """沒有其他事情在進行時，執行等待佇列裡的下一個腳本。"""
        while self._queue and not self._is_busy():
            if self._begin(self._queue.pop(0)):
                return

    def _update_schedule_label(self, now: dt.datetime | None = None) -> None:
        """狀態列與系統匣提示：下一個排程是什麼時候。"""
        now = now or dt.datetime.now()
        if self.act_pause_schedules.isChecked() and self.engine.entries:
            text = "排程已暫停"
        else:
            upcoming = self.engine.upcoming(now, limit=1)
            text = ""
            if upcoming:
                item = upcoming[0]
                text = f"下一個排程：{item.entry.script}（{describe_when(item.when, now)}）"
        self.schedule_label.setText(text)
        self._update_tray_tooltip()

    def edit_schedules(self, name: str | None = None) -> None:
        """編輯腳本的排程（沒指定名稱時用目前的腳本）。"""
        name = name or (self.current.name if self.current else None)
        info = self.library.get(name) if name else None
        if info is None:
            QMessageBox.information(self, "沒有腳本", "請先在左邊選擇一個腳本。")
            return
        dialog = ScheduleDialog(info, self)
        if dialog.exec() != ScheduleDialog.DialogCode.Accepted:
            return
        schedules = dialog.schedules()
        error = self._apply_schedules(name, schedules)
        if error:
            QMessageBox.warning(self, "無法儲存排程", error)
            return
        if any(s.enabled and s.mode == "app" for s in schedules) and self.tray is not None \
                and not self.settings.value("tray/schedule_hint_shown", False, bool):
            self.settings.setValue("tray/schedule_hint_shown", True)
            self.log.append_line("提醒：「Button Wizard 開著時執行」的排程需要 Button Wizard 開著。"
                                 "關閉視窗時會縮到系統匣，排程照常執行；"
                                 "要結束請在系統匣圖示按右鍵 →「結束」。", "system")
        self.refresh_scripts()

    def _apply_schedules(self, name: str, schedules: list[Schedule]) -> str | None:
        """寫入排程、更新 Windows 工作排程器、重新整理。失敗時回傳原因（成功回傳 None）。"""
        info = self.library.get(name)
        if info is None:
            return f"找不到腳本「{name}」"
        try:
            new_info = self.library.save_schedules(name, schedules)
        except OSError as e:
            return f"無法寫入 meta.json：{e}"
        # 原本或現在有交給工作排程器的排程時，更新（或刪除）對應的工作
        if any(s.mode == "windows" for s in info.schedules + schedules):
            self._sync_windows_task(name, new_info.schedules)
        self.log.append_line(f"已更新「{name}」的排程（{len(schedules)} 個）", "system")
        self.refresh_scripts()
        return None

    def _sync_windows_task(self, name: str, schedules: list) -> bool:
        """依排程更新 Windows 工作排程器裡的工作。失敗時告訴使用者並回傳 False。"""
        try:
            registered = windows_tasks.register(name, schedules, self.library.root)
        except windows_tasks.TaskError as e:
            self.log.append_line(str(e), "error")
            QMessageBox.warning(self, "Windows 工作排程器", str(e))
            return False
        if registered:
            self.log.append_line(f"已更新 Windows 工作排程器的工作「{windows_tasks.task_name(name)}」", "system")
        return True

    def show_schedule_overview(self) -> None:
        """開啟「所有排程」總覽對話框。"""
        self.bring_to_front()
        dialog = ScheduleOverviewDialog(self.library, self.act_pause_schedules.isChecked(), self)
        dialog.edit_requested.connect(self.edit_schedules)
        dialog.exec()

    # =======================================================================
    # 系統匣與自動啟動
    # =======================================================================
    def _build_tray(self) -> None:
        """建立系統匣圖示與它的右鍵選單（停止、暫停排程、排程總覽、AI 連線、結束）。"""
        self.act_quit_app = self._action("結束 Button Wizard", self.quit_app)
        self.tray = TrayIcon(self.bring_to_front, [
            self.act_stop, self.act_pause_schedules, self.act_schedule_overview, None, self.act_ai_disconnect,
            self.act_ai_resume, None,
            self.act_quit_app,
        ], self)
        self.tray.show()

    def _update_tray_tooltip(self) -> None:
        """滑鼠停在系統匣圖示上時顯示的文字：正在執行什麼、下一個排程。"""
        if self.tray is None:
            return
        lines = ["Button Wizard"]
        if self.bridge.is_running and self.bridge.script_path is not None:
            lines.append(f"執行中：{self.bridge.script_path.parent.name}")
        if self.schedule_label.text():
            lines.append(self.schedule_label.text())
        self.tray.setToolTip("\n".join(lines))

    def _should_hide_to_tray(self) -> bool:
        """關閉視窗時要不要改成縮到系統匣：有系統匣、有勾選、而且有「Button Wizard 開著時」的排程。"""
        return self.tray is not None and self.act_close_to_tray.isChecked() and bool(self.engine.entries)

    def hide_to_tray(self) -> None:
        """隱藏主視窗、留在系統匣。第一次這樣做時跳通知說明程式還在執行、要怎麼真正結束。"""
        self.hide()
        if self.tray is not None and not self.settings.value("tray/hide_hint_shown", False, bool):
            self.settings.setValue("tray/hide_hint_shown", True)
            self.tray.notify("Button Wizard 還在執行",
                             "排程會照常執行。按一下這個圖示叫出視窗；"
                             "要結束程式，請在圖示上按右鍵 →「結束 Button Wizard」。")

    def bring_to_front(self) -> None:
        """叫出主視窗（從系統匣、或第二次開啟 Button Wizard 時）。"""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        """真的結束程式（不縮到系統匣）。"""
        if self.isHidden():
            self.bring_to_front()   # 結束前可能要詢問「要儲存嗎」，視窗要看得到
        self._quitting = True
        self.close()

    def _refresh_autostart_check(self) -> None:
        """依登錄檔的實際狀態更新「登入 Windows 時自動啟動」的勾選。"""
        try:
            enabled = autostart.is_enabled(self.library.root)
        except OSError:
            enabled = False
        self.act_autostart.setChecked(enabled)

    def set_autostart(self, enabled: bool) -> None:
        """設定或取消登入 Windows 時自動啟動。"""
        try:
            if enabled:
                autostart.enable(self.library.root)
                self.log.append_line("已設定登入 Windows 時自動啟動 Button Wizard（縮在系統匣）", "system")
            else:
                autostart.disable()
                self.log.append_line("已取消登入 Windows 時自動啟動", "system")
        except OSError as e:
            QMessageBox.warning(self, "無法設定", f"無法修改自動啟動的設定：\n{e}")
        self._refresh_autostart_check()

    def handle_instance_message(self, request: dict[str, Any]) -> dict[str, Any]:
        """其他程式送來的請求（見 instance_server.py）。"""
        command = request.get("cmd")
        if command in ("ai_tools", "ai_call", "ai_cancel"):
            return self.ai.handle(request)
        if command == "ping":
            return {"ok": True}
        if command == "show":
            self.bring_to_front()
            return {"ok": True}
        if command == "run":
            name = str(request.get("script", ""))
            if self.library.get(name) is None:
                return {"ok": False, "message": f"找不到腳本「{name}」"}
            source = str(request.get("source") or "其他程式")
            return {"ok": True, "message": self._enqueue(name, source, "external")}
        return {"ok": False, "message": f"不認識的請求：{command!r}"}

    # =======================================================================
    # 其他
    # =======================================================================
    # =======================================================================
    # AI 接口
    # =======================================================================
    def show_ai_settings(self) -> None:
        AiSettingsDialog(self.ai, self).exec()

    def _update_ai_status(self) -> None:
        """狀態列的 AI 連線狀態（沒有 AI 工具連著時不顯示）。"""
        sessions = self.ai.sessions
        paused = self.ai.paused
        self.act_ai_disconnect.setEnabled(bool(sessions) and not paused)
        self.act_ai_disconnect.setVisible(not paused)
        self.act_ai_resume.setVisible(paused)
        if paused:
            self.ai_button.setText("AI 已暫停")
            self.ai_button.setToolTip("你中斷並暫停了 AI 連線；AI 工具現在不能使用 Button Wizard")
            menu = QMenu(self.ai_button)
            menu.addAction(self.act_ai_resume)
            menu.addAction(self.act_ai_settings)
            self.ai_button.setMenu(menu)
            self.ai_button.setVisible(True)
            return
        if not sessions:
            self.ai_button.setVisible(False)
            return
        if not self.ai.enabled:
            text = "AI 接口未開啟"
            tip = "有 AI 工具想連線，但 AI 接口沒有開啟（工具 → AI 接口設定…）"
        else:
            text = "AI 已連線" if len(sessions) == 1 else f"AI 連線：{len(sessions)}"
            tip = "連著的 AI 工具：" + "、".join(s.client for s in sessions)
        self.ai_button.setText(text)
        self.ai_button.setToolTip(tip)
        menu = QMenu(self.ai_button)
        menu.addAction(self.act_ai_settings)
        menu.addAction(self.act_ai_disconnect)
        self.ai_button.setMenu(menu)
        self.ai_button.setVisible(True)

    def ai_editor_state(self, name: str) -> str | None:
        """腳本在編輯器裡的狀態（給 AI 工具判斷能不能寫入）。"""
        if self.current is None or self.current.name != name:
            return None
        return "dirty" if self._is_dirty() else "open"

    def ai_script_written(self, name: str, file: str, created: bool, meta_changed: bool) -> None:
        """AI 寫入檔案之後：更新腳本清單（🤖 標記）；開著的腳本沒有未存的修改時，重新載入編輯器。"""
        if created or meta_changed or file.lower().endswith(".py"):
            self.refresh_scripts()
        if self.current is None or self.current.name != name:
            return
        info = self.library.get(name)
        if info is not None:
            self.current = info               # 標題、說明可能改了
        if file != MAIN_FILE or self._is_dirty():
            return
        # 重新載入，盡量保留游標與捲動位置
        cursor_pos = self.editor.textCursor().position()
        scroll = self.editor.verticalScrollBar().value()
        self.editor.setPlainText(_read_script(self.current.main_file))
        self.editor.document().setModified(False)
        cursor = self.editor.textCursor()
        cursor.setPosition(min(cursor_pos, len(self.editor.toPlainText())))
        self.editor.setTextCursor(cursor)
        self.editor.verticalScrollBar().setValue(scroll)
        self.statusBar().showMessage(f"AI 修改了「{name}」", 5000)
        self._update_title()

    def show_about(self) -> None:
        """「關於」對話框：版本與腳本資料夾位置。"""
        QMessageBox.about(
            self, "關於 Button Wizard",
            f"<b>Button Wizard</b> {__version__}<br><br>"
            "通用型 Windows 按鍵精靈，腳本使用 Python 撰寫。<br><br>"
            f"腳本資料夾：{self.library.root}",
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """
        關閉主視窗：有排程時（而且有勾選）改成縮到系統匣；真的要關時依序處理
        未儲存的修改、執行中的腳本、錄製、AI 還在等的呼叫，最後儲存設定並結束程式。
        """
        quitting, self._quitting = self._quitting, False
        if not quitting and self._should_hide_to_tray():
            event.ignore()
            self.hide_to_tray()
            return
        # 先處理未儲存的修改，再停止腳本：使用者在儲存詢問按「取消」時，腳本不應該已經被停掉
        if not self._confirm_discard():
            event.ignore()
            return
        if self.bridge.is_running:
            answer = QMessageBox.question(
                self, "腳本執行中", "腳本還在執行，要停止腳本並關閉程式嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.bridge.stop_and_wait()
            finally:
                QApplication.restoreOverrideCursor()
        if self.recorder.is_recording:
            self.recorder.stop()   # 關閉程式時直接捨棄錄到一半的內容
        # AI 還在等的呼叫（確認對話框、排隊中的執行）：現在就交回「取消」，不要等視窗刪除之後才結束
        self.ai.cancel_pending()
        if self.spy is not None:
            self.spy.close()       # 停止偵測、取消 F8 熱鍵、收起紅框
        self._close_indicator()
        self.hotkeys.stop()
        self.schedule_timer.stop()
        self._save_settings()
        if self.tray is not None:
            self.tray.hide()
        event.accept()
        if self.quit_app_on_close:
            # 有系統匣時程式不會因為最後一個視窗關閉而結束（見 app.run），要自己結束
            QApplication.instance().quit()


__all__ = ["MainWindow", "MAIN_FILE"]
