"""
AI 接口 6.2：執行與除錯、AI 改過的程式碼執行前要確認（docs/AI_INTERFACE_PLAN.md 第 4.2、5.2 節）。

1. ai/state.py：「AI 改過、還沒確認」的紀錄（不需要 GUI）
2. 執行結果的格式、命令列擋下沒確認的腳本
3. 開著的 Button Wizard：AI 執行腳本、確認對話框、逾時、取消、排程、中斷連線
"""

from __future__ import annotations

import threading
import time

import pytest
from test_mcp import _in_thread, _wait_until

from bwapp.ai import tools
from bwapp.ai.state import AiState, confirm_required, folder_hash
from bwapp.library import ScriptLibrary


# ===========================================================================
# 1. AI 改過的紀錄
# ===========================================================================
@pytest.fixture
def lib(tmp_path):
    library = ScriptLibrary(tmp_path / "scripts")
    library.root.mkdir()
    return library


def _ai_write(state: AiState, library: ScriptLibrary, name: str, code: str) -> None:
    """模擬 AI 用 write_script 寫入 main.py（和 tools.py 呼叫 ToolContext 的順序一樣）。"""
    info = library.get(name)
    state.before_write(name, info.folder if info else library.root / name)
    if info is None:
        library.create(name, code)
    else:
        info.main_file.write_text(code, encoding="utf-8", newline="\n")
    state.after_write(name, library.get(name).folder, "測試 AI")


def test_user_scripts_never_need_confirm(lib):
    """使用者自己改的腳本：執行前不用確認。"""
    state = AiState(lib.root)
    info = lib.create("自己的", "log(1)\n")
    info.main_file.write_text("log(2)\n", encoding="utf-8")         # 使用者自己改的
    assert not state.needs_confirm("自己的", info.folder)


def test_ai_changes_need_confirm_until_approved(lib):
    """AI 改過的腳本要確認；確認過的版本是 AI 第一次修改前的版本，確認後就不用再問。"""
    state = AiState(lib.root)
    lib.create("s", "log('使用者')\n")
    _ai_write(state, lib, "s", "log('AI 1')\n")
    _ai_write(state, lib, "s", "log('AI 2')\n")
    folder = lib.get("s").folder
    assert state.needs_confirm("s", folder)
    assert state.entry("s")["client"] == "測試 AI"
    # 確認過的版本是 AI 第一次修改前的（使用者的）版本，差異才會包含 AI 所有的修改
    assert state.approved_files("s") == {"main.py": b"log('\xe4\xbd\xbf\xe7\x94\xa8\xe8\x80\x85')\n"}

    state.approve("s", folder)
    assert not state.needs_confirm("s", folder)
    assert state.approved_files("s") == {"main.py": b"log('AI 2')\n"}
    # 確認之後 AI 再改：差異是相對於剛剛確認的版本
    _ai_write(state, lib, "s", "log('AI 3')\n")
    assert state.needs_confirm("s", folder)
    assert state.approved_files("s") == {"main.py": b"log('AI 2')\n"}


def test_new_script_by_ai_and_revert(lib):
    """AI 新建的腳本沒有確認過的版本；使用者把內容改回確認過的版本時，就不用再確認。"""
    state = AiState(lib.root)
    _ai_write(state, lib, "新的", "log('AI')\n")
    folder = lib.get("新的").folder
    assert state.needs_confirm("新的", folder)
    assert state.approved_files("新的") is None              # 沒有確認過的版本：顯示整份程式碼

    lib.create("改回來", "x = 1\n")
    _ai_write(state, lib, "改回來", "x = 2\n")
    lib.get("改回來").main_file.write_text("x = 1\n", encoding="utf-8", newline="\n")   # 使用者從備份還原
    assert not state.needs_confirm("改回來", lib.get("改回來").folder)
    assert state.entry("改回來") is None                      # 紀錄自動清掉

    lib.create("一樣", "y = 1\n")
    _ai_write(state, lib, "一樣", "y = 1\n")                   # AI 寫入一樣的內容：不需要確認
    assert state.entry("一樣") is None


