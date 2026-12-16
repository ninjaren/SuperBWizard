"""
文字辨識（OCR）：讀出畫面上的文字、依文字找位置並點擊。

（模組名稱是 text_ocr 而不是 ocr，因為 bw.ocr 是給腳本用的函式名稱。）

使用 RapidOCR（PaddleOCR 的 PP-OCR 模型，以 ONNX Runtime 執行），完全離線，
支援繁體中文、簡體中文、英文與數字。模型跟著程式一起打包，不會在執行時下載。

    text = read_text((100, 200, 300, 40))     # 讀出範圍內的文字
    pos = find_text("確定")                    # 找到「確定」兩個字的位置
    if pos:
        click(pos)
    click_text("儲存")                         # 找到就點，一行完成
    hp = read_number((50, 20, 80, 24))         # 讀數字

速度：辨識時間和「範圍內有多少文字」成正比。只讀一行約 0.05 秒，
一個視窗約 0.3 秒，整個螢幕可能要 2～3 秒。**盡量用 region 指定範圍**。
第一次使用時要載入模型，會多花約 1 秒。

比對規則（find_text 等）：
- 全形、半形視為相同（「ＯＫ」＝「OK」、「１２」＝「12」）；
- 忽略空白（OCR 對空白的判斷不穩定，「訂單編號 A1」和「訂單編號A1」都找得到）；
- 繁體、簡體視為相同（辨識模型常把「下載」認成「下载」；config.ocr_variants 可關閉）；
- fuzzy=True 時允許認錯幾個字（例如「傳送」被認成「傅送」也找得到）；
- 預設只要「包含」就算找到，回傳的是那一段文字本身的位置（不是整行的中心）。
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from dataclasses import dataclass

import cv2
import numpy as np

from . import _hanzi, runtime
from .config import config
from .geometry import Point, Region, RegionLike
from .image import _haystack

# ---------------------------------------------------------------------------
# 辨識結果
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TextResult:
    """
    一段辨識出來的文字。

    可以直接當成座標使用（代表文字的中心點），所以能直接傳給 click()、move()：

        pos = find_text("確定")
        if pos:
            click(pos)                 # 點文字的中心
            log(pos.text, pos.score)   # 文字內容與信心分數

    text：文字內容（find_text 回傳的是符合的那一段；ocr() 回傳的是整行）
    region：文字的範圍（螢幕座標；視窗方法回傳視窗內座標）
    score：信心分數 0～1，越高代表辨識結果越可靠
    line：這段文字所在的整行內容
    """

    text: str
    region: Region
    score: float
    line: str

    @property
    def center(self) -> Point:
        """文字範圍的中心點。"""
        return self.region.center

    @property
    def x(self) -> int:
        """中心點的 x 座標。"""
        return self.center.x

    @property
    def y(self) -> int:
        """中心點的 y 座標。"""
        return self.center.y

    def __iter__(self):
        # 讓 x, y = result 與 click(result) 可以運作（和 Point 一樣拆成兩個數字）
        return iter(self.center)

    def __repr__(self) -> str:
        return f"TextResult(text={self.text!r}, center={tuple(self.center)}, score={self.score:.3f})"


@dataclass
class _Line:
    """引擎辨識出的一行（內部使用）。座標是「辨識用的圖片」內的座標。"""

    text: str
    score: float
    region: Region
    chars: list[tuple[str, Region | None]]   # 每個字元與它的範圍（正規化後；空白沒有範圍）


# ---------------------------------------------------------------------------
# 引擎：第一次使用時才載入（載入約 1 秒，沒用到 OCR 的腳本不受影響）
# ---------------------------------------------------------------------------
_engine = None
_engine_lock = threading.Lock()


def _get_engine():
    """
    取得辨識引擎；第一次呼叫時才載入模型（約 1 秒），之後共用同一個。

    用「檢查 → 上鎖 → 再檢查」的寫法，多個執行緒同時第一次使用時也只會載入一次。
    import 放在這裡而不是檔案開頭：沒用到文字辨識的腳本不用付載入 onnxruntime 的時間。
    """
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                try:
                    from rapidocr import RapidOCR
                except ImportError as exc:
                    raise RuntimeError(
                        "缺少文字辨識元件（rapidocr / onnxruntime），請重新安裝 Button Wizard"
                    ) from exc
                _engine = RapidOCR(params={
                    # 不讓引擎自己輸出訊息（例如「沒有偵測到文字」的警告），結果由我們處理
                    "Global.log_level": "critical",
                    # 引擎本身只過濾很低分的結果，實際門檻用 config.ocr_min_score 判斷
                    "Global.text_score": 0.3,
                    # 預設會把圖片「短邊」放大到 736 像素，對螢幕上的小範圍反而又慢又不準
                    # （80 像素高的範圍會被放大成 3680×736）。改成只縮小太大的圖片、不放大。
                    "Det.limit_type": "max",
                    "Det.limit_side_len": 2000,
                })
    return _engine


# ---------------------------------------------------------------------------
# 文字正規化與座標換算
# ---------------------------------------------------------------------------
def _normalize_char(ch: str, ignore_case: bool) -> str:
    """
    一個字元的正規化：全形轉半形（NFKC）、繁體簡體換成同一個字（config.ocr_variants），
    需要時忽略大小寫。可能變成多個字元。
    """
    out = unicodedata.normalize("NFKC", ch)
    if config.ocr_variants:
        out = _hanzi.fold(out)
    return out.casefold() if ignore_case else out


def _convert_output(text: str) -> str:
    """依 config.ocr_convert 把辨識結果統一成繁體或簡體（一個字換一個字，長度不變）。"""
    mode = config.ocr_convert
    if mode == "auto":
        mode = _hanzi.system_preference()
    if mode == "traditional":
        return _hanzi.to_traditional(text)
    if mode == "simplified":
        return _hanzi.to_simplified(text)
    if mode in (None, "", "none"):
        return text
    raise ValueError(f'config.ocr_convert 只能是 "auto"、"traditional"、"simplified" 或 None，不是 {mode!r}')


def _normalize(text: str, ignore_case: bool = False) -> str:
    """整段文字的正規化，並移除所有空白（比對時使用）。"""
    out = "".join(_normalize_char(ch, ignore_case) for ch in text)
    return "".join(out.split())


def _quad_to_region(quad, scale: float, ox: int, oy: int) -> Region:
    """引擎回傳的四邊形（四個角）→ 外接矩形，並換算回原始圖片座標再加上偏移。"""
    # 除以放大倍數，換回原始圖片的座標；外接矩形往外取整數，才不會切掉字的邊緣
    pts = np.asarray(quad, dtype=float) / scale
    left, top = np.floor(pts.min(axis=0))
    right, bottom = np.ceil(pts.max(axis=0))
    left, top = max(int(left), 0), max(int(top), 0)
    return Region(left + ox, top + oy, max(int(right) - left, 1), max(int(bottom) - top, 1))


def _char_weight(ch: str) -> int:
    """估計字元寬度用：中日韓等全形字算 2，其他算 1。"""
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _proportional_boxes(text: str, line: Region) -> list[Region]:
    """沒有逐字範圍時的備案：依字元寬度比例，把整行的範圍分給每個非空白字元。"""
    chars = [ch for ch in text if not ch.isspace()]
    weights = [_char_weight(ch) for ch in text]
    total = sum(weights) or 1
    boxes, x = [], float(line.left)
    for ch, w in zip(text, weights, strict=True):
        width = line.width * w / total
        if not ch.isspace():
            boxes.append(Region(int(x), line.top, max(round(width), 1), line.height))
        x += width
    # 只回傳非空白字元的範圍，數量和引擎給的逐字範圍一致
    return boxes[:len(chars)]


def _build_chars(text: str, char_boxes: list[Region], line: Region) -> list[tuple[str, Region | None]]:
    """
    建立「正規化後的每個字元 → 範圍」對照表。

    引擎給的逐字範圍不含空白，順序和行文字中的非空白字元一致；
    數量對不上時（少見）改用比例估計。空白保留在表中（範圍是 None），給正規表示式比對使用。
    """
    non_space = sum(1 for ch in text if not ch.isspace())
    if len(char_boxes) != non_space:
        char_boxes = _proportional_boxes(text, line)
    result: list[tuple[str, Region | None]] = []
    k = 0
    for ch in text:
        if ch.isspace():
            result.append((" ", None))
            continue
        # k 只在遇到非空白字元時才往前走，跟 char_boxes 一一對應；萬一不夠用就以整行代替
        box = char_boxes[k] if k < len(char_boxes) else line
        k += 1
        # NFKC 把全形字換成半形（「Ａ」→「A」）；少數字會變成多個字（「㎏」→「kg」），每個都對應同一個範圍
        for nc in unicodedata.normalize("NFKC", ch):
            result.append((nc, box))
    return result


def _union(boxes: list[Region]) -> Region:
    """多個範圍合起來的外接矩形（例如把一段文字裡每個字的範圍合成整段的範圍）。"""
    left = min(b.left for b in boxes)
    top = min(b.top for b in boxes)
    right = max(b.right for b in boxes)
    bottom = max(b.bottom for b in boxes)
    return Region(left, top, right - left, bottom - top)


# ---------------------------------------------------------------------------
# 辨識
# ---------------------------------------------------------------------------
def _recognize(region: RegionLike | None, source: np.ndarray | None, scale: float | None = None) -> list[_Line]:
    """
    截圖（或使用 source）並辨識，回傳每一行（座標已換算成螢幕／source 座標）。

    scale：辨識前放大幾倍；None = 使用 config.ocr_scale。（給抓取工具指定用，腳本請改 config.ocr_scale）
    """
    runtime.checkpoint()
    img, ox, oy = _haystack(region, source)
    if img.size == 0:
        return []
    # 引擎只吃 3 色版的 BGR 圖：灰階、含透明度的圖都先轉換
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    if scale is None:
        scale = config.ocr_scale
    scale = float(scale) if scale and scale > 0 else 1.0
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # 切片出來的圖片記憶體不連續，引擎需要連續的陣列
    img = np.ascontiguousarray(img)

    # 要求引擎同時回傳每個字的範圍，find_text 才能算出「那幾個字」的位置而不是整行
    out = _get_engine()(img, return_word_box=True, return_single_char_box=True)
    runtime.checkpoint()
    if not out.txts:
        return []

    # word_results[i] 是第 i 行的逐字結果：[(字, 分數, 四邊形), ...]
    words = out.word_results or ()
    lines: list[_Line] = []
    for i, (quad, text, score) in enumerate(zip(out.boxes, out.txts, out.scores, strict=False)):
        if not text or not text.strip():
            continue
        # 依 config.ocr_convert 統一成繁體或簡體（字數不變，逐字範圍仍然對得上）
        text = _convert_output(text)
        line_region = _quad_to_region(quad, scale, ox, oy)
        char_boxes = [
            _quad_to_region(box, scale, ox, oy)
            for ch, _s, box in (words[i] if i < len(words) else ())
            if box is not None and ch and not ch.isspace()
        ]
        lines.append(_Line(text, float(score), line_region, _build_chars(text, char_boxes, line_region)))
    return _reading_order(lines)


def _reading_order(lines: list[_Line]) -> list[_Line]:
    """依閱讀順序排列：由上到下；同一列（垂直方向重疊一半以上）的由左到右。"""
    rows: list[list[_Line]] = []
    for line in sorted(lines, key=lambda ln: ln.region.top):
        center_y = line.region.top + line.region.height / 2
        # 跟已經分好的每一列比較：垂直中心差不到「較矮那行的一半高」，就算同一列
        for row in rows:
            ref = row[0].region
            if abs((ref.top + ref.height / 2) - center_y) < min(ref.height, line.region.height) / 2:
                row.append(line)
                break
        else:
            rows.append([line])
    return [ln for row in rows for ln in sorted(row, key=lambda ln: ln.region.left)]


def _min_score(min_score: float | None) -> float:
    """沒指定信心門檻時，使用 config.ocr_min_score。"""
    return config.ocr_min_score if min_score is None else min_score


# ---------------------------------------------------------------------------
# 公開函式
# ---------------------------------------------------------------------------
def ocr(
    region: RegionLike | None = None,
    min_score: float | None = None,
    source: np.ndarray | None = None,
) -> list[TextResult]:
    """
    辨識範圍內的所有文字，依閱讀順序（由上到下、由左到右）回傳每一行。

        for item in ocr((0, 0, 800, 600)):
            log(item.text, item.score, item.region)

    region：只辨識這個範圍 (left, top, width, height)，不指定時是整個螢幕（較慢）。
    min_score：信心分數門檻 0～1，不指定時用 config.ocr_min_score。
    source：辨識指定的圖片（例如 Window.capture() 的結果），回傳該圖片內的座標。
    """
    threshold = _min_score(min_score)
    return [TextResult(ln.text, ln.region, ln.score, ln.text)
            for ln in _recognize(region, source) if ln.score >= threshold]


def read_text(
    region: RegionLike | None = None,
    min_score: float | None = None,
    source: np.ndarray | None = None,
) -> str:
    """
    讀出範圍內的文字。同一列的文字用空白隔開，不同列用換行隔開；沒有文字時回傳空字串。

        message = read_text((500, 300, 400, 60))
        if "失敗" in message:
            log("操作失敗：" + message, level="warning")
    """
    items = ocr(region, min_score, source)
    rows: list[list[TextResult]] = []
    for item in items:   # items 已依閱讀順序排列，同一列的會連在一起
        if rows:
            ref = rows[-1][0].region
            if abs(ref.center.y - item.region.center.y) < min(ref.height, item.region.height) / 2:
                rows[-1].append(item)
                continue
        rows.append([item])
    return "\n".join(" ".join(item.text for item in row) for row in rows)


def _span(line: _Line, flat: list[tuple[str, int]], start: int, end: int) -> tuple[str, Region] | None:
    """
    把比對用字串中的 [start, end) 換回「原本的文字」與範圍。
    flat 的每一項是 (比對用的字元, 它在 line.chars 裡的位置)。
    回傳的文字保留原本的空白與大小寫（只做了全形轉半形）。
    """
    if start >= end:
        return None
    first, last = flat[start][1], flat[end - 1][1]
    pieces = line.chars[first:last + 1]
    boxes = [box for _, box in pieces if box is not None]
    matched = "".join(ch for ch, _ in pieces).strip()
    if not boxes or not matched:
        return None
    return matched, _union(boxes)


# fuzzy=True 時的相似度：每 4 個字允許認錯 1 個（「傳送訊息」可以是「傅送訊息」；2、3 個字的詞不允許錯）
_FUZZY_DEFAULT = 0.75


def _allowed_errors(length: int, fuzzy: bool | float) -> int:
    """依要找的文字長度與 fuzzy 設定，算出最多允許幾個字不同（認錯、多一個字、少一個字都算一個）。"""
    if fuzzy is False or fuzzy is None:
        return 0
    similarity = _FUZZY_DEFAULT if fuzzy is True else float(fuzzy)
    if not 0 < similarity <= 1:
        raise ValueError(f"fuzzy 要是 True、False 或 0～1 之間的相似度，不是 {fuzzy!r}")
    return int(length * (1 - similarity) + 1e-9)


def _edit_distance(a: str, b: str) -> int:
    """兩段文字的編輯距離（要改、加、刪幾個字才會一樣）。"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j - 1] + (ca != cb), prev[j] + 1, cur[j - 1] + 1))
        prev = cur
    return prev[-1]


