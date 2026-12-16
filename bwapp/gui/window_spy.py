"""
視窗偵測工具（工具 → 視窗偵測工具）：把滑鼠移到任何視窗或按鈕上，即時顯示它的資訊，並產生找視窗、找控制項、
背景點擊的程式碼。寫背景腳本（w.click、w.find_child）時最需要知道的就是這些。

跟「抓座標／顏色」的不同：
- 抓座標是點一下就結束，看的是「某一點」；偵測工具一直開著，看的是「視窗與控制項」：
  標題、類別、程式、hwnd、範圍、內容區、游標的視窗內座標、控制項的類別與文字、層級結構。
- 偵測工具不截圖、不蓋全螢幕，可以邊開著邊操作其他程式（例如打開下拉選單再看裡面的控制項）。

操作：
- 滑鼠移到要查的地方，資訊即時更新；按 F8 鎖定（再按一次解除），鎖定後就可以把滑鼠移到偵測工具上複製程式碼。
- 滑鼠移到 Button Wizard 自己的視窗上時不更新（保留上一個結果），所以不鎖定也能移過來按按鈕。
- 右邊的「控制項」樹狀圖列出整個視窗的所有控制項，點一下就會鎖定並顯示那個控制項。
- 「標出範圍」會在目前的視窗或控制項外面畫一個紅框（紅框不會擋住滑鼠）。

前半部是不需要 Qt 的邏輯（找視窗、整理資訊、產生程式碼），可以單獨測試；後半部是介面。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass, field

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QGuiApplication, QHideEvent, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

import bw
from bw import _win32 as w32
from bw.geometry import Point, Region
from bw.window import _enum_windows

from ..runner import HotkeyError, HotkeyManager
from .picker import Snippet, WindowInfo, _find_window_code, _quote, window_at

LOCK_HOTKEY = "F8"
POLL_MS = 120                 # 多久看一次游標位置
MAX_TREE_NODES = 1000         # 控制項樹最多列幾個（有些程式有上萬個控制項）
MAX_TEXT = 200                # 顯示的控制項文字最多幾個字
_EDIT_HINTS = ("edit", "scintilla", "textbox")   # 類別名稱含這些字的是文字框：它的「文字」是內容，會一直變


# ===========================================================================
# 邏輯：找出游標底下的視窗與控制項
# ===========================================================================
@dataclass
class ControlInfo:
    """一個控制項（子視窗）。"""

    hwnd: int
    class_name: str
    text: str                       # 控制項文字（按鈕上的字、文字框的內容）
    rect: Region | None             # 螢幕範圍
    visible: bool = True
    enabled: bool = True
    index: int = 0                  # 在頂層視窗裡「同類別（有文字時還要同文字）」的第幾個，從 0 開始
    by_text: bool = False           # 找它時要不要用文字（按鈕、標籤用文字找最可靠；文字框的文字會變，不能用）

    @property
    def is_edit(self) -> bool:
        return is_edit_class(self.class_name)


@dataclass
class SpyInfo:
    """游標位置（或樹狀圖選到的控制項）的資訊。"""

    point: Point                    # 螢幕座標
    color: str                      # 游標位置的顏色 #RRGGBB
    window: WindowInfo              # 頂層視窗
    pid: int = 0
    visible: bool = True
    enabled: bool = True
    minimized: bool = False
    maximized: bool = False
    control: ControlInfo | None = None                          # 最深層的控制項；游標直接在頂層視窗上時是 None
    chain: list[ControlInfo] = field(default_factory=list)      # 頂層視窗之下到 control 的每一層（不含頂層）

    @property
    def client_point(self) -> Point | None:
        """游標在頂層視窗內容區裡的座標；在標題列、邊框上（或樹狀圖選的控制項）時是 None。"""
        ox, oy = self.window.client_origin
        x, y = self.point.x - ox, self.point.y - oy
        w, h = self.window.client_size
        return Point(x, y) if 0 <= x < w and 0 <= y < h else None


def is_edit_class(class_name: str) -> bool:
    low = class_name.lower()
    return any(hint in low for hint in _EDIT_HINTS)


def control_text(w: bw.Window) -> str:
    """控制項的文字。其他程式的文字框要用 WM_GETTEXT 才讀得到（title 讀不到）；目標沒回應時回傳空字串。"""
    try:
        text = w.text
    except bw.WindowError:
        text = ""
    return text or w.title


def control_info(w: bw.Window, root: bw.Window | None = None) -> ControlInfo:
    """整理一個控制項的資訊；root 有給時算出它在 root 裡同類別的第幾個（產生程式碼用）。"""
    cls = w.class_name
    text = control_text(w)
    try:
        rect = w.rect
    except bw.WindowError:
        rect = None
    info = ControlInfo(w.hwnd, cls, text, rect, w.is_visible, w.is_enabled)
    if root is not None:
        # 按鈕、標籤之類有固定文字的，用「類別＋文字」找最可靠；文字框或沒有文字的，只能用「第幾個」
        title = w.title
        info.by_text = bool(title) and not is_edit_class(cls) and len(title) <= 60
        same = root.children(class_name=cls, title=title if info.by_text else None, exact=True)
        info.index = next((i for i, c in enumerate(same) if c.hwnd == w.hwnd), 0)
    return info


def control_at(root: bw.Window, p: Point) -> bw.Window:
    """
    頂層視窗 root 裡，螢幕座標 p 底下最深層的控制項（看不見的、透明的略過）；沒有控制項時回傳 root。
    ChildWindowFromPointEx 只看直接的子視窗，所以一層一層往下找。
    """
    hwnd = root.hwnd
    flags = w32.CWP_SKIPINVISIBLE | w32.CWP_SKIPTRANSPARENT
    for _ in range(32):            # 防止異常的視窗結構造成無窮迴圈
        pt = wintypes.POINT(p.x, p.y)
        w32.ScreenToClient(hwnd, ctypes.byref(pt))
        child = w32.ChildWindowFromPointEx(hwnd, pt, flags)
        if not child or child == hwnd:
            break
        hwnd = child
    return bw.Window(hwnd) if hwnd != root.hwnd else root


def describe(root: bw.Window, control: bw.Window | None, p: Point, color: str = "") -> SpyInfo | None:
    """整理頂層視窗 root 與控制項 control（可以是 None）的資訊；視窗已經關掉時回傳 None。"""
    win = WindowInfo.of(root)
    if win is None:
        return None
    info = SpyInfo(p, color, win, root.pid, root.is_visible, root.is_enabled, root.is_minimized, root.is_maximized)
    if control is not None and control.hwnd != root.hwnd:
        chain = []
        w: bw.Window | None = control
        for _ in range(32):
            if w is None or w.hwnd == root.hwnd:
                break
            chain.append(w)
            w = w.parent
        info.chain = [control_info(c) for c in reversed(chain)]
        info.control = control_info(control, root)
        info.chain[-1] = info.control
    return info


def inspect_point(p: Point, own_pid: int | None = None) -> SpyInfo | bool | None:
    """
    游標位置 p 底下的視窗與控制項。
    回傳 None：底下沒有視窗；回傳 False：底下是 own_pid（Button Wizard 自己）的視窗，呼叫的人應該保留上一個結果。
    """
    top = window_at(p.x, p.y)
    if top is None:
        return None
    if own_pid is not None and top.pid == own_pid:
        return False
    try:
        color = bw.pixel_hex(p)
    except Exception:  # noqa: BLE001 - 讀不到顏色（例如螢幕鎖定中）不影響其他資訊
        color = ""
    return describe(top, control_at(top, p), p, color)


@dataclass
class TreeNode:
    """控制項樹狀圖的一個節點：控制項的代碼、類別、文字、是否可見，以及它底下的子控制項。"""
    hwnd: int
    class_name: str
    text: str
    visible: bool
    children: list[TreeNode] = field(default_factory=list)


def control_tree(root: bw.Window, limit: int = MAX_TREE_NODES) -> tuple[list[TreeNode], int]:
    """頂層視窗的所有控制項，依父子關係排成樹。回傳 (最上層的節點, 控制項總數)；超過 limit 個只列前 limit 個。"""
    hwnds = _enum_windows(root.hwnd)
    nodes: dict[int, TreeNode] = {}
    top: list[TreeNode] = []
    for hwnd in hwnds[:limit]:
        w = bw.Window(hwnd)
        text = w.title    # 樹狀圖用 title 就好（快）；選到的控制項才用 WM_GETTEXT 讀完整內容
        nodes[hwnd] = TreeNode(hwnd, w.class_name, text, w.is_visible)
    for hwnd, node in nodes.items():
        parent = w32.GetAncestor(hwnd, w32.GA_PARENT)
        if parent in nodes:
            nodes[parent].children.append(node)
        else:
            top.append(node)
    return top, len(hwnds)


# ===========================================================================
# 邏輯：產生程式碼
# ===========================================================================
def _not_found(var: str, what: str) -> str:
    return f'if {var} is None:\n    log({_quote(f"找不到{what}")}, level="error")\n    stop()'


def find_control_code(control: ControlInfo) -> str:
    """在 w 裡找到這個控制項的程式碼（變數 c）。"""
    cls = _quote(control.class_name)
    if control.by_text:
        args = f"class_name={cls}, title={_quote(control.text)}, exact=True"
        if control.index == 0:
            return f"c = w.find_child({args})"
        return f"c = w.children({args})[{control.index}]"
    if control.index == 0:
        return f"c = w.find_child(class_name={cls})"
    return f"c = w.children(class_name={cls})[{control.index}]   # 第 {control.index + 1} 個 {control.class_name}"


def spy_snippets(info: SpyInfo) -> list[Snippet]:
    """依偵測結果產生可以插入的程式碼。"""
    win = info.window
    snippets: list[Snippet] = []
    if win.is_desktop:
        return [Snippet("座標", f"{info.point.x}, {info.point.y}")]
    find = _find_window_code(win)
    snippets.append(Snippet("找到這個視窗（標題＋類別）", f"{find}\n{_not_found('w', '視窗')}"))
    if win.process_name:
        snippets.append(Snippet("用程式名稱找視窗（標題會變的程式用這個）",
                                f"w = Window.find(process={_quote(win.process_name)}, "
                                f"class_name={_quote(win.class_name)})\n{_not_found('w', '視窗')}"))
    if win.title:
        snippets.append(Snippet("等視窗出現（最多等 10 秒）",
                                f"w = Window.wait(title={_quote(win.title)}, timeout=10)\n{_not_found('w', '視窗')}"))
    client = info.client_point
    if client is not None:
        snippets.append(Snippet("背景點擊游標位置（視窗內座標）", f"w.click({client.x}, {client.y})"))
        snippets.append(Snippet("視窗內座標", f"{client.x}, {client.y}"))
    c = info.control
    if c is not None:
        snippets.append(Snippet(f"找到這個控制項（{c.class_name}）",
                                f"{find_control_code(c)}\n{_not_found('c', '控制項')}"))
        if c.rect is not None and c.rect.width > 0 and c.rect.height > 0:
            snippets.append(Snippet("背景點擊這個控制項的中間",
                                    f"c.click({c.rect.width // 2}, {c.rect.height // 2})"))
        snippets.append(Snippet("讀出控制項的文字", "log(c.text)"))
        if c.is_edit:
            snippets.append(Snippet("設定文字框的內容（取代全部）", 'c.set_text("要輸入的文字")'))
            snippets.append(Snippet("在文字框背景打字", 'c.type_text("要輸入的文字")'))
    snippets.append(Snippet("帶到最前面", "w.activate()"))
    return snippets


def _region_text(r: Region | None) -> str:
    return "（讀不到）" if r is None else f"({r.left}, {r.top})，{r.width} × {r.height}"


def _short(text: str) -> str:
    text = text.replace("\r", "").replace("\n", "↵")
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"


def describe_text(info: SpyInfo) -> str:
    """給使用者看的資訊（每行一項）。"""
    win = info.window
    lines = [f"螢幕座標：({info.point.x}, {info.point.y})" + (f"　顏色：{info.color}" if info.color else "")]
    lines.append("")
    lines.append("【視窗】" + ("（桌面或工作列）" if win.is_desktop else ""))
    lines.append(f"標題：{win.title or '（沒有標題）'}")
    lines.append(f"類別：{win.class_name}")
    lines.append(f"程式：{win.process_name or '（讀不到）'}　PID：{info.pid}")
    lines.append(f"hwnd：{win.hwnd}（每次開啟都不一樣，腳本裡不要寫死）")
    lines.append(f"整個視窗：{_region_text(win.rect)}")
    lines.append(f"內容區：左上角 ({win.client_origin.x}, {win.client_origin.y})，"
                 f"{win.client_size[0]} × {win.client_size[1]}")
    client = info.client_point
    if client is not None:
        lines.append(f"游標的視窗內座標：({client.x}, {client.y})　← w.click() 用這個")
    else:
        lines.append("游標的視窗內座標：（不在內容區，例如在標題列或邊框上）")
    state = ["看得見" if info.visible else "隱藏", "可以操作" if info.enabled else "停用中"]
    if info.minimized:
        state.append("最小化")
    if info.maximized:
        state.append("最大化")
    lines.append(f"狀態：{'、'.join(state)}")
    c = info.control
    lines.append("")
    if c is None:
        lines.append("【游標底下的控制項】沒有（直接在視窗上）")
        lines.append("很多新式程式（瀏覽器、Electron、WPF、遊戲）自己畫整個畫面，沒有 Windows 控制項："
                     "請改用找字、找圖或視窗內座標。")
    else:
        lines.append("【游標底下的控制項】")
        lines.append(f"類別：{c.class_name}" + (f"（視窗裡第 {c.index + 1} 個）" if c.index else ""))
        lines.append(f"文字：{_short(c.text) if c.text else '（沒有文字）'}")
        lines.append(f"hwnd：{c.hwnd}")
        lines.append(f"範圍：{_region_text(c.rect)}")
        if c.rect is not None:
            lines.append(f"游標在控制項裡的座標：({info.point.x - c.rect.left}, {info.point.y - c.rect.top})")
        lines.append(f"狀態：{'看得見' if c.visible else '隱藏'}、{'可以操作' if c.enabled else '停用中'}")
        if len(info.chain) > 1:
            lines.append("層級：" + " › ".join(x.class_name for x in info.chain))
    return "\n".join(lines)


# ===========================================================================
# 介面
# ===========================================================================
def qt_rect(r: Region) -> QRect:
    """實體像素的螢幕範圍 → Qt 的座標（依範圍中心所在螢幕的縮放比例換算，同 picker 的做法）。"""
    cx, cy = r.left + r.width // 2, r.top + r.height // 2
    for screen in QGuiApplication.screens():
        geo = screen.geometry()
        dpr = screen.devicePixelRatio()
        # Qt 的螢幕位置是實體像素，大小則是縮放後的邏輯像素
        physical = Region(geo.x(), geo.y(), round(geo.width() * dpr), round(geo.height() * dpr))
        if physical.contains(cx, cy):
            return QRect(geo.x() + round((r.left - geo.x()) / dpr), geo.y() + round((r.top - geo.y()) / dpr),
                         max(1, round(r.width / dpr)), max(1, round(r.height / dpr)))
    return QRect(r.left, r.top, r.width, r.height)


class HighlightFrame(QWidget):
    """標出範圍用的紅框：置頂、不搶焦點、滑鼠會穿過去（不影響偵測與操作）。"""

    BORDER = 3

    def __init__(self) -> None:
        """建立紅框視窗（透明背景、不搶焦點）；呼叫 show_region 才會顯示。"""
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.region: Region | None = None

    def show_region(self, r: Region | None) -> None:
        """把紅框移到範圍 r 的外圍並顯示；r 為 None 或沒有大小時隱藏。範圍沒變就不重畫，避免閃爍。"""
        if r is None or r.width <= 0 or r.height <= 0:
            self.hide()
            self.region = None
            return
        if r == self.region and self.isVisible():
            return
        self.region = r
        b = self.BORDER
        self.setGeometry(qt_rect(r).adjusted(-b, -b, b, b))
        self.show()
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        """畫出紅色的框（框線畫在範圍外面，不會蓋住控制項本身）。"""
        painter = QPainter(self)
        pen = QPen(QColor(230, 0, 0), self.BORDER)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        half = self.BORDER // 2
        painter.drawRect(self.rect().adjusted(half, half, -half - 1, -half - 1))


class WindowSpyDialog(QDialog):
    """視窗偵測工具（不擋住主視窗，可以一直開著）。"""

    insert_requested = Signal(str)
    _hotkey_pressed = Signal()        # 熱鍵執行緒 → 主執行緒

    def __init__(self, parent: QWidget | None = None):
        """
        建立偵測工具視窗。版面：上方是提示與選項（鎖定、標出範圍、保持在最上層）；
        左邊是游標底下的視窗／控制項資訊與可以插入的程式碼；右邊是這個視窗裡所有控制項的樹狀圖。

        顯示時每 POLL_MS 毫秒檢查一次游標位置；全域熱鍵（F8）在背景執行緒觸發，用訊號轉回主執行緒。
        """
        super().__init__(parent)
        self.setWindowTitle("視窗偵測工具")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.resize(900, 600)
        self.info: SpyInfo | None = None
        self._last_point: Point | None = None
        self._tree_root = 0             # 目前樹狀圖是哪個頂層視窗
        self._own_pid = os.getpid()
        self._hotkeys: HotkeyManager | None = None
        self.frame = HighlightFrame()

        layout = QVBoxLayout(self)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        self.lock_box = QCheckBox(f"鎖定（{LOCK_HOTKEY}）")
        self.lock_box.setToolTip(f"鎖定後不再跟著滑鼠更新；在任何程式裡按 {LOCK_HOTKEY} 都可以切換")
        self.lock_box.toggled.connect(self._update_hint)
        row.addWidget(self.lock_box)
        self.frame_box = QCheckBox("標出範圍")
        self.frame_box.setChecked(True)
        self.frame_box.setToolTip("在目前的視窗或控制項外面畫紅框")
        self.frame_box.toggled.connect(lambda _on: self._update_frame())
        row.addWidget(self.frame_box)
        self.top_box = QCheckBox("保持在最上層")
        self.top_box.setChecked(True)
        self.top_box.toggled.connect(self._set_on_top)
        row.addWidget(self.top_box)
        row.addStretch(1)
        layout.addLayout(row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        left_layout.addWidget(self.details, 3)
        left_layout.addWidget(QLabel("程式碼（點兩下插入到編輯器）："))
        self.snippet_list = QListWidget()
        self.snippet_list.itemDoubleClicked.connect(lambda _item: self._insert())
        self.snippet_list.currentItemChanged.connect(lambda *_: self._show_snippet())
        left_layout.addWidget(self.snippet_list, 2)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(90)
        left_layout.addWidget(self.preview)
        buttons = QHBoxLayout()
        self.copy_button = QPushButton("複製")
        self.copy_button.clicked.connect(self._copy)
        self.insert_button = QPushButton("插入到編輯器")
        self.insert_button.clicked.connect(self._insert)
        buttons.addStretch(1)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.insert_button)
        left_layout.addLayout(buttons)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.tree_label = QLabel("視窗裡的控制項（點一下查看）：")
        right_layout.addWidget(self.tree_label)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["類別", "文字"])
        self.tree.itemClicked.connect(self._on_tree_clicked)
        right_layout.addWidget(self.tree)
        splitter.addWidget(right)
        splitter.setSizes([520, 380])
        layout.addWidget(splitter, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll)
        self._hotkey_pressed.connect(self.toggle_lock)
        self._hotkey_error = ""
        self._update_hint()
        self._show(None)

    # --- 開關 ---------------------------------------------------------------
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        """顯示時開始偵測並註冊鎖定熱鍵。"""
        super().showEvent(event)
        self.timer.start()
        self._start_hotkey()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        """隱藏時停止偵測（不浪費資源、不佔用熱鍵）。"""
        super().hideEvent(event)
        self._stop()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """關閉時停止偵測、取消熱鍵、收起紅框。"""
        self._stop()
        super().closeEvent(event)

    def _stop(self) -> None:
        """停止偵測計時器、隱藏紅框、取消鎖定熱鍵。"""
        self.timer.stop()
        self.frame.hide()
        if self._hotkeys is not None:
            self._hotkeys.stop()
            self._hotkeys = None

    def _start_hotkey(self) -> None:
        """註冊全域的鎖定熱鍵（F8），在任何程式裡都能按；被佔用時改用提示請使用者勾選「鎖定」。"""
        if self._hotkeys is not None:
            return
        manager = HotkeyManager()
        manager.register(LOCK_HOTKEY, self._hotkey_pressed.emit)
        try:
            manager.start()
        except HotkeyError:
            # 例如使用者把執行熱鍵設成 F8，或其他程式佔用了 F8：改用核取方塊
            self._hotkey_error = f"{LOCK_HOTKEY} 被其他程式佔用了，請把滑鼠移到這裡勾「鎖定」。"
        else:
            self._hotkeys = manager
            self._hotkey_error = ""
        self._update_hint()

    def _set_on_top(self, on: bool) -> None:
        """切換「保持在最上層」。"""
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()        # 改了視窗旗標要重新顯示才會生效

    def _update_hint(self, *_args) -> None:
        """更新上方的操作提示（鎖定中／偵測中，以及熱鍵不能用的原因）。"""
        if self.lock_box.isChecked():
            text = f"已鎖定：資訊不會再跟著滑鼠更新。按 {LOCK_HOTKEY} 或取消勾選「鎖定」繼續偵測。"
        else:
            text = (f"把滑鼠移到要查的視窗或按鈕上，資訊會即時更新；按 {LOCK_HOTKEY} 鎖定，"
                    "再把滑鼠移過來複製程式碼。滑鼠在 Button Wizard 上時不會更新。")
        self.hint.setText(text + (f"\n{self._hotkey_error}" if self._hotkey_error else ""))

    def toggle_lock(self) -> None:
        """切換鎖定（F8 或勾選框）。"""
        self.lock_box.setChecked(not self.lock_box.isChecked())
        if not self.lock_box.isChecked():
            self._last_point = None      # 解除鎖定時立刻更新

    # --- 偵測 ---------------------------------------------------------------
    def poll(self) -> None:
        """計時器呼叫：游標移動了就重新查詢底下的視窗與控制項。鎖定中、游標沒動、或在自己的視窗上時不更新。"""
        if self.lock_box.isChecked():
            return
        p = bw.position()
        if p == self._last_point:
            return
        self._last_point = p
        result = inspect_point(p, self._own_pid)
        if result is False:
            return              # 滑鼠在 Button Wizard 自己的視窗上：保留上一個結果
        self._show(result or None)

    def _show(self, info: SpyInfo | None) -> None:
        """
        顯示一筆偵測結果：資訊文字、程式碼清單（盡量保留原本選的那一項）、樹狀圖與紅框。
        換了頂層視窗才重建樹狀圖（列舉控制項比較慢）。
        """
        self.info = info
        if info is None:
            self.details.setPlainText("（游標底下沒有視窗）")
            self.snippet_list.clear()
            self.preview.clear()
            self._update_frame()
            return
        self.details.setPlainText(describe_text(info))
        current = self.snippet_list.currentRow()
        self.snippet_list.clear()
        for snippet in spy_snippets(info):
            item = QListWidgetItem(snippet.label)
            item.setData(Qt.ItemDataRole.UserRole, snippet)
            self.snippet_list.addItem(item)
        if self.snippet_list.count():
            self.snippet_list.setCurrentRow(min(max(current, 0), self.snippet_list.count() - 1))
        if info.window.hwnd != self._tree_root:
            self._fill_tree(info.window.hwnd)
        self._select_in_tree(info.control.hwnd if info.control else 0)
        self._update_frame()

    def _update_frame(self) -> None:
        """把紅框移到目前的控制項（沒有控制項就框整個視窗）；沒勾「標出範圍」或是桌面時隱藏。"""
        info = self.info
        if not self.frame_box.isChecked() or info is None or info.window.is_desktop:
            self.frame.show_region(None)
            return
        r = info.control.rect if info.control is not None else info.window.rect
        self.frame.show_region(r)

    def _fill_tree(self, hwnd: int) -> None:
        """列出頂層視窗 hwnd 裡的所有控制項（最多 MAX_TREE_NODES 個），隱藏的控制項用灰色顯示。"""
        self._tree_root = hwnd
        self.tree.clear()
        self._tree_items: dict[int, QTreeWidgetItem] = {}
        nodes, total = control_tree(bw.Window(hwnd))

        def add(parent, node: TreeNode) -> None:
            """把一個節點和它的子節點（遞迴）加到樹狀圖，並記下 hwnd → 項目的對照。"""
            item = QTreeWidgetItem([node.class_name, _short(node.text)])
            item.setData(0, Qt.ItemDataRole.UserRole, node.hwnd)
            if not node.visible:
                item.setForeground(0, QColor("gray"))
                item.setForeground(1, QColor("gray"))
                item.setToolTip(0, "隱藏中的控制項")
            self._tree_items[node.hwnd] = item
            parent.addChild(item) if isinstance(parent, QTreeWidgetItem) else parent.addTopLevelItem(item)
            for child in node.children:
                add(item, child)

        for node in nodes:
            add(self.tree, node)
        if total == 0:
            self.tree_label.setText("這個視窗沒有 Windows 控制項（自己畫介面的程式）：請用找字、找圖或視窗內座標。")
        elif total > MAX_TREE_NODES:
            self.tree_label.setText(f"視窗裡的控制項（共 {total} 個，只列前 {MAX_TREE_NODES} 個；點一下查看）：")
        else:
            self.tree_label.setText(f"視窗裡的控制項（共 {total} 個；點一下查看）：")
        self.tree.resizeColumnToContents(0)

    def _select_in_tree(self, hwnd: int) -> None:
        """在樹狀圖選取 hwnd 這個控制項並捲到看得見的地方（不觸發點擊）。"""
        item = getattr(self, "_tree_items", {}).get(hwnd)
        self.tree.blockSignals(True)
        if item is None:
            self.tree.clearSelection()
        else:
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        self.tree.blockSignals(False)

    def _on_tree_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """在樹狀圖點了一個控制項：鎖定並顯示它（游標位置用控制項的中心）。"""
        hwnd = item.data(0, Qt.ItemDataRole.UserRole)
        root = bw.Window(self._tree_root)
        control = bw.Window(hwnd)
        if not control.exists or not root.exists:
            return
        self.lock_box.setChecked(True)
        try:
            r = control.rect
            p = Point(r.left + r.width // 2, r.top + r.height // 2)
        except bw.WindowError:
            p = self.info.point if self.info else Point(0, 0)
        info = describe(root, control, p, self.info.color if self.info else "")
        if info is not None:
            info.color = ""          # 中心點的顏色沒有意義（可能被其他視窗擋住）
            self._show(info)

    # --- 程式碼 -------------------------------------------------------------
    def _selected(self) -> Snippet | None:
        """程式碼清單中選取的那一段。"""
        item = self.snippet_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _show_snippet(self) -> None:
        """在下方預覽選取的程式碼，沒有選取時停用「複製」「插入」。"""
        snippet = self._selected()
        self.preview.setPlainText(snippet.code if snippet else "")
        enabled = snippet is not None
        self.copy_button.setEnabled(enabled)
        self.insert_button.setEnabled(enabled)

    def _copy(self) -> None:
        """把選取的程式碼放到剪貼簿。"""
        snippet = self._selected()
        if snippet is not None:
            QApplication.clipboard().setText(snippet.code)

    def _insert(self) -> None:
        """請主視窗把選取的程式碼插入編輯器。"""
        snippet = self._selected()
        if snippet is not None:
            self.insert_requested.emit(snippet.code)
