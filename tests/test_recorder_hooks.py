"""
錄製器的低階勾子實測（桌面整合測試：會短暫移動滑鼠、送出 F24 鍵）。

用 bw 送出模擬輸入，檢查勾子收到的事件內容（座標、按鍵）正確，
以及預設會排除模擬輸入（避免錄到腳本自己的動作）。
"""

import time

import pytest

import bw
from bwapp.recorder import InputRecorder, KeyEvent, MouseMoveEvent

pytestmark = pytest.mark.desktop

VK_F24 = 0x87  # 幾乎沒有程式使用的按鍵，送出也不會有副作用


@pytest.fixture
def restore_mouse():
    """測試結束後把滑鼠移回原本的位置。"""
    original = bw.position()
    yield
    bw.move(original)


def _target():
    m = bw.monitors()[0]
    return bw.Point(m.left + 200, m.top + 200)


def test_hooks_capture_mouse_and_keyboard(restore_mouse):
    """真的裝勾子：錄得到滑鼠移動與按鍵（這裡關掉「排除程式模擬的輸入」）。"""
    rec = InputRecorder(ignore_injected=False, ignore_own_windows=False)
    rec.start()
    try:
        target = _target()
        bw.move(target)
        bw.press(VK_F24)
        time.sleep(0.3)
    finally:
        recording = rec.stop()
    moves = [e for e in recording.events if isinstance(e, MouseMoveEvent)]
    keys = [(e.vk, e.down) for e in recording.events if isinstance(e, KeyEvent)]
    assert any((m.x, m.y) == target for m in moves), moves[-3:]   # 座標和 bw.position() 一致
    assert (VK_F24, True) in keys and (VK_F24, False) in keys
    assert recording.duration > 0.3
    assert not rec.is_recording


def test_injected_input_is_ignored_by_default(restore_mouse):
    """預設排除程式模擬的輸入：bw 送出的按鍵不會被錄到。"""
    rec = InputRecorder()
    rec.start()
    try:
        bw.move(_target())
        bw.press(VK_F24)
        time.sleep(0.3)
    finally:
        recording = rec.stop()
    assert not any(isinstance(e, KeyEvent) and e.vk == VK_F24 for e in recording.events)


def test_pause_drops_events(restore_mouse):
    """暫停期間的操作不會被錄到。"""
    rec = InputRecorder(ignore_injected=False, ignore_own_windows=False)
    rec.start()
    try:
        rec.pause()
        bw.press(VK_F24)
        time.sleep(0.2)
        rec.resume()
    finally:
        recording = rec.stop()
    assert not any(isinstance(e, KeyEvent) and e.vk == VK_F24 for e in recording.events)


def test_restart_after_stop(restore_mouse):
    """停止之後可以再開始錄製（勾子正確移除、重新安裝）。"""
    rec = InputRecorder(ignore_injected=False, ignore_own_windows=False)
    for _ in range(2):
        rec.start()
        bw.press(VK_F24)
        time.sleep(0.2)
        recording = rec.stop()
        assert any(isinstance(e, KeyEvent) and e.vk == VK_F24 for e in recording.events)
