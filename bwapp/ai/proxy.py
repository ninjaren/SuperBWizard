"""
`ButtonWizardCLI.exe mcp`：AI 工具啟動的 MCP 伺服器。它只負責轉送，所有操作都交給開著的 Button Wizard。

和 Button Wizard 的連線分成兩種（都走第五階段的具名管道，見 bwapp/instance.py）：

1. **連線狀態**（一條一直開著的連線）：一開始送 {"cmd": "ai_session"}，Button Wizard 回覆這次連線的編號，
   之後這條連線只用來接收 Button Wizard 主動送來的通知（例如 {"event": "tools_changed"}：使用者開啟了 AI 接口）。
   Button Wizard 也靠這條連線知道「現在有幾個 AI 連著」，連線斷了就知道 AI 工具已經結束。
   這條連線送完第一則訊息後只讀不寫：同一個管道同時讀寫，在 Windows 的同步 I/O 下會互相卡住。
2. **每個請求一條連線**：{"cmd": "ai_tools"}、{"cmd": "ai_call", ...}，帶著連線編號，收到回覆就關閉。

Button Wizard 沒開著時：
- 使用者有開啟 AI 接口（settings.ini 的 [ai] enabled）→ 用到工具時自動啟動 Button Wizard（縮在系統匣）；
- 沒有開啟 → 不啟動（不然每次開 AI 工具都會跳出 Button Wizard），工具清單是空的；
  背景每幾秒試著連線一次，使用者打開 Button Wizard 並開啟 AI 接口後，會通知 AI 工具重新讀取工具清單。

stdout 是 MCP 的通道，任何多出來的輸出都會讓 AI 工具斷線，所以啟動時先把 stdout 留給協定用，
再把 sys.stdout 換成 stderr（AI 工具會把 stderr 記在它自己的紀錄裡）。

這個模組不 import Qt 與 bw，啟動要快（AI 工具常常一次啟動好幾個 MCP 伺服器）。
"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import __version__, instance
from . import guide
from .paths import settings_path
from .protocol import McpServer, UnknownToolError

CONNECT_TIMEOUT = 5.0           # 等 Button Wizard 回覆「連線狀態」的秒數
LAUNCH_TIMEOUT = 25.0           # 啟動 Button Wizard 後最多等幾秒（第一次啟動、防毒掃描時比較慢）
# 一個工具最多等幾秒。執行腳本最多 600 秒、確認對話框最多等使用者 5 分鐘，再留一點餘裕；
# 真正的時間限制由 Button Wizard 控制（逾時會停止腳本並回覆），這裡只是避免 Button Wizard 卡住時永遠等下去
CALL_TIMEOUT = 960.0
RECONNECT_INTERVAL = 3.0        # 沒連上時，背景每幾秒試一次

_ERROR_PIPE_BUSY = 231
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000

RESOURCES = [
    {
        "uri": "bw://guide",
        "name": "guide",
        "title": "How to write Button Wizard scripts",
        "description": "Rules for writing reliable Button Wizard scripts, plus the reference's table of contents.",
        "mimeType": "text/markdown",
    },
    {
        "uri": "bw://reference",
        "name": "reference",
        "title": "Button Wizard command reference",
        "description": "The complete reference of every bw function (Traditional Chinese).",
        "mimeType": "text/markdown",
    },
]


def ai_enabled(root: Path) -> bool:
    """
    使用者有沒有開啟 AI 接口（直接讀 settings.ini，不需要 Qt）。
    這裡只用來決定「要不要幫忙啟動 Button Wizard」；真正的權限檢查在 Button Wizard 那邊。
    """
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(settings_path(root), encoding="utf-8")
        return parser.get("ai", "enabled", fallback="false").strip().lower() == "true"
    except (configparser.Error, OSError, UnicodeDecodeError):
        return False


def _tool_error(message: str) -> dict[str, Any]:
    """包成 MCP 的「工具執行失敗」結果（isError=True）：AI 看得到說明文字，可以自己決定下一步。"""
    return {"content": [{"type": "text", "text": message}], "isError": True}


class AppBackend:
    """把 MCP 的請求轉送給開著的 Button Wizard（見模組說明）。"""

    def __init__(self, root: str | Path, launch: bool = True):
        """root：腳本資料夾；launch：用到工具時可不可以自動啟動 Button Wizard（測試時關掉）。"""
        self.root = Path(root).resolve()
        self.launch = launch
        self.client = "AI 工具"
        self.on_tools_changed: Callable[[], None] | None = None
        self._lock = threading.RLock()
        self._session: str | None = None
        self._watcher: threading.Thread | None = None
        self._launched_at = 0.0
        self._listed = False        # AI 工具讀過工具清單了沒（讀過之後重新連上時，要通知它清單可能變了）
        self._refusal: str | None = None    # Button Wizard 拒絕連線的原因（使用者暫停了 AI 連線）

    def set_client(self, name: str) -> None:
        """AI 工具的名稱與版本（initialize 時告訴我們的），顯示在 Button Wizard 的日誌與狀態列。"""
        self.client = name or self.client

    # -----------------------------------------------------------------------
    # 協定需要的功能
    # -----------------------------------------------------------------------
    def instructions(self) -> str:
        """給 AI 的伺服器使用說明（initialize 時送出）。Button Wizard 沒開著或 AI 接口沒開時，補充說明原因。"""
        text = (
            "Button Wizard is a Windows automation tool whose scripts are plain Python files using the `bw` "
            "library. These tools read, write, check and (if the user allows it) run the user's Button Wizard "
            "scripts, set their schedules and look at the screen. Call get_guide "
            "(without a topic) before writing your first script. Tool messages are in Traditional Chinese."
        )
        if not self._connect(launch=False):
            if self._refusal:
                text += f" {self._refusal}"
            elif ai_enabled(self.root):
                text += (" Button Wizard is not running right now; it will be started in the system tray "
                         "when a tool is first used.")
            else:
                text += (" The AI interface is turned off: ask the user to open Button Wizard and enable it in "
                         "工具 → AI 接口設定… (Tools → AI interface settings). Until then no tools are listed.")
        return text

    def list_tools(self) -> list[dict[str, Any]]:
        """向 Button Wizard 要工具清單；清單依使用者給的權限等級而不同。沒連上時回傳空清單。"""
        # 先連線、再記下「讀過清單了」：這次連線是為了回答這次的讀取，不需要再通知
        connected = self._connect(launch=self.launch and ai_enabled(self.root))
        self._listed = True
        if not connected:
            return []
        reply = self._request({"cmd": "ai_tools"}, timeout=10)
        if not reply or not reply.get("ok"):
            return []
        tools = reply.get("tools")
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any], call_id: str | None = None) -> dict[str, Any]:
        """
        把一次工具呼叫轉送給 Button Wizard，回傳 MCP 格式的結果。

        連不上、沒回應、被拒絕都包成「工具錯誤」回給 AI；只有「沒有這個工具」丟出 UnknownToolError，
        由協定層回 JSON-RPC 錯誤（規格要求）。
        """
        if not self._connect(launch=self.launch and ai_enabled(self.root)):
            if self._refusal:
                return _tool_error(self._refusal)
            if ai_enabled(self.root):
                return _tool_error("無法啟動或連上 Button Wizard，請使用者確認 Button Wizard 能正常開啟。")
            return _tool_error("Button Wizard 沒有開著，或沒有開啟 AI 接口。"
                               "請使用者打開 Button Wizard，在「工具 → AI 接口設定…」開啟 AI 接口。")
        message: dict[str, Any] = {"cmd": "ai_call", "tool": name, "args": arguments}
        if call_id is not None:
            message["call"] = call_id
        reply = self._request(message, timeout=CALL_TIMEOUT)
        if reply is None:
            return _tool_error("Button Wizard 沒有回應（可能正在忙，或已經關閉），請稍後再試。")
        if reply.get("unknown"):
            raise UnknownToolError(name)
        if not reply.get("ok"):
            return _tool_error(str(reply.get("message") or "Button Wizard 拒絕了這個請求"))
        result = reply.get("result")
        return result if isinstance(result, dict) else _tool_error("Button Wizard 的回覆格式不正確")

    def cancel(self, call_id: str) -> None:
        """AI 工具取消了一次呼叫：請 Button Wizard 停止那次呼叫啟動的腳本、關閉還在等的確認對話框。"""
        with self._lock:
            session = self._session
        if session is not None:
            instance.send(self.root, {"cmd": "ai_cancel", "session": session, "call": call_id}, timeout=5)

    def list_resources(self) -> list[dict[str, Any]]:
        """可以讀取的資源（說明文件），內容固定。"""
        return RESOURCES

    def read_resource(self, uri: str) -> list[dict[str, Any]] | None:
        """讀取說明文件；不認識的網址回傳 None（協定層會回「找不到資源」）。"""
        # 說明文件是公開的內容，不需要經過 Button Wizard（沒開著也能讀）
        if uri == "bw://guide":
            text = guide.guide_text()
        elif uri == "bw://reference":
            try:
                text = guide.reference_path().read_text(encoding="utf-8")
            except OSError:
                return None
        else:
            return None
        return [{"uri": uri, "mimeType": "text/markdown", "text": text}]

    # -----------------------------------------------------------------------
    # 請求：每個請求一條連線
    # -----------------------------------------------------------------------
    def _request(self, message: dict[str, Any], timeout: float) -> dict[str, Any] | None:
        """送出一個請求並等回覆。Button Wizard 重新啟動過（不認得連線編號）時，重新連線後再試一次。"""
        for _attempt in range(2):
            with self._lock:
                session = self._session
            if session is None:
                return None
            reply = instance.send(self.root, {**message, "session": session}, timeout=timeout)
            if reply is not None and reply.get("reconnect"):
                # Button Wizard 不認得這個連線編號（例如它重新啟動過）：重新建立連線狀態再試一次
                self._drop_session(session)
                if not self._connect(launch=False):
                    return None
                continue
            return reply
        return None

    # -----------------------------------------------------------------------
    # 連線狀態
    # -----------------------------------------------------------------------
    def _connect(self, launch: bool) -> bool:
        """確保有連線狀態。launch=True 時，Button Wizard 沒開著就啟動它並等它準備好。"""
        with self._lock:
            if self._session is not None:
                return True
            if self._open_session():
                return True
            if not launch:
                self._start_watcher()
                return False
            self._launch()
            deadline = time.monotonic() + LAUNCH_TIMEOUT
            while time.monotonic() < deadline:
                time.sleep(0.3)
                if self._open_session():
                    return True
            self._start_watcher()
            return False

    def _open_session(self) -> bool:
        """連上開著的 Button Wizard 並送出 ai_session。成功時記下連線編號、開始接收通知。"""
        path = instance.pipe_path(self.root)
        pipe = None
        # 管道忙碌（ERROR_PIPE_BUSY：Button Wizard 正在處理別的連線）時稍等重試，最多約 1 秒
        for _ in range(20):
            try:
                pipe = open(path, "r+b", buffering=0)    # 這條連線要一直開著，由接收執行緒負責關閉
                break
            except FileNotFoundError:
                return False
            except OSError as e:
                if getattr(e, "winerror", None) != _ERROR_PIPE_BUSY:
                    return False
                time.sleep(0.05)
        if pipe is None:
            return False

        first_reply: dict[str, Any] = {}
        got_reply = threading.Event()
        hello = {"cmd": "ai_session", "client": self.client, "pid": os.getpid()}
        try:
            pipe.write(json.dumps(hello, ensure_ascii=False).encode("utf-8") + b"\n")
        except OSError:
            pipe.close()
            return False
        reader = threading.Thread(target=self._read_session, args=(pipe, first_reply, got_reply),
                                  name="bw-mcp-session", daemon=True)
        reader.start()
        if not got_reply.wait(CONNECT_TIMEOUT):
            # 沒有回應：讓接收執行緒自己結束（在另一個執行緒還在讀的時候關閉管道，Windows 可能會卡住）
            return False
        if not first_reply.get("ok"):
            # 使用者按了「中斷所有 AI 連線」（暫停 AI 連線）：記下原因告訴 AI，背景繼續等使用者恢復
            self._refusal = str(first_reply.get("message") or "Button Wizard 拒絕了 AI 連線")
            return False
        self._refusal = None
        self._session = str(first_reply.get("session"))
        self._launched_at = 0.0     # 已經連上了：之後 Button Wizard 再被關掉，可以馬上重新啟動
        if self._listed:
            # 重新連上（Button Wizard 重新啟動、使用者剛開啟它）：新的 Button Wizard 可能是新版本、
            # 權限也可能不一樣，請 AI 工具重新讀取工具清單。
            # 另開執行緒送出：這裡還拿著 self._lock，AI 工具收到通知後會馬上呼叫 list_tools
            threading.Thread(target=self._tools_changed, name="bw-mcp-notify", daemon=True).start()
        return True

    def _read_session(self, pipe, first_reply: dict[str, Any], got_reply: threading.Event) -> None:
        """接收執行緒：第一行是 ai_session 的回覆，之後每一行都是 Button Wizard 主動送來的通知。"""
        buffer = b""
        session: str | None = None
        try:
            while True:
                # 管道的資料是一段一段來的，自己切成一行一則訊息
                chunk = pipe.read(65536)
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    try:
                        message = json.loads(line.decode("utf-8"))
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    if not got_reply.is_set():
                        first_reply.update(message)
                        session = str(message.get("session"))
                        got_reply.set()
                    elif message.get("event") == "tools_changed":
                        self._tools_changed()
        except OSError:
            pass
        finally:
            got_reply.set()
            try:
                pipe.close()
            except OSError:
                pass
            # 連線斷了：Button Wizard 已經關閉（或使用者按了「中斷所有 AI 連線」）。
            # 這裡**不**通知 AI 工具「清單變了」：實測 Claude Code 收到通知會馬上重新讀取清單，
            # 讀清單又會自動啟動 Button Wizard——使用者剛從系統匣結束它，它卻立刻又出現。
            # 清單保持原樣；AI 真的要用工具時才啟動，重新連上後再通知（見 _open_session）。
            if session is not None and self._drop_session(session):
                self._start_watcher()

    def _drop_session(self, session: str) -> bool:
        """忘掉這個連線編號（只有它還是目前的連線時才忘，避免清掉已經換新的連線）；有清掉就回傳 True。"""
        with self._lock:
            if self._session == session:
                self._session = None
                return True
            return False

    def _tools_changed(self) -> None:
        """通知 AI 工具「工具清單變了，請重新讀取」（由 McpServer 設定 on_tools_changed）。"""
        callback = self.on_tools_changed
        if callback is not None:
            callback()

    def _start_watcher(self) -> None:
        """沒連上時，背景每幾秒試著連線一次（不會啟動 Button Wizard）。連上後通知 AI 工具重新讀取工具清單。"""
        with self._lock:
            if self._watcher is not None and self._watcher.is_alive():
                return
            self._watcher = threading.Thread(target=self._watch, name="bw-mcp-reconnect", daemon=True)
            self._watcher.start()

    def _watch(self) -> None:
        """背景每隔幾秒試著連線（不啟動 Button Wizard），連上之後就結束；通知由 _open_session 送出。"""
        while True:
            time.sleep(RECONNECT_INTERVAL)
            with self._lock:
                if self._session is not None or self._open_session():
                    return

    def _launch(self) -> None:
        """在系統匣啟動 Button Wizard（同一份已經在啟動中時不重複啟動）。"""
        if time.monotonic() - self._launched_at < LAUNCH_TIMEOUT:
            return
        self._launched_at = time.monotonic()
        from ..scheduler.windows_tasks import launch_command

        # 跟排程用同一套啟動指令：打包後是 ButtonWizard.exe，開發環境是 pythonw main.py
        exe, prefix = launch_command()
        args = [exe, *prefix, "--scripts-dir", str(self.root), "--tray"]
        cwd = str(self.root.parent)
        how = launch_outside_job(args, cwd)
        if how:
            print(f"[mcp] 已啟動 Button Wizard（{how}）：{subprocess.list2cmdline(args)}", file=sys.stderr, flush=True)
        else:
            print("[mcp] 無法啟動 Button Wizard", file=sys.stderr, flush=True)


def launch_outside_job(args: list[str], cwd: str) -> str | None:
    """
    啟動一個「不屬於 AI 工具」的程式，回傳用了哪種方式（失敗回傳 None）。

    AI 工具常把它啟動的 MCP 伺服器放進 Windows 的 Job 物件，並設定「Job 關閉時結束裡面所有的程式」
    （官方 Python SDK 就是這樣做的）。我們啟動的 Button Wizard 預設也會在同一個 Job 裡，
    AI 工具一關，Button Wizard（連同使用者的排程）就跟著被結束了。所以：

    1. 不在任何 Job 裡：照一般方式啟動就好。
    2. 在 Job 裡：請 Windows 的 WMI 服務代為啟動（Win32_Process.Create）。這個程式由 WMI 建立，
       不在 AI 工具的 Job 裡；使用的仍然是目前使用者的身分、工作階段與桌面。
       實測：只用 CREATE_BREAKAWAY_FROM_JOB 不可靠——Job 一層包一層時（例如虛擬環境的 python.exe
       本身也會建立 Job），啟動會「成功」，但程式仍然在外層的 Job 裡，AI 工具關閉時一樣被結束。
    3. WMI 失敗（例如被公司的原則停用）：試著脫離 Job，最後才照一般方式啟動
       （AI 工具關閉時可能會一起被結束，但至少現在能用）。
    """
    flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "close_fds": True, "cwd": cwd}
    if not _in_job():
        try:
            subprocess.Popen(args, creationflags=flags, **options)
            return "normal"
        except OSError:
            return None
    if _launch_with_wmi(args, cwd):
        return "wmi"
    for creation, how in ((flags | _CREATE_BREAKAWAY_FROM_JOB, "breakaway"), (flags, "normal")):
        try:
            subprocess.Popen(args, creationflags=creation, **options)
            return how
        except OSError:
            continue            # 不允許脫離 Job（ERROR_ACCESS_DENIED）
    return None


def _in_job() -> bool:
    """目前的程式是不是在某個 Job 物件裡。不知道的時候當作「在」（比較保險的做法）。"""
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        # 要宣告參數型別：GetCurrentProcess 回傳的是 64 位元的「假代碼」-1，不宣告會被當成 int 而溢位
        kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        result = wintypes.BOOL()
        if not kernel32.IsProcessInJob(kernel32.GetCurrentProcess(), None, ctypes.byref(result)):
            return True
        return bool(result.value)
    except (AttributeError, OSError):
        return True


def _ps_quote(text: str) -> str:
    """PowerShell 的單引號字串（裡面的 ' 要寫成 ''）。"""
    return "'" + text.replace("'", "''") + "'"


