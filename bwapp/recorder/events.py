"""
錄製到的原始輸入事件。

錄製器只負責「忠實記下發生了什麼」，不做任何判斷；
要把事件整理成點擊、雙擊、拖曳、文字輸入等動作，是 codegen.py 的工作。
這樣分開之後，轉換規則可以用假的事件單獨測試，不需要真的按鍵盤滑鼠。

時間 t 都是「從開始錄製算起的秒數」。座標都是螢幕實體像素（和 bw.position() 一致）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class KeyEvent:
    """鍵盤按下或放開一個鍵。"""
    t: float
    vk: int            # 虛擬鍵碼。左右分開的修飾鍵會是 0xA0~0xA5（LShift、RCtrl…）
    down: bool         # True = 按下（按住不放時會重複收到按下），False = 放開
    # vk 是 VK_PACKET（0xE7）時，這是直接送出的字元（type_text、表情符號面板等會這樣送）。
    # 表情符號等超出 BMP 的字元會分成兩個 UTF-16 代理字元，各是一個事件。
    char: str = ""


@dataclass(frozen=True, slots=True)
class MouseButtonEvent:
    """滑鼠按鍵按下或放開，以及當時的位置。"""
    t: float
    button: str        # "left"、"right"、"middle"、"x1"、"x2"
    down: bool
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class MouseMoveEvent:
    """滑鼠移動到 (x, y)（錄製器會抽樣，不是每一個移動都記）。"""
    t: float
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class WheelEvent:
    """滾輪轉動（horizontal = True 是左右捲動），以及當時的位置。"""
    t: float
    delta: int         # 正數 = 往上（或往右），120 = 一格
    horizontal: bool
    x: int
    y: int


InputEvent = KeyEvent | MouseButtonEvent | MouseMoveEvent | WheelEvent


@dataclass
class Recording:
    """一次錄製的結果：事件，以及產生程式碼時需要的系統設定。"""

    events: list[InputEvent] = field(default_factory=list)
    duration: float = 0.0
    caps_lock: bool = False            # 開始錄製時 Caps Lock 是否開著（影響英文字母大小寫）
    double_click_time: float = 0.5     # 系統的雙擊判定時間（秒）
    double_click_size: int = 4         # 雙擊時兩下之間可以偏移的距離（像素）
    drag_threshold: int = 4            # 按下到放開移動超過這個距離才算拖曳（像素）
    # 每次按下滑鼠鍵時截下的附近畫面（snapshots.ClickSnapshot），鍵是 (時間, x, y)
    snapshots: dict[tuple[float, int, int], Any] = field(default_factory=dict)
    # 辨識快照後，點在文字上的點擊 → text_spot.ClickText（錄製結束後才填入；空的 = 還沒辨識或都不是文字）
    click_texts: dict[tuple[float, int, int], Any] = field(default_factory=dict)
