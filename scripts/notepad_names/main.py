# 範例：把名單逐行輸入記事本並存檔（教學第 17 章的完整腳本）
#
# 這個腳本示範「穩定的腳本」該怎麼寫：
#   - 先確認目標視窗存在，而不是用固定座標點擊；
#   - 用「等待視窗出現」取代猜一個 sleep 秒數；
#   - 資料（names.txt）和程式分開；
#   - 每一步都檢查結果，失敗時在日誌說明原因並停止。
#
# 用法：
#   1. 先關閉所有記事本。
#   2. 按 F10 執行。腳本會開啟記事本，輸入 names.txt 的每一行，存成 output/names_saved.txt 後關閉記事本。
#   3. 執行期間請不要操作滑鼠鍵盤（這是前景操作，會真的按鍵）。
#
# 想換資料：編輯同資料夾的 names.txt（UTF-8 編碼，一行一筆）。
import subprocess
import time

from bw import *

# ---------------------------------------------------------------------------
# 設定（要改的話改這裡）
# ---------------------------------------------------------------------------
NAMES_FILE = "names.txt"                                  # 要輸入的資料，一行一筆
OUTPUT_FILE = script_dir() / "output" / "names_saved.txt"  # 存檔位置
# 存檔對話框的標題依 Windows 的語言而不同，列出幾種常見的
SAVE_DIALOG_TITLES = ("另存新檔", "另存为", "Save As", "名前を付けて保存")
WAIT_SECONDS = 10                                         # 每個等待最多幾秒


def fail(message):
    """顯示錯誤並結束腳本。"""
    log(message, level="error")
    stop()


def wait_for_any_title(titles, timeout):
    """等任何一個標題的視窗出現，回傳找到的視窗；超時回傳 None。"""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        for title in titles:
            found = Window.find(title=title, exact=True)
            if found:
                return found
        sleep(0.2)
    return None


def wait_until(check, timeout):
    """一直呼叫 check()，直到回傳 True（成功）或超時（失敗）。"""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if check():
            return True
        sleep(0.2)
    return False


# 1. 讀取資料（略過空白行）
with open(NAMES_FILE, encoding="utf-8") as f:
    names = [line.strip() for line in f if line.strip()]
if not names:
    fail(f"{NAMES_FILE} 是空的")
log(f"共 {len(names)} 筆")

# 2. 開啟一個新的記事本
#    已經有記事本開著時就停止，避免把名單打進你正在編輯的檔案
if Window.find(class_name="Notepad"):
    fail("請先關閉所有記事本再執行")
subprocess.Popen("notepad.exe")
w = Window.wait(class_name="Notepad", timeout=WAIT_SECONDS)
if w is None:
    fail("記事本沒有開啟")
if not w.activate():
    fail("無法把記事本帶到最前面")
sleep(0.3)

# 3. 逐筆輸入；每一筆都確認記事本還在最前面（你可能不小心點了別的視窗）
for i, name in enumerate(names, start=1):
    if not w.is_foreground:
        log("記事本不在最前面，重新切回去", level="warning")
        if not w.activate():
            fail("無法切回記事本")
        sleep(0.3)
    type_text(name + "\n")
    log(f"{i}/{len(names)}：{name}")

# 4. 存檔：按 Ctrl+S，等「另存新檔」對話框出現，輸入完整路徑
OUTPUT_FILE.parent.mkdir(exist_ok=True)
OUTPUT_FILE.unlink(missing_ok=True)      # 刪掉上次的檔案，避免跳出「是否取代」
hotkey("ctrl", "s")
dialog = wait_for_any_title(SAVE_DIALOG_TITLES, WAIT_SECONDS)
if dialog is None:
    fail("沒有出現存檔對話框（標題不在 SAVE_DIALOG_TITLES 裡時，請把你的標題加進去）")
dialog.activate()
sleep(0.3)
type_text(str(OUTPUT_FILE))              # 檔名欄位本來就有焦點，直接輸入完整路徑
press("enter")

# 5. 確認檔案真的存好了，再關閉記事本
if not wait_until(OUTPUT_FILE.exists, WAIT_SECONDS):
    fail(f"{WAIT_SECONDS} 秒內沒有存好檔案")
sleep(0.5)
log(f"完成，已存檔：{OUTPUT_FILE}")
w.close()                                # 已經存檔，關閉時不會再詢問
