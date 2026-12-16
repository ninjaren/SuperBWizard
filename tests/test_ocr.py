"""
文字辨識（bw.text_ocr）的測試。

- 純邏輯：數字解析、文字比對與範圍換算、閱讀順序、TextResult 當座標用（不需要引擎）；
- 引擎：用 Pillow 畫出含中文的圖片，透過 source 參數辨識（不需要螢幕）；
- 腳本行程：在腳本裡使用 OCR，不能有引擎自己的雜訊輸出，等待中也要能立刻停止；
- 桌面：在真的記事本上找字、點字（標記 desktop）。
"""

import textwrap
import time
from pathlib import Path

import numpy as np
import pytest

from bw import Point, Region, text_ocr
from bw.text_ocr import TextResult, _build_chars, _Line, _matches, _parse_numbers, _reading_order

FONT = Path(r"C:\Windows\Fonts\msjh.ttc")   # 微軟正黑體（繁體中文 Windows 內建）


# ---------------------------------------------------------------------------
# 純邏輯
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("HP 87/100 金幣 12,345", [87, 100, 12345]),
    ("A-20261215-007", [20261215, 7]),          # 連字號不是負號
    ("溫度:-3.5 度", [-3.5]),
    ("(-8)", [-8]),
    ("１２３", [123]),                           # 全形數字
    ("1,2,3", [1, 2, 3]),                       # 不是三位一組，不當千分位
    ("價格 1,234.50 元", [1234.5]),
    ("沒有數字", []),
])
def test_parse_numbers(text, expected):
    assert _parse_numbers(text) == expected


def _line(text: str, left: int = 100, top: int = 50, char_width: int = 10, height: int = 20) -> _Line:
    """做一行假的辨識結果：每個非空白字元寬 char_width，空白也佔一格寬。"""
    boxes, x = [], left
    for ch in text:
        if not ch.isspace():
            boxes.append(Region(x, top, char_width, height))
        x += char_width
    region = Region(left, top, x - left, height)
    return _Line(text, 0.99, region, _build_chars(text, boxes, region))


def test_match_returns_position_of_the_matched_part():
    """找到的範圍是符合的那幾個字，不是整行。"""
    line = _line("請按確定繼續")
    [(text, box)] = list(_matches(line, "確定", exact=False, regex=False, ignore_case=False))
    assert text == "確定"
    assert box == Region(120, 50, 20, 20)        # 第 3、4 個字，不是整行


def test_match_ignores_spaces_and_width_and_keeps_original_text():
    """比對時忽略空白與全形半形（指定時也忽略大小寫），但回傳原本的文字。"""
    line = _line("Hello World")
    [(text, box)] = list(_matches(line, "ｈｅｌｌｏｗｏｒｌｄ", exact=False, regex=False, ignore_case=True))
    assert text == "Hello World"                 # 回傳原本的文字（含空白與大小寫）
    assert box == Region(100, 50, 110, 20)
    assert list(_matches(line, "helloworld", exact=False, regex=False, ignore_case=False)) == []


def test_match_exact_and_multiple():
    """一行裡出現多次都找得到；exact 要整行完全相同。"""
    line = _line("確定 確定刪除")
    assert len(list(_matches(line, "確定", False, False, False))) == 2
    assert list(_matches(line, "確定", True, False, False)) == []
    assert [t for t, _ in _matches(_line("確定"), "確定", True, False, False)] == ["確定"]


def test_match_regex_keeps_spaces():
    """正規表示式比對原本的文字（保留空白），範圍正確。"""
    line = _line("訂單 A-1234 已出貨")
    [(text, box)] = list(_matches(line, r"A-\d+", exact=False, regex=True, ignore_case=False))
    assert text == "A-1234"
    assert box.left == 130 and box.width == 60
    assert [t for t, _ in _matches(line, r"訂單 \S+", False, True, False)] == ["訂單 A-1234"]


def test_proportional_boxes_when_char_boxes_missing():
    """沒有逐字範圍時，依字寬比例估計每個字的位置（中文算 2、英文算 1）。"""
    region = Region(0, 0, 60, 20)
    chars = _build_chars("確定OK", [], region)   # 沒有逐字範圍：依寬度比例估計（中文算 2、英文算 1）
    assert [c for c, _ in chars] == ["確", "定", "O", "K"]
    assert [b.left for _, b in chars] == [0, 20, 40, 50]


def test_reading_order_rows_then_columns():
    """閱讀順序：先分行（上下），同一行再由左到右。"""
    a = _line("右上", left=300, top=10)
    b = _line("左上", left=10, top=12)
    c = _line("下面", left=10, top=60)
    assert [ln.text for ln in _reading_order([c, a, b])] == ["左上", "右上", "下面"]


def test_text_result_works_as_point():
    """找字的結果可以直接當座標用（拆成 x, y、傳給 click）。"""
    from bw.mouse import _resolve_point

    result = TextResult("確定", Region(100, 200, 40, 20), 0.98, "確定")
    assert result.center == Point(120, 210)
    x, y = result
    assert (x, y) == (120, 210)
    assert _resolve_point(result, None) == Point(120, 210)     # click(result) 用的就是這個


# ---------------------------------------------------------------------------
# 引擎（用畫出來的圖片，不需要螢幕）
# ---------------------------------------------------------------------------
def _render(lines: list[tuple[str, int, int]], size=(520, 160), font_size=22) -> np.ndarray:
    """用 Pillow 畫出文字，回傳 BGR 圖片。lines 是 [(文字, x, y)]。"""
    from PIL import Image, ImageDraw, ImageFont

    if not FONT.exists():
        pytest.skip("找不到微軟正黑體，無法畫中文測試圖片")
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(FONT), font_size)
    for text, x, y in lines:
        draw.text((x, y), text, fill="black", font=font)
    return np.asarray(img)[:, :, ::-1].copy()


