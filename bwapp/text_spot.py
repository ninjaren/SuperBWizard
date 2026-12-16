"""
「畫面上這個位置是什麼字」的共用邏輯（不依賴 Qt，GUI 和錄製器都會用到）：

- recognize：辨識一張截圖，每一行再依空白、標點切成「段」，座標換算成螢幕座標。
- text_at：找出某個位置底下的那一段文字（抓座標工具用）。
- context_region：要辨識的「附近範圍」，裁到所在的視窗裡。
- find_click_text：錄製器用。判斷一次點擊是不是點在文字上，而且執行時用 click_text 找得到同一個位置。
"""

from __future__ import annotations

import threading
import unicodedata
from dataclasses import dataclass

import numpy as np

from bw import config
from bw import text_ocr as _ocr
from bw.geometry import Point, Region

# 這些標點視為「分隔」：中文介面常把好幾個項目放在同一行（例如「確定、取消」），
# 游標指在「取消」上時，應該只取出「取消」這一段，而不是整行。
_SEPARATORS = frozenset("、，,。：:；;！!？?｜|/／·•()（）[]［］【】「」『』<>《》〈〉")


@dataclass(frozen=True)
class TextLine:
    """辨識出的一行。座標都是螢幕座標。"""

    text: str
    region: Region
    score: float
    words: tuple[tuple[str, Region], ...]   # 以空白或標點分開的每一段，以及它的範圍


def _segments(line: _ocr._Line) -> tuple[tuple[str, Region], ...]:
    """
    把一行切成「段」：遇到空白或分隔標點就斷開。

    line.chars 是正規化（NFKC）後的字元，一個原始字元可能展開成好幾個；
    這裡改用原始文字 line.text 逐字對照，回傳的段落保留原本的寫法（例如全形字）。
    """
    segments: list[tuple[str, Region]] = []
    current: list[str] = []
    boxes: list[Region] = []

    def flush() -> None:
        """把累積的字元收成一段（連同所有字元範圍的聯集），再清空準備下一段。"""
        if current and boxes:
            segments.append(("".join(current), _ocr._union(boxes)))
        current.clear()
        boxes.clear()

    text = line.text
    k = 0   # 目前對應到 line.chars 的位置
    for i, ch in enumerate(text):
        if ch.isspace():
            k += 1                       # 空白在 chars 裡只占一格（範圍是 None）
            flush()
            continue
        n = len(unicodedata.normalize("NFKC", ch))
        box = line.chars[k][1] if k < len(line.chars) else None
        k += n
        # 夾在兩個數字中間的逗號、句點、冒號、斜線是數字的一部分（12,345、3.5、12:30、87/100），不切開
        between_digits = 0 < i < len(text) - 1 and text[i - 1].isdigit() and text[i + 1].isdigit()
        if ch in _SEPARATORS and not between_digits:
            flush()
            continue
        current.append(ch)
        if box is not None:
            boxes.append(box)
    flush()
    return tuple(segments)


def recognize(image: np.ndarray, origin: Point, min_score: float | None = None,
              scale: float | None = None) -> list[TextLine]:
    """
    辨識一張截圖，回傳每一行（依閱讀順序）。

    origin 是這張截圖左上角的螢幕座標，回傳的範圍會換算成螢幕座標。
    分數低於 min_score（預設 config.ocr_min_score）的行會略過，和腳本裡的 read_text 一致。
    scale：辨識前放大幾倍（None = config.ocr_scale）。
    """
    threshold = config.ocr_min_score if min_score is None else min_score
    lines = []
    for line in _ocr._recognize(None, image, scale):
        if line.score < threshold:
            continue
        r = line.region
        lines.append(TextLine(
            line.text,
            Region(r.left + origin.x, r.top + origin.y, r.width, r.height),
            line.score,
            tuple((t, Region(b.left + origin.x, b.top + origin.y, b.width, b.height))
                  for t, b in _segments(line)),
        ))
    return lines


def text_at(lines: list[TextLine], p: Point, margin: int = 4) -> tuple[str, Region] | None:
    """
    找出位置 p 底下的那一段文字，回傳 (文字, 範圍)；底下沒有文字時回傳 None。

    先找範圍（往外放寬 margin 像素）包含 p 的行。同時有好幾行時（上下兩行的範圍常常重疊幾個像素），
    優先取「不放寬也包含 p」的行，再取垂直中心最接近 p 的行；
    最後從行裡挑出水平位置最接近 p 的那一段。
    """
    candidates = [
        line for line in lines
        if line.region.left - margin <= p.x < line.region.right + margin
        and line.region.top - margin <= p.y < line.region.bottom + margin
    ]
    if not candidates:
        return None
    def rank(li: TextLine) -> tuple[bool, float]:
        """排序用：先比「不放寬也包含 p」（False 排前面），再比垂直中心離 p 多遠。"""
        r = li.region
        inside = r.left <= p.x < r.right and r.top <= p.y < r.bottom
        return not inside, abs(p.y - (r.top + r.height / 2))

    line = min(candidates, key=rank)
    if not line.words:
        return line.text, line.region

    def distance(word: tuple[str, Region]) -> int:
        """一段文字離 p 的水平距離：p 在這段的左右範圍內就是 0。"""
        r = word[1]
        if r.left <= p.x < r.right:
            return 0
        return min(abs(p.x - r.left), abs(p.x - (r.right - 1)))

    return min(line.words, key=distance)


