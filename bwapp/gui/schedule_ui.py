"""
排程介面：
- ScheduleDialog：編輯一個腳本的排程（可以有好幾條，例如「週一到週五 08:30」加上「每 30 分鐘」）
- ScheduleOverviewDialog：排程總覽，列出所有腳本的排程與下一次執行的時間
"""

from __future__ import annotations

import datetime as dt
import os

from PySide6.QtCore import QDate, Qt, QTime, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ..library import ScriptInfo, ScriptLibrary
from ..scheduler import Schedule, ScheduleError, describe_when, windows_tasks
from ..scheduler.rules import MAX_DELAY, MAX_INTERVAL, WEEKDAY_NAMES, format_time, parse_date, parse_time

# 排程種類：(kind, 選單上的文字)
KIND_CHOICES = [
    ("daily", "每天／每週的固定時間"),
    ("interval", "每隔一段時間"),
    ("once", "只執行一次"),
    ("startup", "啟動時"),
]

MODE_TEXT = {"app": "Button Wizard 開著時", "windows": "Windows 工作排程器"}


def _now() -> dt.datetime:
    """現在時間（去掉秒）：排程只精確到分鐘，顯示的「下一次執行」才不會每秒跳動。"""
    return dt.datetime.now().replace(second=0, microsecond=0)


def next_run_text(schedule: Schedule, now: dt.datetime | None = None) -> str:
    """「下一次執行」欄位的文字。"""
    now = now or _now()
    if not schedule.enabled:
        return "已停用"
    if schedule.kind == "startup":
        return schedule.describe()
    when = schedule.next_run(now)
    return describe_when(when, now) if when is not None else "已經過了，不會再執行"


def item_text(schedule: Schedule) -> str:
    """清單上的文字。大部分排程是「開著時執行」，只有交給工作排程器的才特別標示，清單才不會太擠。"""
    return schedule.describe() + ("　（工作排程器）" if schedule.mode == "windows" else "")


def default_schedule() -> Schedule:
    """新增排程時的預設值：每天，下一個整點。"""
    hour = (dt.datetime.now().hour + 1) % 24
    return Schedule(kind="daily", time=f"{hour:02d}:00")


