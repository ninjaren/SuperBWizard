"""
找圖與找色。

所有函式預設在螢幕上找，回傳螢幕座標；
也可以用 source 參數傳入自己的圖片（例如背景視窗截圖），這時回傳的是該圖片內的座標。

找圖原理：OpenCV 樣板比對（TM_CCOEFF_NORMED），相似度 0~1，
預設門檻 config.image_confidence（0.9）。找不到時可以試著降低到 0.8。
這個方法比較的是「明暗變化的形狀」，所以整體變亮或變暗的同一張圖仍然算相似；
整塊純色的樣板沒有形狀可比，改用顏色差計算（見 _flat_similarity）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import cv2
import numpy as np

from . import runtime
from .config import config
from .geometry import ColorLike, Point, PointLike, Region, RegionLike, to_region, to_rgb
from .screen import capture, load_image, resolve_path, virtual_screen

# 樣板可以是檔案路徑或已載入的 BGR 陣列
TemplateLike = str | Path | np.ndarray

# 已讀取的樣板圖快取：{絕對路徑: (修改時間, 圖片)}。圖片檔被修改時會自動重新讀取。
_template_cache: dict[str, tuple[float, np.ndarray]] = {}


def _load_template(template: TemplateLike) -> np.ndarray:
    """
    取得樣板圖片：已經是陣列就直接用；是路徑就讀檔（有快取）。

    相對路徑以腳本資料夾為準（見 screen.resolve_path）。檔案修改時間變了才重新讀取，
    所以迴圈裡反覆找同一張圖不會一直讀硬碟，但改了圖片又能馬上生效。
    """
    if isinstance(template, np.ndarray):
        return template
    p = resolve_path(template)
    key = str(p)
    try:
        mtime = os.path.getmtime(key)
    except OSError:
        # from None：不要附上 OSError 的原始錯誤，讓使用者只看到中文說明
        raise FileNotFoundError(f"找不到樣板圖片：{p}") from None
    cached = _template_cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    img = load_image(p)
    _template_cache[key] = (mtime, img)
    return img


def _haystack(region: RegionLike | None, source: np.ndarray | None) -> tuple[np.ndarray, int, int]:
    """
    取得要搜尋的圖片，以及「圖片座標 → 回傳座標」要加上的偏移量。
    - 有 source：在 source 裡找，回傳 source 內的座標（region 是 source 內的區域）。
    - 沒有 source：截取螢幕，回傳螢幕座標。
    """
    r = to_region(region)
    if source is not None:
        if r is None:
            return source, 0, 0
        # numpy 切片是「先列（y）後行（x）」，切出來的只是原圖的一個檢視，不會複製資料
        return source[r.top:r.bottom, r.left:r.right], r.left, r.top
    if r is None:
        # 沒指定範圍：整個虛擬桌面（所有螢幕合起來），左上角可能是負座標
        r = virtual_screen()
    return capture(r), r.left, r.top


# 樣板每個色版的標準差都小於這個值，就視為「純色」樣板
_FLAT_STD = 1.0


def _is_flat(needle: np.ndarray) -> bool:
    """樣板是不是整塊同一個顏色（或幾乎是）。"""
    # 彩色圖是 (高, 寬, 3)，灰階圖是 (高, 寬)；攤平成「每列一個像素」再算每個色版的標準差
    channels = needle.shape[2] if needle.ndim == 3 else 1
    return float(needle.reshape(-1, channels).std(axis=0).max()) < _FLAT_STD


def _flat_similarity(haystack: np.ndarray, needle: np.ndarray) -> np.ndarray:
    """
    純色樣板的相似度，結果的形狀與 cv2.matchTemplate 相同（每個左上角位置一個值）。

    TM_CCOEFF_NORMED 會先減去平均值再比較「明暗變化」，純色樣板減完全是 0，
    跟任何地方比都會得到 1.0（或 NaN），白色樣板也會「找到」灰色或有花紋的區域。
    所以純色樣板改成直接比較顏色：
        相似度 = 1 - 視窗內每個像素與樣板顏色的均方根差 / 255
    完全同色是 1.0；每個像素都差 51（約 20%）是 0.8；整塊黑對白是 0。
    """
    th, tw = needle.shape[:2]
    hay = haystack.astype(np.float32)
    if hay.ndim == 2:
        hay = hay[:, :, None]
    # 樣板的代表色：所有像素的平均（純色樣板本來就幾乎每個像素一樣）
    color = needle.reshape(-1, hay.shape[2]).astype(np.float32).mean(axis=0)
    # 每個像素與樣板顏色的平方差（各色版平均）
    squared = ((hay - color) ** 2).mean(axis=2)
    # 用「全是 1 的樣板」做 TM_CCORR，等於把每個視窗內的值加總，位置和 matchTemplate 完全對齊
    window_sum = cv2.matchTemplate(squared, np.ones((th, tw), np.float32), cv2.TM_CCORR)
    rms = np.sqrt(np.maximum(window_sum / (th * tw), 0.0))
    return np.clip(1.0 - rms / 255.0, 0.0, 1.0).astype(np.float32)


def _match_all(
    haystack: np.ndarray,
    needle: np.ndarray,
    confidence: float,
    grayscale: bool,
    max_results: int,
) -> list[tuple[int, int, float]]:
    """
    在 haystack 中找出所有相似度 >= confidence 的位置。
    回傳 [(中心 x, 中心 y, 相似度), ...]，依相似度由高到低排序。
    """
    th, tw = needle.shape[:2]
    hh, hw = haystack.shape[:2]
    if th > hh or tw > hw:
        return []  # 樣板比搜尋範圍還大，不可能找到

    if grayscale:
        # 灰階只剩一個色版，比對量少了三分之二
        haystack = cv2.cvtColor(haystack, cv2.COLOR_BGR2GRAY)
        needle = cv2.cvtColor(needle, cv2.COLOR_BGR2GRAY)

    if _is_flat(needle):
        result = _flat_similarity(haystack, needle)
    else:
        result = cv2.matchTemplate(haystack, needle, cv2.TM_CCOEFF_NORMED)
        # 搜尋範圍中整塊純色的地方會讓分母為 0 而產生 NaN，當成不相符
        np.nan_to_num(result, copy=False, nan=-1.0)

    found: list[tuple[int, int, float]] = []
    while len(found) < max_results:
        # 取目前最相似的位置；(x, y) 是樣板「左上角」放在哪裡，回傳時換成中心點
        _, max_val, _, (x, y) = cv2.minMaxLoc(result)
        if max_val < confidence:
            break
        found.append((x + tw // 2, y + th // 2, float(max_val)))
        # 把這個位置附近（一個樣板大小）塗掉，避免同一個目標被重複找到
        x0, y0 = max(0, x - tw // 2), max(0, y - th // 2)
        result[y0:y + th // 2 + 1, x0:x + tw // 2 + 1] = -1.0
    return found


def find_image(
    template: TemplateLike,
    region: RegionLike | None = None,
    confidence: float | None = None,
    grayscale: bool = False,
    source: np.ndarray | None = None,
) -> Point | None:
    """
    找圖，回傳最相似位置的「中心點」座標；找不到回傳 None。

        pos = find_image("images/ok.png")
        if pos:
            click(pos)

    region：只在這個區域內找 (left, top, width, height)，範圍越小越快、越不容易誤判。
    confidence：相似度門檻 0~1，不指定時用 config.image_confidence。
    grayscale：轉灰階再比對，速度較快，但無法分辨顏色不同、形狀相同的圖。
    source：在指定圖片中找（例如 Window.capture() 的結果），回傳該圖片內的座標。
    """
    runtime.checkpoint()
    needle = _load_template(template)
    hay, ox, oy = _haystack(region, source)
    conf = config.image_confidence if confidence is None else confidence
    found = _match_all(hay, needle, conf, grayscale, max_results=1)
    if not found:
        return None
    x, y, _ = found[0]
    return Point(x + ox, y + oy)


def find_all_images(
    template: TemplateLike,
    region: RegionLike | None = None,
    confidence: float | None = None,
    grayscale: bool = False,
    source: np.ndarray | None = None,
    max_results: int = 100,
) -> list[Point]:
    """找出所有相符的位置，回傳中心點座標的清單（依相似度由高到低）。參數同 find_image。"""
    runtime.checkpoint()
    needle = _load_template(template)
    hay, ox, oy = _haystack(region, source)
    conf = config.image_confidence if confidence is None else confidence
    return [Point(x + ox, y + oy) for x, y, _ in _match_all(hay, needle, conf, grayscale, max_results)]


def image_similarity(
    template: TemplateLike,
    region: RegionLike | None = None,
    grayscale: bool = False,
    source: np.ndarray | None = None,
) -> float:
    """
    回傳樣板在搜尋範圍內的「最高相似度」（0~1），不論是否超過門檻。
    用來調整 confidence：先看看實際相似度是多少，再決定門檻。
    """
    needle = _load_template(template)
    hay, _, _ = _haystack(region, source)
    # 門檻設 -1：一定會拿到最相似的那個位置，不管多不像
    found = _match_all(hay, needle, -1.0, grayscale, max_results=1)
    return found[0][2] if found else 0.0


def wait_image(
    template: TemplateLike,
    timeout: float = 10.0,
    interval: float = 0.2,
    region: RegionLike | None = None,
    confidence: float | None = None,
    grayscale: bool = False,
) -> Point | None:
    """
    等待圖片出現，回傳位置；超過 timeout 秒仍未出現則回傳 None。

        if wait_image("images/loading_done.png", timeout=30):
            log("載入完成")

    timeout 設為 0 或負數代表永遠等下去（直到找到或腳本被停止）。
    """
    deadline = time.monotonic() + timeout if timeout > 0 else None
    while True:
        pos = find_image(template, region=region, confidence=confidence, grayscale=grayscale)
        if pos is not None:
            return pos
        if deadline is not None and time.monotonic() >= deadline:
            return None
        runtime.sleep(interval)


def wait_image_gone(
    template: TemplateLike,
    timeout: float = 10.0,
    interval: float = 0.2,
    region: RegionLike | None = None,
    confidence: float | None = None,
    grayscale: bool = False,
) -> bool:
    """等待圖片消失。消失回傳 True，超時仍在則回傳 False。"""
    deadline = time.monotonic() + timeout if timeout > 0 else None
    while True:
        if find_image(template, region=region, confidence=confidence, grayscale=grayscale) is None:
            return True
        if deadline is not None and time.monotonic() >= deadline:
            return False
        runtime.sleep(interval)


# ---------------------------------------------------------------------------
# 找色
# ---------------------------------------------------------------------------
def _color_mask(img: np.ndarray, color: ColorLike, tolerance: int) -> np.ndarray:
    """回傳布林陣列：每個像素的 R、G、B 是否都和目標色相差 tolerance 以內。"""
    r, g, b = to_rgb(color)
    target = np.array([b, g, r], dtype=np.int16)  # 圖片是 BGR 順序
    # 轉成 int16 再相減：uint8 相減會「繞回去」（例如 10 - 20 = 246），算不出正確的差
    diff = np.abs(img.astype(np.int16) - target)
    return np.all(diff <= tolerance, axis=2)


def find_color(
    color: ColorLike,
    region: RegionLike | None = None,
    tolerance: int = 0,
    source: np.ndarray | None = None,
) -> Point | None:
    """
    找色，回傳第一個符合顏色的座標（由上而下、由左而右掃描）；找不到回傳 None。

        pos = find_color("#FF0000", region=(0, 0, 500, 500), tolerance=10)

    tolerance：容許的色差（0~255），R、G、B 各自比較。
    """
    runtime.checkpoint()
    hay, ox, oy = _haystack(region, source)
    ys, xs = np.nonzero(_color_mask(hay, color, tolerance))
    if len(xs) == 0:
        return None
    return Point(int(xs[0]) + ox, int(ys[0]) + oy)


def find_all_colors(
    color: ColorLike,
    region: RegionLike | None = None,
    tolerance: int = 0,
    source: np.ndarray | None = None,
    max_results: int = 1000,
) -> list[Point]:
    """找出所有符合顏色的座標（最多 max_results 個）。"""
    runtime.checkpoint()
    hay, ox, oy = _haystack(region, source)
    ys, xs = np.nonzero(_color_mask(hay, color, tolerance))
    return [Point(int(x) + ox, int(y) + oy) for x, y in zip(xs[:max_results], ys[:max_results], strict=True)]


def color_match(
    x: int | PointLike,
    y: int | ColorLike | None = None,
    color: ColorLike | None = None,
    tolerance: int = 0,
) -> bool:
    """
    檢查螢幕座標的顏色是否符合。兩種寫法都可以：

        color_match(100, 200, "#FF0000")
        color_match(pos, "#FF0000", tolerance=10)
    """
    if color is None:
        # color_match(pos, 顏色) 的寫法：第二個參數其實是顏色
        if y is None:
            raise TypeError("color_match 缺少顏色參數")
        color = y  # type: ignore[assignment]
        px, py = x  # type: ignore[misc]
    else:
        px, py = x, y  # type: ignore[assignment]
    # 只截 1×1 像素，比截整個螢幕快很多
    img = capture(Region(int(px), int(py), 1, 1))
    return bool(_color_mask(img, color, tolerance)[0, 0])