def test_state_counts_all_python_files_and_follows_rename(lib):
    """所有 .py 檔都算（其他檔案不算），而且腳本改名後紀錄跟著走。"""
    state = AiState(lib.root)
    info = lib.create("多檔", "import helper\n")
    state.before_write("多檔", info.folder)
    (info.folder / "helper.py").write_text("x = 1\n", encoding="utf-8")
    state.after_write("多檔", info.folder)
    assert state.needs_confirm("多檔", info.folder)          # 其他 .py 檔也算（main.py 會 import 它）
    before = folder_hash(info.folder)
    (info.folder / "data.txt").write_text("不算", encoding="utf-8")
    assert folder_hash(info.folder) == before                # 只算 .py 檔

    lib.rename("多檔", "改名")
    state.rename("多檔", "改名")
    assert state.needs_confirm("改名", lib.get("改名").folder)
    state.forget("改名")
    assert state.entry("改名") is None


def test_confirm_required_setting(tmp_path):
    """settings.ini 的 ai/confirm：沒有設定或讀不懂時預設要確認。"""
    root = tmp_path / "scripts"
    assert confirm_required(root) is True                    # 沒有設定檔：預設要確認
    (tmp_path / "settings.ini").write_text("[ai]\nconfirm=false\n", encoding="utf-8")
    assert confirm_required(root) is False
    (tmp_path / "settings.ini").write_bytes(b"\xff\xfe [[[")
    assert confirm_required(root) is True                    # 讀不懂：當作要確認（比較安全）


# ===========================================================================
# 2. 結果格式、命令列
# ===========================================================================
def test_run_result_shortens_long_logs():
    logs = [(0.0, "info", f"第 {n} 行") for n in range(500)]
    result = tools.run_result("長", "finished", seconds=1.234, waited=3, logs=logs)
    data = result.data
    assert len(data["log"]) == tools.RUN_LOG_HEAD + tools.RUN_LOG_TAIL + 1
    assert "省略 300 行" in data["log"][tools.RUN_LOG_HEAD]
    assert data["log"][-1].endswith("第 499 行")
    assert not result.is_error and "執行了 1.2 秒" in result.text and "等了 3 秒" in result.text

    failed = tools.run_result("錯", "error", seconds=0.5, waited=0, logs=[], error="Traceback...\nNameError",
                              error_line=3)
    assert not failed.is_error and "main.py 第 3 行" in failed.text and failed.data["error_line"] == 3
    rejected = tools.run_result("拒", "rejected", seconds=None, waited=0, logs=[])
    assert rejected.is_error and "使用者拒絕執行" in rejected.text


def test_cli_refuses_unconfirmed_script(lib, capsys):
    """命令列不能執行 AI 改過、還沒確認的腳本；確認後就可以。"""
    from bwapp import cli

    state = AiState(lib.root)
    _ai_write(state, lib, "ai", "from bw import *\nlog('AI')\n")
    code = cli.main(["--scripts-dir", str(lib.root), "run", "ai", "--no-hotkeys"])
    assert code == cli.EXIT_USAGE
    assert "被 AI 改過、還沒確認" in capsys.readouterr().err
    state.approve("ai", lib.get("ai").folder)
    assert cli._unconfirmed_ai_change(lib, lib.get("ai").main_file) is None


def test_level_two_tools_hidden_without_permission():
    """沒有開放第二級權限時看不到執行、排程工具；工具標註與時間上限正確。"""
    names = {t["name"] for t in tools.list_tools(1)}
    assert "run_script" not in names and "set_schedules" not in names
    run = next(t for t in tools.list_tools(2) if t["name"] == "run_script")
    assert run["annotations"]["openWorldHint"] is True and run["annotations"]["destructiveHint"] is True
    assert run["inputSchema"]["properties"]["timeout"]["maximum"] == 600


