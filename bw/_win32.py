"""
Win32 API 的 ctypes 宣告集中在這裡。

設計原則：
- 不依賴 pywin32，全部用 ctypes 直接呼叫，打包時比較單純。
- 每個函式都明確宣告 argtypes / restype。64 位元系統上 HWND、WPARAM、LPARAM
  都是 8 bytes，沒宣告的話 ctypes 會預設當成 32 位元 int，導致指標被截斷。
- 這個模組只做「宣告」，不放任何邏輯；邏輯寫在 mouse.py、window.py 等模組。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# use_last_error=True：呼叫失敗時可以用 ctypes.get_last_error() 取得錯誤碼
# user32：視窗與輸入；kernel32：行程與執行緒；gdi32：繪圖與截圖
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# ---------------------------------------------------------------------------
# 基本型別
# ---------------------------------------------------------------------------
ULONG_PTR = ctypes.c_size_t      # 與指標同寬的無號整數
LONG_PTR = ctypes.c_ssize_t      # 與指標同寬的有號整數
WPARAM = wintypes.WPARAM
LPARAM = wintypes.LPARAM
LRESULT = LONG_PTR
HWND = wintypes.HWND
DWORD_PTR = ULONG_PTR

# 所有由本程式注入的輸入事件，dwExtraInfo 都會標上這個值。
# 錄製器（第二階段）可以藉此分辨「使用者真的按的」和「腳本模擬的」事件。
BW_INPUT_TAG = 0x42574D43  # ASCII "BWMC"

# ---------------------------------------------------------------------------
# 常數
# ---------------------------------------------------------------------------
# SendInput 的輸入種類
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

# 滑鼠事件旗標
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000   # 絕對座標以「整個虛擬桌面」（所有螢幕）為範圍
MOUSEEVENTF_ABSOLUTE = 0x8000
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002
WHEEL_DELTA = 120                  # 滾輪轉一格的量

# 鍵盤事件旗標
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

# GetSystemMetrics 的索引
SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# MapVirtualKey 的轉換種類
MAPVK_VK_TO_VSC = 0

# 視窗訊息
WM_NULL = 0x0000
WM_CLOSE = 0x0010
WM_QUIT = 0x0012
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETTEXT = 0x000C
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_HOTKEY = 0x0312
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_RBUTTONDBLCLK = 0x0206
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MBUTTONDBLCLK = 0x0209
WM_MOUSEWHEEL = 0x020A

# 滑鼠訊息 wParam 中代表「哪些鍵按著」的旗標
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

# SendMessageTimeout 旗標：目標視窗沒回應時直接放棄，避免腳本卡死
SMTO_ABORTIFHUNG = 0x0002

# ShowWindow 參數
SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
SW_SHOW = 5

# ChildWindowFromPointEx 旗標
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002
CWP_SKIPTRANSPARENT = 0x0004

# GetAncestor 參數
GA_PARENT = 1
GA_ROOT = 2

# PrintWindow 旗標
PW_CLIENTONLY = 0x0001
PW_RENDERFULLCONTENT = 0x0002   # Win8.1+，可以擷取 Chrome、Electron 等硬體加速視窗

# GDI
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0

# OpenProcess 權限
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# RegisterHotKey 修飾鍵
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000   # 按住不放時不要重複觸發

# DPI 感知：Per-Monitor v2（Win10 1703+）
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)


# ---------------------------------------------------------------------------
# 結構
# ---------------------------------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    """SendInput 用的滑鼠事件：dx/dy 是座標或移動量，dwFlags 說明是移動、按下還是放開。"""
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    """SendInput 用的鍵盤事件：wVk 是虛擬鍵碼，wScan 是掃描碼（KEYEVENTF_UNICODE 時放文字）。"""
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    """SendInput 用的其他硬體事件；本程式不用，但 INPUT 的聯合體一定要包含它，大小才正確。"""
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    """INPUT 裡的聯合體：同一塊記憶體依 type 解讀成滑鼠、鍵盤或硬體事件。"""
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    """SendInput 的一筆輸入事件：type 說明是滑鼠還是鍵盤，內容放在聯合體裡。"""
    # _anonymous_ 讓我們可以直接寫 inp.mi 而不是 inp.u.mi
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class GUITHREADINFO(ctypes.Structure):
    """GetGUIThreadInfo 的結果：某個執行緒目前的作用中視窗、鍵盤焦點所在的控制項、輸入游標位置等。"""
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", HWND),
        ("hwndFocus", HWND),
        ("hwndCapture", HWND),
        ("hwndMenuOwner", HWND),
        ("hwndMoveSize", HWND),
        ("hwndCaret", HWND),
        ("rcCaret", wintypes.RECT),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    """點陣圖格式說明（寬、高、每像素幾位元）。截圖時用它告訴 GetDIBits 要什麼格式的像素資料。"""
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    """點陣圖格式說明加上色盤；32 位元色彩不需要色盤，但結構還是要保留這個欄位。"""
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


# EnumWindows / EnumChildWindows 的回呼函式型別
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM)


def _decl(dll, name, restype, *argtypes):
    """宣告一個 DLL 函式的參數與回傳型別，並回傳該函式。"""
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


# ---------------------------------------------------------------------------
# user32：輸入
# ---------------------------------------------------------------------------
SendInput = _decl(user32, "SendInput", wintypes.UINT,
                  wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
GetCursorPos = _decl(user32, "GetCursorPos", wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
SetCursorPos = _decl(user32, "SetCursorPos", wintypes.BOOL, ctypes.c_int, ctypes.c_int)
GetSystemMetrics = _decl(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
MapVirtualKeyW = _decl(user32, "MapVirtualKeyW", wintypes.UINT, wintypes.UINT, wintypes.UINT)
VkKeyScanW = _decl(user32, "VkKeyScanW", ctypes.c_short, wintypes.WCHAR)
GetAsyncKeyState = _decl(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)

# ---------------------------------------------------------------------------
# user32：視窗
# ---------------------------------------------------------------------------
EnumWindows = _decl(user32, "EnumWindows", wintypes.BOOL, WNDENUMPROC, LPARAM)
EnumChildWindows = _decl(user32, "EnumChildWindows", wintypes.BOOL, HWND, WNDENUMPROC, LPARAM)
GetWindowTextW = _decl(user32, "GetWindowTextW", ctypes.c_int, HWND, wintypes.LPWSTR, ctypes.c_int)
GetWindowTextLengthW = _decl(user32, "GetWindowTextLengthW", ctypes.c_int, HWND)
GetClassNameW = _decl(user32, "GetClassNameW", ctypes.c_int, HWND, wintypes.LPWSTR, ctypes.c_int)
IsWindow = _decl(user32, "IsWindow", wintypes.BOOL, HWND)
IsWindowVisible = _decl(user32, "IsWindowVisible", wintypes.BOOL, HWND)
IsWindowEnabled = _decl(user32, "IsWindowEnabled", wintypes.BOOL, HWND)
IsIconic = _decl(user32, "IsIconic", wintypes.BOOL, HWND)
IsZoomed = _decl(user32, "IsZoomed", wintypes.BOOL, HWND)
GetWindowRect = _decl(user32, "GetWindowRect", wintypes.BOOL, HWND, ctypes.POINTER(wintypes.RECT))
GetClientRect = _decl(user32, "GetClientRect", wintypes.BOOL, HWND, ctypes.POINTER(wintypes.RECT))
ClientToScreen = _decl(user32, "ClientToScreen", wintypes.BOOL, HWND, ctypes.POINTER(wintypes.POINT))
ScreenToClient = _decl(user32, "ScreenToClient", wintypes.BOOL, HWND, ctypes.POINTER(wintypes.POINT))
GetWindowThreadProcessId = _decl(user32, "GetWindowThreadProcessId", wintypes.DWORD,
                                 HWND, ctypes.POINTER(wintypes.DWORD))
GetForegroundWindow = _decl(user32, "GetForegroundWindow", HWND)
SetForegroundWindow = _decl(user32, "SetForegroundWindow", wintypes.BOOL, HWND)
BringWindowToTop = _decl(user32, "BringWindowToTop", wintypes.BOOL, HWND)
ShowWindow = _decl(user32, "ShowWindow", wintypes.BOOL, HWND, ctypes.c_int)
MoveWindow = _decl(user32, "MoveWindow", wintypes.BOOL,
                   HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL)
AttachThreadInput = _decl(user32, "AttachThreadInput", wintypes.BOOL,
                          wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
WindowFromPoint = _decl(user32, "WindowFromPoint", HWND, wintypes.POINT)
ChildWindowFromPointEx = _decl(user32, "ChildWindowFromPointEx", HWND,
                               HWND, wintypes.POINT, wintypes.UINT)
GetAncestor = _decl(user32, "GetAncestor", HWND, HWND, wintypes.UINT)
IsChild = _decl(user32, "IsChild", wintypes.BOOL, HWND, HWND)
GetDesktopWindow = _decl(user32, "GetDesktopWindow", HWND)
# 64 位元 Python 有 GetClassLongPtrW；32 位元只有 GetClassLongW
GetClassLongPtrW = _decl(user32, "GetClassLongPtrW" if hasattr(user32, "GetClassLongPtrW")
                         else "GetClassLongW", ULONG_PTR, HWND, ctypes.c_int)
GCL_STYLE = -26
CS_DBLCLKS = 0x0008   # 視窗類別有這個樣式才會收到雙擊訊息
GetGUIThreadInfo = _decl(user32, "GetGUIThreadInfo", wintypes.BOOL,
                         wintypes.DWORD, ctypes.POINTER(GUITHREADINFO))
PostMessageW = _decl(user32, "PostMessageW", wintypes.BOOL, HWND, wintypes.UINT, WPARAM, LPARAM)
SendMessageW = _decl(user32, "SendMessageW", LRESULT, HWND, wintypes.UINT, WPARAM, LPARAM)
SendMessageTimeoutW = _decl(user32, "SendMessageTimeoutW", LRESULT,
                            HWND, wintypes.UINT, WPARAM, LPARAM,
                            wintypes.UINT, wintypes.UINT, ctypes.POINTER(DWORD_PTR))

# 輸入法（IME）：用來在 type_text 期間暫時關閉目標視窗的輸入法，見 keyboard._ime_closed
imm32 = ctypes.WinDLL("imm32", use_last_error=True)
ImmGetDefaultIMEWnd = _decl(imm32, "ImmGetDefaultIMEWnd", HWND, HWND)
WM_IME_CONTROL = 0x0283
IMC_GETOPENSTATUS = 0x0005    # 查詢輸入法是否開啟（中文模式）
IMC_SETOPENSTATUS = 0x0006    # 開啟（1）或關閉（0）輸入法

PrintWindow = _decl(user32, "PrintWindow", wintypes.BOOL, HWND, wintypes.HDC, wintypes.UINT)
GetDC = _decl(user32, "GetDC", wintypes.HDC, HWND)
ReleaseDC = _decl(user32, "ReleaseDC", ctypes.c_int, HWND, wintypes.HDC)

# ---------------------------------------------------------------------------
# user32：熱鍵與訊息迴圈
# ---------------------------------------------------------------------------
RegisterHotKey = _decl(user32, "RegisterHotKey", wintypes.BOOL,
                       HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
UnregisterHotKey = _decl(user32, "UnregisterHotKey", wintypes.BOOL, HWND, ctypes.c_int)
GetMessageW = _decl(user32, "GetMessageW", wintypes.BOOL,
                    ctypes.POINTER(wintypes.MSG), HWND, wintypes.UINT, wintypes.UINT)
PostThreadMessageW = _decl(user32, "PostThreadMessageW", wintypes.BOOL,
                           wintypes.DWORD, wintypes.UINT, WPARAM, LPARAM)

# ---------------------------------------------------------------------------
# user32：低階鍵盤／滑鼠勾子（錄製器使用）
# ---------------------------------------------------------------------------
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0

# KBDLLHOOKSTRUCT.flags
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10        # 由程式模擬（SendInput 等）產生，不是真的按鍵
LLKHF_UP = 0x80
# MSLLHOOKSTRUCT.flags
LLMHF_INJECTED = 0x01

WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E

# GetSystemMetrics：雙擊判定範圍、拖曳判定距離
SM_CXDOUBLECLK = 36
SM_CYDOUBLECLK = 37
SM_CXDRAG = 68
SM_CYDRAG = 69

VK_CAPITAL = 0x14


class KBDLLHOOKSTRUCT(ctypes.Structure):
    """低階鍵盤勾子收到的事件資料：哪個鍵、掃描碼、旗標（是否放開、是否為程式模擬）。"""
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    """低階滑鼠勾子收到的事件資料：螢幕座標、滾輪量或 X 鍵編號、旗標。"""
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),   # 滾輪：高 16 位元是滾動量；X 鍵：高 16 位元是哪一顆
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


# 勾子回呼函式的型別：LRESULT CALLBACK HookProc(int nCode, WPARAM wParam, LPARAM lParam)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

SetWindowsHookExW = _decl(user32, "SetWindowsHookExW", wintypes.HHOOK,
                          ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
UnhookWindowsHookEx = _decl(user32, "UnhookWindowsHookEx", wintypes.BOOL, wintypes.HHOOK)
CallNextHookEx = _decl(user32, "CallNextHookEx", LRESULT, wintypes.HHOOK, ctypes.c_int, WPARAM, LPARAM)
GetKeyState = _decl(user32, "GetKeyState", ctypes.c_short, ctypes.c_int)
GetDoubleClickTime = _decl(user32, "GetDoubleClickTime", wintypes.UINT)
GetModuleHandleW = _decl(kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR)

# ---------------------------------------------------------------------------
# gdi32：截圖
# ---------------------------------------------------------------------------
CreateCompatibleDC = _decl(gdi32, "CreateCompatibleDC", wintypes.HDC, wintypes.HDC)
CreateCompatibleBitmap = _decl(gdi32, "CreateCompatibleBitmap", wintypes.HBITMAP,
                               wintypes.HDC, ctypes.c_int, ctypes.c_int)
SelectObject = _decl(gdi32, "SelectObject", wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
DeleteObject = _decl(gdi32, "DeleteObject", wintypes.BOOL, wintypes.HGDIOBJ)
DeleteDC = _decl(gdi32, "DeleteDC", wintypes.BOOL, wintypes.HDC)
GetDIBits = _decl(gdi32, "GetDIBits", ctypes.c_int,
                  wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                  ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT)

# ---------------------------------------------------------------------------
# kernel32
# ---------------------------------------------------------------------------
GetCurrentThreadId = _decl(kernel32, "GetCurrentThreadId", wintypes.DWORD)
OpenProcess = _decl(kernel32, "OpenProcess", wintypes.HANDLE,
                    wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
CloseHandle = _decl(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
QueryFullProcessImageNameW = _decl(kernel32, "QueryFullProcessImageNameW", wintypes.BOOL,
                                   wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                   ctypes.POINTER(wintypes.DWORD))


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def make_lparam(low: int, high: int) -> int:
    """
    把兩個 16 位元的值組成 LPARAM（低 16 位元 = low，高 16 位元 = high）。
    滑鼠訊息用它來包裝 (x, y) 座標。負座標要先轉成 16 位元補數。
    """
    return ((high & 0xFFFF) << 16) | (low & 0xFFFF)


# 記錄是否已經設定過 DPI 感知；Windows 只允許設定一次，第二次會失敗
_dpi_initialized = False


def enable_dpi_awareness() -> None:
    """
    宣告本行程是 DPI 感知的，讓所有座標都是「實體像素」。

    如果不做這件事，在 125%、150% 縮放的螢幕上，Windows 會對我們「謊報」
    縮放後的座標，導致點擊位置偏移。必須在建立任何視窗之前呼叫，重複呼叫無害。
    """
    global _dpi_initialized
    if _dpi_initialized:
        return
    _dpi_initialized = True
    try:
        # Win10 1703 以上：Per-Monitor v2，最完整的支援
        if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return
    except AttributeError:
        pass
    try:
        # Win8.1 以上：Per-Monitor
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        # 最舊的方式：System DPI aware
        # Win7：只認得主螢幕的縮放比例，多螢幕不同縮放時仍可能有偏差
        user32.SetProcessDPIAware()
    except AttributeError:
        pass
