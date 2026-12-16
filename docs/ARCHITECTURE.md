# Button Wizard 架構文件

> 通用型 Windows 按鍵精靈：能錄製、能寫腳本（腳本就是 Python）、有 GUI 編輯器、排程與多腳本管理，並打包發佈給其他人使用。

## 1. 已確定的決策

| 項目 | 決定 |
|---|---|
| 定位 | 通用工具，對標原版按鍵精靈 |
| 開發語言 | Python 3.13 |
| 腳本語言 | 直接使用 Python，腳本 `from bw import *` 取得 API |
| 背景操作 | 需要（綁定視窗後以視窗訊息操作，見第 5 節） |
| OCR | 需要，含中文；**只使用 RapidOCR**（離線、模型隨程式打包），不使用 Windows 內建 OCR |
| 發佈 | 打包給別人使用（PyInstaller 資料夾模式） |
| 排程 | 系統匣常駐排程，並可註冊到 Windows 工作排程器 |
| 命名 | 程式碼一律英文命名，不提供中文別名；註解使用詳細繁體中文 |
| GUI | PySide6（LGPL，可合法發佈） |
| 介面語言 | 繁體中文，字串集中管理以便日後加入多語系 |

## 2. 分層架構

```
┌─────────────────────────────────────────────────┐
│  GUI 主程式 (bwapp.gui, PySide6)                  │
│  腳本管理 │ 程式碼編輯器 │ 錄製器 │ 排程 │ 日誌    │
│  抓座標/抓色/截圖取模板工具 │ 系統匣常駐 │ 全域熱鍵 │
└───────────────┬─────────────────────────────────┘
                │ IPC（multiprocessing Queue + Event）
┌───────────────▼─────────────────────────────────┐
│  Script Runner (bwapp.runner)                    │
│  每個腳本一個獨立子行程，執行使用者的 main.py      │
└───────────────┬─────────────────────────────────┘
                │ from bw import *
┌───────────────▼─────────────────────────────────┐
│  bw 核心 API（腳本函式庫，可單獨使用）            │
│  mouse │ keyboard │ screen │ image │ window │ ocr │
└───────────────┬─────────────────────────────────┘
                │
     Win32 API (ctypes) │ mss │ OpenCV │ RapidOCR
```

- **bw 不依賴 bwapp**：`bw` 是純函式庫，腳本也可以直接用 `python main.py` 執行（此時沒有 Runner，停止/暫停功能不作用）。
- **Win32 一律用 ctypes 呼叫**，不依賴 pywin32，減少打包問題。

## 3. 專案結構

```
Button_Wizard/
  bw/                    # 腳本 API（給使用者腳本 import）
    _win32.py            # Win32 結構與函式宣告（ctypes）
    runtime.py           # 執行期控制：停止/暫停檢查點、sleep、log
    config.py            # 全域設定（按鍵延遲、預設相似度…）
    geometry.py          # Point、Region（不叫 types.py，避免與標準函式庫同名）
    keycodes.py          # 按鍵名稱 ↔ 虛擬鍵碼
    mouse.py             # 前景滑鼠（SendInput）
    keyboard.py          # 前景鍵盤（SendInput）
    screen.py            # 螢幕截圖、取色
    image.py             # 找圖、找色
    text_ocr.py          # 文字辨識（RapidOCR）；不叫 ocr.py，因為 bw.ocr 是給腳本用的函式名稱
    window.py            # 視窗查找、控制、背景操作
  bwapp/                 # 應用程式本體
    runner/              # 子行程執行器、IPC、全域熱鍵
    recorder/            # 錄製器：低階勾子收集事件 → 產生 Python 程式碼
    scheduler/           # 排程：規則、引擎、Windows 工作排程器、登入時自動啟動
    ai/                  # AI 接口（MCP）：協定、轉送、工具、程式碼檢查、給 AI 的指南
    gui/                 # PySide6 介面
    library.py           # 腳本庫（scripts/ 資料夾管理）
    package.py           # 腳本包（.bwpack）匯出、匯入與安全檢查
    instance.py          # 和開著的 Button Wizard 溝通（具名管道）
    logfile.py           # 附加寫入、會輪替的紀錄檔
    cli.py               # 命令列入口
  scripts/               # 使用者腳本，每個腳本一個資料夾
  tests/
  docs/
  main.py                # 程式入口
```

### 腳本資料夾格式

```
scripts/
  每日簽到/
    main.py      # 腳本本體
    meta.json    # 名稱、說明、排程
    images/      # 找圖用的模板圖
    libs/        # 腳本專用的額外 Python 套件（會加入 sys.path）
```

## 4. 執行模型（Runner）

### 為什麼每個腳本一個子行程
Python 的執行緒無法被強制終止。腳本寫成 `while True:` 而且裡面沒有呼叫任何 bw 函式時，只有獨立行程才能保證「按下熱鍵立刻停」。腳本當掉也不會影響主程式。

