"""
視窗查找、控制與背景操作。

基本用法：
    w = Window.find(title="記事本")          # 標題包含「記事本」的第一個視窗
    w = Window.find(process="notepad.exe")   # 依執行檔名稱找
    w = Window.wait(title="登入", timeout=10) # 等待視窗出現

前景操作（會真的移動滑鼠、需要視窗在最前面）：
    w.activate()
    w.foreground_click(100, 200)             # 座標是視窗內座標

背景操作（不移動滑鼠、視窗可以被遮住；最小化時無法截圖）：
    w.click(100, 200)                        # 視窗內座標
    w.type_text("你好")
    w.press("enter")
    img = w.capture()
    pos = w.find_image("images/ok.png")      # 回傳視窗內座標，可直接 w.click(pos)

背景操作的限制請參考 docs/ARCHITECTURE.md 第 5 節。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

import numpy as np

from . import _win32 as w32
from . import image as _image
from . import mouse as _mouse
from . import runtime
from . import text_ocr as _ocr
from .config import config
from .geometry import ColorLike, Point, PointLike, Region, RegionLike
from .keycodes import is_extended, resolve_key, scan_code


class WindowError(Exception):
    """視窗操作失敗（視窗不存在、已最小化無法截圖等）。"""


# 背景滑鼠訊息：按鍵名稱 → (按下訊息, 放開訊息, 雙擊訊息, wParam 旗標)
_BG_BUTTONS: dict[str, tuple[int, int, int, int]] = {
    "left": (w32.WM_LBUTTONDOWN, w32.WM_LBUTTONUP, w32.WM_LBUTTONDBLCLK, w32.MK_LBUTTON),
    "right": (w32.WM_RBUTTONDOWN, w32.WM_RBUTTONUP, w32.WM_RBUTTONDBLCLK, w32.MK_RBUTTON),
    "middle": (w32.WM_MBUTTONDOWN, w32.WM_MBUTTONUP, w32.WM_MBUTTONDBLCLK, w32.MK_MBUTTON),
}

# Alt 鍵在視窗訊息中要用 WM_SYSKEYDOWN/WM_SYSKEYUP
_ALT_VKS = frozenset({0x12, 0xA4, 0xA5})

# MapVirtualKey 的「虛擬鍵碼 → 字元」轉換種類
_MAPVK_VK_TO_CHAR = 2

# 背景操作「按著沒放」的按鍵與滑鼠鍵，腳本結束時自動放開。
# 按鍵：{(目標 hwnd, 虛擬鍵碼)}；滑鼠：{(目標 hwnd, 放開訊息, lParam)}
_bg_held_keys: set[tuple[int, int]] = set()
_bg_held_buttons: set[tuple[int, int, int]] = set()


def _resolve_point(x: int | PointLike, y: int | None) -> Point:
    """讓座標參數可以寫成 (x, y) 兩個數字，或一個 Point／(x, y)；統一換成 Point。"""
    if y is None:
        px, py = x  # type: ignore[misc]
        return Point(int(px), int(py))
    return Point(int(x), int(y))  # type: ignore[arg-type]


def _enum_windows(parent: int | None = None) -> list[int]:
    """列舉頂層視窗（parent=None）或某視窗底下的所有子孫視窗。"""
    handles: list[int] = []

    def callback(hwnd, _lparam):
        """EnumWindows 每找到一個視窗就呼叫一次，把代碼收進清單。"""
        if hwnd:
            handles.append(hwnd)
        return True  # 回傳 True 才會繼續列舉

    cb = w32.WNDENUMPROC(callback)  # 必須保留參考，避免被垃圾回收
    if parent is None:
        w32.EnumWindows(cb, 0)
    else:
        w32.EnumChildWindows(parent, cb, 0)
    return handles


def _process_name(pid: int) -> str:
    """取得行程的執行檔名稱（例如 notepad.exe）。權限不足時回傳空字串。"""
    handle = w32.OpenProcess(w32.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if w32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        w32.CloseHandle(handle)


class Window:
    """
    代表一個視窗（或視窗中的控制項，例如按鈕、文字框）。

    send_mode：背景操作的送訊息方式。
        "post"（預設）：PostMessage，非同步，不會卡住腳本。
        "send"：SendMessageTimeout，同步，等目標處理完才繼續；部分程式只吃這種。

    注意：對同一個視窗不要在操作途中切換 send_mode。post 的訊息會排隊等待處理，
    send 的訊息會插隊先處理，混用時字元順序可能會錯亂。
    """

    __slots__ = ("hwnd", "send_mode")

    def __init__(self, hwnd: int, send_mode: str = "post"):
        """用視窗代碼（hwnd）建立物件；通常用 Window.find() 取得，不直接建立。"""
        if not hwnd:
            raise WindowError("視窗代碼（hwnd）不能是 0")
        self.hwnd = int(hwnd)
        self.send_mode = send_mode

    # -----------------------------------------------------------------------
    # 查找
    # -----------------------------------------------------------------------
    @classmethod
    def find_all(
        cls,
        title: str | None = None,
        class_name: str | None = None,
        process: str | None = None,
        pid: int | None = None,
        exact: bool = False,
        visible_only: bool = True,
    ) -> list[Window]:
        """
        找出所有符合條件的頂層視窗。條件之間是「而且」的關係，沒給的條件不檢查。

        title：視窗標題。預設為「包含」比對（不分大小寫）；exact=True 時必須完全相同。
        class_name：視窗類別名稱，完全比對（不分大小寫）。可用 inspect 工具查詢。
        process：執行檔名稱，例如 "notepad.exe" 或 "notepad"（不分大小寫）。
        pid：行程 ID。
        visible_only：只找看得見的視窗（預設）。
        """
        want_proc = None
        if process:
            # 執行檔名稱不分大小寫，也允許省略 .exe
            want_proc = process.lower()
            if not want_proc.endswith(".exe"):
                want_proc += ".exe"

        result = []
        for hwnd in _enum_windows():
            w = cls(hwnd)
            if visible_only and not w.is_visible:
                continue
            if title is not None:
                t = w.title
                if exact:
                    if t != title:
                        continue
                elif title.lower() not in t.lower():
                    continue
            if class_name is not None and w.class_name.lower() != class_name.lower():
                continue
            if pid is not None and w.pid != pid:
                continue
            if want_proc is not None and w.process_name.lower() != want_proc:
                continue
            result.append(w)
        return result

    @classmethod
    def find(cls, title: str | None = None, class_name: str | None = None,
             process: str | None = None, pid: int | None = None,
             exact: bool = False, visible_only: bool = True) -> Window | None:
        """找出第一個符合條件的視窗，找不到回傳 None。參數同 find_all。"""
        runtime.checkpoint()
        found = cls.find_all(title, class_name, process, pid, exact, visible_only)
        return found[0] if found else None

    @classmethod
    def wait(cls, title: str | None = None, class_name: str | None = None,
             process: str | None = None, pid: int | None = None,
             exact: bool = False, timeout: float = 10.0, interval: float = 0.2) -> Window | None:
        """等待符合條件的視窗出現。超過 timeout 秒仍未出現則回傳 None；timeout <= 0 代表一直等。"""
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            w = cls.find(title, class_name, process, pid, exact)
            if w is not None:
                return w
            if deadline is not None and time.monotonic() >= deadline:
                return None
            runtime.sleep(interval)

    @classmethod
    def foreground(cls) -> Window | None:
        """目前在最前面（有焦點）的視窗。"""
        hwnd = w32.GetForegroundWindow()
        return cls(hwnd) if hwnd else None

    @classmethod
    def from_point(cls, x: int | PointLike, y: int | None = None, root: bool = True) -> Window | None:
        """
        螢幕座標 (x, y) 底下的視窗。
        root=True 回傳最外層的頂層視窗；False 回傳最深層的控制項。
        """
        p = _resolve_point(x, y)
        # WindowFromPoint 回傳的常是最深層的控制項，要頂層視窗就再往上找
        hwnd = w32.WindowFromPoint(wintypes.POINT(p.x, p.y))
        if not hwnd:
            return None
        if root:
            hwnd = w32.GetAncestor(hwnd, w32.GA_ROOT) or hwnd
        return cls(hwnd)

    # -----------------------------------------------------------------------
    # 子視窗（控制項）
    # -----------------------------------------------------------------------
    def children(self, class_name: str | None = None, title: str | None = None,
                 exact: bool = False) -> list[Window]:
        """列出所有子孫控制項，可用類別名稱或文字篩選（規則同 find_all）。"""
        result = []
        for hwnd in _enum_windows(self.hwnd):
            w = Window(hwnd, self.send_mode)
            if class_name is not None and w.class_name.lower() != class_name.lower():
                continue
            if title is not None:
                t = w.title
                if exact:
                    if t != title:
                        continue
                elif title.lower() not in t.lower():
                    continue
            result.append(w)
        return result

    def find_child(self, class_name: str | None = None, title: str | None = None,
                   exact: bool = False) -> Window | None:
        """找出第一個符合條件的子控制項，例如 w.find_child(class_name="Edit")。"""
        found = self.children(class_name, title, exact)
        return found[0] if found else None

    @property
    def parent(self) -> Window | None:
        """上一層視窗；頂層視窗回傳 None。"""
        hwnd = w32.GetAncestor(self.hwnd, w32.GA_PARENT)
        # 頂層視窗的「上一層」是桌面，那不算父視窗
        if not hwnd or hwnd == w32.GetDesktopWindow():
            return None
        return Window(hwnd, self.send_mode)

    @property
    def root(self) -> Window:
        """最外層的頂層視窗（自己就是頂層時回傳自己）。"""
        hwnd = w32.GetAncestor(self.hwnd, w32.GA_ROOT)
        return Window(hwnd, self.send_mode) if hwnd else self

    # -----------------------------------------------------------------------
    # 屬性
    # -----------------------------------------------------------------------
    @property
    def title(self) -> str:
        """視窗標題。"""
        length = w32.GetWindowTextLengthW(self.hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        w32.GetWindowTextW(self.hwnd, buf, length + 1)
        return buf.value

    @property
    def class_name(self) -> str:
        """視窗類別名稱。"""
        buf = ctypes.create_unicode_buffer(256)
        w32.GetClassNameW(self.hwnd, buf, 256)
        return buf.value

    @property
    def pid(self) -> int:
        """所屬行程 ID。"""
        pid = wintypes.DWORD()
        w32.GetWindowThreadProcessId(self.hwnd, ctypes.byref(pid))
        return pid.value

    @property
    def thread_id(self) -> int:
        """建立這個視窗的執行緒 ID。"""
        return w32.GetWindowThreadProcessId(self.hwnd, None)

    @property
    def process_name(self) -> str:
        """所屬行程的執行檔名稱，例如 "notepad.exe"。"""
        return _process_name(self.pid)

    @property
    def exists(self) -> bool:
        """視窗是否還存在（被關閉後會變成 False）。"""
        return bool(w32.IsWindow(self.hwnd))

    @property
    def is_visible(self) -> bool:
        """視窗是否「顯示中」（被其他視窗遮住、移到螢幕外也算顯示中）。"""
        return bool(w32.IsWindowVisible(self.hwnd))

    @property
    def is_minimized(self) -> bool:
        """是否最小化。最小化的視窗無法截圖，背景找圖、找字前要先還原。"""
        return bool(w32.IsIconic(self.hwnd))

    @property
    def is_maximized(self) -> bool:
        """是否最大化。"""
        return bool(w32.IsZoomed(self.hwnd))

    @property
    def is_enabled(self) -> bool:
        """是否可以操作（灰色、停用的按鈕是 False）。"""
        return bool(w32.IsWindowEnabled(self.hwnd))

    @property
    def is_foreground(self) -> bool:
        """是否是目前在最前面、有焦點的視窗。"""
        return w32.GetForegroundWindow() == self.hwnd

    @property
    def rect(self) -> Region:
        """整個視窗（含標題列、邊框）在螢幕上的範圍。"""
        r = wintypes.RECT()
        if not w32.GetWindowRect(self.hwnd, ctypes.byref(r)):
            raise WindowError(f"無法取得視窗範圍（視窗可能已關閉）：{self!r}")
        return Region(r.left, r.top, r.right - r.left, r.bottom - r.top)

    @property
    def client_size(self) -> tuple[int, int]:
        """視窗內容區（不含標題列、邊框）的 (寬, 高)。"""
        r = wintypes.RECT()
        if not w32.GetClientRect(self.hwnd, ctypes.byref(r)):
            raise WindowError(f"無法取得視窗內容區大小（視窗可能已關閉）：{self!r}")
        return r.right, r.bottom

    @property
    def client_region(self) -> Region:
        """視窗內容區在螢幕上的範圍。"""
        w, h = self.client_size
        origin = self.client_to_screen(0, 0)
        return Region(origin.x, origin.y, w, h)

    # -----------------------------------------------------------------------
    # 座標轉換
    # -----------------------------------------------------------------------
    def client_to_screen(self, x: int | PointLike, y: int | None = None) -> Point:
        """視窗內座標 → 螢幕座標。"""
        p = _resolve_point(x, y)
        pt = wintypes.POINT(p.x, p.y)
        w32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return Point(pt.x, pt.y)

    def screen_to_client(self, x: int | PointLike, y: int | None = None) -> Point:
        """螢幕座標 → 視窗內座標。"""
        p = _resolve_point(x, y)
        pt = wintypes.POINT(p.x, p.y)
        w32.ScreenToClient(self.hwnd, ctypes.byref(pt))
        return Point(pt.x, pt.y)

    # -----------------------------------------------------------------------
    # 視窗控制
    # -----------------------------------------------------------------------
    def activate(self, timeout: float = 1.0) -> bool:
        """
        把視窗帶到最前面並取得焦點。成功回傳 True。

        Windows 會阻擋背景程式搶焦點，所以這裡暫時把我們的執行緒「掛」到目前前景
        視窗的執行緒上（AttachThreadInput），讓系統允許切換。
        """
        runtime.checkpoint()
        if self.is_minimized:
            w32.ShowWindow(self.hwnd, w32.SW_RESTORE)
        fg = w32.GetForegroundWindow()
        if fg == self.hwnd:
            return True
        current = w32.GetCurrentThreadId()
        # 目前前景視窗所屬的執行緒；跟它「連線」後，Windows 才允許我們切換前景視窗
        fg_thread = w32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(fg_thread and fg_thread != current
                        and w32.AttachThreadInput(current, fg_thread, True))
        try:
            w32.BringWindowToTop(self.hwnd)
            w32.SetForegroundWindow(self.hwnd)
        finally:
            if attached:
                w32.AttachThreadInput(current, fg_thread, False)
        # 等待切換完成
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if w32.GetForegroundWindow() == self.hwnd:
                return True
            time.sleep(0.02)
        return False

    def minimize(self) -> None:
        """最小化視窗。"""
        w32.ShowWindow(self.hwnd, w32.SW_MINIMIZE)

    def maximize(self) -> None:
        """最大化視窗。"""
        w32.ShowWindow(self.hwnd, w32.SW_MAXIMIZE)

    def restore(self) -> None:
        """從最小化或最大化還原。"""
        w32.ShowWindow(self.hwnd, w32.SW_RESTORE)

    def show(self) -> None:
        """顯示被隱藏（hide）的視窗。"""
        w32.ShowWindow(self.hwnd, w32.SW_SHOW)

    def hide(self) -> None:
        """隱藏視窗（工作列上也會消失，之後可以用 show 叫回來）。"""
        w32.ShowWindow(self.hwnd, w32.SW_HIDE)

    def close(self) -> None:
        """要求視窗關閉（等同按右上角的 X，程式可能會跳出「是否儲存」）。"""
        w32.PostMessageW(self.hwnd, w32.WM_CLOSE, 0, 0)

    def move_to(self, x: int, y: int) -> None:
        """把視窗左上角移到螢幕座標 (x, y)，大小不變。"""
        r = self.rect
        w32.MoveWindow(self.hwnd, x, y, r.width, r.height, True)

    def resize(self, width: int, height: int) -> None:
        """改變視窗大小（含邊框），位置不變。"""
        r = self.rect
        w32.MoveWindow(self.hwnd, r.left, r.top, width, height, True)

    # -----------------------------------------------------------------------
    # 文字（適用於文字框、按鈕等標準控制項）
    # -----------------------------------------------------------------------
    @property
    def text(self) -> str:
        """
        讀取控制項的文字內容（例如記事本文字框裡的全部文字）。
        跟 title 不同：title 讀不到其他程式控制項的內容，text 可以。
        """
        result = w32.DWORD_PTR()
        if not w32.SendMessageTimeoutW(self.hwnd, w32.WM_GETTEXTLENGTH, 0, 0,
                                       w32.SMTO_ABORTIFHUNG, config.send_timeout_ms,
                                       ctypes.byref(result)):
            raise WindowError(f"讀取文字逾時（目標程式沒有回應）：{self!r}")
        length = result.value
        buf = ctypes.create_unicode_buffer(length + 1)
        # 先問長度、再準備剛好夠大的緩衝區讀文字；用 Timeout 版本，目標程式當掉時不會卡住腳本
        w32.SendMessageTimeoutW(self.hwnd, w32.WM_GETTEXT, length + 1, ctypes.addressof(buf),
                                w32.SMTO_ABORTIFHUNG, config.send_timeout_ms, ctypes.byref(result))
        return buf.value

    def set_text(self, text: str) -> None:
        """直接設定控制項的文字內容（會取代原本的全部文字）。"""
        runtime.checkpoint()
        buf = ctypes.create_unicode_buffer(text)
        result = w32.DWORD_PTR()
        w32.SendMessageTimeoutW(self.hwnd, w32.WM_SETTEXT, 0, ctypes.addressof(buf),
                                w32.SMTO_ABORTIFHUNG, config.send_timeout_ms, ctypes.byref(result))

    # -----------------------------------------------------------------------
    # 背景操作：底層
    # -----------------------------------------------------------------------
    def _message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        """依 send_mode 送出視窗訊息。"""
        if self.send_mode == "send":
            result = w32.DWORD_PTR()
            w32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, w32.SMTO_ABORTIFHUNG,
                                    config.send_timeout_ms, ctypes.byref(result))
        elif self.send_mode == "post":
            if not w32.PostMessageW(hwnd, msg, wparam, lparam):
                raise WindowError(f"送出訊息失敗（視窗可能已關閉）：{self!r}")
        else:
            raise ValueError(f"send_mode 只能是 'post' 或 'send'：{self.send_mode!r}")

    def _release_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        """
        送出「放開」類的訊息（按鍵放開、滑鼠鍵放開）。

        按下的動作常常會讓目標關閉，例如在對話框按 Enter、點「確定」按鈕。
        這時視窗已經不存在，放開訊息送不出去是正常的，不應該當成錯誤讓腳本中斷。
        """
        if not w32.IsWindow(hwnd):
            return
        try:
            self._message(hwnd, msg, wparam, lparam)
        except WindowError:
            if w32.IsWindow(hwnd):
                raise  # 視窗還在卻送不出去：是真正的錯誤

    def _target_at(self, x: int, y: int) -> tuple[int, int, int]:
        """
        找出視窗內座標 (x, y) 底下最深層的子控制項，並把座標換算成該控制項的座標。
        滑鼠訊息必須送給真正在那個位置的控制項，否則按鈕之類的不會有反應。
        回傳 (控制項 hwnd, 控制項內 x, 控制項內 y)。
        """
        hwnd = self.hwnd
        pt = wintypes.POINT(x, y)
        flags = w32.CWP_SKIPINVISIBLE | w32.CWP_SKIPTRANSPARENT
        for _ in range(32):  # 防止異常的視窗結構造成無窮迴圈
            child = w32.ChildWindowFromPointEx(hwnd, pt, flags)
            if not child or child == hwnd:
                break
            # 座標從 hwnd 的內容區座標換算成 child 的內容區座標
            w32.ClientToScreen(hwnd, ctypes.byref(pt))
            w32.ScreenToClient(child, ctypes.byref(pt))
            hwnd = child
        return hwnd, pt.x, pt.y

    def _key_target(self) -> int:
        """
        找出背景鍵盤訊息應該送給哪個控制項：
        目標執行緒目前有焦點的控制項（例如記事本的文字框），而且必須屬於這個視窗；
        找不到就送給視窗本身。
        """
        info = w32.GUITHREADINFO(cbSize=ctypes.sizeof(w32.GUITHREADINFO))
        if w32.GetGUIThreadInfo(self.thread_id, ctypes.byref(info)) and info.hwndFocus:
            focus = info.hwndFocus
            if focus == self.hwnd or w32.IsChild(self.hwnd, focus):
                return focus
        return self.hwnd

    @staticmethod
    def _key_lparam(vk: int, up: bool) -> int:
        """
        組出 WM_KEYDOWN/WM_KEYUP 的 lParam：
        位元 0-15 重複次數、16-23 掃描碼、24 延伸鍵、30 先前狀態、31 放開。
        """
        lparam = 1 | (scan_code(vk) << 16)
        if is_extended(vk):
            lparam |= 1 << 24
        if up:
            lparam |= (1 << 30) | (1 << 31)
        return lparam

    def _bg_key(self, target: int, vk: int, up: bool) -> None:
        """
        對控制項 target 送一個按鍵的按下或放開訊息。

        Alt 鍵要用 WM_SYSKEYDOWN／WM_SYSKEYUP，其他鍵用 WM_KEYDOWN／WM_KEYUP；
        放開訊息走 _release_message，按下的鍵讓視窗關閉時不會誤報錯誤。
        """
        if vk in _ALT_VKS:
            msg = w32.WM_SYSKEYUP if up else w32.WM_SYSKEYDOWN
        else:
            msg = w32.WM_KEYUP if up else w32.WM_KEYDOWN
        if up:
            self._release_message(target, msg, vk, self._key_lparam(vk, up))
        else:
            self._message(target, msg, vk, self._key_lparam(vk, up))

    # -----------------------------------------------------------------------
    # 背景操作：滑鼠（座標都是視窗內座標）
    # -----------------------------------------------------------------------
    def click(self, x: int | PointLike, y: int | None = None,
              button: str = "left", clicks: int = 1) -> None:
        """在背景點擊視窗內座標 (x, y)，不會移動真正的滑鼠。"""
        runtime.checkpoint()
        p = _resolve_point(x, y)
        try:
            down, up, dbl, mk = _BG_BUTTONS[button.lower()]
        except KeyError:
            raise ValueError(f"背景點擊只支援 left/right/middle：{button!r}") from None
        target, cx, cy = self._target_at(p.x, p.y)
        lparam = w32.make_lparam(cx, cy)
        # 視窗類別有 CS_DBLCLKS 樣式時，第二下要送「雙擊」訊息才會被當成雙擊
        supports_dbl = bool(w32.GetClassLongPtrW(target, w32.GCL_STYLE) & w32.CS_DBLCLKS)
        # 先送一個「滑鼠移到這裡」：有些按鈕要先收到移入，才會處理之後的按下
        self._message(target, w32.WM_MOUSEMOVE, 0, lparam)
        for i in range(clicks):
            # 第 2、4…下（i 是奇數）送雙擊訊息，跟真的雙擊時 Windows 送的順序一樣
            msg = dbl if (i % 2 == 1 and supports_dbl) else down
            self._message(target, msg, mk, lparam)
            runtime.sleep(config.click_delay)
            self._release_message(target, up, 0, lparam)
            if i < clicks - 1:
                runtime.sleep(config.double_click_interval)

    def double_click(self, x: int | PointLike, y: int | None = None, button: str = "left") -> None:
        """背景雙擊。"""
        self.click(x, y, button=button, clicks=2)

    def right_click(self, x: int | PointLike, y: int | None = None) -> None:
        """背景點擊右鍵。"""
        self.click(x, y, button="right")

    def mouse_down(self, x: int | PointLike, y: int | None = None, button: str = "left") -> None:
        """背景按下滑鼠鍵（搭配 mouse_move、mouse_up 可以做背景拖曳）。"""
        runtime.checkpoint()
        p = _resolve_point(x, y)
        down, up, _, mk = _BG_BUTTONS[button.lower()]
        target, cx, cy = self._target_at(p.x, p.y)
        lparam = w32.make_lparam(cx, cy)
        self._message(target, down, mk, lparam)
        _bg_held_buttons.add((target, up, lparam))

    def mouse_up(self, x: int | PointLike, y: int | None = None, button: str = "left") -> None:
        """背景放開滑鼠鍵。"""
        p = _resolve_point(x, y)
        _, up, _, _ = _BG_BUTTONS[button.lower()]
        target, cx, cy = self._target_at(p.x, p.y)
        self._release_message(target, up, 0, w32.make_lparam(cx, cy))
        # 放開時座標可能和按下時不同（拖曳），所以只比對視窗與按鍵種類
        for held in [h for h in _bg_held_buttons if h[0] == target and h[1] == up]:
            _bg_held_buttons.discard(held)

    def mouse_move(self, x: int | PointLike, y: int | None = None, button: str | None = None) -> None:
        """背景移動滑鼠。button 指定時代表「按著該鍵移動」（拖曳中）。"""
        runtime.checkpoint()
        p = _resolve_point(x, y)
        # wParam 標示哪些滑鼠鍵按著；拖曳中要帶上，目標程式才知道是在拖
        mk = _BG_BUTTONS[button.lower()][3] if button else 0
        target, cx, cy = self._target_at(p.x, p.y)
        self._message(target, w32.WM_MOUSEMOVE, mk, w32.make_lparam(cx, cy))

    def scroll(self, clicks: int, x: int | PointLike | None = None, y: int | None = None) -> None:
        """背景捲動滾輪。clicks 正數往上、負數往下。不給座標時在視窗中央捲動。"""
        runtime.checkpoint()
        if x is None:
            w, h = self.client_size
            p = Point(w // 2, h // 2)
        else:
            p = _resolve_point(x, y)
        target, _, _ = self._target_at(p.x, p.y)
        # WM_MOUSEWHEEL 的座標規定是螢幕座標；捲動量放在 wParam 高 16 位元
        screen = self.client_to_screen(p)
        wparam = ((int(clicks) * w32.WHEEL_DELTA) & 0xFFFF) << 16
        self._message(target, w32.WM_MOUSEWHEEL, wparam, w32.make_lparam(screen.x, screen.y))

    # -----------------------------------------------------------------------
    # 背景操作：鍵盤
    # -----------------------------------------------------------------------
    def key_down(self, key: str | int) -> None:
        """背景按下按鍵。"""
        runtime.checkpoint()
        target, vk = self._key_target(), resolve_key(key).vk
        self._bg_key(target, vk, up=False)
        _bg_held_keys.add((target, vk))

    def key_up(self, key: str | int) -> None:
        """背景放開按鍵。"""
        target, vk = self._key_target(), resolve_key(key).vk
        self._bg_key(target, vk, up=True)
        _bg_held_keys.discard((target, vk))

    def press(self, key: str | int, times: int = 1, interval: float = 0.05) -> None:
        """
        背景按鍵（按下再放開）。

        post 模式下，目標程式會自己把按鍵轉成字元（TranslateMessage）；
        send 模式不會經過這個轉換，所以這裡會額外補送 WM_CHAR。

        需要 Shift 的單一字元（大寫字母、"!"、"@" 等）：背景訊息無法讓目標程式認為
        Shift 按著，所以改成直接送出該字元（等同 type_text），結果才會正確。
        """
        spec = resolve_key(key)
        if spec.shift and isinstance(key, str) and len(key) == 1:
            for i in range(times):
                self.type_text(key, interval=0)
                if i < times - 1:
                    runtime.sleep(interval)
            return
        vk = spec.vk
        target = self._key_target()
        # 這個鍵對應的字元（例如 A 鍵 → 'A'，Enter → '\r'），沒有字元的鍵（F1、方向鍵）是 0
        char = w32.MapVirtualKeyW(vk, _MAPVK_VK_TO_CHAR) & 0xFFFF
        for i in range(times):
            runtime.checkpoint()
            self._bg_key(target, vk, up=False)
            if self.send_mode == "send" and char and vk not in _ALT_VKS:
                # MapVirtualKey 回傳的英文字母是大寫，沒按 Shift 時要轉成小寫
                ch = chr(char).lower() if chr(char).isalpha() else chr(char)
                self._message(target, w32.WM_CHAR, ord(ch), self._key_lparam(vk, up=False))
            runtime.sleep(config.key_delay)
            self._bg_key(target, vk, up=True)
            if i < times - 1:
                runtime.sleep(interval)

    def hotkey(self, *keys: str | int) -> None:
        """
        背景組合鍵。注意：多數程式用 GetKeyState 判斷 Ctrl/Shift/Alt 是否按著，
        而背景訊息無法改變它，所以背景組合鍵常常沒有作用。需要時請改用前景的 hotkey()。
        """
        vks = [resolve_key(k).vk for k in keys]
        target = self._key_target()
        runtime.checkpoint()
        for vk in vks:
            self._bg_key(target, vk, up=False)
            runtime.sleep(config.key_delay)
        # 反向放開：先放 C 再放 Ctrl，跟人按組合鍵的順序一樣
        for vk in reversed(vks):
            self._bg_key(target, vk, up=True)

    def type_text(self, text: str, interval: float | None = None) -> None:
        """
        背景輸入文字（WM_CHAR），支援中文與表情符號。
        換行（\\n）送出 \\r 字元，Tab 送出 \\t 字元。
        """
        interval = config.type_interval if interval is None else interval
        target = self._key_target()
        for ch in text:
            runtime.checkpoint()
            if ch == "\r":
                continue
            if ch == "\n":
                ch = "\r"
            encoded = ch.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i:i + 2], "little")
                # lParam = 1 代表重複次數 1；超過 U+FFFF 的字（表情符號）會拆成兩個 UTF-16 單位分別送出
                self._message(target, w32.WM_CHAR, unit, 1)
            if interval > 0:
                runtime.sleep(interval)

    # -----------------------------------------------------------------------
    # 背景截圖、找圖、找色（座標都是視窗內座標）
    # -----------------------------------------------------------------------
    def capture(self, client: bool = True) -> np.ndarray:
        """
        背景截取視窗畫面（視窗被其他視窗遮住也可以），回傳 BGR 陣列。

        client=True：只截內容區（預設，座標和背景點擊的座標一致）；False：含標題列與邊框。
        最小化的視窗無法截圖，會丟出 WindowError。
        """
        runtime.checkpoint()
        if not self.exists:
            raise WindowError(f"視窗已不存在：{self!r}")
        if self.is_minimized:
            raise WindowError("視窗已最小化，無法截圖（Windows 不會繪製最小化的視窗）")

        win = self.rect
        width, height = win.width, win.height
        if width <= 0 or height <= 0:
            raise WindowError(f"視窗大小為 0，無法截圖：{self!r}")

        # GDI 截圖的標準步驟：取得視窗的繪圖環境 → 建立記憶體中的畫布 → 讓視窗畫進畫布 → 讀出像素。
        # 下面 finally 依相反順序釋放，否則每截一次就漏一些系統資源
        hdc = w32.GetDC(self.hwnd)
        memdc = w32.CreateCompatibleDC(hdc)
        bitmap = w32.CreateCompatibleBitmap(hdc, width, height)
        old = w32.SelectObject(memdc, bitmap)
        try:
            # 截取整個視窗。PW_RENDERFULLCONTENT 讓 Chrome 等硬體加速的視窗也能截到內容。
            # 不使用 PW_CLIENTONLY：它和 PW_RENDERFULLCONTENT 併用時在部分系統上不可靠，
            # 改成截完整視窗後自己裁切內容區。
            if not w32.PrintWindow(self.hwnd, memdc, w32.PW_RENDERFULLCONTENT):
                raise WindowError(f"PrintWindow 失敗：{self!r}")
            bmi = w32.BITMAPINFO()
            hdr = bmi.bmiHeader
            hdr.biSize = ctypes.sizeof(w32.BITMAPINFOHEADER)
            hdr.biWidth = width
            hdr.biHeight = -height  # 負數 = 由上而下排列，跟 numpy 的列順序一致
            hdr.biPlanes = 1
            hdr.biBitCount = 32
            hdr.biCompression = w32.BI_RGB
            # 直接讓 GetDIBits 把像素寫進 numpy 陣列的記憶體，不用再複製一次（每個像素 B、G、R、保留 共 4 bytes）
            buf = np.empty((height, width, 4), dtype=np.uint8)
            rows = w32.GetDIBits(memdc, bitmap, 0, height, buf.ctypes.data,
                                 ctypes.byref(bmi), w32.DIB_RGB_COLORS)
            if rows != height:
                raise WindowError("讀取截圖資料失敗")
        finally:
            w32.SelectObject(memdc, old)
            w32.DeleteObject(bitmap)
            w32.DeleteDC(memdc)
            w32.ReleaseDC(self.hwnd, hdc)

        # 去掉第 4 個位元組，只留 BGR
        img = buf[:, :, :3]
        if client:
            # 內容區在整個視窗截圖中的位置 = 內容區螢幕座標 - 視窗螢幕座標
            cr = self.client_region
            ox, oy = cr.left - win.left, cr.top - win.top
            img = img[oy:oy + cr.height, ox:ox + cr.width]
        return np.ascontiguousarray(img)

    def pixel(self, x: int | PointLike, y: int | None = None) -> tuple[int, int, int]:
        """背景取得視窗內座標的顏色，回傳 (r, g, b)。每次都會重新截圖，大量取色時請先 capture()。"""
        p = _resolve_point(x, y)
        b, g, r = (int(v) for v in self.capture()[p.y, p.x])
        return r, g, b

    def find_image(self, template: _image.TemplateLike, region: RegionLike | None = None,
                   confidence: float | None = None, grayscale: bool = False) -> Point | None:
        """在視窗畫面中找圖（背景），回傳視窗內座標，可以直接傳給 w.click()。"""
        return _image.find_image(template, region, confidence, grayscale, source=self.capture())

    def find_all_images(self, template: _image.TemplateLike, region: RegionLike | None = None,
                        confidence: float | None = None, grayscale: bool = False,
                        max_results: int = 100) -> list[Point]:
        """在視窗畫面中找出所有相符的圖（背景），回傳視窗內座標清單。"""
        return _image.find_all_images(template, region, confidence, grayscale,
                                      source=self.capture(), max_results=max_results)

    def wait_image(self, template: _image.TemplateLike, timeout: float = 10.0,
                   interval: float = 0.2, region: RegionLike | None = None,
                   confidence: float | None = None, grayscale: bool = False) -> Point | None:
        """等待圖片出現在視窗畫面中（背景），回傳視窗內座標；超時回傳 None。"""
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            pos = self.find_image(template, region, confidence, grayscale)
            if pos is not None:
                return pos
            if deadline is not None and time.monotonic() >= deadline:
                return None
            runtime.sleep(interval)

    def find_color(self, color: ColorLike, region: RegionLike | None = None,
                   tolerance: int = 0) -> Point | None:
        """在視窗畫面中找色（背景），回傳視窗內座標。"""
        return _image.find_color(color, region, tolerance, source=self.capture())

    # -----------------------------------------------------------------------
    # 文字辨識（背景）：在視窗截圖上辨識，座標都是視窗內座標，可以直接傳給 w.click()
    # -----------------------------------------------------------------------
    def ocr(self, region: RegionLike | None = None, min_score: float | None = None) -> list[_ocr.TextResult]:
        """辨識視窗畫面中的所有文字（背景），依閱讀順序回傳每一行。region 是視窗內座標。"""
        return _ocr.ocr(region, min_score, source=self.capture())

    def read_text(self, region: RegionLike | None = None, min_score: float | None = None) -> str:
        """讀出視窗畫面中的文字（背景）。視窗被其他視窗遮住也可以讀。"""
        return _ocr.read_text(region, min_score, source=self.capture())

    def find_text(self, text: str, region: RegionLike | None = None, exact: bool = False,
                  regex: bool = False, ignore_case: bool = False,
                  min_score: float | None = None, *, fuzzy: bool | float = False) -> _ocr.TextResult | None:
        """在視窗畫面中找文字（背景），回傳視窗內座標的結果，可以直接傳給 w.click()。"""
        return _ocr.find_text(text, region, exact, regex, ignore_case, min_score, source=self.capture(), fuzzy=fuzzy)

    def find_all_text(self, text: str, region: RegionLike | None = None, exact: bool = False,
                      regex: bool = False, ignore_case: bool = False,
                      min_score: float | None = None, *, fuzzy: bool | float = False) -> list[_ocr.TextResult]:
        """在視窗畫面中找出所有符合的文字（背景）。"""
        return _ocr.find_all_text(text, region, exact, regex, ignore_case, min_score, source=self.capture(),
                                  fuzzy=fuzzy)

    def click_text(self, text: str, region: RegionLike | None = None, button: str = "left",
                   clicks: int = 1, exact: bool = False, regex: bool = False,
                   ignore_case: bool = False, min_score: float | None = None, *,
                   fuzzy: bool | float = False) -> _ocr.TextResult | None:
        """在視窗中找到文字就背景點擊它，回傳找到的結果；找不到時不點，回傳 None。"""
        found = self.find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy)
        if found is not None:
            self.click(found.center, button=button, clicks=clicks)
        return found

    def wait_text(self, text: str, timeout: float = 10.0, interval: float = 0.5,
                  region: RegionLike | None = None, exact: bool = False, regex: bool = False,
                  ignore_case: bool = False, min_score: float | None = None, *,
                  fuzzy: bool | float = False) -> _ocr.TextResult | None:
        """等待文字出現在視窗畫面中（背景）；超時回傳 None。timeout 為 0 或負數時一直等。"""
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            found = self.find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy)
            if found is not None:
                return found
            if deadline is not None and time.monotonic() >= deadline:
                return None
            runtime.sleep(interval)

    def wait_text_gone(self, text: str, timeout: float = 10.0, interval: float = 0.5,
                       region: RegionLike | None = None, exact: bool = False, regex: bool = False,
                       ignore_case: bool = False, min_score: float | None = None, *,
                       fuzzy: bool | float = False) -> bool:
        """等待文字從視窗畫面中消失（背景）。消失回傳 True，超時仍在回傳 False。"""
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            if self.find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy) is None:
                return True
            if deadline is not None and time.monotonic() >= deadline:
                return False
            runtime.sleep(interval)

    def read_number(self, region: RegionLike | None = None,
                    min_score: float | None = None) -> int | float | None:
        """讀出視窗畫面中的第一個數字（背景）；沒有數字時回傳 None。"""
        return _ocr.read_number(region, min_score, source=self.capture())

    def read_numbers(self, region: RegionLike | None = None,
                     min_score: float | None = None) -> list[int | float]:
        """讀出視窗畫面中所有的數字（背景）。"""
        return _ocr.read_numbers(region, min_score, source=self.capture())

    # -----------------------------------------------------------------------
    # 前景操作的便利方法（座標是視窗內座標，但會真的移動滑鼠）
    # -----------------------------------------------------------------------
    def foreground_click(self, x: int | PointLike, y: int | None = None,
                         button: str = "left", clicks: int = 1) -> None:
        """把視窗內座標換算成螢幕座標後，用真正的滑鼠點擊。適合背景點擊無效的程式。"""
        _mouse.click(self.client_to_screen(x, y), button=button, clicks=clicks)

    # -----------------------------------------------------------------------
    # 其他
    # -----------------------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        """兩個 Window 物件代表同一個視窗（hwnd 相同）就視為相等。"""
        return isinstance(other, Window) and other.hwnd == self.hwnd

    def __hash__(self) -> int:
        return hash(self.hwnd)

    def __repr__(self) -> str:
        """除錯時顯示的文字：視窗代碼、標題與類別名稱。"""
        try:
            return f"<Window hwnd=0x{self.hwnd:X} title={self.title!r} class={self.class_name!r}>"
        except Exception:  # noqa: BLE001 - repr 不能丟例外
            return f"<Window hwnd=0x{self.hwnd:X}>"


def release_all() -> None:
    """放開背景操作按著沒放的按鍵與滑鼠鍵。腳本結束時會自動呼叫。"""
    # 用 PostMessage 而不是依 send_mode：清理階段不能等待目標程式回應
    for target, vk in list(_bg_held_keys):
        msg = w32.WM_SYSKEYUP if vk in _ALT_VKS else w32.WM_KEYUP
        w32.PostMessageW(target, msg, vk, Window._key_lparam(vk, up=True))
    _bg_held_keys.clear()
    for target, up, lparam in list(_bg_held_buttons):
        w32.PostMessageW(target, up, 0, lparam)
    _bg_held_buttons.clear()


runtime.register_cleanup(release_all)


# 模組層級的便利函式
find_window = Window.find
find_windows = Window.find_all
wait_window = Window.wait
foreground_window = Window.foreground
