"""
視窗偵測工具（bwapp/gui/window_spy.py）的測試：程式碼產生、資訊文字、介面；實際桌面的部分用 -m desktop 執行。
"""

from __future__ import annotations

import subprocess
import time

import pytest

from bw.geometry import Point, Region
from bwapp.gui import window_spy as ws
from bwapp.gui.picker import WindowInfo


def _window(title="記帳 - 小幫手", class_name="ThunderRT6FormDC", process="acct.exe", desktop=False):
    return WindowInfo(1001, title, "Progman" if desktop else class_name, process,
                      Point(108, 151), (800, 500), Region(100, 100, 816, 558))


def _info(control=None, point=None):
    """一筆測試用的偵測結果：游標在假視窗裡，可以指定控制項與游標位置。"""
    info = ws.SpyInfo(point or Point(128, 171), "#FFFFFF", _window(), pid=42)
    if control is not None:
        info.control = control
        info.chain = [control]
    return info


def test_find_control_code_variants():
    """找控制項的程式碼：依類別、依文字、同類別有好幾個時用索引，文字裡的引號要跳脫。"""
    edit = ws.ControlInfo(1, "Edit", "目前內容", Region(0, 0, 10, 10))
    assert ws.find_control_code(edit) == 'c = w.find_child(class_name="Edit")'
    edit.index = 2
    assert ws.find_control_code(edit) == 'c = w.children(class_name="Edit")[2]   # 第 3 個 Edit'
    button = ws.ControlInfo(2, "Button", "確定", None, by_text=True)
    assert ws.find_control_code(button) == 'c = w.find_child(class_name="Button", title="確定", exact=True)'
    button.index = 1
    assert ws.find_control_code(button) == 'c = w.children(class_name="Button", title="確定", exact=True)[1]'
    quoted = ws.ControlInfo(3, "Static", '說 "嗨"', None, by_text=True)
    assert 'title="說 \\"嗨\\""' in ws.find_control_code(quoted)


def test_snippets_for_window_and_control():
    """游標在視窗內容區時的程式碼：找視窗的幾種寫法、背景點擊，而且都能編譯。"""
    labels = [s.label for s in ws.spy_snippets(_info())]
    assert labels[0].startswith("找到這個視窗")
    assert "背景點擊游標位置（視窗內座標）" in labels
    assert not any("控制項" in label for label in labels)
    codes = {s.label: s.code for s in ws.spy_snippets(_info())}
    assert codes["背景點擊游標位置（視窗內座標）"] == "w.click(20, 20)"
    assert 'process="acct.exe"' in codes["用程式名稱找視窗（標題會變的程式用這個）"]
    assert "stop()" in codes["找到這個視窗（標題＋類別）"]
    compile(codes["找到這個視窗（標題＋類別）"], "<snippet>", "exec")

    edit = ws.ControlInfo(5, "Edit", "", Region(108, 151, 300, 40))
    codes = {s.label: s.code for s in ws.spy_snippets(_info(edit))}
    assert codes["背景點擊這個控制項的中間"] == "c.click(150, 20)"
    assert "設定文字框的內容（取代全部）" in codes and "在文字框背景打字" in codes
    for code in codes.values():
        compile(code, "<snippet>", "exec")

    button = ws.ControlInfo(6, "Button", "確定", Region(0, 0, 80, 24), by_text=True)
    labels = [s.label for s in ws.spy_snippets(_info(button))]
    assert "設定文字框的內容（取代全部）" not in labels


def test_snippets_outside_client_and_desktop():
    """游標在標題列上時沒有背景點擊；在桌面上時只有座標。"""
    info = _info(point=Point(120, 110))          # 標題列上
    assert info.client_point is None
    labels = [s.label for s in ws.spy_snippets(info)]
    assert "背景點擊游標位置（視窗內座標）" not in labels
    desktop = ws.SpyInfo(Point(5, 5), "#000000", _window(desktop=True))
    assert [s.label for s in ws.spy_snippets(desktop)] == ["座標"]


def test_describe_text():
    """資訊文字：標題、程式、座標，自己畫介面的程式有提示；太長的文字會截斷。"""
    text = ws.describe_text(_info())
    assert "標題：記帳 - 小幫手" in text and "程式：acct.exe　PID：42" in text
    assert "游標的視窗內座標：(20, 20)" in text
    assert "自己畫整個畫面" in text
    edit = ws.ControlInfo(5, "Edit", "第一行\n" + "很長" * 200, Region(108, 151, 300, 40), index=1)
    chain_parent = ws.ControlInfo(4, "Panel", "", None)
    info = _info(edit)
    info.chain = [chain_parent, edit]
    text = ws.describe_text(info)
    assert "類別：Edit（視窗裡第 2 個）" in text
    assert "第一行↵" in text and "…" in text
    assert "層級：Panel › Edit" in text
    assert "游標在控制項裡的座標：(20, 20)" in text


