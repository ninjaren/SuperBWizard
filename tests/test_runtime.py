"""執行期控制（停止、暫停、延遲）的測試。"""

import threading
import time

import pytest

from bw import runtime


@pytest.fixture
def events():
    """安裝停止／暫停事件與日誌收集，測試完還原成沒有 Runner 的狀態。"""
    stop, pause = threading.Event(), threading.Event()
    logs = []
    runtime.install(stop, pause, lambda level, text: logs.append((level, text)))
    yield stop, pause, logs
    runtime.install()  # 還原成沒有 Runner 的狀態


def test_checkpoint_without_runner_does_nothing():
    runtime.install()
    runtime.checkpoint()  # 不應該丟例外


def test_sleep_duration(events):
    """sleep 等待的時間正確。"""
    start = time.perf_counter()
    runtime.sleep(0.2)
    assert 0.18 <= time.perf_counter() - start < 0.5


def test_stop_interrupts_sleep(events):
    """停止時 sleep 馬上中斷，丟出 ScriptStopped。"""
    stop, _, _ = events
    threading.Timer(0.1, stop.set).start()
    start = time.perf_counter()
    with pytest.raises(runtime.ScriptStopped):
        runtime.sleep(10)
    assert time.perf_counter() - start < 1.0


def test_script_stopped_not_caught_by_except_exception(events):
    """ScriptStopped 不是 Exception 的子類別，腳本的 except Exception 攔不到。"""
    stop, _, _ = events
    stop.set()
    with pytest.raises(runtime.ScriptStopped):
        try:
            runtime.checkpoint()
        except Exception:  # noqa: BLE001 - 使用者常見寫法，不應該攔到停止
            pytest.fail("ScriptStopped 被 except Exception 攔截了")


def test_pause_time_not_counted(events):
    """暫停的時間不算在 sleep 的時間裡。"""
    _, pause, _ = events
    pause.set()
    threading.Timer(0.3, pause.clear).start()
    start = time.perf_counter()
    runtime.sleep(0.2)
    # 0.3 秒暫停 + 0.2 秒延遲
    assert time.perf_counter() - start >= 0.48


def test_log_goes_to_sink(events):
    """log() 的內容（多個參數用空白連接）送到日誌收集函式。"""
    _, _, logs = events
    runtime.log("a", 1, level="warning")
    assert logs == [("warning", "a 1")]


def test_cleanup_handlers_run_even_if_one_fails():
    """結束時的清理函式：其中一個出錯，其他的仍然會執行。"""
    called = []

    def bad():
        raise RuntimeError("boom")

    runtime.register_cleanup(bad)
    runtime.register_cleanup(lambda: called.append(True))
    runtime.run_cleanup()
    assert called == [True]
    runtime._cleanup_handlers[:] = [h for h in runtime._cleanup_handlers if h is not bad]
