# Button Wizard 指令參考

這份文件逐一列出腳本可以使用的每個指令：完整的參數、預設值、回傳值、可能發生的錯誤與範例。
第一次使用請先看 [教學](TUTORIAL.md)，這份文件適合寫腳本時查詢。

所有指令都在腳本開頭的這一行載入：

```python
from bw import *
```

## 目錄

1. [閱讀說明](#1-閱讀說明)
2. [執行控制](#2-執行控制)：`sleep` `log` `stop` `checkpoint` `is_stopping` `script_dir` `ScriptStopped`
3. [設定](#3-設定)：`config`
4. [座標與範圍](#4-座標與範圍)：`Point` `Region`
5. [滑鼠](#5-滑鼠)：`position` `move` `move_rel` `click` `double_click` `right_click` `middle_click` `mouse_down` `mouse_up` `drag` `scroll` `hscroll` `is_button_pressed`
6. [鍵盤](#6-鍵盤)：`press` `key_down` `key_up` `hotkey` `type_text` `is_pressed`，以及[按鍵名稱](#67-按鍵名稱)
7. [螢幕與圖片](#7-螢幕與圖片)：`capture` `pixel` `pixel_hex` `screen_size` `virtual_screen` `monitors` `load_image` `save_image`
8. [找圖](#8-找圖)：`find_image` `find_all_images` `wait_image` `wait_image_gone` `image_similarity`
9. [找色](#9-找色)：`find_color` `find_all_colors` `color_match`
10. [文字辨識](#10-文字辨識)：`ocr` `read_text` `find_text` `find_all_text` `click_text` `wait_text` `wait_text_gone` `read_number` `read_numbers` `TextResult`
11. [視窗](#11-視窗)：`Window` `WindowError` `find_window` `find_windows` `wait_window` `foreground_window`
12. [腳本可以使用的模組](#12-腳本可以使用的模組)
13. [AI 接口的工具](#13-ai-接口的工具)：給 AI 工具用的，寫腳本用不到
14. [索引](#14-索引)

---

## 1. 閱讀說明

### 1.1 參數的寫法

每個指令會先列出它的**完整寫法**，例如：

```
click(x=None, y=None, button="left", clicks=1, interval=None)
```

- `=` 後面是**預設值**：不寫這個參數時就用預設值。所以 `click()`、`click(100, 200)`、`click(100, 200, clicks=2)` 都可以。
- 參數可以照順序寫（`click(100, 200)`），也可以寫名字（`click(x=100, y=200)`）。
  後面的參數建議寫名字，比較容易看懂：`click(100, 200, button="right")`。
- 預設值是 `None` 的參數，代表「沒指定時有特別的處理」，說明裡會寫清楚。

### 1.2 共通的參數型別

| 型別 | 可以傳入 | 範例 |
|---|---|---|
| 座標 | 兩個整數 `x, y`；或一個 `Point`；或 `(x, y)` | `click(100, 200)`、`click(pos)`、`click((100, 200))` |
| 範圍（region） | `(left, top, width, height)` 或 `Region` | `(0, 0, 800, 600)`、`monitors()[0]` |
| 顏色 | `"#RRGGBB"`、`"RRGGBB"` 或 `(r, g, b)`，每個值 0～255 | `"#FF8800"`、`(255, 136, 0)` |
| 樣板（找圖用的圖） | 圖片檔路徑（相對於腳本資料夾），或 `capture()`、`load_image()` 得到的圖片 | `"images/確定.png"` |
| 按鍵 | 按鍵名稱字串（不分大小寫）、單一字元，或虛擬鍵碼整數 | `"enter"`、`"a"`、`"!"`、`0x87` |
| 滑鼠鍵 | `"left"`、`"right"`、`"middle"`、`"x1"`、`"x2"` | `button="right"` |
| 秒數 | 整數或小數 | `0.5` 就是 500 毫秒 |

### 1.3 兩種座標

- **螢幕座標**：主螢幕左上角是 `(0, 0)`，單位是實際像素，多螢幕時可能是負數。前景指令（`click`、`find_image`…）都用這種。
- **視窗內座標**：視窗內容區（不含標題列、邊框）左上角是 `(0, 0)`。`Window` 物件的方法（`w.click`、`w.find_image`…）都用這種。

### 1.4 停止與暫停

所有指令都會先檢查使用者是否按了停止（F10）或暫停（F9）：
按了停止，指令會丟出 `ScriptStopped` 讓腳本結束；暫停時會在指令開始前停住，直到繼續。
`sleep()` 和所有「等待」類的指令在等待期間也會持續檢查。

### 1.5 錯誤

指令失敗時會丟出 Python 的例外（錯誤），腳本會停止並在日誌顯示錯誤訊息。常見的錯誤種類：

| 錯誤 | 什麼時候發生 |
|---|---|
| `ValueError` | 參數的值不對，例如不認識的按鍵名稱、顏色格式錯誤、範圍的寬高是 0 |
| `TypeError` | 參數少了或型別不對，例如 `color_match(100, 200)` 沒給顏色 |
| `FileNotFoundError` | 找不到圖片檔 |
| `OSError` | Windows 拒絕模擬輸入，通常是目標程式以系統管理員身分執行 |
| `WindowError` | 視窗操作失敗，例如視窗已經關閉、最小化的視窗無法截圖 |

想自己處理錯誤時，用 `try / except`（見教學 [5.13](TUTORIAL.md#513-處理錯誤try--except)）。

---

## 2. 執行控制

### `sleep(seconds)`

延遲指定的秒數。

| 參數 | 說明 |
|---|---|
| `seconds` | 秒數，可以是小數（`0.5` = 500 毫秒）。0 或負數會立刻返回 |

- 等待期間按 F10 會立刻停止腳本；按 F9 暫停的時間**不算**在延遲裡，繼續後會等完剩下的時間。
- 請用這個 `sleep()`，不要用 `time.sleep()`：後者等待中無法停止。

```python
sleep(1.5)
```

### `log(*args, level="info", sep=" ")`

在日誌輸出一行訊息。

| 參數 | 預設 | 說明 |
|---|---|---|
| `*args` | | 要輸出的內容，可以放多個，任何型別都可以（會轉成文字） |
| `level` | `"info"` | 等級：`"debug"`（灰色）、`"info"`（黑色）、`"warning"`（橘色）、`"error"`（紅色） |
| `sep` | `" "` | 多個內容之間的分隔文字 |

```python
log("位置", position(), "顏色", pixel_hex(100, 200))
log("找不到按鈕", level="warning")
log("a", "b", "c", sep=", ")          # a, b, c
```

- 日誌面板會在每一行前面自動加上時間（`[14:03:27]`），不需要自己印時間；要日期才需要自己加。
- `print()` 的內容也會出現在日誌裡。

### `stop()`

結束腳本，效果和使用者按 F10 一樣。日誌會顯示「已停止」，命令列的結束代碼是 0。
`try / finally` 的 `finally` 區塊仍然會執行。

```python
if find_image("images/錯誤.png"):
    log("出現錯誤畫面", level="error")
    stop()
```

### `checkpoint()`

檢查停止與暫停：已經按了停止就結束腳本；暫停中就在這裡等到繼續。
所有 bw 指令都會自動檢查，只有在**很長、而且完全沒有呼叫任何 bw 指令**的計算迴圈裡才需要自己呼叫。

```python
for i in range(10_000_000):
    if i % 10000 == 0:
        checkpoint()
```

### `is_stopping()` → `bool`

是否已經被要求停止。和 `checkpoint()` 不同，它只回傳 `True`／`False`，不會結束腳本，
適合在你想自己決定怎麼收尾時使用。

### `script_dir()` → `Path`

目前腳本的資料夾（`pathlib.Path`）。腳本執行時，目前資料夾本來就是腳本資料夾，所以相對路徑都以它為準；
需要完整路徑時才用這個。

```python
path = script_dir() / "資料" / "名單.txt"
```

### `ScriptStopped`

腳本被要求停止時丟出的例外。它**不屬於** `Exception`，所以 `except Exception:` 不會攔到它，F10 一定停得下來。
請不要寫 `except BaseException:` 或沒有指定種類的 `except:`，否則會攔下停止。

---

## 3. 設定

### `config`

全域設定，在腳本裡修改，只影響這次執行。

| 設定 | 預設值 | 說明 |
|---|---|---|
| `config.click_delay` | `0.03` | 點擊時按下到放開的間隔（秒） |
| `config.double_click_interval` | `0.08` | 連點（`clicks=n`、`double_click`）每下之間的間隔（秒） |
| `config.key_delay` | `0.02` | 按鍵按下到放開的間隔（秒），也用於 `hotkey` 每個鍵之間 |
| `config.type_interval` | `0.01` | `type_text` 每個字之間的間隔（秒） |
| `config.move_duration` | `0.0` | `move`、`click` 等移到目標的時間（秒）；0 = 瞬間移動 |
| `config.image_confidence` | `0.9` | 找圖沒有指定 `confidence` 時的相似度門檻（0～1） |
| `config.key_mode` | `"vk"` | 前景按鍵的送法：`"vk"`（虛擬鍵碼，一般程式）或 `"scancode"`（掃描碼，部分遊戲需要） |
| `config.send_timeout_ms` | `1000` | 背景操作使用 `send_mode="send"` 時，最多等目標程式處理多久（毫秒） |
| `config.ocr_min_score` | `0.5` | 文字辨識的信心分數門檻（0～1）；字比較模糊、常常找不到時調低 |
| `config.ocr_scale` | `1.0` | 文字辨識前把圖片放大幾倍；字很小（小於約 10 像素高）時設 `2` |
| `config.ocr_variants` | `True` | 找文字時繁體、簡體視為相同（「下載」也找得到「下载」） |
| `config.ocr_convert` | `"auto"` | 辨識結果統一成哪一種中文：`"auto"` = 依 Windows 顯示語言（台灣、香港 → 繁體；中國、新加坡 → 簡體；其他不轉）、`"traditional"`、`"simplified"`、`None` = 不轉。其他值在辨識時 `ValueError` |

```python
config.click_delay = 0.05
config.key_mode = "scancode"
```

---

## 4. 座標與範圍

### `Point(x, y)`

一個座標點。`position()`、`find_image()` 等指令回傳的就是 `Point`。它可以當成 `(x, y)` 使用。

| 屬性／方法 | 說明 |
|---|---|
| `p.x`、`p.y` | 座標值 |
| `p.offset(dx=0, dy=0)` | 回傳往右 `dx`、往下 `dy` 之後的新 `Point`（原本的不變） |

```python
pos = position()
x, y = pos                      # 拆成兩個變數
click(pos.offset(10, 0))        # 往右 10 像素
```

### `Region(left, top, width, height)`

一個矩形範圍。所有接受 `region` 的指令也接受一般的 `(left, top, width, height)`。

| 屬性／方法 | 說明 |
|---|---|
| `r.left`、`r.top`、`r.width`、`r.height` | 左上角與寬高 |
| `r.right`、`r.bottom` | 右邊界、下邊界（`left + width`、`top + height`，不包含在範圍內） |
| `r.center` | 中心點（`Point`） |
| `r.contains(x, y)` | `(x, y)` 是否在範圍內 |

```python
r = Window.find(title="記事本").rect
click(r.center)
```

---

## 5. 滑鼠

這一章都是**前景操作**：真的移動滑鼠游標，座標都是螢幕座標。

### `position()` → `Point`

滑鼠目前的位置。

### `move(x, y=None, duration=None)`

把滑鼠移到 `(x, y)`。

| 參數 | 預設 | 說明 |
|---|---|---|
| `x, y` | | 目標座標（見 [1.2](#12-共通的參數型別)） |
| `duration` | `None` | 移動花的秒數。0 = 瞬間；大於 0 會沿平滑曲線移動。`None` = 使用 `config.move_duration` |

```python
move(300, 200)
move(pos, duration=0.5)
```

### `move_rel(dx, dy)`

從目前位置往右 `dx`、往下 `dy` 像素（負數就是往左、往上）。
送出的是「移動量」，3D 遊戲轉視角需要用這個；實際距離會受 Windows 滑鼠加速影響。

### `click(x=None, y=None, button="left", clicks=1, interval=None)`

點擊滑鼠。

| 參數 | 預設 | 說明 |
|---|---|---|
| `x, y` | `None` | 點擊位置。不給就在目前位置點，給了會先移過去（移動速度依 `config.move_duration`） |
| `button` | `"left"` | 滑鼠鍵：`"left"`、`"right"`、`"middle"`、`"x1"`、`"x2"` |
| `clicks` | `1` | 點幾下 |
| `interval` | `None` | 多下之間的間隔秒數。`None` = 使用 `config.double_click_interval` |

錯誤：`button` 不認識時 `ValueError`。

```python
click()
click(100, 200)
click(pos, button="right")
click(100, 200, clicks=3, interval=0.2)
```

### `double_click(x=None, y=None, button="left")`

雙擊，等同 `click(x, y, button=button, clicks=2)`。

### `right_click(x=None, y=None)`

點右鍵，等同 `click(x, y, button="right")`。

### `middle_click(x=None, y=None)`

點中鍵（按下滾輪），等同 `click(x, y, button="middle")`。

### `mouse_down(button="left")`、`mouse_up(button="left")`

在目前位置按下／放開滑鼠鍵。按下後記得放開；腳本結束、出錯或被停止時，沒放開的鍵會自動放開。

```python
move(100, 100)
mouse_down()
move(400, 300, duration=0.5)
mouse_up()
```

### `drag(start, end, button="left", duration=0.3)`

從 `start` 按住拖曳到 `end` 再放開。

| 參數 | 預設 | 說明 |
|---|---|---|
| `start` | | 起點座標，例如 `(100, 100)` 或 `Point` |
| `end` | | 終點座標 |
| `button` | `"left"` | 用哪個滑鼠鍵拖曳 |
| `duration` | `0.3` | 從起點移到終點花的秒數 |

```python
drag((100, 100), (400, 300))
drag(find_image("images/檔案.png"), (800, 500), duration=1.0)
```

### `scroll(clicks, x=None, y=None)`

垂直捲動滾輪。

| 參數 | 預設 | 說明 |
|---|---|---|
| `clicks` | | 捲幾格。**正數往上、負數往下** |
| `x, y` | `None` | 給了座標會先移過去再捲（滾輪會送給游標底下的視窗） |

### `hscroll(clicks, x=None, y=None)`

水平捲動。正數往右、負數往左，其他同 `scroll`。

### `is_button_pressed(button="left")` → `bool`

這個滑鼠鍵目前是否按著（包含使用者實際按的）。

---

## 6. 鍵盤

這一章都是**前景操作**：按鍵會送到最前面的視窗。

### `press(key, times=1, interval=0.05)`

按一下按鍵（按下再放開）。

| 參數 | 預設 | 說明 |
|---|---|---|
| `key` | | 按鍵（見 [6.7 按鍵名稱](#67-按鍵名稱)） |
| `times` | `1` | 按幾次 |
| `interval` | `0.05` | 多次之間的間隔秒數 |

- 需要 Shift 的字元（大寫字母、`"!"`、`"@"`…）會自動加上 Shift。
- 錯誤：按鍵名稱不認識，或目前的鍵盤配置打不出這個字元時 `ValueError`（打不出的字元請用 `type_text`）。

```python
press("enter")
press("down", times=5)
press("A")                # Shift + A
press(0x87)               # 用虛擬鍵碼：F24
```

### `key_down(key)`、`key_up(key)`

按下不放／放開按鍵。按下後記得放開；腳本結束、出錯或被停止時，沒放開的鍵會自動放開。
暫停（F9）時**不會**放開。

```python
key_down("shift")
press("right", times=5)   # 選取 5 個字
key_up("shift")
```

### `hotkey(*keys)`

組合鍵：依序按下所有按鍵，再反向依序放開。中途被停止時，已按下的鍵一樣會放開。

錯誤：沒有給任何按鍵時 `ValueError`。

```python
hotkey("ctrl", "c")
hotkey("ctrl", "shift", "esc")
hotkey("win", "d")
```

### `type_text(text, interval=None)`

輸入一段文字，支援中文、日文、表情符號等任何字元。

| 參數 | 預設 | 說明 |
|---|---|---|
| `text` | | 要輸入的文字。`\n` 會按 Enter，`\t` 會按 Tab |
| `interval` | `None` | 每個字之間的間隔秒數。`None` = 使用 `config.type_interval` |

- 直接送出字元，**不經過輸入法**，也不受大小寫鎖定影響。
- 打字期間會暫時關閉有焦點的視窗的中文輸入法，打完恢復原狀；否則注音等輸入法會把全形標點攔進組字區，造成標點錯位、換行消失。
- 少數程式仍會攔截輸入，遇到掉字時把輸入法切到英文模式。

### `is_pressed(key)` → `bool`

這個按鍵目前是否按著（包含使用者實際按的）。

```python
if is_pressed("ctrl"):
    log("Ctrl 按著")
```

### 6.7 按鍵名稱

名稱不分大小寫。同一列用「／」隔開的是同一個鍵的不同寫法。

| 類別 | 名稱 |
|---|---|
| 字母 | `a`～`z`（大寫 `A`～`Z` 會自動加 Shift） |
| 數字 | `0`～`9` |
| 符號 | 鍵盤上打得出的單一字元，例如 `;` `,` `.` `/` `-` `=` `[` `]`；需要 Shift 的（`!` `@` `?`…）會自動加 Shift |
| 功能鍵 | `f1`～`f24` |
| 修飾鍵 | `ctrl`／`control`、`shift`、`alt`／`menu`、`win`／`lwin`、`rwin` |
| 左右分開的修飾鍵 | `lctrl`、`rctrl`、`lshift`、`rshift`、`lalt`、`ralt` |
| 常用鍵 | `enter`／`return`、`esc`／`escape`、`tab`、`space`、`backspace`、`delete`／`del`、`insert`／`ins` |
| 方向與翻頁 | `up`、`down`、`left`、`right`、`home`、`end`、`pageup`／`pgup`、`pagedown`／`pgdn` |
| 鎖定鍵 | `capslock`、`numlock`、`scrolllock` |
| 數字鍵盤 | `num0`～`num9`／`numpad0`～`numpad9`、`add`、`subtract`、`multiply`、`divide`、`decimal`、`separator` |
| 其他 | `printscreen`／`prtsc`、`pause`、`apps`／`contextmenu`（選單鍵） |
| 多媒體 | `volumeup`、`volumedown`、`volumemute`、`playpause`、`nexttrack`、`prevtrack`、`stop` |
| 虛擬鍵碼 | 任何整數，例如 `0x0D`（Enter）、`0x87`（F24） |

---

## 7. 螢幕與圖片

圖片在 Button Wizard 裡是 numpy 陣列（OpenCV 的 BGR 格式，形狀是 `(高, 寬, 3)`）。
一般不需要直接處理它，只要在 `capture()`、`save_image()`、`find_image()` 之間傳遞即可。

### `capture(region=None)` → 圖片

螢幕截圖。

| 參數 | 預設 | 說明 |
|---|---|---|
| `region` | `None` | 截取範圍。`None` = 所有螢幕（整個虛擬桌面） |

不指定範圍時，圖片的左上角是虛擬桌面的左上角；副螢幕在主螢幕左邊或上面時，它**不是**螢幕座標 `(0, 0)`。

```python
img = capture((0, 0, 800, 600))
log(img.shape)                    # (600, 800, 3)
```

### `pixel(x, y=None)` → `(r, g, b)`

螢幕上某一點的顏色。

### `pixel_hex(x, y=None)` → `"#RRGGBB"`

同上，回傳色碼字串（大寫），例如 `"#3C7FB1"`。

### `screen_size()` → `(寬, 高)`

主螢幕的大小（實際像素）。

### `virtual_screen()` → `Region`

所有螢幕合起來的外框範圍。

### `monitors()` → `list[Region]`

每個螢幕各自的範圍（螢幕座標）。第一個**不一定**是主螢幕；主螢幕是包含 `(0, 0)` 的那一個。

```python
for i, m in enumerate(monitors()):
    log(i, m, "主螢幕" if m.contains(0, 0) else "")
```

### `load_image(path)` → 圖片

讀取圖片檔，支援中文路徑；相對路徑以腳本資料夾為準。

錯誤：檔案不存在時 `FileNotFoundError`；不是圖片或檔案損毀時 `ValueError`。

### `save_image(img, path)` → `Path`

把圖片存檔，副檔名決定格式（`.png`、`.jpg`、`.bmp`），支援中文路徑；相對路徑以腳本資料夾為準。
回傳實際存檔的完整路徑。

```python
save_image(capture(), "截圖.png")
save_image(Window.find(title="記事本").capture(), "記事本.png")
```

---

## 8. 找圖

在螢幕（或一張圖片）裡找出樣板圖的位置。回傳的是**圖片中心點**的座標，可以直接拿去點擊。

**共通參數**：

| 參數 | 預設 | 說明 |
|---|---|---|
| `template` | | 樣板：圖片檔路徑或圖片（見 [1.2](#12-共通的參數型別)） |
| `region` | `None` | 只在這個範圍找。`None` = 所有螢幕。範圍越小越快、越不容易找錯 |
| `confidence` | `None` | 相似度門檻 0～1，達到才算找到。`None` = 使用 `config.image_confidence`（0.9） |
| `grayscale` | `False` | 轉成灰階再比對：比較快，但無法分辨形狀相同、顏色不同的圖 |
| `source` | `None` | 在這張圖片裡找，而不是截取螢幕。回傳的座標是這張圖片裡的座標 |

**比對方式**：比較的是「明暗變化的形狀」，所以同一張圖整體變亮或變暗仍然算相似。
整塊純色、沒有花紋的樣板會改成比較實際顏色。

**錯誤**：樣板檔案不存在時 `FileNotFoundError`；範圍的寬或高 ≤ 0 時 `ValueError`。
樣板比搜尋範圍還大時不會出錯，只是一定找不到。

### `find_image(template, region=None, confidence=None, grayscale=False, source=None)` → `Point` 或 `None`

找出最相似的位置；沒有達到門檻就回傳 `None`。

```python
pos = find_image("images/確定.png", region=(800, 500, 400, 300), confidence=0.85)
if pos:
    click(pos)
```

### `find_all_images(template, region=None, confidence=None, grayscale=False, source=None, max_results=100)` → `list[Point]`

找出所有達到門檻的位置，依相似度由高到低排列；一個都沒有時回傳空清單 `[]`。
同一個目標不會重複出現。`max_results` 是最多回傳幾個。

```python
for p in find_all_images("images/星星.png"):
    click(p)
    sleep(0.2)
```

### `wait_image(template, timeout=10.0, interval=0.2, region=None, confidence=None, grayscale=False)` → `Point` 或 `None`

等圖片出現，出現就回傳位置；超過 `timeout` 秒還沒出現就回傳 `None`。

| 參數 | 預設 | 說明 |
|---|---|---|
| `timeout` | `10.0` | 最多等幾秒。**0 或負數 = 一直等**，直到出現或腳本被停止 |
| `interval` | `0.2` | 每隔幾秒檢查一次 |

其他參數同共通參數（沒有 `source`）。

### `wait_image_gone(template, timeout=10.0, interval=0.2, region=None, confidence=None, grayscale=False)` → `bool`

等圖片消失。消失回傳 `True`；超過 `timeout` 秒還在就回傳 `False`。`timeout` 為 0 或負數時一直等。

```python
if not wait_image_gone("images/載入中.png", timeout=60):
    log("載入超過 60 秒", level="error")
```

### `image_similarity(template, region=None, grayscale=False, source=None)` → `float`

範圍內**最高的相似度**（0～1），不論有沒有達到門檻。用來決定 `confidence` 要設多少。

```python
log(image_similarity("images/確定.png"))     # 例如 0.93
```

---

## 9. 找色

顏色的寫法見 [1.2](#12-共通的參數型別)。`tolerance`（容許色差）是 R、G、B **各自**可以差多少（0～255），
三個都在範圍內才算符合。

### `find_color(color, region=None, tolerance=0, source=None)` → `Point` 或 `None`

找出第一個符合的點（由上而下、由左而右掃描）。沒有就回傳 `None`。
`region`、`source` 的意思同找圖；不給 `region` 會掃描所有螢幕，比較慢。

```python
pos = find_color("#00FF00", region=(0, 0, 800, 600), tolerance=10)
```

### `find_all_colors(color, region=None, tolerance=0, source=None, max_results=1000)` → `list[Point]`

找出所有符合的點，最多 `max_results` 個，順序同 `find_color`。

### `color_match(x, y, color, tolerance=0)` → `bool`

螢幕上某一點的顏色是否符合。座標也可以用一個 `Point`／`(x, y)`，這時顏色是第二個參數：

```python
color_match(100, 200, "#FF0000")
color_match(pos, "#FF0000", tolerance=10)
```

錯誤：沒有給顏色時 `TypeError`；顏色格式錯誤時 `ValueError`。

---

## 10. 文字辨識

從螢幕（或一張圖片）中辨識文字，完全離線，支援繁體中文、簡體中文、英文與數字。
第一次呼叫時要載入辨識模型，會多花約 1 秒；每個腳本各自載入一次。

**共通參數**：

| 參數 | 預設 | 說明 |
|---|---|---|
| `region` | `None` | 只辨識這個範圍。`None` = 所有螢幕（可能要 2～3 秒）。**辨識時間和範圍內的文字量成正比，請盡量指定** |
| `min_score` | `None` | 信心分數門檻 0～1，低於門檻的結果忽略。`None` = 使用 `config.ocr_min_score`（0.5） |
| `source` | `None` | 辨識這張圖片，而不是截取螢幕。回傳的座標是這張圖片裡的座標 |

**比對參數**（`find_text`、`find_all_text`、`click_text`、`wait_text`、`wait_text_gone`）：

| 參數 | 預設 | 說明 |
|---|---|---|
| `text` | | 要找的文字 |
| `exact` | `False` | `True` = 整行要完全相同；`False` = 某一行包含這段文字就算 |
| `regex` | `False` | `True` = `text` 是正規表示式（Python `re` 語法），比對時保留空白 |
| `ignore_case` | `False` | 不分英文大小寫 |
| `fuzzy` | `False` | 模糊比對，**只能用名稱指定**（`fuzzy=True`）。`True` = 相似度 0.75；也可以給 0～1 的相似度。允許的錯字數 = `int(字數 × (1 − 相似度))`，所以 `True` 時 2～3 個字 0 個、4～7 個字 1 個、8～11 個字 2 個。認錯、多一個字、少一個字各算一個（編輯距離） |

**比對規則**：全形與半形視為相同（NFKC 正規化）；繁體與簡體視為相同（`config.ocr_variants`）；一般比對會忽略空白；
回傳的是**符合的那一段文字本身**的位置，不是整行的中心，`text` 是畫面上實際的字（模糊比對時可能和要找的字不同）。
結果依閱讀順序（由上到下、由左到右）排列。
`exact=True` 加 `fuzzy` 時比對整行；`regex=True` 時繁簡同樣視為相同，但不能加 `fuzzy`。

辨識出的文字會依 `config.ocr_convert` 統一成繁體或簡體（一個字換一個字，位置不變），
只轉「不是這種中文會用的字」：轉繁體時「下载」→「下載」，但「台」「里」「后」不改；所有指令（`ocr`、`read_text`、找字）都一樣。

**錯誤**：範圍的寬或高 ≤ 0 時 `ValueError`；`regex=True` 又給 `fuzzy`、或 `fuzzy` 不在 0～1 時 `ValueError`（不必等到辨識）；缺少辨識元件時 `RuntimeError`。辨識不到文字不會出錯，只會回傳空的結果。

### `TextResult`

辨識結果。可以直接當成座標使用（代表文字的中心點）：`click(result)`、`move(result)`、`x, y = result`。

| 屬性 | 型別 | 說明 |
|---|---|---|
| `text` | `str` | 文字內容：`find_text` 系列是符合的那一段（保留原本的空白與大小寫），`ocr()` 是整行 |
| `region` | `Region` | 文字的範圍 |
| `center`、`x`、`y` | `Point`、`int` | 中心點 |
| `score` | `float` | 信心分數 0～1 |
| `line` | `str` | 所在的整行文字 |

### `ocr(region=None, min_score=None, source=None)` → `list[TextResult]`

辨識範圍內的所有文字，每一行一個結果，依閱讀順序排列；沒有文字時回傳 `[]`。

```python
for item in ocr((0, 0, 800, 600)):
    log(item.text, round(item.score, 2), item.region)
```

### `read_text(region=None, min_score=None, source=None)` → `str`

讀出範圍內的文字。同一列的結果用空白隔開，不同列用換行 `\n` 隔開；沒有文字時回傳 `""`。

```python
message = read_text((500, 300, 400, 60))
```

### `find_text(text, region=None, exact=False, regex=False, ignore_case=False, min_score=None, source=None)` → `TextResult` 或 `None`

找出第一個符合的文字（閱讀順序最前面的）；找不到回傳 `None`。

```python
pos = find_text("確定", region=(800, 500, 400, 300))
if pos:
    click(pos)
order = find_text(r"A-\d+", regex=True)     # order.text 例如 "A-20261215"
sent = find_text("傳送訊息", fuzzy=True)     # 「傅送訊息」也算，sent.text == "傅送訊息"
```

### `find_all_text(text, region=None, exact=False, regex=False, ignore_case=False, min_score=None, source=None)` → `list[TextResult]`

找出所有符合的文字，同一行出現兩次也會各算一個；一個都沒有時回傳 `[]`。

### `click_text(text, region=None, button="left", clicks=1, exact=False, regex=False, ignore_case=False, min_score=None)` → `TextResult` 或 `None`

找到文字就用前景滑鼠點擊它的中心，回傳找到的結果；找不到時**不點**，回傳 `None`。`button`、`clicks` 同 `click()`。

```python
if not click_text("下一步"):
    log("找不到「下一步」", level="error")
    stop()
```

### `wait_text(text, timeout=10.0, interval=0.5, region=None, exact=False, regex=False, ignore_case=False, min_score=None)` → `TextResult` 或 `None`

等文字出現，出現就回傳結果；超過 `timeout` 秒還沒出現就回傳 `None`。

| 參數 | 預設 | 說明 |
|---|---|---|
| `timeout` | `10.0` | 最多等幾秒。**0 或負數 = 一直等**，直到出現或腳本被停止 |
| `interval` | `0.5` | 兩次辨識之間額外等待的秒數（辨識本身也要時間） |

### `wait_text_gone(text, timeout=10.0, interval=0.5, region=None, exact=False, regex=False, ignore_case=False, min_score=None)` → `bool`

等文字消失。消失回傳 `True`；超過 `timeout` 秒還在就回傳 `False`。`timeout` 為 0 或負數時一直等。

### `read_number(region=None, min_score=None, source=None)` → `int`、`float` 或 `None`

讀出範圍內的第一個數字；沒有數字時回傳 `None`。整數回傳 `int`，有小數點回傳 `float`。

- 千分位逗號會去掉（`12,345` → `12345`），只有三位一組時才算千分位（`1,2` → `1` 和 `2`）。
- 全形數字也可以（`１２３` → `123`）。
- 負號前面緊接文字或數字時當作連字號（`A-2026-007` → `2026`、`7`）。

```python
gold = read_number((1700, 20, 120, 30))
if gold is not None and gold >= 1000:
    log("錢夠了")
```

### `read_numbers(region=None, min_score=None, source=None)` → `list[int | float]`

讀出範圍內的所有數字，依閱讀順序排列；規則同 `read_number`。

```python
numbers = read_numbers((50, 20, 120, 24))     # 「87/100」→ [87, 100]
```

---

## 11. 視窗

### 11.1 `Window`

代表一個視窗，或視窗裡的一個控制項（按鈕、文字框）。通常用 `Window.find()` 取得，不需要自己建立。

```
Window(hwnd, send_mode="post")
```

| 參數 | 預設 | 說明 |
|---|---|---|
| `hwnd` | | 視窗代碼（Windows 給每個視窗的編號）。0 會丟出 `WindowError` |
| `send_mode` | `"post"` | 背景操作的送訊息方式：`"post"` 送出就繼續（快、不會卡住）；`"send"` 等目標程式處理完才繼續（部分程式只接受這種）。同一個視窗不要中途切換 |

兩個 `Window` 是同一個視窗時 `==` 成立，也可以放進 `set` 或當作 `dict` 的鍵。

```python
w = Window.find(title="記事本")
w2 = Window(w.hwnd, send_mode="send")    # 同一個視窗，改用 send 模式
```

### 11.2 找視窗

**找視窗的條件**（可以同時給多個，必須全部符合；沒給的條件不檢查）：

| 參數 | 預設 | 說明 |
|---|---|---|
| `title` | `None` | 標題。預設是「包含」這段文字（不分大小寫） |
| `class_name` | `None` | 視窗類別名稱，必須完全相同（不分大小寫）。可以用「工具 → 視窗偵測工具」查詢 |
| `process` | `None` | 執行檔名稱，例如 `"notepad.exe"` 或 `"notepad"`（不分大小寫） |
| `pid` | `None` | 行程 ID |
| `exact` | `False` | `True` 時標題必須完全相同 |
| `visible_only` | `True` | 只找看得見的視窗 |

只會找**頂層視窗**（一般說的「視窗」）。視窗裡的控制項請用 `w.children()`、`w.find_child()`。

#### `Window.find(title=None, class_name=None, process=None, pid=None, exact=False, visible_only=True)` → `Window` 或 `None`

找出第一個符合的視窗；沒有就回傳 `None`。

#### `Window.find_all(...)` → `list[Window]`

找出所有符合的視窗，參數同 `find`。

#### `Window.wait(title=None, class_name=None, process=None, pid=None, exact=False, timeout=10.0, interval=0.2)` → `Window` 或 `None`

等符合的視窗出現（只找看得見的）。超過 `timeout` 秒還沒出現就回傳 `None`；`timeout` 為 0 或負數時一直等。

#### `Window.foreground()` → `Window` 或 `None`

目前在最前面（有鍵盤焦點）的視窗。

#### `Window.from_point(x, y=None, root=True)` → `Window` 或 `None`

螢幕座標底下的視窗。`root=True` 回傳最外層的視窗；`root=False` 回傳那一點最深層的控制項。

#### 函式寫法

下面四個函式和上面的寫法完全相同，看你習慣哪一種：

| 函式 | 等同於 |
|---|---|
| `find_window(...)` | `Window.find(...)` |
| `find_windows(...)` | `Window.find_all(...)` |
| `wait_window(...)` | `Window.wait(...)` |
| `foreground_window()` | `Window.foreground()` |

### 11.3 視窗資訊

這些是**屬性**，不用加括號：`w.title`，不是 `w.title()`。

| 屬性 | 說明 |
|---|---|
| `w.hwnd` | 視窗代碼 |
| `w.send_mode` | 背景操作的送訊息方式 |
| `w.title` | 標題 |
| `w.class_name` | 視窗類別名稱 |
| `w.pid` | 所屬行程 ID |
| `w.thread_id` | 建立這個視窗的執行緒 ID |
| `w.process_name` | 執行檔名稱，例如 `"notepad.exe"` |
| `w.exists` | 視窗是否還存在（關閉後變成 `False`） |
| `w.is_visible`、`w.is_minimized`、`w.is_maximized`、`w.is_enabled`、`w.is_foreground` | 是否看得見、最小化、最大化、可操作、在最前面 |
| `w.rect` | 整個視窗（含標題列、邊框）在螢幕上的範圍（`Region`） |
| `w.client_size` | 內容區的 `(寬, 高)` |
| `w.client_region` | 內容區在螢幕上的範圍（`Region`） |
| `w.parent` | 上一層視窗；頂層視窗是 `None` |
| `w.root` | 最外層的視窗（自己就是頂層時回傳自己） |
| `w.text` | 控制項的文字內容（例如文字框裡的全部文字）。`title` 讀不到其他程式控制項的內容時，用這個 |

錯誤：視窗已經關閉時，讀取 `rect`、`client_size` 會丟出 `WindowError`；目標程式沒有回應時讀取 `text` 會逾時並丟出 `WindowError`。

### 11.4 視窗控制

| 方法 | 說明 |
|---|---|
| `w.activate(timeout=1.0)` → `bool` | 帶到最前面並取得焦點（最小化時會先還原）。成功回傳 `True` |
| `w.minimize()`、`w.maximize()`、`w.restore()` | 最小化、最大化、還原 |
| `w.show()`、`w.hide()` | 顯示、隱藏 |
| `w.close()` | 要求關閉，等同按右上角的 X（程式可能會問「是否儲存」） |
| `w.move_to(x, y)` | 把視窗左上角移到螢幕座標 `(x, y)`，大小不變 |
| `w.resize(width, height)` | 改變視窗大小（含邊框），位置不變 |
| `w.set_text(text)` | 直接設定控制項的文字（取代原本的全部內容） |

### 11.5 控制項與座標換算

| 方法 | 說明 |
|---|---|
| `w.children(class_name=None, title=None, exact=False)` → `list[Window]` | 列出所有子控制項（包含更深層的），可用類別名稱或文字篩選。控制項的類別、文字與順序可以用視窗偵測工具查看 |
| `w.find_child(class_name=None, title=None, exact=False)` → `Window` 或 `None` | 第一個符合的子控制項 |
| `w.client_to_screen(x, y=None)` → `Point` | 視窗內座標 → 螢幕座標 |
| `w.screen_to_client(x, y=None)` → `Point` | 螢幕座標 → 視窗內座標 |

```python
edit = w.find_child(class_name="Edit")
log(edit.text)
```

### 11.6 背景滑鼠

座標都是**視窗內座標**，不會移動真正的滑鼠。訊息會送給該座標底下最深層的控制項，按鈕之類的才會有反應。

| 方法 | 說明 |
|---|---|
| `w.click(x, y=None, button="left", clicks=1)` | 背景點擊。`button` 只支援 `"left"`、`"right"`、`"middle"` |
| `w.double_click(x, y=None, button="left")` | 背景雙擊 |
| `w.right_click(x, y=None)` | 背景右鍵 |
| `w.mouse_down(x, y=None, button="left")` | 背景按下 |
| `w.mouse_up(x, y=None, button="left")` | 背景放開 |
| `w.mouse_move(x, y=None, button=None)` | 背景移動。拖曳中要指定 `button`，代表「按著這個鍵移動」 |
| `w.scroll(clicks, x=None, y=None)` | 背景滾輪。正數往上、負數往下；不給座標就在視窗中央捲動 |
| `w.foreground_click(x, y=None, button="left", clicks=1)` | 把視窗內座標換算成螢幕座標，再用**真正的滑鼠**點擊。背景點擊無效時使用 |

錯誤：`button` 不支援時 `ValueError`；視窗已關閉、送不出訊息時 `WindowError`
（按下的動作讓視窗關閉，例如點了「確定」，之後送不出「放開」不算錯誤）。

### 11.7 背景鍵盤

| 方法 | 說明 |
|---|---|
| `w.press(key, times=1, interval=0.05)` | 背景按鍵 |
| `w.key_down(key)`、`w.key_up(key)` | 背景按下、放開 |
| `w.hotkey(*keys)` | 背景組合鍵。**多數程式無效**，因為程式看的是真實鍵盤的 Ctrl／Shift 狀態；需要時用前景的 `hotkey()` |
| `w.type_text(text, interval=None)` | 背景輸入文字，支援中文與表情符號；`interval` 預設用 `config.type_interval` |

- `w.press()` 遇到需要 Shift 的單一字元（`"A"`、`"!"`）時，會改成直接送出那個字元，結果才會正確。
- 按鍵名稱見 [6.7](#67-按鍵名稱)。

### 11.8 背景畫面

視窗被其他視窗蓋住也能截圖，但**不能是最小化**。座標都是視窗內座標，結果可以直接傳給 `w.click()`。

| 方法 | 說明 |
|---|---|
| `w.capture(client=True)` → 圖片 | 截取視窗畫面。`client=True` 只截內容區（座標和背景點擊一致）；`False` 含標題列與邊框 |
| `w.pixel(x, y=None)` → `(r, g, b)` | 某一點的顏色。每次都會重新截圖，大量取色請先 `capture()` 再用 `find_color(..., source=img)` |
| `w.find_image(template, region=None, confidence=None, grayscale=False)` → `Point` 或 `None` | 在視窗畫面中找圖 |
| `w.find_all_images(template, region=None, confidence=None, grayscale=False, max_results=100)` → `list[Point]` | 找出所有位置 |
| `w.wait_image(template, timeout=10.0, interval=0.2, region=None, confidence=None, grayscale=False)` → `Point` 或 `None` | 等圖片出現在視窗畫面中 |
| `w.find_color(color, region=None, tolerance=0)` → `Point` 或 `None` | 在視窗畫面中找色 |
| `w.ocr(region=None, min_score=None)` → `list[TextResult]` | 辨識視窗畫面中的所有文字（見 [10](#10-文字辨識)） |
| `w.read_text(region=None, min_score=None)` → `str` | 讀出視窗畫面中的文字 |
| `w.find_text(text, region=None, exact=False, regex=False, ignore_case=False, min_score=None)` → `TextResult` 或 `None` | 在視窗畫面中找文字 |
| `w.find_all_text(text, region=None, ...)` → `list[TextResult]` | 找出所有符合的文字 |
| `w.click_text(text, region=None, button="left", clicks=1, ...)` → `TextResult` 或 `None` | 找到文字就**背景點擊** |
| `w.wait_text(text, timeout=10.0, interval=0.5, region=None, ...)` → `TextResult` 或 `None` | 等文字出現在視窗畫面中 |
| `w.wait_text_gone(text, timeout=10.0, interval=0.5, region=None, ...)` → `bool` | 等文字消失 |
| （以上找字的方法都有 `fuzzy=...`，規則見 [10](#10-文字辨識)） | |
| `w.read_number(region=None, min_score=None)`、`w.read_numbers(...)` | 讀數字 |

這些方法的 `region` 也是視窗內座標。

錯誤：視窗已最小化、已關閉或大小為 0 時 `WindowError`。

### 11.9 `WindowError`

視窗操作失敗時丟出的錯誤，屬於一般的 `Exception`，可以用 `except WindowError:` 攔下：

```python
try:
    img = w.capture()
except WindowError as e:
    log("無法截圖：", e, level="warning")
```

---

## 12. 腳本可以使用的模組

| 類別 | 模組 |
|---|---|
| Button Wizard | `bw`（`from bw import *`）、`bw.keycodes`（按鍵名稱對照表 `keycodes.KEY_MAP`） |
| Python 標準函式庫 | 全部可用（例如 `time`、`datetime`、`zoneinfo`、`random`、`math`、`json`、`csv`、`re`、`pathlib`、`os`、`shutil`、`subprocess`、`webbrowser`、`sqlite3`、`urllib`），只有 `tkinter` 沒有附 |
| 內建的第三方套件 | `numpy`、`cv2`（OpenCV）、`rapidocr`（文字辨識引擎，一般用 `read_text` 等指令即可） |
| 你自己的模組 | 腳本資料夾裡的 `.py` 檔，以及 `libs\` 裡的純 Python 套件（見教學 [15.3](TUTORIAL.md#153-使用額外的-python-套件)） |

---

## 13. AI 接口的工具

這一章給**使用者**參考：開啟 AI 接口後（教學[第 23 章](TUTORIAL.md#23-讓-ai-幫你寫腳本)），AI 工具可以使用這些工具。
它們是 AI 工具呼叫的，**不是腳本裡的指令**，腳本裡不能用。工具的名稱、說明是英文（給 AI 看），回傳的訊息是繁體中文。

**寫腳本**（開啟 AI 接口就有）：

| 工具 | 做什麼 |
|---|---|
| get_environment | Button Wizard 的版本、腳本資料夾、每個螢幕的範圍與縮放比例、可以使用的套件、目前允許的權限 |
| get_guide | 給 AI 的寫腳本指南；指定主題時取出這份指令參考的一節 |
| list_scripts | 列出所有腳本（標題、說明、排程數、修改時間） |
| read_script | 讀腳本的檔案（只能讀 .py、.txt、.csv、.json、.md） |
| write_script | 建立或覆寫腳本的檔案，可以順便設定標題、說明；覆寫前備份到 `ai_history\`，寫完自動檢查 |
| edit_script | 把一段文字換成另一段（小修改用），回傳改到的行號與預覽 |
| check_script | 不執行、只檢查：語法、拼錯的指令名稱、找不到的模組、`time.sleep`／`input()` 等 |

**執行與除錯**（開啟 AI 接口就有，可以在設定取消）：

| 工具 | 做什麼 |
|---|---|
| run_script | 執行腳本，等它結束後回傳狀態、日誌、錯誤與行號；AI 改過、還沒確認的腳本先跳出確認對話框 |
| run_code | 執行一小段程式（試一個指令用）；一定先確認，除非你允許這個連線 30 分鐘內不用再問 |
| stop_script | 停止正在執行的腳本（等同按 F10） |
| get_status | 正在執行什麼、等待佇列、有沒有對話框在等你、哪些腳本還沒確認 |
| list_schedules | 列出排程與下一次執行的時間 |
| set_schedules | 設定腳本的排程；**一定先跳出對話框**，你按「套用」才會改 |

**看畫面**（要另外勾選「允許 AI 看畫面」）：

| 工具 | 做什麼 |
|---|---|
| screenshot | 截圖（全螢幕、一個範圍或一個視窗），縮小到長邊最多 1568 像素，並告訴 AI 怎麼換算回真正的座標 |
| read_screen_text | 辨識畫面上的文字，回傳每一行的文字與座標（一行裡有好幾個項目時也會分段）；純文字模型也能用 |
| list_windows | 列出視窗的標題、類別、程式名稱、位置 |
| list_controls | 列出視窗裡的控制項（按鈕、文字框）的類別、文字、位置；新式程式（瀏覽器、Electron）通常沒有 |
| get_pixel | 讀某一點的顏色 |
| get_cursor | 滑鼠的位置、顏色，以及底下的視窗與控制項 |
| capture_template | 從畫面截取一塊，存成腳本資料夾裡的 `images\*.png`（找圖用）；已經有同名檔案時先備份 |
| test_find_image | 用找圖的方式找腳本資料夾裡的圖片，回傳最相似的幾個位置與相似度，幫 AI 決定 `confidence` 與 `region` |

所有工具的動作都記在主視窗的日誌與 `logs\ai.log`（看畫面的工具只記動作，不記畫面內容）。

---

## 14. 索引

| 名稱 | 章節 |
|---|---|
| `capture` | [7](#captureregionnone--圖片) |
| `checkpoint` | [2](#checkpoint) |
| `click` | [5](#clickxnone-ynone-buttonleft-clicks1-intervalnone) |
| `click_text` | [10](#click_texttext-regionnone-buttonleft-clicks1-exactfalse-regexfalse-ignore_casefalse-min_scorenone--textresult-或-none) |
| `color_match` | [9](#color_matchx-y-color-tolerance0--bool) |
| `config`、`Config` | [3](#config) |
| `double_click` | [5](#double_clickxnone-ynone-buttonleft) |
| `drag` | [5](#dragstart-end-buttonleft-duration03) |
| `find_all_colors` | [9](#find_all_colorscolor-regionnone-tolerance0-sourcenone-max_results1000--listpoint) |
| `find_all_images` | [8](#find_all_imagestemplate-regionnone-confidencenone-grayscalefalse-sourcenone-max_results100--listpoint) |
| `find_all_text` | [10](#find_all_texttext-regionnone-exactfalse-regexfalse-ignore_casefalse-min_scorenone-sourcenone--listtextresult) |
| `find_color` | [9](#find_colorcolor-regionnone-tolerance0-sourcenone--point-或-none) |
| `find_image` | [8](#find_imagetemplate-regionnone-confidencenone-grayscalefalse-sourcenone--point-或-none) |
| `find_text` | [10](#find_texttext-regionnone-exactfalse-regexfalse-ignore_casefalse-min_scorenone-sourcenone--textresult-或-none) |
| `find_window` | [11.2](#函式寫法) |
| `find_windows` | [11.2](#函式寫法) |
| `foreground_window` | [11.2](#函式寫法) |
| `hotkey` | [6](#hotkeykeys) |
| `hscroll` | [5](#hscrollclicks-xnone-ynone) |
| `image_similarity` | [8](#image_similaritytemplate-regionnone-grayscalefalse-sourcenone--float) |
| `is_button_pressed` | [5](#is_button_pressedbuttonleft--bool) |
| `is_pressed` | [6](#is_pressedkey--bool) |
| `is_stopping` | [2](#is_stopping--bool) |
| `key_down` | [6](#key_downkeykey_upkey) |
| `key_up` | [6](#key_downkeykey_upkey) |
| `keycodes` | [12](#12-腳本可以使用的模組) |
| `load_image` | [7](#load_imagepath--圖片) |
| `log` | [2](#logargs-levelinfo-sep-) |
| `middle_click` | [5](#middle_clickxnone-ynone) |
| `monitors` | [7](#monitors--listregion) |
| `mouse_down` | [5](#mouse_downbuttonleftmouse_upbuttonleft) |
| `mouse_up` | [5](#mouse_downbuttonleftmouse_upbuttonleft) |
| `move` | [5](#movex-ynone-durationnone) |
| `move_rel` | [5](#move_reldx-dy) |
| `ocr` | [10](#ocrregionnone-min_scorenone-sourcenone--listtextresult) |
| `pixel` | [7](#pixelx-ynone--r-g-b) |
| `pixel_hex` | [7](#pixel_hexx-ynone--rrggbb) |
| `Point` | [4](#pointx-y) |
| `position` | [5](#position--point) |
| `press` | [6](#presskey-times1-interval005) |
| `read_number` | [10](#read_numberregionnone-min_scorenone-sourcenone--intfloat-或-none) |
| `read_numbers` | [10](#read_numbersregionnone-min_scorenone-sourcenone--listint--float) |
| `read_text` | [10](#read_textregionnone-min_scorenone-sourcenone--str) |
| `Region` | [4](#regionleft-top-width-height) |
| `right_click` | [5](#right_clickxnone-ynone) |
| `save_image` | [7](#save_imageimg-path--path) |
| `screen_size` | [7](#screen_size--寬-高) |
| `script_dir` | [2](#script_dir--path) |
| `ScriptStopped` | [2](#scriptstopped) |
| `scroll` | [5](#scrollclicks-xnone-ynone) |
| `sleep` | [2](#sleepseconds) |
| `stop` | [2](#stop) |
| `TextResult` | [10](#textresult) |
| `type_text` | [6](#type_texttext-intervalnone) |
| `virtual_screen` | [7](#virtual_screen--region) |
| `wait_image` | [8](#wait_imagetemplate-timeout100-interval02-regionnone-confidencenone-grayscalefalse--point-或-none) |
| `wait_image_gone` | [8](#wait_image_gonetemplate-timeout100-interval02-regionnone-confidencenone-grayscalefalse--bool) |
| `wait_text` | [10](#wait_texttext-timeout100-interval05-regionnone-exactfalse-regexfalse-ignore_casefalse-min_scorenone--textresult-或-none) |
| `wait_text_gone` | [10](#wait_text_gonetext-timeout100-interval05-regionnone-exactfalse-regexfalse-ignore_casefalse-min_scorenone--bool) |
| `wait_window` | [11.2](#函式寫法) |
| `Window` | [11.1](#111-window) |
| `WindowError` | [11.9](#119-windowerror) |
