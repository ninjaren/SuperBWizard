"""
「插入指令」選單的內容：常用指令範本，讓不熟 Python 的使用者也能用點的寫腳本。

每個項目是 (選單文字, 插入的程式碼)。程式碼可以多行，插入時會自動套用目前的縮排。
"""

from __future__ import annotations

SNIPPETS: list[tuple[str, list[tuple[str, str]]]] = [
    ("滑鼠", [
        ("點擊左鍵", "click(100, 200)"),
        ("雙擊", "double_click(100, 200)"),
        ("點擊右鍵", "right_click(100, 200)"),
        ("移動滑鼠", "move(100, 200)"),
        ("平滑移動（像真人）", "move(100, 200, duration=0.5)"),
        ("拖曳", "drag((100, 200), (300, 400))"),
        ("滾輪往下 3 格", "scroll(-3)"),
        ("按住左鍵／放開", 'mouse_down("left")\nsleep(0.5)\nmouse_up("left")'),
        ("取得滑鼠位置", "x, y = position()"),
    ]),
    ("鍵盤", [
        ("按一個鍵", 'press("enter")'),
        ("連按多次", 'press("down", times=5)'),
        ("組合鍵", 'hotkey("ctrl", "c")'),
        ("輸入文字", 'type_text("要輸入的文字")'),
        ("按住／放開", 'key_down("shift")\nsleep(0.5)\nkey_up("shift")'),
        ("檢查按鍵是否按著", 'if is_pressed("ctrl"):\n    log("Ctrl 按著")'),
    ]),
    ("找圖找色", [
        ("找圖並點擊", 'pos = find_image("images/圖片.png")\nif pos:\n    click(pos)'),
        ("等待圖片出現", 'pos = wait_image("images/圖片.png", timeout=10)\n'
                         'if pos is None:\n    log("等不到圖片", level="error")\n    stop()'),
        ("等待圖片消失", 'wait_image_gone("images/圖片.png", timeout=10)'),
        ("找色", 'pos = find_color("#FF0000", region=(0, 0, 800, 600), tolerance=10)\nif pos:\n    click(pos)'),
        ("檢查某點顏色", 'if color_match(100, 200, "#FF0000", tolerance=10):\n    log("顏色符合")'),
        ("取得某點顏色", 'color = pixel_hex(100, 200)'),
        ("截圖存檔", 'save_image(capture(), "截圖.png")'),
    ]),
    ("文字辨識", [
        ("讀出範圍內的文字", 'text = read_text((0, 0, 800, 600))\nlog(text)'),
        ("找文字並點擊", 'if not click_text("確定"):\n    log("找不到「確定」", level="error")'),
        ("只在範圍內找文字", 'pos = find_text("確定", region=(0, 0, 800, 600))\nif pos:\n    click(pos)'),
        ("等待文字出現", 'pos = wait_text("完成", timeout=10)\n'
                         'if pos is None:\n    log("等不到「完成」", level="error")\n    stop()'),
        ("等待文字消失", 'wait_text_gone("載入中", timeout=30)'),
        ("讀數字", 'number = read_number((0, 0, 200, 40))\nif number is not None:\n    log(number)'),
        ("用正規表示式找文字", 'found = find_text(r"A-\\d+", regex=True)\nif found:\n    log(found.text)'),
        ("列出所有文字與位置", 'for item in ocr((0, 0, 800, 600)):\n    log(item.text, item.region)'),
    ]),
    ("視窗（背景操作）", [
        ("找視窗", 'w = Window.find(title="記事本")\nif w is None:\n    log("找不到視窗", level="error")\n    stop()'),
        ("等待視窗出現", 'w = Window.wait(title="記事本", timeout=10)'),
        ("視窗帶到最前面", "w.activate()"),
        ("背景點擊", "w.click(100, 200)"),
        ("背景輸入文字", 'w.type_text("要輸入的文字")'),
        ("背景按鍵", 'w.press("enter")'),
        ("背景找圖並點擊", 'pos = w.find_image("images/圖片.png")\nif pos:\n    w.click(pos)'),
        ("背景讀文字", 'text = w.read_text()\nlog(text)'),
        ("背景點擊文字", 'if not w.click_text("確定"):\n    log("找不到「確定」", level="error")'),
        ("背景截圖", 'save_image(w.capture(), "視窗.png")'),
    ]),
    ("流程控制", [
        ("延遲 1 秒", "sleep(1)"),
        ("輸出日誌", 'log("訊息")'),
        ("重複 10 次", 'for i in range(10):\n    log(f"第 {i + 1} 次")\n    sleep(1)'),
        ("無限迴圈", "while True:\n    sleep(1)"),
        ("條件判斷", "if True:\n    pass\nelse:\n    pass"),
        ("定義函式", 'def my_action():\n    log("執行動作")\n\nmy_action()'),
        ("結束腳本", "stop()"),
    ]),
]