### 停止流程
1. 主程式設定 `stop_event`。
2. 腳本在下一個**檢查點**丟出 `ScriptStopped`。每個 bw API 呼叫和 `sleep()` 內部都是檢查點，`sleep` 會切成小段等待。
3. `ScriptStopped` 繼承 `BaseException`，所以使用者寫的 `except Exception:` 不會誤攔。
4. 子行程在 `finally` 中放開所有仍按住的按鍵與滑鼠鍵。
5. 寬限時間（預設 2 秒）內沒結束的話，主程式強制終止子行程，再掃描並放開卡住的修飾鍵與滑鼠鍵。

### 暫停
主程式設定 `pause_event`，腳本在下一個檢查點進入等待，直到恢復或停止為止。

### IPC 訊息格式（子行程 → 主程式）
所有訊息都是 tuple，第一個元素是種類：

| 訊息 | 說明 |
|---|---|
| `("status", "running")` | 腳本開始執行 |
| `("log", level, text, timestamp)` | `log()` 或 `print()` 的輸出 |
| `("error", traceback_text)` | 腳本發生例外（traceback 已裁切到只剩使用者程式碼） |
| `("exit", status)` | 結束：`finished` / `stopped` / `error` |

後續階段會加上 `("line", lineno)`，讓編輯器高亮目前執行的行（以 `sys.settrace` 實作）。

### 全域熱鍵
使用 `RegisterHotKey`（不使用鍵盤鉤子），比較不容易被防毒誤判。預設熱鍵：**F10 停止、F9 暫停/繼續**，可以自訂。

## 5. 輸入模式

### 前景模式（預設）
- `SendInput` 模擬真實輸入，任何程式都能用，但滑鼠會真的移動，目標視窗必須在最前面。
- 滑鼠移動使用絕對座標（虛擬桌面座標，支援多螢幕）。
- 文字輸入使用 `KEYEVENTF_UNICODE`，中文可以直接輸入，不受輸入法影響。
- 按鍵支援兩種送法：虛擬鍵碼（預設）與掃描碼（`config.key_mode = "scancode"`，部分遊戲需要）。
- 所有注入事件的 `dwExtraInfo` 都標上固定的值 `BW_INPUT_TAG`。錄製器目前用更廣的 `LLKHF_INJECTED` 旗標排除所有模擬輸入（包括其他程式送的），`BW_INPUT_TAG` 留給日後需要「只排除自己」時使用。

### 背景模式
先綁定視窗，再透過視窗訊息操作，使用的是**視窗內（client）座標**：

```python
w = Window.find(title="記事本")
w.click(100, 200)       # PostMessage WM_LBUTTONDOWN/UP，滑鼠不動
w.type_text("你好")      # WM_CHAR
img = w.capture()       # PrintWindow，視窗被遮住也能截
pos = w.find_image("images/ok.png")
```

- 點擊會自動找出座標下最深層的子視窗並換算座標後送出。
- 鍵盤訊息送給目標執行緒目前有焦點的子視窗（`GetGUIThreadInfo`），也可以先用 `find_child()` 指定控制項。
- `w.send_mode = "post"`（預設，非同步）或 `"send"`（SendMessageTimeout，同步）。

**已知限制**（原版按鍵精靈的後台模式也有相同限制）：
- 最小化的視窗無法截圖，因為 Windows 不會繪製最小化的視窗。
- DirectX/OpenGL 遊戲的背景截圖可能全黑，背景按鍵可能無效（遊戲使用 Raw Input）。
- 背景組合鍵（Ctrl+C 等）在多數程式中不可靠，因為目標程式是用 `GetKeyState` 判斷修飾鍵。
- 同樣的原因，背景 `press()` 遇到需要 Shift 的字元（大寫字母、`!` 等）時，會改成直接送出字元（WM_CHAR）。
- 同一個視窗不要在操作途中切換 `send_mode`：post 的訊息會排隊，send 的訊息會插隊，混用時字元順序會錯亂。
- 腳本停止時，背景按住的鍵與滑鼠鍵（`w.key_down`、`w.mouse_down`）會自動送出放開訊息。
- 「視窗偵測工具」（`gui/window_spy.py`）顯示視窗、控制項與視窗內座標，並產生背景操作的程式碼；
  目標程式吃不吃背景訊息、要用 post 還是 send，仍然要用一小段腳本實際試（工具不會自己對目標程式送訊息）。

## 6. Windows 注意事項

- **DPI**：`import bw` 時宣告 Per-Monitor DPI Aware v2，所有座標都是實體像素。
  （開發機的兩個螢幕都是 100% 縮放，125%/150% 縮放下的前景座標與背景截圖尚未實測。）
