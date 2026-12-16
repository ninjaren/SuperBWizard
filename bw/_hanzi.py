"""
繁體字、簡體字的轉換（文字辨識使用）。

為什麼需要：辨識模型主要用簡體中文訓練，常把畫面上的繁體字認成簡體字
（實測「下載」→「下载」、「項目」→「项目」、「訂單」→「訂单」，字放大也一樣），
所以 find_text("下載") 會找不到。這裡提供兩件事：

- fold()：比對用。把繁體、簡體都換成同一個字（簡體），「下載」和「下载」就會視為相同。
- to_traditional() / to_simplified()：把辨識結果統一成繁體或簡體，給 read_text 等回傳給使用者。

對照表用 Windows 內建的 LCMapStringEx（LCMAP_SIMPLIFIED_CHINESE / LCMAP_TRADITIONAL_CHINESE）
在第一次使用時建立（約 0.01 秒），不需要額外的套件或資料檔。
只取「一個字對一個字」的對應，轉換後字串長度不變，字元位置（每個字的範圍）才能對得上。
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

_LCMAP_SIMPLIFIED_CHINESE = 0x02000000
_LCMAP_TRADITIONAL_CHINESE = 0x04000000

# 要轉換的字元範圍：中日韓統一表意文字、擴充 A 區、相容表意文字
_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))

# Windows 沒有轉換、但比對時應該視為相同的字（繁體或異體 → 簡體）。
# 只用在比對（fold），不用在轉換結果：例如「後」在繁體中文裡是正確的字，不能改掉。
_EXTRA_FOLD = {
    "後": "后", "於": "于", "乾": "干", "麼": "么", "麽": "么", "爲": "为", "衆": "众",
    "綫": "线", "峯": "峰", "牀": "床", "徵": "征", "鍾": "钟", "锺": "钟",
}

_lock = threading.Lock()
_tables: dict[str, dict[int, str]] | None = None


def _lcmap(text: str, flags: int, locale: str) -> str:
    """呼叫 LCMapStringEx 轉換整段文字；失敗時原樣回傳。"""
    func = ctypes.WinDLL("kernel32").LCMapStringEx
    func.restype = ctypes.c_int
    func.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int,
                     wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    size = len(text) + 16
    buf = ctypes.create_unicode_buffer(size)
    n = func(locale, flags, text, len(text), buf, size, None, None, None)
    return buf[:n] if n > 0 else text


# 「常用字」的編碼範圍：Big5 常用字（第一字面）、GB2312 一級字。
# 只看「編得出來」不夠：Big5 次常用字裡也有「与」這類簡體字形，那樣「与」就不會被轉成「與」。
_COMMON = {"cp950": (0xA440, 0xC67E), "gb2312": (0xB0A1, 0xD7FE)}


def _common(ch: str, codec: str) -> bool:
    """ch 是不是這種編碼裡的常用字（cp950 = 繁體常用字；gb2312 = 簡體一級字）。"""
    try:
        data = ch.encode(codec)
    except UnicodeEncodeError:
        return False
    low, high = _COMMON[codec]
    return len(data) == 2 and low <= int.from_bytes(data, "big") <= high


def _build() -> dict[str, dict[int, str]]:
    """
    建立三張對照表：fold（比對用，全部換成簡體）、trad（轉繁體）、simp（轉簡體）。

    做法：把整個漢字範圍一次丟給 Windows 轉換，再逐字比對前後差異。
    表的格式是 {原字的 Unicode 碼: 新字}，可以直接給 str.translate 使用。
    """
    # 把所有要轉換的字串成一長串，一次交給 Windows 轉，比一個字一個字呼叫快很多
    chars = "".join(chr(c) for start, end in _RANGES for c in range(start, end + 1))
    simplified = _lcmap(chars, _LCMAP_SIMPLIFIED_CHINESE, "zh-CN")
    traditional = _lcmap(chars, _LCMAP_TRADITIONAL_CHINESE, "zh-TW")
    fold: dict[int, str] = {}
    to_trad: dict[int, str] = {}
    to_simp: dict[int, str] = {}
    # 長度不同代表 Windows 做了一對多的轉換，對不上位置：整張表放棄（實測不會發生）
    if len(simplified) == len(chars):
        for a, b in zip(chars, simplified, strict=True):
            if a != b:
                fold[ord(a)] = b
                # 轉成簡體：只轉「不是常用簡體字」的字，例如「臺」→「台」；繁簡通用的字不動
                if not _common(a, "gb2312") and _common(b, "gb2312"):
                    to_simp[ord(a)] = b
    if len(traditional) == len(chars):
        for a, b in zip(chars, traditional, strict=True):
            # 轉成繁體：只轉「不是常用繁體字」的字，例如「载」→「載」、「与」→「與」。
            # 「台」「里」「后」這些在繁體中文裡也是正確的常用字，Windows 會改成「臺」「裏」，這裡不改
            if a != b and not _common(a, "cp950") and _common(b, "cp950"):
                to_trad[ord(a)] = b
    for a, b in _EXTRA_FOLD.items():
        fold[ord(a)] = b
    return {"fold": fold, "trad": to_trad, "simp": to_simp}


def _table(name: str) -> dict[int, str]:
    """
    取得指定名稱的對照表；第一次呼叫時才建立，之後都用快取。

    用「檢查 → 上鎖 → 再檢查」的寫法，多個執行緒同時第一次呼叫時只會建立一次。
    """
    global _tables
    if _tables is None:
        with _lock:
            if _tables is None:
                try:
                    _tables = _build()
                except (OSError, AttributeError):
                    _tables = {"fold": {}, "trad": {}, "simp": {}}   # 不是 Windows 或 API 不可用：不轉換
    return _tables[name]


def fold(text: str) -> str:
    """比對用：繁體、簡體換成同一個字。長度不變。"""
    return text.translate(_table("fold"))


def to_traditional(text: str) -> str:
    """把不是繁體字的簡體字換成繁體字（「下载」→「下載」）；繁簡通用的字不變。長度不變。"""
    return text.translate(_table("trad"))


def to_simplified(text: str) -> str:
    """把不是簡體字的繁體字換成簡體字（「下載」→「下载」）；繁簡通用的字不變。長度不變。"""
    return text.translate(_table("simp"))


def system_preference() -> str | None:
    """
    依 Windows 的顯示語言決定辨識結果要轉成哪一種：
    台灣、香港、澳門 → "traditional"；中國、新加坡 → "simplified"；其他語言 → None（不轉換）。
    """
    try:
        lang = ctypes.WinDLL("kernel32").GetUserDefaultUILanguage() & 0xFFFF
    except (OSError, AttributeError):
        return None
    if lang in (0x0404, 0x0C04, 0x1404, 0x7C04):
        return "traditional"
    if lang in (0x0804, 0x1004):
        return "simplified"
    return None
