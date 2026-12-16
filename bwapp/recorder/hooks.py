"""
用 Windows 低階勾子（WH_KEYBOARD_LL / WH_MOUSE_LL）錄下使用者的鍵盤滑鼠操作。

為什麼用低階勾子：
- 不需要 DLL 注入，任何程式（包括遊戲、瀏覽器）的輸入都能收到。
- 事件帶有「是否為程式模擬」的旗標，可以排除腳本自己送出的輸入。
- 只用 ctypes，不需要額外套件。

注意事項：
- 勾子回呼必須很快返回。Windows 規定超過 LowLevelHooksTimeout（約 1 秒）沒返回，
  就會直接把勾子移除；而且回呼執行期間，整台電腦的鍵盤滑鼠都會卡住。
  所以回呼裡只做「把事件放進清單」，所有整理工作都留到錄製結束後。
- 勾子必須安裝在有訊息迴圈的執行緒上，所以這裡開一個專用執行緒跑 GetMessage。
- 一般權限的程式收不到「以系統管理員身分執行」的視窗的輸入（Windows 的 UIPI 限制）。
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

from bw import _win32 as w32

from .events import KeyEvent, MouseButtonEvent, MouseMoveEvent, Recording, WheelEvent
from .snapshots import Snapshotter

VK_PACKET = 0xE7

# 滑鼠移動事件最多每 10 毫秒記一筆：高回報率的滑鼠每秒可能送上千筆，全記下來太佔記憶體
MOVE_INTERVAL = 0.01

_BUTTON_MESSAGES = {
    w32.WM_LBUTTONDOWN: ("left", True), w32.WM_LBUTTONUP: ("left", False),
    w32.WM_RBUTTONDOWN: ("right", True), w32.WM_RBUTTONUP: ("right", False),
    w32.WM_MBUTTONDOWN: ("middle", True), w32.WM_MBUTTONUP: ("middle", False),
}


class RecorderError(Exception):
    """無法開始錄製（例如勾子安裝失敗）。"""


class InputRecorder:
    """
    錄製器。用法：

        rec = InputRecorder()
        rec.start()
        ...           # 使用者操作
        recording = rec.stop()

    ignore_injected：排除程式模擬的輸入（腳本、其他按鍵精靈送出的），預設排除。
    ignore_own_windows：排除對本程式視窗的操作，例如按「停止錄製」按鈕的那一下。
    snapshots：每次按下滑鼠鍵時截下附近的畫面，錄製結束後用來判斷點擊是不是點在文字上。
    """

    def __init__(self, ignore_injected: bool = True, ignore_own_windows: bool = True, snapshots: bool = True):
        """建立錄製器（還沒開始錄）；參數說明見類別說明。"""
        self.ignore_injected = ignore_injected
        self.ignore_own_windows = ignore_own_windows
        self._snapshotter = Snapshotter() if snapshots else None
        self._events: list = []
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._paused = False
        self._t0 = 0.0
        self._last_move = 0.0
        self._own_pid = os.getpid()
        self._recording = Recording()
        # 回呼函式物件必須一直保留參考，否則被 Python 回收後 Windows 呼叫它會讓程式崩潰
        self._keyboard_proc = w32.HOOKPROC(self._on_keyboard)
        self._mouse_proc = w32.HOOKPROC(self._on_mouse)
        self._keyboard_hook = None
        self._mouse_hook = None

    # -----------------------------------------------------------------------
    # 控制
    # -----------------------------------------------------------------------
    @property
    def is_recording(self) -> bool:
        """是否正在錄製（勾子執行緒在跑）。"""
        return self._thread is not None

    @property
    def is_paused(self) -> bool:
        """是否暫停中。"""
        return self._paused

    @property
    def event_count(self) -> int:
        """目前錄到幾個事件。"""
        return len(self._events)

    @property
    def elapsed(self) -> float:
        """已經錄了幾秒。"""
        return time.perf_counter() - self._t0 if self.is_recording else 0.0

    def start(self) -> None:
        """
        開始錄製：記下系統設定（Caps Lock、雙擊時間與範圍、拖曳門檻，產生程式碼時要用），
        再開一個執行緒安裝鍵盤滑鼠勾子。勾子裝不上時（等最多 5 秒）把錯誤丟回給呼叫的人。
        """
        if self._thread is not None:
            raise RuntimeError("已經在錄製中")
        self._events = []
        self._paused = False
        self._recording = Recording(
            caps_lock=bool(w32.GetKeyState(w32.VK_CAPITAL) & 1),
            double_click_time=w32.GetDoubleClickTime() / 1000,
            double_click_size=max(w32.GetSystemMetrics(w32.SM_CXDOUBLECLK),
                                  w32.GetSystemMetrics(w32.SM_CYDOUBLECLK)),
            drag_threshold=max(4, w32.GetSystemMetrics(w32.SM_CXDRAG), w32.GetSystemMetrics(w32.SM_CYDRAG)),
        )
        self._t0 = time.perf_counter()
        self._last_move = -1.0
        self._ready.clear()
        self._error = None
        self._thread = threading.Thread(target=self._run, name="bw-recorder", daemon=True)
        self._thread.start()
        self._ready.wait(5.0)
        if self._error is not None:
            self._thread.join(1.0)
            self._thread = None
            raise self._error
        if self._snapshotter is not None:
            self._snapshotter.start()

    def pause(self) -> None:
        """暫停錄製：暫停期間的操作不會被記下來。"""
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def toggle_pause(self) -> None:
        self._paused = not self._paused

    def stop(self) -> Recording:
        """停止錄製，回傳錄到的內容。"""
        if self._thread is not None:
            w32.PostThreadMessageW(self._thread_id, w32.WM_QUIT, 0, 0)
            self._thread.join(2.0)
            self._thread = None
        self._recording.events = list(self._events)
        self._recording.duration = time.perf_counter() - self._t0
        if self._snapshotter is not None:
            self._recording.snapshots = self._snapshotter.stop()
        return self._recording

    # -----------------------------------------------------------------------
    # 勾子執行緒
    # -----------------------------------------------------------------------
    def _run(self) -> None:
        self._thread_id = w32.GetCurrentThreadId()
        module = w32.GetModuleHandleW(None)
        try:
            self._keyboard_hook = w32.SetWindowsHookExW(w32.WH_KEYBOARD_LL, self._keyboard_proc, module, 0)
            self._mouse_hook = w32.SetWindowsHookExW(w32.WH_MOUSE_LL, self._mouse_proc, module, 0)
            if not self._keyboard_hook or not self._mouse_hook:
                self._error = RecorderError(f"無法安裝鍵盤滑鼠勾子（錯誤碼 {ctypes.get_last_error()}）")
                return
            self._ready.set()
            msg = wintypes.MSG()
            # 低階勾子的回呼是在 GetMessage 等待時被呼叫的，所以迴圈本身什麼都不用做
            while w32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for hook in (self._keyboard_hook, self._mouse_hook):
                if hook:
                    w32.UnhookWindowsHookEx(hook)
            self._keyboard_hook = self._mouse_hook = None
            self._ready.set()

    def _now(self) -> float:
        return time.perf_counter() - self._t0

    def _is_own_window_at(self, x: int, y: int) -> bool:
        hwnd = w32.WindowFromPoint(wintypes.POINT(x, y))
        return bool(hwnd) and self._pid_of(hwnd) == self._own_pid

    def _own_window_focused(self) -> bool:
        hwnd = w32.GetForegroundWindow()
        return bool(hwnd) and self._pid_of(hwnd) == self._own_pid

    @staticmethod
    def _pid_of(hwnd: int) -> int:
        """視窗所屬的行程 ID。"""
        pid = wintypes.DWORD()
        w32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    # 以下兩個回呼由 Windows 在勾子執行緒中呼叫，必須盡快返回，而且不能丟出例外
    def _on_keyboard(self, code: int, wparam: int, lparam: int) -> int:
        """鍵盤勾子：記下按鍵事件（略過程式模擬的、以及在本程式視窗上的按鍵），一定要把事件傳下去。"""
        try:
            if code == w32.HC_ACTION and not self._paused:
                info = ctypes.cast(lparam, ctypes.POINTER(w32.KBDLLHOOKSTRUCT)).contents
                injected = bool(info.flags & w32.LLKHF_INJECTED)
                if not (injected and self.ignore_injected) and not (
                        self.ignore_own_windows and self._own_window_focused()):
                    down = wparam in (w32.WM_KEYDOWN, w32.WM_SYSKEYDOWN)
                    vk = int(info.vkCode)
                    # VK_PACKET：直接送出的 Unicode 字元，字元碼放在 scanCode
                    char = chr(info.scanCode & 0xFFFF) if vk == VK_PACKET else ""
                    self._events.append(KeyEvent(self._now(), vk, down, char))
        except Exception:  # noqa: BLE001 - 勾子回呼丟出例外會讓整台電腦的輸入異常
            pass
        return w32.CallNextHookEx(None, code, wparam, lparam)

    def _on_mouse(self, code: int, wparam: int, lparam: int) -> int:
        """滑鼠勾子：略過程式模擬的輸入，其他交給 _record_mouse，一定要把事件傳下去。"""
        try:
            if code == w32.HC_ACTION and not self._paused:
                info = ctypes.cast(lparam, ctypes.POINTER(w32.MSLLHOOKSTRUCT)).contents
                if not (info.flags & w32.LLMHF_INJECTED and self.ignore_injected):
                    self._record_mouse(wparam, info)
        except Exception:  # noqa: BLE001 - 同上
            pass
        return w32.CallNextHookEx(None, code, wparam, lparam)

    def _record_mouse(self, message: int, info: w32.MSLLHOOKSTRUCT) -> None:
        """
        把一個滑鼠訊息轉成事件記下來：移動要抽樣（每 MOVE_INTERVAL 秒最多一個），
        按下滑鼠鍵時順便要求截下附近的畫面（給「點在文字上」的判斷用）。
        """
        t = self._now()
        x, y = info.pt.x, info.pt.y
        if message == w32.WM_MOUSEMOVE:
            if t - self._last_move >= MOVE_INTERVAL:
                self._last_move = t
                self._events.append(MouseMoveEvent(t, x, y))
            return
        # 點在本程式自己的視窗上（例如「停止錄製」按鈕）：不記錄
        if self.ignore_own_windows and self._is_own_window_at(x, y):
            return
        if message in _BUTTON_MESSAGES:
            button, down = _BUTTON_MESSAGES[message]
            ev = MouseButtonEvent(t, button, down, x, y)
            self._events.append(ev)
            if down and self._snapshotter is not None:
                self._snapshotter.request(ev)   # 只是放進佇列，由另一個執行緒截圖
        elif message in (w32.WM_XBUTTONDOWN, w32.WM_XBUTTONUP):
            which = (info.mouseData >> 16) & 0xFFFF
            button = "x1" if which == w32.XBUTTON1 else "x2"
            self._events.append(MouseButtonEvent(t, button, message == w32.WM_XBUTTONDOWN, x, y))
        elif message in (w32.WM_MOUSEWHEEL, w32.WM_MOUSEHWHEEL):
            delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value  # 高 16 位元是有號數
            self._events.append(WheelEvent(t, delta, message == w32.WM_MOUSEHWHEEL, x, y))