class ScheduleDialog(QDialog):
    """編輯一個腳本的排程。按「確定」後用 schedules() 取得結果，由呼叫端存檔。"""

    def __init__(self, info: ScriptInfo, parent: QWidget | None = None):
        """
        info：要編輯排程的腳本。對話框編輯的是排程的複本，按「確定」前不會影響原本的設定。

        版面：左邊是排程清單（勾選 = 啟用），右邊是選取的那個排程的表單；
        表單只顯示和排程種類有關的欄位（見 _update_visible_rows）。
        """
        super().__init__(parent)
        self.setWindowTitle(f"排程：{info.name}")
        self.resize(820, 520)
        self.info = info
        self._schedules: list[Schedule] = [Schedule.from_dict(s.to_dict()) for s in info.schedules]
        self._loading = False        # 正在把排程內容放進表單（這時表單的變化不算使用者修改）

        layout = QVBoxLayout(self)
        intro = QLabel(
            f"腳本「{info.name}」在什麼時候自動執行。一個腳本可以有好幾個排程，勾選的才會執行。"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if info.schedule_errors:
            warning = QLabel("meta.json 裡有格式錯誤的排程，按「確定」後會被移除：\n"
                             + "\n".join(info.schedule_errors))
            warning.setStyleSheet("color: #B26A00")
            warning.setWordWrap(True)
            layout.addWidget(warning)

        body = QHBoxLayout()
        layout.addLayout(body, 1)

        # 左：排程清單
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(300)
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.itemChanged.connect(self._on_item_checked)
        left.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("新增排程")
        self.add_button.clicked.connect(self.add_schedule)
        self.remove_button = QPushButton("刪除")
        self.remove_button.clicked.connect(self.remove_schedule)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        left.addLayout(buttons)
        body.addLayout(left)

        # 右：排程內容
        self.editor = QGroupBox("排程內容")
        form = QFormLayout(self.editor)
        self.form = form
        self.kind_box = QComboBox()
        for kind, text in KIND_CHOICES:
            self.kind_box.addItem(text, kind)
        form.addRow("什麼時候：", self.kind_box)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        form.addRow("日期：", self.date_edit)

        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat("HH:mm")
        form.addRow("時間：", self.time_edit)

        self.every_box = QSpinBox()
        self.every_box.setRange(1, MAX_INTERVAL)
        self.every_box.setSuffix(" 分鐘")
        form.addRow("每隔：", self.every_box)

        window_row = QWidget()
        window_layout = QHBoxLayout(window_row)
        window_layout.setContentsMargins(0, 0, 0, 0)
        self.window_box = QCheckBox("只在")
        self.start_edit = QTimeEdit()
        self.start_edit.setDisplayFormat("HH:mm")
        self.end_edit = QTimeEdit()
        self.end_edit.setDisplayFormat("HH:mm")
        self.end_edit.setToolTip("00:00 代表到當天結束（24:00）")
        window_layout.addWidget(self.window_box)
        window_layout.addWidget(self.start_edit)
        window_layout.addWidget(QLabel("到"))
        window_layout.addWidget(self.end_edit)
        window_layout.addWidget(QLabel("之間"))
        window_layout.addStretch(1)
        form.addRow("時段：", window_row)

        days_row = QWidget()
        days_layout = QHBoxLayout(days_row)
        days_layout.setContentsMargins(0, 0, 0, 0)
        self.day_boxes = []
        for name in WEEKDAY_NAMES:
            box = QCheckBox(name)
            self.day_boxes.append(box)
            days_layout.addWidget(box)
        days_layout.addWidget(QLabel("（都不勾 = 每天）"))
        days_layout.addStretch(1)
        form.addRow("星期：", days_row)

        self.delay_box = QSpinBox()
        self.delay_box.setRange(0, MAX_DELAY)
        self.delay_box.setSuffix(" 秒")
        self.delay_box.setToolTip("剛開機時桌面和其他程式可能還沒準備好，建議等 30 秒以上")
        form.addRow("啟動後等：", self.delay_box)

        mode_row = QWidget()
        mode_layout = QVBoxLayout(mode_row)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        self.app_radio = QRadioButton("Button Wizard 開著時執行（可以縮在系統匣）")
        self.windows_radio = QRadioButton("交給 Windows 工作排程器（Button Wizard 沒開著也會執行）")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.app_radio)
        self.mode_group.addButton(self.windows_radio)
        mode_layout.addWidget(self.app_radio)
        mode_layout.addWidget(self.windows_radio)
        form.addRow("執行方式：", mode_row)

        self.mode_hint = QLabel()
        self.mode_hint.setWordWrap(True)
        self.mode_hint.setStyleSheet("color: #606060")
        form.addRow("", self.mode_hint)

        self.next_label = QLabel()
        form.addRow("下一次執行：", self.next_label)
        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #C62828")
        self.error_label.setWordWrap(True)
        form.addRow("", self.error_label)
        body.addWidget(self.editor, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        # 表單有任何變化，就更新目前選取的排程
        self.kind_box.currentIndexChanged.connect(self._on_form_changed)
        for edit in (self.date_edit, self.time_edit, self.start_edit, self.end_edit):
            (edit.dateChanged if isinstance(edit, QDateEdit) else edit.timeChanged).connect(self._on_form_changed)
        for box in (self.every_box, self.delay_box):
            box.valueChanged.connect(self._on_form_changed)
        for box in (self.window_box, *self.day_boxes):
            box.toggled.connect(self._on_form_changed)
        self.mode_group.buttonToggled.connect(lambda *_: self._on_form_changed())

        for schedule in self._schedules:
            self._add_item(schedule)
        if self._schedules:
            self.list.setCurrentRow(0)
        self._update_editor_state()

    # -----------------------------------------------------------------------
    # 清單
    # -----------------------------------------------------------------------
    def schedules(self) -> list[Schedule]:
        """編輯後的排程（複本），由呼叫端存檔並同步工作排程器。"""
        return list(self._schedules)

    def _add_item(self, schedule: Schedule) -> None:
        """在清單加入一個排程項目（加入時暫停訊號，避免觸發「勾選改變」）。"""
        item = QListWidgetItem(item_text(schedule))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if schedule.enabled else Qt.CheckState.Unchecked)
        self.list.blockSignals(True)
        self.list.addItem(item)
        self.list.blockSignals(False)

    def add_schedule(self) -> None:
        """「新增排程」：加入一個預設的排程（每天、下一個整點）並選取它。"""
        schedule = default_schedule()
        self._schedules.append(schedule)
        self._add_item(schedule)
        self.list.setCurrentRow(len(self._schedules) - 1)
        self._update_editor_state()

    def remove_schedule(self) -> None:
        """「刪除」：刪除選取的排程。"""
        row = self.list.currentRow()
        if row < 0:
            return
        del self._schedules[row]
        self.list.takeItem(row)
        self._update_editor_state()

    def _on_item_checked(self, item: QListWidgetItem) -> None:
        """清單項目的勾選改變：啟用／停用這個排程。"""
        row = self.list.row(item)
        if 0 <= row < len(self._schedules):
            self._schedules[row].enabled = item.checkState() == Qt.CheckState.Checked
            if row == self.list.currentRow():
                self._refresh_status()

    def _on_row_changed(self, row: int) -> None:
        """選了另一個排程：把它的內容放進表單。"""
        if 0 <= row < len(self._schedules):
            self._load_form(self._schedules[row])
        self._update_editor_state()

    def _update_editor_state(self) -> None:
        """沒有選取排程時停用表單與「刪除」，並顯示提示。"""
        has = self.list.currentRow() >= 0
        self.editor.setEnabled(has)
        self.remove_button.setEnabled(has)
        if not has:
            self.next_label.setText("")
            self.error_label.setText("" if self._schedules else "按「新增排程」加入第一個排程。")
        self._update_ok()

    # -----------------------------------------------------------------------
    # 表單 ↔ 排程
    # -----------------------------------------------------------------------
    def _load_form(self, schedule: Schedule) -> None:
        """
        把排程的內容放進表單。放的期間設 _loading，表單的變化就不會被當成使用者修改。

        用不到的欄位也填上合理的預設值，使用者切換排程種類時才不會看到奇怪的值。
        """
        self._loading = True
        try:
            self.kind_box.setCurrentIndex(self.kind_box.findData(schedule.kind))
            try:
                day = parse_date(schedule.date)
            except ScheduleError:
                day = dt.date.today()
            self.date_edit.setDate(QDate(day.year, day.month, day.day))
            at = parse_time(schedule.time)
            if schedule.kind == "interval":
                self.start_edit.setTime(QTime(at.hour, at.minute))
                end = parse_time(schedule.until, allow_end_of_day=True) if schedule.until else None
                self.end_edit.setTime(QTime(0, 0) if end is None else QTime(end.hour, end.minute))
                self.window_box.setChecked(bool(schedule.until) or schedule.time != "00:00")
                self.time_edit.setTime(QTime(8, 0))
            else:
                self.time_edit.setTime(QTime(at.hour, at.minute))
                self.start_edit.setTime(QTime(9, 0))
                self.end_edit.setTime(QTime(18, 0))
                self.window_box.setChecked(False)
            self.every_box.setValue(schedule.every)
            for index, box in enumerate(self.day_boxes):
                box.setChecked(index in schedule.weekdays)
            self.delay_box.setValue(schedule.delay)
            (self.windows_radio if schedule.mode == "windows" else self.app_radio).setChecked(True)
        finally:
            self._loading = False
        self._update_visible_rows()
        self._refresh_status()

    def _form_schedule(self, enabled: bool) -> Schedule:
        """依目前的表單內容建立排程（不檢查是否合理）。"""
        kind = self.kind_box.currentData()
        qtime = self.time_edit.time()
        schedule = Schedule(
            kind=kind,
            time=format_time(dt.time(qtime.hour(), qtime.minute())),
            mode="windows" if self.windows_radio.isChecked() else "app",
            enabled=enabled,
        )
        if kind == "once":
            qdate = self.date_edit.date()
            schedule.date = dt.date(qdate.year(), qdate.month(), qdate.day()).isoformat()
        if kind in ("daily", "interval"):
            days = tuple(i for i, box in enumerate(self.day_boxes) if box.isChecked())
            # 七天都勾等於「每天」，存成空的，meta.json 比較簡潔
            schedule.weekdays = () if len(days) == 7 else days
        if kind == "interval":
            schedule.every = self.every_box.value()
            if self.window_box.isChecked():
                start, end = self.start_edit.time(), self.end_edit.time()
                schedule.time = f"{start.hour():02d}:{start.minute():02d}"
                # 結束時間 00:00 代表到當天結束，存成空字串
                schedule.until = "" if (end.hour(), end.minute()) == (0, 0) else f"{end.hour():02d}:{end.minute():02d}"
            else:
                schedule.time, schedule.until = "00:00", ""
        if kind == "startup":
            schedule.delay = self.delay_box.value()
        return schedule

    def _on_form_changed(self) -> None:
        """使用者改了表單：用表單內容重建選取的排程（保留啟用狀態與不認識的額外欄位），再更新顯示。"""
        if self._loading:
            return
        row = self.list.currentRow()
        if row < 0:
            return
        old = self._schedules[row]
        schedule = self._form_schedule(old.enabled)
        schedule.extra = old.extra
        self._schedules[row] = schedule
        self._update_visible_rows()
        self._refresh_status()

    def _update_visible_rows(self) -> None:
        """依排程種類只顯示需要的欄位，並更新「執行方式」選項的文字與下方的說明。"""
        kind = self.kind_box.currentData()
        rows = {
            self.date_edit: kind == "once",
            self.time_edit: kind in ("daily", "once"),
            self.every_box: kind == "interval",
            self.window_box.parentWidget(): kind == "interval",
            self.day_boxes[0].parentWidget(): kind in ("daily", "interval"),
            self.delay_box: kind == "startup",
        }
        for widget, visible in rows.items():
            self.form.setRowVisible(widget, visible)
        self.start_edit.setEnabled(self.window_box.isChecked())
        self.end_edit.setEnabled(self.window_box.isChecked())
        windows = self.windows_radio.isChecked()
        if kind == "startup":
            self.app_radio.setText("Button Wizard 啟動時執行")
            self.windows_radio.setText("登入 Windows 時執行（交給 Windows 工作排程器）")
        else:
            self.app_radio.setText("Button Wizard 開著時執行（可以縮在系統匣）")
            self.windows_radio.setText("交給 Windows 工作排程器（Button Wizard 沒開著也會執行）")
        if windows:
            hint = ("按「確定」時會註冊到 Windows 工作排程器。要在你登入 Windows 時才會執行（腳本要看得到畫面）；"
                    "Button Wizard 開著的話會交給它執行，日誌看得到。執行紀錄在程式資料夾的 logs 裡。")
        elif kind == "startup":
            hint = "每次開啟 Button Wizard 時執行。搭配「排程 → 登入 Windows 時自動啟動」，就是每次開機時執行。"
        else:
            hint = "Button Wizard 要開著（縮在系統匣也可以）才會執行。電腦睡眠時錯過的時間不會補執行。"
        self.mode_hint.setText(hint)

    def _refresh_status(self) -> None:
        """檢查選取的排程：有錯就顯示錯誤，沒錯就顯示下一次執行的時間，並更新清單上的文字。"""
        row = self.list.currentRow()
        if row < 0:
            return
        schedule = self._schedules[row]
        item = self.list.item(row)
        self.list.blockSignals(True)
        try:
            schedule.validate()
        except ScheduleError as e:
            self.error_label.setText(str(e))
            self.next_label.setText("")
            item.setText(f"（有錯誤）{dict(KIND_CHOICES).get(schedule.kind, schedule.kind)}")
        else:
            self.error_label.setText("")
            self.next_label.setText(next_run_text(schedule))
            item.setText(item_text(schedule))
        self.list.blockSignals(False)
        self._update_ok()

    def _first_error(self) -> str | None:
        """所有排程中第一個錯誤的說明；都沒問題時回傳 None。"""
        for number, schedule in enumerate(self._schedules, start=1):
            try:
                schedule.validate()
            except ScheduleError as e:
                return f"第 {number} 個排程：{e}"
        return None

    def _update_ok(self) -> None:
        """有任何排程有錯時不能按「確定」。"""
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self._first_error() is None)


