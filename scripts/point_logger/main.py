# 範例：座標與顏色紀錄器（寫腳本的好幫手）
#
# 執行後，把滑鼠移到想記錄的位置按 F8，就會記下：
#   - 螢幕座標與顏色
#   - 游標底下的視窗，以及在那個視窗裡的「視窗內座標」
# 並自動產生可以直接貼到腳本裡的程式碼。按 F10 結束時，全部存到 output 資料夾：
#   - output/points.csv      ：表格，可以用 Excel 開啟
#   - output/points_code.py  ：產生的程式碼，複製需要的部分到你的腳本
#
# 和工具列的「抓座標／顏色」不同的是：這個腳本可以一次連續記錄很多點，而且不會擋住畫面。
#
# 學到的指令：pixel_hex、Window.from_point、screen_to_client、csv 模組、寫檔。
import csv
import datetime

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
RECORD_KEY = "f8"                              # 記錄目前位置的按鍵
OUTPUT_DIR = script_dir() / "output"           # 輸出資料夾
CSV_FILE = OUTPUT_DIR / "points.csv"
CODE_FILE = OUTPUT_DIR / "points_code.py"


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


def window_info(pos):
    """
    取得座標底下的視窗資訊：(標題, 類別, 程式名稱, 視窗內座標)。
    沒有視窗或視窗剛好關閉時，回傳空白資訊。
    """
    try:
        win = Window.from_point(pos)
        if win is None:
            return "", "", "", None
        return win.title, win.class_name, win.process_name, win.screen_to_client(pos)
    except WindowError:
        return "", "", "", None


OUTPUT_DIR.mkdir(exist_ok=True)
new_file = not CSV_FILE.exists()
code_lines = []       # 產生的程式碼，結束時一起寫檔
count = 0
toggle = KeyToggle(RECORD_KEY)

log(f"座標紀錄器已啟動：把滑鼠移到要記錄的位置，按 {RECORD_KEY.upper()} 記錄；按 F10 結束並存檔")

try:
    # "a"：附加在檔案最後，保留上次記錄的內容。
    # utf-8-sig：檔案開頭加上 BOM 標記，Excel 開啟時中文才不會變亂碼。
    # newline=""：csv 模組要求的寫法，否則每行之間會多一個空白行。
    with open(CSV_FILE, "a", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(["時間", "x", "y", "顏色", "視窗標題", "視窗類別", "程式", "視窗內x", "視窗內y"])

        while True:
            if not toggle.pressed():
                sleep(0.02)
                continue

            count += 1
            pos = position()
            color = pixel_hex(pos)
            title, class_name, process, client = window_info(pos)
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            log(f"#{count} 螢幕座標 ({pos.x}, {pos.y})  顏色 {color}  視窗「{title}」"
                + (f"  視窗內座標 ({client.x}, {client.y})" if client else ""))

            writer.writerow([now, pos.x, pos.y, color, title, class_name, process,
                             client.x if client else "", client.y if client else ""])
            f.flush()   # 立刻寫進檔案，萬一程式被強制結束也不會遺失

            # 產生程式碼：前景點擊、顏色檢查，以及（有視窗時）背景點擊
            code_lines.append(f"# #{count}：視窗「{title}」（{process}）")
            code_lines.append(f"click({pos.x}, {pos.y})")
            code_lines.append(f'if color_match({pos.x}, {pos.y}, "{color}", tolerance=10):')
            code_lines.append('    log("顏色符合")')
            if client:
                code_lines.append(f"# 背景點擊：先用 w = Window.find(class_name={class_name!r}) 找到視窗")
                code_lines.append(f"w.click({client.x}, {client.y})")
            code_lines.append("")
finally:
    if code_lines:
        header = [
            f"# 由 point_logger 產生於 {datetime.datetime.now():%Y-%m-%d %H:%M}，共 {count} 個點",
            "# 複製需要的部分到你的腳本，不需要的刪掉即可",
            "from bw import *",
            "",
        ]
        CODE_FILE.write_text("\n".join(header + code_lines), encoding="utf-8")
        log(f"已記錄 {count} 個點：表格 {CSV_FILE.name}、程式碼 {CODE_FILE.name}（在 output 資料夾）")
    else:
        log("沒有記錄任何點")
