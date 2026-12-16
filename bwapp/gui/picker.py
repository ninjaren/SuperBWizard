"""
螢幕抓取工具：

- 抓座標／顏色（point）：在螢幕上點一下，取得螢幕座標、顏色、底下的視窗與視窗內座標。
- 截取圖片（region）：拖曳框選範圍，存成找圖用的樣板圖片。
- 框選讀文字（text）：拖曳框選範圍，辨識範圍內的文字，產生 read_text、click_text 等程式碼。

抓座標時也會辨識點選位置附近的文字：點在按鈕的文字上，就能直接產生 click_text("確定")。

做法：先截下整個螢幕，再在每個螢幕上蓋一個全螢幕、置頂的視窗顯示這張截圖。
使用者看起來像是直接在桌面上操作，其實是在截圖上選取，所以畫面不會在選取途中變動。
游標旁會顯示放大鏡、座標與顏色。

座標一律用 GetCursorPos 取得的「實體像素」，和腳本 API 的座標完全一致；
Qt 的座標只用來繪圖。
"""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import numpy as np
from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QRegion,
    QScreen,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import bw
from bw import _win32 as w32
from bw.geometry import Point, Region

from .. import text_spot
from ..fsutil import validate_name
from ..text_spot import TextLine, intersect, padded
from .text_pick import OcrTask

# ---------------------------------------------------------------------------
# 找出游標底下的視窗（略過我們自己的覆蓋視窗）
# ---------------------------------------------------------------------------
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_DWMWA_CLOAKED = 14

_GetWindowLongPtrW = getattr(w32.user32, "GetWindowLongPtrW", None) or w32.user32.GetWindowLongW
_GetWindowLongPtrW.restype = w32.LONG_PTR
_GetWindowLongPtrW.argtypes = [w32.HWND, ctypes.c_int]

