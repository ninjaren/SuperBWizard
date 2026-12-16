"""
排程測試：規則計算、排程引擎、工作排程器的 XML、自動啟動、命令列（不需要 Qt 的部分）。

不會真的註冊 Windows 工作排程器或修改登錄：呼叫 schtasks、winreg 的地方都換成假的。
"""

import datetime as dt
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from bwapp import cli
from bwapp.library import ScriptLibrary
from bwapp.scheduler import (
    Entry,
    Schedule,
    ScheduleEngine,
    ScheduleError,
    autostart,
    describe_when,
    load_schedules,
    windows_tasks,
)

D = dt.datetime
TUE = D(2026, 12, 15, 17, 50)          # 2026-12-15 是星期二
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


# ---------------------------------------------------------------------------
# 規則
# ---------------------------------------------------------------------------
def test_from_dict_round_trip_keeps_unknown_fields():
    data = {"kind": "interval", "time": "09:00", "until": "18:00", "every": 30, "weekdays": [4, 0],
            "mode": "windows", "enabled": False, "note": "我的備註"}
    schedule = Schedule.from_dict(data)
    assert schedule.weekdays == (0, 4)
    out = schedule.to_dict()
    assert out["note"] == "我的備註" and out["weekdays"] == [0, 4] and out["enabled"] is False
    assert Schedule.from_dict(out) == schedule
    # 用不到的欄位不寫出
    assert Schedule(kind="daily", time="08:00", every=99).to_dict() == {"kind": "daily", "time": "08:00"}


@pytest.mark.parametrize("data, message", [
    ({"kind": "weekly"}, "種類"),
    ({"kind": "daily", "time": "8點"}, "格式"),
    ({"kind": "daily", "time": "25:00"}, "不存在"),
    ({"kind": "once", "date": "2026/12/31"}, "日期"),
    ({"kind": "interval", "every": 0}, "間隔"),
    ({"kind": "interval", "time": "18:00", "until": "09:00"}, "結束時間"),
    ({"kind": "daily", "weekdays": [7]}, "星期"),
    ({"kind": "daily", "mode": "cron"}, "執行方式"),
    ({"kind": "startup", "delay": -1}, "延遲"),
    ("每天", "格式"),
])
def test_invalid_schedules(data, message):
    with pytest.raises(ScheduleError, match=message):
        Schedule.from_dict(data)


def test_load_schedules_skips_bad_entries():
    """讀取排程時略過格式錯誤的那幾條，並說明是第幾個；整個欄位格式錯也不會出錯。"""
    schedules, errors = load_schedules({"schedules": [{"kind": "daily", "time": "08:00"}, {"kind": "x"}]})
    assert len(schedules) == 1 and len(errors) == 1 and errors[0].startswith("第 2 個排程")
    assert load_schedules({}) == ([], [])
    assert load_schedules({"schedules": "daily"})[1]


def test_daily_next_run():
    """每天的排程：下一次執行時間（不含 after 本身），以及只在某幾天（例如週一到週五）。"""
    every_day = Schedule(kind="daily", time="08:30")
    assert every_day.next_run(TUE) == D(2026, 12, 16, 8, 30)
    assert every_day.next_run(D(2026, 12, 15, 8, 29, 59)) == D(2026, 12, 15, 8, 30)
    assert every_day.next_run(D(2026, 12, 15, 8, 30)) == D(2026, 12, 16, 8, 30)     # 不含 after 本身
    weekdays = Schedule(kind="daily", time="08:30", weekdays=(0, 1, 2, 3, 4))
    assert weekdays.next_run(D(2026, 12, 18, 9, 0)) == D(2026, 12, 21, 8, 30)       # 週五 → 下週一
    sunday = Schedule(kind="daily", time="00:00", weekdays=(6,))
    assert sunday.next_run(TUE) == D(2026, 12, 20, 0, 0)


def test_interval_next_run():
    """每隔幾分鐘的排程：在時段內依間隔執行，時段結束不含，每天從開始時間重新算。"""
    window = Schedule(kind="interval", every=30, time="09:00", until="18:00")
    assert window.next_run(D(2026, 12, 15, 8, 0)) == D(2026, 12, 15, 9, 0)
    assert window.next_run(D(2026, 12, 15, 9, 0)) == D(2026, 12, 15, 9, 30)
    assert window.next_run(D(2026, 12, 15, 9, 10)) == D(2026, 12, 15, 9, 30)
    assert window.next_run(D(2026, 12, 15, 17, 30)) == D(2026, 12, 16, 9, 0)        # 18:00 不含
    whole_day = Schedule(kind="interval", every=45, time="00:00")
    assert whole_day.next_run(D(2026, 12, 15, 23, 59)) == D(2026, 12, 16, 0, 0)     # 每天從 00:00 重新開始
    assert whole_day.next_run(D(2026, 12, 15, 0, 44)) == D(2026, 12, 15, 0, 45)
    late = Schedule(kind="interval", every=60, time="22:00", until="24:00", weekdays=(1,))
    assert late.next_run(D(2026, 12, 15, 23, 30)) == D(2026, 12, 22, 22, 0)         # 下週二