# ===========================================================================
# 3. 開著的 Button Wizard
# ===========================================================================
@pytest.fixture
def backend(gui):
    from bwapp.ai.proxy import AppBackend

    b = AppBackend(gui.library.root, launch=False)
    b.set_client("測試 AI 2.0")
    assert _in_thread(b.list_tools)
    return b


def _start_call(backend, name, args, call_id=None):
    """在背景執行緒呼叫工具（它會等腳本跑完或使用者確認），主執行緒可以同時操作對話框。"""
    box: dict = {}

    def target():
        box["value"] = backend.call_tool(name, args, call_id=call_id)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, box


def _finish(thread, box, timeout=60.0):
    _wait_until(lambda: not thread.is_alive(), timeout)
    return box["value"]


def _call(backend, name, args):
    return _finish(*_start_call(backend, name, args))


def _dialog(window):
    _wait_until(lambda: bool(window._confirm_dialogs))
    return window._confirm_dialogs[-1]


def test_ai_runs_users_own_script_without_asking(gui, backend):
    """AI 執行使用者自己的腳本：不跳確認，日誌與結果都正確。"""
    result = _call(backend, "run_script", {"name": "舊腳本"})
    data = result["structuredContent"]
    assert not result["isError"] and data["status"] == "finished"
    assert any("舊" in line for line in data["log"])
    assert "=== AI（測試 AI 2.0）：開始執行「舊腳本」 ===" in gui.log.toPlainText()
    assert "AI：執行「舊腳本」的結果：執行完畢" in gui.log.toPlainText()


def test_ai_changed_script_asks_first(gui, backend):
    """AI 改過的腳本：清單上有 🤖 標記；AI 要執行時先問使用者，拒絕就不執行，同意就執行並記為已確認。"""
    code = "from bw import *\nlog('AI 寫的')\n"
    assert not _call(backend, "write_script", {"name": "AI腳本", "code": code})["isError"]
    _wait_until(lambda: gui._item_for("AI腳本") is not None)
    assert gui._item_for("AI腳本").text().startswith("🤖")
    assert "還沒確認" in gui._item_for("AI腳本").toolTip()

    # 使用者拒絕：沒有執行，AI 收到 rejected
    thread, box = _start_call(backend, "run_script", {"name": "AI腳本"})
    dialog = _dialog(gui)
    assert "整份程式碼" in dialog.body.toPlainText() and "log('AI 寫的')" in dialog.body.toPlainText()
    assert gui._is_busy()                                   # 對話框開著時不執行任何腳本
    dialog.reject()
    result = _finish(thread, box)
    assert result["isError"] and result["structuredContent"]["status"] == "rejected"
    assert not gui.bridge.is_running

    # 使用者同意：執行，標記清掉
    thread, box = _start_call(backend, "run_script", {"name": "AI腳本"})
    _dialog(gui).accept()
    result = _finish(thread, box)
    assert result["structuredContent"]["status"] == "finished"
    assert any("AI 寫的" in line for line in result["structuredContent"]["log"])
    assert not gui._item_for("AI腳本").text().startswith("🤖")
    assert gui.ai.state.entry("AI腳本") is None

    # 改了之後再執行：顯示差異
    _call(backend, "edit_script", {"name": "AI腳本", "old_text": "AI 寫的", "new_text": "AI 改的"})
    thread, box = _start_call(backend, "run_script", {"name": "AI腳本"})
    dialog = _dialog(gui)
    text = dialog.body.toPlainText()
    assert "- log('AI 寫的')" in text and "+ log('AI 改的')" in text
    # 「接下來都不用問」：這個連線之後不用再確認
    dialog.trust_box.setChecked(True)
    dialog.accept()
    assert _finish(thread, box)["structuredContent"]["status"] == "finished"
    _call(backend, "edit_script", {"name": "AI腳本", "old_text": "AI 改的", "new_text": "AI 又改了"})
    result = _call(backend, "run_script", {"name": "AI腳本"})
    assert result["structuredContent"]["status"] == "finished" and not gui._confirm_dialogs
    assert gui._item_for("AI腳本").text().startswith("🤖")   # 沒有問，所以還是「沒確認」


