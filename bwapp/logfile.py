"""
附加寫入的紀錄檔：每一行都有完整的日期時間，超過 1 MB 時把舊的內容改名成 .old.log 再重新開始。

用在：
- Windows 工作排程器直接執行腳本時（沒有主控台、看不到輸出，見 cli.py 的 run --log-file）；
- AI 接口的動作紀錄 logs/ai.log（見 bwapp/ai）。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

LOG_FILE_LIMIT = 1024 * 1024    # 紀錄檔超過 1 MB 時，把舊的改名成 .old.log 再重新開始


class LogFile:
    """寫入失敗（例如磁碟滿了、沒有權限）時安靜略過，不影響正在做的事。"""

    def __init__(self, path: str | Path):
        """準備紀錄檔：建立資料夾；檔案太大時先把舊的改名成 .old.log（只保留一份舊的）。"""
        self.path = Path(path)
        self._lock = threading.Lock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_file() and self.path.stat().st_size > LOG_FILE_LIMIT:
                self.path.replace(self.path.with_suffix(".old.log"))
        except OSError:
            pass

    def write(self, text: str, when: float | None = None) -> None:
        """寫入一筆紀錄，每一行前面加上時間；多個執行緒同時寫時用鎖排隊，行才不會交錯。"""
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when or time.time()))
        lines = str(text).splitlines() or [""]
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                    for line in lines:
                        f.write(f"[{stamp}] {line}\n")
            except OSError:
                pass
