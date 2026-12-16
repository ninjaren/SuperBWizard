"""
錄製器的介面元件：

- RecordingIndicator：錄製時浮在螢幕上方的小提示（錄了多久、怎麼停止）。
  它不搶焦點、滑鼠可以直接穿透點到底下的視窗，不會干擾錄製。
- RecordResultDialog：錄製結束後的對話框，調整選項並即時預覽產生的程式碼，
  再選擇插入到目前的腳本或存成新腳本。
  對話框打開後會在背景辨識每次點擊的快照，點在文字上的點擊改用 click_text（完成後預覽自動更新）。
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..recorder import (
    CodegenOptions,
    InputRecorder,
    Recording,
    click_keys,
    count_actions,
    generate_body,
    generate_script,
)
from ..recorder.snapshots import find_click_texts
from .editor import CodeEditor

# 延遲選項：(顯示文字, CodegenOptions.delay_mode)
DELAY_CHOICES = [
    ("照錄製時的間隔", "recorded"),
    ("每個動作之間固定 0.3 秒", "fixed"),
    ("不加延遲（最快）", "none"),
]


def record_icon(size: int = 16) -> QIcon:
    """錄製按鈕的圖示：紅色圓點（Qt 內建圖示沒有錄製符號）。"""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#D32F2F"))
    painter.setPen(Qt.PenStyle.NoPen)
    margin = size // 6
    painter.drawEllipse(margin, margin, size - 2 * margin, size - 2 * margin)
    painter.end()
    return QIcon(pix)


class RecordingIndicator(QWidget):
    """錄製中提示。每 0.25 秒更新一次時間與事件數量。"""

    def __init__(self, recorder: InputRecorder, stop_key: str, pause_key: str, hotkeys_active: bool):
        """
        recorder：正在錄製的錄製器（讀取經過時間與暫停狀態）；stop_key／pause_key：顯示在提示上的熱鍵；
        hotkeys_active：全域熱鍵能不能用（不能用時提示改成回到主視窗按按鈕）。
        """
        super().__init__(None)
        self.recorder = recorder
        # 無邊框、永遠在最上層、不出現在工作列、不搶焦點、滑鼠可以穿透
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if hotkeys_active:
            self._hint = f"{stop_key} 停止　{pause_key} 暫停"
        else:
            self._hint = "回到 Button Wizard 按「停止錄製」"
        self.label = QLabel(self)
        self.label.setStyleSheet(
            "QLabel { background: rgba(30, 30, 30, 220); color: white; padding: 6px 14px;"
            " border-radius: 6px; font-size: 10pt; }"
        )
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(250)
        self.refresh()

    def refresh(self) -> None:
        """更新提示文字：錄製中／已暫停、經過時間、怎麼停止，並調整大小與位置。"""
        seconds = int(self.recorder.elapsed)
        clock = f"{seconds // 60:02d}:{seconds % 60:02d}"
        if self.recorder.is_paused:
            state = '<span style="color:#FFB74D">Ⅱ 已暫停</span>'
        else:
            state = '<span style="color:#FF5252">●</span> 錄製中'
        self.label.setText(f"{state}　{clock}　{self._hint}")
        self.label.adjustSize()
        self.resize(self.label.size())
        self._place()

    def _place(self) -> None:
        """放在主螢幕上方正中央。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(QPoint(area.center().x() - self.width() // 2, area.top() + 8))


class ClickTextTask(QObject):
    """
    在背景執行緒辨識錄製時的點擊快照（每個點擊約 0.3～0.5 秒）。

    progress(已完成, 總數)、finished(dict) 都是從背景執行緒發出，Qt 會自動排到主執行緒處理。
    cancel() 後會在處理完目前這一張時停止（例如使用者已經關掉對話框）。
    """

    progress = Signal(int, int)
    finished = Signal(object)

    def __init__(self, parent: QObject | None = None):
        """建立辨識工作；呼叫 start() 才開始。"""
        super().__init__(parent)
        self._cancelled = False

    def start(self, recording: Recording) -> int:
        """開始辨識，回傳要辨識的點擊數量（0 = 不需要辨識，也不會發出 finished）。"""
        keys = [k for k in click_keys(recording) if k in recording.snapshots]
        if not keys:
            return 0

        def run() -> None:
            """背景執行緒：逐一辨識每個點擊位置附近的文字，回報進度，完成後發出 finished。"""
            try:
                result = find_click_texts(recording.snapshots, keys,
                                          progress=lambda done, total: self._emit(self.progress, done, total),
                                          cancelled=lambda: self._cancelled)
            except Exception:  # noqa: BLE001 - 辨識失敗（例如缺少辨識元件）時全部改用座標，不影響錄製結果
                result = {}
            self._emit(self.finished, result)

        threading.Thread(target=run, name="click-text-task", daemon=True).start()
        return len(keys)

    def cancel(self) -> None:
        """要求停止（處理完目前這一張就結束）。"""
        self._cancelled = True

    @staticmethod
    def _emit(signal, *args) -> None:
        """從背景執行緒發出訊號；接收的對話框已經刪除時忽略。"""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass   # 對話框已經關閉、物件已刪除


class RecordResultDialog(QDialog):
    """錄製結果：選項、程式碼預覽，以及插入／存成新腳本。"""

    def __init__(self, recording: Recording, ignore_vks: frozenset[int], options: CodegenOptions,
                 insert: Callable[[str], bool] | None, new_script: Callable[[str], bool],
                 parent: QWidget | None = None):
        """
        insert：插入程式碼片段到目前腳本；None 代表沒有開啟的腳本。
        new_script：用完整程式碼建立新腳本。
        兩者都回傳是否成功；失敗（例如使用者取消輸入名稱）時對話框不關閉，錄製結果不會遺失。
        """
        super().__init__(parent)
        self.recording = recording
        self.ignore_vks = ignore_vks
        self._insert_callback = insert
        self._new_script_callback = new_script
        can_insert = insert is not None
        self.setWindowTitle("錄製完成")
        self.resize(720, 560)

        layout = QVBoxLayout(self)
        self.summary = QLabel()
        layout.addWidget(self.summary)

        form = QFormLayout()
        self.delay_combo = QComboBox()
        for text, mode in DELAY_CHOICES:
            self.delay_combo.addItem(text, mode)
        index = self.delay_combo.findData(options.delay_mode)
        self.delay_combo.setCurrentIndex(max(0, index))
        form.addRow("延遲：", self.delay_combo)

        self.moves_box = QCheckBox("記錄滑鼠移動軌跡（程式碼會比較長）")
        self.moves_box.setChecked(options.record_moves)
        self.text_box = QCheckBox("把連續的按鍵合併成文字輸入 type_text()")
        self.text_box.setChecked(options.merge_text)
        self.text_box.setToolTip(
            "打開：打字的內容會變成一行 type_text(\"...\")，直接輸入文字，不受輸入法影響。\n"
            "關閉：每個按鍵各一行 press()。用中文輸入法打字時請關閉，"
            "執行時才會再經過輸入法組字。"
        )
        self.click_text_box = QCheckBox("點在文字上的點擊改用 click_text()（找不到文字時點錄製時的座標）")
        self.click_text_box.setChecked(options.use_click_text)
        self.click_text_box.setToolTip(
            "例如點了按鈕上的「確定」，會產生 click_text(\"確定\", region=...)：\n"
            "視窗移動、介面稍微改版時仍然點得到。找不到文字時，會改點錄製時的座標。"
        )
        self.click_text_status = QLabel()
        self.click_text_status.setStyleSheet("color:#666")
        form.addRow("選項：", self.moves_box)
        form.addRow("", self.text_box)
        form.addRow("", self.click_text_box)
        form.addRow("", self.click_text_status)
        layout.addLayout(form)

        layout.addWidget(QLabel("產生的程式碼（可以插入後再修改）："))
        self.preview = CodeEditor()
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview, 1)

        buttons = QDialogButtonBox()
        self.insert_button = QPushButton("插入到目前腳本")
        self.insert_button.setEnabled(can_insert)
        if not can_insert:
            self.insert_button.setToolTip("沒有開啟的腳本，請改用「存成新腳本」")
        self.new_button = QPushButton("存成新腳本…")
        copy_button = QPushButton("複製")
        discard_button = QPushButton("捨棄")
        (self.insert_button if can_insert else self.new_button).setDefault(True)
        buttons.addButton(self.insert_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(self.new_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(discard_button, QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)

        self.insert_button.clicked.connect(self._insert)
        self.new_button.clicked.connect(self._new_script)
        copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.snippet_code()))
        discard_button.clicked.connect(self.reject)
        self.delay_combo.currentIndexChanged.connect(self._refresh)
        self.moves_box.toggled.connect(self._refresh)
        self.text_box.toggled.connect(self._refresh)
        self.click_text_box.toggled.connect(self._refresh)
        # 對話框關閉時，背景還沒辨識完的工作就不用做了
        self.finished.connect(lambda _result: self._click_task.cancel())

        # 背景辨識點擊位置的文字
        self._click_task = ClickTextTask(self)
        self._click_task.progress.connect(self._on_click_progress)
        self._click_task.finished.connect(self._on_click_texts)
        self.click_text_done = False
        total = self._click_task.start(recording)
        if total:
            self.click_text_status.setText(f"正在辨識點擊位置的文字… 0／{total}（完成前產生的程式碼都使用座標）")
        else:
            self.click_text_done = True
            self.click_text_box.setEnabled(False)
            self.click_text_status.setText("這次錄製沒有可以改用文字的點擊")
        self._refresh()

    def _on_click_progress(self, done: int, total: int) -> None:
        """更新辨識進度的文字。"""
        self.click_text_status.setText(f"正在辨識點擊位置的文字… {done}／{total}（完成前產生的程式碼都使用座標）")

    def _on_click_texts(self, found: dict) -> None:
        """辨識完成：記下每個點擊上的文字，重新產生程式碼（點在文字上的改用 click_text）。"""
        self.recording.click_texts = found
        self.click_text_done = True
        total = len([k for k in click_keys(self.recording) if k in self.recording.snapshots])
        if found:
            self.click_text_status.setText(f"{total} 個點擊中，有 {len(found)} 個點在文字上")
        else:
            self.click_text_box.setEnabled(False)
            self.click_text_status.setText(f"{total} 個點擊都沒有點在可以辨識的文字上，維持使用座標")
        self._refresh()

    def options(self) -> CodegenOptions:
        """目前選擇的產生程式碼選項。"""
        return CodegenOptions(
            delay_mode=self.delay_combo.currentData(),
            record_moves=self.moves_box.isChecked(),
            merge_text=self.text_box.isChecked(),
            ignore_vks=self.ignore_vks,
            use_click_text=self.click_text_box.isChecked(),
        )

    def snippet_code(self) -> str:
        """插入到現有腳本用的程式碼（不含 from bw import * 等開頭）。"""
        return generate_script(self.recording, self.options(), standalone=False)

    def script_code(self) -> str:
        """存成新腳本用的完整程式碼（含開頭的說明與 import）。"""
        return generate_script(self.recording, self.options(), standalone=True)

    def _refresh(self) -> None:
        """選項改變時重新產生程式碼並更新預覽與摘要（共幾個動作）。"""
        body = generate_body(self.recording, self.options())
        self.summary.setText(
            f"錄製長度 {self.recording.duration:.1f} 秒，整理成 <b>{count_actions(body)}</b> 個動作。"
            "調整下面的選項，預覽會立即更新。"
        )
        self.preview.setPlainText(self.snippet_code())

    def _insert(self) -> None:
        """插入到目前腳本；成功才關閉對話框（失敗時錄製結果還在）。"""
        if self._insert_callback is not None and self._insert_callback(self.snippet_code()):
            self.accept()

    def _new_script(self) -> None:
        """存成新腳本；使用者取消輸入名稱時對話框不關閉。"""
        if self._new_script_callback(self.script_code()):
            self.accept()