def test_unattended_and_user_runs_of_unconfirmed_script(gui, backend):
    """還沒確認的腳本：排程不執行並說明原因；使用者按執行時也要先確認。"""
    _call(backend, "write_script", {"name": "排程的", "code": "from bw import *\nlog('排程')\n"})
    # 排程：不執行，日誌說明原因
    gui._enqueue("排程的", "排程：每天 08:00")
    assert not gui.bridge.is_running
    assert "「排程的」被 AI 改過、還沒確認，排程：每天 08:00沒有執行" in gui.log.toPlainText()
    # 使用者按執行：也要確認；拒絕就不執行
    gui.refresh_scripts(select="排程的")
    gui.run_script()
    dialog = _dialog(gui)
    assert dialog.trust_box is None                         # 使用者自己執行時沒有「接下來都不用問」
    dialog.reject()
    _wait_until(lambda: not gui._confirm_dialogs)
    assert not gui.bridge.is_running and "沒有執行「排程的」" in gui.log.toPlainText()
    # 檢視 AI 的修改 → 標記為已確認：之後排程照常執行
    gui.ai.state.approve("排程的", gui.library.get("排程的").folder)
    gui._enqueue("排程的", "排程：每天 08:00")
    _wait_until(lambda: "排程：每天 08:00：開始執行「排程的」" in gui.log.toPlainText())
    _wait_until(lambda: not gui.bridge.is_running)


def test_confirmation_can_be_turned_off(gui, backend):
    """關掉確認後，AI 改過的腳本直接執行。"""
    gui.settings.setValue("ai/confirm", False)
    _call(backend, "write_script", {"name": "免確認", "code": "from bw import *\nlog('直接')\n"})
    result = _call(backend, "run_script", {"name": "免確認"})
    assert result["structuredContent"]["status"] == "finished" and not gui._confirm_dialogs


def test_errors_timeout_and_stop(gui, backend):
    """腳本出錯時回報錯誤行與訊息；超過時間限制時停止腳本並回報 timeout。"""
    gui.settings.setValue("ai/confirm", False)
    _call(backend, "write_script", {"name": "錯誤", "code": "from bw import *\nlog('a')\n\nundefined_name()\n"})
    data = _call(backend, "run_script", {"name": "錯誤"})["structuredContent"]
    assert data["status"] == "error" and data["error_line"] == 4 and "NameError" in data["error"]

    _call(backend, "write_script", {"name": "很久", "code": "from bw import *\nlog('開始')\nsleep(60)\n"})
    started = time.monotonic()
    result = _call(backend, "run_script", {"name": "很久", "timeout": 2})
    assert result["isError"] and result["structuredContent"]["status"] == "timeout"
    assert time.monotonic() - started < 20

    # 另一個執行等著的時候：get_status 看得到，stop_script 停得掉
    thread, box = _start_call(backend, "run_script", {"name": "很久", "timeout": 120})
    _wait_until(lambda: gui.bridge.is_running and gui.bridge.status == "running")
    status = _call(backend, "get_status", {})["structuredContent"]
    assert status["running"]["name"] == "很久" and status["running"]["started_by"].startswith("AI")
    stop = _call(backend, "stop_script", {})["structuredContent"]
    assert stop["stopped"] and stop["name"] == "很久"
    assert _finish(thread, box)["structuredContent"]["status"] == "stopped"
    assert _call(backend, "stop_script", {})["structuredContent"]["stopped"] is False