def _fuzzy_find(haystack: str, needle: str, max_errors: int) -> list[tuple[int, int]]:
    """
    在 haystack 裡找出和 needle 差不多（編輯距離 ≤ max_errors）的片段，回傳每段的 [start, end)，依位置排序。

    做法（Sellers 演算法）：和一般的編輯距離表一樣，但 haystack 的任何位置都可以當作起點（第 0 列全是 0），
    每一格同時記下「這個片段從哪裡開始」。最後一列中距離夠小的位置就是片段的結尾。
    同一個地方有好幾種切法時，取距離最小、再取長度最接近 needle、再取最早結束的；重疊的片段只留一個。
    """
    n = len(haystack)
    prev = [(0, j) for j in range(n + 1)]          # (距離, 片段起點)
    for i, cn in enumerate(needle, 1):
        cur = [(i, 0)]
        for j in range(1, n + 1):
            sub = (prev[j - 1][0] + (cn != haystack[j - 1]), prev[j - 1][1])
            skip_needle = (prev[j][0] + 1, prev[j][1])        # needle 的字在畫面上漏掉了
            extra_hay = (cur[j - 1][0] + 1, cur[j - 1][1])     # 畫面上多認出一個字
            cur.append(min(sub, skip_needle, extra_hay, key=lambda c: c[0]))
        prev = cur
    candidates = sorted(
        (cost, abs(end - start - len(needle)), end, start)
        for end, (cost, start) in enumerate(prev) if cost <= max_errors and end > start
    )
    chosen: list[tuple[int, int]] = []
    for _cost, _length_diff, end, start in candidates:
        if all(end <= s or start >= e for s, e in chosen):
            chosen.append((start, end))
    return sorted(chosen)


