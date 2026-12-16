"""
錄製器：錄下使用者的鍵盤滑鼠操作，轉成 bw 腳本。

    hooks.py    用 Windows 低階勾子收集原始事件
    events.py   原始事件的資料型別
    codegen.py  把事件整理成點擊、文字輸入、組合鍵等，產生程式碼
    snapshots.py 按下滑鼠鍵時截下附近畫面，錄製後辨識「點的是哪段文字」
"""

from .codegen import CodegenOptions, click_keys, count_actions, generate_body, generate_script
from .events import KeyEvent, MouseButtonEvent, MouseMoveEvent, Recording, WheelEvent
from .hooks import InputRecorder, RecorderError

__all__ = [
    "CodegenOptions", "InputRecorder", "KeyEvent", "MouseButtonEvent", "MouseMoveEvent",
    "Recording", "RecorderError", "WheelEvent", "click_keys", "count_actions", "generate_body", "generate_script",
]
