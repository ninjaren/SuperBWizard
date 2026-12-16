"""Runner 子行程的測試：正常結束、日誌、錯誤回報、停止、強制終止、暫停。"""

import textwrap
import time

import pytest

from bwapp.runner import RunnerMessage, ScriptRunner


def _write_script(tmp_path, code: str):
    """在 tmp_path/腳本/main.py 寫入一段程式（去掉共同的縮排），回傳路徑。"""
    folder = tmp_path / "腳本"
    folder.mkdir(exist_ok=True)
    path = folder / "main.py"
    path.write_text(textwrap.dedent(code), encoding="utf-8")
    return path


def _run(path):
    """開始執行腳本，回傳 Runner 與收集訊息的清單。"""
    messages: list[RunnerMessage] = []
    runner = ScriptRunner(path, on_message=messages.append)
    runner.start()
    return runner, messages


def _logs(messages):
    return [m.data for m in messages if m.kind == "log"]


def test_finished_with_logs_and_print(tmp_path):
    """正常結束：log() 與 print() 的輸出都收得到，等級正確。"""
    path = _write_script(tmp_path, """
        from bw import *
        log("哈囉")
        print("from print")
        log("警告", level="warning")
    """)
    runner, messages = _run(path)
    assert runner.wait(20) == "finished"
    assert ("info", "哈囉") in _logs(messages)
    assert ("print", "from print") in _logs(messages)
    assert ("warning", "警告") in _logs(messages)
    assert messages[-1].kind == "exit" and messages[-1].data == "finished"


def test_wait_returns_after_exit_callback(tmp_path):
    """wait() 要等「結束訊息的回呼」處理完才返回，否則呼叫端結束程式時回呼可能還在印東西。"""
    path = _write_script(tmp_path, "from bw import *\n1 / 0\n")
    handled = []

    def on_message(msg):
        """收到 exit 時故意慢一點處理，確認 wait() 會等它處理完。"""
        if msg.kind == "exit":
            time.sleep(0.5)          # 模擬慢速的輸出
            handled.append(msg.data)

    runner = ScriptRunner(path, on_message=on_message)
    runner.start()
    assert runner.wait(20) == "error"
    assert handled == ["error"]


def test_script_dir_is_cwd(tmp_path):
    """腳本執行時的工作目錄就是腳本資料夾。"""
    path = _write_script(tmp_path, """
        import os
        from bw import *
        log(os.getcwd() == str(script_dir()))
    """)
    runner, messages = _run(path)
    assert runner.wait(20) == "finished"
    assert ("info", "True") in _logs(messages)


def test_error_traceback_is_trimmed(tmp_path):
    """出錯時的堆疊只有使用者的腳本，沒有 Runner 自己的部分。"""
    path = _write_script(tmp_path, """
        x = 1
        raise ValueError("出錯了")
    """)
    runner, messages = _run(path)
    assert runner.wait(20) == "error"
    errors = [m.data for m in messages if m.kind == "error"]
    assert len(errors) == 1
    assert "ValueError: 出錯了" in errors[0]
    assert "line 3" in errors[0]
    # Runner 自己的堆疊不應該出現在錯誤訊息中
    assert "runpy" not in errors[0] and "child.py" not in errors[0]


def test_syntax_error_has_no_runner_frames(tmp_path):
    """語法錯誤：訊息裡有檔名，沒有 runpy、child.py 的堆疊。"""
    path = _write_script(tmp_path, "x = (\n")
    runner, messages = _run(path)
    assert runner.wait(20) == "error"
    errors = [m.data for m in messages if m.kind == "error"]
    assert "SyntaxError" in errors[0] and "main.py" in errors[0]
    assert "runpy" not in errors[0] and "child.py" not in errors[0]


def test_abrupt_exit_reports_reason(tmp_path):
    """腳本用 os._exit 直接結束、沒有送出 exit 訊息時，Runner 自己補上錯誤原因（結束代碼）。"""
    path = _write_script(tmp_path, """
        import os
        os._exit(3)
    """)
    runner, messages = _run(path)
    assert runner.wait(20) == "error"
    errors = [m.data for m in messages if m.kind == "error"]
    assert errors and "結束代碼 3" in errors[0]


def test_cooperative_stop(tmp_path):
    """停止時腳本在 sleep 裡結束，而且 except Exception 攔不到停止。"""
    path = _write_script(tmp_path, """
        from bw import *
        log("start")
        try:
            while True:
                sleep(0.1)
        except Exception:
            log("不應該被 except Exception 攔到")
    """)
    runner, messages = _run(path)
    _wait_for_log(messages, ("info", "start"))
    start = time.perf_counter()
    assert runner.stop() == "stopped"
    assert time.perf_counter() - start < 2.0
    assert ("info", "不應該被 except Exception 攔到") not in _logs(messages)


def test_hard_kill_busy_loop(tmp_path):
    """純計算的無窮迴圈沒有檢查點：等一下還沒停就強制終止。"""
    # 純計算的無窮迴圈，沒有任何檢查點，只能強制終止
    path = _write_script(tmp_path, """
        from bw import *
        log("start")
        while True:
            pass
    """)
    runner, messages = _run(path)
    _wait_for_log(messages, ("info", "start"))
    assert runner.stop(grace=0.5) == "killed"
    assert not runner.is_running


def test_pause_and_resume(tmp_path):
    """暫停期間沒有新的輸出，繼續之後接著執行。"""
    path = _write_script(tmp_path, """
        from bw import *
        for i in range(1000):
            log(i)
            sleep(0.02)
    """)
    runner, messages = _run(path)
    _wait_for_log(messages, ("info", "3"))
    runner.pause()
    time.sleep(0.3)  # 讓已經在路上的訊息送達
    count = len(_logs(messages))
    time.sleep(0.5)
    assert len(_logs(messages)) == count, "暫停期間不應該有新的日誌"
    runner.resume()
    time.sleep(0.3)
    assert len(_logs(messages)) > count
    assert runner.stop() == "stopped"


def test_line_tracing(tmp_path):
    """開啟追蹤時回報執行到第幾行（包括腳本裡的函式內部）。"""
    path = _write_script(tmp_path, """
        from bw import *

        def helper():
            sleep(0.5)       # 第 5 行

        sleep(0.5)           # 第 7 行
        helper()
    """)
    messages: list[RunnerMessage] = []
    runner = ScriptRunner(path, on_message=messages.append, trace_lines=True)
    runner.start()
    assert runner.wait(20) == "finished"
    lines = [m.data for m in messages if m.kind == "line"]
    # 長時間停留的兩行一定要被回報到，函式內部也要能追蹤
    assert 7 in lines and 5 in lines


def test_no_line_messages_by_default(tmp_path):
    """預設不追蹤行號（不影響執行速度）。"""
    path = _write_script(tmp_path, "from bw import *\nsleep(0.3)\n")
    runner, messages = _run(path)
    assert runner.wait(20) == "finished"
    assert not [m for m in messages if m.kind == "line"]


def test_missing_script(tmp_path):
    with pytest.raises(FileNotFoundError):
        ScriptRunner(tmp_path / "nope.py")


def _wait_for_log(messages, entry, timeout=20.0):
    """等到收到某一筆日誌；等太久就讓測試失敗並列出收到的訊息。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if entry in _logs(messages):
            return
        time.sleep(0.02)
    raise AssertionError(f"等不到日誌 {entry!r}，目前收到：{messages!r}")