def test_once_and_startup_next_run():
    """一次性的排程過了就不再執行；啟動時的排程沒有「下一次時間」。"""
    once = Schedule(kind="once", date="2026-12-31", time="23:59")
    assert once.next_run(TUE) == D(2026, 12, 31, 23, 59)
    assert once.next_run(D(2027, 1, 1)) is None
    assert Schedule(kind="startup").next_run(TUE) is None


@pytest.mark.parametrize("schedule, text", [
    (Schedule(kind="daily", time="08:30"), "每天 08:30"),
    (Schedule(kind="daily", time="08:30", weekdays=(0, 1, 2, 3, 4)), "週一到週五 08:30"),
    (Schedule(kind="daily", time="10:00", weekdays=(0, 2, 4)), "每週一、三、五 10:00"),
    (Schedule(kind="interval", every=30, time="09:00", until="18:00"), "每 30 分鐘（09:00～18:00）"),
    (Schedule(kind="interval", every=90, time="00:00"), "每 1 小時 30 分鐘"),
    (Schedule(kind="interval", every=120, time="00:00", weekdays=(5, 6)), "週末 每 2 小時"),
    (Schedule(kind="once", date="2026-12-31", time="23:59"), "2026-12-31 23:59 執行一次"),
    (Schedule(kind="startup", delay=30), "Button Wizard 啟動時（等 30 秒）"),
    (Schedule(kind="startup", mode="windows"), "登入 Windows 時"),
])
def test_describe(schedule, text):
    assert schedule.describe() == text


def test_describe_when():
    """時間的說明：今天、明天、這幾天（星期幾）、明年（含年份）。"""
    assert describe_when(D(2026, 12, 15, 20, 0), TUE) == "今天 20:00"
    assert describe_when(D(2026, 12, 16, 8, 5), TUE) == "明天 08:05"
    assert describe_when(D(2026, 12, 18, 8, 0), TUE) == "12/18（五）08:00"
    assert describe_when(D(2027, 1, 4, 8, 0), TUE) == "2027/1/4（一）08:00"


# ---------------------------------------------------------------------------
# 排程引擎
# ---------------------------------------------------------------------------
def _engine(*schedules):
    engine = ScheduleEngine()
    engine.set_entries([Entry(f"s{i}", i, s) for i, s in enumerate(schedules)])
    return engine


def test_engine_runs_each_time_once():
    """引擎：第一次只記下時間；時間到時執行一次，同一個時間點不會再執行。"""
    engine = _engine(Schedule(kind="daily", time="08:30"))
    assert engine.poll(D(2026, 12, 15, 8, 29, 55)) == ([], [])     # 第一次只記下時間
    due, missed = engine.poll(D(2026, 12, 15, 8, 30, 2))
    assert [d.entry.script for d in due] == ["s0"] and due[0].when == D(2026, 12, 15, 8, 30) and not missed
    assert engine.poll(D(2026, 12, 15, 8, 30, 7)) == ([], [])       # 同一個時間點不會再執行


def test_engine_late_runs_are_missed_and_counted_once():
    """中間有好幾個時間點只執行一次；太晚（例如電腦睡眠）的不補執行，回報錯過。"""
    engine = _engine(Schedule(kind="interval", every=1, time="00:00"))
    engine.reset(D(2026, 12, 15, 9, 0, 30))
    due, missed = engine.poll(D(2026, 12, 15, 9, 5, 10))            # 中間有 5 個時間點，只執行一次
    assert len(due) == 1 and due[0].when == D(2026, 12, 15, 9, 5) and not missed
    engine.reset(D(2026, 12, 15, 8, 0))
    sleepy = _engine(Schedule(kind="daily", time="08:30"))
    sleepy.reset(D(2026, 12, 15, 8, 0))
    due, missed = sleepy.poll(D(2026, 12, 15, 10, 0))               # 電腦睡到 10 點：不補執行
    assert not due and len(missed) == 1 and missed[0].when == D(2026, 12, 15, 8, 30)


def test_engine_ignores_disabled_windows_and_clock_going_back():
    """引擎只管啟用中的 app 排程；時間被往回調時從新的時間重新算。"""
    engine = _engine(Schedule(kind="daily", time="08:30", enabled=False),
                     Schedule(kind="daily", time="08:30", mode="windows"),
                     Schedule(kind="daily", time="08:30"))
    assert [e.index for e in engine.entries] == [2]
    engine.reset(D(2026, 12, 15, 8, 31))
    assert engine.poll(D(2026, 12, 15, 8, 0)) == ([], [])           # 時間被往回調
    assert len(engine.poll(D(2026, 12, 15, 8, 30, 1))[0]) == 1       # 從新的時間重新算，08:30 照常執行


