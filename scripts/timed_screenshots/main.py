# 範例：定時截圖
#
# 每隔一段時間把螢幕存成圖片，畫面沒有變化時自動略過，不浪費硬碟空間。
# 適合記錄長時間執行的程式、觀察畫面什麼時候出現異常。
#
# 用法：按 F10 執行，截圖存在 output/shots/日期 資料夾；按 F10 結束。
# 這個腳本只截圖，不會點擊或按鍵。
#
# 學到的指令：capture、monitors、image_similarity、save_image（jpg 格式）、
#             用「預定時間」做精準的定時、pathlib 建立資料夾。
import datetime
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
INTERVAL = 10                  # 每幾秒截一次圖
MAX_SHOTS = 360                # 最多存幾張後自動結束（10 秒一張 × 360 張 = 1 小時）
MONITOR = None                 # None = 所有螢幕；0、1… = 只截第幾個螢幕（monitors() 的順序）
SKIP_UNCHANGED = True          # 畫面和上一張幾乎一樣時不存檔
UNCHANGED_SIMILARITY = 0.995   # 相似度高於這個值就算「沒有變化」
IMAGE_FORMAT = "jpg"           # "jpg" 檔案比較小；"png" 畫質無損但檔案大
OUTPUT_DIR = script_dir() / "output" / "shots" / f"{datetime.date.today():%Y-%m-%d}"


def capture_area():
    """依 MONITOR 設定決定要截的範圍；None 代表所有螢幕。"""
    if MONITOR is None:
        return None
    screens = monitors()
    if not 0 <= MONITOR < len(screens):
        log(f"MONITOR = {MONITOR} 不存在，這台電腦只有 {len(screens)} 個螢幕（編號 0～{len(screens) - 1}）",
            level="error")
        stop()
    return screens[MONITOR]


area = capture_area()
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)   # parents=True：上層資料夾不存在也一起建立
log(f"每 {INTERVAL} 秒截圖一次，存到 {OUTPUT_DIR}（最多 {MAX_SHOTS} 張）")

previous = None
saved = 0
skipped = 0
next_time = time.monotonic()

while saved < MAX_SHOTS:
    image = capture(area)

    # 和上一張比較：只有畫面大小相同時才能比（螢幕解析度改變時就直接存）
    unchanged = (
        SKIP_UNCHANGED
        and previous is not None
        and previous.shape == image.shape
        and image_similarity(previous, source=image) >= UNCHANGED_SIMILARITY
    )
    if unchanged:
        skipped += 1
    else:
        # 檔名：時分秒加上流水號（間隔小於 1 秒時，同一秒的截圖才不會互相覆蓋）
        name = f"{datetime.datetime.now():%H%M%S}_{saved + 1:04d}.{IMAGE_FORMAT}"
        save_image(image, OUTPUT_DIR / name)
        saved += 1
        previous = image
        log(f"第 {saved} 張：{name}" + (f"（之前略過 {skipped} 張沒變化的）" if skipped else ""))
        skipped = 0

    # 用預定時間計算下一次截圖：截圖與存檔花的時間不會讓間隔越來越長
    next_time += INTERVAL
    sleep(max(0.0, next_time - time.monotonic()))

log(f"已經存了 {MAX_SHOTS} 張，結束")