def test_run_code(gui, backend):
    """run_code：先讓使用者看程式碼，同意後執行並回傳日誌；暫存的腳本用完就刪掉。"""
    thread, box = _start_call(backend, "run_code", {"code": "log('一小段', 1 + 1)"})
    dialog = _dialog(gui)
    assert "log('一小段', 1 + 1)" in dialog.body.toPlainText()
    dialog.accept()
    data = _finish(thread, box)["structuredContent"]
    assert data["status"] == "finished" and any("一小段 2" in line for line in data["log"])
    assert data["name"] == "AI 的程式"
    from bwapp.ai.paths import run_code_dir
    assert not any(run_code_dir(gui.library.root).glob("*/main.py"))     # 暫存的程式用完就刪掉

    # 錯誤的行號是 AI 給的程式碼的行號（不算自動加上的 from bw import *）
    gui.ai.trust(gui.ai.sessions[0])
    data = _call(backend, "run_code", {"code": "x = 1\nboom()\n"})["structuredContent"]
    assert data["status"] == "error" and data["error_line"] == 2


def test_cancel_and_disconnect(gui, backend):
    """AI 取消呼叫時關閉確認對話框；使用者「中斷並暫停」時停止 AI 啟動的腳本。"""
    # AI 工具取消：關閉還在等的確認對話框
    thread, box = _start_call(backend, "run_code", {"code": "log('x')"}, call_id="7")
    _dialog(gui)
    _in_thread(lambda: backend.cancel("7"))
    _wait_until(lambda: not gui._confirm_dialogs)
    assert _finish(thread, box)["structuredContent"]["status"] == "cancelled"

    # 中斷並暫停：停止 AI 啟動的腳本
    gui.ai.trust(gui.ai.sessions[0])
    thread, box = _start_call(backend, "run_code", {"code": "sleep(60)", "timeout": 120})
    _wait_until(lambda: gui.bridge.is_running and gui.bridge.status == "running")
    gui.ai.disconnect_all()
    _wait_until(lambda: not gui.bridge.is_running)
    result = _finish(thread, box)
    assert result["isError"]
    gui.ai.resume()


def test_schedules(gui, backend):
    """set_schedules：格式錯誤直接回報；正確的要使用者確認，拒絕不改、同意才套用。"""
    assert _call(backend, "list_schedules", {})["structuredContent"]["scripts"] == []
    bad = _call(backend, "set_schedules", {"name": "舊腳本", "schedules": [{"kind": "daily", "time": "25:00"}]})
    assert bad["isError"] and "第 1 個排程有誤" in bad["content"][0]["text"]

    new = [{"kind": "daily", "time": "08:30", "weekdays": [0, 1, 2, 3, 4]}]
    thread, box = _start_call(backend, "set_schedules", {"name": "舊腳本", "schedules": new})
    dialog = _dialog(gui)
    assert "08:30" in dialog.body.toPlainText() and "（沒有排程）" in dialog.body.toPlainText()
    dialog.reject()
    result = _finish(thread, box)
    assert result["isError"] and "拒絕" in result["content"][0]["text"]
    assert gui.library.get("舊腳本").schedules == []

    thread, box = _start_call(backend, "set_schedules", {"name": "舊腳本", "schedules": new})
    _dialog(gui).accept()
    result = _finish(thread, box)
    assert not result["isError"] and result["structuredContent"]["applied"]
    assert [s.time for s in gui.library.get("舊腳本").schedules] == ["08:30"]
    listed = _call(backend, "list_schedules", {"name": "舊腳本"})["structuredContent"]
    assert listed["scripts"][0]["schedules"][0]["next_run"] and listed["paused"] is False


def test_permission_toggle_hides_level_two(gui, backend):
    """使用者關掉第二級權限：通知 AI 工具清單改變，執行工具消失、呼叫也被拒絕。"""
    changed = threading.Event()
    backend.on_tools_changed = changed.set
    gui.ai.set_options(True, False, True)
    _wait_until(changed.is_set)
    names = {t["name"] for t in _in_thread(backend.list_tools)}
    assert "write_script" in names and "run_script" not in names
    from bwapp.ai.protocol import UnknownToolError

    with pytest.raises(UnknownToolError):        # 沒有開放的工具：當作沒有這個工具
        _in_thread(lambda: backend.call_tool("run_script", {"name": "舊腳本"}))
