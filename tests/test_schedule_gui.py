"""
排程的介面測試（Qt offscreen 模式）：排程對話框、主視窗依排程執行腳本、等待佇列、
縮到系統匣、和其他程式溝通（同一份只開一個、工作排程器交給開著的 Button Wizard 執行）。

不會真的註冊 Windows 工作排程器：windows_tasks.register 換成假的。
"""

import datetime as dt
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, QTime
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QDialogButtonBox

from bwapp import instance
from bwapp.gui.app import create_app
from bwapp.library import ScriptLibrary
from bwapp.scheduler import Schedule, windows_tasks


@pytest.fixture(scope="module")
def app():
    return create_app(["test"])


def _wait_until(condition, timeout=20.0):
    """一邊處理 Qt 事件一邊等條件成立；超過時間就讓測試失敗。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("等待逾時")


@pytest.fixture
def library(tmp_path):
    """腳本庫：「a快」馬上結束，「b慢」要執行 1.2 秒。"""
    lib = ScriptLibrary(tmp_path / "scripts")
    lib.root.mkdir()
    lib.create("a快", code='from bw import *\nlog("a 執行了")\n')
    lib.create("b慢", code='from bw import *\nlog("b 開始")\nsleep(1.2)\nlog("b 結束")\n')
    return lib


@pytest.fixture
def window(app, library, tmp_path, monkeypatch):
    """主視窗；註冊 Windows 工作排程器改成只記在 window.registered 裡（不會真的建立工作）。"""
    from bwapp.gui.main_window import MainWindow

    registered = []
    monkeypatch.setattr(windows_tasks, "register",
                        lambda name, schedules, root: registered.append((name, list(schedules))) or True)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    w = MainWindow(library, settings, enable_hotkeys=False, enable_tray=False)
    w.registered = registered
    yield w
    w.bridge.stop_and_wait()
    w.editor.document().setModified(False)
    w._quitting = True
    w.close()


# ---------------------------------------------------------------------------
# 排程對話框
# ---------------------------------------------------------------------------
def test_schedule_dialog_builds_schedules(app, library):
    from bwapp.gui.schedule_ui import ScheduleDialog

    dialog = ScheduleDialog(library.get("a快"))
    assert dialog.list.count() == 0 and not dialog.editor.isEnabled()
    dialog.add_schedule()
    dialog.time_edit.setTime(QTime(8, 30))
    for day in (0, 2, 4):
        dialog.day_boxes[day].setChecked(True)
    assert dialog.schedules() == [Schedule(kind="daily", time="08:30", weekdays=(0, 2, 4))]
    assert dialog.list.item(0).text().startswith("每週一、三、五 08:30")

    dialog.add_schedule()
    dialog.kind_box.setCurrentIndex(dialog.kind_box.findData("interval"))
    assert not dialog.form.isRowVisible(dialog.time_edit) and dialog.form.isRowVisible(dialog.every_box)
    dialog.every_box.setValue(15)
    dialog.window_box.setChecked(True)
    dialog.start_edit.setTime(QTime(9, 0))
    dialog.end_edit.setTime(QTime(0, 0))            # 00:00 = 到當天結束
    dialog.windows_radio.setChecked(True)
    second = dialog.schedules()[1]
    assert (second.kind, second.every, second.time, second.until, second.mode) == ("interval", 15, "09:00", "",
                                                                                     "windows")
    ok = dialog.buttons.button(QDialogButtonBox.StandardButton.Ok)
    dialog.end_edit.setTime(QTime(8, 0))            # 結束比開始早：不能按確定
    assert "結束時間" in dialog.error_label.text() and not ok.isEnabled()
    dialog.end_edit.setTime(QTime(18, 0))
    assert ok.isEnabled()

    dialog.list.item(0).setCheckState(dialog.list.item(0).checkState().__class__.Unchecked)
    assert dialog.schedules()[0].enabled is False
    dialog.list.setCurrentRow(1)
    dialog.remove_schedule()
    assert len(dialog.schedules()) == 1


def test_schedule_dialog_loads_existing_and_reports_bad_entries(app, library):
    """排程對話框載入現有的排程，格式錯誤的那條顯示警告而且不出現在清單裡。"""
    from bwapp.gui.schedule_ui import ScheduleDialog
    from bwapp.library import load_meta, save_meta

    folder = library.root / "a快"
    meta = load_meta(folder)
    meta["schedules"] = [{"kind": "once", "date": "2030-01-02", "time": "07:15"}, {"kind": "壞掉"}]
    save_meta(folder, meta)
    dialog = ScheduleDialog(library.get("a快"))
    assert dialog.list.count() == 1 and dialog.kind_box.currentData() == "once"
    assert dialog.date_edit.date().toString("yyyy-MM-dd") == "2030-01-02"
    assert "1/2" in dialog.next_label.text() or "2030" in dialog.next_label.text()


# ---------------------------------------------------------------------------
# 主視窗依排程執行
# ---------------------------------------------------------------------------
def _set_schedules(window, name, schedules):
    window.library.save_schedules(name, schedules)
    window.refresh_scripts()


def test_schedule_fires_and_marks_list(window):
    """時間到時排程會執行腳本；清單上有 ⏰ 標記，狀態列顯示下一個排程。"""
    _set_schedules(window, "a快", [Schedule(kind="daily", time="08:30")])
    item = window._item_for("a快")
    assert item.text() == "⏰ a快" and "每天 08:30" in item.toolTip()
    assert window.schedule_label.text().startswith("下一個排程：a快")
    window.engine.reset(dt.datetime(2026, 12, 15, 8, 29, 58))
    window._check_schedules(dt.datetime(2026, 12, 15, 8, 30, 3))
    _wait_until(lambda: "執行完畢" in window.log.toPlainText())
    text = window.log.toPlainText()
    assert "排程：每天 08:30：開始執行「a快」" in text and "a 執行了" in text


def test_busy_schedules_wait_and_same_script_is_skipped(window):
    """有腳本在執行時，排程先排隊等；同一個腳本還沒執行完就略過這次。"""
    _set_schedules(window, "a快", [Schedule(kind="daily", time="08:30")])
    window.script_list.setCurrentRow(1)
    assert window.current.name == "b慢"
    window.run_script()                                           # 使用者自己執行 b
    _wait_until(lambda: "b 開始" in window.log.toPlainText())
    window.engine.reset(dt.datetime(2026, 12, 15, 8, 29, 58))
    window._check_schedules(dt.datetime(2026, 12, 15, 8, 30, 3))  # a 的排程時間到了，但 b 還在執行
    assert "等目前的工作結束後執行" in window.log.toPlainText()
    assert window._enqueue("b慢", "工作排程器").startswith("「b慢」上一次還沒執行完")
    _wait_until(lambda: "a 執行了" in window.log.toPlainText())
    text = window.log.toPlainText()
    assert text.index("b 結束") < text.index("a 執行了")             # b 結束後才執行 a


def test_paused_schedules_do_not_fire(window):
    """暫停排程時時間到也不執行，恢復後狀態列又顯示下一個排程。"""
    _set_schedules(window, "a快", [Schedule(kind="daily", time="08:30")])
    window.act_pause_schedules.setChecked(True)
    assert window.schedule_label.text() == "排程已暫停"
    window.engine.reset(dt.datetime(2026, 12, 15, 8, 29, 58))
    window._check_schedules(dt.datetime(2026, 12, 15, 8, 30, 3))
    QTest.qWait(300)
    assert not window.bridge.is_running and "開始執行" not in window.log.toPlainText()
    window.act_pause_schedules.setChecked(False)
    assert window.schedule_label.text().startswith("下一個排程")


def test_missed_schedule_is_logged(window):
    """錯過太久的排程（例如電腦睡眠）不補執行，只在日誌說明。"""
    _set_schedules(window, "a快", [Schedule(kind="daily", time="08:30")])
    window.engine.reset(dt.datetime(2026, 12, 15, 8, 0))
    window._check_schedules(dt.datetime(2026, 12, 15, 11, 0))
    assert "錯過了「a快」的排程" in window.log.toPlainText() and not window.bridge.is_running


def test_edit_schedules_saves_and_syncs_windows_task(window, monkeypatch):
    """修改排程時存進 meta.json，有交給工作排程器的排程就同步註冊或刪除工作。"""
    from bwapp.gui import main_window as mw

    wanted = [Schedule(kind="daily", time="09:00", mode="windows")]
    monkeypatch.setattr(mw.ScheduleDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(mw.ScheduleDialog, "schedules", lambda self: wanted)
    window.edit_schedules("a快")
    assert window.library.get("a快").schedules == wanted
    assert window.registered == [("a快", wanted)]
    # 改回只有 app 的排程：原本有 windows 排程，所以也要更新（刪除）工作
    wanted = [Schedule(kind="daily", time="09:00")]
    window.edit_schedules("a快")
    assert window.registered[-1] == ("a快", wanted)
    window.registered.clear()
    window.edit_schedules("a快")                    # 前後都沒有 windows 排程：不用動工作排程器
    assert window.registered == []


def test_rename_moves_windows_task(window, monkeypatch):
    """改名時刪除舊名稱的工作、用新名稱重新註冊。"""
    from PySide6.QtWidgets import QInputDialog

    _set_schedules(window, "a快", [Schedule(kind="daily", time="09:00", mode="windows")])
    window.registered.clear()
    window.script_list.setCurrentItem(window._item_for("a快"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("a改名", True))
    window.rename_script()
    assert [(name, len(s)) for name, s in window.registered] == [("a快", 0), ("a改名", 1)]


# ---------------------------------------------------------------------------
# 系統匣
# ---------------------------------------------------------------------------
def test_close_hides_to_tray_when_there_are_schedules(window):
    window._build_tray()             # offscreen 沒有真的系統匣，手動建立
    assert not window._should_hide_to_tray()        # 沒有排程：關閉就是真的關閉
    window.show()
    _set_schedules(window, "a快", [Schedule(kind="daily", time="08:30")])
    window.close()                   # 有排程：縮到系統匣，排程繼續檢查
    assert window.isHidden() and window.schedule_timer.isActive()
    window.bring_to_front()
    assert window.isVisible()
    window.act_close_to_tray.setChecked(False)
    assert not window._should_hide_to_tray()        # 取消勾選：關閉就是真的關閉
    window.act_close_to_tray.setChecked(True)
    window.quit_app()                # 系統匣選單的「結束」：一定真的關閉
    assert not window.isVisible() and not window.schedule_timer.isActive()


def test_instance_messages(window):
    """其他程式送來的請求：ping、執行腳本（找不到時回報錯誤）、不認識的指令。"""
    assert window.handle_instance_message({"cmd": "ping"}) == {"ok": True}
    assert window.handle_instance_message({"cmd": "run", "script": "沒有"})["ok"] is False
    reply = window.handle_instance_message({"cmd": "run", "script": "a快", "source": "工作排程器"})
    assert reply == {"ok": True, "message": "已交給開著的 Button Wizard 執行「a快」"}
    _wait_until(lambda: "工作排程器：開始執行「a快」" in window.log.toPlainText())
    assert window.handle_instance_message({"cmd": "跳舞"})["ok"] is False


def test_instance_server_round_trip(window, library):
    """真的透過具名管道連線：模擬第二次開啟、工作排程器的 run --via-app。"""
    from bwapp import cli
    from bwapp.gui.instance_server import InstanceServer

    assert instance.send(library.root, {"cmd": "ping"}, timeout=0.5) is None    # 還沒有人在等
    server = InstanceServer(library.root, window.handle_instance_message, window)
    assert server.listen()
    try:
        results = {}

        def client():
            results["ping"] = instance.send(library.root, {"cmd": "ping"})
            results["run"] = cli.main(["--scripts-dir", str(library.root), "run", "a快", "--via-app"])

        thread = threading.Thread(target=client)
        thread.start()
        _wait_until(lambda: not thread.is_alive())      # 用戶端等回覆時，主執行緒要處理 Qt 事件
        assert results == {"ping": {"ok": True}, "run": 0}
        _wait_until(lambda: "工作排程器：開始執行「a快」" in window.log.toPlainText())
    finally:
        server.close()
