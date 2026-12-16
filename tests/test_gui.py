"""
GUI 測試：使用 Qt 的 offscreen 模式，不會真的顯示視窗，也不會註冊全域熱鍵。
"""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from bwapp.gui.app import create_app
from bwapp.library import ScriptLibrary


@pytest.fixture(scope="module")
def app():
    return create_app(["test"])


def _wait_until(condition, timeout=20.0):
    """一邊處理 Qt 事件一邊等待條件成立（Runner 的訊號要靠事件迴圈才會送達）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("等待逾時")


# ---------------------------------------------------------------------------
# 語法高亮與編輯器
# ---------------------------------------------------------------------------
def test_highlighter_multiline_string_state(app):
    from bwapp.gui.editor import CodeEditor

    # 用真的編輯器測試：沒有接到編輯器的單獨 QTextDocument，setPlainText 時不會觸發高亮
    ed = CodeEditor()
    ed.setPlainText('x = """第一行\n第二行 😀\n結束"""\nclick(1, 2)  # 註解\n')
    QTest.qWait(10)
    doc = ed.document()
    states = [doc.findBlockByNumber(i).userState() for i in range(4)]
    # 第 1、2 行結束時還在三引號字串裡（狀態 2），第 3 行字串結束（狀態 0）
    assert states == [2, 2, 0, 0]


def test_highlighter_colors_bw_names(app):
    """語法上色：bw 的指令、註解各有自己的顏色。"""
    from bwapp.gui.editor import CodeEditor
    from bwapp.gui.highlighter import FORMATS

    ed = CodeEditor()
    ed.setPlainText("click(1, 2)  # 註解")
    QTest.qWait(10)
    formats = ed.document().firstBlock().layout().formats()
    by_start = {f.start: f.format.foreground().color().name() for f in formats}
    assert by_start[0] == FORMATS["bw"].foreground().color().name()            # click
    assert by_start[13] == FORMATS["comment"].foreground().color().name()      # # 註解


def test_editor_auto_indent_and_tab(app):
    """編輯器：冒號後換行自動縮排，Tab 插入 4 個空白。"""
    from bwapp.gui.editor import CodeEditor

    ed = CodeEditor()
    ed.setPlainText("for i in range(3):")
    ed.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClick(ed, Qt.Key.Key_Return)
    assert ed.toPlainText() == "for i in range(3):\n    "
    QTest.keyClick(ed, Qt.Key.Key_Tab)
    assert ed.toPlainText().endswith("\n        ")
    QTest.keyClick(ed, Qt.Key.Key_Backspace)
    assert ed.toPlainText().endswith("\n    ")


def test_editor_toggle_comment(app):
    """切換註解：# 對齊在所有行共同的最小縮排位置，再按一次取消。"""
    from bwapp.gui.editor import CodeEditor

    ed = CodeEditor()
    ed.setPlainText("a = 1\n    b = 2")
    ed.selectAll()
    ed.toggle_comment()
    # 註解符號對齊在所有行共同的最小縮排位置
    assert ed.toPlainText() == "# a = 1\n#     b = 2"
    ed.selectAll()
    ed.toggle_comment()
    assert ed.toPlainText() == "a = 1\n    b = 2"


def test_editor_insert_code_follows_indent(app):
    """插入多行程式碼時，每一行都跟著目前的縮排。"""
    from bwapp.gui.editor import CodeEditor

    ed = CodeEditor()
    ed.setPlainText("if True:")
    ed.moveCursor(QTextCursor.MoveOperation.End)
    ed.insert_code("click(1, 2)\nsleep(1)")
    assert ed.toPlainText() == "if True:\n    click(1, 2)\n    sleep(1)"


# ---------------------------------------------------------------------------
# 腳本庫
# ---------------------------------------------------------------------------
def test_library_create_rename_delete(tmp_path, monkeypatch):
    removed = []
    monkeypatch.setattr("bwapp.library.send_to_recycle_bin", removed.append)
    lib = ScriptLibrary(tmp_path)
    info = lib.create("測試腳本")
    assert info.main_file.is_file() and (info.folder / "images").is_dir()
    with pytest.raises(FileExistsError):
        lib.create("測試腳本")
    with pytest.raises(ValueError):
        lib.create("a/b")
    renamed = lib.rename("測試腳本", "新名字")
    assert renamed.title == "新名字" and lib.get("測試腳本") is None
    lib.delete("新名字")
    assert removed == [tmp_path / "新名字"]


