"""
測試共用的 fixture：AI 接口的測試（test_mcp.py、test_ai_run.py）需要一個開著的 Button Wizard。
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QSettings

from bwapp.library import ScriptLibrary


@pytest.fixture(scope="session")
def ai_app():
    """QApplication（整個測試只建立一個）。"""
    from bwapp.gui.app import create_app

    return create_app(["test"])


@pytest.fixture
def gui(ai_app, tmp_path):
    """開好 AI 接口的主視窗（沒有熱鍵、沒有系統匣），腳本庫在暫存資料夾，裡面有一個「舊腳本」。"""
    from bwapp.gui.instance_server import InstanceServer
    from bwapp.gui.main_window import MainWindow

    library = ScriptLibrary(tmp_path / "scripts")
    library.root.mkdir()
    library.create("舊腳本", code="from bw import *\nlog('舊')\n")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("ai/enabled", True)
    window = MainWindow(library, settings, enable_hotkeys=False, enable_tray=False)
    server = InstanceServer(library.root, window.handle_instance_message, window,
                            session_handler=window.ai.accept_session)
    assert server.listen()
    yield window
    server.close()
    window.bridge.stop_and_wait()
