"""
螢幕截圖與取色。

截圖結果是 numpy 陣列，格式為 OpenCV 慣用的 BGR（藍、綠、紅），
形狀是 (高, 寬, 3)。取色函式回傳的則是一般習慣的 (r, g, b)。
"""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import mss
import numpy as np

from . import _win32 as w32
from . import runtime
from .geometry import Point, Region, RegionLike, to_region

# mss 的截圖物件不能跨執行緒共用，所以每個執行緒各建一個
_local = threading.local()


def _grabber() -> mss.base.MSSBase:
    """取得「這個執行緒專用」的 mss 截圖物件；第一次呼叫時建立，之後重複使用（建立一次約需幾毫秒）。"""
    sct = getattr(_local, "sct", None)
    if sct is None:
        # 新版 mss 改名為 MSS，舊版只有 mss()
        factory = getattr(mss, "MSS", None) or mss.mss
        sct = factory()
        _local.sct = sct
    return sct


def monitors() -> list[Region]:
    """
    每個螢幕各自的範圍（螢幕座標），第一個不一定是主螢幕。

    多螢幕大小不同時，虛擬桌面外框裡會有「不屬於任何螢幕」的空白區，
    滑鼠移不過去、截圖也是黑的；需要知道真正的螢幕範圍時用這個函式。
    """
    return [
        Region(m["left"], m["top"], m["width"], m["height"])
        for m in _grabber().monitors[1:]  # monitors[0] 是整個虛擬桌面
    ]


def virtual_screen() -> Region:
    """整個虛擬桌面（所有螢幕合起來）的範圍。"""
    return Region(
        w32.GetSystemMetrics(w32.SM_XVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_YVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_CXVIRTUALSCREEN),
        w32.GetSystemMetrics(w32.SM_CYVIRTUALSCREEN),
    )


def screen_size() -> tuple[int, int]:
    """主螢幕的 (寬, 高)，單位是實體像素。"""
    return w32.GetSystemMetrics(w32.SM_CXSCREEN), w32.GetSystemMetrics(w32.SM_CYSCREEN)


def capture(region: RegionLike | None = None) -> np.ndarray:
    """
    螢幕截圖，回傳 BGR 格式的 numpy 陣列。

        img = capture()                       # 整個虛擬桌面（所有螢幕）
        img = capture((0, 0, 800, 600))       # 指定區域 (left, top, width, height)

    注意：不指定區域時，陣列的 [0, 0] 對應的是虛擬桌面左上角，
    有多個螢幕而且副螢幕在主螢幕左邊時，它不是螢幕座標 (0, 0)。
    """
    runtime.checkpoint()
    r = to_region(region) or virtual_screen()
    shot = _grabber().grab({"left": r.left, "top": r.top, "width": r.width, "height": r.height})
    # mss 回傳 BGRA，去掉 alpha 通道；ascontiguousarray 讓記憶體連續，OpenCV 處理比較快
    return np.ascontiguousarray(np.asarray(shot)[:, :, :3])


def pixel(x: int | Point, y: int | None = None) -> tuple[int, int, int]:
    """取得螢幕座標 (x, y) 的顏色，回傳 (r, g, b)。"""
    if y is None:
        # pixel(pos) 的寫法：第一個參數是 (x, y)
        x, y = x  # type: ignore[misc]
    img = capture((int(x), int(y), 1, 1))  # type: ignore[arg-type]
    # 截圖是 BGR 順序，回傳時換成一般習慣的 RGB
    b, g, r = (int(v) for v in img[0, 0])
    return r, g, b


def pixel_hex(x: int | Point, y: int | None = None) -> str:
    """取得螢幕座標的顏色，回傳 "#RRGGBB" 字串。"""
    r, g, b = pixel(x, y)
    return f"#{r:02X}{g:02X}{b:02X}"


def load_image(path: str | Path) -> np.ndarray:
    """
    讀取圖片檔，回傳 BGR 陣列。支援中文路徑。

    相對路徑以腳本所在資料夾為基準，所以腳本裡可以直接寫 "images/ok.png"。
    """
    p = resolve_path(path)
    if not p.is_file():
        raise FileNotFoundError(f"找不到圖片：{p}")
    # cv2.imread 不支援中文路徑，所以先用 numpy 讀成位元組，再交給 OpenCV 解碼
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"無法解碼圖片（格式不支援或檔案損毀）：{p}")
    return img


def save_image(img: np.ndarray, path: str | Path) -> Path:
    """
    把 BGR 陣列存成圖片檔，副檔名決定格式（.png、.jpg、.bmp）。支援中文路徑。
    回傳實際存檔的完整路徑。
    """
    p = resolve_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix or ".png"
    # 跟 load_image 一樣避開 cv2.imwrite 的中文路徑問題：先編碼成位元組，再用 numpy 寫檔
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise ValueError(f"無法以 {ext} 格式編碼圖片")
    buf.tofile(str(p))
    return p


def resolve_path(path: str | Path) -> Path:
    """把相對路徑轉成以腳本資料夾為基準的絕對路徑。"""
    p = Path(path)
    if not p.is_absolute():
        p = runtime.script_dir() / p
    return p
