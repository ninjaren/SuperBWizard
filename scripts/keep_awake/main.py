# 範例：防止閒置
#
# 每隔幾分鐘把滑鼠移動 1 像素再移回來，讓電腦和通訊軟體不會因為「閒置」而鎖定或顯示離開。
# 只在設定的時段內動作，超過最長執行時間會自動結束。
#
# 用法：按 F10 執行；要結束時再按 F10。
#
# 注意：有些公司電腦的規定不允許這樣做，請先確認你們的使用規範。
#       有些程式判斷閒置看的是鍵盤，這時把 PRESS_KEY 改成 "f15"（一般鍵盤沒有 F15，按了不會影響任何程式）。
#
# 學到的指令：move_rel、press、datetime（判斷時段）、time.monotonic（計時）。
import datetime
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
INTERVAL_MINUTES = 4          # 每幾分鐘動一次（大部分系統的閒置時間是 5 分鐘以上）
ACTIVE_HOURS = (8, 18)        # 只在 8:00～18:00 之間動作；None = 全天
MAX_HOURS = 10                # 最多執行幾小時後自動結束；0 = 不限制
PRESS_KEY = None              # 除了動滑鼠，也按一個鍵，例如 "f15"；None = 不按


def in_active_hours():
    """現在是否在設定的時段內。"""
    if ACTIVE_HOURS is None:
        return True
    start_hour, end_hour = ACTIVE_HOURS
    return start_hour <= datetime.datetime.now().hour < end_hour


log(f"防止閒置已啟動：每 {INTERVAL_MINUTES} 分鐘動一次"
    + (f"，只在 {ACTIVE_HOURS[0]}:00～{ACTIVE_HOURS[1]}:00" if ACTIVE_HOURS else "")
    + "，按 F10 結束")

started = time.monotonic()
moves = 0
while True:
    if MAX_HOURS and time.monotonic() - started > MAX_HOURS * 3600:
        log(f"已經執行 {MAX_HOURS} 小時，自動結束")
        break

    if in_active_hours():
        # 往右 1 像素再移回來：游標看起來沒動，系統卻會把它當成有操作
        move_rel(1, 0)
        sleep(0.05)
        move_rel(-1, 0)
        if PRESS_KEY:
            press(PRESS_KEY)
        moves += 1
        log(f"{datetime.datetime.now():%H:%M} 動了一下（第 {moves} 次）")
    else:
        log(f"{datetime.datetime.now():%H:%M} 不在設定的時段內，這次不動作", level="debug")

    sleep(INTERVAL_MINUTES * 60)    # sleep 等待中按 F10 也會立刻結束