def _matches(line: _Line, text: str, exact: bool, regex: bool, ignore_case: bool, fuzzy: bool | float = False):
    """在一行裡找出所有符合的片段，產生 (符合的文字, 範圍)。"""
    if regex and fuzzy:
        raise ValueError("regex 和 fuzzy 不能同時使用")
    if regex:
        # 保留空白（正規表示式裡可能有空白）。忽略大小寫交給 re.IGNORECASE，字串長度才不會改變
        flat = [(ch, i) for i, (ch, _box) in enumerate(line.chars)]
        haystack = "".join(ch for ch, _ in flat)
        flags = re.IGNORECASE if ignore_case else 0
        for m in re.finditer(text, haystack, flags):
            found = _span(line, flat, m.start(), m.end())
            if found:
                yield found
        return

    # 一般比對：去掉空白；忽略大小寫時，一個字可能變成多個字（例如 ß → ss），都對應回同一個位置
    flat = [(c, i) for i, (ch, box) in enumerate(line.chars) if box is not None
            for c in _normalize_char(ch, ignore_case) if not c.isspace()]
    haystack = "".join(c for c, _ in flat)
    needle = _normalize(text, ignore_case)
    if not needle:
        return
    errors = _allowed_errors(len(needle), fuzzy)
    if exact:
        if haystack == needle or (errors and _edit_distance(haystack, needle) <= errors):
            found = _span(line, flat, 0, len(flat))
            if found:
                yield found
        return
    if errors:
        for start, end in _fuzzy_find(haystack, needle, errors):
            found = _span(line, flat, start, end)
            if found:
                yield found
        return
    start = haystack.find(needle)
    while start >= 0:
        end = start + len(needle)
        found = _span(line, flat, start, end)
        if found:
            yield found
        start = haystack.find(needle, end)


