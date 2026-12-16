"""
抓取工具用的文字辨識：在背景執行緒辨識抓取時截下的截圖。

- 框選讀文字：辨識使用者框選的範圍，列出每一行。
- 抓座標：辨識點選位置附近，找出「游標底下的那一段文字」，用來產生 click_text("…")。

辨識的對象是抓取時截下的那張截圖（不是重新截螢幕），所以結果和使用者框選時看到的畫面完全一致。
第一次辨識要載入模型（約 1 秒），因此放在背景執行緒，介面不會卡住。
辨識與切段的邏輯在 bwapp.text_spot（錄製器也會用到）。
"""

from __future__ import annotations

import threading

import numpy as np
from PySide6.QtCore import QObject, Signal

from bw.geometry import Point

from ..text_spot import recognize


class OcrTask(QObject):
    """
    在背景執行緒辨識一張截圖。完成時發出 finished(list[TextLine])，失敗時發出 failed(str)。

    訊號是從背景執行緒發出的，Qt 會自動排進主執行緒的事件迴圈，
    所以接收的函式可以直接更新介面。
    """

    finished = Signal(object)
    failed = Signal(str)

    def start(self, image: np.ndarray, origin: Point, scale: float | None = None) -> None:
        """
        開始在背景辨識。image：截圖（BGR）；origin：截圖左上角的螢幕座標（結果換算成螢幕座標）；
        scale：辨識前放大的倍率（None = 自動）。
        """
        def run() -> None:
            """背景執行緒：辨識完發出 finished，出錯發出 failed（附上原因）。"""
            try:
                lines = recognize(image, origin, scale=scale)
            except Exception as exc:  # noqa: BLE001 - 背景執行緒的錯誤一律回報給介面
                # 例如缺少辨識元件：把原因告訴使用者
                self._emit(self.failed, str(exc) or type(exc).__name__)
            else:
                self._emit(self.finished, lines)

        threading.Thread(target=run, name="ocr-task", daemon=True).start()

    @staticmethod
    def _emit(signal, value) -> None:
        """從背景執行緒發出訊號；接收的對話框已經刪除時忽略。"""
        try:
            signal.emit(value)
        except RuntimeError:
            pass   # 對話框已經關閉、物件已刪除：結果不需要了