try:
    _dwmapi = ctypes.WinDLL("dwmapi")
    _DwmGetWindowAttribute = _dwmapi.DwmGetWindowAttribute
    _DwmGetWindowAttribute.restype = ctypes.c_long
    _DwmGetWindowAttribute.argtypes = [w32.HWND, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
except (OSError, AttributeError):
    _DwmGetWindowAttribute = None


def _is_cloaked(hwnd: int) -> bool:
    """被 DWM「隱藏」的視窗（例如其他虛擬桌面、背景中的 UWP 程式）看起來可見但其實看不到。"""
    if _DwmGetWindowAttribute is None:
        return False
    value = ctypes.c_int(0)
    _DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
    return value.value != 0


def window_at(x: int, y: int, exclude_pid: int | None = None) -> bw.Window | None:
    """
    找出螢幕座標 (x, y) 最上層的頂層視窗，略過 exclude_pid 行程的視窗。

    不能直接用 WindowFromPoint：抓取時我們自己的全螢幕覆蓋視窗就在最上層。
    EnumWindows 是依 Z 順序（由上到下）列舉，所以第一個符合的就是使用者看到的那個。
    """
    from bw.window import _enum_windows

    for hwnd in _enum_windows():
        if not w32.IsWindowVisible(hwnd) or w32.IsIconic(hwnd):
            continue
        if _GetWindowLongPtrW(hwnd, _GWL_EXSTYLE) & _WS_EX_TRANSPARENT:
            continue  # 滑鼠穿透的視窗（例如某些螢幕疊加層），使用者點不到它
        w = bw.Window(hwnd)
        if exclude_pid is not None and w.pid == exclude_pid:
            continue
        try:
            rect = w.rect
        except bw.WindowError:
            continue
        if rect.width <= 0 or rect.height <= 0 or not rect.contains(x, y):
            continue
        if _is_cloaked(hwnd):
            continue
        return w
    return None


# ---------------------------------------------------------------------------
# 抓取結果
# ---------------------------------------------------------------------------
@dataclass
class WindowInfo:
    """抓取當下游標底下那個視窗的資料（先記下來：結果對話框打開時，視窗可能已經移動或關閉）。"""
    hwnd: int
    title: str
    class_name: str
    process_name: str
    client_origin: Point   # 視窗內容區左上角的螢幕座標
    client_size: tuple[int, int]
    rect: Region | None = None   # 整個視窗（含標題列與邊框）的螢幕範圍

    @classmethod
    def of(cls, w: bw.Window) -> WindowInfo | None:
        """從 bw.Window 取出需要的資料；視窗剛好關掉時回傳 None。"""
        try:
            return cls(w.hwnd, w.title, w.class_name, w.process_name,
                       w.client_to_screen(0, 0), w.client_size, w.rect)
        except bw.WindowError:
            return None

    @property
    def client_region(self) -> Region:
        """內容區的螢幕範圍。"""
        return Region(self.client_origin.x, self.client_origin.y, *self.client_size)

    @property
    def is_desktop(self) -> bool:
        """桌面或工作列：對它們做背景操作沒有意義。"""
        return self.class_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")


@dataclass
class PickResult:
    """一次抓取的結果：點了哪裡（或框了哪裡）、那裡的顏色、底下的視窗，以及截下來的圖片。"""
    mode: str                         # "point"、"region" 或 "text"
    point: Point                      # 點選的位置；region／text 模式為範圍左上角
    color: tuple[int, int, int]       # 點選位置（region／text 為中心點）的顏色
    window: WindowInfo | None         # 底下的視窗
    region: Region | None = None      # region／text 模式的範圍
    image: np.ndarray | None = None   # region／text 模式截下的圖片（BGR）
    # point 模式：點選位置附近的截圖與它的螢幕範圍，用來辨識「游標底下的文字」
    context_image: np.ndarray | None = None
    context_region: Region | None = None

    @property
    def color_hex(self) -> str:
        """顏色的 #RRGGBB 寫法。"""
        r, g, b = self.color
        return f"#{r:02X}{g:02X}{b:02X}"

    def to_client(self, r: Region) -> Region | None:
        """把螢幕範圍換算成視窗內容區座標；超出內容區的部分會裁掉，完全在外面則為 None。"""
        if self.window is None:
            return None
        clipped = intersect(r, self.window.client_region)
        if clipped is None:
            return None
        ox, oy = self.window.client_origin
        return Region(clipped.left - ox, clipped.top - oy, clipped.width, clipped.height)

    @property
    def client_point(self) -> Point | None:
        """點選位置相對於視窗內容區的座標（不在內容區內則為 None）。"""
        if self.window is None:
            return None
        cx = self.point.x - self.window.client_origin.x
        cy = self.point.y - self.window.client_origin.y
        w, h = self.window.client_size
        return Point(cx, cy) if 0 <= cx < w and 0 <= cy < h else None


def context_region(p: Point, win: WindowInfo | None, size: tuple[int, int]) -> Region:
    """
    抓座標時要辨識的附近範圍：以 p 為中心、大小 size，並裁到 p 所在的視窗裡面
    （p 在內容區就裁到內容區，在標題列等處就裁到整個視窗；桌面不裁）。
    """
    return text_spot.context_region(p, size, window_bounds(win, p))


def window_bounds(win: WindowInfo | None, p: Point) -> Region | None:
    """p 所在的視窗範圍：在內容區裡就是內容區，否則是整個視窗；桌面或沒有視窗時為 None。"""
    if win is None or win.is_desktop:
        return None
    client = win.client_region
    return client if client.contains(p.x, p.y) else win.rect


def _quote(text: str) -> str:
    """把字串轉成 Python 的雙引號字串常值（保留中文）。"""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _find_window_code(win: WindowInfo) -> str:
    """產生找到這個視窗的程式碼：有標題就用標題加類別名稱，沒有標題就只用類別名稱。"""
    if win.title:
        return f"w = Window.find(title={_quote(win.title)}, class_name={_quote(win.class_name)})"
    return f"w = Window.find(class_name={_quote(win.class_name)})"


@dataclass
class Snippet:
    """結果對話框裡可以選的一段程式碼：label 是清單上的說明，code 是要插入的程式碼。"""
    label: str
    code: str
    needs_image: bool = False   # 插入前要先把圖片存檔


def _region_code(r: Region) -> str:
    """範圍寫成程式碼裡的 tuple：(left, top, width, height)。"""
    return f"({r.left}, {r.top}, {r.width}, {r.height})"


def _text_snippets(result: PickResult, win: WindowInfo | None, text: str,
                   text_region: Region | None) -> list[Snippet]:
    """點選位置底下有文字時：用文字找按鈕、點擊、等待。"""
    q = _quote(text)
    snippets = [
        Snippet(f"點擊文字「{text}」", f"click_text({q})"),
    ]
    if text_region is not None:
        near = _region_code(padded(text_region, 100, 30))
        snippets.append(Snippet("只在附近找文字並點擊（較快、較不會誤判）", f"click_text({q}, region={near})"))
    snippets += [
        Snippet("等待這段文字出現",
                f"pos = wait_text({q}, timeout=10)\nif pos is None:\n"
                f"    log({_quote(f'等不到「{text}」')}, level=\"error\")\n    stop()"),
        Snippet("等待這段文字消失", f"wait_text_gone({q}, timeout=10)"),
    ]
    if win is not None:
        snippets += [
            Snippet("找到這個視窗", _find_window_code(win)),
            Snippet("在視窗中背景找文字並點擊", f"w.click_text({q})"),
        ]
    snippets.append(Snippet("文字", q))
    return snippets


def build_snippets(result: PickResult, image_name: str = "圖片", text: str | None = None,
                   text_region: Region | None = None, has_number: bool = False) -> list[Snippet]:
    """
    依抓取結果產生可以插入的程式碼。

    text：point 模式為游標底下的文字、text 模式為使用者選的「要找的文字」；None 或空字串表示沒有。
    text_region：那段文字的螢幕範圍（point 模式用來產生「只在附近找」）。
    has_number：text 模式中辨識結果有沒有數字（有才提供讀數字的程式碼）。
    """
    snippets: list[Snippet] = []
    win = result.window if result.window and not result.window.is_desktop else None

    if result.mode == "point":
        x, y = result.point
        color = result.color_hex
        snippets += [
            Snippet("點擊這個位置", f"click({x}, {y})"),
            Snippet("移動滑鼠到這裡", f"move({x}, {y})"),
            Snippet("檢查這點的顏色",
                    f'if color_match({x}, {y}, "{color}", tolerance=10):\n    log("顏色符合")'),
            Snippet("等到這點變成這個顏色",
                    f'while not color_match({x}, {y}, "{color}", tolerance=10):\n    sleep(0.2)'),
            Snippet("座標", f"{x}, {y}"),
            Snippet("顏色", f'"{color}"'),
        ]
        client = result.client_point
        if win is not None and client is not None:
            snippets += [
                Snippet("找到這個視窗", _find_window_code(win)),
                Snippet("背景點擊（視窗內座標）", f"w.click({client.x}, {client.y})"),
                Snippet("前景點擊（視窗內座標）", f"w.foreground_click({client.x}, {client.y})"),
            ]
        if text:
            # 有文字時，用文字點擊比座標更可靠（視窗移動、介面改版都還找得到），放到最前面
            snippets = _text_snippets(result, win, text, text_region) + snippets
    elif result.mode == "text":
        assert result.region is not None
        r = result.region
        rc = _region_code(r)
        snippets.append(Snippet("讀出這個範圍的文字", f"text = read_text({rc})\nlog(text)"))
        if has_number:
            snippets.append(Snippet("讀出這個範圍的數字",
                                    f"number = read_number({rc})\nif number is not None:\n    log(number)"))
        if text:
            q = _quote(text)
            snippets += [
                Snippet(f"在這個範圍找「{text}」並點擊", f"click_text({q}, region={rc})"),
                Snippet("等待這段文字出現",
                        f"pos = wait_text({q}, region={rc}, timeout=10)\nif pos is None:\n"
                        f"    log({_quote(f'等不到「{text}」')}, level=\"error\")\n    stop()"),
                Snippet("等待這段文字消失", f"wait_text_gone({q}, region={rc}, timeout=10)"),
                Snippet("判斷範圍裡有沒有這段文字",
                        f"if find_text({q}, region={rc}):\n    log({_quote(f'有「{text}」')})"),
            ]
        client = result.to_client(r)
        if win is not None and client is not None:
            cc = _region_code(client)
            snippets += [
                Snippet("找到這個視窗", _find_window_code(win)),
                Snippet("在視窗中背景讀文字（視窗內座標）", f"text = w.read_text({cc})\nlog(text)"),
            ]
            if text:
                snippets.append(Snippet("在視窗中背景找文字並點擊", f"w.click_text({_quote(text)}, region={cc})"))
        snippets.append(Snippet("範圍 (left, top, width, height)", f"region = {rc}"))
    else:
        assert result.region is not None
        r = result.region
        path = f"images/{image_name}.png"
        pad = 50  # 搜尋範圍往外擴一點，目標稍微移動也找得到
        snippets += [
            Snippet("找圖並點擊", f'pos = find_image("{path}")\nif pos:\n    click(pos)', True),
            Snippet("只在附近找（較快、較不會誤判）",
                    f'pos = find_image("{path}", region=({r.left - pad}, {r.top - pad}, '
                    f'{r.width + pad * 2}, {r.height + pad * 2}))\nif pos:\n    click(pos)', True),
            Snippet("等待圖片出現",
                    f'pos = wait_image("{path}", timeout=10)\nif pos is None:\n'
                    f'    log("等不到圖片", level="error")\n    stop()', True),
        ]
        if win is not None:
            snippets += [
                Snippet("找到這個視窗", _find_window_code(win)),
                Snippet("在視窗中背景找圖並點擊",
                        f'pos = w.find_image("{path}")\nif pos:\n    w.click(pos)', True),
            ]
        snippets.append(Snippet("範圍 (left, top, width, height)",
                                f"region = ({r.left}, {r.top}, {r.width}, {r.height})"))
    return snippets


# ---------------------------------------------------------------------------
# 全螢幕覆蓋視窗
# ---------------------------------------------------------------------------
def _to_qimage(bgr: np.ndarray) -> QImage:
    """BGR numpy 陣列 → QImage（會複製一份，避免陣列被回收後影像失效）。"""
    data = np.ascontiguousarray(bgr)
    h, w = data.shape[:2]
    return QImage(data.data, w, h, data.strides[0], QImage.Format.Format_BGR888).copy()


class _Overlay(QWidget):
    """蓋在單一螢幕上的覆蓋視窗。"""

    MAGNIFY_RADIUS = 7      # 放大鏡取樣半徑（像素）→ 15x15
    MAGNIFY_SCALE = 9       # 放大倍率

    def __init__(self, picker: ScreenPicker, screen: QScreen, physical: Region, image: QImage):
        """
        picker：控制抓取流程的物件；screen：要蓋住的螢幕；physical：這個螢幕的實體像素範圍；
        image：開始抓取時截下的這個螢幕的畫面（覆蓋視窗畫的是這張靜止的圖，不是即時畫面）。
        """
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self._picker = picker
        self.physical = physical
        self._dpr = screen.devicePixelRatio()
        self._pixmap = QPixmap.fromImage(image)
        self._pixmap.setDevicePixelRatio(self._dpr)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())

    def to_local(self, p: Point) -> QPoint:
        """實體像素座標 → 這個覆蓋視窗的 Qt 座標。"""
        return QPoint(round((p.x - self.physical.left) / self._dpr),
                      round((p.y - self.physical.top) / self._dpr))

    # --- 事件：一律轉給 picker 處理，座標用 GetCursorPos 的實體像素 ---
    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """滑鼠移動：通知 picker 更新游標位置與底下的視窗。"""
        self._picker.on_move(bw.position())

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """按下左鍵：開始點選或框選；按其他鍵（右鍵）= 取消。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._picker.on_press(bw.position())
        else:
            self._picker.cancel()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """放開左鍵：完成點選或框選。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._picker.on_release(bw.position())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Esc 取消；其他按鍵（方向鍵微調、Enter 確定）交給 picker。"""
        if event.key() == Qt.Key.Key_Escape:
            self._picker.cancel()
        else:
            self._picker.on_key(event.key())

    # --- 繪圖 ---
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        """畫出截圖，再疊上框選範圍（範圍外變暗）、十字線與游標旁的資訊框。"""
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        picker = self._picker
        cursor = picker.cursor
        selection = picker.selection_region()

        if picker.drag_mode:
            # 選取範圍以外蓋一層半透明的暗色，讓選取範圍更明顯
            dim = QColor(0, 0, 0, 90)
            if selection is None:
                painter.fillRect(self.rect(), dim)
            else:
                sel = QRect(self.to_local(Point(selection.left, selection.top)),
                            self.to_local(Point(selection.right, selection.bottom)))
                painter.save()
                painter.setClipRegion(QRegion(self.rect()).subtracted(QRegion(sel)))
                painter.fillRect(self.rect(), dim)
                painter.restore()
                painter.setPen(QPen(QColor("#00A2FF"), 2))
                painter.drawRect(sel.adjusted(0, 0, -1, -1))
                self._draw_label(painter, sel.topLeft() + QPoint(0, -24),
                                 f"{selection.width} × {selection.height}")

        if cursor is not None and self.physical.contains(cursor.x, cursor.y):
            local = self.to_local(cursor)
            # 十字線
            painter.setPen(QPen(QColor(255, 0, 0, 160), 1, Qt.PenStyle.DashLine))
            painter.drawLine(0, local.y(), self.width(), local.y())
            painter.drawLine(local.x(), 0, local.x(), self.height())
            self._draw_info_panel(painter, local, cursor)
        painter.end()

    def _draw_label(self, painter: QPainter, pos: QPoint, text: str) -> None:
        """畫一個黑底白字的小標籤（例如框選範圍的大小）。"""
        font = QFont(self.font())
        font.setPointSize(10)
        painter.setFont(font)
        rect = painter.fontMetrics().boundingRect(text).adjusted(-6, -3, 6, 3)
        rect.moveTopLeft(QPoint(max(0, pos.x()), max(0, pos.y())))
        painter.fillRect(rect, QColor(0, 0, 0, 180))
        painter.setPen(QColor("white"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_info_panel(self, painter: QPainter, local: QPoint, cursor: Point) -> None:
        """游標旁的資訊框：放大鏡、座標、顏色、視窗。"""
        picker = self._picker
        size = (self.MAGNIFY_RADIUS * 2 + 1) * self.MAGNIFY_SCALE
        lines = [
            f"螢幕座標：{cursor.x}, {cursor.y}",
            f"顏色：{picker.color_hex_at(cursor)}",
        ]
        win = picker.hover_window
        if win is not None:
            title = win.title or "（無標題）"
            if len(title) > 22:
                title = title[:21] + "…"
            lines.append(f"視窗：{title}")
            cx, cy = cursor.x - win.client_origin.x, cursor.y - win.client_origin.y
            if 0 <= cx < win.client_size[0] and 0 <= cy < win.client_size[1]:
                lines.append(f"視窗內座標：{cx}, {cy}")
        lines.append({"point": "左鍵：選取　右鍵／Esc：取消",
                      "text": "拖曳框選要讀的文字　右鍵／Esc：取消"}.get(picker.mode, "拖曳框選範圍　右鍵／Esc：取消"))
        lines.append("方向鍵：微調 1 像素" if picker.mode == "point" else "")

        font = QFont(self.font())
        font.setPointSize(9)
        painter.setFont(font)
        fm = painter.fontMetrics()
        line_h = fm.height() + 2
        text_w = max(fm.horizontalAdvance(t) for t in lines if t)
        panel_w = max(size, text_w) + 16
        panel_h = size + 12 + line_h * len([t for t in lines if t]) + 6

        # 預設放在游標右下方，超出畫面就翻到另一邊
        x, y = local.x() + 20, local.y() + 20
        if x + panel_w > self.width():
            x = local.x() - 20 - panel_w
        if y + panel_h > self.height():
            y = local.y() - 20 - panel_h
        panel = QRect(x, y, panel_w, panel_h)
        painter.fillRect(panel, QColor(30, 30, 30, 225))

        # 放大鏡
        mag = picker.magnifier_image(cursor, self.MAGNIFY_RADIUS)
        mag_rect = QRect(x + 8, y + 8, size, size)
        painter.drawImage(mag_rect, mag)
        # 中心像素的框
        cell = self.MAGNIFY_SCALE
        center = QRect(mag_rect.left() + self.MAGNIFY_RADIUS * cell, mag_rect.top() + self.MAGNIFY_RADIUS * cell,
                       cell, cell)
        painter.setPen(QPen(QColor("red"), 1))
        painter.drawRect(center)
        painter.setPen(QPen(QColor(255, 255, 255, 120), 1))
        painter.drawRect(mag_rect)

        painter.setPen(QColor("white"))
        ty = mag_rect.bottom() + 8
        for text in lines:
            if not text:
                continue
            painter.drawText(QRect(x + 8, ty, panel_w - 16, line_h), Qt.AlignmentFlag.AlignVCenter, text)
            ty += line_h


class ScreenPicker(QObject):
    """控制整個抓取流程。完成時發出 finished(PickResult)，取消時發出 finished(None)。"""

    finished = Signal(object)

    DRAG_THRESHOLD = 4   # 移動超過幾個像素才算拖曳

    def __init__(self, parent: QObject | None = None):
        """建立抓取控制器；要呼叫 start() 才會真的開始。"""
        super().__init__(parent)
        self.mode = "point"
        self.cursor: Point | None = None
        self.hover_window: WindowInfo | None = None
        self._overlays: list[_Overlay] = []
        self._snapshot: np.ndarray | None = None
        self._origin = Point(0, 0)          # 截圖左上角的螢幕座標
        self._press: Point | None = None    # 按下左鍵的位置
        self._own_pid = os.getpid()
        self._last_window_query: Point | None = None

    CONTEXT_SIZE = (900, 120)   # point 模式：辨識點選位置附近多大的範圍（寬, 高）
    CONTEXT_SCALE = 2.0         # point 模式：附近的範圍很小，放大 2 倍辨識比較不會漏字（約 0.3 秒）

    @property
    def active(self) -> bool:
        """是否正在抓取中（覆蓋視窗開著）。"""
        return bool(self._overlays)

    @property
    def drag_mode(self) -> bool:
        """是不是用拖曳框選範圍的模式（截取圖片、框選讀文字）。"""
        return self.mode in ("region", "text")

    def start(self, mode: str) -> None:
        """開始抓取。mode = "point"（抓座標顏色）、"region"（截取圖片）或 "text"（框選讀文字）。"""
        if self.active:
            return
        self.mode = mode
        # 趁使用者還在選取時先在背景載入辨識模型（抓座標也會辨識游標底下的文字）
        text_spot.warm_up()
        self._press = None
        vs = bw.virtual_screen()
        self._origin = Point(vs.left, vs.top)
        # 先截下整個虛擬桌面：覆蓋視窗上畫的是這張圖，抓的座標、顏色也都從這張圖取，所以結果跟使用者看到的一致
        self._snapshot = bw.capture(vs)

        for screen in QGuiApplication.screens():
            geo = screen.geometry()
            dpr = screen.devicePixelRatio()
            # Qt 的螢幕位置是實體像素，大小則是縮放後的邏輯像素
            physical = Region(geo.x(), geo.y(), round(geo.width() * dpr), round(geo.height() * dpr))
            crop = self._crop(physical)
            overlay = _Overlay(self, screen, physical, _to_qimage(crop))
            self._overlays.append(overlay)
            overlay.show()

        self.on_move(bw.position())
        # 讓游標所在螢幕的覆蓋視窗取得鍵盤焦點（Esc、方向鍵）
        for overlay in self._overlays:
            if self.cursor and overlay.physical.contains(*self.cursor):
                overlay.activateWindow()
                overlay.setFocus()

    def _crop(self, r: Region) -> np.ndarray:
        """從截圖中取出指定螢幕範圍；超出截圖的部分補黑色。"""
        assert self._snapshot is not None
        out = np.zeros((r.height, r.width, 3), dtype=np.uint8)
        sh, sw = self._snapshot.shape[:2]
        x0, y0 = r.left - self._origin.x, r.top - self._origin.y
        sx0, sy0 = max(0, x0), max(0, y0)
        sx1, sy1 = min(sw, x0 + r.width), min(sh, y0 + r.height)
        if sx1 > sx0 and sy1 > sy0:
            # 只複製「範圍和截圖重疊」的部分，其他地方維持黑色
            out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = self._snapshot[sy0:sy1, sx0:sx1]
        return out

    # --- 截圖上的資訊 ---
    def color_at(self, p: Point) -> tuple[int, int, int]:
        """截圖中某個螢幕座標的顏色 (r, g, b)；在截圖外面時回傳黑色。"""
        assert self._snapshot is not None
        x, y = p.x - self._origin.x, p.y - self._origin.y
        h, w = self._snapshot.shape[:2]
        if not (0 <= x < w and 0 <= y < h):
            return 0, 0, 0
        b, g, r = (int(v) for v in self._snapshot[y, x])
        return r, g, b

    def color_hex_at(self, p: Point) -> str:
        """同 color_at，回傳 #RRGGBB 字串。"""
        r, g, b = self.color_at(p)
        return f"#{r:02X}{g:02X}{b:02X}"

    def magnifier_image(self, p: Point, radius: int) -> QImage:
        """放大鏡用的小圖：以 p 為中心、邊長 radius*2+1 的範圍。"""
        size = radius * 2 + 1
        return _to_qimage(self._crop(Region(p.x - radius, p.y - radius, size, size)))

    def selection_region(self) -> Region | None:
        """目前框選的範圍（按下的位置到游標的位置）；不是框選模式、還沒按下、或範圍太小時回傳 None。"""
        if not self.drag_mode or self._press is None or self.cursor is None:
            return None
        x0, x1 = sorted((self._press.x, self.cursor.x))
        y0, y1 = sorted((self._press.y, self.cursor.y))
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        return Region(x0, y0, x1 - x0, y1 - y0)

    # --- 事件處理 ---
    def on_move(self, p: Point) -> None:
        """游標移動：記下位置、查詢底下的視窗（位置沒變就不重查），並重畫所有覆蓋視窗。"""
        self.cursor = p
        # 查詢視窗需要列舉所有視窗，位置沒變就不重查
        if p != self._last_window_query:
            self._last_window_query = p
            w = window_at(p.x, p.y, exclude_pid=self._own_pid)
            self.hover_window = WindowInfo.of(w) if w else None
        for overlay in self._overlays:
            overlay.update()

    def on_press(self, p: Point) -> None:
        """按下左鍵：記下框選的起點。"""
        self._press = p
        self.on_move(p)

    def on_release(self, p: Point) -> None:
        """放開左鍵：抓座標模式沒拖曳就是「點選」；框選模式有拖曳就是「框選完成」；其他情況重來。"""
        if self._press is None:
            return
        dragged = max(abs(p.x - self._press.x), abs(p.y - self._press.y)) >= self.DRAG_THRESHOLD
        if self.mode == "point" and not dragged:
            self._finish(self._point_result(p))
        elif self.drag_mode and dragged:
            self.cursor = p
            region = self.selection_region()
            if region is not None:
                self._finish(self._region_result(region))
        else:
            self._press = None
            self.on_move(p)

    def on_key(self, key: int) -> None:
        """方向鍵微調游標 1 像素；Enter 選取目前位置（point 模式）。"""
        if self.cursor is None:
            return
        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                 Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if key in moves:
            dx, dy = moves[key]
            target = self.cursor.offset(dx, dy)
            # 真的移動滑鼠，十字線與放大鏡才會跟著動
            w32.SetCursorPos(target.x, target.y)
            self.on_move(target)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.mode == "point":
            self._finish(self._point_result(self.cursor))

    def _point_result(self, p: Point) -> PickResult:
        """建立抓座標的結果，並附上點選位置附近的截圖（結果對話框用來辨識游標底下的文字）。"""
        # 附近的截圖：以點選位置為中心、裁到所在視窗裡，給結果對話框辨識「游標底下的文字」
        win = self._window_info_at(p)
        context = context_region(p, win, self.CONTEXT_SIZE)
        return PickResult("point", p, self.color_at(p), win,
                          context_image=self._crop(context), context_region=context)

    def _region_result(self, region: Region) -> PickResult:
        """建立框選的結果：截下範圍內的圖片，顏色與視窗取範圍中心點的。"""
        image = self._crop(region)
        center = region.center
        return PickResult(self.mode, Point(region.left, region.top), self.color_at(center),
                          self._window_info_at(center), region=region, image=image)

    def _window_info_at(self, p: Point) -> WindowInfo | None:
        """某個位置底下的視窗資料（略過 Button Wizard 自己的視窗）。"""
        w = window_at(p.x, p.y, exclude_pid=self._own_pid)
        return WindowInfo.of(w) if w else None

    def cancel(self) -> None:
        """取消抓取（Esc 或右鍵）。"""
        self._finish(None)

    def _finish(self, result: PickResult | None) -> None:
        """結束抓取：關閉所有覆蓋視窗、釋放截圖，發出 finished（取消時帶 None）。"""
        for overlay in self._overlays:
            overlay.close()
            overlay.deleteLater()
        self._overlays.clear()
        self._snapshot = None
        self.cursor = None
        self.finished.emit(result)