- **UIPI**：目標程式以系統管理員身分執行時，本程式也必須以系統管理員身分執行，才送得進輸入。
- **中文路徑**：OpenCV 的 `imread`/`imwrite` 不支援非 ASCII 路徑，一律改用 `np.fromfile` + `cv2.imdecode`。
- **系統編碼**：使用者電腦的地區編碼可能是 cp936/cp950，不是 UTF-8。程式中所有 `open()` 都必須明確寫 `encoding="utf-8"`；pip 讀取的 `requirements*.txt` 只能用 ASCII。

## 7. 發佈

建置指令：`.\.venv\Scripts\python.exe packaging\build.py`，產出 `dist\ButtonWizard\` 與 `dist\ButtonWizard-<版本>-win64.zip`。
設定在 `packaging\button_wizard.spec`。

```
ButtonWizard\
├── ButtonWizard.exe       圖形介面（無主控台）；也接受 run 子命令，給工作排程器靜默執行
├── ButtonWizardCLI.exe    命令列版（有主控台），兩個 exe 共用 _internal
├── _internal\             Python、Qt、OpenCV 等執行環境
├── scripts\               範例腳本；使用者的腳本也放這裡
├── docs\FEATURES.md       功能與應用說明
├── docs\KIDS_GUIDE.md     小學生教學
├── docs\TUTORIAL.md       使用教學
├── docs\REFERENCE.md      指令參考
├── licenses\              第三方授權條款與 THIRD_PARTY_NOTICES.txt
├── README.txt             給使用者的簡短說明（UTF-8 BOM，舊版記事本也能正確開啟）
└── settings.ini           第一次關閉程式後產生（可攜式：設定跟著資料夾走）
```

- **PyInstaller 資料夾模式**（不用單一 exe：每次啟動都要解壓縮很慢，也比較容易被防毒誤判；而且 LGPL 要求 Qt DLL 可以替換）。
- **完整標準函式庫**：使用者腳本是執行時才載入的，PyInstaller 分析不到它會用哪些模組，所以 spec 把整個標準函式庫都列為 hidden imports（排除 tkinter、測試套件、IDLE 等）。另外附上 `tzdata`，Windows 沒有內建時區資料庫，`zoneinfo` 需要它。
- **內建第三方套件**：numpy、opencv（headless）、mss；腳本需要其他純 Python 套件時放在腳本資料夾的 `libs/`。
- **刻意移除的檔案**（約省 100 MB）：OpenCV 的 ffmpeg 影片模組、Qt 的軟體 OpenGL、Qt Quick/QML/PDF 與網路 TLS 外掛（被用不到的 Qt 外掛連帶拉進來的），Qt 翻譯只留繁中、簡中、英文。`Qt6Network.dll` 本身保留（見第 11 節）。
- **防毒誤判**：模擬輸入加上 PyInstaller 的組合容易被標記，正式發佈前需要程式碼簽章。
- **腳本分享**：`bwapp/package.py` 匯出/匯入 `.bwpack`（zip + `bwpack.json`），見第 10 節的「腳本包」。
- **授權**：PySide6 是 LGPL，以資料夾模式動態連結發佈即可。不要使用 PyQt（GPL）。`build.py` 會自動複製各套件的授權檔到 `licenses\`。
- **放置位置**：腳本與設定都寫在程式資料夾裡，所以不能放在 `C:\Program Files`（沒有寫入權限）。

## 8. 文字辨識（bw.text_ocr）

- **引擎**：RapidOCR 3.x + ONNX Runtime，PP-OCRv6 small 偵測／辨識模型與方向分類模型都在 `rapidocr` 套件的 wheel 裡，
  執行時**不會下載**任何東西。授權 Apache-2.0（模型授權見套件內的 `MODEL_LICENSES.md`）。
- **延遲載入**：第一次呼叫 OCR 指令時才 `import rapidocr` 並建立引擎（約 1 秒），沒用到 OCR 的腳本不受影響。每個腳本行程各自一份引擎。
- **偵測縮放**：RapidOCR 預設把圖片「短邊」放大到 736 像素（`Det.limit_type=min`），對螢幕上的小範圍反而更慢更不準
  （80 像素高的範圍會變成 3680×736，實測 1.1 秒）。改為 `limit_type=max`、`limit_side_len=2000`：只縮小大圖，不放大。
  實測一行 0.05 秒、小區塊 0.15 秒、900×500 視窗 0.27 秒，且準確度更好。
- **逐字範圍**：呼叫時開 `return_word_box` + `return_single_char_box`，取得每個字的範圍，
  `find_text` 才能回傳「符合的那一段」的位置，而不是整行中心。逐字範圍不含空白，數量對不上時改用字寬比例估計。
- **比對**：NFKC 正規化（全形＝半形）、一般比對忽略空白；`regex=True` 時保留空白。回傳的文字從原始字元取回，保留空白與大小寫。
- **繁簡對照表**（`bw/_hanzi.py`）：第一次用到時呼叫 Windows 的 `LCMapStringEx`（`LCMAP_SIMPLIFIED_CHINESE`／`LCMAP_TRADITIONAL_CHINESE`），
  對 CJK 基本區、擴充 A、相容區逐字建表（約 0.02 秒，不必附帶對照檔）。三張表都是「一個字對一個字」，所以轉換後每個字的範圍仍然有效：
  - `fold`：比對用，把繁簡兩種寫法都換成同一個字（簡體），兩邊都 fold 後再比；再補上 Windows 沒處理的異體字（後／于／麼／爲…）。
  - `to_traditional`／`to_simplified`：輸出用，**只轉不在目標字集常用字裡的字**（Big5 常用字 A440–C67E、GB2312 一級字 B0A1–D7FE）。
    直接用 Windows 的轉換會把正確的繁體字「台」「里」改成「臺」「裏」；用「編得出來」判斷又會漏掉 Big5 次常用字裡的「与」。
  - 已知限制：一簡對多繁時只能選一個（「头发」→「頭發」）。
- **輸出轉換**：`_recognize` 拿到每一行文字後、建立逐字範圍前，依 `config.ocr_convert` 轉換（`"auto"` 依 `GetUserDefaultUILanguage`：
  0x0404／0x0C04／0x1404／0x7C04 → 繁體，0x0804／0x1004 → 簡體）。所有讀字指令、抓取工具、錄製器都經過這裡。
- **模糊比對**：`fuzzy` 給的相似度換算成允許的編輯距離 `int(字數 × (1 − 相似度))`，用 Sellers 演算法（編輯距離表的第 0 列全為 0，
  讓 haystack 任何位置都能當起點，每格同時記下起點）找出一行裡所有距離夠小的片段；候選依（距離、長度差、結束位置）排序後取不重疊的。
  `exact=True` 時直接算整行的編輯距離。實測（20 個常見詞，微軟正黑體）：12 像素時嚴格比對 16／20 → 繁簡通用 17／20 → 加上 fuzzy 19／20；
  11 像素 14／20 → 20／20；13 像素以上原本 18／20，繁簡通用後就 20／20。
- **輸出**：引擎的 log 等級設為 critical，避免「沒有偵測到文字」之類的警告出現在使用者的日誌裡。
- **門檻**：引擎只過濾 0.3 以下，實際門檻用 `config.ocr_min_score`（預設 0.5）。

## 9. 錄製器（bwapp.recorder）

| 模組 | 內容 |
|---|---|
| `hooks.py` | `InputRecorder`：專用執行緒安裝 `WH_KEYBOARD_LL`／`WH_MOUSE_LL` 低階勾子並跑訊息迴圈 |
| `events.py` | 原始事件型別（按鍵、滑鼠鍵、移動、滾輪）與 `Recording`（事件 + 錄製當下的系統設定） |
| `codegen.py` | 把事件整理成動作並產生程式碼；純函式，用假事件就能測試 |
| `snapshots.py` | 點擊快照：按下滑鼠鍵時截下附近畫面；錄製結束後辨識哪些點擊點在文字上 |

共用的「這個位置是什麼字」邏輯放在 `bwapp/text_spot.py`（不依賴 Qt，抓取工具與錄製器共用）。

- **為什麼用低階勾子、不用 pynput**：只要 ctypes，不增加相依套件；事件帶有「是否為模擬輸入」的旗標。
- **勾子回呼只做一件事**：把事件加進清單。Windows 規定回呼超過 `LowLevelHooksTimeout`（約 1 秒）沒返回會直接移除勾子，而且回呼執行期間整台電腦的輸入都會卡住；所有整理都在錄製結束後才做。
- **排除的輸入**：模擬輸入（`LLKHF_INJECTED`／`LLMHF_INJECTED`，避免錄到腳本自己的動作）、對 Button Wizard 自己視窗的操作（例如按「停止錄製」），以及停止／暫停錄製的熱鍵本身（產生程式碼時依 `ignore_vks` 去掉，連同一起按的修飾鍵）。
- **VK_PACKET**：`type_text`、表情符號面板等直接送出 Unicode 字元時，勾子收到的是 VK_PACKET，字元碼在 `scanCode`；錄成文字，表情符號的兩個代理字元在產生程式碼時合併。
- **滑鼠移動**：最多每 10 毫秒記一筆；產生程式碼時預設不輸出，勾選「記錄滑鼠移動軌跡」才每 0.1 秒取樣成 `move(x, y, duration=…)`。
- **整理規則**（門檻在 `codegen.py` 開頭）：原地按放 → `click`，快速連點 → `double_click`／`clicks=n`（依系統雙擊時間與範圍）；移動超過拖曳距離 → `drag`；連續字元 → `type_text`（自己處理 Shift／Caps Lock，字元表依目前鍵盤配置用 `VkKeyScanW` 建立）；Ctrl/Alt/Win + 鍵 → `hotkey`；同鍵連按 → `press(times=n)`；按住 ≥ 0.5 秒 → `key_down`／`key_up`；按著修飾鍵點滑鼠 → `key_down`／`key_up` 包住點擊；連續滾動 → 一個 `scroll`。錄製結束時還按著的鍵會補上放開。
- **已知限制**：用中文輸入法打字時，勾子收到的是注音／拼音按鍵而不是中文字，請在結果對話框取消「合併成文字」，改成逐鍵 `press()` 讓執行時再經過輸入法；一般權限收不到以系統管理員身分執行的視窗的輸入（UIPI）。
- **點擊快照**：勾子回呼不能做耗時的事，所以按下滑鼠鍵時只把事件放進佇列，由另一個執行緒截取附近 900×120（裁到點到的頂層視窗，用 `WindowFromPoint` + `GetAncestor(GA_ROOT)`；錄製提示是滑鼠穿透的，會被略過）。截圖約 10 毫秒，通常比目標程式處理點擊快，截到的是點擊前的畫面。最多保留 500 張。
- **點擊 → click_text**：結果對話框在背景執行緒處理會成為「點擊」的按下事件（`click_keys()`，拖曳與雙擊的第二下不算）：(1) 放大 2 倍辨識，取出游標底下那一段文字；(2) **用執行時的方式驗證**：在要產生的搜尋範圍（文字往外擴 150×60，裁到快照內）以原本大小執行 `find_all_text`，第一個結果必須就是點擊位置。不通過（附近有同樣的字、小字認錯、純數字、單一英文字母）就維持座標。產生 `if not click_text(...): click(x, y)`，找不到文字時和原本一樣。
- **實測發現**：辨識模型常把部分繁體字認成簡體（下載→下载、項→项、單→单），在任何字級都會發生；這部分已由繁簡通用比對與輸出轉換解決
  （產生的 `click_text` 是繁體，執行時也找得到被認成簡體的字）。12 像素左右的小字偶爾會認錯（消→肖、傳→傅），驗證時仍保守地維持座標；
  產生的程式碼不加 `fuzzy`，因為點擊的多半是 2～3 個字的按鈕，放寬容易點錯。
- **GUI 流程**：按「錄製」→ 主視窗縮小，400 毫秒後才裝勾子（避開縮小動畫）→ 螢幕上方顯示可穿透的提示 → F10 停止（F9 暫停）→ 結果對話框（延遲模式、記錄移動、合併文字、文字點擊，預覽即時更新）→ 插入目前腳本或存成新腳本。選項記在 `settings.ini` 的 `[record]`。

## 10. GUI（bwapp.gui）

| 模組 | 內容 |
|---|---|
| `app.py` | 建立 QApplication（Fusion、固定淺色、微軟正黑體、載入 Qt 繁中翻譯）。必須在 `import bw` 之前建立，否則 Qt 設定 DPI 感知時會發出警告 |
| `main_window.py` | 主視窗：腳本清單、編輯器、日誌、工具列；F10 執行/停止、F9 暫停（全域熱鍵，註冊失敗時改用視窗內快捷鍵） |
| `editor.py`、`highlighter.py` | 程式碼編輯器：行號、Python 與 bw 指令高亮、自動縮排、Ctrl+/ 註解；執行行（綠）、錯誤行（紅）標示 |
| `log_view.py` | 日誌面板：依等級上色，雙擊 traceback 的行號會跳到該行 |
| `bridge.py` | 把 Runner 與熱鍵背景執行緒的回呼轉成 Qt 訊號（Qt 自動排到主執行緒處理） |
| `picker.py` | 抓座標/顏色、框選截圖、框選讀文字：先截整個螢幕，再在每個螢幕蓋一個置頂覆蓋視窗；座標一律用 GetCursorPos 的實體像素。抓座標時另外截下點選位置附近 900×120（裁到所在視窗，避免和旁邊視窗的字黏成一行），放大 2 倍辨識游標底下的文字 |
| `text_pick.py` | 抓取工具的文字辨識：辨識抓取時的截圖（不重新截螢幕）、把一行切成段（空白與「、，：」等標點；數字中的逗號、冒號不切）、找出游標底下的那一段；在背景執行緒執行，完成時以 Qt 訊號通知 |
| `snippets.py` | 「插入指令」選單的指令範本 |
| `recorder_ui.py` | 錄製中提示、錄製結果對話框 |
| `schedule_ui.py`、`tray.py`、`instance_server.py` | 排程對話框與總覽、系統匣、和其他程式溝通（見第 11 節） |
| `ai_service.py`、`ai_settings_ui.py` | AI 接口的連線、權限、工具執行與設定對話框（見第 12 節） |
| `window_spy.py` | 視窗偵測工具：每 0.12 秒看游標位置，用 picker 的 `window_at` 找頂層視窗（游標在自己的行程的視窗上時不更新）、`ChildWindowFromPointEx` 一層一層找最深的控制項；控制項樹用 `EnumChildWindows` + `GetAncestor(GA_PARENT)` 排成樹（最多 1000 個）；紅框是置頂、滑鼠穿透（`WindowTransparentForInput`）的透明視窗；F8 鎖定用 `HotkeyManager` 註冊全域熱鍵（只在工具開著時）。前半部的邏輯（`inspect_point`、`describe`、`spy_snippets`）不需要 Qt |
| `package_ui.py` | 匯出腳本包（勾選腳本、是否包含排程）與匯入腳本包（每個腳本的名稱、同名時改名或取代、預覽 main.py 與檔案清單）對話框 |

- **執行行標示**：Runner 以 `trace_lines=True` 啟動時，子行程用 `sys.settrace` 只追蹤腳本檔案本身的程式碼，每 0.1 秒回報一次 `("line", 行號)`。會讓純計算迴圈變慢，可在工具列關閉。
- **設定檔**：`settings.ini` 放在腳本資料夾旁邊（可攜式），記錄視窗位置、最後開啟的腳本、熱鍵等。
- **刪除腳本**：移到資源回收筒（`SHFileOperationW` + `FOF_ALLOWUNDO`），可以還原。
- **腳本包**（`bwapp/package.py`，不依賴 Qt，GUI 與命令列 `export`／`import` 共用）：
  - 格式：zip，`bwpack.json`（format、version、app_version、created、scripts）＋ `<腳本名稱>/...`；也接受一般 zip（最上層是腳本資料夾，或直接是 `main.py`，名稱用 zip 檔名）。沒有標示 UTF-8 的檔名（檔案總管做的 zip）用系統編碼（`mbcs`）重新解讀。
  - 匯出略過 `__pycache__`、`.pyc`；先寫 `.tmp` 再換名。可以拿掉 `meta.json` 的 `schedules`。
  - 匯入前檢查每個項目：絕對路徑、磁碟代號、`..`、`validate_name` 不通過的名稱、符號連結、加密、重複（不分大小寫）；檔案數（5000）、單檔（100 MB）、總大小（500 MB）上限。
  - 匯入先解壓縮到 `scripts/.bwpack-xxxxxxxx/`（同一個磁碟，換名瞬間完成），全部成功才把同名的舊腳本移到資源回收筒、換名過去；失敗時清掉暫存，不留半個腳本。程式啟動時清掉上次當掉留下的暫存資料夾。
  - **排程一律停用**（`enabled: false`），title 和舊名稱相同時跟著改名。
  - 被取代的腳本：工作排程器的工作、等待佇列、AI 的修改紀錄一起清掉；編輯器開著它時重新載入。

## 11. 排程（bwapp.scheduler）

| 模組 | 內容 |
|---|---|
| `scheduler/rules.py` | `Schedule`：四種排程（daily、interval、once、startup）× 兩種執行方式（app、windows）；`next_run(after)` 算出下一次執行時間；讀寫 `meta.json` 的 `schedules`。不依賴 Qt |
| `scheduler/engine.py` | `ScheduleEngine`：只管 mode="app" 而且有啟用的排程；`poll(now)` 回傳（該執行的, 錯過的） |
| `scheduler/windows_tasks.py` | 產生工作排程器的 XML，用 `schtasks /Create /XML` 註冊；`run_arguments()` 是工作要執行的參數 |
| `scheduler/autostart.py` | 登入時自動啟動：`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 的「Button Wizard」值 |
| `instance.py` | 和開著的 Button Wizard 溝通的用戶端（具名管道，一行 JSON 請求、一行 JSON 回覆；不需要 Qt） |
| `gui/instance_server.py` | 伺服端（`QLocalServer`，只允許目前的使用者連線） |
| `gui/schedule_ui.py` | 排程對話框、排程總覽 |
| `gui/tray.py` | 系統匣圖示、程式圖示（用程式畫的，不需要圖檔） |

