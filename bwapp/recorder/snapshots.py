"""
錄製時的「點擊快照」：每次按下滑鼠鍵時，截下點擊位置附近的畫面。

錄製結束後，用這些快照判斷每一次點擊是不是點在文字上（例如按鈕上的「確定」），
如果是，產生程式碼時就可以改用 click_text("確定")：視窗移動、介面改版時仍然點得到。

為什麼要在按下的當下截圖：按下之後，程式通常馬上就會有反應（選單打開、對話框關閉），
等錄製結束才截圖，畫面早就不一樣了。

為什麼不在勾子回呼裡直接截圖：低階勾子的回呼必須很快返回，否則整台電腦的滑鼠都會卡頓。
所以回呼裡只把「要截圖」的要求放進佇列，由另一個執行緒負責截圖。
截圖本身約 10 毫秒，通常比目標程式處理這次點擊還快，截到的是點擊前的畫面。
"""

from __future__ import annotations

import queue
import threading
from ctypes import wintypes
from dataclasses import dataclass

import numpy as np

import bw
from bw import _win32 as w32
from bw.geometry import Point, Region

from .. import text_spot
from .events import MouseButtonEvent

# 截取點擊位置附近多大的範圍（寬, 高），和抓座標工具相同
SNAPSHOT_SIZE = (900, 120)
# 最多保留幾張快照（每張約 0.3 MB），避免錄很久時記憶體一直增加
MAX_SNAPSHOTS = 500

SnapshotKey = tuple[float, int, int]   # (按下的時間, x, y)：對應到 MouseButtonEvent


def snapshot_key(ev: MouseButtonEvent) -> SnapshotKey:
    return (ev.t, ev.x, ev.y)


@dataclass(frozen=True)
class ClickSnapshot:
    """一次點擊當下截下的附近畫面：點了哪裡、截圖，以及截圖的螢幕範圍。"""
    point: Point
    image: np.ndarray     # BGR
    region: Region        # 截圖的螢幕範圍（已裁到點擊所在的視窗）


def _window_bounds_at(x: int, y: int) -> Region | None:
    """
    (x, y) 所在頂層視窗的範圍：在內容區裡就是內容區，否則是整個視窗；桌面或找不到時為 None。

    用 WindowFromPoint：錄製中的提示視窗是「滑鼠穿透」的，WindowFromPoint 會略過它，
    回傳的正是這次點擊真正點到的視窗。
    """
    hwnd = w32.WindowFromPoint(wintypes.POINT(x, y))
    if not hwnd:
        return None
    root = w32.GetAncestor(hwnd, w32.GA_ROOT) or hwnd
    w = bw.Window(root)
    try:
        if w.class_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return None
        origin = w.client_to_screen(0, 0)
        client = Region(origin.x, origin.y, *w.client_size)
        return client if client.contains(x, y) else w.rect
    except bw.WindowError:
        return None


class Snapshotter:
    """在背景執行緒截取點擊快照。request() 可以在勾子回呼裡呼叫（只是放進佇列）。"""

    def __init__(self) -> None:
        """建立截圖器；呼叫 start() 才開始處理。"""
        self.snapshots: dict[SnapshotKey, ClickSnapshot] = {}
        self._queue: queue.SimpleQueue[MouseButtonEvent | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """開始一次新的錄製：清掉舊的快照，開一個背景執行緒等著截圖。"""
        self.snapshots = {}
        self._thread = threading.Thread(target=self._run, name="bw-recorder-snapshots", daemon=True)
        self._thread.start()

    def request(self, ev: MouseButtonEvent) -> None:
        """要求截一張這次點擊的快照（只放進佇列，不會拖慢勾子回呼）。"""
        if self._thread is not None:
            self._queue.put(ev)

    def stop(self) -> dict[SnapshotKey, ClickSnapshot]:
        """停止，等佇列裡的截圖都處理完，回傳所有快照。"""
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(5.0)
            self._thread = None
        return self.snapshots

    def _run(self) -> None:
        """背景執行緒：一張一張截圖，收到 None 就結束；超過 MAX_SNAPSHOTS 張之後不再截（避免吃光記憶體）。"""
        while True:
            ev = self._queue.get()
            if ev is None:
                return
            if len(self.snapshots) >= MAX_SNAPSHOTS:
                continue
            try:
                self.snapshots[snapshot_key(ev)] = take_snapshot(Point(ev.x, ev.y))
            except Exception:  # noqa: BLE001 - 截圖失敗只是少一張快照，該次點擊仍用座標
                pass


def take_snapshot(p: Point) -> ClickSnapshot:
    """截下 p 附近的畫面（裁到 p 所在的視窗）。"""
    region = text_spot.context_region(p, SNAPSHOT_SIZE, _window_bounds_at(p.x, p.y))
    return ClickSnapshot(p, bw.capture(region), region)


def find_click_texts(snapshots: dict[SnapshotKey, ClickSnapshot], keys: list[SnapshotKey] | None = None,
                     progress=None, cancelled=None) -> dict[SnapshotKey, text_spot.ClickText]:
    """
    辨識每張快照，找出「點在文字上、而且執行時找得到」的點擊。

    keys：只處理這些點擊（例如只有單純的點擊，拖曳不需要）；None = 全部。
    progress(done, total)：每處理完一張就呼叫一次（可省略）。
    cancelled()：回傳 True 就提早結束（例如使用者關掉了對話框）。
    """
    keys = list(snapshots) if keys is None else [k for k in keys if k in snapshots]
    result: dict[SnapshotKey, text_spot.ClickText] = {}
    for done, key in enumerate(keys, 1):
        if cancelled is not None and cancelled():
            break
        shot = snapshots[key]
        found = text_spot.find_click_text(shot.image, Point(shot.region.left, shot.region.top), shot.point)
        if found is not None:
            result[key] = found
        if progress is not None:
            progress(done, len(keys))
    return result