def test_engine_upcoming_and_startup():
    """接下來的排程依時間排序（已過的一次性排程不列）；啟動時的排程另外列出。"""
    engine = _engine(Schedule(kind="daily", time="20:00"), Schedule(kind="daily", time="18:00"),
                     Schedule(kind="startup", delay=5), Schedule(kind="once", date="2020-01-01", time="00:00"))
    assert [(d.entry.script, d.when.hour) for d in engine.upcoming(TUE)] == [("s1", 18), ("s0", 20)]
    assert [e.script for e in engine.startup_entries()] == ["s2"]


# ---------------------------------------------------------------------------
# Windows 工作排程器
# ---------------------------------------------------------------------------
def _parse(xml):
    return ET.fromstring(xml.split("?>", 1)[1])


def test_task_xml_triggers_and_action(tmp_path):
    """工作排程器的 XML：各種排程變成對應的觸發程序，app 與停用的排程不放進去，動作是執行這個腳本。"""
    schedules = [
        Schedule(kind="daily", time="08:30", weekdays=(0, 4), mode="windows"),
        Schedule(kind="interval", every=90, time="09:00", until="24:00", mode="windows"),
        Schedule(kind="once", date="2026-12-31", time="23:59", mode="windows"),
        Schedule(kind="startup", delay=30, mode="windows"),
        Schedule(kind="daily", time="07:00"),                                   # app：不放進工作
        Schedule(kind="daily", time="06:00", mode="windows", enabled=False),    # 停用：不放進工作
    ]
    root = _parse(windows_tasks.build_task_xml("每日簽到", schedules, tmp_path / "scripts",
                                               today=dt.date(2026, 12, 15), user="PC\\me"))
    triggers = root.find("t:Triggers", NS)
    assert [t.tag.split("}")[1] for t in triggers] == ["CalendarTrigger", "CalendarTrigger", "TimeTrigger",
                                                       "LogonTrigger"]
    weekly, interval, once, logon = list(triggers)
    assert weekly.findtext("t:StartBoundary", namespaces=NS) == "2026-12-15T08:30:00"
    days = [d.tag.split("}")[1] for d in weekly.find("t:ScheduleByWeek/t:DaysOfWeek", NS)]
    assert days == ["Monday", "Friday"]
    assert interval.findtext("t:Repetition/t:Interval", namespaces=NS) == "PT1H30M"
    assert interval.findtext("t:Repetition/t:Duration", namespaces=NS) == "PT15H"
    assert interval.find("t:ScheduleByDay", NS) is not None
    assert once.findtext("t:StartBoundary", namespaces=NS) == "2026-12-31T23:59:00"
    assert logon.findtext("t:UserId", namespaces=NS) == "PC\\me"
    assert logon.findtext("t:Delay", namespaces=NS) == "PT30S"
    assert root.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=NS) == "IgnoreNew"
    assert root.findtext("t:Principals/t:Principal/t:LogonType", namespaces=NS) == "InteractiveToken"
    arguments = root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
    assert "run 每日簽到 --via-app --optional-hotkeys --log-file" in arguments
    assert root.findtext("t:Actions/t:Exec/t:WorkingDirectory", namespaces=NS) == str(tmp_path)
    with pytest.raises(ValueError):
        windows_tasks.build_task_xml("x", [Schedule(kind="daily")], tmp_path)


def test_register_and_unregister_call_schtasks(tmp_path, monkeypatch):
    """註冊、刪除工作會呼叫 schtasks（這裡用假的），沒有 windows 排程時刪除工作。"""
    calls = []

    class Result:
        def __init__(self, code=0):
            self.returncode, self.stdout, self.stderr = code, b"", b""

    def fake(*args):
        """代替 schtasks：記下參數，/Create 時檢查 XML，/Query 依 exists 回報工作在不在。"""
        calls.append(args)
        if args[0] == "/Create":
            xml = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
            assert "<Task" in xml
        return Result(0 if args[0] != "/Query" or exists["value"] else 1)

    exists = {"value": False}
    monkeypatch.setattr(windows_tasks, "_schtasks", fake)
    assert windows_tasks.register("a", [Schedule(kind="daily", mode="windows")], tmp_path)
    assert calls[-1][:3] == ("/Create", "/TN", "Button Wizard\\a") and calls[-1][-1] == "/F"
    calls.clear()
    assert not windows_tasks.register("a", [Schedule(kind="daily")], tmp_path)   # 沒有 windows 排程：刪除
    assert [c[0] for c in calls] == ["/Query"]                                   # 本來就沒有，不用刪
    exists["value"] = True
    calls.clear()
    windows_tasks.unregister("a")
    assert [c[0] for c in calls] == ["/Query", "/Delete"]
    monkeypatch.setattr(windows_tasks, "_schtasks", lambda *a: Result(1))
    with pytest.raises(windows_tasks.TaskError):
        windows_tasks.register("a", [Schedule(kind="daily", mode="windows")], tmp_path)


