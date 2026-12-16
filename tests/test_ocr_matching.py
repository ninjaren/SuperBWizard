"""
文字辨識的繁簡通用與模糊比對測試。

- 繁簡對照表（bw._hanzi）：轉換正確、長度不變、繁簡通用的字不會被改掉；
- 比對：繁體也找得到被認成簡體的字、可以關閉；辨識結果依 config.ocr_convert 統一成繁體或簡體；
- 模糊比對：允許認錯幾個字、2～3 個字的詞不放寬、參數錯誤時馬上出錯。
"""

import numpy as np
import pytest
from test_ocr import _line, _render

from bw import _hanzi, config, text_ocr
from bw.text_ocr import _convert_output, _edit_distance, _fuzzy_find, _matches


# ---------------------------------------------------------------------------
# 繁簡對照表
# ---------------------------------------------------------------------------
def test_fold_makes_traditional_and_simplified_equal():
    for trad, simp in [("下載完成", "下载完成"), ("新增項目", "新增项目"), ("取消訂單", "取消订单"),
                       ("後面", "后面"), ("設定與隱私權", "设定与隐私权")]:
        assert _hanzi.fold(trad) == _hanzi.fold(simp)
    assert _hanzi.fold("Hello 12") == "Hello 12"


def test_to_traditional_only_changes_non_traditional_characters():
    """簡轉繁只改「不是繁體」的字，繁體裡也正確的字（台、里、後、只）不改。"""
    assert _hanzi.to_traditional("下载完成") == "下載完成"
    assert _hanzi.to_traditional("取消訂单") == "取消訂單"          # 繁簡混在一起（辨識常常這樣）
    assert _hanzi.to_traditional("设定与隐私权") == "設定與隱私權"
    # 繁體中文裡也是正確的字，不能改掉（Windows 的轉換會把「台」改成「臺」、「里」改成「裏」）
    assert _hanzi.to_traditional("台灣 里長 後面 只有") == "台灣 里長 後面 只有"


def test_to_simplified_only_changes_non_simplified_characters():
    assert _hanzi.to_simplified("檔案 臺灣") == "档案 台湾"
    assert _hanzi.to_simplified("只有 干杯") == "只有 干杯"


def test_tables_never_change_length():
    """所有轉換都是一個字換一個字，長度不變（範圍才對得上）。"""
    chars = "".join(chr(c) for c in range(0x4E00, 0xA000))
    for convert in (_hanzi.fold, _hanzi.to_traditional, _hanzi.to_simplified):
        assert len(convert(chars)) == len(chars)


def test_system_preference_is_a_known_value():
    assert _hanzi.system_preference() in ("traditional", "simplified", None)


# ---------------------------------------------------------------------------
# 比對與輸出轉換
# ---------------------------------------------------------------------------
def test_variants_match_and_can_be_disabled(monkeypatch):
    line = _line("下载完成")
    [(text, _box)] = list(_matches(line, "下載", False, False, False))
    assert text == "下载"                                            # 回傳畫面上的原字
    assert list(_matches(_line("新增項目"), "新增项目", True, False, False))   # 反過來也可以，exact 也可以
    monkeypatch.setattr(config, "ocr_variants", False)
    assert list(_matches(line, "下載", False, False, False)) == []


def test_convert_output_modes(monkeypatch):
    """config.ocr_convert 的各種設定：繁體、簡體、不轉、依系統語言；不認識的值丟出 ValueError。"""
    cases = [("traditional", "下載完成"), ("simplified", "下载完成"), (None, "下载完成"), ("none", "下载完成")]
    for mode, expected in cases:
        monkeypatch.setattr(config, "ocr_convert", mode)
        assert _convert_output("下载完成") == expected
    monkeypatch.setattr(config, "ocr_convert", "auto")
    preference = _hanzi.system_preference()
    assert _convert_output("下载完成") == ("下载完成" if preference != "traditional" else "下載完成")
    monkeypatch.setattr(config, "ocr_convert", "big5")
    with pytest.raises(ValueError, match="ocr_convert"):
        _convert_output("下载")


def test_engine_with_conversion(monkeypatch):
    """真的辨識：設成繁體時輸出繁體；找字時繁簡都找得到。"""
    # 14 像素的「下載完成」：模型常常認成「下载完成」
    img = _render([("下載完成", 10, 10), ("新增項目", 10, 40)], size=(200, 70), font_size=14)
    monkeypatch.setattr(config, "ocr_convert", "traditional")
    assert text_ocr.read_text(source=img).splitlines() == ["下載完成", "新增項目"]
    monkeypatch.setattr(config, "ocr_convert", None)
    # 不管模型認成繁體或簡體，都找得到
    assert text_ocr.find_text("下載", source=img) is not None
    assert text_ocr.find_text("下载", source=img) is not None


# ---------------------------------------------------------------------------
# 模糊比對
# ---------------------------------------------------------------------------
def test_edit_distance():
    assert _edit_distance("傳送訊息", "傅送訊息") == 1
    assert _edit_distance("傳送訊息", "送訊息") == 1
    assert _edit_distance("abc", "abc") == 0


def test_fuzzy_find_picks_whole_words():
    """模糊比對找出差一個字的詞，選長度最接近的那段。"""
    assert _fuzzy_find("傅送訊息完成", "傳送訊息", 1) == [(0, 4)]
    assert _fuzzy_find("請按傳送訊息或傳送訊思", "傳送訊息", 1) == [(2, 6), (7, 11)]   # 取長度最接近的
    assert _fuzzy_find("完全不一樣", "傳送訊息", 1) == []


def test_fuzzy_matching_rules():
    """模糊比對的規則：fuzzy=True 時短詞不放寬，自己給相似度才放寬；可以和 exact 一起用。"""
    line = _line("請按傅送訊息")
    assert list(_matches(line, "傳送訊息", False, False, False)) == []
    [(text, box)] = list(_matches(line, "傳送訊息", False, False, False, fuzzy=True))
    assert text == "傅送訊息" and box.left == 120                     # 第 3 個字開始
    # 2、3 個字的詞：True 不放寬（「確認」不會找到「確定」）
    assert list(_matches(_line("確定"), "確認", False, False, False, fuzzy=True)) == []
    # 自己給相似度就可以放寬
    assert list(_matches(_line("確定"), "確認", False, False, False, fuzzy=0.5))
    # exact + fuzzy：整行差不多就算
    assert list(_matches(_line("傅送訊息"), "傳送訊息", True, False, False, fuzzy=True))
    assert list(_matches(_line("傅送訊息OK"), "傳送訊息", True, False, False, fuzzy=True)) == []


def test_fuzzy_argument_errors_are_immediate():
    """fuzzy 的參數錯誤（和 regex 一起用、超出範圍）馬上丟出，不用等到有文字。"""
    blank = np.full((40, 100, 3), 255, np.uint8)       # 沒有文字也要馬上出錯
    with pytest.raises(ValueError, match="regex"):
        text_ocr.find_text("a+", regex=True, fuzzy=True, source=blank)
    with pytest.raises(ValueError, match="fuzzy"):
        text_ocr.find_text("傳送訊息", fuzzy=1.5, source=blank)


def test_fuzzy_with_engine():
    """真的辨識：要找的字差一個字時，加上 fuzzy 才找得到。"""
    img = _render([("請按傳送訊息", 10, 10)], size=(260, 50))
    # 模擬辨識錯一個字：找「傳送訊思」
    assert text_ocr.find_text("傳送訊思", source=img) is None
    found = text_ocr.find_text("傳送訊思", source=img, fuzzy=True)
    assert found is not None and found.text == "傳送訊息"
