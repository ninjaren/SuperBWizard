"""
Button Wizard 圖形介面（PySide6）。

PySide6 只在開啟 GUI 時才載入，所以命令列模式（run、list、inspect）
即使沒裝 PySide6 也能使用。
"""


def run_gui(argv: list[str] | None = None, scripts_dir: str | None = None, start_in_tray: bool = False) -> int:
    """
    開啟主視窗，直到使用者結束程式為止。回傳結束代碼。
    start_in_tray=True 時不顯示視窗，只放在系統匣（登入時自動啟動用）。
    """
    from .app import run

    return run(argv, scripts_dir, start_in_tray=start_in_tray)
