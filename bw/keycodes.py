"""
按鍵名稱與 Windows 虛擬鍵碼（Virtual-Key Code）的對照。

腳本中用字串表示按鍵，不分大小寫：
    press("enter")、press("F5")、hotkey("ctrl", "shift", "esc")、press("a")、press(";")

單一字元（例如 "a"、"1"、";"、"!"）會依照目前鍵盤配置查出對應的按鍵，
需要 Shift 的字元（例如 "!"、"A"）會自動加上 Shift。
"""

from __future__ import annotations

from typing import NamedTuple

from . import _win32 as w32

# ---------------------------------------------------------------------------
# 名稱 → 虛擬鍵碼
# ---------------------------------------------------------------------------
KEY_MAP: dict[str, int] = {
    # 修飾鍵（不分左右的版本，Windows 會自動處理）
    "ctrl": 0x11, "control": 0x11,
    "shift": 0x10,
    "alt": 0x12, "menu": 0x12,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C,
    # 分左右的修飾鍵
    "lctrl": 0xA2, "rctrl": 0xA3,
    "lshift": 0xA0, "rshift": 0xA1,
    "lalt": 0xA4, "ralt": 0xA5,
    # 常用功能鍵
    "enter": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "capslock": 0x14, "numlock": 0x90, "scrolllock": 0x91,
    "printscreen": 0x2C, "prtsc": 0x2C,
    "pause": 0x13,
    "apps": 0x5D, "contextmenu": 0x5D,
    # 數字鍵盤
    "multiply": 0x6A, "add": 0x6B, "separator": 0x6C,
    "subtract": 0x6D, "decimal": 0x6E, "divide": 0x6F,
    # 多媒體鍵
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "stop": 0xB2, "playpause": 0xB3,
}

# F1 ~ F24
for _i in range(1, 25):
    KEY_MAP[f"f{_i}"] = 0x6F + _i
# 數字鍵盤 0 ~ 9（"num0" ~ "num9" 與 "numpad0" ~ "numpad9" 都可以）
for _i in range(10):
    KEY_MAP[f"num{_i}"] = 0x60 + _i
    KEY_MAP[f"numpad{_i}"] = 0x60 + _i

# 延伸鍵（Extended Key）：送出時必須加上 KEYEVENTF_EXTENDEDKEY，
# 否則例如方向鍵會被當成數字鍵盤上的 2/4/6/8。
EXTENDED_KEYS: frozenset[int] = frozenset({
    0x21, 0x22, 0x23, 0x24,        # PageUp、PageDown、End、Home
    0x25, 0x26, 0x27, 0x28,        # 方向鍵
    0x2D, 0x2E,                    # Insert、Delete
    0x2C,                          # PrintScreen
    0x5B, 0x5C, 0x5D,              # 左右 Win、Apps
    0x6F,                          # 數字鍵盤的 /
    0x90,                          # NumLock
    0xA3, 0xA5,                    # 右 Ctrl、右 Alt
    0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3,  # 多媒體鍵
})

# 修飾鍵的虛擬鍵碼（停止腳本時用來檢查是否有卡住的按鍵）
MODIFIER_VKS: tuple[int, ...] = (0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5)

VK_SHIFT = 0x10


class KeySpec(NamedTuple):
    """解析後的按鍵：虛擬鍵碼，以及是否需要同時按 Shift。"""

    vk: int
    shift: bool = False


def resolve_key(key: str | int) -> KeySpec:
    """
    把按鍵名稱轉成 KeySpec。

    - 整數：直接視為虛擬鍵碼。
    - 已知名稱（不分大小寫）："enter"、"f5"、"ctrl"…
    - 單一英文字母：轉成對應按鍵。大寫字母會加上 Shift（"A" = Shift + A）。
    - 單一數字或符號：依目前鍵盤配置查詢（VkKeyScanW）。
    """
    if isinstance(key, int):
        return KeySpec(key)
    if not isinstance(key, str) or not key:
        raise ValueError(f"無效的按鍵：{key!r}")

    name = key.strip().lower()
    if name in KEY_MAP:
        return KeySpec(KEY_MAP[name])

    if len(key) == 1:
        ch = key
        # 英文字母和數字的虛擬鍵碼就是大寫 ASCII 碼，不需要查鍵盤配置
        if "a" <= ch <= "z" or "0" <= ch <= "9":
            return KeySpec(ord(ch.upper()))
        if "A" <= ch <= "Z":
            return KeySpec(ord(ch), shift=True)
        # 其他符號：交給 Windows 依目前鍵盤配置查詢
        result = w32.VkKeyScanW(ch)
        if result == -1:
            raise ValueError(f"目前的鍵盤配置打不出這個字元：{key!r}（請改用 type_text）")
        vk = result & 0xFF
        shift_state = (result >> 8) & 0xFF
        return KeySpec(vk, shift=bool(shift_state & 1))

    raise ValueError(f"不認識的按鍵名稱：{key!r}")


def is_extended(vk: int) -> bool:
    """這個虛擬鍵碼是否為延伸鍵。"""
    return vk in EXTENDED_KEYS


def scan_code(vk: int) -> int:
    """取得虛擬鍵碼對應的硬體掃描碼。"""
    return w32.MapVirtualKeyW(vk, w32.MAPVK_VK_TO_VSC)


# 熱鍵字串中的修飾鍵 → RegisterHotKey 用的旗標
_HOTKEY_MODIFIERS = {
    "ctrl": w32.MOD_CONTROL, "control": w32.MOD_CONTROL,
    "alt": w32.MOD_ALT,
    "shift": w32.MOD_SHIFT,
    "win": w32.MOD_WIN,
}


def parse_hotkey(text: str) -> tuple[int, int]:
    """
    解析熱鍵字串，回傳 (修飾鍵旗標, 虛擬鍵碼)，給 RegisterHotKey 使用。

    範例："F10"、"ctrl+F12"、"Ctrl+Shift+S"
    """
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"熱鍵格式錯誤：{text!r}")
    modifiers = 0
    for part in parts[:-1]:
        flag = _HOTKEY_MODIFIERS.get(part.lower())
        if flag is None:
            raise ValueError(f"熱鍵的修飾鍵只能是 Ctrl/Alt/Shift/Win：{text!r}")
        modifiers |= flag
    spec = resolve_key(parts[-1])
    return modifiers, spec.vk
