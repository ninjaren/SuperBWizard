# 範例：視窗排列
#
# 把某個程式的所有視窗，整齊排列成格子狀鋪滿主螢幕。
# 預設排列記事本；畫面上沒有記事本時，會自動開 4 個做示範，10 秒後再關掉。
#
# 想排列其他程式：把 TARGET_PROCESS 改成那個程式的執行檔名稱，例如 "chrome.exe"、"explorer.exe"
# （用工具列的「抓座標／顏色」點一下視窗，就能看到程式名稱）。
#
# 這個腳本只移動、縮放視窗，不會點擊或按鍵。
#
# 學到的指令：Window.find_all、w.move_to、w.resize、w.restore、w.title、w.close、monitors。
import math
import subprocess
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
TARGET_PROCESS = "notepad.exe"   # 要排列哪個程式的視窗
COLUMNS = 2                      # 排成幾欄（列數會自動計算）
GAP = 8                          # 視窗之間的間隔（像素）
TASKBAR_HEIGHT = 48              # 預留給工作列的高度（工作列在下方時）
DEMO_COUNT = 4                   # 沒有目標視窗時，開幾個記事本示範；0 = 不示範
CLOSE_DEMO_AFTER = 10            # 示範用的記事本幾秒後自動關閉；0 = 不關閉


def primary_monitor():
    """主螢幕：包含座標 (0, 0) 的那一個。"""
    for m in monitors():
        if m.contains(0, 0):
            return m
    return monitors()[0]


def open_demo_windows(count):
    """
    開啟 count 個記事本，回傳新出現的視窗清單。
    先記下原本有哪些視窗，開完再比對，就知道哪些是「這次新開的」。
    """
    before = set(Window.find_all(process="notepad.exe"))
    for _ in range(count):
        subprocess.Popen("notepad.exe")
        sleep(0.3)
    # 等新視窗出現（最多 10 秒）
    start = time.monotonic()
    new = []
    while time.monotonic() - start < 10:
        new = [w for w in Window.find_all(process="notepad.exe") if w not in before]
        if len(new) >= count:
            break
        sleep(0.2)
    if len(new) < count:
        # Windows 11 的新版記事本可能把新檔案開在同一個視窗的分頁裡
        log(f"只出現 {len(new)} 個新視窗（新版記事本可能開成分頁）", level="warning")
    return new


def tile(windows, area):
    """把 windows 排成 COLUMNS 欄的格子，鋪滿 area 範圍。"""
    columns = min(COLUMNS, len(windows))
    rows = math.ceil(len(windows) / columns)
    cell_width = (area.width - GAP * (columns + 1)) // columns
    cell_height = (area.height - GAP * (rows + 1)) // rows
    for index, w in enumerate(windows):
        row, column = divmod(index, columns)   # divmod：同時算出商（第幾列）和餘數（第幾欄）
        x = area.left + GAP + column * (cell_width + GAP)
        y = area.top + GAP + row * (cell_height + GAP)
        if w.is_minimized or w.is_maximized:
            w.restore()                       # 最小化或最大化的視窗要先還原，才能改位置
            sleep(0.2)
        w.move_to(x, y)
        w.resize(cell_width, cell_height)
        log(f"第 {row + 1} 列第 {column + 1} 欄：{w.title}")


windows = Window.find_all(process=TARGET_PROCESS)
demo = []
if not windows and DEMO_COUNT and TARGET_PROCESS.lower() == "notepad.exe":
    log(f"沒有找到記事本，開啟 {DEMO_COUNT} 個做示範")
    demo = open_demo_windows(DEMO_COUNT)
    windows = demo

if not windows:
    log(f"沒有找到 {TARGET_PROCESS} 的視窗", level="error")
    stop()

screen = primary_monitor()
area = Region(screen.left, screen.top, screen.width, screen.height - TASKBAR_HEIGHT)
log(f"把 {len(windows)} 個視窗排列在主螢幕 {tuple(area)}")
tile(windows, area)

if demo and CLOSE_DEMO_AFTER:
    log(f"{CLOSE_DEMO_AFTER} 秒後關閉示範用的記事本")
    sleep(CLOSE_DEMO_AFTER)
    for w in demo:
        if w.exists:
            w.close()      # 沒有輸入過內容的記事本，關閉時不會詢問是否儲存
    log("示範結束")
