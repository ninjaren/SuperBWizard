"""
讓其他程式（第二次開啟的 Button Wizard、Windows 工作排程器執行的 run --via-app）
可以和開著的 Button Wizard 溝通。協定見 bwapp/instance.py：每次連線一行 JSON 請求、一行 JSON 回覆。

例外：
- AI 工具的「連線狀態」（{"cmd": "ai_session"}，見 bwapp/ai/proxy.py）。這種連線交給 session_handler，
  之後一直開著，用來主動通知 AI 工具（例如工具清單變了），也用來知道現在有幾個 AI 連著。
- handler 可以回傳 DeferredReply：結果要等一下才有（AI 執行腳本要等它跑完）。連線先保留，
  呼叫 resolve() 時才回覆、關閉連線；對方先斷線時呼叫 on_abandon（例如停止那個腳本）。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .. import instance

MAX_REQUEST = 4 * 1024 * 1024   # 請求最多幾個位元組（AI 寫入的腳本內容也在請求裡，上限 1 MB，留一些餘裕）


class DeferredReply:
    """晚一點才有的回覆。由 handler 建立並回傳，結果出來時呼叫 resolve()。"""

    def __init__(self, on_abandon: Callable[[], None] | None = None):
        """on_abandon：還沒回覆對方就斷線時要做的事（例如取消那次 AI 呼叫）。"""
        self.on_abandon = on_abandon          # 回覆之前對方就斷線了（MCP 行程結束、AI 工具關閉）
        self._send: Callable[[dict[str, Any]], None] | None = None
        self._reply: dict[str, Any] | None = None
        self.done = False

    def resolve(self, reply: dict[str, Any]) -> None:
        """結果出來了：送出回覆（只有第一次有效）。還沒接上連線的話先記著，接上時再送。"""
        if self.done:
            return
        self.done = True
        if self._send is not None:
            self._send(reply)
        else:
            self._reply = reply               # 還沒交給 InstanceServer（handler 還沒回傳）：先記著

    def _attach(self, send: Callable[[dict[str, Any]], None]) -> None:
        """InstanceServer 把「怎麼回覆這條連線」交給它；結果已經先出來的話馬上送出。"""
        self._send = send
        if self._reply is not None:
            send(self._reply)

    def _abandoned(self) -> None:
        """連線在回覆之前就斷了：標記完成，並通知 on_abandon。"""
        if not self.done:
            self.done = True
            if self.on_abandon is not None:
                self.on_abandon()


class InstanceServer(QObject):
    """handler 收到請求（dict），回傳回覆（dict）。在主執行緒執行，可以直接操作介面。"""

    def __init__(self, root: str | Path, handler: Callable[[dict[str, Any]], dict[str, Any] | DeferredReply],
                 parent: QObject | None = None,
                 session_handler: Callable[[QLocalSocket, dict[str, Any]], None] | None = None):
        """
        root：腳本資料夾（管道名稱由它算出，不同腳本資料夾的 Button Wizard 互不干擾）；
        handler：處理一般請求；session_handler：接手 AI 工具的長連線。
        """
        super().__init__(parent)
        self.name = instance.server_name(root)
        self._handler = handler
        self._session_handler = session_handler   # 收到 ai_session 時把連線交給它（之後不由這裡處理）
        self._server = QLocalServer(self)
        # 只允許目前的使用者連線（其他使用者的程式不能叫這個 Button Wizard 執行腳本）
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        self._buffers: dict[QLocalSocket, bytearray] = {}

    def listen(self) -> bool:
        """開始等待連線。失敗時回傳 False（此時只是不能和其他程式溝通，不影響其他功能）。"""
        QLocalServer.removeServer(self.name)    # 清掉上次異常結束留下的名稱（Windows 上通常不需要）
        return self._server.listen(self.name)

    def close(self) -> None:
        """停止等待新的連線（程式結束時）。"""
        self._server.close()

    def _on_connection(self) -> None:
        """有新連線：建立它的接收緩衝區，資料到了就處理，斷線就清掉。"""
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            self._buffers[sock] = bytearray()
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(lambda s=sock: self._forget(s))
            if sock.bytesAvailable():
                self._on_ready(sock)

    def _forget(self, sock: QLocalSocket) -> None:
        """連線斷了：丟掉緩衝區，並在之後刪除連線物件。"""
        self._buffers.pop(sock, None)
        try:
            sock.deleteLater()
        except RuntimeError:
            pass        # 程式結束時連線可能已經跟著伺服器一起刪除了

    def _on_ready(self, sock: QLocalSocket) -> None:
        """
        連線有資料可讀：收到完整的一行（請求）就解析、交給 handler，再回覆。

        請求太大（超過 MAX_REQUEST 還沒換行）直接中斷連線，避免被灌爆記憶體。
        """
        buffer = self._buffers.get(sock)
        if buffer is None:
            return
        buffer += bytes(sock.readAll().data())
        if b"\n" not in buffer:
            if len(buffer) > MAX_REQUEST:
                sock.abort()
            return
        line = bytes(buffer).split(b"\n", 1)[0]
        self._buffers.pop(sock, None)
        try:
            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict):
                raise ValueError("請求要是 JSON 物件")
            if request.get("cmd") == "ai_session" and self._session_handler is not None:
                # 交給 AI 連線服務：它會自己回覆、保留這條連線（這裡不再讀它、也不關閉）
                sock.readyRead.disconnect()
                self._session_handler(sock, request)
                return
            reply = self._handler(request)
        except Exception as e:  # noqa: BLE001 - 任何錯誤都要回覆對方，不能讓它一直等
            reply = {"ok": False, "message": f"無法處理請求：{e}"}
        if isinstance(reply, DeferredReply):
            self._defer(sock, reply)
            return
        self._reply(sock, reply)

    @staticmethod
    def _reply(sock: QLocalSocket, reply: dict[str, Any]) -> None:
        """寫出回覆並關閉連線（一條連線只處理一個請求）。"""
        try:
            if sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
                return
            sock.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            sock.flush()
            sock.disconnectFromServer()
        except RuntimeError:
            pass        # 連線已經刪除（對方早就走了）

    def _defer(self, sock: QLocalSocket, deferred: DeferredReply) -> None:
        """保留連線，等 deferred.resolve() 再回覆。"""
        sock.disconnected.connect(deferred._abandoned)
        deferred._attach(lambda reply: self._reply(sock, reply))