def _launch_with_wmi(args: list[str], cwd: str) -> bool:
    """用 WMI 的 Win32_Process.Create 啟動（透過 PowerShell，不需要額外的 Python 套件）。"""
    command = (
        "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
        f"@{{CommandLine = {_ps_quote(subprocess.list2cmdline(args))}; CurrentDirectory = {_ps_quote(cwd)}}}; "
        "exit [int]$r.ReturnValue"
    )
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0       # Win32_Process.Create 的 ReturnValue：0 = 成功


def run_mcp(root: str | Path, launch: bool = True) -> int:
    """`mcp` 子命令：一直執行到 AI 工具關閉 stdin 為止。"""
    if sys.stdin is None or sys.stdout is None:
        # 視窗版的 ButtonWizard.exe 沒有 stdin／stdout
        return 2
    stdin = sys.stdin.buffer
    # 把真正的 stdout 留給協定用，再讓檔案代碼 1 指向 stderr：
    # 之後任何 print()（包括其他模組、C 函式庫直接寫 1 號檔案代碼）都會跑到 stderr，不會弄壞協定
    sys.stdout.flush()
    protocol_out = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    if sys.stderr is not None:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr

    backend = AppBackend(root, launch=launch)
    server = McpServer(backend, stdin, protocol_out, name="button-wizard", title="Button Wizard",
                       version=__version__)
    backend.on_tools_changed = server.notify_tools_changed
    print(f"[mcp] Button Wizard {__version__} MCP 伺服器，腳本資料夾：{backend.root}", file=sys.stderr, flush=True)
    server.serve()
    # 直接結束：背景執行緒可能還在等 Button Wizard 回覆，不需要等它們
    try:
        protocol_out.flush()
        sys.stderr.flush()
    finally:
        os._exit(0)
