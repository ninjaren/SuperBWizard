# 範例：文字辨識（OCR）練習（教學第 12 章）
#
# 這個腳本會開一個記事本，放進一張假的收據，然後示範：
#   1. 讀出視窗裡所有的文字（w.read_text）
#   2. 用正規表示式找出訂單編號（w.find_text(..., regex=True)）
#   3. 找出每一行的金額並加總（w.ocr 逐行讀，再用 Python 取出數字）
#   4. 背景點擊某段文字，在那裡打字（w.click_text、w.type_text）
#   5. 等某段文字出現（w.wait_text）
#
# 全部都是「背景」操作：不會移動你的滑鼠，記事本被其他視窗蓋住也可以（但不能縮到最小）。
# 用法：按 F10 執行。結束時會關閉這個記事本（不會存檔）。
import re
import subprocess

from bw import *

# 每行之間空一行：記事本預設的字很小、行距又很密，
# 一行接一行時辨識有時會把相鄰的兩行當成一行而漏掉一行（教學 12.10「文字辨識的限制」）
RECEIPT = "\r\n\r\n".join([
    "購物收據",
    "訂單編號 A-20261215-007",
    "鍵盤 1,290 元",
    "滑鼠 590 元",
    "運費 60 元",
    "備註：請在這裡確認",
])


def fail(message):
    log(message, level="error")
    stop()


# 1. 開一個新的記事本，把收據放進去
notepad = subprocess.Popen("notepad.exe")
w = Window.wait(pid=notepad.pid, timeout=10)
if w is None:
    fail("記事本沒有開啟")
w.resize(700, 400)
# 記事本的編輯區：舊版是 Edit，Windows 11 新版是 RichEditD2DPT
edit = w.find_child(class_name="Edit") or w.find_child(class_name="RichEditD2DPT")
if edit is None:
    fail("找不到記事本的編輯區")
edit.set_text(RECEIPT)
sleep(0.5)                      # 等記事本把文字畫出來

try:
    # 2. 讀出所有文字（第一次辨識要載入模型，會多花約 1 秒）
    text = w.read_text()
    log("視窗裡的文字：\n" + text)

    # 3. 用正規表示式找訂單編號：A-一串數字-一串數字
    order = w.find_text(r"A-\d+-\d+", regex=True)
    if order:
        log(f"訂單編號：{order.text}（在視窗內座標 {order.center}）")
    else:
        log("找不到訂單編號", level="warning")

    # 4. 逐行讀，有「元」的行取出金額加總
    total = 0
    for item in w.ocr():
        m = re.search(r"([\d,]+)\s*元", item.text)
        if m:
            amount = int(m.group(1).replace(",", ""))   # 「1,290」→ 1290
            total += amount
            log(f"  {item.text} → {amount}")
    log(f"總金額：{total} 元")

    # 5. 背景點擊「確認」兩個字，在那裡打字
    #    （比較長的文字可以加 fuzzy=True：辨識錯一個字也找得到，見教學 12.4）
    if w.click_text("確認"):
        w.press("end")                      # 移到這一行的最後面
        w.type_text(" 已確認")
    else:
        log("找不到「確認」", level="warning")

    # 6. 等「已確認」出現在畫面上（最多 5 秒）
    if w.wait_text("已確認", timeout=5):
        log("畫面上已經出現「已確認」了")
    else:
        log("等不到「已確認」", level="warning")
finally:
    notepad.kill()                          # 關閉記事本，不存檔
    log("完成")