# ---------------------------------------------------------------------------
# 結果對話框
# ---------------------------------------------------------------------------
class PickResultDialog(QDialog):
    """顯示抓取結果，讓使用者選一段程式碼插入編輯器。"""

    insert_requested = Signal(str)

    _TITLES: ClassVar[dict[str, str]] = {"point": "抓取結果", "region": "截取圖片", "text": "框選讀文字"}

    def __init__(self, result: PickResult, script_folder: Path | None, parent: QWidget | None = None):
        """
        result：抓取的結果；script_folder：目前腳本的資料夾（截取的圖片存到它的 images\\ 裡；沒有腳本時是 None）。

        版面由上而下：位置與顏色資訊、截下的圖片、文字辨識結果、可以插入的程式碼清單、按鈕。
        文字辨識在背景執行緒做，完成時才填入結果，對話框不會卡住。
        """
        super().__init__(parent)
        self.result = result
        self.script_folder = script_folder
        self._saved_name: str | None = None
        # 文字辨識的結果（背景辨識完成後才有）
        self.lines: list[TextLine] = []
        self.text_region: Region | None = None   # point 模式：游標底下那段文字的範圍
        self.text_edit: QLineEdit | None = None  # 「要找的文字」
        self.setWindowTitle(self._TITLES.get(result.mode, "抓取結果"))
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        if result.mode == "point":
            form.addRow("螢幕座標：", self._selectable(f"{result.point.x}, {result.point.y}"))
        else:
            r = result.region
            form.addRow("範圍：", self._selectable(f"左上 ({r.left}, {r.top})　大小 {r.width} × {r.height}"))

        if result.mode != "text":
            swatch = QLabel()
            swatch.setFixedSize(QSize(40, 18))
            swatch.setStyleSheet(f"background:{result.color_hex}; border:1px solid #888")
            color_row = QHBoxLayout()
            color_row.addWidget(swatch)
            color_row.addWidget(self._selectable(f"{result.color_hex}　RGB{result.color}"))
            color_row.addStretch()
            form.addRow("顏色：" if result.mode == "point" else "中心顏色：", color_row)

        win = result.window
        if win is not None:
            form.addRow("視窗標題：", self._selectable(win.title or "（無標題）"))
            form.addRow("視窗類別：", self._selectable(f"{win.class_name}　（{win.process_name or '未知程式'}）"))
            client = result.client_point
            if client is not None and result.mode == "point":
                form.addRow("視窗內座標：", self._selectable(f"{client.x}, {client.y}"))

        if result.mode in ("region", "text"):
            assert result.image is not None
            preview = QLabel()
            pix = QPixmap.fromImage(_to_qimage(result.image))
            if pix.width() > 480 or pix.height() > 240:
                pix = pix.scaled(480, 240, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            preview.setPixmap(pix)
            # 框的大小和圖片一致，不要被版面拉寬（否則會誤以為白色背景是圖片的一部分）
            preview.setFixedSize(pix.size() + QSize(2, 2))
            preview.setStyleSheet("border:1px solid #888")
            form.addRow("預覽：", preview)

        if result.mode == "region":
            self.name_edit = QLineEdit(self._default_name())
            self.name_edit.textChanged.connect(self._refresh_snippets)
            form.addRow("圖片名稱：", self.name_edit)
            hint = QLabel("插入使用圖片的程式碼時，會自動存到腳本資料夾的 images/ 中")
            hint.setStyleSheet("color:#666")
            form.addRow("", hint)

        # --- 文字辨識（point：游標底下的文字；text：整個範圍） ---
        self.ocr_status = QLabel("辨識文字中…")
        self.ocr_status.setStyleSheet("color:#666")
        self.ocr_text: QPlainTextEdit | None = None
        self.copy_text_button: QPushButton | None = None
        ocr_image = result.context_image if result.mode == "point" else result.image
        if result.mode == "text":
            self.ocr_text = QPlainTextEdit()
            self.ocr_text.setReadOnly(True)
            self.ocr_text.setMaximumHeight(110)
            self.ocr_text.setPlaceholderText("辨識中…")
            # 選取某一行就把它當成「要找的文字」
            self.ocr_text.cursorPositionChanged.connect(self._use_current_line)
            form.addRow("辨識結果：", self.ocr_text)
            form.addRow("", self.ocr_status)
        if result.mode in ("point", "text") and ocr_image is not None:
            self.text_edit = QLineEdit()
            self.text_edit.setPlaceholderText("（辨識中…）")
            self.text_edit.setEnabled(False)
            self.text_edit.textChanged.connect(self._refresh_snippets)
            label = "游標底下的文字：" if result.mode == "point" else "要找的文字："
            form.addRow(label, self.text_edit)
            if result.mode == "point":
                form.addRow("", self.ocr_status)
            else:
                self.ocr_status.setText("辨識中…（點一下辨識結果的某一行，就會把它當成要找的文字）")
            origin = (Point(result.context_region.left, result.context_region.top)
                      if result.mode == "point" else Point(result.region.left, result.region.top))
            self._ocr_task = OcrTask(self)
            self._ocr_task.finished.connect(self._on_ocr_finished)
            self._ocr_task.failed.connect(self._on_ocr_failed)
            # 抓座標的附近範圍很小，放大辨識比較不會漏掉密集的小字；框選範圍則和腳本的 read_text 一致
            scale = ScreenPicker.CONTEXT_SCALE if result.mode == "point" else None
            self._ocr_task.start(ocr_image, origin, scale)

        layout.addWidget(QLabel("選擇要插入的程式碼（雙擊直接插入）："))
        self.snippet_list = QListWidget()
        self.snippet_list.itemDoubleClicked.connect(lambda _item: self._insert())
        layout.addWidget(self.snippet_list)

        buttons = QDialogButtonBox()
        self.insert_button = QPushButton("插入到編輯器")
        self.insert_button.setDefault(True)
        self.insert_button.clicked.connect(self._insert)
        copy_button = QPushButton("複製")
        copy_button.clicked.connect(self._copy)
        buttons.addButton(self.insert_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        if result.mode == "text":
            self.copy_text_button = QPushButton("複製辨識出的文字")
            self.copy_text_button.setEnabled(False)
            self.copy_text_button.clicked.connect(
                lambda: QApplication.clipboard().setText(self.ocr_text.toPlainText()))
            buttons.addButton(self.copy_text_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh_snippets()

    # --- 文字辨識結果 ---
    def _on_ocr_finished(self, lines: list[TextLine]) -> None:
        """背景辨識完成：抓座標模式找出游標底下的那段文字；框選模式列出每一行。再重新產生程式碼清單。"""
        self.lines = lines
        if self.result.mode == "point":
            hit = text_spot.text_at(lines, self.result.point)
            if hit is None:
                self.ocr_status.setText("點選位置底下沒有辨識到文字")
                self.text_edit.setPlaceholderText("（沒有文字）")
            else:
                text, self.text_region = hit
                self.ocr_status.setText("可以修改要找的文字，例如只留下按鈕上的字")
                self.text_edit.setPlaceholderText("")
                self.text_edit.setText(text)
            self.text_edit.setEnabled(True)
        else:
            self.ocr_text.setPlainText("\n".join(line.text for line in lines))
            self.ocr_text.setPlaceholderText("（這個範圍沒有辨識到文字）")
            if lines:
                self.ocr_status.setText(f"辨識到 {len(lines)} 行。點一下某一行，就會把它當成要找的文字")
                self.copy_text_button.setEnabled(True)
            else:
                self.ocr_status.setText("沒有辨識到文字：範圍太小、字太小或太模糊時，試著框大一點")
            self.text_edit.setPlaceholderText("（輸入或從辨識結果選一行）")
            self.text_edit.setEnabled(True)
            if lines:
                self.text_edit.setText(lines[0].text)
        self._refresh_snippets()

    def _on_ocr_failed(self, message: str) -> None:
        """背景辨識失敗：顯示原因，仍然讓使用者自己輸入要找的文字。"""
        self.ocr_status.setText(f"無法辨識文字：{message}")
        self.ocr_status.setStyleSheet("color:#B00020")
        if self.text_edit is not None:
            self.text_edit.setPlaceholderText("")
            self.text_edit.setEnabled(True)

    def _use_current_line(self) -> None:
        """在辨識結果中點一下某一行：把那一行當成要找的文字。"""
        if self.ocr_text is None or self.text_edit is None or not self.lines:
            return
        line = self.ocr_text.textCursor().block().text().strip()
        if line:
            self.text_edit.setText(line)

    @staticmethod
    def _selectable(text: str) -> QLabel:
        """建立可以用滑鼠選取、複製文字的標籤（例如座標、顏色）。"""
        label = QLabel(text)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _images_dir(self) -> Path | None:
        """截取的圖片要存到哪裡：腳本資料夾的 images\\。"""
        return self.script_folder / "images" if self.script_folder else None

    def _default_name(self) -> str:
        """預設圖片名稱：圖片1、圖片2…（不和現有檔案重複）。"""
        folder = self._images_dir()
        n = 1
        while folder and (folder / f"圖片{n}.png").exists():
            n += 1
        return f"圖片{n}"

    def _image_name(self) -> str:
        """使用者輸入的圖片名稱（只有截取圖片模式有）。"""
        return self.name_edit.text().strip() if self.result.mode == "region" else ""

    def _refresh_snippets(self) -> None:
        """依目前的選擇（圖片名稱、要找的文字）重新產生程式碼清單，並盡量保留原本選取的那一項。"""
        row = max(0, self.snippet_list.currentRow())
        self.snippet_list.clear()
        name = self._image_name() or "圖片"
        text = self.text_edit.text().strip() if self.text_edit is not None else ""
        # 使用者改過文字後，原本那段文字的範圍就不一定對了，不再產生「只在附近找」
        region = self.text_region if self.result.mode == "point" and self._is_detected_text(text) else None
        for snippet in build_snippets(self.result, name, text or None, region,
                                      text_spot.has_numbers(self.lines)):
            item = QListWidgetItem(f"{snippet.label}\n    {snippet.code.splitlines()[0]}"
                                   + ("  …" if "\n" in snippet.code else ""))
            item.setData(Qt.ItemDataRole.UserRole, snippet)
            item.setToolTip(snippet.code)
            self.snippet_list.addItem(item)
        self.snippet_list.setCurrentRow(min(row, self.snippet_list.count() - 1))

    def _is_detected_text(self, text: str) -> bool:
        """text 是不是辨識出的那段文字的一部分（只刪掉頭尾幾個字時，範圍仍然可用）。"""
        hit = text_spot.text_at(self.lines, self.result.point) if self.lines else None
        return bool(text) and hit is not None and text in hit[0]

    def _selected(self) -> Snippet | None:
        """清單中目前選取的程式碼片段。"""
        item = self.snippet_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _save_image(self) -> bool:
        """把截下的圖片存到 images/<名稱>.png。成功回傳 True。"""
        name = self._image_name()
        if self._saved_name == name:
            return True
        error = validate_name(name)
        if error:
            QMessageBox.warning(self, "名稱不正確", error)
            return False
        folder = self._images_dir()
        if folder is None:
            QMessageBox.warning(self, "無法存檔", "沒有選擇腳本，無法存圖片。")
            return False
        path = folder / f"{name}.png"
        if path.exists():
            answer = QMessageBox.question(self, "檔案已存在", f"images/{name}.png 已經存在，要覆蓋嗎？")
            if answer != QMessageBox.StandardButton.Yes:
                return False
        assert self.result.image is not None
        try:
            bw.save_image(self.result.image, path)
        except (OSError, ValueError) as e:
            # 例如資料夾是唯讀的、磁碟已滿：告訴使用者，不要讓錯誤默默消失
            QMessageBox.warning(self, "無法存檔", f"無法儲存圖片：\n{e}")
            return False
        self._saved_name = name
        return True

    def _insert(self) -> None:
        """「插入」：需要圖片的程式碼先把圖片存檔，再請主視窗插入編輯器並關閉對話框。"""
        snippet = self._selected()
        if snippet is None:
            return
        if snippet.needs_image and not self._save_image():
            return
        self.insert_requested.emit(snippet.code)
        self.accept()

    def _copy(self) -> None:
        """「複製」：跟插入一樣先存圖片，再把程式碼放到剪貼簿（對話框不關）。"""
        snippet = self._selected()
        if snippet is None:
            return
        if snippet.needs_image and not self._save_image():
            return
        QApplication.clipboard().setText(snippet.code)
