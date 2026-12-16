# Linux 版評估

> 狀態：評估（2026-12），還沒決定要不要做。這份文件寫給開發者：Linux 版要改哪些地方、
> 能不能和 Windows 版共用一套程式、各部分的難度與大概的工作量。

## 目錄

1. [結論](#1-結論)
2. [能不能一套程式共用](#2-能不能一套程式共用)
3. [最大的問題：X11 與 Wayland](#3-最大的問題x11-與-wayland)
4. [逐項評估](#4-逐項評估)
5. [腳本能不能兩邊共用](#5-腳本能不能兩邊共用)
6. [建議的做法與步驟](#6-建議的做法與步驟)
7. [風險](#7-風險)
8. [參考資料](#8-參考資料)

---

## 1. 結論

- **可以一套程式共用，不用另外寫一個 Linux 版。** 程式約 1.5 萬行，直接呼叫 Windows 的部分約 3,500～4,000 行（約 25%），
  集中在 `bw/` 的輸入、截圖、視窗，和 `bwapp/` 的熱鍵、錄製器、排程、單一執行。其他（介面、編輯器、腳本庫、
  排程規則、找圖、文字辨識、AI 接口）本來就跨平台。
- **執行檔不能共用**：Windows 版、Linux 版各自打包（要在 Linux 上打包）。
- **難度：X11 中偏高；Wayland 高，而且有些功能做不到。** 現在主流的 Linux 桌面（Ubuntu、Fedora 的 GNOME）
  已經只剩 Wayland，在那裡按鍵精靈類的工具會被系統的安全設計限制住。
- **最弱的剛好是這個程式的特色**：背景模式、視窗控制、錄製器在 Linux 上最難做，背景模式在 Linux 上大部分做不到。
  找圖、文字辨識、前景的滑鼠鍵盤在 X11 上沒問題。
- **大概的工作量**（一個人、照現在和 AI 一起開發的速度，粗估）：
  - 整理成平台層（在 Windows 上做）：1～2 週
  - X11 能用（基本＋進階）：1.5～2.5 個月
  - 再加 Wayland（功能較少）：再 1～2 個月以上，而且結果受各家桌面支援程度影響

## 2. 能不能一套程式共用

| 層面 | 能不能共用 | 說明 |
|---|---|---|
| 原始碼 | **可以（建議）** | Python、PySide6、numpy、OpenCV、mss、RapidOCR、onnxruntime 都有 Linux 版。把 Windows 專用的程式移到「平台層」，依作業系統載入不同的實作 |
| 腳本指令（`from bw import *`） | **大部分可以** | 同樣的 `click()`、`find_image()`、`read_text()`；Linux 做不到的指令（例如背景模式）丟出清楚的錯誤，見[第 5 節](#5-腳本能不能兩邊共用) |
| 介面、設定檔、腳本資料夾格式 | 可以 | `settings.ini`、`meta.json`、`ai_state.json` 都是文字檔，路徑用 `pathlib` |
| 執行檔、安裝包 | **不行** | PyInstaller 不能跨平台打包，Linux 版要在 Linux 上打包（AppImage 或壓縮檔）。需要一台 Linux（虛擬機或 CI） |
| 測試 | 大部分可以 | 邏輯測試共用；需要桌面的測試（開記事本那些）要各寫一份 |
| 範例與教學 | 部分 | 範例用記事本、小畫家，Linux 要換程式；教學裡的 Windows 操作（工作排程器、系統匣）要另寫 |

**不建議另外寫一份 Linux 版**：兩份程式碼的功能會越差越多，每次修 bug 要修兩次。平台層的整理可以先在 Windows 上做完、
測試全部通過，Windows 版的使用者不會受影響。

## 3. 最大的問題：X11 與 Wayland

Linux 桌面的「顯示伺服器」有兩種，能做的事差很多：

| 能力 | Windows | Linux X11 | Linux Wayland |
|---|---|---|---|
| 模擬滑鼠鍵盤（前景） | SendInput | XTest，沒有限制 | 要透過系統的 RemoteDesktop「入口（portal）」＋ libei，**第一次會跳出詢問**；或用 uinput（要系統管理員設定權限） |
| 截全螢幕、讀顏色 | GDI／mss | mss 直接可用 | 要透過 ScreenCast 入口＋ PipeWire 影像串流，會跳出詢問；mss 不能用 |
| 列出、啟用、移動其他視窗 | 可以 | 可以（EWMH），但啟用視窗可能被「防止搶焦點」擋下 | **GNOME 做不到**；KDE、wlroots 系列只能用各自的方式 |
| 對背景視窗送點擊、按鍵 | PostMessage | 幾乎做不到（假的事件很多程式會忽略） | 做不到 |
| 截被蓋住的視窗 | PrintWindow | 有合成器時可以（XComposite），最小化的不行 | 做不到 |
| 全域熱鍵（F10 停止） | RegisterHotKey | XGrabKey | GlobalShortcuts 入口（新版 GNOME、KDE 才有，使用者要同意） |
| 錄製全域滑鼠鍵盤 | 低階勾子 | XRecord／XInput2 | 做不到（除非讀 /dev/input，要加入 input 群組，等於讓程式能側錄所有按鍵） |

**現在的情況**（2026 年）：

- GNOME 50（2026 年 3 月）**拿掉了 X11 登入**，只剩 Wayland；X11 的程式透過 XWayland 還能跑，但 XTest 模擬的輸入只送得到 XWayland 的程式。
- Ubuntu 25.10 起、26.04 LTS 的預設桌面只剩 Wayland；Fedora 的 GNOME 也一樣。
- 還有 X11 的：Linux Mint（Cinnamon）、Xfce、MATE、Lubuntu／Xubuntu 等。KDE Plasma 目前還有 X11 登入，
  但據我所知 KDE 已經規劃之後的版本只支援 Wayland（未確認時程）。
- Wayland 上模擬輸入的新方法（libei ＋ RemoteDesktop 入口）GNOME 46 起有，KDE 的支援還在補齊中，相關工具也還不成熟。

所以實際的選擇是：**先支援 X11**（Mint、Xfce 這類桌面，或使用者自己選 X11 登入），Wayland 之後再看情況，
而且一開始就要接受 Wayland 版的功能比較少。

## 4. 逐項評估

難度：**低**（照著改就好）、**中**（要研究、會遇到細節）、**高**（要用不熟的系統機制、各家桌面行為不同）、**做不到**。

### 4.1 bw 函式庫（腳本用的指令）

| 項目 | 檔案 | 行數 | X11 | Wayland | 說明 |
|---|---|---|---|---|---|
| 找圖、找顏色、文字辨識的比對 | `image.py`、`text_ocr.py` | — | 不用改 | 不用改 | 只依賴截圖結果 |
| 截全螢幕、讀顏色 | `screen.py` | 132 | 低 | 高 | mss 支援 X11；Wayland 要接 PipeWire 串流 |
| 前景滑鼠 | `mouse.py` | 266 | 中 | 高 | XTest；多螢幕、縮放的座標要重新驗證 |
| 前景鍵盤、`type_text` | `keyboard.py`、`keycodes.py` | 406 | 中 | 高 | 按鍵代碼從 Windows 的 VK 改成 X11 的 keysym；**輸入中文**沒有 Windows 的 Unicode 輸入，要暫時改鍵盤對應或用剪貼簿貼上 |
| Windows API 的宣告 | `_win32.py` | 443 | — | — | 只給 Windows 用，移進平台層 |
| 繁簡轉換 | `_hanzi.py` | 132 | 低 | 低 | 現在用 Windows 內建的 LCMapStringEx 建表；改成在 Windows 上預先產生對照表、當資料檔帶著，兩邊共用 |
| 視窗查找、資訊、啟用、移動 | `window.py` 前半 | ~450 | 中～高 | 做不到（GNOME） | `class_name` 變成 WM_CLASS、`pid` 靠 `_NET_WM_PID`（不一定有）；子視窗（控制項）在 GTK／Qt 程式裡不存在 |
| 背景點擊、按鍵、輸入、讀寫文字 | `window.py` 後半 | ~450 | **大部分做不到** | 做不到 | `Window.click()`、`press()`、`type_text()`、`text()`、`set_text()` 這些背景模式的指令在 Linux 上丟出「不支援」；`Window.capture()` 在 X11 上有合成器時可以做 |
| DPI 感知 | `__init__.py` | — | 低 | 中 | Wayland 的小數縮放會讓截圖像素和座標不一致 |

### 4.2 bwapp（應用程式）

| 項目 | 檔案 | 行數 | X11 | Wayland | 說明 |
|---|---|---|---|---|---|
| 介面、編輯器、腳本庫、排程規則、AI 工具 | `gui/`、`library.py`、`scheduler/` 大部分、`ai/` | 大部分 | 不用改 | 不用改 | PySide6 跨平台 |
| 執行腳本的子行程、停止 | `runner/process.py` | 268 | 低 | 低 | `terminate()` 在 Linux 是 SIGTERM；強制停止後「放開卡住的鍵」要改用 X11 讀按鍵狀態 |
| 全域熱鍵（F9／F10） | `runner/hotkey.py` | 104 | 中 | 高 | XGrabKey；Wayland 用 GlobalShortcuts 入口，使用者要在系統對話框同意 |
| 錄製器 | `recorder/hooks.py`、`snapshots.py` | 375 | 中～高 | 做不到 | XRecord 或 XInput2；記錄點到哪個視窗受視窗資訊限制 |
| 抓座標、顏色、視窗的工具 | `gui/picker.py` | 941（約一半和 Windows 有關） | 中 | 高 | 全螢幕的透明覆蓋視窗在 X11 可以；Wayland 不能任意放視窗、也不能讀其他視窗 |
| 只能開一個 Button Wizard | `gui/app.py` | — | 低 | 低 | Windows 的 Mutex 改成 Qt 的 QLockFile |
| 程式之間的溝通 | `instance.py` | 92 | 低 | 低 | 伺服器端 QLocalServer 本來就跨平台（Linux 上是 Unix socket）；客戶端從開檔改成 socket 連線 |
| 刪除到資源回收筒 | `fsutil.py` | 71 | 低 | 低 | freedesktop 的垃圾桶規格（`gio trash` 或 send2trash） |
| 登入時自動啟動 | `scheduler/autostart.py` | 54 | 低 | 低 | `~/.config/autostart/*.desktop` |
| 不開程式也執行的排程 | `scheduler/windows_tasks.py` | 252 | 中 | 中 | 改用 systemd 的使用者 timer；腳本要操作畫面，必須在使用者登入的桌面工作階段裡執行（要帶 DISPLAY 等環境變數） |
| AI 工具自動啟動 Button Wizard | `ai/proxy.py` 的啟動部分 | ~80 | 低 | 低 | Linux 沒有 Job 物件，用新的工作階段（`start_new_session`）啟動即可，比 Windows 簡單 |
| 系統匣 | `gui/main_window.py` | — | 低 | 中 | GNOME 預設沒有系統匣，要裝 AppIndicator 擴充 |
| 打包 | `packaging/` | — | 中 | 中 | PyInstaller 在 Linux 上打包、做成 AppImage；Qt 的 xcb 外掛與系統函式庫相依要處理 |

### 4.3 文件、範例、測試

| 項目 | 難度 | 說明 |
|---|---|---|
| 範例腳本 | 中 | 記事本、小畫家、視窗排列、背景操作的範例要換成 Linux 的程式，或標明只限 Windows |
| 教學、指令參考 | 中 | 每個指令標示 Linux 支不支援；工作排程器、系統匣、設定 AI 工具的章節另寫 |
| 測試 | 中 | 需要桌面的測試要在 Linux 虛擬機（X11）上另寫；可以用 Xvfb（虛擬畫面）讓部分測試自動化 |

## 5. 腳本能不能兩邊共用

可以，前提是腳本只用兩邊都有的功能：

| 兩邊都能用 | 只限 Windows | 要注意 |
|---|---|---|
| 前景的 `click`、`move_to`、`press`、`hotkey`、`type_text`（X11） | 背景模式（`Window.click`、`Window.press`、`Window.type_text`） | 視窗標題、類別名稱兩邊不一樣（例如記事本在 Linux 上是 gedit） |
| `find_image`、`find_color`、`pixel`、`capture` | `Window.text()`、`set_text()`、`children()` | 程式路徑、`C:\` 路徑 |
| `read_text`、`find_text`、`click_text` 等文字辨識 | 被蓋住的視窗截圖（X11 只在有合成器時可以） | 字型、介面外觀不同，找圖的樣板可能要各存一份 |
| `log`、`sleep`、`Config`、排程 | | |

建議加一個 `bw.platform`（`"windows"`／`"linux"`），讓腳本可以分兩種寫法；不支援的指令丟出清楚的
「Linux 不支援背景模式，請改用前景的 click()」，而不是不知名的錯誤。AI 接口的指南（`get_guide`）也要依作業系統說明。

## 6. 建議的做法與步驟

| 步驟 | 內容 | 在哪裡做 | 粗估 |
|---|---|---|---|
| L0 平台層 | 把 Windows 專用的程式移到 `bw/_platform/windows.py`（與 `bwapp` 對應的地方）；繁簡對照表改成資料檔；單一執行、管道客戶端、資源回收筒改成跨平台的寫法；`bw.platform`、「不支援」的錯誤 | Windows，**功能不變**，測試全部通過 | 1～2 週 |
| L1 X11 基本 | 截圖、前景滑鼠鍵盤（含中文輸入）、視窗查找與啟用、熱鍵、執行器、系統匣、自動啟動。目標：hello、找圖、文字辨識的範例在 Linux 上能跑 | Linux 虛擬機（例如 Linux Mint） | 3～5 週 |
| L2 X11 進階 | 錄製器、抓座標工具、systemd 排程、AppImage 打包、範例與教學、桌面測試 | Linux 虛擬機 | 3～5 週 |
| L3 Wayland（選擇性） | RemoteDesktop＋libei 的輸入、ScreenCast＋PipeWire 的截圖、GlobalShortcuts 熱鍵；沒有視窗控制、背景模式、錄製器 | GNOME 與 KDE 各一台 | 4～8 週以上 |

- L0 做完就算不做 Linux 版也有好處：Windows 專用的程式集中在一處，比較好維護。
- 每一步做完都要在真的 Linux 桌面上試，不能只靠自動測試（輸入、焦點、縮放的行為只有實機看得出來）。
- 工作量是粗估：Linux 的細節（各家桌面的焦點規則、中文輸入法、多螢幕縮放）常常比預期花時間。

## 7. 風險

- **Wayland 是趨勢**：只做 X11 的話，能用的使用者會越來越少；做 Wayland 又會受系統限制，每次使用都可能跳出詢問。
- **功能落差**：Linux 版沒有背景模式、視窗控制較弱，使用者容易覺得「Linux 版比較爛」，文件要說清楚。
- **測試環境**：要一台（最好兩台）Linux 桌面環境，打包也要在 Linux 上做。
- **中文輸入**：X11 上模擬輸入中文沒有 Windows 那麼直接，可能要用剪貼簿，會蓋掉使用者剪貼簿的內容。
- **維護成本**：之後每加一個和系統有關的功能，都要做兩份並在兩邊測試。

## 8. 參考資料

- [GNOME 50 Releases With X11 Session Support Removed（gHacks）](https://www.ghacks.net/2026/03/20/gnome-50-releases-with-x11-session-support-removed-and-wayland/)
- [GNOME 50（The Register）](https://www.theregister.com/2026/03/19/gnome_50/)
- [Ubuntu 25.10 drops support for GNOME on Xorg（Ubuntu Discourse）](https://discourse.ubuntu.com/t/ubuntu-25-10-drops-support-for-gnome-on-xorg/62538)
- [Wayland-only GNOME（Fedora Wiki）](https://fedoraproject.org/wiki/Changes/WaylandOnlyGNOME)
- [libei：portal 支援的追蹤（freedesktop GitLab）](https://gitlab.freedesktop.org/libinput/libei/-/issues/1)
- [wdotool：Wayland 上的 xdotool 替代品（GitHub）](https://github.com/cushycush/wdotool)
- [Roadmap: native Wayland keyboard injection via libei](https://perrette.github.io/scribe/roadmap-libei/)
