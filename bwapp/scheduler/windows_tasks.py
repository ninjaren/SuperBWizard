"""
Windows 工作排程器整合：把 mode="windows" 的排程註冊成 Windows 的排程工作。

- 每個腳本一個工作，放在工作排程器的「Button Wizard」資料夾，名稱就是腳本名稱；
  這個腳本所有 mode="windows" 而且有啟用的排程，都是這個工作的觸發程序。
- 用 schtasks /Create /XML 註冊。XML 可以設定 schtasks 的參數做不到的事：
  已經在執行時不重複執行、用電池時照常執行、不限制執行時間、只在使用者登入時執行（才看得到畫面）。
- 工作執行的是 ButtonWizard.exe run <腳本> --via-app：
  Button Wizard 開著時交給它執行（日誌看得到、F10 可以停止、不會和其他腳本同時執行），
  沒開著才自己執行，輸出寫到 logs\\<腳本>.log。

只用 Windows 內建的 schtasks.exe，不需要額外的套件或系統管理員權限（工作只屬於目前的使用者）。
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from .rules import Schedule, parse_date, parse_time

TASK_FOLDER = "Button Wizard"
_NAMESPACE = "http://schemas.microsoft.com/windows/2004/02/mit/task"
# schema 規定的星期順序；rules 的 0～6 是星期一～星期日
_DAY_TAGS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_SCHEMA_DAY_ORDER = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
_CREATE_NO_WINDOW = 0x08000000   # 呼叫 schtasks 時不要閃出黑色主控台視窗


class TaskError(RuntimeError):
    """註冊或刪除排程工作失敗（訊息是給使用者看的中文）。"""


def task_name(script: str) -> str:
    """腳本對應的工作名稱（含資料夾），例如 "Button Wizard\\每日簽到"。"""
    return f"{TASK_FOLDER}\\{script}"


def log_path(root: Path, script: str) -> Path:
    """工作排程器執行腳本時的紀錄檔：程式資料夾的 logs\\<腳本>.log（和 settings.ini 同一層）。"""
    return Path(root).resolve().parent / "logs" / f"{script}.log"


def launch_command() -> tuple[str, list[str]]:
    """
    啟動 Button Wizard 的程式與前置參數，給工作排程器、開機自動啟動使用。
    - 打包後：ButtonWizard.exe（圖形介面版，不會跳出黑色主控台視窗）
    - 開發環境：虛擬環境的 pythonw.exe main.py（pythonw 同樣不開主控台）
    """
    exe = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        gui = exe.with_name("ButtonWizard.exe")
        return str(gui if gui.is_file() else exe), []
    pythonw = exe.with_name("pythonw.exe")
    main = Path(__file__).resolve().parents[2] / "main.py"
    return str(pythonw if pythonw.is_file() else exe), [str(main)]


def run_arguments(root: Path, script: str) -> list[str]:
    """工作要執行的參數（接在 launch_command 的前置參數後面）。"""
    root = Path(root).resolve()
    return ["--scripts-dir", str(root), "run", script, "--via-app", "--optional-hotkeys",
            "--log-file", str(log_path(root, script))]


# ---------------------------------------------------------------------------
# 產生工作的 XML
# ---------------------------------------------------------------------------
def _boundary(day: dt.date, at: dt.time) -> str:
    return f"{day.isoformat()}T{at.hour:02d}:{at.minute:02d}:00"


def _days_of_week(weekdays: tuple[int, ...]) -> str:
    wanted = {_DAY_TAGS[d] for d in weekdays}
    return "".join(f"<{tag} />" for tag in _SCHEMA_DAY_ORDER if tag in wanted)


def _calendar_body(schedule: Schedule) -> str:
    """每天，或每週的某幾天。"""
    if schedule.weekdays and len(schedule.weekdays) < 7:
        return ("<ScheduleByWeek><DaysOfWeek>" + _days_of_week(schedule.weekdays)
                + "</DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>")
    return "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"


def _duration(minutes: int) -> str:
    hours, minutes = divmod(minutes, 60)
    return "PT" + (f"{hours}H" if hours else "") + (f"{minutes}M" if minutes or not hours else "")


def trigger_xml(schedule: Schedule, today: dt.date, user: str) -> str:
    """一條排程對應的觸發程序。"""
    if schedule.kind == "once":
        start = _boundary(parse_date(schedule.date), parse_time(schedule.time))
        return f"<TimeTrigger><StartBoundary>{start}</StartBoundary><Enabled>true</Enabled></TimeTrigger>"
    if schedule.kind == "daily":
        start = _boundary(today, parse_time(schedule.time))
        return (f"<CalendarTrigger><StartBoundary>{start}</StartBoundary><Enabled>true</Enabled>"
                f"{_calendar_body(schedule)}</CalendarTrigger>")
    if schedule.kind == "interval":
        begin = parse_time(schedule.time)
        end = parse_time(schedule.until, allow_end_of_day=True) if schedule.until else None
        end_minutes = 24 * 60 if end is None else end.hour * 60 + end.minute
        window = end_minutes - (begin.hour * 60 + begin.minute)
        # 工作排程器的「重複」會在 開始、開始 + 間隔……執行，直到持續時間結束，和 rules 的算法相同
        repetition = (f"<Repetition><Interval>{_duration(schedule.every)}</Interval>"
                      f"<Duration>{_duration(window)}</Duration>"
                      "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>")
        start = _boundary(today, begin)
        return (f"<CalendarTrigger>{repetition}<StartBoundary>{start}</StartBoundary>"
                f"<Enabled>true</Enabled>{_calendar_body(schedule)}</CalendarTrigger>")
    # startup：mode="windows" 時是「登入 Windows 時」
    delay = f"<Delay>PT{schedule.delay}S</Delay>" if schedule.delay else ""
    return f"<LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId>{delay}</LogonTrigger>"


def current_user() -> str:
    """目前的使用者（網域\\名稱），工作會以這個身分、在使用者登入時執行。"""
    domain = os.environ.get("USERDOMAIN", "")
    name = os.environ.get("USERNAME", "")
    return f"{domain}\\{name}" if domain else name


def build_task_xml(script: str, schedules: list[Schedule], root: Path,
                   today: dt.date | None = None, user: str | None = None) -> str:
    """產生要註冊的工作 XML。schedules 只取 mode="windows" 而且有啟用的。"""
    today = today or dt.date.today()
    user = user or current_user()
    wanted = [s for s in schedules if s.enabled and s.mode == "windows"]
    if not wanted:
        raise ValueError("沒有要交給工作排程器的排程")
    program, prefix = launch_command()
    arguments = subprocess.list2cmdline(prefix + run_arguments(root, script))
    workdir = str(Path(root).resolve().parent)
    description = (f"Button Wizard 排程：執行腳本「{script}」。\n"
                   f"腳本資料夾：{Path(root).resolve()}\n"
                   "請在 Button Wizard 的「排程」裡修改，直接在這裡修改的內容會在下次儲存排程時被覆蓋。")
    triggers = "".join(trigger_xml(s, today, user) for s in wanted)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{_NAMESPACE}">
  <RegistrationInfo>
    <Author>Button Wizard</Author>
    <Description>{escape(description)}</Description>
  </RegistrationInfo>
  <Triggers>{triggers}</Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


# ---------------------------------------------------------------------------
# 呼叫 schtasks
# ---------------------------------------------------------------------------
def _schtasks(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["schtasks.exe", *args], capture_output=True, creationflags=_CREATE_NO_WINDOW, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TaskError(f"無法執行 schtasks：{e}") from e


def _message(result: subprocess.CompletedProcess) -> str:
    """schtasks 的輸出是系統的編碼（繁體中文 Windows 是 cp950）。"""
    raw = (result.stderr or b"") + (result.stdout or b"")
    return raw.decode("mbcs", errors="replace").strip()


def exists(script: str) -> bool:
    """這個腳本有沒有已經註冊的工作。"""
    return _schtasks("/Query", "/TN", task_name(script)).returncode == 0


def register(script: str, schedules: list[Schedule], root: Path) -> bool:
    """
    依照排程建立或更新工作；沒有要交給工作排程器的排程時，刪除原本的工作。
    回傳現在是否有工作。失敗時丟出 TaskError。
    """
    if not any(s.enabled and s.mode == "windows" for s in schedules):
        unregister(script)
        return False
    xml = build_task_xml(script, schedules, root)
    # schtasks 只接受檔案；工作排程器的 XML 要用 UTF-16
    fd, path = tempfile.mkstemp(prefix="bw-task-", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(xml)
        result = _schtasks("/Create", "/TN", task_name(script), "/XML", path, "/F")
    finally:
        Path(path).unlink(missing_ok=True)
    if result.returncode != 0:
        raise TaskError(f"無法註冊到 Windows 工作排程器：{_message(result)}")
    return True


def unregister(script: str) -> None:
    """刪除腳本的工作（不存在就不做事）。失敗時丟出 TaskError。"""
    if not exists(script):
        return
    result = _schtasks("/Delete", "/TN", task_name(script), "/F")
    if result.returncode != 0:
        raise TaskError(f"無法從 Windows 工作排程器刪除：{_message(result)}")


def run_now(script: str) -> None:
    """請工作排程器立刻執行這個工作（測試排程設定用）。"""
    result = _schtasks("/Run", "/TN", task_name(script))
    if result.returncode != 0:
        raise TaskError(f"無法執行工作：{_message(result)}")


__all__ = [
    "TASK_FOLDER", "TaskError", "task_name", "log_path", "launch_command", "run_arguments",
    "build_task_xml", "trigger_xml", "exists", "register", "unregister", "run_now",
]
