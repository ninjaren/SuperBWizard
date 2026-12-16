"""Window 背景操作的邏輯測試：用假的 Win32 函式，不需要真的視窗。"""

import pytest

from bw import window as window_module
from bw.window import Window, WindowError


@pytest.fixture
def fake_target(monkeypatch):
    """
    模擬一個「收到按下訊息就關閉」的視窗（例如在對話框按 Enter）。
    回傳送出的訊息清單與控制狀態。
    """
    state = {"alive": True, "close_on_down": True, "sent": []}
    w32 = window_module.w32

    def post(hwnd, msg, wparam, lparam):
        """代替 PostMessage：記下訊息；指定時在按下的那一刻「關掉視窗」，之後的訊息都送不出去。"""
        if not state["alive"]:
            return 0          # 視窗已關閉：PostMessage 失敗
        state["sent"].append(msg)
        if msg in (w32.WM_KEYDOWN, w32.WM_LBUTTONDOWN) and state["close_on_down"]:
            state["alive"] = False
        return 1

    monkeypatch.setattr(w32, "PostMessageW", post)
    monkeypatch.setattr(w32, "IsWindow", lambda hwnd: state["alive"])
    monkeypatch.setattr(Window, "_key_target", lambda self: self.hwnd)
    monkeypatch.setattr(Window, "_target_at", lambda self, x, y: (self.hwnd, x, y))
    monkeypatch.setattr(w32, "GetClassLongPtrW", lambda hwnd, index: 0)
    return state


def test_press_on_window_closed_by_keydown_does_not_raise(fake_target):
    Window(0x1234).press("enter")
    assert fake_target["sent"] == [window_module.w32.WM_KEYDOWN]


def test_click_on_window_closed_by_mousedown_does_not_raise(fake_target):
    """按下滑鼠時視窗就關掉了（例如關閉按鈕）：click 不會丟出錯誤，也不再送放開。"""
    Window(0x1234).click(10, 10)
    w32 = window_module.w32
    assert fake_target["sent"] == [w32.WM_MOUSEMOVE, w32.WM_LBUTTONDOWN]


def test_keydown_to_closed_window_still_raises(fake_target):
    """按下時視窗就已經不存在：這是真正的錯誤，腳本應該知道。"""
    fake_target["alive"] = False
    with pytest.raises(WindowError):
        Window(0x1234).press("enter")
