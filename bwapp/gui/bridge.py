"""
Runner 與熱鍵的 Qt 橋接。

ScriptRunner 的訊息和熱鍵的回呼都發生在背景執行緒，而 Qt 規定只能在主執行緒操作介面。
這裡把它們轉成 Qt 訊號：從背景執行緒發出的訊號，Qt 會自動排隊到主執行緒再處理。
"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..runner import HotkeyError, HotkeyManager, RunnerMessage, ScriptRunner


class RunnerBridge(QObject):
    """包裝一個 ScriptRunner，把它的訊息轉成 Qt 訊號。同一時間只執行一個腳本。"""

    message = Signal(object)   # RunnerMessage

    def __init__(self, parent: QObject | None = None):
        """還沒執行過任何腳本時 runner 是 None。"""
        super().__init__(parent)
        self.runner: ScriptRunner | None = None

    @property
    def is_running(self) -> bool:
        """目前是否有腳本在執行（包括暫停中）。"""
        return self.runner is not None and self.runner.is_running

    @property
    def status(self) -> str:
        """目前腳本的狀態；沒有執行過時是 "idle"。"""
        return self.runner.status if self.runner else "idle"

    @property
    def script_path(self) -> Path | None:
        """目前（或最後一次）執行的腳本檔案。"""
        return self.runner.script_path if self.runner else None

    def start(self, script_path: str | Path, trace_lines: bool) -> None:
        """在子行程執行腳本。trace_lines=True 時回報目前執行到第幾行（編輯器會標示出來）。"""
        if self.is_running:
            raise RuntimeError("已經有腳本在執行中")
        # message.emit 會在 Runner 的讀取執行緒中被呼叫，Qt 會自動轉到主執行緒
        self.runner = ScriptRunner(script_path, on_message=self.message.emit, trace_lines=trace_lines)
        self.runner.start()

    def stop(self) -> None:
        """要求停止（不會卡住介面；stop() 最多會等幾秒，所以放到背景執行緒）。"""
        runner = self.runner
        if runner is not None and runner.is_running:
            threading.Thread(target=runner.stop, name="bw-gui-stop", daemon=True).start()

    def toggle_pause(self) -> None:
        """暫停或繼續目前的腳本。"""
        if self.runner is not None:
            self.runner.toggle_pause()

    def stop_and_wait(self, timeout: float = 5.0) -> None:
        """關閉程式時使用：停止並等待結束。"""
        runner = self.runner
        if runner is not None and runner.is_running:
            runner.stop()
            runner.wait(timeout)


class HotkeyBridge(QObject):
    """全域熱鍵：按下時發出對應的 Qt 訊號。"""

    run_stop_pressed = Signal()
    pause_pressed = Signal()

    def __init__(self, parent: QObject | None = None):
        """run_stop_key／pause_key：目前註冊的熱鍵名稱（顯示在介面上）。"""
        super().__init__(parent)
        self._manager: HotkeyManager | None = None
        self.run_stop_key = ""
        self.pause_key = ""

    def start(self, run_stop_key: str, pause_key: str) -> None:
        """註冊熱鍵。失敗時丟出 HotkeyError（此時兩個熱鍵都不會生效）。"""
        self.stop()
        manager = HotkeyManager()
        manager.register(run_stop_key, self.run_stop_pressed.emit)
        manager.register(pause_key, self.pause_pressed.emit)
        manager.start()
        self._manager = manager
        self.run_stop_key, self.pause_key = run_stop_key, pause_key

    def stop(self) -> None:
        """取消註冊熱鍵（例如要換一組熱鍵、或程式結束時）。"""
        if self._manager is not None:
            self._manager.stop()
            self._manager = None

    @property
    def active(self) -> bool:
        """熱鍵是否註冊成功、正在作用。"""
        return self._manager is not None


__all__ = ["RunnerBridge", "HotkeyBridge", "HotkeyError", "RunnerMessage"]
