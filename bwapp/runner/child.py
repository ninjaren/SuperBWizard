"""
子行程端：實際執行使用者腳本的地方。

這個模組由 multiprocessing 在新的 Python 行程中匯入並呼叫 child_main()。
它負責：
1. 把 bw 的執行期控制（停止/暫停事件、日誌）接上主程式。
2. 把腳本的 print() 輸出也轉送到主程式。
3. 執行腳本，並把結果（正常結束、被停止、發生錯誤）回報給主程式。
"""

from __future__ import annotations

import os
import runpy
import sys
import time
import traceback
from pathlib import Path
from typing import Any


class _QueueWriter:
    """
    取代 sys.stdout / sys.stderr，把 print() 的輸出一行一行送回主程式。
    不完整的一行會先暫存，直到收到換行或 flush 才送出。
    """

    def __init__(self, queue: Any, level: str):
        """queue：送回主程式的訊息佇列；level：這些輸出的等級（stdout 是 info，stderr 是 error）。"""
        self._queue = queue
        self._level = level
        self._buffer = ""

    def write(self, text: str) -> int:
        """收到輸出：每遇到換行就送出一行，剩下不完整的部分先留著。回傳寫入的字數（和檔案的 write 一樣）。"""
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._queue.put(("log", self._level, line, time.time()))
        return len(text)

    def flush(self) -> None:
        """把暫存中還沒換行的部分也送出去。"""
        if self._buffer:
            self._queue.put(("log", self._level, self._buffer, time.time()))
            self._buffer = ""

    def isatty(self) -> bool:
        """不是終端機（有些套件會依這個決定要不要輸出顏色碼）。"""
        return False


def _format_user_traceback(exc: BaseException, script_path: str) -> str:
    """
    格式化例外訊息，並裁掉 Runner 自己的堆疊（runpy、child.py），
    讓使用者只看到自己腳本裡出錯的位置。
    """
    tb_exc = traceback.TracebackException.from_exception(exc)
    frames = tb_exc.stack
    script = os.path.normcase(os.path.abspath(script_path))
    # 從第一個屬於使用者腳本的堆疊開始保留
    for i, frame in enumerate(frames):
        if os.path.normcase(os.path.abspath(frame.filename)) == script:
            del frames[:i]
            break
    else:
        # 完全沒有使用者腳本的堆疊：通常是語法錯誤，腳本根本還沒開始執行。
        # 出錯的檔名與行號已經包含在 SyntaxError 本身的訊息裡，堆疊全部是 Runner 的，直接拿掉。
        if isinstance(exc, SyntaxError):
            frames.clear()
    return "".join(tb_exc.format())


class _LineTracer:
    """
    追蹤腳本目前執行到第幾行，讓編輯器可以標示「正在執行的行」。

    做法：
    - 用 sys.settrace 掛上追蹤函式，但只追蹤使用者腳本檔案裡的程式碼；
      bw 內部、標準函式庫的程式碼一律跳過，盡量降低對執行速度的影響。
    - 追蹤函式只記下行號，由另一個執行緒每 0.1 秒檢查一次，
      行號有變才送給主程式，避免迴圈很快時塞爆訊息佇列。
    """

    INTERVAL = 0.1

    def __init__(self, script_file: str, queue: Any):
        """script_file：使用者腳本的完整路徑（只追蹤這個檔案）；queue：送回主程式的訊息佇列。"""
        self._file = script_file
        self._queue = queue
        self._line = 0
        self._running = False

    def _global_trace(self, frame, event, arg):
        """每進入一個新的函式都會被呼叫：只追蹤腳本檔案裡的函式，其他的回傳 None 不追蹤內部。"""
        if frame.f_code.co_filename != self._file:
            return None
        self._line = frame.f_lineno
        return self._local_trace

    def _local_trace(self, frame, event, arg):
        """腳本檔案裡的函式每執行一行都會呼叫這裡：只記下行號（要非常快）。"""
        if event == "line":
            self._line = frame.f_lineno
        return self._local_trace

    def _report_loop(self) -> None:
        """背景執行緒：每 INTERVAL 秒看一次行號，有變才送給主程式。"""
        last = 0
        while self._running:
            line = self._line
            if line != last:
                self._queue.put(("line", line))
                last = line
            time.sleep(self.INTERVAL)

    def start(self) -> None:
        """開始追蹤（回報執行緒與 settrace）。"""
        import threading

        self._running = True
        threading.Thread(target=self._report_loop, name="bw-line-tracer", daemon=True).start()
        sys.settrace(self._global_trace)

    def stop(self) -> None:
        """停止追蹤。"""
        sys.settrace(None)
        self._running = False


def child_main(script_path: str, queue: Any, stop_event: Any, pause_event: Any,
               trace_lines: bool = False) -> None:
    """
    子行程的進入點。

    script_path：要執行的 .py 檔完整路徑。
    queue：送訊息回主程式用的 multiprocessing.Queue。
    stop_event / pause_event：主程式控制停止與暫停的 multiprocessing.Event。
    trace_lines：是否回報目前執行的行號（GUI 用來標示執行行，會讓腳本稍微變慢）。
    """
    status = "finished"
    script = Path(script_path).resolve()
    script_dir = script.parent

    # 先把輸出轉向，之後任何 print 或錯誤都會送回主程式
    sys.stdout = _QueueWriter(queue, "print")  # type: ignore[assignment]
    sys.stderr = _QueueWriter(queue, "error")  # type: ignore[assignment]

    try:
        import bw
        from bw import runtime

        runtime.install(
            stop_event=stop_event,
            pause_event=pause_event,
            log_sink=lambda level, text: queue.put(("log", level, text, time.time())),
            script_dir=script_dir,
        )

        # 讓腳本可以 import 同資料夾的其他模組，以及 libs/ 裡的額外套件
        os.chdir(script_dir)
        sys.path.insert(0, str(script_dir))
        libs = script_dir / "libs"
        if libs.is_dir():
            sys.path.insert(0, str(libs))

        queue.put(("status", "running"))
        tracer = _LineTracer(str(script), queue) if trace_lines else None
        try:
            if tracer:
                tracer.start()
            runpy.run_path(str(script), run_name="__main__")
        except (bw.ScriptStopped, KeyboardInterrupt):
            # KeyboardInterrupt：在主控台按 Ctrl+C 時，子行程也會收到，視同停止
            status = "stopped"
        except SystemExit as e:
            # 腳本呼叫 sys.exit()：代碼 0 或 None 視為正常結束
            if e.code not in (0, None):
                queue.put(("log", "warning", f"腳本以結束代碼 {e.code} 離開", time.time()))
        except BaseException as e:  # noqa: BLE001 - 任何錯誤都要回報給主程式
            status = "error"
            queue.put(("error", _format_user_traceback(e, str(script))))
        finally:
            if tracer:
                tracer.stop()
            # 放開腳本按著沒放的按鍵與滑鼠鍵
            runtime.run_cleanup()
    except BaseException as e:  # noqa: BLE001 - bw 本身載入失敗等狀況
        status = "error"
        queue.put(("error", "".join(traceback.format_exception(e))))
    finally:
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:  # noqa: BLE001
                pass
        queue.put(("exit", status))
        # 確保訊息都送出去之後才結束行程
        queue.close()
        queue.join_thread()
