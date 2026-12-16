"""
AI 接口用到的檔案位置。

都放在腳本資料夾「旁邊」（和 settings.ini 同一層），而不是腳本資料夾裡面：
AI 只能寫入 scripts\\<腳本>\\ 裡的檔案，備份與紀錄放在外面，AI 就改不到、刪不掉。

    ButtonWizard\\
    ├── scripts\\              腳本（AI 可以讀寫這裡面的檔案）
    ├── settings.ini          設定（AI 改不到，包括「有沒有開啟 AI 接口」）
    ├── ai_history\\<腳本>\\    AI 覆寫檔案之前的備份
    ├── ai_approved\\<腳本>\\   使用者最後一次確認過（或 AI 第一次修改前）的 .py 檔，確認對話框用來顯示差異
    ├── ai_state.json         哪些腳本被 AI 改過、還沒確認
    ├── ai_run\\              run_code 的暫存腳本
    └── logs\\ai.log           AI 的每個動作
"""

from __future__ import annotations

import sys
from pathlib import Path

HISTORY_FOLDER = "ai_history"
HISTORY_KEEP = 20            # 每個腳本最多保留幾份備份（超過時刪掉最舊的）
APPROVED_FOLDER = "ai_approved"
RUN_CODE_FOLDER = "ai_run"
STATE_FILE = "ai_state.json"


def data_dir(root: str | Path) -> Path:
    """settings.ini、logs\\、ai_history\\ 所在的資料夾（腳本資料夾的上一層）。"""
    return Path(root).resolve().parent


def history_dir(root: str | Path) -> Path:
    """AI 覆寫檔案前的備份放這裡（ai_history\\<腳本>\\）。"""
    return data_dir(root) / HISTORY_FOLDER


def approved_dir(root: str | Path) -> Path:
    """使用者最後一次確認過的版本放這裡，確認對話框拿來和目前內容比對差異。"""
    return data_dir(root) / APPROVED_FOLDER


def run_code_dir(root: str | Path) -> Path:
    """run_code 工具的暫存腳本放這裡。"""
    return data_dir(root) / RUN_CODE_FOLDER


def state_path(root: str | Path) -> Path:
    """記錄「哪些腳本被 AI 改過、還沒確認」的檔案。"""
    return data_dir(root) / STATE_FILE


def ai_log_path(root: str | Path) -> Path:
    """AI 每個動作的紀錄檔。"""
    return data_dir(root) / "logs" / "ai.log"


def settings_path(root: str | Path) -> Path:
    """設定檔 settings.ini 的位置（AI 接口是否開啟、權限等級都存在這裡）。"""
    return data_dir(root) / "settings.ini"


def docs_dir() -> Path:
    """
    說明文件（REFERENCE.md 等）的位置：
    - 打包後：exe 旁邊的 docs\\（build.py 會複製過去）
    - 開發環境：專案的 docs\\
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "docs"
    return Path(__file__).resolve().parents[2] / "docs"


def mcp_command(root: str | Path) -> tuple[str, list[str]]:
    """
    AI 工具要執行的指令（程式, 參數），顯示在「AI 接口設定」讓使用者複製到 AI 工具的設定裡。
    - 打包後：ButtonWizardCLI.exe mcp（要用命令列版：視窗版的 ButtonWizard.exe 沒有 stdin／stdout）
    - 開發環境：虛擬環境的 python.exe main.py mcp（不能用 pythonw.exe，理由同上）
    腳本資料夾不是預設位置時，加上 --scripts-dir。
    """
    from ..library import default_scripts_root

    exe = Path(sys.executable).resolve()
    if getattr(sys, "frozen", False):
        cli = exe.with_name("ButtonWizardCLI.exe")
        command, args = str(cli if cli.is_file() else exe), []
    else:
        python = exe.with_name("python.exe")
        command, args = str(python if python.is_file() else exe), [str(Path(__file__).resolve().parents[2] / "main.py")]
    root = Path(root).resolve()
    if root != default_scripts_root().resolve():
        args += ["--scripts-dir", str(root)]
    return command, [*args, "mcp"]
