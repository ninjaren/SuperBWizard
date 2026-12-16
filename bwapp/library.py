"""
腳本庫：管理 scripts/ 資料夾中的腳本。

每個腳本是一個資料夾：
    scripts/<腳本名稱>/main.py      腳本本體（必要）
    scripts/<腳本名稱>/meta.json    名稱、說明、熱鍵、排程等設定（選用）
    scripts/<腳本名稱>/images/      找圖用的樣板圖（選用）
    scripts/<腳本名稱>/libs/        腳本專用的額外套件（選用）
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fsutil import send_to_recycle_bin, validate_name
from .scheduler.rules import Schedule, load_schedules

MAIN_FILE = "main.py"
META_FILE = "meta.json"

# 新腳本的預設內容
NEW_SCRIPT_TEMPLATE = """\
# 新腳本：按 F10 執行／停止，F9 暫停／繼續
from bw import *

log("開始執行")

# 在這裡寫你的腳本，例如：
# click(100, 200)
# press("enter")
# sleep(1)

log("執行完畢")
"""


def default_scripts_root() -> Path:
    """
    預設的腳本資料夾位置：
    - 打包後的 exe：exe 旁邊的 scripts/
    - 開發環境：專案根目錄的 scripts/
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "scripts"
    return Path(__file__).resolve().parent.parent / "scripts"


@dataclass
class ScriptInfo:
    """一個腳本的資訊。"""

    name: str                       # 資料夾名稱
    folder: Path                    # 腳本資料夾
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def main_file(self) -> Path:
        return self.folder / MAIN_FILE

    @property
    def title(self) -> str:
        """顯示用名稱：meta.json 的 title，沒有就用資料夾名稱。"""
        return str(self.meta.get("title") or self.name)

    @property
    def description(self) -> str:
        return str(self.meta.get("description") or "")

    @property
    def schedules(self) -> list[Schedule]:
        """meta.json 裡的排程（格式有誤的會被略過，原因見 schedule_errors）。"""
        return load_schedules(self.meta)[0]

    @property
    def schedule_errors(self) -> list[str]:
        return load_schedules(self.meta)[1]


def load_meta(folder: Path) -> dict[str, Any]:
    """讀取 meta.json；不存在或格式錯誤時回傳空字典。"""
    path = folder / META_FILE
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_meta(folder: Path, meta: dict[str, Any]) -> None:
    """寫入 meta.json（UTF-8，保留中文不轉成 \\uXXXX）。"""
    with open(folder / META_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")


class ScriptLibrary:
    """
    腳本庫：一個資料夾，裡面每個子資料夾是一個腳本（有 main.py 才算）。

    負責列出、建立、改名、刪除腳本與讀寫 meta.json；資料夾名稱就是腳本名稱。
    """
    def __init__(self, root: str | Path | None = None):
        """root：腳本資料夾；不給就用預設位置（程式旁邊的 scripts\\）。"""
        self.root = Path(root).resolve() if root else default_scripts_root()

    def list(self) -> list[ScriptInfo]:
        """列出所有腳本（有 main.py 的子資料夾），依名稱排序。"""
        if not self.root.is_dir():
            return []
        result = []
        for folder in sorted(self.root.iterdir(), key=lambda p: p.name.lower()):
            if folder.is_dir() and (folder / MAIN_FILE).is_file():
                result.append(ScriptInfo(folder.name, folder, load_meta(folder)))
        return result

    def get(self, name: str) -> ScriptInfo | None:
        """依資料夾名稱取得腳本。"""
        folder = self.root / name
        if (folder / MAIN_FILE).is_file():
            return ScriptInfo(name, folder, load_meta(folder))
        return None

    def create(self, name: str, code: str | None = None) -> ScriptInfo:
        """建立新腳本資料夾，含 main.py（預設範本）、meta.json 與 images/。"""
        error = validate_name(name)
        if error:
            raise ValueError(error)
        folder = self.root / name
        if folder.exists():
            raise FileExistsError(f"已經有同名的腳本：{name}")
        (folder / "images").mkdir(parents=True)
        with open(folder / MAIN_FILE, "w", encoding="utf-8", newline="\n") as f:
            f.write(code if code is not None else NEW_SCRIPT_TEMPLATE)
        save_meta(folder, {"title": name, "description": ""})
        return ScriptInfo(name, folder, load_meta(folder))

    def rename(self, old: str, new: str) -> ScriptInfo:
        """重新命名腳本資料夾（meta.json 的 title 若和舊名稱相同，也一起改）。"""
        error = validate_name(new)
        if error:
            raise ValueError(error)
        src, dst = self.root / old, self.root / new
        if not src.is_dir():
            raise FileNotFoundError(f"找不到腳本：{old}")
        # 只差大小寫時（例如 abc → ABC），Windows 會認為 dst 已存在，要另外處理
        if dst.exists() and src.resolve() != dst.resolve():
            raise FileExistsError(f"已經有同名的腳本：{new}")
        src.rename(dst)
        meta = load_meta(dst)
        if meta.get("title") in (None, "", old):
            meta["title"] = new
            save_meta(dst, meta)
        return ScriptInfo(new, dst, meta)

    def delete(self, name: str) -> None:
        """把腳本資料夾移到資源回收筒（可以還原）。"""
        folder = self.root / name
        if not folder.is_dir():
            raise FileNotFoundError(f"找不到腳本：{name}")
        send_to_recycle_bin(folder)

    def save_schedules(self, name: str, schedules: list[Schedule]) -> ScriptInfo:
        """把排程寫進腳本的 meta.json（其他欄位保留不動）；沒有排程時拿掉 schedules 欄位。"""
        info = self.get(name)
        if info is None:
            raise FileNotFoundError(f"找不到腳本：{name}")
        meta = load_meta(info.folder)
        if schedules:
            meta["schedules"] = [s.to_dict() for s in schedules]
        else:
            meta.pop("schedules", None)
        save_meta(info.folder, meta)
        return ScriptInfo(name, info.folder, meta)

    def resolve(self, target: str | Path) -> Path:
        """
        把使用者給的目標轉成要執行的 .py 檔路徑。接受：
        - 腳本名稱（scripts/ 底下的資料夾名稱）
        - 腳本資料夾路徑（會執行裡面的 main.py）
        - .py 檔案路徑
        """
        p = Path(target)
        if p.is_file() and p.suffix.lower() == ".py":
            return p.resolve()
        if p.is_dir() and (p / MAIN_FILE).is_file():
            return (p / MAIN_FILE).resolve()
        info = self.get(str(target))
        if info is not None:
            return info.main_file.resolve()
        raise FileNotFoundError(f"找不到腳本：{target}（腳本資料夾：{self.root}）")