- **「上一次檢查 → 現在」而不是精準計時**：GUI 每 5 秒呼叫 `poll(now)`，看每條排程在（上一次, 現在］之間有沒有時間點。
  計時器晚幾秒觸發不會漏掉；同一段時間有好幾個時間點（例如電腦睡了一小時、每分鐘的排程）只執行一次；
  最後一個時間點晚了超過 2 分鐘（`grace`）就算錯過、不補執行（睡醒後一口氣執行一堆排程，通常不是使用者要的）。
  第一次呼叫只記時間（程式啟動前的時間點不算）；時間被往回調時從新時間重新算。
- **interval 的時間點**：從時段開始算的整數倍（09:00、09:30……，不含結束時間），而不是「上次執行後再等 N 分鐘」。
  時間點可以預先算出（狀態列、總覽可以顯示），也和工作排程器的「重複間隔 + 持續時間」語意完全相同。
- **等待佇列**：同一時間只執行一個腳本（兩個腳本同時操作滑鼠鍵盤會互相干擾）。時間到了但有腳本在執行、在錄製、
  在抓座標（含結果對話框）時放進佇列，腳本結束、錄製或抓取結束時依序執行；同一個腳本正在執行就略過這次
  （和工作排程器的 `MultipleInstancesPolicy=IgnoreNew` 一致）。排程執行的是已經存檔的檔案，不會自動存編輯器的內容。
