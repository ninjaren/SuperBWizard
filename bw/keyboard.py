"""
前景鍵盤操作（SendInput）。

按鍵會送到「目前有焦點的視窗」。要對特定視窗在背景送鍵，請用 Window 物件的方法。
"""

from __future__ import annotations

import contextlib
import ctypes

from . import _win32 as w32
from . import runtime
from .config import config
from .keycodes import VK_SHIFT, KeySpec, is_extended, resolve_key, scan_code

# 腳本目前「按著沒放」的按鍵（虛擬鍵碼），腳本結束時會自動放開
_held_keys: set[int] = set()


# ---------------------------------------------------------------------------
# 底層：送出鍵盤事件
# ---------------------------------------------------------------------------
def _send_inputs(inputs: list[w32.INPUT]) -> None:
    """一次送出多個輸入事件（同一批事件不會被其他輸入插隊）。"""
    if not inputs:
        return
    # SendInput 要的是 C 陣列：(INPUT * n) 建立陣列型別，再把每個事件填進去
    array = (w32.INPUT * len(inputs))(*inputs)
    sent = w32.SendInput(len(inputs), array, ctypes.sizeof(w32.INPUT))
    if sent != len(inputs):
        raise OSError(ctypes.get_last_error(), "SendInput 失敗（目標程式可能以系統管理員身分執行）")


def _key_input(vk: int, up: bool) -> w32.INPUT:
    """
    建立一個按鍵事件。

    依照 config.key_mode 決定送法：
    - "vk"：送虛擬鍵碼，同時附上掃描碼。一般程式都吃這種。
    - "scancode"：只送掃描碼。用 DirectInput 讀鍵盤的遊戲只認得這種。
    """
    flags = w32.KEYEVENTF_KEYUP if up else 0
    if is_extended(vk):
        # 方向鍵、Insert、Delete、右邊的 Ctrl/Alt 等是「延伸鍵」，少了這個旗標會被當成數字鍵盤的鍵
        flags |= w32.KEYEVENTF_EXTENDEDKEY
    scan = scan_code(vk)
    if config.key_mode == "scancode":
        flags |= w32.KEYEVENTF_SCANCODE
        # 最後一個欄位 dwExtraInfo 標上 BW_INPUT_TAG，錄製器才分得出這是腳本送的
        ki = w32.KEYBDINPUT(0, scan, flags, 0, w32.BW_INPUT_TAG)
    else:
        ki = w32.KEYBDINPUT(vk, scan, flags, 0, w32.BW_INPUT_TAG)
    inp = w32.INPUT(type=w32.INPUT_KEYBOARD)
    inp.ki = ki
    return inp


def _unicode_inputs(ch_unit: int) -> list[w32.INPUT]:
    """建立一個 UTF-16 字元單位的「按下 + 放開」Unicode 事件。"""
    result = []
    for flags in (w32.KEYEVENTF_UNICODE, w32.KEYEVENTF_UNICODE | w32.KEYEVENTF_KEYUP):
        inp = w32.INPUT(type=w32.INPUT_KEYBOARD)
        inp.ki = w32.KEYBDINPUT(0, ch_unit, flags, 0, w32.BW_INPUT_TAG)
        result.append(inp)
    return result


# 哪些按鍵在按下時「由 bw 自動補按了 Shift」（例如 press("A")）。
# 放開這些鍵時才需要一併放開 Shift；如果 Shift 原本就按著（使用者或腳本按的），就不能動它。
_auto_shift_for: set[int] = set()


def _down(spec: KeySpec) -> None:
    """
    按下一個鍵。需要 Shift 的字（例如大寫 A、!）會先補按 Shift，並記下來等放開時一起放。

    GetAsyncKeyState 的最高位元（0x8000）代表「現在按著」：Shift 已經按著就不重複按，也不記錄。
    """
    if spec.shift and not (w32.GetAsyncKeyState(VK_SHIFT) & 0x8000):
        _send_inputs([_key_input(VK_SHIFT, up=False)])
        _held_keys.add(VK_SHIFT)
        _auto_shift_for.add(spec.vk)
    _send_inputs([_key_input(spec.vk, up=False)])
    _held_keys.add(spec.vk)


def _up(spec: KeySpec) -> None:
    """放開一個鍵；如果按下時有自動補按 Shift，這裡一併放開 Shift。"""
    _send_inputs([_key_input(spec.vk, up=True)])
    _held_keys.discard(spec.vk)
    if spec.vk in _auto_shift_for:
        _auto_shift_for.discard(spec.vk)
        _send_inputs([_key_input(VK_SHIFT, up=True)])
        _held_keys.discard(VK_SHIFT)


# ---------------------------------------------------------------------------
# 公開 API
# ---------------------------------------------------------------------------
def key_down(key: str | int) -> None:
    """按下按鍵不放（記得之後呼叫 key_up；腳本結束時也會自動放開）。"""
    runtime.checkpoint()
    _down(resolve_key(key))


def key_up(key: str | int) -> None:
    """放開按鍵。"""
    _up(resolve_key(key))


def press(key: str | int, times: int = 1, interval: float = 0.05) -> None:
    """
    按一下按鍵（按下再放開）。

        press("enter")
        press("down", times=5)     # 按 5 次方向鍵下
        press("F5")

    interval：多次按鍵之間的間隔秒數。
    """
    spec = resolve_key(key)
    for i in range(times):
        runtime.checkpoint()
        _down(spec)
        runtime.sleep(config.key_delay)
        _up(spec)
        if i < times - 1:
            runtime.sleep(interval)