@pytest.fixture(scope="module")
def sample():
    """三行測試文字的圖片：中文句子、訂單編號、數字。"""
    return _render([
        ("請按確定繼續，或按取消離開", 10, 10),
        ("訂單編號 A-20261215-007", 10, 55),
        ("血量 87/100  金幣 12,345", 10, 100),
    ])


def test_engine_read_text(sample):
    """真的辨識：read_text 依閱讀順序讀出每一行。"""
    text = text_ocr.read_text(source=sample)
    lines = text.splitlines()
    assert lines[0] == "請按確定繼續，或按取消離開"
    assert lines[1].replace(" ", "") == "訂單編號A-20261215-007"
    assert lines[2].replace(" ", "") == "血量87/100金幣12,345"


def test_engine_find_text_position(sample):
    """真的辨識：find_text 找到的位置正確，也支援正規表示式；找不到回傳 None。"""
    found = text_ocr.find_text("確定", source=sample)
    assert found is not None and found.text == "確定"
    # 「確定」是第 3、4 個字，字型 22 像素：中心大約在 x = 10 + 22 * 3 = 76，y 約 22
    assert 64 <= found.x <= 88 and 12 <= found.y <= 32
    assert text_ocr.find_text("取消", source=sample).x > found.x
    assert text_ocr.find_text("不存在的文字", source=sample) is None
    assert text_ocr.find_text(r"A-\d+-\d+", regex=True, source=sample).text == "A-20261215-007"


def test_engine_region_offsets_results(sample):
    """指定範圍時只看範圍裡的文字，但座標仍然是整張圖的座標；read_numbers 讀出數字。"""
    region = (0, 90, 520, 50)                    # 只看第三行
    assert text_ocr.find_text("確定", region, source=sample) is None
    found = text_ocr.find_text("金幣", region, source=sample)
    assert found is not None and found.y > 90    # 座標是整張圖片的座標，不是範圍內的座標
    assert text_ocr.read_numbers(region, source=sample) == [87, 100, 12345]


def test_engine_empty_image():
    """空白圖片：沒有結果、空字串、None，不會出錯。"""
    blank = np.full((60, 200, 3), 255, np.uint8)
    assert text_ocr.ocr(source=blank) == []
    assert text_ocr.read_text(source=blank) == ""
    assert text_ocr.read_number(source=blank) is None


# ---------------------------------------------------------------------------
# 腳本行程
# ---------------------------------------------------------------------------
def _run_script(tmp_path, code: str):
    from bwapp.runner import ScriptRunner

    folder = tmp_path / "ocr_script"
    folder.mkdir(exist_ok=True)
    path = folder / "main.py"
    path.write_text(textwrap.dedent(code), encoding="utf-8")
    messages = []
    runner = ScriptRunner(path, on_message=messages.append)
    runner.start()
    return runner, messages


def test_ocr_in_script_has_no_engine_noise(tmp_path):
    """引擎自己的訊息（例如「沒有偵測到文字」警告）不能出現在使用者的日誌裡。"""
    runner, messages = _run_script(tmp_path, """
        from bw import *
        import numpy as np
        blank = np.full((60, 200, 3), 255, np.uint8)
        log("結果", repr(read_text(source=blank)))
    """)
    assert runner.wait(60) == "finished"
    logs = [m.data for m in messages if m.kind == "log"]
    assert logs == [("info", "結果 ''")], logs


@pytest.mark.desktop
def test_wait_text_can_be_stopped(tmp_path):
    """wait_text 一直等的時候按停止，要在幾秒內結束。"""
    runner, messages = _run_script(tmp_path, """
        from bw import *
        log("開始等")
        wait_text("這段文字不會出現", timeout=0, region=(0, 0, 200, 40))
    """)
    deadline = time.monotonic() + 60
    while not any(m.kind == "log" for m in messages) and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(2.0)                               # 讓它真的進入辨識迴圈（包含載入模型）
    start = time.monotonic()
    assert runner.stop() == "stopped"
    assert time.monotonic() - start < 3.0


# ---------------------------------------------------------------------------
# 桌面：真的記事本
# ---------------------------------------------------------------------------
@pytest.mark.desktop
def test_find_and_click_text_in_notepad():
    import subprocess

    from bw import Window

    proc = subprocess.Popen(["notepad.exe"])
    try:
        w = Window.wait(pid=proc.pid, timeout=10)
        assert w is not None
        edit = w.find_child(class_name="Edit")
        if edit is None:
            pytest.skip("Windows 11 新版記事本沒有 Edit 控制項")
        w.move_to(100, 100)
        w.resize(800, 400)
        edit.set_text("確定、取消、儲存檔案")
        time.sleep(0.5)
        # 背景：被遮住也能讀；點「儲存」的中心，游標會停在「儲」和「存」之間
        assert w.read_text().splitlines()[0] == "確定、取消、儲存檔案"
        found = w.click_text("儲存")
        assert found is not None and found.text == "儲存"
        time.sleep(0.3)
        w.type_text("Y")
        deadline = time.monotonic() + 3
        while edit.text != "確定、取消、儲Y存檔案" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert edit.text == "確定、取消、儲Y存檔案"
    finally:
        proc.kill()
        proc.wait(5)
