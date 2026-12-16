"""
錄製器「點在文字上的點擊改用 click_text」的測試。

- 產生程式碼：假的 click_texts 對照表 → if not click_text(...): click(...)；
- 判斷點的是哪段文字：用 Pillow 畫出來的圖片（附近有同樣的字、點在空白處、單一英文字母都要改用座標）；
- 對話框：背景辨識完成後，預覽自動換成 click_text；
- 桌面：真的錄下一次在記事本文字上的點擊（標記 desktop）。
"""

import os
import subprocess
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtTest import QTest
from test_ocr import _render
from test_recorder_codegen import Rec

import bw
from bw.geometry import Point, Region
from bwapp import text_spot
from bwapp.recorder import CodegenOptions, click_keys, count_actions, generate_body, generate_script
from bwapp.recorder.snapshots import ClickSnapshot, find_click_texts, snapshot_key
from bwapp.text_spot import ClickText


def _body(recording, **options):
    options.setdefault("delay_mode", "none")
    return generate_body(recording, CodegenOptions(**options))


# ---------------------------------------------------------------------------
# 產生程式碼
# ---------------------------------------------------------------------------
def _with_texts(rec: Rec, texts: dict[int, str]):
    """texts：第幾個按下事件（從 0 起算）→ 點到的文字。"""
    recording = rec.recording()
    downs = [e for e in recording.events if getattr(e, "down", False) and hasattr(e, "button")]
    for index, text in texts.items():
        ev = downs[index]
        recording.click_texts[snapshot_key(ev)] = ClickText(text, Region(ev.x - 50, ev.y - 20, 100, 40))
    return recording


def test_click_on_text_becomes_click_text_with_fallback():
    """點在文字上的點擊變成 click_text，找不到才點原本的座標；關掉選項就維持座標。"""
    recording = _with_texts(Rec().click(100, 200).wait(1).click(300, 400), {0: '按"確定"'})
    assert _body(recording) == [
        'if not click_text("按\\"確定\\"", region=(50, 180, 100, 40)):',
        "    click(100, 200)",
        "click(300, 400)",                       # 沒有點在文字上的點擊不變
    ]
    # 關掉選項就和原本一樣
    assert _body(recording, use_click_text=False) == ["click(100, 200)", "click(300, 400)"]


def test_double_and_right_clicks_on_text():
    """雙擊與右鍵點在文字上時，click_text 帶上 clicks、button 參數。"""
    recording = _with_texts(Rec().click(100, 200).click(101, 201), {0: "檔案"})
    assert _body(recording) == ['if not click_text("檔案", region=(50, 180, 100, 40), clicks=2):',
                                "    double_click(100, 200)"]
    recording = _with_texts(Rec().click(100, 200, button="right"), {0: "複製"})
    assert _body(recording) == ['if not click_text("複製", region=(50, 180, 100, 40), button="right"):',
                                "    right_click(100, 200)"]


def test_click_keys_skip_drags_and_second_click():
    """要截圖辨識的點擊：雙擊只算第一下，拖曳不算。"""
    rec = Rec().click(100, 200).click(101, 201).wait(1).click(10, 10, to=(300, 300)).wait(1).click(50, 60)
    keys = click_keys(rec.recording())
    assert [(x, y) for _t, x, y in keys] == [(100, 200), (50, 60)]   # 雙擊只算第一下；拖曳不算


def test_script_notes_and_action_count():
    """產生的腳本有說明註解、可以編譯；備用的 click 不算另一個動作。"""
    recording = _with_texts(Rec().click(100, 200), {0: "確定"})
    script = generate_script(recording, CodegenOptions(delay_mode="none"))
    assert "# 點在文字上的點擊會先用 click_text 找文字，找不到才點錄製時的座標" in script
    compile(script, "<recorded>", "exec")
    assert count_actions(_body(recording)) == 1                # 備用的 click 那一行不算另一個動作
    assert "click_text" not in generate_script(Rec().click(1, 2).recording())


