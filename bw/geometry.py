"""bw 共用的資料型別。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple


class Point(NamedTuple):
    """
    一個座標點。因為是 NamedTuple，可以當成 (x, y) 使用：

        pos = find_image("ok.png")
        click(pos)          # 直接傳入
        x, y = pos          # 拆開
        click(pos.offset(10, 0))   # 往右偏移 10 像素再點
    """

    x: int
    y: int

    def offset(self, dx: int = 0, dy: int = 0) -> Point:
        """回傳偏移後的新座標。"""
        return Point(self.x + dx, self.y + dy)


class Region(NamedTuple):
    """
    一個矩形區域：左上角 (left, top) 加上寬高。
    所有接受 region 參數的函式也接受一般的 tuple (left, top, width, height)。
    """

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        """右邊界（不含）：left + width。"""
        return self.left + self.width

    @property
    def bottom(self) -> int:
        """下邊界（不含）：top + height。"""
        return self.top + self.height

    @property
    def center(self) -> Point:
        """區域的中心點，常用來點擊找到的東西。"""
        return Point(self.left + self.width // 2, self.top + self.height // 2)

    def contains(self, x: int, y: int) -> bool:
        """座標是否落在區域內。"""
        return self.left <= x < self.right and self.top <= y < self.bottom


# 接受「座標」的參數可以是 Point 或任何兩個數字的序列
PointLike = Point | Sequence[int]
# 接受「區域」的參數可以是 Region 或任何四個數字的序列
RegionLike = Region | Sequence[int]
# 顏色：(r, g, b) 或 "#RRGGBB" 字串
ColorLike = Sequence[int] | str


def to_region(region: RegionLike | None) -> Region | None:
    """把各種形式的區域參數統一轉成 Region。"""
    if region is None:
        return None
    if isinstance(region, Region):
        return region
    # 一般的 tuple 或 list：轉成整數，順便擋掉寬高不合理的區域
    left, top, width, height = (int(v) for v in region)
    if width <= 0 or height <= 0:
        raise ValueError(f"區域的寬高必須大於 0：{region!r}")
    return Region(left, top, width, height)


def to_rgb(color: ColorLike) -> tuple[int, int, int]:
    """把 "#RRGGBB"、"RRGGBB" 或 (r, g, b) 統一轉成 (r, g, b)。"""
    if isinstance(color, str):
        text = color.strip().lstrip("#")
        if len(text) != 6:
            raise ValueError(f"顏色格式錯誤，應為 #RRGGBB：{color!r}")
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    # (r, g, b) 序列：轉成整數；數量不是 3 個時這裡會丟出 ValueError
    r, g, b = (int(v) for v in color)
    return r, g, b