# ---------------------------------------------------------------------------
# 主視窗
# ---------------------------------------------------------------------------
@pytest.fixture
def window(app, tmp_path):
    from bwapp.gui.main_window import MainWindow

    lib = ScriptLibrary(tmp_path / "scripts")
    lib.root.mkdir()
    lib.create("a腳本", code='from bw import *\nlog("hello from a")\nsleep(0.4)\n')
    lib.create("b錯誤", code='from bw import *\nx = 1\nraise ValueError("壞掉")\n')
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    w = MainWindow(lib, settings, enable_hotkeys=False)
    yield w
    w.bridge.stop_and_wait()
    w.editor.document().setModified(False)
    w.close()


def test_window_loads_first_script(window):
    """主視窗開啟時載入第一個腳本，執行按鈕可以按、停止按鈕不能按。"""
    assert window.script_list.count() == 2
    assert window.current.name == "a腳本"
    assert "hello from a" in window.editor.toPlainText()
    assert window.act_run.isEnabled() and not window.act_stop.isEnabled()


def _type_code(window, code):
    """模擬使用者修改內容（setPlainText 不算使用者修改，存檔時會被略過）。"""
    window.editor.selectAll()
    window.editor.insertPlainText(code)


def test_edit_and_save(window):
    """修改後標題出現 *，存檔後內容寫入檔案、* 消失。"""
    _type_code(window, "from bw import *\nlog('changed')\n")
    assert window.windowTitle().startswith("a腳本 *")
    assert window.save_current()
    assert "changed" in window.current.main_file.read_text(encoding="utf-8")
    assert not window.windowTitle().startswith("a腳本 *")


def test_run_shows_logs_and_exec_line(window):
    """執行腳本：日誌顯示輸出與結束訊息，開啟追蹤時收到執行到第幾行。"""
    lines_seen = []
    window.bridge.message.connect(lambda m: m.kind == "line" and lines_seen.append(m.data))
    window.act_trace.setChecked(True)
    window.run_script()
    assert window.act_stop.isEnabled()
    # 等「畫面」出現結束訊息，而不是只看 Runner 的狀態：
    # 狀態在背景執行緒中先更新，訊號稍後才送到主執行緒
    _wait_until(lambda: "執行完畢" in window.log.toPlainText())
    text = window.log.toPlainText()
    assert "hello from a" in text
    assert 3 in lines_seen                 # sleep(0.4) 那一行有被回報
    assert window.editor._exec_line == 0   # 結束後清除執行行標示
    assert window.act_run.isEnabled()


def test_error_marks_line(window):
    """腳本出錯：日誌顯示錯誤，編輯器標示出錯的那一行。"""
    window.script_list.setCurrentRow(1)
    assert window.current.name == "b錯誤"
    window.run_script()
    _wait_until(lambda: "因錯誤而結束" in window.log.toPlainText())
    assert "ValueError: 壞掉" in window.log.toPlainText()
    assert window.editor._error_line == 3


def test_stop_running_script(window):
    """無限迴圈的腳本可以用 F10（toggle_run）停止。"""
    _type_code(window, "from bw import *\nwhile True:\n    sleep(0.1)\n")
    window.run_script()   # 執行前會自動存檔
    _wait_until(lambda: window.bridge.status == "running")
    QTest.qWait(1000)     # 確認無限迴圈不會自己結束
    assert window.bridge.status == "running"
    window.toggle_run()   # F10：執行中按下 = 停止
    _wait_until(lambda: "已停止" in window.log.toPlainText())
    assert window.act_run.isEnabled() and not window.act_stop.isEnabled()