def has_numbers(lines: list[TextLine]) -> bool:
    """辨識結果裡有沒有數字（有的話才提供「讀數字」的程式碼）。"""
    return any(_ocr._parse_numbers(line.text) for line in lines)


def warm_up() -> None:
    """在背景載入辨識模型，讓使用者框選完時可以馬上辨識。已經載入過就什麼都不做。"""
    if _ocr._engine is not None:
        return

    def load() -> None:
        """背景執行緒：載入辨識模型（第一次要幾秒）。"""
        try:
            _ocr._get_engine()
        except Exception:  # noqa: BLE001 - 任何錯誤都只是預先載入失敗
            pass   # 載入失敗時，真正辨識時會再遇到同樣的錯誤，並顯示給使用者

    threading.Thread(target=load, name="ocr-warm-up", daemon=True).start()


# ---------------------------------------------------------------------------
# 範圍計算
# ---------------------------------------------------------------------------
def intersect(a: Region, b: Region) -> Region | None:
    """兩個範圍的交集；沒有交集時為 None。"""
    left, top = max(a.left, b.left), max(a.top, b.top)
    right, bottom = min(a.right, b.right), min(a.bottom, b.bottom)
    if right <= left or bottom <= top:
        return None
    return Region(left, top, right - left, bottom - top)


def padded(r: Region, pad_x: int, pad_y: int) -> Region:
    """範圍往外擴。不裁切成正座標：多螢幕時左邊或上面的螢幕本來就是負座標。"""
    return Region(r.left - pad_x, r.top - pad_y, r.width + pad_x * 2, r.height + pad_y * 2)


def context_region(p: Point, size: tuple[int, int], bounds: Region | None) -> Region:
    """
    要辨識的附近範圍：以 p 為中心、大小 size，再裁到 bounds（p 所在的視窗）裡面。

    不裁的話，旁邊視窗的文字會被當成同一行（實測側邊欄的「Project」和記事本的標題黏成一行），
    深色、淺色背景混在一起時也常常漏掉整行字。bounds 為 None（桌面、找不到視窗）時不裁。
    """
    cw, ch = size
    context = Region(p.x - cw // 2, p.y - ch // 2, cw, ch)
    if bounds is None:
        return context
    return intersect(context, bounds) or context


# ---------------------------------------------------------------------------
# 錄製器：點擊的是哪段文字
# ---------------------------------------------------------------------------
# 產生的 click_text 只在文字附近找：左右各擴 150、上下各擴 60 像素（不能找整個螢幕，那要 2～3 秒）
CLICK_SEARCH_PAD = (150, 60)
# 辨識附近範圍時放大的倍數（範圍很小，放大比較不會漏掉密集的小字）
DISCOVER_SCALE = 2.0


@dataclass(frozen=True)
class ClickText:
    """一次點擊對應到的文字。"""

    text: str          # 點到的那一段文字
    search: Region     # 產生的 click_text 要搜尋的範圍（螢幕座標）


def is_usable_click_text(text: str) -> bool:
    """
    適合拿來 click_text 的文字：至少要有一個字母或中日韓文字（純數字、純標點常常會變，不適合）；
    只有一個字時必須是中日韓文字（「是」「否」這種按鈕很常見，但單一個英文字母太容易誤判）。
    """
    text = text.strip()
    if not any(ch.isalpha() for ch in text):
        return False
    if len(text) == 1:
        return unicodedata.east_asian_width(text) in ("W", "F")
    return True


def find_click_text(image: np.ndarray, origin: Point, p: Point) -> ClickText | None:
    """
    判斷在 p 的點擊是不是點在文字上。image 是點擊當下 p 附近的截圖，origin 是它左上角的螢幕座標。

    兩個步驟：
    1. 放大 2 倍辨識，找出 p 底下的那一段文字（和抓座標工具相同）。
    2. **用腳本執行時的方式驗證**：在要產生的搜尋範圍內、用原本的大小執行 find_all_text，
       第一個結果（click_text 會點的那個）必須就是 p 的位置。
       附近有同樣的字（例如兩個「確定」）、或原本大小認不出來時，回傳 None，改用座標點擊。
    """
    lines = recognize(image, origin, scale=DISCOVER_SCALE)
    hit = text_at(lines, p)
    if hit is None:
        return None
    text, text_region = hit
    if not is_usable_click_text(text):
        return None
    h, w = image.shape[:2]
    shot = Region(origin.x, origin.y, w, h)
    search = intersect(padded(text_region, *CLICK_SEARCH_PAD), shot)
    if search is None:
        return None
    local = Region(search.left - origin.x, search.top - origin.y, search.width, search.height)
    found = _ocr.find_all_text(text, region=local, source=image)
    if not found:
        return None
    first = found[0].region
    margin = 3
    if not (first.left - margin <= p.x - origin.x < first.right + margin
            and first.top - margin <= p.y - origin.y < first.bottom + margin):
        return None
    return ClickText(text, search)
