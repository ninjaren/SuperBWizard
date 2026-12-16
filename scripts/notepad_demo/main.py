# 範例：背景操作記事本。
# 腳本會開啟記事本，在不移動滑鼠、不搶焦點的情況下輸入文字，再讀回來確認。
import subprocess

from bw import *

# 開啟記事本，並依行程 ID 等待它的視窗出現
proc = subprocess.Popen(["notepad.exe"])
w = Window.wait(pid=proc.pid, timeout=10)
if w is None:
    # Windows 11 的新版記事本會由另一個行程開啟視窗，改用類別名稱找
    w = Window.wait(class_name="Notepad", timeout=5)
if w is None:
    log("等不到記事本視窗", level="error")
    stop()

log(f"找到視窗：{w}")

# 記事本的文字區是子控制項：Windows 10 是 "Edit"，Windows 11 新版是 "RichEditD2DPT"
edit = w.find_child(class_name="Edit") or w.find_child(class_name="RichEditD2DPT")
if edit is None:
    log("找不到記事本的文字區", level="error")
    stop()

# 背景輸入文字（支援中文與換行）
edit.type_text("Hello，這是 Button Wizard 背景輸入的文字！\n第二行。")
sleep(0.5)

# 直接讀回文字框的內容，確認輸入成功
log(f"記事本目前的內容：{edit.text!r}")

# 背景截圖並存檔（即使記事本被其他視窗遮住也能截到）
path = save_image(w.capture(), "notepad.png")
log(f"已把記事本畫面存成 {path}")