def find_all_text(
    text: str,
    region: RegionLike | None = None,
    exact: bool = False,
    regex: bool = False,
    ignore_case: bool = False,
    min_score: float | None = None,
    source: np.ndarray | None = None,
    *,
    fuzzy: bool | float = False,
) -> list[TextResult]:
    """
    找出所有符合的文字，依閱讀順序回傳。參數同 find_text。

        for item in find_all_text("刪除", region=list_area):
            log("找到刪除按鈕：", item.center)
    """
    # 參數錯誤要馬上告訴使用者，不要等到畫面上剛好有文字時才出錯
    if regex and fuzzy:
        raise ValueError("regex 和 fuzzy 不能同時使用")
    _allowed_errors(1, fuzzy)
    threshold = _min_score(min_score)
    results = []
    for line in _recognize(region, source):
        if line.score < threshold:
            continue
        for matched, box in _matches(line, text, exact, regex, ignore_case, fuzzy):
            results.append(TextResult(matched, box, line.score, line.text))
    return results


def find_text(
    text: str,
    region: RegionLike | None = None,
    exact: bool = False,
    regex: bool = False,
    ignore_case: bool = False,
    min_score: float | None = None,
    source: np.ndarray | None = None,
    *,
    fuzzy: bool | float = False,
) -> TextResult | None:
    """
    在畫面上找文字，回傳第一個符合的結果（可以直接當座標用）；找不到回傳 None。

        pos = find_text("確定")
        if pos:
            click(pos)

    text：要找的文字。預設只要某一行「包含」這段文字就算找到。
    exact：整行文字要完全相同才算（例如只要「確定」，不要「確定刪除」）。
    regex：text 是正規表示式，例如 r"訂單 \\d+"，回傳的 text 是實際符合的內容。
    ignore_case：不分英文大小寫。
    fuzzy：允許認錯幾個字。True = 每 4 個字可以錯 1 個（「傳送訊息」也找得到被認成「傅送訊息」的字）；
           也可以給 0～1 的相似度，例如 0.6。2、3 個字的詞用 True 不會放寬（太容易找錯）。不能和 regex 一起用。
    繁體、簡體視為相同（config.ocr_variants）。其他參數同 ocr()。
    """
    found = find_all_text(text, region, exact, regex, ignore_case, min_score, source, fuzzy=fuzzy)
    return found[0] if found else None


