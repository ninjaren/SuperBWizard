# 範例：自動連點器
#
# 用法：
#   1. 按 F10 執行這個腳本（日誌會出現「按 F8 開始連點」）。
#   2. 把滑鼠移到要連點的位置，按 F8 開始連點；再按一次 F8 暫停。
#   3. 按 F10 結束腳本。
#
# 安全設計：
#   - 連點中如果你移動了滑鼠（超過 MOVE_TOLERANCE 像素），會自動暫停，避免點到別的地方。
#   - 可以設定最多點幾下（MAX_CLICKS），到了就自動結束。
#
# 學到的指令：is_pressed（偵測按鍵）、position（滑鼠位置）、click、sleep、log、try / finally。
import math
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定：依需要修改這裡
# ---------------------------------------------------------------------------
TOGGLE_KEY = "f8"            # 開始／暫停連點的按鍵
BUTTON = "left"              # 要點的滑鼠鍵："left"、"right"、"middle"
CLICKS_PER_SECOND = 10       # 每秒點幾下。太快有些程式會漏掉，建議 20 以下
MAX_CLICKS = 0               # 總共最多點幾下就結束腳本；0 = 不限制
PAUSE_IF_MOUSE_MOVED = True  # 連點中滑鼠被移動時自動暫停
MOVE_TOLERANCE = 15          # 移動超過幾像素才算「被移動」


class KeyToggle:
    """
    偵測按鍵「剛按下」的那一瞬間。

    is_pressed() 只能知道「現在是不是按著」，按住不放時每次檢查都是 True。
    這裡記住上一次的狀態，只有「上次沒按、這次按著」才算一次，所以按住不放只會切換一次。
    """

    def __init__(self, key):
        """key：要偵測的按鍵名稱，例如 "F6"。"""
        self.key = key
        # 腳本啟動時如果剛好按著這個鍵，不算一次按下
        self.was_down = is_pressed(key)

    def pressed(self):
        """這個鍵是不是「剛剛才按下」（上次檢查時沒按、這次按著）。"""
        down = is_pressed(self.key)
        just_pressed = down and not self.was_down
        self.was_down = down
        return just_pressed


def distance(a, b):
    """兩個座標之間的距離（像素）。"""
    return math.hypot(a[0] - b[0], a[1] - b[1])


def wait_or_toggle(seconds):
    """
    等待 seconds 秒，期間每 0.01 秒檢查一次開關鍵。按下了就提早結束並回傳 True。

    如果直接 sleep(0.5)，這 0.5 秒內很快地按一下 F8 會被漏掉（按下和放開都發生在睡覺時），
    所以要把等待切成很多小段，每一小段都檢查。
    """
    end = time.monotonic() + seconds
    while True:
        if toggle.pressed():
            return True
        left = end - time.monotonic()
        if left <= 0:
            return False
        sleep(min(0.01, left))


def switch():
    """切換開始／暫停連點。"""
    global clicking, anchor, session, next_time
    clicking = not clicking
    if clicking:
        anchor = position()
        session = 0
        next_time = time.monotonic()
        log(f"開始連點：位置 {tuple(anchor)}，每秒 {CLICKS_PER_SECOND} 下")
    else:
        log(f"暫停連點：這一輪點了 {session} 下，總共 {total} 下")


toggle = KeyToggle(TOGGLE_KEY)
interval = 1.0 / CLICKS_PER_SECOND   # 每兩下之間應該相隔幾秒
clicking = False                     # 目前是否正在連點
anchor = None                        # 開始連點時的滑鼠位置
total = 0                            # 腳本執行以來總共點了幾下
session = 0                          # 這一輪（從按下 F8 到暫停）點了幾下
next_time = 0.0                      # 下一下應該在什麼時間點（time.monotonic 的秒數）

log(f"自動連點器已啟動：把滑鼠移到要點的位置，按 {TOGGLE_KEY.upper()} 開始／暫停，按 F10 結束")

try:
    while True:
        # 1. 沒在連點時：等使用者按開關鍵
        if not clicking:
            if wait_or_toggle(0.1):
                switch()
            continue

        # 2. 安全檢查：滑鼠被移走了就暫停
        if PAUSE_IF_MOUSE_MOVED and distance(position(), anchor) > MOVE_TOLERANCE:
            clicking = False
            log(f"滑鼠被移動了，自動暫停（這一輪點了 {session} 下）。按 {TOGGLE_KEY.upper()} 在新位置繼續",
                level="warning")
            continue

        # 3. 點一下
        click(button=BUTTON)
        total += 1
        session += 1
        if MAX_CLICKS and total >= MAX_CLICKS:
            log(f"已經點了 {MAX_CLICKS} 下，自動結束")
            break

        # 4. 等到下一下的時間，等待中也檢查開關鍵。
        #    用「預定時間」計算，而不是每次固定等 interval 秒，
        #    這樣點擊本身花的時間不會累積，速度才會接近設定值。
        next_time += interval
        wait = next_time - time.monotonic()
        if wait <= 0:
            next_time = time.monotonic()   # 落後太多（例如電腦很忙）就重新計時，不要補點
            wait = 0
        if wait_or_toggle(wait):
            switch()
finally:
    # 不論是正常結束、出錯，還是按 F10 停止，都會執行這裡
    log(f"自動連點器結束，總共點了 {total} 下")
