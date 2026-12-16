"""
登入 Windows 時自動啟動 Button Wizard（縮在系統匣），讓「Button Wizard 開著時執行」的排程照常運作。

寫在目前使用者的登錄機碼 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run，
和一般程式的「開機自動啟動」相同：不需要系統管理員權限，也可以在「工作管理員 → 啟動」裡看到、停用。
"""

from __future__ import annotations

import subprocess
import winreg
from pathlib import Path

from .windows_tasks import launch_command

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Button Wizard"


def command(root: Path) -> str:
    """登入時要執行的指令：以系統匣模式啟動，使用這個腳本資料夾。"""
    program, prefix = launch_command()
    return subprocess.list2cmdline([program, *prefix, "--scripts-dir", str(Path(root).resolve()), "--tray"])


def current() -> str | None:
    """目前登錄裡的指令；沒有設定時回傳 None。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
    except OSError:
        return None
    return str(value)


def is_enabled(root: Path) -> bool:
    """是不是已經設定成登入時啟動「這一份」Button Wizard（同一個腳本資料夾）。"""
    value = current()
    return value is not None and value == command(root)


def enable(root: Path) -> None:
    """設定登入時自動啟動。失敗時丟出 OSError。"""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command(root))


def disable() -> None:
    """取消登入時自動啟動（沒有設定就不做事）。失敗時丟出 OSError。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        pass