def test_is_edit_class():
    assert ws.is_edit_class("Edit") and ws.is_edit_class("RichEdit20W") and ws.is_edit_class("Scintilla")
    assert not ws.is_edit_class("Button")


def test_dialog_shows_info(ai_app, monkeypatch):
    """偵測工具視窗顯示資訊、程式碼與控制項樹狀圖，並選取目前的控制項。"""
    dialog = ws.WindowSpyDialog()
    monkeypatch.setattr(ws, "control_tree", lambda root, limit=ws.MAX_TREE_NODES: (
        [ws.TreeNode(5, "Edit", "", True, [ws.TreeNode(7, "Button", "確定", False)])], 2))
    edit = ws.ControlInfo(5, "Edit", "", Region(108, 151, 300, 40))
    dialog._show(_info(edit))
    assert "類別：Edit" in dialog.details.toPlainText()
    assert dialog.snippet_list.count() > 5
    assert dialog.tree.topLevelItemCount() == 1
    assert dialog.tree.currentItem().text(0) == "Edit"
    assert "共 2 個" in dialog.tree_label.text()
    dialog.snippet_list.setCurrentRow(0)
    assert dialog.preview.toPlainText().startswith("w = Window.find(")

    inserted = []
    dialog.insert_requested.connect(inserted.append)
    dialog._insert()
    assert inserted and inserted[0].startswith("w = Window.find(")
    dialog._copy()
    from PySide6.QtWidgets import QApplication
    assert QApplication.clipboard().text() == inserted[0]

    # 鎖定時不更新；滑鼠在自己的視窗上（inspect_point 回傳 False）時保留上一個結果
    monkeypatch.setattr(ws.bw, "position", lambda: Point(1, 1))
    monkeypatch.setattr(ws, "inspect_point", lambda p, pid: False)
    dialog.poll()
    assert "類別：Edit" in dialog.details.toPlainText()
    monkeypatch.setattr(ws, "inspect_point", lambda p, pid: None)
    dialog.toggle_lock()
    assert dialog.lock_box.isChecked() and "已鎖定" in dialog.hint.text()
    monkeypatch.setattr(ws.bw, "position", lambda: Point(2, 2))
    dialog.poll()
    assert "類別：Edit" in dialog.details.toPlainText()
    dialog.toggle_lock()
    dialog.poll()
    assert "沒有視窗" in dialog.details.toPlainText()
    dialog.close()


def test_main_window_opens_spy(gui, monkeypatch):
    """從主視窗開啟偵測工具（重複開啟時用同一個），插入的程式碼進到編輯器。"""
    monkeypatch.setattr(ws.WindowSpyDialog, "_start_hotkey", lambda self: None)
    monkeypatch.setattr(ws, "inspect_point", lambda p, pid: None)
    gui.act_spy.trigger()
    assert gui.spy is not None and gui.spy.isVisible()
    first = gui.spy
    gui.show_window_spy()
    assert gui.spy is first                    # 重複使用同一個
    gui._insert_from_spy("log('spy')")
    assert "log('spy')" in gui.editor.toPlainText()
    gui.spy.close()
    assert not gui.spy.timer.isActive()


@pytest.mark.desktop
def test_inspect_notepad():
    """實際桌面：開記事本，看文字框的資訊與控制項樹（測完關閉記事本）。"""
    from bw import Window

    proc = subprocess.Popen(["notepad.exe"])
    try:
        w = None
        for _ in range(100):
            w = next((x for x in Window.find_all(process="notepad.exe") if x.pid == proc.pid), None)
            if w is not None and w.children():
                break
            time.sleep(0.1)
        assert w is not None
        edit = w.find_child(class_name="Edit")
        r = edit.rect
        p = Point(r.left + 20, r.top + 20)
        assert ws.control_at(w, p) == edit
        info = ws.describe(w, ws.control_at(w, p), p)
        assert info.control.class_name == "Edit" and info.control.index == 0
        assert info.client_point is not None
        codes = {s.label: s.code for s in ws.spy_snippets(info)}
        assert codes["找到這個控制項（Edit）"].startswith('c = w.find_child(class_name="Edit")')
        nodes, total = ws.control_tree(w)
        assert total >= 1 and any(n.class_name == "Edit" for n in nodes)
    finally:
        proc.kill()
