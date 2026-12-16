"""
抓取工具的文字辨識（bwapp.gui.text_pick 與 picker 的文字相關功能）的測試。

- 純邏輯：一行切成段、找出游標底下的那一段、產生的程式碼；
- 引擎：用 Pillow 畫出來的圖片辨識，座標要換算成螢幕座標；
- 對話框：框選讀文字、抓座標的結果對話框在背景辨識完成後，要列出文字並產生 click_text 等程式碼。
"""

import ast
import builtins
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtTest import QTest
from test_ocr import _line, _render

import bw
from bw.geometry import Point, Region
from bwapp import text_spot
from bwapp.gui.app import create_app
from bwapp.gui.picker import PickResult, PickResultDialog, WindowInfo, build_snippets
from bwapp.gui.snippets import SNIPPETS
from bwapp.text_spot import TextLine


@pytest.fixture(scope="module")
def app():
    return create_app(["test"])


def _wait_until(condition, timeout=20.0):
    """一邊處理 Qt 事件一邊等待（背景辨識的結果要靠事件迴圈送達）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("等待逾時")


# ---------------------------------------------------------------------------
# 切段與游標底下的文字
# ---------------------------------------------------------------------------
def test_segments_split_on_spaces_and_punctuation():
    # _line：每個字 10 像素寬，從 x=100 開始；空白也佔一格
    segments = text_spot._segments(_line("確定、取消 Save As"))
    assert [t for t, _ in segments] == ["確定", "取消", "Save", "As"]
    assert segments[1][1] == Region(130, 50, 20, 20)     # 「取消」是第 4、5 個字


def test_segments_keep_numbers_together():
    assert [t for t, _ in text_spot._segments(_line("金幣 12,345、時間 12:30，HP 87/100"))] == [
        "金幣", "12,345", "時間", "12:30", "HP", "87/100"]


def test_text_at_prefers_the_line_that_really_contains_the_point():
    """上下兩行的範圍很接近時，選真的包含 p 的那一行；都不包含時選垂直中心比較近的。"""
    # 上下兩行的範圍只差幾個像素：放寬 margin 後兩行都包含 p，要選真的包含 p 的那一行
    upper = _text_line("確定、取消", top=50)          # y 50～69
    lower = _text_line("金幣", top=72)                # y 72～91，比較短（面積比較小）
    assert text_spot.text_at([upper, lower], Point(105, 69))[0] == "確定"
    assert text_spot.text_at([upper, lower], Point(105, 72))[0] == "金幣"
    # 兩行之間的空隙（兩行都只有放寬後才包含 p）：取垂直中心比較近的
    lower = _text_line("金幣", top=74)                # y 74～93，中心 84
    assert text_spot.text_at([upper, lower], Point(105, 71))[0] == "確定"   # 離 60 是 11、離 84 是 13
    assert text_spot.text_at([upper, lower], Point(105, 73))[0] == "金幣"


def test_segments_keep_original_full_width_text():
    """切段時保留原本的寫法（全形字、連字），後面的字的範圍也對得上。"""
    # 全形字正規化後是一個字元；ﬁ（連字）正規化後變成兩個字元，後面的字的範圍不能錯位
    segments = text_spot._segments(_line("ＯＫ ﬁle 下一步"))
    assert [t for t, _ in segments] == ["ＯＫ", "ﬁle", "下一步"]
    assert segments[2][1] == Region(170, 50, 30, 20)


def _text_line(text: str, left=100, top=50) -> TextLine:
    raw = _line(text, left, top)
    return TextLine(raw.text, raw.region, raw.score, text_spot._segments(raw))


def test_text_at_picks_the_segment_under_the_point():
    """從一行裡挑出游標底下（或最近）的那一段；旁邊沒有文字時回傳 None。"""
    lines = [_text_line("確定、取消"), _text_line("另一行", top=90)]
    assert text_spot.text_at(lines, Point(105, 60))[0] == "確定"
    assert text_spot.text_at(lines, Point(145, 60))[0] == "取消"
    assert text_spot.text_at(lines, Point(127, 60))[0] == "取消"   # 指在「、」靠右：取最近的一段
    assert text_spot.text_at(lines, Point(122, 60))[0] == "確定"   # 指在「、」靠左
    assert text_spot.text_at(lines, Point(110, 100))[0] == "另一行"
    assert text_spot.text_at(lines, Point(400, 60)) is None         # 旁邊沒有文字
    assert text_spot.text_at([], Point(0, 0)) is None


def test_has_numbers():
    assert text_spot.has_numbers([_text_line("金幣 1,200")])
    assert not text_spot.has_numbers([_text_line("確定")])


# ---------------------------------------------------------------------------
# 產生的程式碼
# ---------------------------------------------------------------------------
WIN = WindowInfo(1, "記事本", "Notepad", "notepad.exe", Point(100, 50), (800, 600))


def _all_parse(snippets):
    for s in snippets:
        ast.parse(s.code)


def test_point_snippets_with_text_come_first():
    """抓座標時游標底下有文字：click_text 的程式碼排最前面（引號有跳脫），座標的程式碼也還在。"""
    point = PickResult("point", Point(130, 70), (0, 0, 0), WIN)
    snippets = build_snippets(point, text='按"這裡"', text_region=Region(120, 60, 40, 20))
    codes = [s.code for s in snippets]
    assert codes[0] == 'click_text("按\\"這裡\\"")'                      # 引號要跳脫
    assert 'click_text("按\\"這裡\\"", region=(20, 30, 240, 80))' in codes  # 往外擴 100、30
    assert 'w.click_text("按\\"這裡\\"")' in codes
    assert "click(130, 70)" in codes                                       # 座標的程式碼還在
    _all_parse(snippets)
    # 沒有文字時就和原本一樣
    assert build_snippets(point)[0].code == "click(130, 70)"


def test_text_mode_snippets():
    """框選讀文字：讀文字、讀數字、點文字的程式碼，以及視窗內座標的版本。"""
    result = PickResult("text", Point(150, 100), (0, 0, 0), WIN,
                        region=Region(150, 100, 200, 40), image=np.zeros((40, 200, 3), np.uint8))
    codes = [s.code for s in build_snippets(result, text="完成", has_number=True)]
    assert codes[0] == "text = read_text((150, 100, 200, 40))\nlog(text)"
    assert any(c.startswith("number = read_number((150, 100, 200, 40))") for c in codes)
    assert 'click_text("完成", region=(150, 100, 200, 40))' in codes
    assert "text = w.read_text((50, 50, 200, 40))\nlog(text)" in codes     # 視窗內座標
    assert 'w.click_text("完成", region=(50, 50, 200, 40))' in codes
    _all_parse(build_snippets(result, text="完成", has_number=True))
    # 沒有文字、沒有數字：只有讀文字與範圍
    codes = [s.code for s in build_snippets(result)]
    assert not any("click_text" in c or "read_number" in c for c in codes)


def test_to_client_clips_to_the_client_area():
    """螢幕範圍換成視窗內座標時，裁到內容區裡；完全在外面時回傳 None。"""
    result = PickResult("text", Point(0, 0), (0, 0, 0), WIN)
    assert result.to_client(Region(80, 40, 100, 30)) == Region(0, 0, 80, 20)
    assert result.to_client(Region(0, 0, 50, 50)) is None                  # 完全在視窗外


def test_context_region_is_clipped_to_the_window():
    """抓座標時辨識的附近範圍：在內容區就裁到內容區，在標題列就裁到整個視窗，沒有視窗時不裁。"""
    from bwapp.gui.picker import context_region

    win = WindowInfo(1, "記事本", "Notepad", "notepad.exe", Point(100, 50), (800, 600), Region(92, 20, 816, 638))
    # 在內容區裡：裁到內容區（左邊、上面超出的部分去掉）
    assert context_region(Point(130, 70), win, (900, 120)) == Region(100, 50, 480, 80)
    # 在標題列上：裁到整個視窗
    assert context_region(Point(130, 30), win, (900, 120)) == Region(92, 20, 488, 70)
    # 沒有視窗、桌面：不裁
    assert context_region(Point(130, 70), None, (900, 120)) == Region(-320, 10, 900, 120)
    desktop = WindowInfo(2, "", "Progman", "explorer.exe", Point(0, 0), (1920, 1080), Region(0, 0, 1920, 1080))
    assert context_region(Point(130, 70), desktop, (900, 120)) == Region(-320, 10, 900, 120)


def test_insert_menu_snippets_parse_and_use_known_names():
    """「插入指令」選單的每段程式碼都能解析，用到的名稱都有定義。"""
    known = set(bw.__all__) | set(dir(builtins)) | {"w"}   # w：前面用 Window.find 找到的視窗
    for _category, items in SNIPPETS:
        for label, code in items:
            tree = ast.parse(code)
            assigned = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            assigned |= {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    assert node.id in known | assigned, f"{label}：{node.id}"


# ---------------------------------------------------------------------------
# 引擎與對話框
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def sample():
    return _render([
        ("確定、取消", 10, 10),
        ("金幣 12,345", 10, 55),
    ], size=(300, 100))


def test_recognize_returns_screen_coordinates(sample):
    """真的辨識：結果是螢幕座標，每行切成段，text_at 找得到游標底下的那段。"""
    lines = text_spot.recognize(sample, Point(1000, 500))
    assert [line.text.replace(" ", "") for line in lines] == ["確定、取消", "金幣12,345"]
    first = lines[0]
    assert first.region.left >= 1000 and first.region.top >= 500
    assert [t for t, _ in first.words] == ["確定", "取消"]
    # 點在「取消」上（大約在第 4～5 個字，字型 22 像素）
    text, region = text_spot.text_at(lines, Point(1000 + 10 + 22 * 4, 500 + 22))
    assert text == "取消" and region.left > 1000 + 10 + 22 * 2


def test_text_dialog_lists_lines_and_builds_snippets(app, sample):
    """框選讀文字的結果對話框：列出辨識的每一行，預設第一行，並產生讀數字等程式碼。"""
    result = PickResult("text", Point(1000, 500), (255, 255, 255), None,
                        region=Region(1000, 500, 300, 100), image=sample)
    dialog = PickResultDialog(result, None)
    _wait_until(lambda: dialog.lines)
    assert dialog.ocr_text.toPlainText().splitlines()[0] == "確定、取消"
    assert dialog.text_edit.text() == "確定、取消"                        # 預設是第一行
    assert dialog.copy_text_button.isEnabled()
    codes = [dialog.snippet_list.item(i).data(256).code for i in range(dialog.snippet_list.count())]
    assert any(c.startswith("number = read_number((1000, 500, 300, 100))") for c in codes)
    # 在辨識結果點第二行：那一行變成要找的文字
    from PySide6.QtGui import QTextCursor
    cursor = dialog.ocr_text.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.Down)
    dialog.ocr_text.setTextCursor(cursor)
    assert dialog.text_edit.text().replace(" ", "") == "金幣12,345"
    # 改要找的文字，程式碼跟著變
    dialog.text_edit.setText("取消")
    codes = [dialog.snippet_list.item(i).data(256).code for i in range(dialog.snippet_list.count())]
    assert 'click_text("取消", region=(1000, 500, 300, 100))' in codes
    dialog.close()


def test_point_dialog_finds_text_under_cursor(app, sample):
    """抓座標的結果對話框：找到游標底下的文字，第一段程式碼是 click_text。"""
    # 截圖 sample 的左上角在螢幕 (1000, 500)，點在「確定」上
    result = PickResult("point", Point(1000 + 10 + 22, 500 + 22), (0, 0, 0), None,
                        context_image=sample, context_region=Region(1000, 500, 300, 100))
    dialog = PickResultDialog(result, None)
    _wait_until(lambda: dialog.lines)
    assert dialog.text_edit.text() == "確定"
    first = dialog.snippet_list.item(0).data(256).code
    assert first == 'click_text("確定")'
    codes = [dialog.snippet_list.item(i).data(256).code for i in range(dialog.snippet_list.count())]
    assert any(c.startswith('click_text("確定", region=') for c in codes)
    # 使用者改成完全不同的文字：原本的範圍不再適用，不產生「只在附近找」
    dialog.text_edit.setText("別的字")
    codes = [dialog.snippet_list.item(i).data(256).code for i in range(dialog.snippet_list.count())]
    assert 'click_text("別的字")' in codes and not any("region=" in c and "click_text" in c for c in codes)
    dialog.close()


def test_point_dialog_without_text(app):
    """游標底下沒有文字時，說明沒有辨識到，第一段程式碼是座標點擊。"""
    blank = np.full((100, 300, 3), 255, np.uint8)
    result = PickResult("point", Point(50, 50), (255, 255, 255), None,
                        context_image=blank, context_region=Region(0, 0, 300, 100))
    dialog = PickResultDialog(result, None)
    _wait_until(lambda: "沒有" in dialog.ocr_status.text())
    assert dialog.snippet_list.item(0).data(256).code == "click(50, 50)"
    dialog.close()


def test_picker_text_mode_start_and_cancel(app):
    """框選讀文字模式可以開始（是拖曳模式）與取消。"""
    from bwapp.gui.picker import ScreenPicker

    results = []
    picker = ScreenPicker()
    picker.finished.connect(results.append)
    picker.start("text")
    assert picker.active and picker.drag_mode
    picker.cancel()
    assert results == [None] and not picker.active
