"""
腳本包的介面：「檔案 → 匯出腳本包…／匯入腳本包…」（打包與檢查的邏輯在 bwapp/package.py）。

- ExportDialog：勾選要打包的腳本（預設勾目前的腳本）、要不要包含排程，選存檔位置。
- ImportDialog：列出腳本包裡的腳本，每個可以選「匯入／略過」與匯入後的名稱；同名時選「改名匯入」或「取代」。
  選到的腳本在下方預覽 main.py 與檔案清單。提醒使用者：腳本就是程式，執行前先看過；匯入的排程會先停用。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import package
from ..fsutil import validate_name
from ..library import ScriptLibrary
from .editor import CodeEditor

# 同名時的處理方式（ImportDialog 的下拉選單）
RENAME, REPLACE, SKIP = "rename", "replace", "skip"


class ExportDialog(QDialog):
    """選擇要匯出的腳本。按「匯出…」後由呼叫的人問存檔位置（selected、include_schedules）。"""

    def __init__(self, library: ScriptLibrary, current: str | None, parent: QWidget | None = None):
        """library：腳本庫；current：目前開著的腳本（預設勾選它）。"""
        super().__init__(parent)
        self.setWindowTitle("匯出腳本包")
        self.resize(460, 480)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("勾選要打包的腳本（程式碼、圖片、資料檔、說明都會一起打包）："))
        self.list = QListWidget()
        for info in library.list():
            item = QListWidgetItem(info.title if info.title == info.name else f"{info.name}（{info.title}）")
            item.setData(Qt.ItemDataRole.UserRole, info.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if info.name == current else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(self._update)
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.all_box = QCheckBox("全選")
        self.all_box.toggled.connect(self._toggle_all)
        row.addWidget(self.all_box)
        row.addStretch(1)
        layout.addLayout(row)
        self.schedules_box = QCheckBox("包含排程設定（對方匯入時排程會先停用）")
        self.schedules_box.setChecked(True)
        layout.addWidget(self.schedules_box)
        note = QLabel("分享給別人之前，請確認腳本資料夾裡沒有帳號、密碼、個人資料或不想給別人看的截圖。")
        note.setWordWrap(True)
        note.setStyleSheet("color: #a05a00;")
        layout.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.export_button = self.buttons.addButton("匯出…", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._update()

    @property
    def selected(self) -> list[str]:
        """勾選的腳本名稱（依清單順序）。"""
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    @property
    def include_schedules(self) -> bool:
        """要不要把排程設定一起打包。"""
        return self.schedules_box.isChecked()

    def default_file_name(self) -> str:
        """存檔對話框預設的檔名：只選一個腳本就用它的名稱，多個就叫「腳本包」。"""
        names = self.selected
        return (names[0] if len(names) == 1 else "腳本包") + package.PACKAGE_SUFFIX

    def _toggle_all(self, checked: bool) -> None:
        """「全選」勾選框：全部勾選或全部取消。"""
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(state)

    def _update(self, *_args) -> None:
        """勾選改變時：沒有勾選任何腳本就不能按匯出，按鈕上顯示要匯出幾個。"""
        count = len(self.selected)
        self.export_button.setEnabled(count > 0)
        self.export_button.setText(f"匯出 {count} 個腳本…" if count else "匯出…")


class ImportDialog(QDialog):
    """匯入前的確認：要匯入哪些、匯入後叫什麼、同名怎麼辦。按「匯入」後用 items() 取得 package.ImportItem 清單。"""

    COL_IMPORT, COL_NAME, COL_TARGET, COL_ACTION, COL_INFO = range(5)

    def __init__(self, library: ScriptLibrary, pkg: package.Package, busy: set[str] | None = None,
                 parent: QWidget | None = None):
        """busy：不能取代的腳本（正在執行，或在編輯器有沒存的修改）。"""
        super().__init__(parent)
        self.library = library
        self.package = pkg
        self.busy = busy or set()
        self.setWindowTitle(f"匯入腳本包：{pkg.path.name}")
        self.resize(900, 640)
        layout = QVBoxLayout(self)

        origin = []
        if pkg.app_version:
            origin.append(f"Button Wizard {pkg.app_version}")
        if pkg.created:
            origin.append(f"建立於 {pkg.created.replace('T', ' ')}")
        head = f"「{pkg.path.name}」裡有 {len(pkg.scripts)} 個腳本"
        head += (f"（{'，'.join(origin)}）" if origin else "") + "。"
        layout.addWidget(QLabel(head))
        warn = QLabel(
            "<b>腳本就是程式，可以做任何事</b>（刪檔案、上網、操作滑鼠鍵盤）。不認識的人給的腳本，請先在下方看過程式碼；"
            "看不懂就不要匯入。匯入的排程會<b>先停用</b>，確定沒問題再自己打開。"
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #a05a00;")
        layout.addWidget(warn)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableWidget(len(pkg.scripts), 5)
        self.table.setHorizontalHeaderLabels(["匯入", "腳本包裡的名稱", "匯入後的名稱", "同名時", "內容"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_INFO, QHeaderView.ResizeMode.Stretch)
        self._targets: list[QLineEdit] = []
        self._actions: list[QComboBox] = []
        self._checks: list[QCheckBox] = []
        taken: set[str] = set()
        for row, script in enumerate(pkg.scripts):
            check = QCheckBox()
            check.setChecked(True)
            check.toggled.connect(self._validate)
            self.table.setCellWidget(row, self.COL_IMPORT, _centered(check))
            name_item = QTableWidgetItem(script.name if script.title == script.name
                                         else f"{script.name}（{script.title}）")
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, self.COL_NAME, name_item)
            # 預設的匯入名稱：同名時自動加上 (2)、(3)；taken 避免同一個包裡的兩個腳本拿到同一個名稱
            target = QLineEdit(package.free_name(library, script.name, taken))
            taken.add(target.text())
            target.textChanged.connect(self._validate)
            self.table.setCellWidget(row, self.COL_TARGET, target)
            action = QComboBox()
            action.addItem("改名匯入", RENAME)
            action.addItem("取代現有的（舊的移到資源回收筒）", REPLACE)
            # r=row：把列號凍結在 lambda 裡，每一列的下拉選單才會對應到自己那一列
            action.currentIndexChanged.connect(lambda _i, r=row: self._on_action(r))
            self.table.setCellWidget(row, self.COL_ACTION, action)
            schedules = f"，{script.schedules} 個排程（會先停用）" if script.schedules else ""
            info_item = QTableWidgetItem(f"{len(script.files)} 個檔案，{package.describe_size(script.size)}{schedules}"
                                         + (f"。{script.description}" if script.description else ""))
            info_item.setFlags(info_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, self.COL_INFO, info_item)
            self._checks.append(check)
            self._targets.append(target)
            self._actions.append(action)
        self.table.resizeColumnsToContents()
        header.setSectionResizeMode(self.COL_INFO, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(lambda row, *_: self._show_preview(row))
        splitter.addWidget(self.table)

        preview = QWidget()
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_label = QLabel()
        preview_layout.addWidget(self.preview_label)
        preview_split = QSplitter(Qt.Orientation.Horizontal)
        self.code = CodeEditor()
        self.code.setReadOnly(True)
        preview_split.addWidget(self.code)
        self.files = QListWidget()
        preview_split.addWidget(self.files)
        preview_split.setSizes([620, 240])
        preview_layout.addWidget(preview_split)
        splitter.addWidget(preview)
        splitter.setSizes([220, 380])
        layout.addWidget(splitter, 1)

        self.problem_label = QLabel()
        self.problem_label.setStyleSheet("color: #c00000;")
        layout.addWidget(self.problem_label)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.import_button = self.buttons.addButton("匯入", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        if pkg.scripts:
            self.table.selectRow(0)
            self._show_preview(0)
        for row in range(len(pkg.scripts)):
            self._on_action(row)
        self._validate()

    # -----------------------------------------------------------------------
    def items(self) -> list[package.ImportItem]:
        """使用者的選擇換成匯入清單：只包含勾選的；選了「取代」而且真的有同名腳本時才算取代。"""
        result = []
        for row, script in enumerate(self.package.scripts):
            if not self._checks[row].isChecked():
                continue
            target = self._targets[row].text().strip()
            replace = self._actions[row].currentData() == REPLACE and (self.library.root / target).exists()
            result.append(package.ImportItem(script.name, target, replace=replace))
        return result

    def _conflict(self, row: int) -> bool:
        """這一列的「匯入後的名稱」是不是已經有同名的腳本。"""
        return (self.library.root / self._targets[row].text().strip()).exists()

    def _on_action(self, row: int) -> None:
        """選「取代」時名稱改回腳本包裡的名稱；選「改名」時換一個沒用過的名稱。"""
        script = self.package.scripts[row]
        target = self._targets[row]
        if self._actions[row].currentData() == REPLACE:
            target.setText(script.name)
        elif self._conflict(row):
            others = {t.text().strip() for i, t in enumerate(self._targets) if i != row}
            target.setText(package.free_name(self.library, script.name, others))
        self._validate()

    def _validate(self, *_args) -> None:
        """
        檢查目前的選擇能不能匯入：名稱是否合法、有沒有重複、同名時有沒有選擇處理方式、要取代的腳本是否正忙。

        有問題就把說明顯示在紅字區、停用「匯入」按鈕；沒問題時按鈕上顯示要匯入（取代）幾個。
        """
        problems = []
        seen: set[str] = set()
        count = 0
        for row, script in enumerate(self.package.scripts):
            conflict = self._conflict(row)
            # 沒有同名時「同名時」的選項沒有意義
            self._actions[row].setEnabled(conflict or self._actions[row].currentData() == REPLACE)
            if not self._checks[row].isChecked():
                continue
            count += 1
            target = self._targets[row].text().strip()
            problem = validate_name(target)
            if problem:
                problems.append(f"「{target or script.name}」：{problem}")
            elif target.lower() in seen:
                problems.append(f"有兩個腳本要匯入成同一個名稱「{target}」")
            elif conflict and self._actions[row].currentData() != REPLACE:
                problems.append(f"已經有「{target}」這個腳本：請換一個名稱，或選「取代現有的」")
            elif conflict and target in self.busy:
                problems.append(f"「{target}」正在執行或有沒存的修改，不能取代")
            seen.add(target.lower())
        if not count:
            problems.append("請至少勾選一個腳本")
        self.problem_label.setText("；".join(problems))
        self.import_button.setEnabled(not problems)
        replace = sum(1 for item in self.items() if item.replace) if not problems else 0
        self.import_button.setText(f"匯入 {count} 個腳本" + (f"（取代 {replace} 個）" if replace else ""))

    def _show_preview(self, row: int) -> None:
        """在下方預覽選取那一列的 main.py 與檔案清單（唯讀），讓使用者匯入前看過程式碼。"""
        if not 0 <= row < len(self.package.scripts):
            return
        script = self.package.scripts[row]
        self.preview_label.setText(f"「{script.name}」的 main.py（只能看，不能改）與檔案：")
        self.code.setPlainText(script.main_code)
        self.files.clear()
        for rel, size in script.files:
            self.files.addItem(f"{rel}（{package.describe_size(size)}）")


def _centered(widget: QWidget) -> QWidget:
    """把元件包在一個置中排列的容器裡（表格儲存格裡的勾選框才會置中）。"""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(widget, alignment=Qt.AlignmentFlag.AlignCenter)
    return box


def default_folder() -> Path:
    """存檔、開檔對話框的預設資料夾：桌面（沒有的話用使用者資料夾）。"""
    desktop = Path.home() / "Desktop"
    return desktop if desktop.is_dir() else Path.home()
