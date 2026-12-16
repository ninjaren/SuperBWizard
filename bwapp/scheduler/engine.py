"""
排程引擎：定期被呼叫（GUI 每幾秒一次），回答「現在有哪些排程該執行了」。

做法是記住「上一次檢查的時間」，每次檢查時看每條排程在（上一次, 現在］之間有沒有該執行的時間點：
- 不需要精準的計時器，電腦很忙、計時器晚幾秒觸發也不會漏掉；
- 同一條排程在這段時間內有好幾個時間點（例如電腦睡眠了一小時），只執行一次；
- 該執行的時間點已經過了很久（超過 grace，預設 2 分鐘；通常是電腦睡眠或休眠），不補執行，
  改回報「錯過了」：早上 8 點的打卡腳本在 10 點醒來時才執行，通常不是使用者要的；
- 電腦時間被往回調時，從新的時間重新開始算，不會重複執行。

只處理 mode="app" 而且有啟用的排程；mode="windows" 的排程由 Windows 工作排程器負責。
這個模組不依賴 Qt。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .rules import Schedule


@dataclass(frozen=True)
class Entry:
    """某個腳本的某一條排程。index 是它在 meta.json 的 schedules 裡的位置（從 0 開始）。"""

    script: str
    index: int
    schedule: Schedule

    def __hash__(self) -> int:
        return hash((self.script, self.index))


@dataclass(frozen=True)
class Due:
    """一次該執行（或錯過）的排程。when 是原本該執行的時間。"""

    entry: Entry
    when: dt.datetime


class ScheduleEngine:
    """排程引擎（做法見模組說明）。先 set_entries() 給排程清單，再定期呼叫 poll()。"""
    def __init__(self, grace: dt.timedelta = dt.timedelta(minutes=2)):
        """grace：時間點過了多久以內還算「準時」，超過就當成錯過、不補執行。"""
        self.grace = grace
        self._entries: list[Entry] = []
        self._last: dt.datetime | None = None

    @property
    def entries(self) -> list[Entry]:
        """目前負責的排程（複本）：只有啟用中、mode="app" 的。"""
        return list(self._entries)

    def set_entries(self, entries: list[Entry]) -> None:
        """換成新的排程清單（使用者修改排程、重新整理腳本清單時）。上一次檢查的時間保留不變。"""
        self._entries = [e for e in entries if e.schedule.enabled and e.schedule.mode == "app"]

    def startup_entries(self) -> list[Entry]:
        """「Button Wizard 啟動時」的排程，由呼叫端在啟動時依 delay 安排執行。"""
        return [e for e in self._entries if e.schedule.kind == "startup"]

    def reset(self, now: dt.datetime) -> None:
        """從 now 開始重新計算（例如恢復暫停的排程時，暫停期間的時間點都不算）。"""
        self._last = now

    def poll(self, now: dt.datetime) -> tuple[list[Due], list[Due]]:
        """
        檢查到 now 為止該執行的排程，回傳（現在要執行的, 錯過的）。
        第一次呼叫只記下時間，不會執行任何東西（程式啟動前的時間點不算）。
        """
        last, self._last = self._last, now
        if last is None or now <= last:
            return [], []
        due, missed = [], []
        for entry in self._entries:
            when = entry.schedule.next_run(last)
            if when is None or when > now:
                continue
            # 這段時間裡可能有好幾個時間點，取最後一個判斷是不是太晚
            latest = when
            while True:
                following = entry.schedule.next_run(latest)
                if following is None or following > now:
                    break
                latest = following
            (due if now - latest <= self.grace else missed).append(Due(entry, latest))
        due.sort(key=lambda d: (d.when, d.entry.script, d.entry.index))
        missed.sort(key=lambda d: (d.when, d.entry.script, d.entry.index))
        return due, missed

    def upcoming(self, now: dt.datetime, limit: int | None = None) -> list[Due]:
        """接下來要執行的排程（每條排程只列下一次），依時間排序。"""
        result = []
        for entry in self._entries:
            when = entry.schedule.next_run(now)
            if when is not None:
                result.append(Due(entry, when))
        result.sort(key=lambda d: (d.when, d.entry.script, d.entry.index))
        return result[:limit] if limit is not None else result


def describe_when(when: dt.datetime, now: dt.datetime) -> str:
    """把時間寫成「今天 08:30」「明天 08:30」「12/31（三）23:59」這種好讀的寫法。"""
    clock = f"{when.hour:02d}:{when.minute:02d}"
    days = (when.date() - now.date()).days
    if days == 0:
        return f"今天 {clock}"
    if days == 1:
        return f"明天 {clock}"
    weekday = "一二三四五六日"[when.weekday()]
    if when.year != now.year:
        return f"{when.year}/{when.month}/{when.day}（{weekday}）{clock}"
    return f"{when.month}/{when.day}（{weekday}）{clock}"
