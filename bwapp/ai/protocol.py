"""
MCP（Model Context Protocol）的 stdio 傳輸：AI 工具啟動我們的程式，透過 stdin／stdout 交換 JSON-RPC 2.0 訊息，
每則訊息一行（UTF-8 的 JSON，後面接 \\n）。規格：https://modelcontextprotocol.io/specification

為什麼自己實作、不用官方 SDK（mcp 套件）：我們只需要 stdio 與 tools／resources，這部分很單純；
官方 SDK 會帶進一整套網路伺服器套件（starlette、uvicorn、httpx 等），打包會大上幾十 MB。
官方 SDK 只裝在開發環境，測試時用它的客戶端連我們的伺服器，確認相容（tests/test_mcp.py）。

支援的協定版本是「initialize 握手」的版本（2024-11-05～2025-11-25）。
2026-07-28 之後的新版改用不需要握手的 server/discover：新版客戶端會先試 server/discover，
我們回「沒有這個方法」，客戶端就會自動改用 initialize 握手（規格要求客戶端這樣做）。

這個模組不知道工具的內容，只負責協定；工具清單與執行交給 Backend（proxy.py 轉送給開著的 Button Wizard）。
"""

from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, BinaryIO, Protocol

# 由舊到新；客戶端要求的版本我們支援，就用它，否則回覆我們最新的版本（由客戶端決定要不要繼續）
SUPPORTED_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
LATEST_VERSION = SUPPORTED_VERSIONS[-1]

# JSON-RPC 錯誤代碼
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
RESOURCE_NOT_FOUND = -32002

MAX_LINE = 16 * 1024 * 1024     # 一則訊息最多 16 MB（正常的請求只有幾 KB）
PROGRESS_INTERVAL = 10.0        # 工具還沒做完時，每隔幾秒送一次進度通知（客戶端有要求時）


class UnknownToolError(Exception):
    """沒有這個工具：依規格回 JSON-RPC 錯誤（-32602），而不是工具的錯誤結果。"""


class Backend(Protocol):
    """
    協定需要的功能。proxy.py 的 AppBackend 把它們轉送給開著的 Button Wizard。

    可以另外提供 cancel(call_id)：有的話，call_tool 會多收到 call_id 參數（這次呼叫的編號），
    客戶端取消這次呼叫時用同一個編號呼叫 cancel（例如停止正在執行的腳本）。
    """

    def instructions(self) -> str: ...
    def list_tools(self) -> list[dict[str, Any]]: ...
    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]: ...
    def list_resources(self) -> list[dict[str, Any]]: ...
    def read_resource(self, uri: str) -> list[dict[str, Any]] | None: ...


def _call_id(request_id: Any) -> str:
    """JSON-RPC 的 id 可以是數字或字串；轉成字串交給 Button Wizard（同一個 MCP 連線裡不會重複）。"""
    return json.dumps(request_id)