def test_close_cancel_keeps_script_running(window, monkeypatch):
    """執行中又有未儲存的修改：關閉時在「要儲存嗎」按取消，腳本不能被停掉。"""
    from PySide6.QtWidgets import QMessageBox

    _type_code(window, "from bw import *\nwhile True:\n    sleep(0.1)\n")
    window.run_script()
    _wait_until(lambda: window.bridge.status == "running")
    _type_code(window, "from bw import *\n# 改了但還沒存\n")
    # 「要停止腳本嗎」回答「是」，「要儲存嗎」回答「取消」
    def answer(_parent, title, *_args, **_kwargs):
        if title == "腳本執行中":
            return QMessageBox.StandardButton.Yes
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", staticmethod(answer))
    assert not window.close()
    QTest.qWait(300)
    assert window.bridge.is_running and window.bridge.status == "running"
    window.editor.document().setModified(False)
    window.stop_script()
    _wait_until(lambda: "已停止" in window.log.toPlainText())


# ---------------------------------------------------------------------------
# 抓取工具
# ---------------------------------------------------------------------------
def test_build_snippets_point_and_region():
    from bw.geometry import Point, Region
    from bwapp.gui.picker import PickResult, WindowInfo, build_snippets

    win = WindowInfo(1, '有"引號"的標題', "Notepad", "notepad.exe", Point(100, 50), (800, 600))
    point = PickResult("point", Point(130, 70), (255, 0, 0), win)
    codes = [s.code for s in build_snippets(point)]
    assert "click(130, 70)" in codes
    assert "w.click(30, 20)" in codes           # 視窗內座標 = 螢幕座標 - 內容區左上角
    assert 'w = Window.find(title="有\\"引號\\"的標題", class_name="Notepad")' in codes

    region = PickResult("region", Point(10, 20), (0, 0, 0), None,
                        region=Region(10, 20, 30, 40), image=np.zeros((40, 30, 3), np.uint8))
    snippets = build_snippets(region, "按鈕")
    assert snippets[0].needs_image and 'find_image("images/按鈕.png")' in snippets[0].code
    assert any(s.code == "region = (10, 20, 30, 40)" for s in snippets)


def test_picker_start_and_cancel(app):
    """抓取工具可以開始、取消，取消時發出 finished(None)。"""
    from bwapp.gui.picker import ScreenPicker

    results = []
    picker = ScreenPicker()
    picker.finished.connect(results.append)
    picker.start("point")
    assert picker.active
    picker.cancel()
    assert results == [None] and not picker.active


# ---------------------------------------------------------------------------
# 錄製器
# ---------------------------------------------------------------------------
def _sample_recording():
    from bwapp.recorder import KeyEvent, MouseButtonEvent, Recording

    events = [
        MouseButtonEvent(0.0, "left", True, 100, 200),
        MouseButtonEvent(0.05, "left", False, 100, 200),
        KeyEvent(1.0, ord("H"), True), KeyEvent(1.05, ord("H"), False),
        KeyEvent(1.1, ord("I"), True), KeyEvent(1.15, ord("I"), False),
        KeyEvent(1.5, 0x79, True), KeyEvent(1.55, 0x79, False),   # F10：停止錄製的熱鍵
    ]
    return Recording(events=events, duration=1.6)


class _FakeRecorder:
    """取代真的鍵盤滑鼠勾子，避免測試時錄到使用者的操作。"""

    def __init__(self, recording):
        """假錄製器：stop() 時回傳事先準備好的 recording，不會真的裝鍵盤滑鼠勾子。"""
        self.recording = recording
        self.is_recording = False
        self.is_paused = False
        self.elapsed = 0.0
        self.event_count = 0

    def start(self):
        self.is_recording = True

    def stop(self):
        self.is_recording = False
        return self.recording

    def toggle_pause(self):
        self.is_paused = not self.is_paused


