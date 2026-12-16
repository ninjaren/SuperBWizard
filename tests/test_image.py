"""找圖找色的測試（使用人工產生的圖片，不需要真的螢幕）。"""

import numpy as np
import pytest

import bw
from bw import Point, find_all_colors, find_all_images, find_color, find_image, image_similarity
from bw.geometry import to_rgb
from bw.screen import load_image, save_image


@pytest.fixture
def scene():
    """產生一張隨機雜訊背景圖，並在兩個位置貼上同一個樣板。"""
    rng = np.random.default_rng(42)
    hay = rng.integers(0, 256, size=(300, 400, 3), dtype=np.uint8)
    template = rng.integers(0, 256, size=(20, 30, 3), dtype=np.uint8)
    hay[50:70, 100:130] = template      # 左上角 (100, 50)
    hay[200:220, 300:330] = template    # 左上角 (300, 200)
    return hay, template


def test_find_image_returns_center(scene):
    """find_image 回傳找到的位置的中心點。"""
    hay, template = scene
    pos = find_image(template, source=hay)
    # 回傳的是中心點：左上角 + 樣板寬高的一半
    assert pos in (Point(115, 60), Point(315, 210))


def test_find_image_with_region_offsets_coordinates(scene):
    """指定範圍找圖時，回傳的座標仍然相對於整張圖。"""
    hay, template = scene
    # 只在右下半部找，座標仍然是相對於整張圖
    pos = find_image(template, region=(200, 150, 200, 150), source=hay)
    assert pos == Point(315, 210)


def test_find_all_images(scene):
    """find_all_images 找出所有出現的位置。"""
    hay, template = scene
    found = find_all_images(template, source=hay)
    assert sorted(found) == [Point(115, 60), Point(315, 210)]


def test_find_image_not_found():
    """找不到時回傳 None，相似度也很低。"""
    rng = np.random.default_rng(1)
    hay = rng.integers(0, 256, size=(100, 100, 3), dtype=np.uint8)
    other = rng.integers(0, 256, size=(10, 10, 3), dtype=np.uint8)
    assert find_image(other, source=hay) is None
    assert image_similarity(other, source=hay) < 0.9


def test_template_larger_than_source():
    """樣板比來源圖還大：回傳 None，不會出錯。"""
    hay = np.zeros((10, 10, 3), dtype=np.uint8)
    big = np.zeros((20, 20, 3), dtype=np.uint8)
    assert find_image(big, source=hay) is None


def test_find_color_with_tolerance():
    """找顏色：完全相同才找得到，加上容許誤差後接近的顏色也算；find_all_colors 依序列出。"""
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    img[10, 20] = (5, 0, 250)   # BGR：接近紅色
    assert find_color("#FF0000", source=img) is None
    assert find_color("#FF0000", source=img, tolerance=10) == Point(20, 10)
    assert find_all_colors((0, 0, 0), source=img, max_results=3) == [Point(0, 0), Point(1, 0), Point(2, 0)]


def test_to_rgb():
    """顏色寫法轉換：#RRGGBB、tuple；格式錯誤丟出 ValueError。"""
    assert to_rgb("#0A0B0C") == (10, 11, 12)
    assert to_rgb((1, 2, 3)) == (1, 2, 3)
    with pytest.raises(ValueError):
        to_rgb("#123")


def test_save_and_load_unicode_path(tmp_path, scene):
    """中文路徑的圖片可以存檔、讀取，也能直接用路徑找圖。"""
    # OpenCV 原生的 imread/imwrite 不支援中文路徑，bw 的版本必須可以
    _, template = scene
    path = tmp_path / "中文資料夾" / "樣板.png"
    save_image(template, path)
    loaded = load_image(path)
    assert np.array_equal(loaded, template)
    # 也可以直接用路徑找圖
    hay = np.zeros((100, 100, 3), dtype=np.uint8)
    hay[10:30, 40:70] = template
    assert find_image(path, source=hay) == Point(55, 20)


def test_flat_template_compares_actual_color():
    """純色樣板不能因為「沒有明暗變化」就跟任何地方都算相符。"""
    rng = np.random.default_rng(1)
    noise = rng.integers(0, 255, (120, 120, 3), dtype=np.uint8)
    red = np.zeros((10, 10, 3), np.uint8)
    red[:] = (0, 0, 255)
    assert bw.find_image(red, source=noise) is None              # 雜訊裡沒有整塊紅色

    scene = noise.copy()
    scene[30:50, 60:90] = (0, 0, 255)                             # 放一塊紅色
    pos = bw.find_image(red, source=scene)
    assert pos is not None and 60 <= pos.x < 90 and 30 <= pos.y < 50

    white = np.full((20, 20, 3), 255, np.uint8)
    gray = np.full((20, 20, 3), 128, np.uint8)
    assert bw.image_similarity(white, source=white.copy()) == pytest.approx(1.0)
    assert bw.image_similarity(white, source=gray) == pytest.approx(1 - 127 / 255, abs=1e-3)
    assert bw.image_similarity(white, source=gray, grayscale=True) == pytest.approx(1 - 127 / 255, abs=1e-3)
    black = np.zeros((20, 20, 3), np.uint8)
    assert bw.image_similarity(black, source=black.copy()) == pytest.approx(1.0)   # 黑對黑不會變成 NaN
