"""
AI 接口的協定與整條連線：

1. protocol.py 的 JSON-RPC 處理（用記憶體裡的 stdin／stdout，不啟動任何程式）；
2. 官方 MCP SDK 的客戶端啟動 `main.py mcp`，確認和官方實作相容（Button Wizard 沒開著的情況）；
3. 開著的 Button Wizard（Qt offscreen）＋ proxy.py 的 AppBackend：權限、編輯器同步、開關 AI 接口、中斷連線；
4. 完整的一條路：官方 SDK 客戶端 → main.py mcp 子行程 → 具名管道 → 開著的 Button Wizard。

官方 SDK（mcp 套件）只裝在開發環境（requirements-dev.txt），正式版不包含它。
"""

import asyncio
import io
import json
import os
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtTest import QTest

from bwapp.ai.protocol import LATEST_VERSION, McpServer, UnknownToolError
from bwapp.ai.proxy import AppBackend, ai_enabled

PROJECT = Path(__file__).resolve().parents[1]
MAIN = str(PROJECT / "main.py")


# ===========================================================================
# 1. 協定
# ===========================================================================
class FakeBackend:
    def __init__(self):
        """假的後端：記下被呼叫的工具，不連到 Button Wizard。"""
        self.server = None
        self.calls = []
        self.client = None

    def set_client(self, name):
        self.client = name

    def instructions(self):
        return "說明"

    def list_tools(self):
        return [{"name": "echo", "title": "Echo", "description": "d",
                 "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}}]

    def call_tool(self, name, arguments):
        """依工具名稱模擬各種情況：沒有這個工具、出錯、很慢、通知工具清單改變；其他的回傳收到的參數。"""
        self.calls.append((name, arguments))
        if name == "missing":
            raise UnknownToolError(name)
        if name == "boom":
            raise RuntimeError("壞掉了")
        if name == "slow":
            time.sleep(0.5)
        if name == "notify":
            self.server.notify_tools_changed()
        return {"content": [{"type": "text", "text": "好"}], "structuredContent": {"v": 1}, "isError": False}

    def list_resources(self):
        return [{"uri": "bw://guide", "name": "guide"}]

    def read_resource(self, uri):
        return [{"uri": uri, "text": "內容"}] if uri == "bw://guide" else None


def _request(i, method, params=None):
    """組一個 JSON-RPC 請求。"""
    message = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        message["params"] = params
    return message


def _notification(method, params=None):
    return {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}


def _initialize(version=LATEST_VERSION, i=0):
    return _request(i, "initialize", {"protocolVersion": version, "capabilities": {},
                                      "clientInfo": {"name": "測試客戶端", "version": "1.0"}})


def run_server(messages, backend=None):
    """把訊息一行一行餵給伺服器，回傳它輸出的所有訊息（依 id 整理）。"""
    backend = backend or FakeBackend()
    data = b"".join(m if isinstance(m, bytes) else json.dumps(m, ensure_ascii=False).encode("utf-8") + b"\n"
                    for m in messages)
    out = io.BytesIO()
    server = McpServer(backend, io.BytesIO(data), out, name="button-wizard", version="9.9")
    backend.server = server
    server.serve(drain=True)
    lines = out.getvalue().splitlines()
    assert all(b"\n" not in line for line in lines)
    return [json.loads(line) for line in lines], backend


def _by_id(replies):
    return {r.get("id"): r for r in replies if "id" in r}


def test_initialize_and_version_negotiation():
    """initialize：回傳能力、伺服器資訊與說明；協定版本認得就照用，不認得就回我們最新的版本。"""
    replies, backend = run_server([_initialize("2025-06-18", 1), _initialize("2099-01-01", 2),
                                   _initialize("2024-11-05", 3)])
    by_id = _by_id(replies)
    result = by_id[1]["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": True}, "resources": {}}
    assert result["serverInfo"] == {"name": "button-wizard", "version": "9.9"}
    assert result["instructions"] == "說明"
    assert by_id[2]["result"]["protocolVersion"] == LATEST_VERSION      # 不認識的版本：回我們最新的
    assert by_id[3]["result"]["protocolVersion"] == "2024-11-05"
    assert backend.client == "測試客戶端 1.0"


def test_methods_and_errors():
    """各種方法與錯誤：ping、tools/list、tools/call，沒有這個方法、沒有這個工具、工具出錯時的回應。"""
    replies, backend = run_server([
        _initialize(),
        _notification("notifications/initialized"),
        _request(1, "server/discover", {}),              # 2026-07-28 版的探測：回「沒有這個方法」
        _request(2, "ping"),
        _request(3, "tools/list"),
        _request(4, "tools/call", {"name": "echo", "arguments": {"a": 1}}),
        _request(5, "tools/call", {"name": "missing", "arguments": {}}),
        _request(6, "tools/call", {"name": "boom"}),
        _request(7, "tools/call", {"arguments": {}}),
        _request(8, "resources/list"),
        _request(9, "resources/read", {"uri": "bw://guide"}),
        _request(10, "resources/read", {"uri": "bw://nothing"}),
        _request(11, "prompts/list"),
        _request(12, "resources/templates/list"),
        b"{not json\n",
        b"[1, 2]\n",
        json.dumps({"id": 13, "method": "ping"}).encode() + b"\n",           # 少了 jsonrpc
        b"\n",
    ])
    by_id = _by_id(replies)
    assert by_id[1]["error"]["code"] == -32601
    assert by_id[2]["result"] == {}
    assert by_id[3]["result"]["tools"][0]["name"] == "echo"
    assert by_id[4]["result"]["structuredContent"] == {"v": 1}
    assert backend.calls[0] == ("echo", {"a": 1})
    assert by_id[5]["error"]["code"] == -32602 and "missing" in by_id[5]["error"]["message"]
    assert by_id[6]["error"]["code"] == -32603 and "壞掉了" in by_id[6]["error"]["message"]
    assert by_id[7]["error"]["code"] == -32602
    assert by_id[8]["result"]["resources"][0]["uri"] == "bw://guide"
    assert by_id[9]["result"]["contents"][0]["text"] == "內容"
    assert by_id[10]["error"]["code"] == -32002
    assert by_id[11]["error"]["code"] == -32601
    assert by_id[12]["result"] == {"resourceTemplates": []}
    assert by_id[13]["error"]["code"] == -32600
    null_errors = sorted(r["error"]["code"] for r in replies if r.get("id") is None)
    assert null_errors == [-32700, -32600]


def test_old_protocol_versions_drop_new_fields():
    """舊版協定不認得的欄位（annotations、title、structuredContent）不送。"""
    replies, _ = run_server([_initialize("2024-11-05"), _request(1, "tools/list"),
                             _request(2, "tools/call", {"name": "echo"})])
    by_id = _by_id(replies)
    tool = by_id[1]["result"]["tools"][0]
    assert "annotations" not in tool and "title" not in tool
    assert "structuredContent" not in by_id[2]["result"]

    replies, _ = run_server([_initialize("2025-03-26"), _request(1, "tools/list")])
    tool = _by_id(replies)[1]["result"]["tools"][0]
    assert "annotations" in tool and "title" not in tool


def test_cancelled_request_is_not_answered():
    """被取消的請求不再回應，之後的請求照常處理。"""
    replies, _ = run_server([_initialize(), _request(5, "tools/call", {"name": "slow"}),
                             _notification("notifications/cancelled", {"requestId": 5}), _request(6, "ping")])
    by_id = _by_id(replies)
    assert 5 not in by_id and 6 in by_id


def test_list_changed_only_after_initialized():
    """工具清單改變的通知要等對方說初始化完成之後才送。"""
    replies, _ = run_server([_initialize(), _request(1, "tools/call", {"name": "notify"}),
                             _notification("notifications/initialized"),
                             _request(2, "tools/call", {"name": "notify"})])
    notes = [r for r in replies if r.get("method") == "notifications/tools/list_changed"]
    assert len(notes) == 1      # 第一次還沒初始化完成，不送


# ===========================================================================
# 2. 官方 SDK 客戶端 → main.py mcp（Button Wizard 沒開著）
# ===========================================================================
mcp = pytest.importorskip("mcp")


def _sdk_params(root):
    """用官方 MCP SDK 啟動我們的 mcp 子指令的參數（--no-launch：不自動開啟 Button Wizard）。"""
    from mcp import StdioServerParameters

    return StdioServerParameters(command=sys.executable, args=[MAIN, "--scripts-dir", str(root), "mcp", "--no-launch"],
                                 cwd=str(PROJECT), env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def _run_async_in_thread(coro_factory, timeout=60.0):
    """在另一個執行緒跑 asyncio（主執行緒要繼續處理 Qt 事件，Button Wizard 才能回覆）。"""
    box = {}

    def target():
        """在另一個執行緒跑非同步的測試情境，結果或例外放進 box。"""
        try:
            box["value"] = asyncio.run(coro_factory())
        except BaseException as e:  # noqa: BLE001 - 交給主執行緒重新丟出
            box["error"] = e

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        QTest.qWait(20) if _qt_running() else time.sleep(0.02)
    assert not thread.is_alive(), "MCP 客戶端逾時"
    if "error" in box:
        raise box["error"]
    return box["value"]


def _qt_running():
    """這個測試行程裡是不是已經有 Qt 應用程式。"""
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() is not None


def test_sdk_client_without_button_wizard(tmp_path):
    """官方 SDK 的用戶端：Button Wizard 沒開著時也能初始化、列出工具、讀取說明與資源。"""
    from mcp import Client

    root = tmp_path / "scripts"
    root.mkdir()

    async def scenario():
        """連線後依序呼叫各種方法，回傳所有結果給測試檢查。"""
        async with Client(_sdk_params(root)) as client:
            tools = await client.list_tools()
            resources = await client.list_resources()
            guide = await client.read_resource("bw://guide")
            call = await client.call_tool("list_scripts", {})
            return client.protocol_version, client.server_info, client.instructions, tools, resources, guide, call

    version, info, instructions, tools, resources, guide, call = _run_async_in_thread(scenario)
    assert version == LATEST_VERSION                 # 新版客戶端先試 server/discover，失敗後改用握手
    assert info.name == "button-wizard" and info.title == "Button Wizard"
    assert "AI interface is turned off" in instructions
    assert tools.tools == []
    assert [str(r.uri) for r in resources.resources] == ["bw://guide", "bw://reference"]
    assert guide.contents[0].text.startswith("# Writing Button Wizard scripts")
    assert call.is_error and "沒有開啟 AI 接口" in call.content[0].text


def test_ai_enabled_reads_settings(tmp_path):
    """ai_enabled 讀 settings.ini：沒有設定或讀不懂時視為關閉。"""
    root = tmp_path / "scripts"
    assert ai_enabled(root) is False
    (tmp_path / "settings.ini").write_text("[ai]\nenabled=true\n", encoding="utf-8")
    assert ai_enabled(root) is True
    (tmp_path / "settings.ini").write_bytes(b"\xff\xfe garbage [[[")
    assert ai_enabled(root) is False


# ===========================================================================
# 3、4. 開著的 Button Wizard
# ===========================================================================
def _wait_until(condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("等待逾時")


def _in_thread(func, timeout=30.0):
    """在另一個執行緒呼叫 func（它會用管道等 Button Wizard 回覆），主執行緒同時處理 Qt 事件。"""
    box = {}

    def target():
        """在另一個執行緒執行 func，結果或例外放進 box。"""
        try:
            box["value"] = func()
        except Exception as e:  # noqa: BLE001 - 交給主執行緒重新丟出
            box["error"] = e

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    _wait_until(lambda: not thread.is_alive(), timeout)
    if "error" in box:
        raise box["error"]
    return box.get("value")




def test_backend_with_running_button_wizard(gui):
    """Button Wizard 開著時，後端透過管道呼叫工具；使用者改權限時通知工具清單改變。"""
    window = gui
    root = window.library.root
    backend = AppBackend(root, launch=False)
    backend.set_client("測試 AI 1.0")
    changed = threading.Event()
    backend.on_tools_changed = changed.set

    names = [t["name"] for t in _in_thread(backend.list_tools)]
    assert "write_script" in names and "check_script" in names
    time.sleep(0.2)
    assert not changed.is_set()          # 第一次讀清單時連上：不需要再通知「清單變了」
    assert [s.client for s in window.ai.sessions] == ["測試 AI 1.0"]
    assert window.ai_button.text() == "AI 已連線"

    # 建立腳本：清單更新、日誌與 ai.log 都有紀錄
    result = _in_thread(lambda: backend.call_tool("write_script", {
        "name": "新腳本", "code": "from bw import *\nlog('新')\n", "description": "AI 寫的"}))
    assert not result["isError"] and result["structuredContent"]["created"]
    _wait_until(lambda: window._item_for("新腳本") is not None)
    assert "AI：建立腳本「新腳本」的 main.py（2 行）" in window.log.toPlainText()
    audit = (root.parent / "logs" / "ai.log").read_text(encoding="utf-8")
    assert "[測試 AI 1.0] AI：建立腳本「新腳本」" in audit

    # 使用者正在編輯、還沒存檔：拒絕寫入
    window.refresh_scripts(select="舊腳本")
    assert window.current.name == "舊腳本"
    window.editor.insertPlainText("# 使用者的修改\n")
    assert window._is_dirty()
    result = _in_thread(lambda: backend.call_tool("edit_script", {
        "name": "舊腳本", "old_text": "log('舊')", "new_text": "log('改')"}))
    assert result["isError"] and "還沒有存檔" in result["content"][0]["text"]
    assert "# 使用者的修改" in window.editor.toPlainText()

    # 沒有未存的修改：寫入後編輯器自動重新載入
    window.editor.document().setModified(False)
    result = _in_thread(lambda: backend.call_tool("write_script", {"name": "舊腳本", "code": "log('AI 版')\n"}))
    assert not result["isError"] and result["structuredContent"]["backup"]
    assert window.editor.toPlainText() == "log('AI 版')\n"
    assert not window._is_dirty()

    # 關閉 AI 接口：通知 AI 工具、工具清單變成空的、呼叫被拒絕
    window.ai.set_enabled(False)
    _wait_until(changed.is_set)
    assert _in_thread(backend.list_tools) == []
    result = _in_thread(lambda: backend.call_tool("list_scripts", {}))
    assert result["isError"] and "沒有開啟 AI 接口" in result["content"][0]["text"]
    assert window.ai_button.text() == "AI 接口未開啟"
    window.ai.set_enabled(True)

    # 連線編號失效（例如 Button Wizard 重新啟動過）：自動重新連線
    backend._session = "bogus"
    backend._launched_at = time.monotonic()      # 假裝剛啟動過 Button Wizard
    assert _in_thread(backend.list_tools)
    assert backend._session != "bogus"
    assert backend._launched_at == 0.0           # 連上了：之後被關掉可以馬上重新啟動

    # 中斷並暫停：Button Wizard 這邊不再有連線，AI 工具重新連線會被拒絕（拒絕的原因告訴 AI），
    # 斷線時「不」通知 AI 工具（通知會讓它馬上重新讀清單，讀清單會自動啟動 Button Wizard）
    changed.clear()
    window.ai.disconnect_all()
    _wait_until(lambda: not window.ai.sessions and backend._session is None)
    assert window.ai_button.text() == "AI 已暫停"
    assert not changed.is_set()
    result = _in_thread(lambda: backend.call_tool("list_scripts", {}))
    assert result["isError"] and "暫停了 AI 連線" in result["content"][0]["text"]
    assert not window.ai.sessions

    # 恢復：背景重新連上之後才通知 AI 工具重新讀取工具清單
    window.ai.resume()
    _wait_until(lambda: backend._session is not None and len(window.ai.sessions) == 1)
    _wait_until(changed.is_set)
    assert window.ai_button.text() == "AI 已連線"


def test_unknown_session_and_tool(gui):
    """不認識的連線要求重新連線；不存在的工具丟出 UnknownToolError。"""
    from bwapp import instance

    root = gui.library.root
    reply = _in_thread(lambda: instance.send(root, {"cmd": "ai_tools", "session": "nobody"}))
    assert reply["reconnect"] is True
    backend = AppBackend(root, launch=False)
    with pytest.raises(UnknownToolError):
        _in_thread(lambda: backend.call_tool("delete_everything", {}))


def test_sdk_client_full_chain(gui):
    """官方 SDK 客戶端 → main.py mcp（子行程）→ 管道 → 開著的 Button Wizard。"""
    from mcp import Client

    window = gui
    root = window.library.root

    async def scenario():
        """完整的一串呼叫：列工具、環境、寫入、讀取、錯誤的名稱與不存在的工具。"""
        async with Client(_sdk_params(root)) as client:
            tools = await client.list_tools()
            env = await client.call_tool("get_environment", {})
            write = await client.call_tool("write_script", {"name": "sdk", "code": "from bw import *\nclik()\n"})
            read = await client.call_tool("read_script", {"name": "sdk"})
            bad = await client.call_tool("read_script", {"name": ".."})
            try:
                await client.call_tool("no_such_tool", {})
                unknown = None
            except Exception as e:  # noqa: BLE001 - JSON-RPC 錯誤在 SDK 裡是例外
                unknown = e
            return client.instructions, tools, env, write, read, bad, unknown

    instructions, tools, env, write, read, bad, unknown = _run_async_in_thread(scenario)
    assert "turned off" not in instructions and "not running" not in instructions
    names = {t.name for t in tools.tools}
    assert {"get_environment", "get_guide", "list_scripts", "read_script", "write_script", "edit_script",
            "check_script", "run_script", "run_code", "stop_script", "get_status", "list_schedules",
            "set_schedules"} == names
    write_tool = next(t for t in tools.tools if t.name == "write_script")
    assert write_tool.annotations.destructive_hint is True
    assert env.structured_content["scripts_dir"] == str(root)
    assert write.structured_content["created"] is True
    assert write.structured_content["check"]["ok"] is False      # clik 拼錯
    assert read.structured_content["content"] == "from bw import *\nclik()\n"
    assert bad.is_error and "腳本名稱不正確" in bad.content[0].text
    assert unknown is not None and "no_such_tool" in str(unknown)
    _wait_until(lambda: window._item_for("sdk") is not None)
    # 子行程結束後，Button Wizard 這邊的連線也會跟著消失
    _wait_until(lambda: not window.ai.sessions)


def test_settings_dialog(gui):
    """AI 接口設定對話框產生的設定（JSON 與 claude mcp add 指令）正確。"""
    from bwapp.gui.ai_settings_ui import AiSettingsDialog, claude_code_command, json_config

    window = gui
    root = window.library.root
    config = json.loads(json_config(root))["mcpServers"]["button-wizard"]
    assert Path(config["command"]).name.lower() == "python.exe"      # 開發環境；不能用 pythonw（沒有 stdin／stdout）
    assert config["args"] == [MAIN, "--scripts-dir", str(root), "mcp"]
    command = claude_code_command(root)
    assert command.startswith("claude mcp add --scope user button-wizard -- ")
    assert command.endswith(" mcp")

    dialog = AiSettingsDialog(window.ai, window)
    assert dialog.enabled_box.isChecked()
    assert "目前沒有 AI 工具連著" in dialog.status_label.text()
    assert not dialog.disconnect_button.isEnabled()
    dialog.enabled_box.setChecked(False)
    dialog.accept()
    assert window.ai.enabled is False
    assert "AI 接口：已關閉 AI 接口" in window.log.toPlainText()
    assert ai_enabled(root) is False        # proxy.py 直接讀 settings.ini，要馬上寫進檔案
    window.ai.set_enabled(True)
    assert ai_enabled(root) is True


def test_launch_outside_job(monkeypatch):
    """自動啟動 Button Wizard 時要脫離 AI 工具的 Job（不然 AI 工具一關，Button Wizard 就跟著被結束）。"""
    from bwapp.ai import proxy

    popen_flags = []

    def fake_popen(args, creationflags=0, **kwargs):
        """代替 subprocess.Popen：記下旗標；指定時模擬「不能脫離工作物件」。"""
        popen_flags.append(creationflags)
        if creationflags & proxy._CREATE_BREAKAWAY_FROM_JOB and fail_breakaway:
            raise PermissionError("拒絕存取")
        return None

    monkeypatch.setattr(proxy.subprocess, "Popen", fake_popen)
    wmi_calls = []
    monkeypatch.setattr(proxy, "_launch_with_wmi", lambda args, cwd: wmi_calls.append(args) or wmi_ok)

    fail_breakaway, wmi_ok = False, True
    monkeypatch.setattr(proxy, "_in_job", lambda: False)
    assert proxy.launch_outside_job(["bw.exe"], ".") == "normal" and not wmi_calls     # 不在 Job 裡：直接啟動

    monkeypatch.setattr(proxy, "_in_job", lambda: True)
    popen_flags.clear()
    assert proxy.launch_outside_job(["bw.exe"], ".") == "wmi" and popen_flags == []    # 在 Job 裡：交給 WMI

    wmi_ok = False
    assert proxy.launch_outside_job(["bw.exe"], ".") == "breakaway"
    fail_breakaway = True
    assert proxy.launch_outside_job(["bw.exe"], ".") == "normal"
    assert proxy._ps_quote("C:\\it's here") == "'C:\\it''s here'"


def test_in_job_returns_bool():
    """真的呼叫 Windows API 判斷是不是在工作物件裡（參數型別宣告錯誤時會丟出例外）。"""
    from bwapp.ai.proxy import _in_job

    assert isinstance(_in_job(), bool)       # 真的呼叫 Windows API（參數型別宣告錯誤時會丟出例外）
