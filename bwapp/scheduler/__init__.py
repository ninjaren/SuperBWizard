"""
排程：讓腳本在指定的時間自動執行。

- rules.py          排程規則（每天、每隔一段時間、執行一次、啟動時）與下一次執行時間的計算
- engine.py         排程引擎：定期檢查哪些排程該執行了（Button Wizard 開著時使用）
- windows_tasks.py  註冊到 Windows 工作排程器（Button Wizard 沒開著也會執行）
- autostart.py      登入 Windows 時自動啟動 Button Wizard（縮在系統匣）
"""

from .engine import Due, Entry, ScheduleEngine, describe_when
from .rules import KINDS, MODES, Schedule, ScheduleError, load_schedules

__all__ = [
    "Schedule", "ScheduleError", "load_schedules", "KINDS", "MODES",
    "ScheduleEngine", "Entry", "Due", "describe_when",
]
