"""
鍵盤送鍵邏輯的測試：把 SendInput 換成假的，只記錄「會送出哪些事件」，
不會真的按任何鍵。
"""

import pytest

from bw import _win32 as w32
from bw import keyboard

VK_SHIFT = 0x10
VK_A = 0x41


@pytest.fixture
def fake_input(monkeypatch):
    """回傳 (送出的事件清單, 實體按鍵狀態集合)。事件格式為 (虛擬鍵碼, 是否為放開)。"""
    sent: list[tuple[int, bool]] = []
    physically_down: set[int] = set()

    def fake_send(inputs):
        """代替 SendInput：記下送出的按鍵，並更新「目前按著的鍵」。"""
        for inp in inputs:
            vk = inp.ki.wVk
            up = bool(inp.ki.dwFlags & w32.KEYEVENTF_KEYUP)
            sent.append((vk, up))
            # 模擬系統的按鍵狀態，讓 GetAsyncKeyState 反映目前的情況
            (physically_down.discard if up else physically_down.add)(vk)

    monkeypatch.setattr(keyboard, "_send_inputs", fake_send)
    monkeypatch.setattr(w32, "GetAsyncKeyState", lambda vk: 0x8000 if vk in physically_down else 0)
    monkeypatch.setattr(keyboard.config, "key_delay", 0)
    yield sent, physically_down
    keyboard._held_keys.clear()
    keyboard._auto_shift_for.clear()


def test_uppercase_adds_and_releases_shift(fake_input):
    """按大寫字母：自動按下 Shift，按完再放開。"""
    sent, down = fake_input
    keyboard.press("A")
    assert sent == [(VK_SHIFT, False), (VK_A, False), (VK_A, True), (VK_SHIFT, True)]
    assert not down


def test_existing_shift_is_not_released(fake_input):
    """腳本已經按住 Shift 時：不重複按，也不在 press 結束時放開。"""
    sent, down = fake_input
    keyboard.key_down("shift")
    keyboard.press("A")
    # Shift 已經按著：不重複按，也不能在 press 結束時放開
    assert sent == [(VK_SHIFT, False), (VK_A, False), (VK_A, True)]
    assert VK_SHIFT in down
    keyboard.key_up("shift")
    assert not down


def test_user_physically_holding_shift(fake_input):
    """使用者自己按著 Shift 時：不再補按，也不替使用者放開。"""
    sent, down = fake_input
    down.add(VK_SHIFT)  # 使用者自己按著 Shift（不是腳本按的）
    keyboard.press("A")
    assert sent == [(VK_A, False), (VK_A, True)]
    assert VK_SHIFT in down


def test_release_all_releases_held_keys(fake_input):
    """release_all 放開腳本按住的所有鍵（包括自動補按的 Shift）。"""
    _sent, down = fake_input
    keyboard.key_down("ctrl")
    keyboard.key_down("A")  # 自動補按 Shift
    keyboard.release_all()
    assert not down
    assert not keyboard._held_keys
