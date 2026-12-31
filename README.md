<p align="center">
  <img src="docs/images/banner.png" alt="Button Wizard：戴著魔法帽的小精靈坐在鍵盤按鍵上" width="100%">
</p>

<p align="center">
  <b>住在電腦裡的按鍵小精靈。</b><br>
  把重複又無聊的滑鼠、鍵盤工作交給它：你用 Python 寫下「咒語」，它就一步一步照做，做 100 次也不會累。
</p>

<p align="center">
  <img alt="Windows 10 / 11" src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB">
  <img alt="離線文字辨識" src="https://img.shields.io/badge/OCR-%E9%9B%A2%E7%B7%9A%E3%83%BB%E4%B8%AD%E6%96%87-86CAAE">
  <img alt="MCP" src="https://img.shields.io/badge/AI-MCP-BEAAED">
  <img alt="授權：個人免費使用，保留所有權利" src="https://img.shields.io/badge/License-Personal%20use%20only-lightgrey">
</p>

<p align="center">
  🌐 <b>介紹網站：<a href="https://superbwizard.allenlin.workers.dev/">superbwizard.allenlin.workers.dev</a></b><br>
  功能介紹、實際操作畫面、資訊安全注意事項
</p>

<p align="center">
  <a href="#快速開始">快速開始</a> ·
  <a href="#第一課讓小精靈說話">第一課</a> ·
  <a href="#小精靈會哪些魔法">功能</a> ·
  <a href="#文件">文件</a> ·
  <a href="#給開發者">給開發者</a> ·
  <a href="#授權">授權</a>
</p>

