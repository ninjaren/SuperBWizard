"""檔案系統工具：移到資源回收筒、檔名檢查。"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

# Windows 檔名不能使用的字元，以及保留名稱
_INVALID_CHARS = set('\\/:*?"<>|')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def validate_name(name: str) -> str | None:
    """
    檢查名稱能不能當作資料夾名稱。可以回傳 None，不行則回傳原因（給使用者看）。
    """
    if not name or not name.strip():
        return "名稱不能是空白"
    if name != name.strip():
        return "名稱前後不能有空白"
    bad = sorted(set(name) & _INVALID_CHARS)
    if bad:
        return f"名稱不能包含這些字元：{' '.join(bad)}"
    if name.endswith("."):
        return "名稱不能以句點結尾"
    if name.split(".")[0].upper() in _RESERVED:
        return f"「{name}」是 Windows 的保留名稱"
    return None


class _SHFILEOPSTRUCTW(ctypes.Structure):
    """SHFileOperationW 的參數結構：說明要做什麼操作（刪除）、對哪些檔案、要不要顯示對話框。"""
    # 32 位元 Windows 的這個結構是 1 byte 對齊（shellapi.h 的 pshpack1），64 位元則是預設對齊
    _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


_FO_DELETE = 0x0003
_FOF_SILENT = 0x0004          # 不顯示進度視窗
_FOF_NOCONFIRMATION = 0x0010  # 不再詢問（確認由我們的介面負責）
_FOF_ALLOWUNDO = 0x0040       # 移到資源回收筒，而不是永久刪除
_FOF_NOERRORUI = 0x0400       # 錯誤不跳視窗，改由回傳值告知


def send_to_recycle_bin(path: str | Path) -> None:
    """把檔案或資料夾移到資源回收筒（可以從回收筒還原）。失敗時丟出 OSError。"""
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"找不到：{p}")
    if sys.platform != "win32":
        raise OSError("目前只支援 Windows 的資源回收筒")
    op = _SHFILEOPSTRUCTW()
    op.wFunc = _FO_DELETE
    # pFrom 必須以「兩個」\0 結尾（可以一次列多個路徑）
    op.pFrom = str(p) + "\0"
    op.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        raise OSError(f"無法移到資源回收筒（錯誤碼 {result}）：{p}")
    if p.exists():
        raise OSError(f"移到資源回收筒失敗，檔案仍然存在：{p}")
