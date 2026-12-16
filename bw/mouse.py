"""
前景滑鼠操作（SendInput）。

這裡的操作會「真的」移動滑鼠游標，座標是螢幕座標（多螢幕時為虛擬桌面座標，
主螢幕左上角是 (0, 0)，左邊或上面的螢幕座標可以是負數）。
要在不移動滑鼠的情況下操作某個視窗，請用 Window 物件的背景操作方法。
"""

from __future__ import annotations

import ctypes
import math
from ctypes import wintypes

from . import _win32 as w32
from . import runtime
from .config import config
from .geometry import Point, PointLike

# 各個滑鼠鍵對應的 (按下旗標, 放開旗標, mouseData)
_BUTTONS: dict[str, tuple[int, int, int]] = {
    "left": (w32.MOUSEEVENTF_LEFTDOWN, w32.MOUSEEVENTF_LEFTUP, 0),
    "right": (w32.MOUSEEVENTF_RIGHTDOWN, w32.MOUSEEVENTF_RIGHTUP, 0),
    "middle": (w32.MOUSEEVENTF_MIDDLEDOWN, w32.MOUSEEVENTF_MIDDLEUP, 0),
    "x1": (w32.MOUSEEVENTF_XDOWN, w32.MOUSEEVENTF_XUP, w32.XBUTTON1),
    "x2": (w32.MOUSEEVENTF_XDOWN, w32.MOUSEEVENTF_XUP, w32.XBUTTON2),
}

# 各個滑鼠鍵對應的虛擬鍵碼（用 GetAsyncKeyState 檢查是否按著）
BUTTON_VKS: dict[str, int] = {"left": 0x01, "right": 0x02, "middle": 0x04, "x1": 0x05, "x2": 0x06}

# 腳本目前「按著沒放」的滑鼠鍵，腳本結束時會自動放開
_held_buttons: set[str] = set()


# ---------------------------------------------------------------------------
# 底層：送出滑鼠事件
# ---------------------------------------------------------------------------
def _send(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
    """送出一個滑鼠事件。data 可能是負數（滾輪往下），要轉成 32 位元無號整數。"""
    inp = w32.INPUT(type=w32.INPUT_MOUSE)
    inp.mi = w32.MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, w32.BW_INPUT_TAG)
    sent = w32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(w32.INPUT))
    if sent != 1:
        # 最常見的原因：目標視窗以系統管理員身分執行（UIPI 阻擋）
        raise OSError(ctypes.get_last_error(), "SendInput 失敗（目標程式可能以系統管理員身分執行）")


def _virtual_screen() -> tuple[int, int, int, int]:
    """取得虛擬桌面（所有螢幕合起來）的 (left, top, width, height)。"""
    return (
        w32.GetSystemMetrics(w32.SM_XVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_YVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_CXVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_CYVIRTUALSCREEN),
    )


def _move_absolute(x: int, y: int) -> None:
    """
    把游標瞬間移到螢幕座標 (x, y)。

    SendInput 的絕對座標不是像素，而是把整個虛擬桌面對應到 0~65535。
    這裡負責換算；換算可能有 1 像素的捨入誤差，所以最後再用 SetCursorPos 校正。
    """
    vx, vy, vw, vh = _virtual_screen()
    # 先扣掉虛擬桌面的左上角（可能是負數），再依比例換成 0~65535；max(…, 1) 避免除以 0
    nx = round((x - vx) * 65535 / max(vw - 1, 1))
    ny = round((y - vy) * 65535 / max(vh - 1, 1))
    _send(w32.MOUSEEVENTF_MOVE | w32.MOUSEEVENTF_ABSOLUTE | w32.MOUSEEVENTF_VIRTUALDESK, nx, ny)
    # 校正捨入誤差（SetCursorPos 不會產生滑鼠事件，只修正最終位置）
    if position() != (x, y):
        w32.SetCursorPos(x, y)


def _resolve_point(x: int | PointLike | None, y: int | None) -> Point | None:
    """
    統一處理座標參數，讓函式可以用三種方式呼叫：
        click()          → 在目前位置（回傳 None）
        click(100, 200)  → 兩個數字
        click(pos)       → 一個 Point 或 (x, y)
    """
    if x is None:
        return None
    if y is None:
        px, py = x  # type: ignore[misc]
        return Point(int(px), int(py))
    return Point(int(x), int(y))  # type: ignore[arg-type]


def _check_button(button: str) -> tuple[int, int, int]:
    """把滑鼠鍵名稱（不分大小寫）換成 (按下旗標, 放開旗標, mouseData)；名稱錯誤時丟出中文說明。"""
    try:
        return _BUTTONS[button.lower()]
    except KeyError:
        raise ValueError(f"不認識的滑鼠鍵：{button!r}，可用：{', '.join(_BUTTONS)}") from None


# ---------------------------------------------------------------------------
# 公開 API
# ---------------------------------------------------------------------------
def position() -> Point:
    """取得滑鼠目前的螢幕座標。"""
    pt = wintypes.POINT()
    w32.GetCursorPos(ctypes.byref(pt))
    return Point(pt.x, pt.y)