class McpServer:
    """
    讀 stdin 的請求、寫 stdout 的回覆。tools/call 在背景執行緒處理（之後的「執行腳本」可能要等好幾分鐘），
    等待期間仍然可以回應 ping 等其他請求；寫入 stdout 用鎖保護，兩則訊息不會混在同一行。
    """

    def __init__(self, backend: Backend, stdin: BinaryIO, stdout: BinaryIO, *, name: str, version: str,
                 title: str = ""):
        """
        backend：真正提供工具的物件；stdin／stdout：二進位串流；name／version／title：回報給客戶端的伺服器資訊。

        工具最多同時跑 4 個（執行緒池），其他請求在主迴圈直接處理。
        """
        self.backend = backend
        self._in = stdin
        self._out = stdout
        self._write_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-tool")
        self._cancelled: set[Any] = set()        # 客戶端取消的請求 id（完成後不回覆）
        self._cancel_lock = threading.Lock()
        self.server_info = {"name": name, "version": version, **({"title": title} if title else {})}
        self.protocol_version: str | None = None     # initialize 之後才知道
        self.initialized = False                     # 收到 notifications/initialized 之後才能主動送通知
        self._closed = False

    # -----------------------------------------------------------------------
    # 主迴圈
    # -----------------------------------------------------------------------
    def serve(self, drain: bool = False) -> None:
        """
        一直處理到 stdin 關閉（AI 工具結束或中斷連線）為止。
        drain=True 時等還在執行的工具做完、回覆送出後才返回（測試用；正式執行時客戶端已經走了，不必等）。
        """
        try:
            while True:
                line = self._in.readline(MAX_LINE + 1)
                if not line:
                    break                                   # stdin 關閉 = 客戶端要我們結束
                if len(line) > MAX_LINE:
                    self._send_error(None, INVALID_REQUEST, "訊息太大")
                    # 把這則超長訊息剩下的部分讀掉
                    while line and not line.endswith(b"\n"):
                        line = self._in.readline(MAX_LINE)
                    continue
                line = line.strip()
                if line:
                    self._handle_line(line)
        finally:
            if drain:
                self._pool.shutdown(wait=True)
            self._closed = True
            self._pool.shutdown(wait=False, cancel_futures=True)

    def _handle_line(self, line: bytes) -> None:
        """
        處理收到的一行：解析 JSON、檢查格式，再分給「通知」或「請求」處理。

        依 JSON-RPC 規定：有 method 沒有 id 是通知（不回覆），有 method 有 id 是請求（一定要回覆），
        沒有 method 的是對方對我們請求的回覆。
        """
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_error(None, PARSE_ERROR, "不是正確的 JSON")
            return
        if isinstance(message, list):
            # 批次請求只有 2025-03-26 版有，之後的版本已經移除；我們不支援
            self._send_error(None, INVALID_REQUEST, "不支援批次請求")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self._send_error(message.get("id") if isinstance(message, dict) else None,
                             INVALID_REQUEST, "不是 JSON-RPC 2.0 的訊息")
            return
        method = message.get("method")
        if method is None:
            return          # 客戶端對我們請求的回覆；我們目前不會主動發請求，略過
        if "id" not in message:
            self._handle_notification(str(method), message.get("params") or {})
        else:
            self._handle_request(message["id"], str(method), message.get("params") or {})

    # -----------------------------------------------------------------------
    # 通知（沒有 id，不用回覆）
    # -----------------------------------------------------------------------
    def _handle_notification(self, method: str, params: dict[str, Any]) -> None:
        """處理通知：initialized 代表握手完成；cancelled 代表客戶端不要某個請求的結果了。"""
        if method == "notifications/initialized":
            self.initialized = True
        elif method == "notifications/cancelled":
            request_id = params.get("requestId") if isinstance(params, dict) else None
            if request_id is not None:
                with self._cancel_lock:
                    self._cancelled.add(request_id)
                cancel = getattr(self.backend, "cancel", None)
                if cancel is not None:
                    # 轉送給 Button Wizard 要連管道，放到背景，主迴圈繼續讀下一則訊息
                    threading.Thread(target=self._cancel_call, args=(cancel, request_id),
                                     name="mcp-cancel", daemon=True).start()
        # 其他通知（例如 roots/list_changed）不需要處理

    # -----------------------------------------------------------------------
    # 請求
    # -----------------------------------------------------------------------
    def _handle_request(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        """處理請求：tools/call 放到執行緒池（可能很久），其他方法很快，直接在主迴圈處理。"""
        if not isinstance(params, dict):
            self._send_error(request_id, INVALID_PARAMS, "params 要是物件")
            return
        if method == "tools/call":
            # 可能要很久（之後的執行腳本），放到背景執行緒，主迴圈繼續讀下一則訊息
            self._pool.submit(self._run_in_thread, request_id, method, params)
            return
        self._run_in_thread(request_id, method, params)

    @staticmethod
    def _cancel_call(cancel, request_id: Any) -> None:
        """請 Button Wizard 停止某次工具呼叫（例如正在執行的腳本）；失敗只寫到 stderr。"""
        try:
            cancel(_call_id(request_id))
        except Exception as e:  # noqa: BLE001 - 取消失敗只記下來，不影響其他請求
            print(f"[mcp] 取消請求 {request_id!r} 時發生錯誤：{e!r}", file=sys.stderr, flush=True)

    def _run_in_thread(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        """執行一個請求並回覆；工具呼叫期間同時送進度通知，做完就停止。"""
        ticker = self._start_progress(params) if method == "tools/call" else None
        try:
            self._run_request(request_id, method, params)
        finally:
            if ticker is not None:
                ticker.set()

    def _start_progress(self, params: dict[str, Any]) -> threading.Event | None:
        """
        客戶端在 _meta.progressToken 要求進度時，每隔幾秒送一次 notifications/progress。
        執行腳本可能要好幾分鐘；有些客戶端沒收到進度就會在 60 秒左右放棄等待，有進度就會繼續等。
        """
        meta = params.get("_meta")
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        if token is None or not isinstance(token, (str, int)):
            return None
        done = threading.Event()

        def tick() -> None:
            """每隔 PROGRESS_INTERVAL 秒送一次進度，直到 done 被設定（工具做完）。"""
            count = 0
            while not done.wait(PROGRESS_INTERVAL):
                count += 1
                self._send({"jsonrpc": "2.0", "method": "notifications/progress",
                            "params": {"progressToken": token, "progress": count,
                                       "message": f"還在執行（{count * PROGRESS_INTERVAL:.0f} 秒）"}})

        threading.Thread(target=tick, name="mcp-progress", daemon=True).start()
        return done

    def _run_request(self, request_id: Any, method: str, params: dict[str, Any]) -> None:
        """呼叫 _dispatch 並把結果或錯誤包成 JSON-RPC 回覆；任何例外都會變成錯誤回覆，客戶端不會一直等。"""
        try:
            result = self._dispatch(method, params, request_id)
        except _RpcError as e:
            self._finish(request_id, error=(e.code, e.message, e.data))
        except UnknownToolError as e:
            self._finish(request_id, error=(INVALID_PARAMS, f"沒有這個工具：{e}", None))
        except Exception as e:  # noqa: BLE001 - 任何錯誤都要回覆，不然客戶端會一直等
            print(f"[mcp] 處理 {method} 時發生錯誤：{e!r}", file=sys.stderr, flush=True)
            self._finish(request_id, error=(INTERNAL_ERROR, f"內部錯誤：{e}", None))
        else:
            self._finish(request_id, result=result)

    def _dispatch(self, method: str, params: dict[str, Any], request_id: Any = None) -> dict[str, Any]:
        """依方法名稱分派。回傳 result 物件；錯誤用 _RpcError 丟出，由 _run_request 轉成錯誤回覆。"""
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [self._downgrade_tool(t) for t in self.backend.list_tools()]}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise _RpcError(INVALID_PARAMS, "tools/call 需要 name（字串）與 arguments（物件）")
            if getattr(self.backend, "cancel", None) is not None:
                # 後端支援取消時，多傳這次呼叫的編號，之後收到取消通知才知道要停哪一個
                result = self.backend.call_tool(name, arguments, call_id=_call_id(request_id))
            else:
                result = self.backend.call_tool(name, arguments)
            return self._downgrade_result(result)
        if method == "resources/list":
            return {"resources": self.backend.list_resources()}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/read":
            uri = params.get("uri")
            contents = self.backend.read_resource(uri) if isinstance(uri, str) else None
            if contents is None:
                raise _RpcError(RESOURCE_NOT_FOUND, f"找不到資源：{uri}", {"uri": uri})
            return {"contents": contents}
        # server/discover（2026-07-28 版的探測）、prompts/*、completion/*、logging/setLevel… 都不支援。
        # 對 server/discover 回「沒有這個方法」，新版客戶端就會改用 initialize 握手
        raise _RpcError(METHOD_NOT_FOUND, f"不支援的方法：{method}")

    def _initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        """握手：決定協定版本、記下客戶端名稱（顯示在 Button Wizard 的狀態裡），回覆伺服器能力與使用說明。"""
        requested = params.get("protocolVersion")
        self.protocol_version = requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
        client = params.get("clientInfo") or {}
        if isinstance(client, dict) and hasattr(self.backend, "set_client"):
            self.backend.set_client(f"{client.get('name', '?')} {client.get('version', '')}".strip())
        return {
            "protocolVersion": self.protocol_version,
            "capabilities": {
                "tools": {"listChanged": True},       # 使用者改了權限時會通知客戶端重新讀取工具清單
                "resources": {},
            },
            "serverInfo": self.server_info,
            "instructions": self.backend.instructions(),
        }

    # -----------------------------------------------------------------------
    # 舊版協定：拿掉舊版沒有的欄位（多數客戶端會忽略不認識的欄位，但嚴格的實作可能會拒絕）
    # -----------------------------------------------------------------------
    def _is_before(self, version: str) -> bool:
        """這次連線的協定版本是不是比 version 舊。"""
        current = self.protocol_version or LATEST_VERSION
        return SUPPORTED_VERSIONS.index(current) < SUPPORTED_VERSIONS.index(version)

    def _downgrade_tool(self, tool: dict[str, Any]) -> dict[str, Any]:
        """依協定版本拿掉工具描述中舊版沒有的欄位；複製一份再改，不動到原本的資料。"""
        tool = dict(tool)
        if self._is_before("2025-06-18"):
            tool.pop("title", None)              # 工具的 title 與 outputSchema 是 2025-06-18 加的
            tool.pop("outputSchema", None)
        if self._is_before("2025-03-26"):
            tool.pop("annotations", None)        # annotations 是 2025-03-26 加的
        return tool

    def _downgrade_result(self, result: dict[str, Any]) -> dict[str, Any]:
        """依協定版本拿掉工具結果中舊版沒有的 structuredContent。"""
        if self._is_before("2025-06-18") and "structuredContent" in result:
            result = {k: v for k, v in result.items() if k != "structuredContent"}
        return result

    # -----------------------------------------------------------------------
    # 輸出
    # -----------------------------------------------------------------------
    def notify_tools_changed(self) -> None:
        """工具清單變了（使用者開啟／關閉 AI 接口、改了權限）。初始化完成前不送（規格要求）。"""
        if self.initialized:
            self._send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def _finish(self, request_id: Any, result: dict[str, Any] | None = None,
                error: tuple[int, str, Any] | None = None) -> None:
        """送出請求的回覆（結果或錯誤）；客戶端已經取消的請求不回覆。"""
        with self._cancel_lock:
            if request_id in self._cancelled:
                self._cancelled.discard(request_id)
                return          # 被取消的請求不回覆（規格建議）
        if error is not None:
            self._send_error(request_id, *error)
        else:
            self._send({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _send_error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        """送出 JSON-RPC 錯誤回覆；data 是額外的機器可讀資訊（可省略）。"""
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self._send({"jsonrpc": "2.0", "id": request_id, "error": error})

    def _send(self, message: dict[str, Any]) -> None:
        """把訊息寫到 stdout。已經關閉時只略過通知；請求的回覆還是要盡量送出。"""
        # 一則訊息一行：json.dumps 不會輸出換行字元（字串裡的換行會變成 \n 兩個字元）
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        with self._write_lock:
            if self._closed and "id" not in message:
                return
            try:
                self._out.write(data)
                self._out.flush()
            except (OSError, ValueError):
                pass        # 客戶端已經關閉 stdout，之後 stdin 也會結束


class _RpcError(Exception):
    """要回給客戶端的 JSON-RPC 錯誤：code 是規格定義的錯誤代碼，message 是說明。"""
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data