> **個人可以免費使用**（個人、非商業）；原始碼公開僅供閱讀，保留所有權利：
> 未經作者書面同意，不得修改、複製、散布或用於商業用途（見 [授權](#授權)）。

---

## 小精靈是什麼？

想像有一個**小精靈**住在你的電腦裡。你跟它說：「把滑鼠移到這裡、點一下、打出『你好』、按 Enter。」它就乖乖照做。

小精靈聽不懂一般的說話，它只聽得懂**咒語**。在 Button Wizard 裡，咒語就是 **Python** 程式語言；
把好幾句咒語寫在一起，就叫做一個**腳本**。

| 你想要 | 你寫的咒語 |
|---|---|
| 讓小精靈說「你好」 | `log("你好")` |
| 等 1 秒 | `sleep(1)` |
| 把滑鼠移到某個地方 | `move(500, 300)` |
| 點一下 | `click(500, 300)` |
| 打字（中文也可以） | `type_text("你好")` |
| 按 Enter 鍵 | `press("enter")` |
| 找到畫面上的「確定」並點它 | `click_text("確定")` |

**誰適合用？**

- 🧒 **小朋友**（小學三年級以上，大人陪同）：從讓小精靈說話、畫星星開始學寫程式，見 [小學生教學](docs/KIDS_GUIDE.md)。
- 🗂️ **想把電腦雜事自動化的人**：整理資料、批次處理檔案、重複的輸入工作；不會寫程式也可以先用**錄製器**錄下來。
  （個人、非商業用途免費；要在公司或組織的業務中使用，請先取得作者同意，見 [授權](#授權)。）
- 🧑‍💻 **會 Python 的人**：完整的 Python，加上前景／背景鍵鼠、找圖找色、文字辨識、視窗控制、排程，還能讓 AI 幫你寫。

---

## 小精靈會哪些魔法？

<p align="center">
  <img src="docs/images/magic-overview.svg" alt="小精靈會哪些魔法：滑鼠操作、鍵盤控制、操作錄製、找圖、找色、離線 OCR、背景操作、自動排程、AI 整合" width="90%">
</p>

| 魔法 | 可以做什麼 | 咒語範例 |
|---|---|---|
| 滑鼠操作 | 移動、點擊、雙擊、右鍵、拖曳、滾輪 | `click(100, 200)`、`drag((10, 10), (300, 200))` |
| 鍵盤控制 | 打字（直接打中文，不用切輸入法）、按鍵、組合鍵 | `type_text("你好")`、`hotkey("ctrl", "s")` |
| 操作錄製 | 看你做一次，自動寫成 Python 腳本 | 工具列「錄製」（Ctrl+R） |
| 找圖 | 在畫面上找出按鈕、圖示的位置 | `find_image("images/ok.png")` |
| 找色 | 讀某一點的顏色、在範圍裡找顏色、等顏色變化 | `color_match(500, 300, "#2ECC71")` |
| 離線文字辨識 | 讀出畫面上的中英文與數字，用文字找到按鈕並點擊 | `read_text()`、`click_text("登入")` |
| 背景操作 | 視窗被蓋住也能點擊、打字、截圖，不會搶走你的滑鼠 | `w.click(170, 88)` |
| 自動排程 | 每天、每週、每隔幾分鐘、登入後自動執行 | 腳本清單按右鍵 →「排程…」 |
| AI 整合 | 接上 Claude、Cursor 等 AI 工具，請 AI 寫、執行、除錯腳本 | 「工具 → AI 接口設定…」 |

完整的功能清單與應用情境見 [功能與應用](docs/FEATURES.md)。

---

## 安全第一：記住 F10

小精靈很聽話，**聽話到你說錯了它也會照做**。開始之前，先記住兩個鍵：

| 按鍵 | 效果 |
|---|---|
| 🛑 **F10** | 沒在執行時：開始執行。**執行中：立刻停止！** |
| ⏸️ **F9** | 暫停／繼續 |

這兩個是全域熱鍵：不管 Button Wizard 被蓋住或縮小，按下去都有效。只要覺得「怪怪的」，**馬上按 F10**。
（有些筆電要按住 **Fn** 再按 F10。）

**小精靈使用守則**

1. **執行前先存好你的作業**；小精靈在操作時，**手離開滑鼠和鍵盤**。
2. **先用 `move` 試，再改成 `click`**：不確定位置對不對時，先看滑鼠會跑到哪裡。
3. **遵守規定**：公司、學校、線上遊戲、網站服務常有禁止自動化的規定；不要用來騷擾、灌票、搶購或繞過驗證。
4. **不要執行陌生人給的腳本**：腳本就是程式，可以刪檔案、上網。拿到別人的腳本，先打開看過（小朋友請先給大人看）。
5. **注意個人資料**：分享腳本前，檢查裡面有沒有帳號、密碼、個人資料或截圖。

---

## 快速開始

> 個人、非商業用途可以免費下載執行；在公司或組織的業務中使用、修改或散布，請先取得作者同意（見 [授權](#授權)）。

### 方法一：下載發佈版（建議，不用安裝 Python）

1. 到 [Releases](../../releases) 下載 `ButtonWizard-<版本>-win64.zip`。
2. 解壓縮到**有寫入權限**的地方，例如 `D:\ButtonWizard` 或桌面（不要放在 `C:\Program Files`）。
3. 雙擊 `ButtonWizard.exe`。

> 還沒有發佈版時，可以自己打包，見 [打包發佈](#打包發佈)。

### 方法二：從原始碼執行

需要 **Python 3.11 以上**（建議 3.13）：

```powershell
git clone https://github.com/ninjaren/SuperBWizard.git
cd SuperBWizard
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

> 請用虛擬環境的 Python 執行（套件只裝在 `.venv` 裡，直接用 `py main.py` 會找不到套件）。

打開後的畫面：

```
┌─────────────────────────────────────────────────────────────┐
│ [新增腳本][儲存] [執行][暫停][停止] [錄製] [抓座標／顏色] … │ ← 工具列
├──────────┬──────────────────────────────────────────────────┤
│ hello    │  1  from bw import *                             │
│ my_first │  2                                               │ ← 編輯器（寫咒語的地方）
│          │  3  log("你好")                                   │
│ ↑        ├──────────────────────────────────────────────────┤
│ 腳本清單  │ [10:30:15] 你好                                   │ ← 日誌（小精靈說話的地方）
└──────────┴──────────────────────────────────────────────────┘
```

---

## 第一課：讓小精靈說話

1. 按工具列的「**新增腳本**」，取個名字，例如 `my_first`。
2. 把編輯器裡的文字換成：

```python
from bw import *          # 召喚小精靈：每個腳本的第一行都要有

log("你好！我是按鍵精靈！")
log("我會幫你做重複的工作。")
```

3. 按 **F10** 執行，下面的日誌就會出現這兩句話。🎉 恭喜你寫出了第一個程式！

> ⚠️ **咒語要用英文的符號**：括號 `( )`、引號 `" "`、逗號 `,`、冒號 `:` 都要是半形的。
> 打咒語前先把輸入法切成英文；引號**裡面**的文字可以是中文。
> 寫錯時日誌會出現紅字，那是小精靈在說「我看不懂」，改回來就好了。

### 第二課：打開記事本，自己打字

```python
from bw import *
import subprocess                                          # 召喚「開程式」的小幫手

subprocess.Popen("notepad.exe")                            # 打開記事本
notepad = Window.wait(class_name="Notepad", timeout=10)    # 等記事本的視窗出現，最多等 10 秒
if notepad is None:
    log("記事本沒有打開……")
    stop()

notepad.activate()                                         # 把記事本叫到最前面
sleep(0.5)
type_text("你好！這些字都是我自己打的喔！\n")
log("打完了！")
```

執行後手離開鍵盤滑鼠，看著記事本自己出現文字。✨
接下來的課程（座標、迴圈、判斷、顏色偵探、小畫家畫星星、找圖、認字……）都在 [小學生教學](docs/KIDS_GUIDE.md)；
想學得更完整，看 [完整教學](docs/TUTORIAL.md)。

---

## 做一次，讓小精靈記住

不想自己寫咒語？小精靈可以**看你做一次，自動幫你寫好**。

<p align="center">
  <img src="docs/images/recording.svg" alt="錄製流程：Ctrl+R 開始錄製 → 操作電腦 → F10 停止錄製 → F10 執行腳本" width="90%">
</p>

1. 按工具列的「**錄製**」（Ctrl+R），照平常的方式操作電腦。F9 可以暫停錄製。
2. 做完按 **F10** 停止，小精靈會把你的動作整理成易讀的 Python：點擊、拖曳、打字、組合鍵、滾輪。
3. 存成新腳本，之後按 F10 就能重播。

點在按鈕文字上的點擊，錄製器會自動改用 `click_text("確定")`：視窗換了位置也點得到。
錄好的腳本先在編輯器檢查一下，再把重複的部分改成迴圈、把等待時間調長一點，會更穩定
（見教學 [第 17 章](docs/TUTORIAL.md#17-實戰把錄製的腳本改得更穩定)）。

---

## 小精靈怎麼看螢幕？

<p align="center">
  <img src="docs/images/screen-reading.svg" alt="小精靈看螢幕的三種方法：找圖（OpenCV 比對按鈕圖片）、找色（讀取像素顏色）、讀文字（RapidOCR 辨識文字）" width="90%">
</p>

```python
from bw import *

if click_text("確定"):                    # 讀文字：找到「確定」兩個字就點它
    log("按下確定了")

pos = find_image("images/star.png")       # 找圖：沒有文字的圖示，用找圖
if pos:
    click(pos)

if color_match(500, 300, "#2ECC71", tolerance=10):   # 找色：這一點變成綠色了嗎？
    log("完成了！")

pos = wait_text("已完成", timeout=30)      # 等畫面出現「已完成」，最多等 30 秒
```

- **找圖**用 OpenCV 比對，可以調整相似度、限制搜尋範圍、灰階比對。
- **文字辨識**用 RapidOCR，**完全離線**、支援繁簡中文與英文數字，不會把畫面傳到任何地方。
  比對可以選完全相同、正規表示式、模糊比對；繁簡字通用。
- 找圖、讀字都有視窗版本（`w.find_image`、`w.read_text`），被蓋住的視窗也能看。

---

## 前景與背景：同一個點，從哪裡開始算？

<p align="center">
  <img src="docs/images/coordinates.svg" alt="前景用螢幕座標 click(170, 88)，背景用視窗內座標 w.click(170, 88)" width="90%">
</p>

| | 前景操作 | 背景操作 |
|---|---|---|
| 咒語 | `click(170, 88)` | `w.click(170, 88)` |
| 座標從哪裡算 | 螢幕左上角 | 視窗內容區的左上角（不含標題列） |
| 滑鼠會動嗎 | 會，真的移過去點 | 不會，直接把訊息送給視窗 |
| 視窗被蓋住 | 點不到 | 也點得到 |

```python
w = Window.find(class_name="Notepad")      # 用類別找視窗（也可以用標題、程式名稱）
w.click(170, 88)                           # 背景點擊：視窗內座標
w.type_text("背景打字，不會動到你的滑鼠")
```

不是每個程式都吃背景操作（很多遊戲、部分 Chrome／Electron 程式不行），這時改用前景操作或 `w.foreground_click()`。
不知道視窗的標題、類別或座標？用下面的**視窗偵測工具**。

---

## 好用的小工具

不用背座標、不用猜按鈕名稱，工具會直接產生程式碼插入編輯器：

| 工具 | 快速鍵 | 做什麼 |
|---|---|---|
| 抓座標／顏色 | Ctrl+Shift+P | 在螢幕上點一下，取得座標、顏色、底下的視窗；點在文字上會產生 `click_text(...)` |
| 截取找圖用的圖片 | Ctrl+Shift+I | 框選範圍存成圖片，插入找圖、等待圖片的程式碼 |
| 框選讀文字 | Ctrl+Shift+T | 框選範圍馬上辨識文字，插入讀字、找字、讀數字的程式碼 |
| 視窗偵測工具 | Ctrl+Shift+W | 滑鼠移到視窗或按鈕上，即時顯示標題、類別、程式、視窗內座標與控制項；F8 鎖定，產生背景操作的程式碼 |
| 插入指令 | | 用選單挑常用指令，不用記指令名稱 |

---

## 排程與腳本包

<p align="center">
  <img src="docs/images/schedule-and-package.svg" alt="排程：系統匣常駐或交給 Windows 工作排程器；腳本包 .bwpack：選擇腳本並匯出、分享檔案、預覽內容後匯入" width="90%">
</p>

**排程**：在腳本清單按右鍵 →「排程…」，設定每天、每週、每隔幾分鐘（可限定時段）、只執行一次或登入後執行。
可以選兩種執行方式：

- **Button Wizard 開著時執行**：關閉視窗時縮到系統匣，可以設定登入 Windows 時自動啟動。
- **交給 Windows 工作排程器**：Button Wizard 沒開著也會執行。

同一時間只執行一個腳本，時間撞到時會排隊；電腦睡眠錯過的時間不補執行。

**腳本包**：「檔案 → 匯出腳本包…」把一個或多個腳本（程式碼、圖片、資料檔、函式庫、說明，可選擇是否附上排程）
打包成一個 `.bwpack` 檔，傳給別人或搬到新電腦，再用「匯入腳本包…」開啟。

- 匯入前可以**先看程式碼**；同名時選「改名匯入」或「取代」（舊的移到資源回收筒）。
- 匯入的**排程一律先停用**，看過沒問題再自己打開。
- 想寫到資料夾外面的路徑、連結、加密檔、大得不合理的檔案都會被拒絕。

---

## 讓 AI 幫你寫腳本

Button Wizard 內建 **MCP**（Model Context Protocol）伺服器。接上 Claude Desktop、Claude Code、Cursor
或其他支援 MCP 的 AI 工具，就可以用平常說話的方式請 AI 幫忙：

> 幫我寫一個腳本：打開記事本，輸入今天的日期，存到桌面的「日記.txt」。

<p align="center">
  <img src="docs/images/ai-mcp.svg" alt="AI 工具（MCP 用戶端）透過 stdio 連到 MCP 代理程式，再透過具名管道連到 GUI 主程式，通過權限檢查才會呼叫工具" width="90%">
</p>

1. 「工具 → **AI 接口設定…**」勾選「開啟 AI 接口」，選擇要給 AI 的權限。
2. 按「複製」，把設定貼到 AI 工具（Claude Code 是一行 `claude mcp add ...` 指令）。
3. 開始對話。AI 會自己查指令、寫腳本、檢查語法；你允許的話還會試跑、看日誌再修正。

| 權限 | AI 可以做的事 | 預設 |
|---|---|---|
| 寫腳本 | 列出、讀取、建立、修改腳本；檢查語法；查指令參考 | 開啟 AI 接口就有 |
| 執行與除錯 | 執行腳本、執行一小段程式、停止、查看狀態、查看與設定排程 | 有，可以取消 |
| 看畫面 | 截圖、辨識畫面文字、列出視窗與控制項、取色、截取並測試找圖 | **不允許**，要另外勾選 |

- **不需要任何金鑰或帳號**：AI 和 Button Wizard 在同一台電腦上用本機連線溝通，別台電腦連不進來。
- AI **不能**讀寫腳本資料夾以外的檔案，也不能刪除、改名腳本或改 Button Wizard 的設定。
- 代理程式只負責轉送，**權限一律由主程式判斷**；隨時可以按「中斷並暫停 AI 連線」。

<p align="center">
  <img src="docs/images/ai-review.svg" alt="AI 修改確認與備份：AI 提出修改 → 備份再寫入 ai_history → 檢視差異 → 決定是否執行" width="90%">
</p>

AI 每次修改都會**先備份**；執行 AI 改過的腳本之前，會先讓你**看差異、決定要不要執行**。
排程遇到還沒確認的版本會跳過。想回到舊版，在腳本清單按右鍵 →「還原 AI 的修改」。
詳見教學 [第 23 章](docs/TUTORIAL.md#23-讓-ai-幫你寫腳本)。

---

## 魔法咒語小卡

| 分類 | 咒語 | 做什麼 |
|---|---|---|
| 必備 | `from bw import *` | 召喚小精靈（第一行） |
| 說話 | `log("你好")` | 在日誌顯示文字 |
| 等待 | `sleep(1)` | 等 1 秒 |
| 結束 | `stop()` | 結束腳本 |
| 重複 | `for i in range(5):` | 做 5 次 |
| 一直做 | `while not is_pressed("esc"):` | 一直做到按下 Esc |
| 判斷 | `if …:` ／ `elif …:` ／ `else:` | 如果／否則如果／否則 |
| 滑鼠 | `position()`、`move(x, y)`、`click(x, y)`、`double_click(x, y)`、`right_click(x, y)`、`scroll(-3)` | 滑鼠在哪、移動、點擊、雙擊、右鍵、滾輪 |
| 鍵盤 | `type_text("文字")`、`press("enter")`、`hotkey("ctrl", "s")`、`is_pressed("space")` | 打字、按鍵、組合鍵、有沒有按著 |
| 顏色 | `pixel_hex(x, y)`、`color_match(x, y, "#FF0000")` | 某一點的色碼、顏色符不符合 |
| 找圖 | `find_image("images/圖.png")`、`wait_image(...)` | 找圖、等圖出現 |
| 認字 | `read_text()`、`click_text("確定")`、`wait_text("完成")`、`read_number(...)` | 讀字、找字點擊、等字出現、讀數字 |
| 視窗 | `Window.find(...)`、`Window.wait(...)`、`w.activate()`、`w.click(x, y)` | 找視窗、等視窗、叫到最前面、背景點擊 |
| 🛑 | **F10** | **執行／緊急停止** |
| ⏸️ | **F9** | **暫停／繼續** |

每個指令的完整參數見 [指令參考](docs/REFERENCE.md)。

---

## 內建範例腳本

`scripts/` 附有 13 個範例，每一行都有中文註解，可以直接執行或打開來看：

| 腳本 | 做什麼 |
|---|---|
| `hello` | 每秒顯示滑鼠位置與顏色 |
| `point_logger` | 按 F8 連續記錄座標、顏色、視窗，產生 CSV 與程式碼 |
| `screen_watch` | 監看滑鼠附近的畫面，一有變化就提示並截圖 |
| `timed_screenshots` | 每 10 秒截圖一次，畫面沒變就略過 |
| `image_search_practice` | 把滑鼠周圍存成樣板，即時顯示找圖結果 |
| `window_tiler` | 把某個程式的所有視窗排成格子鋪滿螢幕 |
| `notepad_demo` | 背景在記事本輸入文字並讀回 |
| `notepad_names` | 把名單逐行輸入記事本並存檔 |
| `text_reader` | 讀出假收據的文字、找單號、加總金額、點擊文字 |
| `auto_clicker` | 按 F8 開始／暫停連點 |
| `key_sequence` | 按 F8 依序反覆按一組鍵 |
| `paint_spiral` | 開啟小畫家，用滑鼠畫出螺旋 |
| `keep_awake` | 上班時段每 4 分鐘把滑鼠移動 1 像素，避免閒置鎖定 |

建議的體驗順序：`hello` → `point_logger` → `image_search_practice` → `screen_watch` → `notepad_demo` →
`text_reader` → `window_tiler` → `paint_spiral` → `notepad_names`。

---

## 文件

| 文件 | 給誰看 | 內容 |
|---|---|---|
| [小學生教學](docs/KIDS_GUIDE.md) | 小朋友、完全沒寫過程式的人 | 19 課，從讓小精靈說話、畫星星到讓小精靈認字，附挑戰任務與咒語小卡 |
| [完整教學](docs/TUTORIAL.md) | 所有使用者 | 安裝、介面、Python 基礎、錄製、找圖、找色、文字辨識、背景操作、排程、分享、AI、除錯與常見問題 |
| [指令參考](docs/REFERENCE.md) | 寫腳本的人 | 每個指令的參數、預設值、回傳值與錯誤 |
| [功能與應用](docs/FEATURES.md) | 想知道能做什麼的人 | 功能總覽、應用情境、限制 |
| [架構設計](docs/ARCHITECTURE.md) | 開發者 | 模組設計、Windows 注意事項、發佈方式 |
| [AI 接口設計](docs/AI_INTERFACE_PLAN.md) | 開發者 | MCP 工具、權限分級、確認流程 |

---

## 給開發者

### 魔法工坊的運作方式

<p align="center">
  <img src="docs/images/architecture.svg" alt="架構：圖形介面（PySide6）與命令列（CLI）→ bwapp.runner 執行管理 → 獨立子行程執行腳本 → bw 函式庫（Win32 API、mss、OpenCV、RapidOCR）" width="90%">
</p>

- **`bw`**：腳本用的 Python 函式庫（鍵鼠、視窗、找圖找色、文字辨識），不依賴 Qt，也可以在一般 Python 程式裡單獨使用。
- **`bwapp`**：應用程式本體，包括圖形介面、執行管理、錄製器、排程、腳本包、AI 接口。
- **每個腳本在自己的子行程執行**：腳本當掉或無窮迴圈，不會讓主程式卡死。

### 按下 F10，發生什麼事？

<p align="center">
  <img src="docs/images/run-flow.svg" alt="主程式（bwapp.runner）啟動腳本子行程；用 Event 傳送暫停與停止，用 Queue 回傳日誌與結果" width="90%">
</p>

主程式啟動子行程執行 `main.py`，用 `Event` 傳暫停與停止，子行程用 `Queue` 回傳日誌與結果。
停止時腳本會在下一個指令立刻結束，按著的按鍵和滑鼠鍵會自動放開。

### 專案結構

```
bw/              腳本用的函式庫：滑鼠、鍵盤、視窗、截圖、找圖找色、文字辨識
bwapp/
  gui/           PySide6 介面：主視窗、編輯器、抓取工具、視窗偵測工具、錄製、排程、腳本包、AI 設定
  runner/        子行程執行器、IPC、全域熱鍵
  recorder/      錄製器：低階勾子收集事件 → 產生 Python 程式碼
  scheduler/     排程規則、引擎、Windows 工作排程器、登入時自動啟動
  ai/            AI 接口（MCP）：協定、轉送、工具、程式碼檢查、給 AI 的指南
  package.py     腳本包（.bwpack）匯出、匯入與安全檢查
  cli.py         命令列入口
scripts/         範例腳本（一個腳本一個資料夾：main.py、meta.json、images/）
docs/            使用說明與設計文件（圖片在 docs/images/）
packaging/       PyInstaller 打包設定
tests/           測試
main.py          程式入口
```

### 開發環境與測試

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest                  # 單元測試（含 GUI，使用 offscreen 模式不會跳出視窗）
.\.venv\Scripts\python.exe -m pytest -m desktop       # 桌面整合測試（會開記事本、短暫移動滑鼠）
.\.venv\Scripts\python.exe -m ruff check .            # 程式碼風格檢查
```

程式碼慣例：識別字（變數、函式、檔名）一律用英文，註解用詳細的繁體中文。

### 命令列

```powershell
.\.venv\Scripts\python.exe main.py list                          # 列出腳本
.\.venv\Scripts\python.exe main.py run hello                     # 執行腳本：F10 停止、F9 暫停/繼續
.\.venv\Scripts\python.exe main.py schedules                     # 列出所有排程與下一次執行的時間
.\.venv\Scripts\python.exe main.py inspect                       # 即時顯示滑鼠座標、顏色、游標下的視窗
.\.venv\Scripts\python.exe main.py export hello -o 分享.bwpack   # 匯出腳本包
.\.venv\Scripts\python.exe main.py import 分享.bwpack            # 匯入腳本包（同名時改名匯入，排程先停用）
.\.venv\Scripts\python.exe main.py mcp                           # MCP 伺服器（由 AI 工具啟動）
```

發佈版把 `.\.venv\Scripts\python.exe main.py` 換成 `.\ButtonWizardCLI.exe`，參數完全一樣。
結束代碼：正常結束或被停止是 0，腳本出錯是 1，參數錯誤是 2。完整用法見教學 [第 21 章](docs/TUTORIAL.md#21-命令列用法)。

### 打包發佈

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt   # 含 PyInstaller
.\.venv\Scripts\python.exe packaging\build.py
```

產出 `dist\ButtonWizard\`（資料夾版）與 `dist\ButtonWizard-<版本>-win64.zip`。解壓縮後雙擊 `ButtonWizard.exe` 即可使用，
不需要安裝 Python。設計見 [架構設計第 7 章](docs/ARCHITECTURE.md#7-發佈)。

---

## 做不到或要注意的事

- 只支援 **Windows 10／11（64 位元）**。
- 螢幕鎖定、登出時無法操作；排程要在登入 Windows 時才會執行。
- 要操作以系統管理員身分執行的程式，Button Wizard 也要以系統管理員身分執行；UAC 確認視窗無法操作。
- 換螢幕解析度、縮放比例或視窗位置後，固定座標會失準：盡量用找字、找圖、視窗內座標。
- 文字辨識不是百分之百準確，不支援驗證碼。
- 模擬鍵盤滑鼠的程式偶爾會被防毒軟體誤判，請把 Button Wizard 資料夾加入信任清單。

更多說明見 [功能與應用：做不到或要注意的事](docs/FEATURES.md#5-做不到或要注意的事)。

## 授權

Copyright (c) 2026 ninjaren. **All rights reserved.**

| | 可以嗎？ |
|---|---|
| 個人在自己的電腦上免費執行（官方發佈版，或本儲存庫未修改的原始碼） | ✅ 可以 |
| 用它撰寫、錄製、執行自己的腳本（你寫的腳本屬於你） | ✅ 可以 |
| 為了自己學習，修改附帶的範例腳本和教學裡的範例程式 | ✅ 可以 |
| 在 GitHub 上檢視、fork 本儲存庫 | ✅ 可以（GitHub 服務條款） |
| 修改 Button Wizard 本身，或拿它的程式碼做別的軟體 | ❌ 需要作者書面同意 |
| 複製、散布、轉載、販售本軟體或它的任何部分 | ❌ 需要作者書面同意 |
| 商業用途：在公司、機關、組織的業務中使用，或用來替別人提供服務 | ❌ 需要作者書面同意 |

本軟體依「現狀」提供，不附任何擔保。完整條款見 [LICENSE](LICENSE)，兩者不一致時以 LICENSE 為準；
需要其他授權，請透過 GitHub 聯絡作者。

### 第三方元件

Button Wizard 使用 [PySide6](https://doc.qt.io/qtforpython/)（LGPL-3.0）、[OpenCV](https://opencv.org/)、
[NumPy](https://numpy.org/)、[mss](https://github.com/BoboTiG/python-mss)、[RapidOCR](https://github.com/RapidAI/RapidOCR)
與 [ONNX Runtime](https://onnxruntime.ai/)，這些元件依各自的授權條款發佈，不受本專案授權條款限制。
發佈版以資料夾模式動態連結 Qt，各套件的授權檔在打包時一起複製到 `licenses\`。
