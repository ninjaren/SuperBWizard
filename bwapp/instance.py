"""
同一份 Button Wizard 只開一個：和已經開著的 Button Wizard 溝通。

為什麼需要：
- 排程由開著的 Button Wizard 執行，開了兩個的話，每個排程都會執行兩次；
- 登入時自動啟動（縮在系統匣）之後，使用者再點一次捷徑，應該是把原本那個叫出來，而不是再開一個；
- Windows 工作排程器的工作（run --via-app）要先問問看：Button Wizard 開著的話就交給它執行，
  日誌看得到、F10 可以停止，也不會和使用者正在執行的腳本同時操作滑鼠鍵盤。

開著的 Button Wizard 用 Qt 的 QLocalServer 等待連線（見 gui/instance_server.py），
在 Windows 上它就是一個具名管道 \\\\.\\pipe\\<名稱>。這裡用一般的檔案操作連過去，不需要 Qt，
所以命令列的 run 也能使用。每次連線送一行 JSON，收到一行 JSON 回覆。

「同一份」是用腳本資料夾判斷的：不同資料夾的兩份 Button Wizard（例如測試用的另一份）可以同時開著。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

_ERROR_PIPE_BUSY = 231


def server_name(root: str | Path) -> str:
    """這個腳本資料夾對應的連線名稱（大小寫、斜線寫法不同也算同一個資料夾）。"""
    key = os.path.normcase(str(Path(root).resolve()))
    return "ButtonWizard-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def pipe_path(root: str | Path) -> str:
    return r"\\.\pipe" + "\\" + server_name(root)


def send(root: str | Path, message: dict[str, Any], timeout: float = 3.0) -> dict[str, Any] | None:
    """
    送一則訊息給開著的 Button Wizard，回傳它的回覆。
    沒有開著（或沒有在時間內回覆）時回傳 None。
    """
    path = pipe_path(root)
    deadline = time.monotonic() + timeout
    while True:
        try:
            pipe = open(path, "r+b", buffering=0)   # 讀寫完才關閉，見下方
            break
        except FileNotFoundError:
            return None                              # 沒有開著
        except OSError as e:
            # 剛好有別人連著（管道忙碌），稍等再試
            if getattr(e, "winerror", None) == _ERROR_PIPE_BUSY and time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            return None

    reply: list[bytes] = []

    def talk() -> None:
        """背景執行緒：送出一行 JSON 請求，再讀到換行為止當作回覆。"""
        # 讀寫放在另一個執行緒：對方卡住（例如介面忙碌）時，主執行緒才能在逾時後放棄
        try:
            pipe.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = pipe.read(4096)
                if not chunk:
                    break
                data += chunk
            reply.append(data)
        except OSError:
            pass

    worker = threading.Thread(target=talk, name="bw-instance-client", daemon=True)
    worker.start()
    worker.join(max(0.1, deadline - time.monotonic()))
    if worker.is_alive():
        # 對方沒有回應：放著讓背景執行緒自己結束（在另一個執行緒還在讀的時候關閉管道，Windows 可能會卡住）
        return None
    try:
        pipe.close()
    except OSError:
        pass
    if not reply:
        return None
    try:
        data = json.loads(reply[0].decode("utf-8"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None