def move(x: int | PointLike, y: int | None = None, duration: float | None = None) -> None:
    """
    把滑鼠移到螢幕座標 (x, y)。

    duration：移動花費的秒數。0 = 瞬間移動；大於 0 會沿著平滑曲線移動，
    比較像真人操作。不指定時使用 config.move_duration。
    """
    runtime.checkpoint()
    target = _resolve_point(x, y)
    # move 一定要給座標，所以 _resolve_point 不會回傳 None；assert 只是告訴型別檢查器
    assert target is not None
    duration = config.move_duration if duration is None else duration

    if duration <= 0:
        _move_absolute(*target)
        return

    start = position()
    distance = math.hypot(target.x - start.x, target.y - start.y)
    # 大約每 10 毫秒移動一步，但至少 2 步
    steps = max(2, int(duration / 0.01))
    # 距離不到 2 像素就沒必要分段移動，一步到位
    if distance < 2:
        steps = 1
    for i in range(1, steps + 1):
        t = i / steps
        # ease-in-out 曲線：起步和結束慢、中間快
        eased = t * t * (3 - 2 * t)
        _move_absolute(
            round(start.x + (target.x - start.x) * eased),
            round(start.y + (target.y - start.y) * eased),
        )
        # 用 runtime.sleep 而不是 time.sleep：按下停止或暫停時能立刻反應
        runtime.sleep(duration / steps)


def move_rel(dx: int, dy: int) -> None:
    """
    從目前位置相對移動 (dx, dy) 像素。

    注意：相對移動會受到 Windows「提高指標的精確度」（滑鼠加速）影響，
    實際移動的距離可能不等於 dx、dy。很多 3D 遊戲只吃相對移動，才需要用這個。
    """
    runtime.checkpoint()
    _send(w32.MOUSEEVENTF_MOVE, int(dx), int(dy))


def mouse_down(button: str = "left") -> None:
    """按下滑鼠鍵不放（記得之後呼叫 mouse_up；腳本結束時也會自動放開）。"""
    runtime.checkpoint()
    down, _, data = _check_button(button)
    _send(down, data=data)
    _held_buttons.add(button.lower())


def mouse_up(button: str = "left") -> None:
    """放開滑鼠鍵。"""
    _, up, data = _check_button(button)
    _send(up, data=data)
    _held_buttons.discard(button.lower())


def click(
    x: int | PointLike | None = None,
    y: int | None = None,
    button: str = "left",
    clicks: int = 1,
    interval: float | None = None,
) -> None:
    """
    點擊滑鼠。

        click()                    # 在目前位置點左鍵
        click(100, 200)            # 移到 (100, 200) 再點
        click(pos, button="right") # 在 pos 點右鍵
        click(pos, clicks=3)       # 連點三下

    interval：多次點擊之間的間隔秒數，不指定時使用 config.double_click_interval。
    """
    runtime.checkpoint()
    target = _resolve_point(x, y)
    if target is not None:
        move(target)
    interval = config.double_click_interval if interval is None else interval
    for i in range(clicks):
        mouse_down(button)
        runtime.sleep(config.click_delay)
        mouse_up(button)
        if i < clicks - 1:
            runtime.sleep(interval)


def double_click(x: int | PointLike | None = None, y: int | None = None, button: str = "left") -> None:
    """雙擊。"""
    click(x, y, button=button, clicks=2)


def right_click(x: int | PointLike | None = None, y: int | None = None) -> None:
    """點擊右鍵。"""
    click(x, y, button="right")


def middle_click(x: int | PointLike | None = None, y: int | None = None) -> None:
    """點擊中鍵（滾輪鍵）。"""
    click(x, y, button="middle")


def drag(
    start: PointLike,
    end: PointLike,
    button: str = "left",
    duration: float = 0.3,
) -> None:
    """從 start 按住拖曳到 end 再放開。duration 是拖曳過程花費的秒數。"""
    move(start)
    mouse_down(button)
    try:
        runtime.sleep(0.05)
        # 按下後稍等一下再移動、移動後稍等再放開：太快的話很多程式不會當成拖曳
        move(end, duration=duration)
        runtime.sleep(0.05)
    finally:
        mouse_up(button)


def scroll(clicks: int, x: int | PointLike | None = None, y: int | None = None) -> None:
    """
    垂直捲動滾輪。clicks 為正數往上捲，負數往下捲，單位是「格」。
    指定座標時會先移過去再捲（滾輪事件會送給游標下的視窗）。
    """
    runtime.checkpoint()
    target = _resolve_point(x, y)
    if target is not None:
        move(target)
    # Windows 規定一格 = 120（WHEEL_DELTA），正數往上、負數往下
    _send(w32.MOUSEEVENTF_WHEEL, data=int(clicks) * w32.WHEEL_DELTA)


def hscroll(clicks: int, x: int | PointLike | None = None, y: int | None = None) -> None:
    """水平捲動。clicks 為正數往右，負數往左。"""
    runtime.checkpoint()
    target = _resolve_point(x, y)
    if target is not None:
        move(target)
    _send(w32.MOUSEEVENTF_HWHEEL, data=int(clicks) * w32.WHEEL_DELTA)


def is_button_pressed(button: str = "left") -> bool:
    """檢查某個滑鼠鍵目前是否按著（包含使用者實際按的）。"""
    vk = BUTTON_VKS.get(button.lower())
    if vk is None:
        raise ValueError(f"不認識的滑鼠鍵：{button!r}")
    return bool(w32.GetAsyncKeyState(vk) & 0x8000)


def release_all() -> None:
    """放開腳本按著沒放的所有滑鼠鍵。腳本結束時會自動呼叫。"""
    # 複製一份再走訪：mouse_up 會從 _held_buttons 移除元素
    for button in list(_held_buttons):
        try:
            mouse_up(button)
        except OSError:
            # 送不出去（例如目標程式權限較高）也要從清單移除，免得下次又重試
            _held_buttons.discard(button)


# 腳本結束時自動放開所有滑鼠鍵，避免一直「按著」造成誤拖曳
runtime.register_cleanup(release_all)