# ---------------------------------------------------------------------------
# 判斷點的是哪段文字
# ---------------------------------------------------------------------------
def test_usable_click_text():
    assert text_spot.is_usable_click_text("確定")
    assert text_spot.is_usable_click_text("是")             # 單一個中文字可以
    assert text_spot.is_usable_click_text("OK")
    assert not text_spot.is_usable_click_text("X")          # 單一個英文字母太容易誤判
    assert not text_spot.is_usable_click_text("12,345")     # 純數字常常會變
    assert not text_spot.is_usable_click_text("…")


ORIGIN = Point(2000, 300)   # 假裝截圖的左上角在螢幕 (2000, 300)


@pytest.fixture(scope="module")
def buttons():
    return _render([("確定", 20, 20), ("取消", 220, 20), ("確定", 20, 80)], size=(400, 120))


def test_find_click_text_on_a_button(buttons):
    """點在按鈕上：找到按鈕上的文字，搜尋範圍在文字附近而且 find_text 找得到。"""
    found = text_spot.find_click_text(buttons, ORIGIN, Point(ORIGIN.x + 240, ORIGIN.y + 32))
    assert found is not None and found.text == "取消"
    # 搜尋範圍在文字附近，而且不超出截圖
    assert ORIGIN.x <= found.search.left < ORIGIN.x + 220 and found.search.right <= ORIGIN.x + 400
    assert bw.find_text("取消", region=Region(found.search.left - ORIGIN.x, found.search.top - ORIGIN.y,
                                             found.search.width, found.search.height), source=buttons)


def test_find_click_text_rejects_ambiguous_and_blank(buttons):
    """搜尋範圍裡有同樣的字在更前面（會點錯）、或點在空白處時，維持用座標。"""
    # 第一個「確定」：搜尋範圍內它就是第一個結果 → 可以用
    assert text_spot.find_click_text(buttons, ORIGIN, Point(ORIGIN.x + 40, ORIGIN.y + 32)).text == "確定"
    # 第二個「確定」：上面還有一個「確定」，click_text 會點到上面那個 → 改用座標
    assert text_spot.find_click_text(buttons, ORIGIN, Point(ORIGIN.x + 40, ORIGIN.y + 92)) is None
    # 點在空白處
    assert text_spot.find_click_text(buttons, ORIGIN, Point(ORIGIN.x + 150, ORIGIN.y + 60)) is None


def test_find_click_texts_from_snapshots(buttons):
    """從錄製的快照辨識每個點擊：回報進度，被取消時不辨識。"""
    rec = Rec().click(ORIGIN.x + 240, ORIGIN.y + 32).wait(1).click(ORIGIN.x + 150, ORIGIN.y + 60)
    recording = rec.recording()
    region = Region(ORIGIN.x, ORIGIN.y, 400, 120)
    for key in click_keys(recording):
        recording.snapshots[key] = ClickSnapshot(Point(key[1], key[2]), buttons, region)
    progress = []
    found = find_click_texts(recording.snapshots, click_keys(recording), progress=lambda d, t: progress.append(d))
    assert [ct.text for ct in found.values()] == ["取消"] and progress == [1, 2]
    assert find_click_texts(recording.snapshots, cancelled=lambda: True) == {}


# ---------------------------------------------------------------------------
# 錄製結果對話框
# ---------------------------------------------------------------------------
def test_record_dialog_switches_to_click_text(buttons):
    from bwapp.gui.app import create_app
    from bwapp.gui.recorder_ui import RecordResultDialog

    create_app(["test"])
    recording = Rec().click(ORIGIN.x + 240, ORIGIN.y + 32).recording()
    [key] = click_keys(recording)
    recording.snapshots[key] = ClickSnapshot(Point(key[1], key[2]), buttons, Region(ORIGIN.x, ORIGIN.y, 400, 120))
    dialog = RecordResultDialog(recording, frozenset(), CodegenOptions(delay_mode="none"),
                                insert=None, new_script=lambda code: False)
    assert "click_text" not in dialog.preview.toPlainText()     # 辨識完成前先用座標
    deadline = time.monotonic() + 20
    while not dialog.click_text_done and time.monotonic() < deadline:
        QTest.qWait(20)
    assert dialog.click_text_done
    assert 'if not click_text("取消"' in dialog.preview.toPlainText()
    assert "1 個點擊中，有 1 個點在文字上" in dialog.click_text_status.text()
    dialog.click_text_box.setChecked(False)
    assert "click_text" not in dialog.preview.toPlainText()
    dialog.close()


