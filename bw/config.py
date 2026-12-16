"""
bw 的全域設定。腳本可以直接修改，例如：

    from bw import config
    config.key_delay = 0.05          # 按鍵按下與放開之間停 50 毫秒
    config.key_mode = "scancode"     # 改用掃描碼送鍵（部分遊戲需要）
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Config:
    """所有可調整的設定值。每個欄位上方的註解說明用途與單位；修改後立刻對之後的操作生效。"""
    # 滑鼠鍵按下與放開之間的間隔（秒）。太短的話有些程式會認不出點擊。
    click_delay: float = 0.03
    # 雙擊兩次點擊之間的間隔（秒），必須小於系統的雙擊判定時間（預設 0.5 秒）
    double_click_interval: float = 0.08
    # 鍵盤按鍵按下與放開之間的間隔（秒）
    key_delay: float = 0.02
    # type_text 每個字元之間的間隔（秒）
    type_interval: float = 0.01
    # 按鍵送出方式："vk" = 虛擬鍵碼（一般程式），"scancode" = 掃描碼（DirectInput 遊戲）
    key_mode: str = "vk"
    # 找圖的預設相似度門檻，0~1，越高越嚴格
    image_confidence: float = 0.9
    # move() 的預設移動時間（秒）。0 = 瞬間移動，大於 0 會平滑移動，比較像真人
    move_duration: float = 0.0
    # 背景模式 SendMessageTimeout 的逾時（毫秒）
    send_timeout_ms: int = 1000
    # 文字辨識（OCR）的信心分數門檻，0~1。低於門檻的辨識結果當作沒看到
    ocr_min_score: float = 0.5
    # 文字辨識前把圖片放大幾倍。字很小（小於約 10 像素高）認不出來時，試試 2
    ocr_scale: float = 1.0
    # 找文字時繁體、簡體視為相同（「下載」也找得到辨識成「下载」的字）。辨識模型常把繁體字認成簡體字
    ocr_variants: bool = True
    # 辨識結果統一轉成哪一種中文："auto" = 依 Windows 顯示語言（台灣、香港 → 繁體；中國 → 簡體；其他不轉），
    # "traditional" = 繁體，"simplified" = 簡體，None = 不轉換（保留辨識出的原樣）
    ocr_convert: str | None = "auto"


# 全域唯一的設定實例
config = Config()
