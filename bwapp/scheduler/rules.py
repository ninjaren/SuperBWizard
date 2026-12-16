"""
排程規則：一個腳本什麼時候要自動執行。

排程存在腳本資料夾的 meta.json 裡，例如：

    "schedules": [
      {"kind": "daily", "time": "08:30", "weekdays": [0, 1, 2, 3, 4]},
      {"kind": "interval", "every": 30, "time": "09:00", "until": "18:00"},
      {"kind": "once", "date": "2026-12-31", "time": "23:59", "mode": "windows"},
      {"kind": "startup", "delay": 30, "enabled": false}
    ]

四種排程（kind）：
    daily     每天（或每週的某幾天）的固定時間
    interval  每隔幾分鐘；可以限定在某個時段、某幾天
    once      只在某一天的某個時間執行一次
    startup   Button Wizard 啟動時（mode="app"），或登入 Windows 時（mode="windows"），可以延遲幾秒

兩種執行方式（mode）：
    app       Button Wizard 開著時（可以縮在系統匣）由程式自己執行
    windows   註冊到 Windows 工作排程器，Button Wizard 沒開著也會執行

時間一律是電腦的「當地時間」，不含時區（台灣沒有日光節約時間；有的地區在切換那天可能差一小時）。
這個模組不依賴 Qt，只做計算，方便測試。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

KINDS = ("daily", "interval", "once", "startup")
MODES = ("app", "windows")
WEEKDAY_NAMES = "一二三四五六日"       # weekday() 的 0～6 = 星期一～星期日

MAX_INTERVAL = 24 * 60          # 間隔最多一天（分鐘）；Windows 工作排程器的重複間隔也有上限
MAX_DELAY = 24 * 60 * 60        # 啟動後最多延遲一天（秒）
_DAY = dt.timedelta(days=1)


class ScheduleError(ValueError):
    """排程設定有誤（訊息是給使用者看的中文）。"""


def parse_time(text: str, allow_end_of_day: bool = False) -> dt.time | None:
    """
    把 "HH:MM" 轉成 time。allow_end_of_day=True 時接受 "24:00"（當天結束），回傳 None 代表 24:00。
    格式錯誤時丟出 ScheduleError。
    """
    try:
        hour_text, minute_text = str(text).strip().split(":")
        hour, minute = int(hour_text), int(minute_text)
    except ValueError:
        raise ScheduleError(f"時間的格式要像 08:30，不是 {text!r}") from None
    if allow_end_of_day and (hour, minute) == (24, 0):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ScheduleError(f"時間 {text!r} 不存在")
    return dt.time(hour, minute)


def parse_date(text: str) -> dt.date:
    """把 "YYYY-MM-DD" 轉成 date；格式錯誤時丟出 ScheduleError。"""
    try:
        return dt.date.fromisoformat(str(text).strip())
    except ValueError:
        raise ScheduleError(f"日期的格式要像 2026-12-31，不是 {text!r}") from None


def format_time(value: dt.time) -> str:
    return f"{value.hour:02d}:{value.minute:02d}"


@dataclass
class Schedule:
    """一條排程規則。欄位的意思依 kind 而不同，用不到的欄位會被忽略（存檔時也不寫出）。"""

    kind: str = "daily"
    time: str = "08:00"         # daily / once：執行時間；interval：時段的開始時間
    date: str = ""              # once：日期 YYYY-MM-DD
    weekdays: tuple[int, ...] = ()   # daily / interval：星期幾執行（0 = 星期一）；空的 = 每天
    every: int = 60             # interval：每隔幾分鐘
    until: str = ""             # interval：時段的結束時間；空的 = 到當天結束（24:00）
    delay: int = 0              # startup：啟動後等幾秒再執行
    mode: str = "app"
    enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict, compare=False)   # 不認識的欄位，存檔時原樣保留

    # -----------------------------------------------------------------------
    # 讀寫
    # -----------------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: Any) -> Schedule:
        """從 meta.json 的一筆資料建立排程，並檢查內容。資料有誤時丟出 ScheduleError。"""
        if not isinstance(data, dict):
            raise ScheduleError("每一筆排程都要是 {...} 的格式")
        known = {"kind", "time", "date", "weekdays", "every", "until", "delay", "mode", "enabled"}
        try:
            schedule = cls(
                kind=str(data.get("kind", "daily")),
                time=str(data.get("time", "08:00" if data.get("kind") != "interval" else "00:00")),
                date=str(data.get("date", "")),
                weekdays=tuple(sorted({int(d) for d in data.get("weekdays", ())})),
                every=int(data.get("every", 60)),
                until=str(data.get("until", "")),
                delay=int(data.get("delay", 0)),
                mode=str(data.get("mode", "app")),
                enabled=bool(data.get("enabled", True)),
                extra={k: v for k, v in data.items() if k not in known},
            )
        except (TypeError, ValueError):
            raise ScheduleError(f"排程的內容有誤：{data!r}") from None
        schedule.validate()
        return schedule

    def to_dict(self) -> dict[str, Any]:
        """轉成要寫進 meta.json 的資料，只寫出這種排程用得到的欄位。"""
        data: dict[str, Any] = {"kind": self.kind}
        if self.kind in ("daily", "once", "interval"):
            data["time"] = self.time
        if self.kind == "once":
            data["date"] = self.date
        if self.kind in ("daily", "interval") and self.weekdays:
            data["weekdays"] = list(self.weekdays)
        if self.kind == "interval":
            data["every"] = self.every
            if self.until:
                data["until"] = self.until
        if self.kind == "startup" and self.delay:
            data["delay"] = self.delay
        if self.mode != "app":
            data["mode"] = self.mode
        if not self.enabled:
            data["enabled"] = False
        data.update(self.extra)
        return data

    def validate(self) -> None:
        """檢查內容是否合理，有問題時丟出 ScheduleError。"""
        if self.kind not in KINDS:
            raise ScheduleError(f"不認識的排程種類 {self.kind!r}（可以是 {', '.join(KINDS)}）")
        if self.mode not in MODES:
            raise ScheduleError(f"不認識的執行方式 {self.mode!r}（可以是 app 或 windows）")
        if any(not 0 <= d <= 6 for d in self.weekdays):
            raise ScheduleError("星期要是 0（星期一）到 6（星期日）")
        if self.kind in ("daily", "once", "interval"):
            parse_time(self.time)
        if self.kind == "once":
            parse_date(self.date)
        if self.kind == "interval":
            if not 1 <= self.every <= MAX_INTERVAL:
                raise ScheduleError(f"間隔要在 1 到 {MAX_INTERVAL} 分鐘之間")
            if self.until:
                end = parse_time(self.until, allow_end_of_day=True)
                if end is not None and end <= parse_time(self.time):
                    raise ScheduleError("時段的結束時間要比開始時間晚")
        if self.kind == "startup" and not 0 <= self.delay <= MAX_DELAY:
            raise ScheduleError("延遲秒數要在 0 到 86400 之間")

    # -----------------------------------------------------------------------
    # 計算
    # -----------------------------------------------------------------------
    def _day_matches(self, day: dt.date) -> bool:
        return not self.weekdays or day.weekday() in self.weekdays

    def _window(self, day: dt.date) -> tuple[dt.datetime, dt.datetime]:
        """interval：某一天的時段 [開始, 結束)。"""
        start = dt.datetime.combine(day, parse_time(self.time))
        end_time = parse_time(self.until, allow_end_of_day=True) if self.until else None
        end = dt.datetime.combine(day + _DAY, dt.time()) if end_time is None else dt.datetime.combine(day, end_time)
        return start, end

    def next_run(self, after: dt.datetime) -> dt.datetime | None:
        """
        after 之後（不含 after 本身）第一次要執行的時間；不會再執行時回傳 None。
        startup 排程沒有固定時間，回傳 None（由啟動流程處理）。
        """
        if self.kind == "once":
            when = dt.datetime.combine(parse_date(self.date), parse_time(self.time))
            return when if when > after else None
        if self.kind == "daily":
            at = parse_time(self.time)
            for offset in range(8):          # 最多往後找一週又一天，一定找得到
                day = after.date() + dt.timedelta(days=offset)
                when = dt.datetime.combine(day, at)
                if when > after and self._day_matches(day):
                    return when
            return None
        if self.kind == "interval":
            step = dt.timedelta(minutes=self.every)
            # 從前一天開始找：after 可能落在前一天開始、跨到今天的時段裡（例如 until 是 24:00）
            for offset in range(-1, 8):
                day = after.date() + dt.timedelta(days=offset)
                if not self._day_matches(day):
                    continue
                start, end = self._window(day)
                if after < start:
                    return start
                if after < end:
                    # 時段裡的執行時間是 開始、開始 + 間隔、開始 + 2 × 間隔……（不含結束時間）
                    count = (after - start) // step + 1
                    when = start + count * step
                    if when < end:
                        return when
            return None
        return None

    def describe(self) -> str:
        """給人看的說明，例如「每週一、三、五 08:30」「每 30 分鐘（09:00～18:00）」。"""
        days = self._describe_days()
        if self.kind == "daily":
            text = f"{days} {self.time}"
        elif self.kind == "interval":
            text = f"{'' if days == '每天' else days + ' '}每 {_describe_minutes(self.every)}"
            if self.until or self.time != "00:00":
                text += f"（{self.time}～{self.until or '24:00'}）"
        elif self.kind == "once":
            text = f"{self.date} {self.time} 執行一次"
        else:
            text = "Button Wizard 啟動時" if self.mode == "app" else "登入 Windows 時"
            if self.delay:
                text += f"（等 {self.delay} 秒）"
        return text

    def _describe_days(self) -> str:
        """星期的說明：每天、週一到週五、週末，或「每週一、三、五」。"""
        if not self.weekdays or len(self.weekdays) == 7:
            return "每天"
        if self.weekdays == (0, 1, 2, 3, 4):
            return "週一到週五"
        if self.weekdays == (5, 6):
            return "週末"
        return "每週" + "、".join(WEEKDAY_NAMES[d] for d in self.weekdays)


def _describe_minutes(minutes: int) -> str:
    """把分鐘數寫成好讀的文字：90 → 「1 小時 30 分鐘」。"""
    if minutes % 60 == 0:
        return f"{minutes // 60} 小時"
    if minutes > 60:
        return f"{minutes // 60} 小時 {minutes % 60} 分鐘"
    return f"{minutes} 分鐘"


def load_schedules(meta: dict[str, Any]) -> tuple[list[Schedule], list[str]]:
    """
    從 meta.json 的內容讀出排程。回傳（排程清單, 錯誤訊息清單）：
    有問題的那幾筆會被略過並說明原因，不會讓其他排程跟著失效。
    """
    raw = meta.get("schedules", [])
    if not isinstance(raw, list):
        return [], ["meta.json 的 schedules 要是 [...] 清單"]
    schedules, errors = [], []
    for number, item in enumerate(raw, start=1):
        try:
            schedules.append(Schedule.from_dict(item))
        except ScheduleError as e:
            errors.append(f"第 {number} 個排程：{e}")
    return schedules, errors