def test_record_dialog_preview_follows_options(app):
    """錄製結果對話框：預覽跟著選項更新，停止錄製的熱鍵不會出現在程式碼裡。"""
    from bwapp.gui.recorder_ui import RecordResultDialog
    from bwapp.recorder import CodegenOptions

    inserted = []
    dialog = RecordResultDialog(_sample_recording(), frozenset({0x79}), CodegenOptions(),
                                insert=lambda code: inserted.append(code) or True,
                                new_script=lambda code: False)
    text = dialog.preview.toPlainText()
    assert "click(100, 200)" in text and 'type_text("hi")' in text
    assert "sleep(0.95)" in text and "f10" not in text.lower()
    dialog.delay_combo.setCurrentIndex(dialog.delay_combo.findData("none"))
    assert "sleep(" not in dialog.preview.toPlainText()
    dialog.text_box.setChecked(False)
    assert 'press("h")' in dialog.preview.toPlainText()
    dialog.insert_button.click()
    assert inserted and 'press("h")' in inserted[0] and dialog.result() == dialog.DialogCode.Accepted


def test_recording_flow_inserts_into_script(window, monkeypatch):
    """完整的錄製流程：開始、暫停、繼續、停止，再把結果插入目前的腳本。"""
    from bwapp.gui.recorder_ui import RecordResultDialog

    window.recorder = _FakeRecorder(_sample_recording())
    window.start_recording()
    _wait_until(lambda: window.recorder.is_recording)
    assert window.act_record.text() == "停止錄製" and not window.act_run.isEnabled()
    assert window._indicator is not None

    window.toggle_pause()                       # F9：暫停錄製
    assert window.recorder.is_paused
    monkeypatch.setattr(RecordResultDialog, "exec", lambda self: self.insert_button.click())
    window.toggle_run()                         # F10：停止錄製
    assert not window.recorder.is_recording and window._indicator is None
    assert window.act_record.text() == "錄製" and window.act_run.isEnabled()
    code = window.editor.toPlainText()
    assert "click(100, 200)" in code and 'type_text("hi")' in code
    assert window.editor.document().isModified()


def test_recording_saved_as_new_script(window, monkeypatch):
    """錄製結果存成新腳本：第一次取消輸入名稱時對話框不關，第二次輸入後建立腳本。"""
    from PySide6.QtWidgets import QInputDialog

    from bwapp.gui.recorder_ui import RecordResultDialog

    window.recorder = _FakeRecorder(_sample_recording())
    answers = iter([("", False), ("錄製測試", True)])   # 第一次取消，第二次輸入名稱
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: next(answers)))

    def run_dialog(self):
        """代替 dialog.exec()：先取消一次，再真的存成新腳本。"""
        self.new_button.click()                 # 取消輸入名稱：對話框不能關掉
        assert self.result() != self.DialogCode.Accepted
        self.new_button.click()

    monkeypatch.setattr(RecordResultDialog, "exec", run_dialog)
    window.start_recording()
    _wait_until(lambda: window.recorder.is_recording)
    window.stop_recording()
    assert window.current.name == "錄製測試"
    saved = window.current.main_file.read_text(encoding="utf-8")
    assert saved.startswith("# 錄製於") and "from bw import *" in saved and "click(100, 200)" in saved


def test_cancel_recording_before_it_starts(window):
    """在開始前的等待期間按停止：不會開始錄製，視窗與按鈕恢復原狀。"""
    window.recorder = _FakeRecorder(_sample_recording())
    window.start_recording()
    window.stop_recording()                     # 400 毫秒的等待期間就取消
    QTest.qWait(600)
    assert not window.recorder.is_recording and window.act_record.text() == "錄製"


def test_invalid_hotkey_setting_falls_back_to_default(app, tmp_path):
    """settings.ini 的熱鍵寫錯時不能讓程式當掉，要改用預設值並提醒。"""
    from bwapp.gui.main_window import MainWindow

    lib = ScriptLibrary(tmp_path / "scripts")
    lib.root.mkdir()
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("hotkeys/run_stop", "foo")
    w = MainWindow(lib, settings, enable_hotkeys=False)
    try:
        assert w._hotkey_names() == ("F10", "F9")
        assert "hotkeys/run_stop='foo'" in w.log.toPlainText()
        w._hotkey_names()
        assert w.log.toPlainText().count("有誤") == 1     # 只提醒一次
    finally:
        w.close()
