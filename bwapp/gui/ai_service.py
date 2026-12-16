"""
AI 接口在 GUI 這一邊：管理 AI 工具的連線、檢查權限、執行工具（bwapp/ai/tools.py）、記錄 AI 的每個動作。

AI 工具 → ButtonWizardCLI.exe mcp（bwapp/ai/proxy.py）→ 具名管道 → 這裡。所有權限都在這裡檢查：
MCP 行程只是轉送，就算有人繞過它直接連管道，能做的事也和這裡允許的一樣。

兩種請求（見 proxy.py 的說明）：
- accept_session：「連線狀態」，一直開著，用來通知 AI 工具（工具清單變了）與計算有幾個 AI 連著；
- handle：ai_tools（工具清單）、ai_call（執行工具）、ai_cancel（取消一次呼叫），每個請求一條連線。

等級 1 的工具很快（讀寫檔案），直接在主執行緒執行。
等級 3 的截圖、文字辨識在背景執行緒做（_Relay 把結果送回主執行緒）。
等級 2 的「執行腳本」「設定排程」要等腳本跑完或使用者確認，
工具回傳 PendingResult，這裡回傳 DeferredReply 給 InstanceServer：管道連線先保留，結果出來才回覆。
等待期間事件迴圈照常運作（其他 AI 請求、排程、介面都不會卡住）。

使用者按「中斷所有 AI 連線」時：停止 AI 啟動的腳本、關閉還在等的確認對話框、中斷連線，
並且**暫停** AI 連線（AI 工具會自動重新連線，不暫停的話等於沒有中斷），直到使用者按「恢復 AI 連線」。
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from ..ai import tools
from ..ai.paths import ai_log_path, run_code_dir
from ..ai.state import AiState
from ..library import MAIN_FILE, ScriptInfo
from ..logfile import LogFile
from ..runner import RunnerMessage
from ..scheduler import Schedule
from .ai_confirm import TRUST_MINUTES
from .instance_server import DeferredReply
from .log_view import last_location_in

if TYPE_CHECKING:
    from .main_window import MainWindow

SETTING_ENABLED = "ai/enabled"
SETTING_RUN = "ai/run"            # 允許 AI 執行腳本與設定排程（等級 2；開啟 AI 接口時預設允許）
SETTING_CONFIRM = "ai/confirm"    # AI 改過的程式碼執行前要確認（預設開著；ai/state.py 也直接讀這個值）
SETTING_SCREEN = "ai/screen"      # 允許 AI 看畫面（等級 3；預設不允許：畫面內容會傳給 AI 服務）
RUN_CODE_NAME = "AI 的程式"        # run_code 在日誌、狀態列顯示的名稱


@dataclass
class Session:
    """一個 AI 工具的連線。"""

    id: str
    client: str                  # 例如「claude-code 2.1.3」
    sock: QLocalSocket
    pid: int | None = None
    started: float = field(default_factory=time.time)


class _CallContext:
    """給工具用的 ToolContext：同一個服務，但日誌會標出是哪個 AI 工具做的。"""

    def __init__(self, service: AiService, session: Session):
        """service：AI 服務本身；session：發出這次呼叫的 AI 連線（日誌與信任設定依連線區分）。"""
        self._service = service
        self._session = session
        self.library = service.window.library

    def permissions(self) -> dict[str, bool]:
        """目前開放了哪些權限（給 get_status 工具回報）。"""
        return self._service.permissions()

    def editor_state(self, name: str) -> str | None:
        """這個腳本在編輯器裡的狀態：None（沒開著）、"clean"（開著、已存檔）、"dirty"（有沒存的修改）。"""
        return self._service.window.ai_editor_state(name)

    def before_write(self, name: str, folder: Path) -> None:
        """AI 寫入 .py 檔之前：記下使用者目前的版本（之後執行前讓使用者看差異）。"""
        self._service.state.before_write(name, folder)

    def script_written(self, name: str, file: str, created: bool, meta_changed: bool) -> None:
        """AI 寫入檔案之後：.py 檔標記為「AI 改過、還沒確認」，並請主視窗更新清單與編輯器。"""
        info = self.library.get(name)
        if info is not None and file.lower().endswith(".py"):
            self._service.state.after_write(name, info.folder, self._session.client)
        self._service.window.ai_script_written(name, file, created, meta_changed)

    def log(self, text: str) -> None:
        """寫一筆紀錄，標上是哪個 AI 工具做的。"""
        self._service.record(text, self._session.client)

    # 等級 2
    def run_script(self, info: ScriptInfo, timeout: int) -> tools.PendingResult:
        """排進執行佇列；結果（日誌、狀態）在腳本跑完時交回。"""
        run = AiRun(self._service, self._session, info, timeout)
        self.log(f"AI：要求執行「{info.name}」（最多 {timeout} 秒）")
        self._service.window.queue_ai_run(run)
        return run.pending

    def run_code(self, code: str, timeout: int) -> tools.PendingResult:
        """把一段程式存成暫存腳本再排進執行佇列。"""
        return self._service.start_code(self._session, code, timeout)

    def stop_script(self) -> dict[str, Any]:
        """停止目前正在執行的腳本（不論是誰啟動的），跟使用者按 F10 一樣。"""
        result = self._service.window.ai_stop_script()
        if result.get("stopped"):
            self.log(f"AI：停止「{result['name']}」")
        return result

    def status(self) -> dict[str, Any]:
        """Button Wizard 目前的狀態（正在執行什麼、佇列裡有幾個）。"""
        return self._service.window.ai_status()

    def schedules_paused(self) -> bool:
        """使用者是不是暫停了所有排程。"""
        return self._service.window.act_pause_schedules.isChecked()

    def set_schedules(self, info: ScriptInfo, schedules: list[Schedule]) -> tools.PendingResult:
        """跳出確認對話框；使用者確定後才真的改排程。"""
        self.log(f"AI：要求設定「{info.name}」的排程（{len(schedules)} 個），等使用者確認")
        return self._service.window.ai_confirm_schedules(self._session, info, schedules)

    # 等級 3
    def background(self, work: Callable[[], tools.ToolResult]) -> tools.PendingResult:
        """在背景執行緒做 work（截圖、文字辨識），結果交回主執行緒。"""
        return self._service.run_in_background(work)


class _Relay(QObject):
    """背景執行緒做完的結果，透過訊號送回主執行緒（跨執行緒的訊號 Qt 會排進主執行緒的事件迴圈）。"""

    finished = Signal(object, object)       # (PendingResult, ToolResult)


class AiRun:
    """
    AI 要求執行的一個腳本（或一段程式）：從排進等待佇列、（需要時）等使用者確認、執行，到交回結果。

    時間限制從排進佇列開始算（排隊等待也算），等使用者確認的時間不算；超過時間還在排隊就不執行，
    已經在執行就停止腳本，結果是 "timeout"。
    """

    def __init__(self, service: AiService, session: Session, info: ScriptInfo, timeout: int,
                 code: str | None = None, line_offset: int = 0):
        """
        service／session：誰要求的；info：要執行的腳本；timeout：最多幾秒（排隊也算）；
        code：run_code 的原始程式碼（一般腳本是 None）；line_offset：run_code 前面自動加了幾行。
        """
        self.service = service
        self.session = session
        self.info = info
        self.timeout = timeout
        self.code = code                      # run_code 的原始程式碼（確認對話框顯示用）；None = 一般腳本
        self.line_offset = line_offset        # run_code 自動加了幾行（錯誤的行號要扣掉）
        self.reason = f"AI（{session.client}）"
        self.pending = tools.PendingResult(on_cancel=self.cancel)
        self.state = "queued"                 # queued → confirming → running → done
        self.logs: list[tuple[float, str, str]] = []
        self.error: str | None = None
        self.timed_out = False
        self.cancelled = False
        self.enqueued_at = time.monotonic()
        self.started_at: float | None = None
        self._remaining = float(timeout)
        self._clock_since: float | None = None
        self._timer = QTimer(service)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_deadline)

    @property
    def is_code(self) -> bool:
        """這次執行的是 run_code 的一段程式（而不是腳本庫裡的腳本）。"""
        return self.code is not None

    # ---- 計時
    def start_clock(self) -> None:
        """開始（或繼續）倒數時間限制。"""
        self._clock_since = time.monotonic()
        self._timer.start(max(0, int(self._remaining * 1000)))

    def pause_clock(self) -> None:
        """暫停倒數（等使用者確認時不算時間），把已經用掉的時間扣掉。"""
        if self._clock_since is not None:
            self._remaining -= time.monotonic() - self._clock_since
            self._clock_since = None
        self._timer.stop()

    def _on_deadline(self) -> None:
        """時間到：還在排隊或等確認就不執行了；已經在執行就停止腳本，結果記為 timeout。"""
        if self.state in ("queued", "confirming"):
            self.service.window.drop_ai_run(self)
            self.finish("timeout", message=f"「{self.info.name}」等了 {self.timeout} 秒還沒輪到執行，這次沒有執行")
        elif self.state == "running":
            self.timed_out = True
            self.service.window.stop_script()

    # ---- 執行過程（由 MainWindow 呼叫）
    def on_started(self) -> None:
        """腳本開始執行（主視窗呼叫）。"""
        self.state = "running"
        self.started_at = time.monotonic()

    def on_message(self, msg: RunnerMessage) -> None:
        """收集腳本的日誌與錯誤，執行完一起交給 AI。"""
        if msg.kind == "log":
            level, text = msg.data
            self.logs.append((msg.time, level, text))
        elif msg.kind == "error":
            self.error = str(msg.data)

    def on_exit(self, status: str) -> None:
        """腳本結束：被取消、因逾時被停止的，結果狀態改成 cancelled／timeout，AI 才知道真正的原因。"""
        if self.cancelled:
            status = "cancelled"
        elif self.timed_out and status in ("stopped", "killed"):
            status = "timeout"
        self.finish(status)

    def cancel(self) -> None:
        """AI 工具取消了這次呼叫，或 MCP 行程結束了、使用者中斷了 AI 連線。"""
        if self.state == "done":
            return
        self.cancelled = True
        if self.state == "queued":
            self.service.window.drop_ai_run(self)
            self.finish("cancelled")
        elif self.state == "confirming":
            self.service.window.cancel_ai_confirm(self)    # 關閉對話框，接著會呼叫 finish
        else:
            self.service.window.stop_script()             # 腳本結束時（on_exit）才交回結果

    def finish(self, status: str, message: str | None = None) -> None:
        """交回結果（只有第一次有效）：整理日誌、錯誤行號、花了多久，寫紀錄，並刪掉 run_code 的暫存資料夾。"""
        if self.state == "done":
            return
        self.state = "done"
        try:
            self._timer.stop()
        except RuntimeError:
            pass            # 程式結束時計時器已經跟著主視窗刪除了
        now = time.monotonic()
        seconds = None if self.started_at is None else now - self.started_at
        waited = (self.started_at or now) - self.enqueued_at
        line = last_location_in(self.error, str(self.info.main_file)) if self.error else 0
        # 扣掉 run_code 自動補上的行；0 代表找不到行號，回傳 None
        line = max(0, line - self.line_offset) or None
        result = tools.run_result(self.info.name, status, seconds=seconds, waited=waited, logs=self.logs,
                                  error=self.error, error_line=line, message=message)
        if self.is_code:
            shutil.rmtree(self.info.folder, ignore_errors=True)      # 暫存的資料夾用完就刪掉
        text = tools.RUN_STATUS_TEXT.get(status, status)
        self.service.record(f"AI：執行「{self.info.name}」的結果：{text}", self.session.client)
        self.pending.resolve(result)


class AiService(QObject):
    """
    AI 接口在主程式裡的核心：連線管理、權限、執行工具、紀錄。

    sessions_changed 在連線數或設定改變時發出（更新狀態列）。
    """
    sessions_changed = Signal()

    def __init__(self, window: MainWindow):
        """window：主視窗（工具透過它操作腳本庫、編輯器、執行佇列）。"""
        super().__init__(window)
        self.window = window
        self._sessions: dict[str, Session] = {}
        self._audit = LogFile(ai_log_path(window.library.root))
        self.state = AiState(window.library.root)
        self.paused = False                            # 使用者按了「中斷所有 AI 連線」，還沒恢復
        self._calls: dict[tuple[str, str], tools.PendingResult] = {}   # 還沒有結果的呼叫：(連線, 呼叫編號)
        self._pending: list[tools.PendingResult] = []                   # 所有還沒有結果的呼叫（中斷連線時取消）
        self._trusted: dict[str, float] = {}           # 連線編號 → 「不用再問」到什麼時候（time.monotonic）
        shutil.rmtree(run_code_dir(window.library.root), ignore_errors=True)   # 上次異常結束留下的暫存程式
        self._relay = _Relay(self)
        self._relay.finished.connect(self._relay_finished)

    # -----------------------------------------------------------------------
    # 設定
    # -----------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        """使用者有沒有開啟 AI 接口（預設關閉）。"""
        return self.window.settings.value(SETTING_ENABLED, False, bool)

    def set_enabled(self, enabled: bool) -> None:
        """開啟或關閉 AI 接口，並通知連著的 AI 工具重新讀取工具清單。"""
        if enabled == self.enabled:
            return
        self.window.settings.setValue(SETTING_ENABLED, enabled)
        self.window.settings.sync()        # proxy.py 會直接讀 settings.ini 決定要不要啟動 Button Wizard
        self.record("已開啟 AI 接口" if enabled else "已關閉 AI 接口")
        self._broadcast({"event": "tools_changed"})     # 讓連著的 AI 工具重新讀取工具清單
        self.sessions_changed.emit()

    @property
    def run_allowed(self) -> bool:
        """允許 AI 執行腳本與設定排程（等級 2）。"""
        return self.window.settings.value(SETTING_RUN, True, bool)

    @property
    def confirm_required(self) -> bool:
        """AI 改過的程式碼，執行前要不要先讓使用者確認（預設要）。"""
        return self.window.settings.value(SETTING_CONFIRM, True, bool)

    @property
    def screen_allowed(self) -> bool:
        """允許 AI 看畫面（等級 3，預設不允許）。"""
        return self.window.settings.value(SETTING_SCREEN, False, bool)

    def set_options(self, enabled: bool, run_allowed: bool, confirm_required: bool,
                    screen_allowed: bool | None = None) -> None:
        """設定對話框按「確定」：開關 AI 接口與各項權限。工具清單有變時通知連著的 AI 工具。"""
        before = (self.levels(), self.confirm_required)
        if run_allowed != self.run_allowed:
            self.window.settings.setValue(SETTING_RUN, run_allowed)
            self.record("允許 AI 執行腳本與設定排程" if run_allowed else "不允許 AI 執行腳本與設定排程")
        if screen_allowed is not None and screen_allowed != self.screen_allowed:
            self.window.settings.setValue(SETTING_SCREEN, screen_allowed)
            self.record("允許 AI 看畫面" if screen_allowed else "不允許 AI 看畫面")
        if confirm_required != self.confirm_required:
            self.window.settings.setValue(SETTING_CONFIRM, confirm_required)
            self.record("AI 改過的程式碼執行前要確認" if confirm_required
                        else "AI 改過的程式碼執行前「不」確認（使用者關閉了確認）")
        self.window.settings.sync()
        if enabled != self.enabled:
            self.set_enabled(enabled)
        elif self.levels() != before[0]:
            self._broadcast({"event": "tools_changed"})
            self.sessions_changed.emit()

    def levels(self) -> frozenset[int]:
        """
        目前開放的工具等級（見 docs/AI_INTERFACE_PLAN.md 第 3 節）。
        不是「越高包含越低」：可以看畫面但不能執行腳本，所以是一個集合。
        """
        if not self.enabled:
            return frozenset()
        levels = {1}
        if self.run_allowed:
            levels.add(2)
        if self.screen_allowed:
            levels.add(3)
        return frozenset(levels)

    def permissions(self) -> dict[str, bool]:
        """權限的白話版，給 get_status 工具回報（input 一律 False：AI 不能直接操作滑鼠鍵盤）。"""
        levels = self.levels()
        return {"write_scripts": 1 in levels, "run_scripts": 2 in levels, "screen": 3 in levels, "input": False,
                "confirm_ai_changes": self.confirm_required}

    # -----------------------------------------------------------------------
    # 背景工作（等級 3：截圖、文字辨識）
    # -----------------------------------------------------------------------
    def run_in_background(self, work: Callable[[], tools.ToolResult]) -> tools.PendingResult:
        """
        在背景執行緒執行 work，結果在主執行緒交回（PendingResult 的回呼會寫管道、更新介面，只能在主執行緒做）。
        取消時馬上交回「已取消」；背景那邊做完的結果就不要了（截圖、辨識沒辦法中途停下來，但很快就結束）。
        """
        pending = tools.PendingResult()
        pending.on_cancel = lambda: pending.resolve(tools.ToolResult.error("AI 工具取消了這次呼叫"))

        def target() -> None:
            """背景執行緒的工作：做完後透過訊號把結果送回主執行緒。"""
            result = work()
            try:
                self._relay.finished.emit(pending, result)
            except RuntimeError:
                pass                  # 程式結束中：沒有人等結果了

        threading.Thread(target=target, name="ai-screen", daemon=True).start()
        return pending

    @staticmethod
    def _relay_finished(pending: tools.PendingResult, result: tools.ToolResult) -> None:
        """（主執行緒）交回背景工作的結果。"""
        pending.resolve(result)

    # -----------------------------------------------------------------------
    # 「接下來都不用問」
    # -----------------------------------------------------------------------
    def trust(self, session: Session) -> None:
        """使用者勾了「接下來都不用問」：這個連線在 TRUST_MINUTES 分鐘內執行時不用確認。"""
        self._trusted[session.id] = time.monotonic() + TRUST_MINUTES * 60
        self.record(f"使用者允許這個 AI 連線接下來 {TRUST_MINUTES} 分鐘執行時不用再確認", session.client)

    def is_trusted(self, session: Session) -> bool:
        """這個連線目前是不是在「不用問」的期間內。"""
        until = self._trusted.get(session.id)
        return until is not None and time.monotonic() < until

    # -----------------------------------------------------------------------
    # run_code：存成暫存腳本再執行
    # -----------------------------------------------------------------------
    def start_code(self, session: Session, code: str, timeout: int) -> tools.PendingResult:
        """
        把 run_code 的程式存成暫存腳本並排進佇列。

        沒有 from bw import 的話自動在第一行補上，錯誤的行號會扣掉這一行（line_offset），AI 看到的行號才對得上。
        """
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder = run_code_dir(self.window.library.root) / stamp
        folder.mkdir(parents=True, exist_ok=True)
        offset = 0
        if "from bw import" not in code:
            code_to_run, offset = "from bw import *\n" + code, 1
        else:
            code_to_run = code
        (folder / MAIN_FILE).write_text(code_to_run, encoding="utf-8")
        # 名稱用固定的「AI 的程式」：資料夾名稱（日期時間）對使用者沒有意義
        info = ScriptInfo(RUN_CODE_NAME, folder)
        run = AiRun(self, session, info, timeout, code=code, line_offset=offset)
        self.record(f"AI：要求執行一段程式（{len(code.splitlines())} 行，最多 {timeout} 秒）", session.client)
        self.window.queue_ai_run(run)
        return run.pending

    # -----------------------------------------------------------------------
    # 連線
    # -----------------------------------------------------------------------
    @property
    def sessions(self) -> list[Session]:
        """目前連著的 AI 工具。"""
        return list(self._sessions.values())

    def accept_session(self, sock: QLocalSocket, request: dict[str, Any]) -> None:
        """收到 ai_session：記下這個 AI 工具，回覆連線編號，保留連線。暫停 AI 連線時拒絕（不記錄，免得洗版）。"""
        if self.paused:
            self._write(sock, {"ok": False, "paused": True,
                               "message": "使用者暫停了 AI 連線。請使用者在 Button Wizard 的狀態列按「AI 已暫停」→"
                                          "「恢復 AI 連線」，之後就能繼續使用。"})
            sock.disconnectFromServer()
            return
        session = Session(uuid.uuid4().hex[:12], str(request.get("client") or "AI 工具")[:80], sock,
                          request.get("pid") if isinstance(request.get("pid"), int) else None)
        self._sessions[session.id] = session
        # sid=session.id：用預設參數「凍結」目前的值，lambda 之後被呼叫時才不會拿到別的連線
        sock.disconnected.connect(lambda sid=session.id: self._closed(sid))
        # 這條連線之後不會再收到請求；有資料進來就丟掉，避免緩衝區一直變大
        sock.readyRead.connect(lambda s=sock: s.readAll())
        self._write(sock, {"ok": True, "session": session.id, "enabled": self.enabled})
        if self.enabled:
            self.record("AI 已連線", session.client)
        else:
            self._audit.write(f"[{session.client}] AI 工具已連線，但 AI 接口沒有開啟")
        self.sessions_changed.emit()

    def _closed(self, session_id: str) -> None:
        """某個 AI 連線斷了：移除它與它的信任設定，更新狀態列。"""
        session = self._sessions.pop(session_id, None)
        self._trusted.pop(session_id, None)
        if session is None:
            return
        try:
            if self.enabled:
                self.record("AI 已中斷連線", session.client)
            self.sessions_changed.emit()
        except RuntimeError:
            # 程式結束時主視窗已經刪除，連線才跟著斷開：這時不需要（也不能）更新介面
            pass

    def disconnect_all(self) -> None:
        """
        中斷所有 AI 連線並暫停 AI 連線：取消 AI 還在等的呼叫（停止 AI 啟動的腳本、關閉確認對話框），
        中斷連線。AI 工具會自動重新連線，所以要暫停，直到使用者按「恢復 AI 連線」（或重新開啟 Button Wizard）。
        """
        self.paused = True
        self.record("使用者中斷並暫停了 AI 連線")
        self.cancel_pending()
        self._trusted.clear()
        for session in list(self._sessions.values()):
            session.sock.disconnectFromServer()
        self.sessions_changed.emit()

    def cancel_pending(self) -> None:
        """取消所有還在等的呼叫（中斷連線、程式結束時）。"""
        for pending in list(self._pending):
            pending.cancel()

    def resume(self) -> None:
        """恢復 AI 連線（AI 工具在幾秒內會自己重新連上）。"""
        if self.paused:
            self.paused = False
            self.record("使用者恢復了 AI 連線")
            self.sessions_changed.emit()

    def _broadcast(self, message: dict[str, Any]) -> None:
        """對所有連著的 AI 工具送通知（例如工具清單變了）。"""
        for session in self._sessions.values():
            self._write(session.sock, message)

    @staticmethod
    def _write(sock: QLocalSocket, message: dict[str, Any]) -> None:
        """寫一則訊息（一行 JSON）到管道；連線已經斷了就不寫。"""
        if sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
            sock.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            sock.flush()

    # -----------------------------------------------------------------------
    # 請求
    # -----------------------------------------------------------------------
    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        """ai_tools 與 ai_call（由 MainWindow.handle_instance_message 轉過來）。"""
        session = self._sessions.get(str(request.get("session")))
        if session is None:
            # 不認得的連線編號（例如 Button Wizard 重新啟動過）：請對方重新建立連線狀態
            return {"ok": False, "reconnect": True, "message": "請重新連線"}
        command = request.get("cmd")
        if command == "ai_cancel":
            pending = self._calls.get((session.id, str(request.get("call"))))
            if pending is not None:
                self.record("AI 工具取消了一次呼叫", session.client)
                pending.cancel()
            return {"ok": True}
        if command == "ai_tools":
            return {"ok": True, "tools": tools.list_tools(self.levels())}
        if command == "ai_call":
            if not self.enabled:
                return {"ok": False, "message": "使用者沒有開啟 AI 接口。請使用者在 Button Wizard 的"
                                                "「工具 → AI 接口設定…」開啟。"}
            name = str(request.get("tool") or "")
            args = request.get("args")
            try:
                result = tools.call_tool(_CallContext(self, session), name, args if isinstance(args, dict) else {},
                                         self.levels())
            except tools.ToolNotFoundError:
                return {"ok": False, "unknown": True, "message": f"沒有這個工具：{name}"}
            if isinstance(result, tools.PendingResult):
                return self._defer(session, request.get("call"), result)
            return {"ok": True, "result": result}
        return {"ok": False, "message": f"不認識的請求：{command!r}"}

    def _defer(self, session: Session, call: Any, pending: tools.PendingResult) -> DeferredReply:
        """結果要等一下才有：先保留管道連線，結果出來才回覆。MCP 行程先走了（連線斷了）就取消。"""
        key = (session.id, str(call)) if call is not None else None
        deferred = DeferredReply(on_abandon=pending.cancel)
        if key is not None:
            self._calls[key] = pending
        self._pending.append(pending)

        def done(result: tools.ToolResult) -> None:
            """結果出來時：從等待清單移除，並把結果寫回保留著的管道連線。"""
            if key is not None:
                self._calls.pop(key, None)
            if pending in self._pending:
                self._pending.remove(pending)
            deferred.resolve({"ok": True, "result": result.to_mcp()})

        pending.add_done_callback(done)
        return deferred

    # -----------------------------------------------------------------------
    # 紀錄
    # -----------------------------------------------------------------------
    def record(self, text: str, client: str | None = None) -> None:
        """寫到主視窗的日誌與 logs\\ai.log（紀錄檔另外記下是哪個 AI 工具）。"""
        shown = text if text.startswith("AI") else f"AI 接口：{text}"
        try:
            self.window.log.append_line(shown, "system")
        except RuntimeError:
            pass            # 程式結束中，主視窗的日誌已經刪除；紀錄檔照樣寫
        self._audit.write(f"[{client}] {text}" if client else text)