def click_text(
    text: str,
    region: RegionLike | None = None,
    button: str = "left",
    clicks: int = 1,
    exact: bool = False,
    regex: bool = False,
    ignore_case: bool = False,
    min_score: float | None = None,
    *,
    fuzzy: bool | float = False,
) -> TextResult | None:
    """
    找到文字就點它的中心，回傳找到的結果；找不到時不點，回傳 None。

        if not click_text("下一步"):
            log("找不到「下一步」", level="error")
            stop()
    """
    from .mouse import click  # 延後匯入，避免模組互相引用

    found = find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy)
    if found is not None:
        click(found.center, button=button, clicks=clicks)
    return found


def wait_text(
    text: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: RegionLike | None = None,
    exact: bool = False,
    regex: bool = False,
    ignore_case: bool = False,
    min_score: float | None = None,
    *,
    fuzzy: bool | float = False,
) -> TextResult | None:
    """
    等待文字出現，回傳找到的結果；超過 timeout 秒仍未出現則回傳 None。

        if wait_text("下載完成", timeout=60, region=status_bar):
            log("好了")

    timeout 設為 0 或負數代表永遠等下去（直到出現或腳本被停止）。
    每次辨識都要時間，interval 是兩次辨識之間「額外」等待的秒數。
    """
    deadline = time.monotonic() + timeout if timeout > 0 else None
    while True:
        found = find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy)
        if found is not None:
            return found
        if deadline is not None and time.monotonic() >= deadline:
            return None
        runtime.sleep(interval)


