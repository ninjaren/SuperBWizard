"""建立 QApplication 並開啟主視窗。"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QLibraryInfo, QSettings, Qt, QTranslator
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import instance
from ..library import ScriptLibrary

_ERROR_ALREADY_EXISTS = 183


def settings_for(library: ScriptLibrary) -> QSettings:
    """
    設定檔放在腳本資料夾旁邊的 settings.ini（可攜式：整個資料夾複製到別台電腦，設定也會跟著走）。
    """
    path = library.root.parent / "settings.ini"
    return QSettings(str(path), QSettings.Format.IniFormat)


def create_app(argv: list[str] | None = None) -> QApplication:
    """
    建立（或取得已存在的）QApplication。

    必須在 import bw 之前建立：Qt 會在這時設定 DPI 感知，順序反過來的話 Qt 會印出警告。
    """
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("Button Wizard")
    app.setOrganizationName("ButtonWizard")
    app.setStyle("Fusion")
    # 介面配色是為淺色設計的，即使 Windows 是深色模式也固定用淺色
    QGuiApplication.styleHints().setColorScheme(Qt.ColorScheme.Light)
    # 介面字型：優先使用微軟正黑體
    if "Microsoft JhengHei UI" in QFontDatabase.families():
        app.setFont(QFont("Microsoft JhengHei UI", 9))
    _install_translation(app)
    return app


def _install_translation(app: QApplication) -> None:
    """
    載入 Qt 內建元件的繁體中文翻譯，讓對話框的「確定／取消／儲存／關閉」等按鈕顯示中文。
    翻譯檔隨 PySide6 一起安裝；找不到時維持英文，不影響使用。
    """
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    translator = QTranslator(app)  # 以 app 為父物件，確保翻譯器存活到程式結束
    if translator.load("qtbase_zh_TW", path):
        app.installTranslator(translator)


def _claim_instance(library: ScriptLibrary):
    """
    宣告「這份 Button Wizard 已經開著」。用 Windows 的具名 Mutex：程式結束（包括當掉）時系統會自動釋放。
    回傳 (handle, 是否已經有別的在執行)。handle 要一直保留到程式結束。
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, "Local\\" + instance.server_name(library.root))
    return handle, ctypes.get_last_error() == _ERROR_ALREADY_EXISTS


def run(argv: list[str] | None = None, scripts_dir: str | None = None, start_in_tray: bool = False) -> int:
    """
    啟動圖形介面，直到使用者結束程式才返回（回傳結束代碼）。

    argv：給 QApplication 的參數；scripts_dir：腳本資料夾（None = 預設位置）；
    start_in_tray：只放在系統匣、不顯示主視窗（登入時自動啟動用）。
    """
    app = create_app(argv)
    library = ScriptLibrary(scripts_dir)
    library.root.mkdir(parents=True, exist_ok=True)

    # 同一份 Button Wizard 只開一個（兩個都開著的話，每個排程會執行兩次）：
    # 已經開著時把原本的視窗叫出來就結束；系統匣模式（登入時自動啟動）則什麼都不做、安靜結束
    mutex, already_running = _claim_instance(library)
    if already_running:
        message = {"cmd": "ping" if start_in_tray else "show"}
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:   # 另一個可能剛好還在啟動中，多試幾次
            if instance.send(library.root, message) is not None:
                return 0
            time.sleep(0.2)
        return 0

    # QApplication 建立後才載入主視窗（它會 import bw）
    from .instance_server import InstanceServer
    from .main_window import MainWindow
    from .tray import app_icon

    app.setWindowIcon(app_icon())
    # 縮到系統匣時主視窗是隱藏的，這時關掉任何對話框都會被當成「最後一個視窗關閉」而結束程式，
    # 所以改成由主視窗自己決定什麼時候結束
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow(library, settings_for(library))
    window.quit_app_on_close = True
    # 具名管道伺服器：接收命令列（工作排程器）、第二次開啟的程式與 AI 工具的請求
    server = InstanceServer(library.root, window.handle_instance_message, window,
                            session_handler=window.ai.accept_session)
    if not server.listen():
        window.log.append_line("無法和其他程式溝通（工作排程器的排程會另外執行）", "warning")
    if start_in_tray and window.tray is not None:
        window.log.append_line("已在系統匣啟動", "system")
    else:
        window.show()
    try:
        return app.exec()
    finally:
        server.close()
        ctypes.WinDLL("kernel32").CloseHandle(wintypes.HANDLE(mutex))