def hotkey(*keys: str | int) -> None:
    """
    按組合鍵：依序按下所有按鍵，再反向依序放開。

        hotkey("ctrl", "c")
        hotkey("ctrl", "shift", "esc")
    """
    if not keys:
        raise ValueError("hotkey 至少需要一個按鍵")
    specs = [resolve_key(k) for k in keys]
    runtime.checkpoint()
    # 記錄已經按下的鍵，被中途停止時只放開真的按下去的
    pressed: list[KeySpec] = []
    try:
        for spec in specs:
            _down(spec)
            pressed.append(spec)
            runtime.sleep(config.key_delay)
    finally:
        # 不論中途是否被停止，都要把已按下的鍵放開，避免卡鍵
        for spec in reversed(pressed):
            _up(spec)


def _focused_window() -> int:
    """目前有鍵盤焦點的視窗（可能是別的程式裡的子控制項，例如記事本的編輯區）。"""
    info = w32.GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    if w32.GetGUIThreadInfo(0, ctypes.byref(info)) and info.hwndFocus:   # 0 = 前景執行緒
        return info.hwndFocus
    return w32.GetForegroundWindow() or 0


def _ime_control(ime_hwnd: int, command: int, value: int = 0) -> int | None:
    """對輸入法視窗送 WM_IME_CONTROL；對方沒有回應時回傳 None（不會卡住）。"""
    result = w32.DWORD_PTR()
    ok = w32.SendMessageTimeoutW(ime_hwnd, w32.WM_IME_CONTROL, command, value,
                                 w32.SMTO_ABORTIFHUNG, config.send_timeout_ms, ctypes.byref(result))
    return result.value if ok else None


@contextlib.contextmanager
def _ime_closed():
    """
    在這段期間暫時關閉「有焦點的視窗」的輸入法，結束後恢復原狀。

    為什麼需要：type_text 用 Unicode 方式送字，本來不經過輸入法。但中文輸入法（例如注音）開著時，
    全形標點（！，：）會被輸入法攔下來放進「組字區」，結果標點跑到後面的位置，
    而且接下來的 Enter 只會用來確認組字，換行就不見了。暫時關閉輸入法就不會有這個問題。

    做法：每個視窗都有一個預設的輸入法視窗（ImmGetDefaultIMEWnd），
    對它送 WM_IME_CONTROL 就能查詢／切換開關，連別的程式的視窗也有效。
    任何一步失敗都只是不切換，照常打字。
    """
    ime_hwnd = None
    try:
        focus = _focused_window()
        ime_hwnd = w32.ImmGetDefaultIMEWnd(focus) if focus else None
        if ime_hwnd and _ime_control(ime_hwnd, w32.IMC_GETOPENSTATUS) == 1:
            _ime_control(ime_hwnd, w32.IMC_SETOPENSTATUS, 0)
        else:
            ime_hwnd = None              # 輸入法本來就是關的（或沒有輸入法），結束時不用恢復
    except OSError:
        ime_hwnd = None
    try:
        yield
    finally:
        if ime_hwnd:
            with contextlib.suppress(OSError):
                _ime_control(ime_hwnd, w32.IMC_SETOPENSTATUS, 1)


def type_text(text: str, interval: float | None = None) -> None:
    """
    輸入一段文字，支援中文、日文、表情符號等任何字元。

    使用 Unicode 方式送出，不需要切換成英文輸入。
    打字期間會暫時關閉目標視窗的中文輸入法（打完自動恢復），避免全形標點被輸入法攔下。
    換行（\\n）會送 Enter 鍵，Tab（\\t）會送 Tab 鍵。

    interval：每個字元之間的間隔秒數，不指定時使用 config.type_interval。
    """
    interval = config.type_interval if interval is None else interval
    with _ime_closed():
        _type_chars(text, interval)


def _type_chars(text: str, interval: float) -> None:
    """type_text 的本體：一個字元一個字元送出。"""
    for ch in text:
        runtime.checkpoint()
        if ch == "\n":
            press("enter")
        elif ch == "\r":
            continue  # \r\n 只算一次換行
        elif ch == "\t":
            press("tab")
        else:
            # 超過 U+FFFF 的字元（例如表情符號）在 UTF-16 中是兩個單位（代理對），要分別送出
            encoded = ch.encode("utf-16-le")
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i:i + 2], "little")
                _send_inputs(_unicode_inputs(unit))
        if interval > 0:
            runtime.sleep(interval)


def is_pressed(key: str | int) -> bool:
    """檢查某個按鍵目前是否按著（包含使用者實際按的）。"""
    spec = resolve_key(key)
    return bool(w32.GetAsyncKeyState(spec.vk) & 0x8000)


def release_all() -> None:
    """放開腳本按著沒放的所有按鍵。腳本結束時會自動呼叫。"""
    # 用 list() 複製一份再走訪，迴圈裡會從 _held_keys 移除元素
    for vk in list(_held_keys):
        try:
            _send_inputs([_key_input(vk, up=True)])
        except OSError:
            pass
        _held_keys.discard(vk)
    _auto_shift_for.clear()


# 腳本結束（正常結束、出錯或被停止）時自動放開所有按鍵，避免「卡鍵」
runtime.register_cleanup(release_all)
