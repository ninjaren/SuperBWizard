"""
「AI 改過、還沒確認」的紀錄（docs/AI_INTERFACE_PLAN.md 第 4.2 節）。

腳本能做任何事（刪檔案、上網、操作滑鼠），所以 AI 寫的程式碼在執行前要讓使用者看過：

- AI 寫入某個腳本的 .py 檔之前，先把它「現在的樣子」（使用者自己的版本）複製到 ai_approved\\<腳本>\\，
  當作「確認過的版本」；寫入之後在 ai_state.json 記下「AI 改過、還沒確認」。
- 要執行時，比較腳本資料夾裡所有 .py 檔的雜湊值和確認過的版本：
    - 不一樣：跳出確認對話框（顯示和確認過的版本的差異）；
    - 一樣（例如 AI 改了又改回來、使用者從備份還原了）：不用確認，紀錄自動清掉。
- 使用者確認之後，現在的樣子就成為新的「確認過的版本」。
- 從來沒被 AI 改過的腳本不會有紀錄，執行時不會多問（使用者自己寫的、自己在 VS Code 改的都不算）。

ai_state.json 與 ai_approved\\ 都在腳本資料夾外面（見 paths.py），AI 改不到。
這個模組不 import Qt：命令列的 run（Windows 工作排程器執行的）也要用它擋下沒確認過的腳本。
"""

from __future__ import annotations

import configparser
import datetime as dt
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from .paths import approved_dir, settings_path, state_path

STATE_VERSION = 1


def confirm_required(root: str | Path) -> bool:
    """
    使用者有沒有開著「AI 改過的程式碼執行前要確認」（settings.ini 的 [ai] confirm，預設開著）。
    用 configparser 讀（命令列不載入 Qt）；讀不到時當作開著（比較安全）。
    """
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(settings_path(root), encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return True
    value = parser.get("ai", "confirm", fallback="true").strip().lower()
    return value not in ("false", "0", "no", "off")


def python_files(folder: Path) -> dict[str, bytes]:
    """腳本資料夾裡所有的 .py 檔：{相對路徑（用 /）: 內容}。略過 __pycache__。"""
    files: dict[str, bytes] = {}
    if not folder.is_dir():
        return files
    for path in sorted(folder.rglob("*.py")):
        rel = path.relative_to(folder)
        if "__pycache__" in rel.parts or not path.is_file():
            continue
        try:
            files[rel.as_posix()] = path.read_bytes()
        except OSError:
            continue
    return files


def files_hash(files: dict[str, bytes]) -> str:
    """一組檔案的雜湊值（檔名與內容都算進去；換行符號不同也算不同）。"""
    digest = hashlib.sha256()
    for rel in sorted(files):
        digest.update(rel.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[rel]).digest())
    return digest.hexdigest()


def folder_hash(folder: Path) -> str:
    """腳本資料夾裡所有 .py 檔的雜湊值，用來判斷內容和確認過的版本一不一樣。"""
    return files_hash(python_files(folder))