- **工作排程器的工作**：一個腳本一個工作（`\Button Wizard\<腳本名稱>`），它所有 mode="windows" 的排程都是觸發程序。
  用 XML 是為了設定 schtasks 參數做不到的：`InteractiveToken`（只在使用者登入時、在使用者的桌面執行，腳本才看得到畫面，也不用存密碼）、
  `IgnoreNew`、不限執行時間（`PT0S`）、用電池時照常執行、`StartWhenAvailable=false`（不補執行，和 app 模式一致）。
  `schtasks /XML` 只接受 UTF-16 的檔案。腳本改名、刪除時 GUI 會一起改名、刪除工作。
- **工作執行的指令**：`ButtonWizard.exe --scripts-dir <資料夾> run <腳本> --via-app --optional-hotkeys --log-file logs\<腳本>.log`
  （開發環境是 `pythonw.exe main.py ...`，同樣不開主控台）。`--via-app`：先問開著的 Button Wizard，開著就交給它排隊執行
  （日誌看得到、F10 由 GUI 處理、不會和使用者正在執行的腳本同時操作），沒開著才自己執行。
  沒有這一步的話，GUI 開著時工作會因為 F10 已經被 GUI 註冊而失敗，或者 F10 被 GUI 拿去「執行目前的腳本」。
  `--optional-hotkeys`：熱鍵被佔用時照常執行（排程不能因此不執行）。