def wait_text_gone(
    text: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: RegionLike | None = None,
    exact: bool = False,
    regex: bool = False,
    ignore_case: bool = False,
    min_score: float | None = None,
    *,
    fuzzy: bool | float = False,
) -> bool:
    """等待文字消失（例如「載入中」）。消失回傳 True，超時仍在則回傳 False。"""
    deadline = time.monotonic() + timeout if timeout > 0 else None
    while True:
        if find_text(text, region, exact, regex, ignore_case, min_score, fuzzy=fuzzy) is None:
            return True
        if deadline is not None and time.monotonic() >= deadline:
            return False
        runtime.sleep(interval)


# 數字：可以有負號、千分位逗號與小數點，例如 -1,234.5
# - 負號前面不能緊接文字或數字：「A-2026-007」裡的「-」是連字號，讀成 2026、7，不是 -2026、-7
# - 逗號只在「三位一組」時當千分位：「12,345」→ 12345；「1,2」→ 1 和 2
_NUMBER = re.compile(
    r"(?:(?<![\w.])-)?"                       # 負號（可有可無）
    r"(?:\d{1,3}(?:,\d{3})+|\d+)"              # 整數部分：千分位格式或一般數字
    r"(?:\.\d+)?"                              # 小數部分
)


def _parse_numbers(text: str) -> list[int | float]:
    """從一段文字裡抓出所有數字（規則見上方 _NUMBER 的說明），依出現順序回傳。"""
    normalized = unicodedata.normalize("NFKC", text)   # 全形數字「１２」也能讀
    numbers: list[int | float] = []
    for m in _NUMBER.finditer(normalized):
        raw = m.group(0).replace(",", "")
        numbers.append(float(raw) if "." in raw else int(raw))
    return numbers


def read_numbers(
    region: RegionLike | None = None,
    min_score: float | None = None,
    source: np.ndarray | None = None,
) -> list[int | float]:
    """
    讀出範圍內所有的數字，依閱讀順序回傳。整數回傳 int，有小數點的回傳 float。

        numbers = read_numbers(hp_area)          # 「87/100」→ [87, 100]
        if len(numbers) >= 2:
            hp, hp_max = numbers[:2]
    """
    return _parse_numbers(read_text(region, min_score, source))


def read_number(
    region: RegionLike | None = None,
    min_score: float | None = None,
    source: np.ndarray | None = None,
) -> int | float | None:
    """
    讀出範圍內的第一個數字；沒有數字時回傳 None。千分位逗號會自動去掉（「12,345」→ 12345）。

        gold = read_number((1700, 20, 120, 30))
        if gold is not None and gold >= 1000:
            log("錢夠了")
    """
    numbers = read_numbers(region, min_score, source)
    return numbers[0] if numbers else None
