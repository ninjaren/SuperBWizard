# 範例：找圖練習
#
# 不需要事先準備圖片，用來體驗找圖是怎麼運作的：
#   1. 按 F10 執行。
#   2. 把滑鼠移到畫面上某個圖示或文字上，按 F8：滑鼠周圍的一小塊畫面會存成樣板 images/target.png。
#   3. 腳本會不斷在所有螢幕上找這張圖，日誌顯示找到幾個、在哪裡、相似度多少。
#      試試看：移動那個視窗、把它蓋住、開啟另一個相同的圖示，觀察結果的變化。
#   4. 按 F7：滑鼠會移到最相似的位置（只移動，不點擊）。
#   5. 按 F10 結束。
#
# 存下來的 images/target.png 可以直接在你自己的腳本裡用 find_image("images/target.png") 使用。
#
# 學到的指令：capture、save_image、find_all_images、image_similarity、move。
from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
CAPTURE_KEY = "f8"              # 把滑鼠周圍存成樣板
MOVE_KEY = "f7"                 # 把滑鼠移到最相似的位置
TEMPLATE_SIZE = 40              # 樣板的寬高（像素）
TEMPLATE_FILE = "images/target.png"
CONFIDENCE = 0.9                # 相似度門檻：達到才算找到
SEARCH_REGION = None            # 搜尋範圍；None = 所有螢幕（比較慢）
SEARCH_INTERVAL = 0.5           # 每幾秒找一次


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


def grab_template():
    """把滑鼠周圍 TEMPLATE_SIZE × TEMPLATE_SIZE 的畫面截下來，存成樣板並回傳。"""
    pos = position()
    half = TEMPLATE_SIZE // 2
    image = capture((pos.x - half, pos.y - half, TEMPLATE_SIZE, TEMPLATE_SIZE))
    (script_dir() / "images").mkdir(exist_ok=True)
    save_image(image, TEMPLATE_FILE)
    log(f"已把 ({pos.x}, {pos.y}) 周圍存成樣板 {TEMPLATE_FILE}，開始搜尋")
    return image


def describe(results, best):
    """把搜尋結果整理成一行文字。"""
    if not results:
        return f"找不到（最高相似度 {best:.3f}，門檻 {CONFIDENCE}）"
    places = "、".join(f"({p.x}, {p.y})" for p in results[:5])
    more = f" 等 {len(results)} 個" if len(results) > 5 else f"，共 {len(results)} 個"
    return f"找到 {places}{more}（最高相似度 {best:.3f}）"


capture_toggle = KeyToggle(CAPTURE_KEY)
move_toggle = KeyToggle(MOVE_KEY)
template = None
last_message = ""

# 上次執行留下的樣板，可以直接沿用
if (script_dir() / TEMPLATE_FILE).exists():
    template = load_image(TEMPLATE_FILE)
    log(f"使用上次的樣板 {TEMPLATE_FILE}；按 {CAPTURE_KEY.upper()} 可以換一個")
else:
    log(f"把滑鼠移到要找的東西上，按 {CAPTURE_KEY.upper()} 存成樣板")
log(f"{MOVE_KEY.upper()}：滑鼠移到最相似的位置；F10：結束")

results = []
waited = SEARCH_INTERVAL       # 距離上次搜尋過了多久；一開始就先搜一次
while True:
    if capture_toggle.pressed():
        template = grab_template()
        last_message = ""
        waited = SEARCH_INTERVAL

    if move_toggle.pressed():
        if results:
            move(results[0], duration=0.3)
            log(f"滑鼠移到最相似的位置 ({results[0].x}, {results[0].y})")
        else:
            log("目前沒有找到，無法移動", level="warning")

    # 每 SEARCH_INTERVAL 秒搜尋一次；中間每 0.05 秒檢查按鍵，按鍵才不會沒反應
    if template is not None and waited >= SEARCH_INTERVAL:
        waited = 0.0
        results = find_all_images(template, region=SEARCH_REGION, confidence=CONFIDENCE, max_results=20)
        best = image_similarity(template, region=SEARCH_REGION)
        message = describe(results, best)
        # 結果有變化時才輸出，避免日誌被同樣的訊息洗版
        if message.split("（")[0] != last_message.split("（")[0]:
            log(message)
            last_message = message

    sleep(0.05)
    waited += 0.05