- **同一份只開一個**：`CreateMutexW("Local\\ButtonWizard-<腳本資料夾的雜湊>")` 判斷有沒有開著（程式當掉時系統會自動釋放，
  不會留下鎖定檔）；有的話用具名管道送 `show`（一般啟動：叫出原本的視窗）或 `ping`（`--tray` 啟動：安靜結束）。
  名稱用腳本資料夾的雜湊，所以不同資料夾的兩份可以同時開著。
- **系統匣**：有 mode="app" 的排程而且勾選「有排程時，關閉視窗改為縮到系統匣」時，`closeEvent` 改成 `hide()`。
  `QApplication.setQuitOnLastWindowClosed(False)`：主視窗隱藏時關掉任何對話框都會被當成最後一個視窗關閉而結束程式；
  改由主視窗真的關閉時呼叫 `quit()`。縮在系統匣時腳本出錯用通知提醒，不會自己跳出視窗。
- **打包**：`Qt6Network.dll` 要保留（`QLocalServer` 在 QtNetwork 裡），只移除用不到的 TLS 與網路狀態外掛。
- **已實測**：真的開啟程式（`--tray`）後每分鐘的排程準時執行；第二次開啟叫出原本的視窗；`run --via-app` 交給開著的程式執行；
  按 ✕ 縮到系統匣、程式繼續執行；`--tray` 第二次啟動安靜結束。工作排程器的 XML 與登錄的寫入是用假的 schtasks、winreg 測試的。