class ScheduleOverviewDialog(QDialog):
    """排程總覽：所有腳本的排程。按兩下某一列（或按「編輯排程」）可以修改那個腳本的排程。"""

    edit_requested = Signal(str)   # 腳本名稱

    COLUMNS = ("腳本", "排程", "執行方式", "下一次執行", "狀態")

    def __init__(self, library: ScriptLibrary, paused: bool, parent: QWidget | None = None):
        """library：腳本庫；paused：排程是不是暫停中（狀態欄會顯示「排程已暫停」）。"""
        super().__init__(parent)
        self.setWindowTitle("排程總覽")
        self.resize(900, 420)
        self.library = library
        self.paused = paused

        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda row, _col: self._edit_row(row))
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.edit_button = QPushButton("編輯排程…")
        self.edit_button.clicked.connect(lambda: self._edit_row(self.table.currentRow()))
        self.logs_button = QPushButton("開啟執行紀錄資料夾")
        self.logs_button.setToolTip("Windows 工作排程器執行腳本時（Button Wizard 沒開著），輸出會寫到這裡")
        self.logs_button.clicked.connect(self._open_logs)
        close = QPushButton("關閉")
        close.clicked.connect(self.accept)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.logs_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.refresh()

    def _logs_folder(self):
        """工作排程器執行腳本時的紀錄資料夾（用一個假的腳本名稱取得 logs 資料夾的位置）。"""
        return windows_tasks.log_path(self.library.root, "x").parent

    def _open_logs(self) -> None:
        """用檔案總管開啟執行紀錄資料夾（還沒有時先建立）。"""
        folder = self._logs_folder()
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def refresh(self, check_tasks: bool = True) -> None:
        """重新讀取所有排程。check_tasks：檢查交給工作排程器的排程是否真的有註冊（每個腳本約 0.1 秒）。"""
        now = _now()
        rows = []
        for info in self.library.list():
            schedules = info.schedules
            registered = None
            if check_tasks and any(s.mode == "windows" and s.enabled for s in schedules):
                try:
                    registered = windows_tasks.exists(info.name)
                except windows_tasks.TaskError:
                    registered = None
            for schedule in schedules:
                state = "已停用" if not schedule.enabled else ("排程已暫停" if self.paused and schedule.mode == "app"
                                                          else "啟用")
                if schedule.enabled and schedule.mode == "windows" and registered is False:
                    state = "工作排程器裡找不到，請重新儲存排程"
                rows.append((info.name, schedule.describe(), MODE_TEXT[schedule.mode],
                             next_run_text(schedule, now) if schedule.enabled else "", state))
            for error in info.schedule_errors:
                rows.append((info.name, error, "", "", "格式錯誤，已略過"))
        self.table.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(value))
        count = len(rows)
        if not count:
            self.summary.setText("還沒有任何排程。在左邊的腳本清單按右鍵 →「排程…」就可以設定。")
        else:
            text = f"共 {count} 個排程。"
            if self.paused:
                text += "「Button Wizard 開著時」的排程目前暫停中（排程 → 暫停所有排程）。"
            self.summary.setText(text)
        self.edit_button.setEnabled(count > 0)

    def _edit_row(self, row: int) -> None:
        """編輯某一列那個腳本的排程（由主視窗開啟排程對話框），改完後重新整理總覽。"""
        if row < 0 or self.table.item(row, 0) is None:
            return
        self.edit_requested.emit(self.table.item(row, 0).text())
        self.refresh()
