"""
bw — Button Wizard 腳本 API。

腳本開頭寫一行就能使用全部功能：

    from bw import *

    move(100, 200)
    click()
    press("enter")
    type_text("你好")
    pos = find_image("images/ok.png")
    if pos:
        click(pos)
    w = Window.find(title="記事本")
    w.type_text("背景輸入")
    sleep(1)              # 延遲 1 秒（可被停止/暫停）
    log("完成")

座標說明：
- 前景函式（click、move、find_image…）使用「螢幕座標」。
- Window 物件的方法（w.click、w.find_image…）使用「視窗內座標」。
"""

from ._win32 import enable_dpi_awareness as _enable_dpi_awareness

# 必須在任何截圖或座標計算之前宣告 DPI 感知，否則縮放螢幕上的座標會錯位
_enable_dpi_awareness()

from . import keycodes  # noqa: E402
from .config import Config, config  # noqa: E402
from .geometry import Point, Region  # noqa: E402
from .image import (  # noqa: E402
    color_match,
    find_all_colors,
    find_all_images,
    find_color,
    find_image,
    image_similarity,
    wait_image,
    wait_image_gone,
)
from .keyboard import hotkey, is_pressed, key_down, key_up, press, type_text  # noqa: E402
from .mouse import (  # noqa: E402
    click,
    double_click,
    drag,
    hscroll,
    is_button_pressed,
    middle_click,
    mouse_down,
    mouse_up,
    move,
    move_rel,
    position,
    right_click,
    scroll,
)
from .runtime import (  # noqa: E402
    ScriptStopped,
    checkpoint,
    is_stopping,
    log,
    script_dir,
    sleep,
    stop,
)
from .screen import (  # noqa: E402
    capture,
    load_image,
    monitors,
    pixel,
    pixel_hex,
    save_image,
    screen_size,
    virtual_screen,
)
from .text_ocr import (  # noqa: E402
    TextResult,
    click_text,
    find_all_text,
    find_text,
    ocr,
    read_number,
    read_numbers,
    read_text,
    wait_text,
    wait_text_gone,
)
from .window import (  # noqa: E402
    Window,
    WindowError,
    find_window,
    find_windows,
    foreground_window,
    wait_window,
)

__version__ = "0.1.0"

# `from bw import *` 匯出的名稱
__all__ = [
    # 執行期控制
    "sleep", "log", "stop", "checkpoint", "is_stopping", "script_dir", "ScriptStopped",
    # 設定與型別
    "config", "Config", "Point", "Region", "keycodes",
    # 滑鼠
    "position", "move", "move_rel", "click", "double_click", "right_click", "middle_click",
    "mouse_down", "mouse_up", "drag", "scroll", "hscroll", "is_button_pressed",
    # 鍵盤
    "press", "key_down", "key_up", "hotkey", "type_text", "is_pressed",
    # 螢幕
    "capture", "pixel", "pixel_hex", "screen_size", "virtual_screen", "monitors",
    "load_image", "save_image",
    # 找圖找色
    "find_image", "find_all_images", "wait_image", "wait_image_gone", "image_similarity",
    "find_color", "find_all_colors", "color_match",
    # 文字辨識（OCR）
    "ocr", "read_text", "find_text", "find_all_text", "click_text", "wait_text", "wait_text_gone",
    "read_number", "read_numbers", "TextResult",
    # 視窗
    "Window", "WindowError", "find_window", "find_windows", "wait_window", "foreground_window",
]