def test_record_dialog_without_snapshots():
    """沒有快照可辨識時，對話框直接標示完成並停用「改用 click_text」。"""
    from bwapp.gui.app import create_app
    from bwapp.gui.recorder_ui import RecordResultDialog

    create_app(["test"])
    dialog = RecordResultDialog(Rec().click(1, 2).recording(), frozenset(), CodegenOptions(),
                                insert=None, new_script=lambda code: False)
    assert dialog.click_text_done and not dialog.click_text_box.isEnabled()
    dialog.close()


# ---------------------------------------------------------------------------
# 桌面：真的錄一次點擊
# ---------------------------------------------------------------------------
def _set_font(edit: bw.Window, height: int):
    """把記事本編輯區的字型設成 height 像素高的微軟正黑體（WM_SETFONT）。回傳字型，用完要刪除。"""
    import ctypes

    gdi32 = ctypes.WinDLL("gdi32")
    gdi32.CreateFontW.restype = ctypes.c_void_p
    font = gdi32.CreateFontW(-height, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft JhengHei")
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    send(edit.hwnd, 0x0030, font, 1)   # WM_SETFONT，並且重畫
    return font


@pytest.mark.desktop
def test_record_click_on_notepad_text():
    """
    記事本預設的字很小（約 12 像素），小字有時會認錯（例如「消」認成「肖」）。
    這時錄製器會保守地改用座標，所以這裡把字設成一般介面按鈕的大小，測試「點在文字上」的情況。
    """
    from bwapp.recorder import InputRecorder

    original = bw.position()
    proc = subprocess.Popen("notepad.exe")
    try:
        w = bw.Window.wait(pid=proc.pid, timeout=10)
        w.move_to(120, 120)
        w.resize(700, 300)
        edit = w.find_child(class_name="Edit")
        font = _set_font(edit, 20)
        edit.set_text("確定、取消、儲存檔案\r\n金幣 12,345")
        w.activate()
        time.sleep(0.6)
        target = w.find_text("取消")
        assert target is not None
        point = w.client_to_screen(*target.center)

        rec = InputRecorder(ignore_injected=False, ignore_own_windows=False)
        rec.start()
        try:
            bw.click(point)
            time.sleep(0.3)
        finally:
            recording = rec.stop()
        keys = click_keys(recording)
        assert len(keys) == 1 and keys[0] in recording.snapshots    # 按下的當下有截圖
        shot = recording.snapshots[keys[0]]
        assert shot.region.left >= w.client_to_screen(0, 0).x          # 裁到記事本的內容區

        recording.click_texts = find_click_texts(recording.snapshots, keys)
        code = generate_body(recording, CodegenOptions(delay_mode="none"))
        assert code[0].startswith('if not click_text("取消", region=('), code
        assert code[1] == f"    click({point.x}, {point.y})"
        # 產生的搜尋範圍，在真的螢幕上找得到同一個位置
        found = bw.find_text("取消", region=recording.click_texts[keys[0]].search)
        assert found is not None and abs(found.x - point.x) <= 3 and abs(found.y - point.y) <= 3
    finally:
        proc.kill()
        bw.move(original)
        if "font" in locals():
            import ctypes

            ctypes.WinDLL("gdi32").DeleteObject(ctypes.c_void_p(font))
