"""
腳本執行期控制：停止、暫停、延遲、日誌。

運作方式：
- 腳本由 Runner 在獨立子行程中執行時，Runner 會呼叫 install() 注入
  stop_event、pause_event 與日誌輸出函式。
- 每個 bw API 內部都會呼叫 checkpoint()。checkpoint() 發現使用者按了停止，
  就丟出 ScriptStopped，腳本便會一路往外結束；發現暫停，就原地等待。
- 腳本直接用 `python main.py` 執行時（沒有 Runner），沒有任何事件，
  checkpoint() 什麼都不做，log() 直接印到主控台。
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol


class ScriptStopped(BaseException):
    """
    腳本被要求停止時丟出的例外。

    刻意繼承 BaseException 而不是 Exception：使用者常寫
    `try: ... except Exception: pass`，如果繼承 Exception 就會被吃掉，腳本停不下來。
    """


class _EventLike(Protocol):
    """threading.Event 與 multiprocessing.Event 共同的介面。"""

    def is_set(self) -> bool: ...


# 日誌輸出函式的型別：(等級, 文字) -> None
LogSink = Callable[[str, str], None]

# ---------------------------------------------------------------------------
# 執行期狀態（每個子行程各自一份）
# ---------------------------------------------------------------------------
_stop_event: _EventLike | None = None
_pause_event: _EventLike | None = None
_log_sink: LogSink | None = None
_script_dir: Path | None = None

# 腳本結束時要執行的清理函式（例如放開還按著的按鍵）
_cleanup_handlers: list[Callable[[], None]] = []
_cleanup_lock = threading.Lock()

# sleep() 每隔多久檢查一次停止/暫停，越小反應越快但越耗 CPU
_SLICE = 0.02


def install(
    stop_event: _EventLike | None = None,
    pause_event: _EventLike | None = None,
    log_sink: LogSink | None = None,
    script_dir: str | Path | None = None,
) -> None:
    """由 Runner 呼叫，注入控制事件與日誌輸出。腳本本身不需要呼叫。"""
    global _stop_event, _pause_event, _log_sink, _script_dir
    _stop_event = stop_event
    _pause_event = pause_event
    _log_sink = log_sink
    _script_dir = Path(script_dir).resolve() if script_dir else None


def script_dir() -> Path:
    """
    目前腳本所在的資料夾。
    找圖等函式會用它來解析相對路徑，例如 "images/ok.png"。
    沒有 Runner 時回傳目前工作目錄。
    """
    return _script_dir if _script_dir is not None else Path.cwd()


def is_stopping() -> bool:
    """是否已經被要求停止。腳本可以用它在長時間計算中自行檢查。"""
    return _stop_event is not None and _stop_event.is_set()


def is_paused() -> bool:
    """目前是否處於暫停狀態。"""
    return _pause_event is not None and _pause_event.is_set()


def checkpoint() -> None:
    """
    停止/暫停檢查點。

    - 已要求停止：丟出 ScriptStopped。
    - 暫停中：原地等待，直到恢復或被要求停止。
    所有 bw API 都會自動呼叫，腳本裡如果有很長的純計算迴圈，也可以自己呼叫。
    """
    # 沒有 Runner（直接用 python 執行腳本）：沒有停止／暫停可言
    if _stop_event is None:
        return
    if _stop_event.is_set():
        raise ScriptStopped()
    if _pause_event is not None and _pause_event.is_set():
        # 暫停中：每 0.05 秒看一次是否恢復；暫停時也要能按停止
        while _pause_event.is_set():
            if _stop_event.is_set():
                raise ScriptStopped()
            time.sleep(0.05)


def sleep(seconds: float) -> None:
    """
    延遲指定秒數（可以是小數，例如 0.5 = 500 毫秒）。

    和 time.sleep 不同：等待期間會持續檢查停止/暫停，
    所以腳本 sleep(60) 時按下停止，也會立刻結束。
    暫停的時間不計入延遲，恢復後會繼續等完剩下的時間。
    """
    checkpoint()
    remaining = max(0.0, float(seconds))
    while remaining > 0:
        # 切成很多 0.02 秒的小段睡，每段之間檢查停止／暫停
        step = min(_SLICE, remaining)
        start = time.perf_counter()
        time.sleep(step)
        # 扣掉「實際」睡了多久（time.sleep 可能睡得比要求的久一點），累計誤差才不會變大
        remaining -= time.perf_counter() - start
        # checkpoint 內如果暫停會等待，等待時間不會被扣掉（因為上面已經算完了）
        checkpoint()


def stop() -> None:
    """腳本主動結束自己（效果等同使用者按下停止）。"""
    raise ScriptStopped()


def log(*args: object, level: str = "info", sep: str = " ") -> None:
    """
    輸出日誌。有 Runner 時會顯示在主程式的日誌面板，否則印到主控台。

    level 可以是 "debug"、"info"、"warning"、"error"。
    """
    # 用法跟 print 一樣：多個參數用 sep 串起來
    text = sep.join(str(a) for a in args)
    if _log_sink is not None:
        _log_sink(level, text)
    else:
        stamp = time.strftime("%H:%M:%S")
        print(f"[{stamp}] [{level}] {text}", file=sys.stderr if level == "error" else sys.stdout)


# ---------------------------------------------------------------------------
# 清理機制
# ---------------------------------------------------------------------------
def register_cleanup(handler: Callable[[], None]) -> None:
    """註冊一個在腳本結束時執行的清理函式（mouse、keyboard 模組用來放開按鍵）。"""
    with _cleanup_lock:
        if handler not in _cleanup_handlers:
            _cleanup_handlers.append(handler)


def run_cleanup() -> None:
    """執行所有清理函式。任何一個失敗都不影響其他的。由 Runner 在腳本結束時呼叫。"""
    with _cleanup_lock:
        handlers = list(_cleanup_handlers)
    for handler in handlers:
        try:
            handler()
        except Exception:  # noqa: BLE001 - 清理階段不能讓例外中斷其他清理
            pass