def test_autostart_uses_run_key(tmp_path, monkeypatch):
    """登入時自動啟動：寫入、讀取、刪除 Run 機碼（這裡用假的 winreg）。"""
    store = {}

    class Key:
        """假的登錄機碼（可以用在 with 裡）。"""
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class FakeWinreg:
        """假的 winreg 模組：值存在 store 字典裡。"""
        HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = 1, 2, 1

        def OpenKey(self, *args):  # noqa: N802 - 模仿 winreg 的名稱
            return Key()

        CreateKey = OpenKey

        def QueryValueEx(self, key, name):  # noqa: N802
            """讀取值；不存在時丟出 FileNotFoundError（和真的一樣）。"""
            if name not in store:
                raise FileNotFoundError(name)
            return store[name], 1

        def SetValueEx(self, key, name, reserved, kind, value):  # noqa: N802
            store[name] = value

        def DeleteValue(self, key, name):  # noqa: N802
            """刪除值；不存在時丟出 FileNotFoundError（和真的一樣）。"""
            if name not in store:
                raise FileNotFoundError(name)
            del store[name]

    monkeypatch.setattr(autostart, "winreg", FakeWinreg())
    root = tmp_path / "scripts"
    assert not autostart.is_enabled(root)
    autostart.enable(root)
    assert "--tray" in store["Button Wizard"] and str(root) in store["Button Wizard"]
    assert autostart.is_enabled(root) and not autostart.is_enabled(tmp_path / "other")
    autostart.disable()
    autostart.disable()            # 沒有設定時也不會出錯
    assert autostart.current() is None


# ---------------------------------------------------------------------------
# 腳本庫與命令列
# ---------------------------------------------------------------------------
@pytest.fixture
def library(tmp_path):
    lib = ScriptLibrary(tmp_path / "scripts")
    lib.root.mkdir()
    lib.create("hello", code='from bw import *\nlog("排程執行了")\n')
    return lib


def test_save_schedules_keeps_other_meta(library):
    """儲存排程時保留 meta.json 的其他欄位；沒有排程時移除欄位；腳本不存在時丟出錯誤。"""
    info = library.save_schedules("hello", [Schedule(kind="daily", time="08:30")])
    assert info.schedules == [Schedule(kind="daily", time="08:30")]
    meta = json.loads((library.root / "hello" / "meta.json").read_text(encoding="utf-8"))
    assert meta["title"] == "hello" and meta["schedules"] == [{"kind": "daily", "time": "08:30"}]
    library.save_schedules("hello", [])
    assert "schedules" not in json.loads((library.root / "hello" / "meta.json").read_text(encoding="utf-8"))
    with pytest.raises(FileNotFoundError):
        library.save_schedules("沒有這個", [])


def test_cli_schedules_lists_next_run(library, capsys):
    """命令列 schedules 列出每個排程、執行方式與下一次執行時間。"""
    library.save_schedules("hello", [Schedule(kind="daily", time="08:30"),
                                     Schedule(kind="startup", mode="windows", enabled=False)])
    assert cli.main(["--scripts-dir", str(library.root), "schedules"]) == 0
    out = capsys.readouterr().out
    assert "hello  #1  每天 08:30  [Button Wizard 開著時]  下一次：" in out
    assert "#2  登入 Windows 時  [Windows 工作排程器]  （已停用）" in out


def test_cli_run_writes_log_file_and_runs_without_app(library, tmp_path):
    """命令列 run --via-app：Button Wizard 沒開著時自己執行，輸出寫到紀錄檔（每行有日期）。"""
    log = tmp_path / "logs" / "hello.log"
    code = cli.main(["--scripts-dir", str(library.root), "run", "hello", "--via-app", "--no-hotkeys",
                     "--log-file", str(log)])
    assert code == 0
    text = log.read_text(encoding="utf-8")
    assert "==== 執行腳本：" in text and "排程執行了" in text and "=== 腳本執行完畢 ===" in text
    assert text.splitlines()[0].startswith("[20")                    # 每行都有完整日期


def test_cli_run_missing_script_is_logged(library, tmp_path):
    """找不到腳本時，原因也寫進紀錄檔（工作排程器執行時才查得到）。"""
    log = tmp_path / "x.log"
    assert cli.main(["--scripts-dir", str(library.root), "run", "nope", "--log-file", str(log)]) == cli.EXIT_USAGE
    assert "無法執行" in log.read_text(encoding="utf-8")