class AiState:
    """ai_state.json 與 ai_approved\\ 的讀寫。每次查詢都重新讀檔：GUI 與命令列可能同時在用。"""

    def __init__(self, root: str | Path):
        """root：腳本資料夾；紀錄檔與確認過的版本都放在它的上一層（AI 改不到）。"""
        self.root = Path(root)
        self.path = state_path(root)
        self.approved_root = approved_dir(root)
        self._baselines: dict[str, str | None] = {}    # before_write 記下的「寫入前」雜湊值（還沒寫入完成）

    # -----------------------------------------------------------------------
    # 檔案
    # -----------------------------------------------------------------------
    def _load(self) -> dict[str, dict[str, Any]]:
        """讀出 {腳本名稱: 紀錄}；檔案不存在或壞掉時當作沒有任何紀錄（最多就是不會要求確認）。"""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if not isinstance(scripts, dict):
            return {}
        return {str(k): v for k, v in scripts.items() if isinstance(v, dict)}

    def _save(self, scripts: dict[str, dict[str, Any]]) -> None:
        """寫回紀錄檔。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"version": STATE_VERSION, "scripts": scripts}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        os.replace(temp, self.path)       # 先寫暫存檔再換掉：寫到一半當機也不會留下壞掉的檔案

    def _snapshot(self, name: str, folder: Path) -> None:
        """把腳本現在的 .py 檔複製到 ai_approved\\<腳本>\\（取代原本的）。"""
        target = self.approved_root / name
        shutil.rmtree(target, ignore_errors=True)
        for rel, content in python_files(folder).items():
            path = target / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    # -----------------------------------------------------------------------
    # AI 寫入
    # -----------------------------------------------------------------------
    def before_write(self, name: str, folder: Path) -> None:
        """
        AI 要寫入這個腳本的 .py 檔之前呼叫。還沒有「AI 改過」的紀錄時，現在的內容就是使用者的版本：
        存一份當作確認過的版本。已經有紀錄時（AI 連續修改）保留原本那一份，差異才會包含 AI 所有的修改。
        """
        if name in self._load():
            return
        files = python_files(folder)
        if files:
            self._snapshot(name, folder)
            self._baselines[name] = files_hash(files)
        else:
            shutil.rmtree(self.approved_root / name, ignore_errors=True)
            self._baselines[name] = None            # 新腳本：沒有確認過的版本，確認時顯示整份程式碼

    def after_write(self, name: str, folder: Path, client: str = "") -> None:
        """AI 寫入成功之後呼叫：記下「AI 改過、還沒確認」。"""
        scripts = self._load()
        entry = scripts.get(name)
        if entry is None:
            baseline = self._baselines.pop(name, None)
            entry = {"approved_hash": baseline}
        entry["changed"] = dt.datetime.now().isoformat(timespec="seconds")
        if client:
            entry["client"] = client
        if folder_hash(folder) == entry.get("approved_hash"):
            scripts.pop(name, None)           # 寫入的內容和確認過的版本一樣：不需要確認
        else:
            scripts[name] = entry
        self._save(scripts)

    # -----------------------------------------------------------------------
    # 查詢與確認
    # -----------------------------------------------------------------------
    def entry(self, name: str) -> dict[str, Any] | None:
        """AI 改過、還沒確認的紀錄（changed：修改時間，client：哪個 AI 工具），沒有時回傳 None。"""
        return self._load().get(name)

    def needs_confirm(self, name: str, folder: Path) -> bool:
        """執行前要不要先讓使用者確認。內容已經和確認過的版本一樣時，順便清掉紀錄。"""
        scripts = self._load()
        entry = scripts.get(name)
        if entry is None:
            return False
        if folder_hash(folder) == entry.get("approved_hash"):
            scripts.pop(name)
            self._save(scripts)
            return False
        return True

    def approved_files(self, name: str) -> dict[str, bytes] | None:
        """
        確認過的版本的 .py 檔；None 表示沒有確認過的版本（AI 建立的新腳本，確認時顯示整份程式碼）。
        """
        entry = self.entry(name)
        if entry is not None and entry.get("approved_hash") is None:
            return None
        folder = self.approved_root / name
        if not folder.is_dir():
            # 有紀錄卻沒有資料夾：AI 新建的腳本（None）；完全沒紀錄：從來沒被 AI 改過（空的）
            return None if entry is not None else {}
        return python_files(folder)

    def approve(self, name: str, folder: Path) -> None:
        """使用者確認了現在的內容：它成為新的確認過的版本，清掉「AI 改過」的紀錄。"""
        self._snapshot(name, folder)
        scripts = self._load()
        if scripts.pop(name, None) is not None:
            self._save(scripts)

    # -----------------------------------------------------------------------
    # 腳本改名、刪除
    # -----------------------------------------------------------------------
    def rename(self, old: str, new: str) -> None:
        """腳本改名時，紀錄與確認過的版本跟著改名。"""
        scripts = self._load()
        if old in scripts:
            scripts[new] = scripts.pop(old)
            self._save(scripts)
        source = self.approved_root / old
        if source.is_dir():
            shutil.rmtree(self.approved_root / new, ignore_errors=True)
            source.rename(self.approved_root / new)

    def forget(self, name: str) -> None:
        """腳本被刪除（或被匯入的腳本取代）時，清掉它的紀錄與確認過的版本。"""
        scripts = self._load()
        if scripts.pop(name, None) is not None:
            self._save(scripts)
        shutil.rmtree(self.approved_root / name, ignore_errors=True)
