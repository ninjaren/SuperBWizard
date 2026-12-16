# 範例：畫面變化監看
#
# 盯著螢幕上的一塊範圍，畫面一有變化就：在日誌顯示、發出提示音、把變化後的畫面存檔。
# 適合等待「下載完成」「有新訊息」「遊戲畫面出現提示」這類事情時，不用一直盯著螢幕。
#
# 用法：
#   1. 把滑鼠移到要監看的地方（例如聊天視窗的最後一行），按 F10 執行。
#      腳本會以滑鼠位置為中心，監看 WATCH_SIZE 大小的範圍。
#      也可以在 REGION 直接填入範圍（用「截取找圖用的圖片」工具的「範圍」選項取得）。
#   2. 有變化時日誌會出現紀錄，截圖存在 output 資料夾。按 F10 結束。
#
# 這個腳本只看畫面，不會點擊或按鍵。
#
# 學到的指令：capture、image_similarity（比較兩張圖）、monitors、save_image、winsound（提示音）。
import datetime
import winsound

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
REGION = None                 # 監看範圍 (left, top, width, height)；None = 以滑鼠位置為中心
WATCH_SIZE = (300, 200)       # REGION 為 None 時，監看範圍的 (寬, 高)
CHECK_INTERVAL = 0.5          # 每幾秒檢查一次
CHANGE_THRESHOLD = 0.95       # 和上次的畫面相似度低於這個值，才算「有變化」（0～1）
SAVE_SCREENSHOTS = True       # 有變化時是否存檔
MAX_SCREENSHOTS = 50          # 最多存幾張，避免塞滿硬碟
BEEP = True                   # 有變化時發出提示音
STOP_AFTER_CHANGES = 0        # 偵測到幾次變化後自動結束；0 = 一直監看
OUTPUT_DIR = script_dir() / "output"


def monitor_containing(point):
    """找出包含這個座標的螢幕範圍；找不到時用整個虛擬桌面。"""
    for m in monitors():
        if m.contains(point.x, point.y):
            return m
    return virtual_screen()


def region_around(point, size):
    """
    以 point 為中心、大小為 size 的範圍，並確保整個範圍都在同一個螢幕裡
    （超出螢幕的部分截圖會是黑的，會影響比較）。
    """
    screen = monitor_containing(point)
    width = min(size[0], screen.width)
    height = min(size[1], screen.height)
    left = min(max(point.x - width // 2, screen.left), screen.right - width)
    top = min(max(point.y - height // 2, screen.top), screen.bottom - height)
    return Region(left, top, width, height)


region = Region(*REGION) if REGION else region_around(position(), WATCH_SIZE)
OUTPUT_DIR.mkdir(exist_ok=True)

baseline = capture(region)            # 「上一次」的畫面，用來比較
save_image(baseline, OUTPUT_DIR / "baseline.png")
log(f"開始監看範圍 {tuple(region)}，每 {CHECK_INTERVAL} 秒檢查一次；起始畫面存成 output/baseline.png")
log("要換監看位置：按 F10 停止，把滑鼠移到新位置再執行一次")

changes = 0
saved = 0
while True:
    sleep(CHECK_INTERVAL)
    current = capture(region)

    # 兩張圖一樣大時，image_similarity 會回傳它們的相似度（1.0 = 完全一樣）
    similarity = image_similarity(baseline, source=current)
    if similarity >= CHANGE_THRESHOLD:
        continue

    changes += 1
    now = datetime.datetime.now()
    message = f"偵測到第 {changes} 次變化（相似度 {similarity:.3f}）"

    if SAVE_SCREENSHOTS and saved < MAX_SCREENSHOTS:
        name = f"change_{changes:03d}_{now:%H%M%S}.png"
        save_image(current, OUTPUT_DIR / name)
        saved += 1
        message += f"，畫面存成 output/{name}"
    log(message, level="warning")

    if BEEP:
        winsound.MessageBeep()        # Windows 的提示音（不需要喇叭以外的設定）

    baseline = current                # 之後跟「變化後的畫面」比較，才能偵測下一次變化
    if STOP_AFTER_CHANGES and changes >= STOP_AFTER_CHANGES:
        log(f"已偵測到 {changes} 次變化，結束監看")
        break
