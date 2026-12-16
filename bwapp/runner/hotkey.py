"""
全域熱鍵（不論哪個視窗在前面都有效）。

使用 Windows 的 RegisterHotKey，而不是鍵盤鉤子：
- 不需要攔截所有按鍵，效能好，也比較不會被防毒軟體當成鍵盤側錄程式。
- 缺點是熱鍵若已被其他程式註冊，就會註冊失敗（會丟出 HotkeyError 告知使用者）。

用法：
    hk = HotkeyManager()
    hk.register("F10", on_stop)
    hk.register("F9", on_pause)
    hk.start()
    ...
    hk.stop()
"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

from bw import _win32 as w32
from bw.keycodes import parse_hotkey


class HotkeyError(Exception):
    """熱鍵註冊失敗（通常是已被其他程式佔用）。"""


class HotkeyManager:
    """
    全域熱鍵：在任何程式裡按都有效（用 RegisterHotKey）。

    Windows 的熱鍵綁在註冊它的執行緒上，所以用一個專用執行緒註冊並跑訊息迴圈；
    熱鍵被按下時，回呼函式也在那個執行緒裡執行。
    """
    def __init__(self) -> None:
        """建立管理器；先用 register() 登記熱鍵，再呼叫 start()。"""
        self._bindings: list[tuple[str, int, int, Callable[[], None]]] = []
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._error: Exception | None = None

    def register(self, hotkey: str, callback: Callable[[], None]) -> None:
        """
        登記一個熱鍵，例如 "F10"、"ctrl+F12"、"ctrl+shift+s"。
        必須在 start() 之前呼叫。回呼函式在熱鍵執行緒中執行，不要做太久的事。
        """
        if self._thread is not None:
            raise RuntimeError("請在 start() 之前登記熱鍵")
        modifiers, vk = parse_hotkey(hotkey)
        self._bindings.append((hotkey, modifiers, vk, callback))

    def start(self) -> None:
        """啟動熱鍵執行緒。任何熱鍵註冊失敗都會丟出 HotkeyError（此時不會有熱鍵生效）。"""
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="bw-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(5.0)
        if self._error is not None:
            self._thread.join(1.0)
            self._thread = None
            raise self._error

    def stop(self) -> None:
        """停止熱鍵執行緒並取消所有熱鍵註冊。"""
        if self._thread is None:
            return
        # 送 WM_QUIT 給熱鍵執行緒，讓 GetMessage 迴圈結束
        w32.PostThreadMessageW(self._thread_id, w32.WM_QUIT, 0, 0)
        self._thread.join(2.0)
        self._thread = None

    def _run(self) -> None:
        """
        熱鍵執行緒本體。
        RegisterHotKey 會把 WM_HOTKEY 訊息送到「註冊它的那個執行緒」，
        所以註冊與訊息迴圈必須在同一個執行緒中進行。
        """
        self._thread_id = w32.GetCurrentThreadId()
        registered: list[int] = []
        try:
            for index, (text, modifiers, vk, _) in enumerate(self._bindings):
                hotkey_id = index + 1
                if not w32.RegisterHotKey(None, hotkey_id, modifiers | w32.MOD_NOREPEAT, vk):
                    err = ctypes.get_last_error()
                    self._error = HotkeyError(
                        f"無法註冊熱鍵 {text}（可能已被其他程式佔用，錯誤碼 {err}）"
                    )
                    return
                registered.append(hotkey_id)
            self._ready.set()

            msg = wintypes.MSG()
            # GetMessage 回傳 0 代表收到 WM_QUIT，-1 代表錯誤
            while w32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == w32.WM_HOTKEY:
                    index = msg.wParam - 1
                    if 0 <= index < len(self._bindings):
                        try:
                            self._bindings[index][3]()
                        except Exception:  # noqa: BLE001 - 回呼出錯不能讓熱鍵執行緒結束
                            pass
        finally:
            for hotkey_id in registered:
                w32.UnregisterHotKey(None, hotkey_id)
            self._ready.set()
