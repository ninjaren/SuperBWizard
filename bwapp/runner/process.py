"""
主程式端：啟動、監看、停止腳本子行程。

用法：
    runner = ScriptRunner("scripts/範例/main.py", on_message=print)
    runner.start()
    ...
    runner.toggle_pause()
    runner.stop()
    status = runner.wait()
"""

from __future__ import annotations

import multiprocessing as mp
import queue as queue_module
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .child import child_main

# 使用 spawn：每個腳本都是全新的 Python 直譯器，互不干擾（也是 Windows 唯一支援的方式）
_ctx = mp.get_context("spawn")


@dataclass
class RunnerMessage:
    """
    從腳本子行程收到的一則訊息。

    kind：
        "status"：data = "running"（腳本開始執行）/ "paused"（已暫停）/ "resumed"（從暫停恢復）
        "log"：   data = (level, text)
        "error"： data = traceback 文字
        "line"：  data = 腳本目前執行到的行號（只有 trace_lines=True 時才會有）
        "exit"：  data = 最終狀態 "finished" / "stopped" / "error" / "killed"
    """

    kind: str
    data: Any
    time: float = field(default_factory=time.time)


class ScriptRunner:
    """
    管理一個腳本子行程。

    status 的可能值：
        "idle"      尚未啟動
        "starting"  子行程啟動中
        "running"   執行中
        "paused"    暫停中
        "finished"  正常執行完畢
        "stopped"   被使用者停止
        "error"     腳本發生錯誤
        "killed"    腳本沒有回應停止要求，被強制終止
    """

    def __init__(
        self,
        script_path: str | Path,
        on_message: Callable[[RunnerMessage], None] | None = None,
        trace_lines: bool = False,
    ):
        """
        trace_lines：是否回報腳本目前執行的行號（"line" 訊息），GUI 用來標示執行行。
        開啟後腳本會稍微變慢（純計算的迴圈影響較大，一般鍵鼠操作感覺不出來）。
        """
        self.script_path = Path(script_path).resolve()
        if not self.script_path.is_file():
            raise FileNotFoundError(f"找不到腳本：{self.script_path}")
        self.on_message = on_message
        self.trace_lines = trace_lines
        self.status = "idle"
        self._process: mp.process.BaseProcess | None = None
        self._queue: Any = None
        self._stop_event: Any = None
        self._pause_event: Any = None
        self._reader: threading.Thread | None = None
        self._done = threading.Event()   # 結束訊息已經處理完畢（wait() 等的就是它）
        self._finished = False           # 已經決定最終狀態（避免重複結束）
        self._lock = threading.Lock()

    # -----------------------------------------------------------------------
    # 控制
    # -----------------------------------------------------------------------
    def start(self) -> None:
        """啟動腳本（非同步，立刻返回）。"""
        with self._lock:
            if self.is_running:
                raise RuntimeError("腳本已經在執行中")
            self._queue = _ctx.Queue()
            self._stop_event = _ctx.Event()
            self._pause_event = _ctx.Event()
            self._done.clear()
            self._finished = False
            self.status = "starting"
            self._process = _ctx.Process(
                target=child_main,
                args=(str(self.script_path), self._queue, self._stop_event, self._pause_event,
                      self.trace_lines),
                name=f"bw-script-{self.script_path.parent.name}",
                daemon=True,  # 主程式結束時，子行程也會跟著被結束
            )
            self._process.start()
            self._reader = threading.Thread(target=self._read_loop, name="bw-runner-reader", daemon=True)
            self._reader.start()

    def stop(self, grace: float = 2.0) -> str:
        """
        停止腳本並等待結束，回傳最終狀態。

        先請腳本自己停（在下一個檢查點丟出 ScriptStopped，並放開按著的鍵）；
        超過 grace 秒還沒結束（例如卡在沒有檢查點的無窮迴圈），就強制終止子行程。
        """
        process = self._process
        if process is None or not process.is_alive():
            return self.wait()
        self._stop_event.set()
        self._pause_event.clear()  # 暫停中也要能停止
        process.join(grace)
        if process.is_alive():
            process.terminate()
            process.join(2.0)
            # 被強制終止的腳本來不及放開按鍵，由主程式代為處理
            release_stuck_inputs()
            self._finish("killed")
        return self.wait()

    def pause(self) -> None:
        """暫停腳本（腳本會在下一個檢查點停下來等待）。"""
        if self.status == "running" and self._pause_event is not None:
            self._pause_event.set()
            self.status = "paused"
            self._emit(RunnerMessage("status", "paused"))

    def resume(self) -> None:
        """恢復執行暫停中的腳本。"""
        if self.status == "paused" and self._pause_event is not None:
            self._pause_event.clear()
            self.status = "running"
            # 用 "resumed" 和腳本剛開始時的 "running" 區分
            self._emit(RunnerMessage("status", "resumed"))

    def toggle_pause(self) -> None:
        """暫停中就恢復，執行中就暫停。"""
        if self.status == "paused":
            self.resume()
        else:
            self.pause()

    def wait(self, timeout: float | None = None) -> str:
        """等待腳本結束，回傳最終狀態。timeout 秒內沒結束就回傳目前狀態。"""
        if self._process is None:
            return self.status
        self._done.wait(timeout)
        return self.status

    @property
    def is_running(self) -> bool:
        """腳本是否正在執行（含暫停中）。"""
        return self.status in ("starting", "running", "paused")

    # -----------------------------------------------------------------------
    # 內部：讀取子行程訊息
    # -----------------------------------------------------------------------
    def _emit(self, message: RunnerMessage) -> None:
        if self.on_message is not None:
            try:
                self.on_message(message)
            except Exception:  # noqa: BLE001 - 回呼函式出錯不能讓讀取執行緒掛掉
                pass

    def _finish(self, status: str) -> None:
        """設定最終狀態並通知（只會生效一次）。"""
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self.status = status
        # 先送出結束訊息、處理完畢後才讓 wait() 返回。
        # 順序反過來的話，呼叫端（例如命令列）可能在回呼還在印訊息時就結束程式，
        # Python 關閉時遇到背景執行緒正在寫 stdout，會直接崩潰（Fatal Python error）。
        try:
            self._emit(RunnerMessage("exit", status))
        finally:
            self._done.set()

    def _read_loop(self) -> None:
        """在背景執行緒中持續讀取子行程送來的訊息，直到子行程結束。"""
        process = self._process
        assert process is not None
        while not self._finished:
            try:
                item = self._queue.get(timeout=0.1)
            except queue_module.Empty:
                if not process.is_alive():
                    # 子行程已結束但沒有送出 exit 訊息（例如被強制終止或直譯器崩潰）。
                    # 再多等一下，把殘留在佇列中的訊息讀完。
                    try:
                        item = self._queue.get(timeout=0.3)
                    except (queue_module.Empty, OSError, EOFError):
                        if self._stop_event.is_set():
                            self._finish("killed")
                        else:
                            # 沒人要求停止卻意外結束：通常是子行程在執行腳本前就啟動失敗
                            # （例如打包設定錯誤）。一定要附上原因，否則使用者只看到「錯誤」。
                            self._emit(RunnerMessage(
                                "error",
                                f"腳本行程意外結束（結束代碼 {process.exitcode}），"
                                "可能是執行環境啟動失敗",
                            ))
                            self._finish("error")
                        return
                else:
                    continue
            except (OSError, EOFError, ValueError):
                # 子行程被強制終止時，佇列可能已損毀
                self._finish("killed")
                return

            kind = item[0]
            if kind == "status":
                if item[1] == "running" and self.status == "starting":
                    self.status = "running"
                self._emit(RunnerMessage("status", item[1]))
            elif kind == "log":
                _, level, text, stamp = item
                self._emit(RunnerMessage("log", (level, text), stamp))
            elif kind == "error":
                self._emit(RunnerMessage("error", item[1]))
            elif kind == "line":
                self._emit(RunnerMessage("line", item[1]))
            elif kind == "exit":
                process.join(2.0)
                self._finish(item[1])
                return


def release_stuck_inputs() -> None:
    """
    放開所有「目前按著」的修飾鍵與滑鼠鍵。

    用在腳本被強制終止之後：子行程來不及執行清理，按下的 Ctrl、Shift 或滑鼠左鍵
    可能卡住，導致整台電腦操作異常。這裡檢查實際狀態，對按著的鍵送出放開事件。
    """
    from bw import _win32 as w32
    from bw import keycodes
    from bw.keyboard import _key_input, _send_inputs
    from bw.mouse import _BUTTONS, BUTTON_VKS, _send

    for vk in keycodes.MODIFIER_VKS:
        if w32.GetAsyncKeyState(vk) & 0x8000:
            try:
                _send_inputs([_key_input(vk, up=True)])
            except OSError:
                pass
    for name, vk in BUTTON_VKS.items():
        if w32.GetAsyncKeyState(vk) & 0x8000:
            _, up, data = _BUTTONS[name]
            try:
                _send(up, data=data)
            except OSError:
                pass
