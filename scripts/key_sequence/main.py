# 範例：按鍵連發／技能循環
#
# 依照 SEQUENCE 的順序反覆按鍵，例如遊戲裡輪流放 1、2、3 號技能，或文書軟體裡重複一組按鍵。
#
# 用法：
#   1. 按 F10 執行這個腳本。
#   2. 切換到要操作的視窗（例如遊戲），按 F8 開始；再按一次 F8 暫停。
#   3. 按 F10 結束腳本。
#
# 安全設計：開始時會記住「最前面的視窗」。你切換到其他視窗時（例如 Alt+Tab），
#           會自動暫停，按鍵不會打到別的程式裡。
#
# 學到的指令：key_down／key_up（自己控制按住時間）、Window.foreground、config.key_mode。
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定：依需要修改這裡
# ---------------------------------------------------------------------------
TOGGLE_KEY = "f8"     # 開始／暫停的按鍵

# 要依序按的鍵：(按鍵名稱, 按完之後等幾秒)。按鍵名稱見教學 8.3 的按鍵名稱表
SEQUENCE = [
    ("1", 0.5),
    ("2", 0.5),
    ("3", 1.0),
]

HOLD_TIME = 0.05      # 每個鍵按住多久（秒）。遊戲偵測不到按鍵時，調大到 0.1
ROUNDS = 0            # 整組重複幾輪後結束；0 = 一直重複
USE_SCANCODE = False  # 遊戲對按鍵沒反應時改成 True（改用掃描碼送鍵，見教學 8.8）
ONLY_SAME_WINDOW = True  # 切到其他視窗時自動暫停


class KeyToggle:
    """偵測按鍵「剛按下」的瞬間（按住不放只算一次）。說明見 auto_clicker 範例。"""

    def __init__(self, key):
        self.key = key
        self.was_down = is_pressed(key)

    def pressed(self):
        """這個鍵是不是「剛剛才按下」（上次檢查時沒按、這次按著）。"""
        down = is_pressed(self.key)
        just_pressed = down and not self.was_down
        self.was_down = down
        return just_pressed


if USE_SCANCODE:
    config.key_mode = "scancode"

toggle = KeyToggle(TOGGLE_KEY)
running = False
target = None          # 開始時在最前面的視窗
rounds_done = 0


def set_running(value):
    """切換開始／暫停，並記住開始時的視窗。"""
    global running, target
    running = value
    if running:
        target = Window.foreground()
        name = target.title if target else "（未知）"
        log(f"開始：目標視窗「{name}」")
    else:
        log(f"暫停（已完成 {rounds_done} 輪）")


def still_ok():
    """
    檢查是否可以繼續按鍵：
    - 使用者按了開關鍵 → 暫停；
    - 最前面的視窗換了 → 自動暫停。
    回傳 True 代表可以繼續。
    """
    if toggle.pressed():
        set_running(False)
        return False
    if ONLY_SAME_WINDOW and target is not None and Window.foreground() != target:
        log("最前面的視窗換了，自動暫停。切回目標視窗後按 F8 繼續", level="warning")
        set_running(False)
        return False
    return True


def wait_checking(seconds):
    """
    等待指定秒數，但每 0.01 秒檢查一次開關。
    如果直接 sleep(1.0)，這一秒內很快地按一下 F8 會被漏掉；分成小段等就能立刻暫停。
    回傳 True 代表等完了；False 代表中途被暫停。
    """
    end = time.monotonic() + seconds
    while True:
        if not still_ok():
            return False
        left = end - time.monotonic()
        if left <= 0:
            return True
        sleep(min(0.01, left))


log(f"按鍵連發已啟動：切換到目標視窗後按 {TOGGLE_KEY.upper()} 開始／暫停，F10 結束")
log("順序：" + " → ".join(f"{key}（等 {delay} 秒）" for key, delay in SEQUENCE))

while True:
    if not running:
        if toggle.pressed():
            set_running(True)
        else:
            sleep(0.02)
        continue

    # 依序按完一整組
    for key, delay in SEQUENCE:
        if not still_ok():
            break
        key_down(key)
        sleep(HOLD_TIME)
        key_up(key)
        if not wait_checking(delay):
            break
    else:
        # for 迴圈「沒有被 break」時才會執行 else：代表這一輪完整做完
        rounds_done += 1
        if ROUNDS and rounds_done >= ROUNDS:
            log(f"已完成 {ROUNDS} 輪，結束")
            break