## 12. AI 接口（bwapp.ai）

設計與之後的步驟見 [AI_INTERFACE_PLAN.md](AI_INTERFACE_PLAN.md)。目前完成 6.1～6.4：AI 工具可以讀寫、檢查、執行腳本、查詢與設定排程（AI 改過的程式碼執行前要使用者確認），使用者另外允許時也能看畫面；使用方式在教學第 23 章。

| 模組 | 內容 |
|---|---|
| `ai/protocol.py` | MCP 的 stdio 傳輸與 JSON-RPC：initialize、ping、tools/*、resources/*、取消、list_changed 通知。不依賴官方 SDK |
| `ai/proxy.py` | `mcp` 子命令：把請求轉送給開著的 Button Wizard；沒開著時（使用者有開啟 AI 接口才）自動在系統匣啟動它 |
| `ai/tools.py` | 工具的定義與處理函式（等級 1：get_environment、get_guide、list_scripts、read_script、write_script、edit_script、check_script；等級 2：run_script、run_code、stop_script、get_status、list_schedules、set_schedules） |
| `ai/screen_tools.py` | 等級 3（看畫面）的工具：screenshot、read_screen_text、list_windows、list_controls、get_pixel、get_cursor、capture_template、test_find_image |
| `ai/state.py` | 「AI 改過、還沒確認」的紀錄：`ai_state.json`、確認過的版本放在 `ai_approved\`；命令列也用它擋下沒確認的腳本 |
| `ai/checker.py` | 不執行、只檢查：語法、沒定義的名稱（含拼字建議）、找不到的模組、`time.sleep`／`input()`／`except:` |
| `ai/guide.py` | 給 AI 的寫腳本指南（英文）；從 REFERENCE.md 依指令名稱、章號、標題取出一節 |
| `gui/ai_service.py` | GUI 這一邊：連線、權限檢查、執行工具、AI 要求的執行（`AiRun`：排隊、確認、逾時、取消）、暫停連線、日誌與 `logs\ai.log` |
| `gui/ai_confirm.py` | 確認對話框（差異、整份程式碼、排程的前後對照）與「還原 AI 的修改」對話框 |
| `gui/ai_settings_ui.py` | 「工具 → AI 接口設定…」：開關、執行權限、確認、Claude Desktop／Cursor 的 JSON 與 Claude Code 的指令 |

- **自己實作協定**：只需要 stdio 與 tools／resources；官方 SDK（`mcp` 2.x）會帶進 starlette、uvicorn、httpx 等網路套件。
  官方 SDK 只在 `requirements-dev.txt`，測試用它的客戶端連我們的伺服器（`tests/test_mcp.py`）。
- **協定版本**：支援 initialize 握手的 2024-11-05～2025-11-25。2026-07-28 版改用不需要握手的 `server/discover`，
  新版客戶端會先試它，我們回「沒有這個方法」，客戶端就改用握手（官方 SDK 2.3 實測如此）。舊版本會拿掉當時還沒有的欄位（title、annotations、structuredContent）。
- **兩種管道連線**：一條一直開著的「連線狀態」（`ai_session`，只讀不寫，用來接收「工具清單變了」的通知、讓 GUI 知道有幾個 AI 連著），
  加上每個請求一條連線（`ai_tools`、`ai_call`、`ai_cancel`）。執行腳本的請求連線一直開著到有結果（GUI 回 `DeferredReply`）。同一個管道同時讀寫，在 Windows 的同步 I/O 下會互相卡住，所以分開。
- **stdout 保持乾淨**：`mcp` 啟動時把真正的 stdout 留給協定，再把檔案代碼 1 指向 stderr，任何 `print()` 都不會弄壞協定。
- **自動啟動要脫離 AI 工具的 Job**：官方 SDK 會把 MCP 伺服器放進「關閉時結束所有成員」的 Job 物件。
  只用 `CREATE_BREAKAWAY_FROM_JOB` 實測不可靠（Job 一層包一層時啟動「成功」但仍在外層 Job 裡，AI 工具一關就被結束），
  所以在 Job 裡時改用 WMI 的 `Win32_Process.Create` 啟動（同一個使用者、工作階段與桌面；實測視窗正常顯示、AI 工具關閉後繼續執行）。
- **安全**：腳本名稱與路徑都先檢查（`..`、絕對路徑、磁碟代號、保留名稱、指向外面的目錄連接都擋下）；不能寫 `meta.json`
  （排程只能在介面裡改）；覆寫前備份到腳本資料夾外面的 `ai_history\`；使用者在編輯器有未存的修改時拒絕寫入。

## 13. 開發階段

| 階段 | 內容 | 狀態 |
|---|---|---|
| 1 | bw 核心 API（前景/背景輸入、截圖、找圖找色、視窗）、Runner 子行程、熱鍵停止/暫停、命令列 | 完成 |
| 2 | GUI：腳本管理、編輯器（語法高亮、高亮執行行）、日誌、抓座標/抓色/截圖工具、插入指令選單（原本排在第 3 階段，提前） | 完成 |
| 3 | 錄製器（低階勾子 → 產生 Python 程式碼），接上 GUI 的錄製按鈕 | 完成 |
| 4 | OCR（RapidOCR）：核心指令（`read_text`、`find_text`、`click_text`、`wait_text`、`read_number` 與視窗版本）、GUI 框選讀文字、抓座標認字、插入指令選單、錄製器文字點擊、繁簡通用比對與輸出轉換、模糊比對（`fuzzy`） | 完成 |
| 5 | 排程（每天／每週、每隔一段時間、一次、啟動時）、等待佇列、系統匣常駐、登入時自動啟動、同一份只開一個、Windows 工作排程器整合（含交給開著的程式執行） | 完成 |
| 6 | AI 接口（MCP）：讓 AI 工具寫腳本、執行除錯、看畫面；權限分級與確認對話框（見 [AI_INTERFACE_PLAN.md](AI_INTERFACE_PLAN.md)） | 6.1～6.4 完成（寫腳本、執行與確認、看畫面、文件）；6.5（直接操作）待決定 |
| 7 | 打包、腳本包匯入匯出（`.bwpack`）、視窗偵測工具 | 完成 |
