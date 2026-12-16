"""
需要實際桌面的整合測試：python -m pytest -m desktop

會做的事：開啟記事本（測完自動關閉、不存檔）、把滑鼠短暫移動後移回原位、
註冊一個不常用的全域熱鍵並模擬按下。不會對使用者目前的視窗打字。
"""

import subprocess
import threading
import time

import pytest

from bw import (
    Window,
    capture,
    color_match,
    hotkey,
    monitors,
    move,
    pixel,
    pixel_hex,
    position,
    virtual_screen,
)
from bw.window import WindowError
from bwapp.runner import HotkeyManager

pytestmark = pytest.mark.desktop


@pytest.fixture
def notepad():
    """開啟一個記事本，回傳 (視窗, 文字框)；測試結束時直接結束行程（不會跳出存檔對話框）。"""
    proc = subprocess.Popen(["notepad.exe"])
    try:
        w = Window.wait(pid=proc.pid, timeout=10)
        assert w is not None, "等不到記事本視窗"
        edit = w.find_child(class_name="Edit")
        assert edit is not None, "找不到記事本的 Edit 控制項（Windows 11 新版記事本不適用此測試）"
        yield w, edit
    finally:
        proc.kill()
        proc.wait(5)


def _wait_text(edit, expected, timeout=3.0):
    """背景 PostMessage 是非同步的，等待文字框內容變成預期值。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if edit.text == expected:
            return
        time.sleep(0.05)
    assert edit.text == expected


def test_window_properties(notepad):
    """記事本視窗的基本屬性：類別、行程、父子關係、內容區大小，以及座標轉換可以來回。"""
    w, edit = notepad
    assert w.exists and w.is_visible
    assert w.class_name == "Notepad"
    assert w.process_name.lower() == "notepad.exe"
    assert edit.parent == w and edit.root == w
    width, height = w.client_size
    assert width > 0 and height > 0
    # 座標轉換要能來回
    p = w.client_to_screen(10, 20)
    assert w.screen_to_client(p) == (10, 20)


def test_background_type_text_unicode(notepad):
    """背景模式打字：中文、表情符號與換行都正確。"""
    _, edit = notepad
    edit.type_text("Hi 你好 😀\n第二行")
    _wait_text(edit, "Hi 你好 😀\r\n第二行")


def test_foreground_type_text_with_chinese_ime_open(notepad):
    """
    中文輸入法開著時，前景 type_text 的全形標點與換行也要正確，打完後輸入法恢復開啟。
    （曾經的問題：「你好！\\n」會變成「你好」加上卡在組字區的「！」，換行不見）
    """
    from bw import _win32 as w32
    from bw import keyboard, type_text

    w, edit = notepad
    assert w.activate()
    time.sleep(0.3)
    ime = w32.ImmGetDefaultIMEWnd(edit.hwnd)
    if not ime:
        pytest.skip("這個視窗沒有輸入法")
    before = keyboard._ime_control(ime, w32.IMC_GETOPENSTATUS)
    keyboard._ime_control(ime, w32.IMC_SETOPENSTATUS, 1)          # 模擬使用者開著中文輸入法
    if keyboard._ime_control(ime, w32.IMC_GETOPENSTATUS) != 1:
        pytest.skip("無法開啟輸入法（沒有安裝中文輸入法）")
    try:
        type_text("你好！我是精靈，\n第二行：OK")
        _wait_text(edit, "你好！我是精靈，\r\n第二行：OK")
        assert keyboard._ime_control(ime, w32.IMC_GETOPENSTATUS) == 1   # 打完要恢復原狀
    finally:
        keyboard._ime_control(ime, w32.IMC_SETOPENSTATUS, before or 0)


def test_background_press_post_and_send(notepad):
    """背景模式按鍵：post 與 send 兩種送法都能打出字。"""
    _w, edit = notepad
    # post 模式：目標程式自己的 TranslateMessage 會把按鍵轉成字元
    edit.press("a")
    edit.press("b")
    _wait_text(edit, "ab")
    # send 模式：由 bw 補送 WM_CHAR
    edit.send_mode = "send"
    edit.press("c")
    _wait_text(edit, "abc")
    edit.press("backspace")
    _wait_text(edit, "ab")


def test_background_press_shifted_chars(notepad):
    """背景模式按需要 Shift 的字元（大寫、符號）：直接送字元，不會變成小寫。"""
    _, edit = notepad
    # 需要 Shift 的字元在背景模式要直接送字元，才不會變成小寫
    edit.press("A")
    edit.press("!")
    # 切換模式前先等 post 的訊息處理完：send 模式的訊息會插隊，混用會導致順序錯亂
    _wait_text(edit, "A!")
    edit.send_mode = "send"
    edit.press("B")
    edit.press("c")
    _wait_text(edit, "A!Bc")


def test_background_held_keys_released_on_cleanup(notepad):
    """背景模式按住的鍵與滑鼠鍵，在 release_all() 時都會放開。"""
    from bw import window

    _w, edit = notepad
    edit.key_down("shift")
    edit.mouse_down(5, 5)
    assert window._bg_held_keys and window._bg_held_buttons
    window.release_all()
    assert not window._bg_held_keys and not window._bg_held_buttons


def test_key_target_finds_focused_child(notepad):
    """對頂層視窗打字時，自動送到裡面有焦點的文字框。"""
    w, _ = notepad
    # 直接對頂層視窗送字，bw 應該自動找到有焦點的文字框
    w.type_text("xyz")
    edit = w.find_child(class_name="Edit")
    _wait_text(edit, "xyz")


def test_set_text_and_read(notepad):
    """set_text 直接設定控制項的文字，text 讀得回來。"""
    _, edit = notepad
    edit.set_text("直接設定的內容")
    assert edit.text == "直接設定的內容"


def test_background_capture(notepad):
    """背景截圖：大小等於內容區（或整個視窗），而且不是全黑。"""
    w, edit = notepad
    edit.set_text("X" * 200)
    time.sleep(0.3)
    img = w.capture()
    width, height = w.client_size
    assert img.shape == (height, width, 3)
    # 內容不應該是整片同一個顏色（全黑代表截圖失敗）
    assert img.std() > 1
    full = w.capture(client=False)
    assert full.shape[0] >= height and full.shape[1] >= width


def test_capture_minimized_raises(notepad):
    """縮小的視窗沒有畫面可截：丟出 WindowError。"""
    w, _ = notepad
    w.minimize()
    time.sleep(0.3)
    with pytest.raises(WindowError):
        w.capture()


def test_find_child_and_find(notepad):
    """依 pid、程式名稱找視窗；找不到時回傳 None。"""
    w, _ = notepad
    assert Window.find(pid=w.pid) == w
    assert w in Window.find_all(process="notepad")
    assert Window.find(title="這個標題一定不存在_12345") is None


def test_screen_capture_and_pixel():
    """螢幕截圖與讀顏色一致；color_match 接受座標 tuple 與顏色字串。"""
    vs = virtual_screen()
    img = capture((vs.left, vs.top, 50, 40))
    assert img.shape == (40, 50, 3)
    r, g, b = pixel(vs.left, vs.top)
    assert (b, g, r) == tuple(int(v) for v in img[0, 0])
    # color_match 兩種寫法都要能用
    pos = (vs.left, vs.top)
    assert color_match(vs.left, vs.top, (r, g, b))
    assert color_match(pos, pixel_hex(pos))


def test_mouse_move_exact_and_restore():
    """滑鼠能精準移到每個螢幕的角落（含負座標的副螢幕），測完移回原位。"""
    original = position()
    try:
        # 每個螢幕的兩個角落都要能精準移到（含負座標的副螢幕）
        targets = []
        for m in monitors():
            targets += [(m.left + 10, m.top + 10), (m.right - 10, m.bottom - 10)]
        for target in targets:
            move(target)
            assert position() == target
        # 平滑移動
        move(200, 150, duration=0.1)
        assert position() == (200, 150)
    finally:
        move(original)


def test_global_hotkey():
    """全域熱鍵：模擬按下時會觸發回呼。"""
    fired = threading.Event()
    hk = HotkeyManager()
    hk.register("ctrl+alt+shift+F12", fired.set)
    hk.start()
    try:
        # 模擬按下熱鍵（已註冊的熱鍵會被系統攔下，不會送到目前的視窗）
        hotkey("ctrl", "alt", "shift", "F12")
        assert fired.wait(2.0), "熱鍵沒有觸發"
    finally:
        hk.stop()
