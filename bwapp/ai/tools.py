"""
AI 接口的工具：每個工具的定義（名稱、說明、參數格式、提示）與處理函式。

在開著的 Button Wizard（GUI 行程）裡執行：權限檢查、日誌、和編輯器同步都在那邊。
這個模組本身不 import Qt，和介面有關的事都透過 ToolContext 交給呼叫的人處理，所以可以直接單元測試。

等級（見 docs/AI_INTERFACE_PLAN.md 第 3 節）：
    1 寫腳本：讀寫、檢查腳本，查指令參考
    2 執行與除錯：執行腳本或一段程式、停止、狀態、排程（要等腳本跑完或使用者確認，結果用 PendingResult 晚一點交回）
    3 看畫面：截圖、文字辨識、視窗清單、取色、截取與測試找圖用的圖片（在 screen_tools.py，使用者另外勾選才開放）
    4 直接操作（還沒做）

等級不是「越高包含越低」：使用者可以只允許 1 和 3（看畫面但不能執行）。所以開放的等級是一個集合。

工具名稱、參數名稱與說明用英文（給 AI 看）；回傳的訊息用繁體中文（使用者也會在日誌看到）。
"""

from __future__ import annotations

import base64
import ctypes
import datetime as dt
import importlib.metadata
import json
import platform
import shutil
import sys
from collections.abc import Callable, Collection
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Protocol

import bw

from .. import __version__
from ..fsutil import validate_name
from ..library import MAIN_FILE, META_FILE, ScriptInfo, ScriptLibrary, load_meta, save_meta
from ..scheduler.rules import Schedule, ScheduleError
from . import checker, guide
from .paths import HISTORY_KEEP, history_dir

# AI 能讀寫的檔案類型（圖片之後由「從畫面截取找圖用的圖片」產生，不讓 AI 直接寫二進位檔）
TEXT_SUFFIXES = frozenset({".py", ".txt", ".csv", ".json", ".md"})
MAX_WRITE_BYTES = 1024 * 1024       # 一次最多寫入 1 MB
MAX_READ_BYTES = 512 * 1024         # 一次最多讀 512 KB（腳本通常只有幾 KB）
MAX_LISTED_FILES = 200              # read_script 最多列出幾個檔案


class ToolError(Exception):
    """工具執行失敗。訊息會原封不動地交給 AI，所以要寫清楚「為什麼」與「下一步可以怎麼做」。"""


class ToolNotFoundError(KeyError):
    """沒有這個工具（或這個工具目前沒有開放）。"""


class ToolContext(Protocol):
    """工具需要的、和介面有關的功能。GUI 由 gui/ai_service.py 提供，測試時可以用假的物件。"""

    library: ScriptLibrary

    def permissions(self) -> dict[str, bool]:
        """目前開放的權限，例如 {"screen": False, "input": False}（給 get_environment 回報）。"""

    def editor_state(self, name: str) -> str | None:
        """腳本在編輯器裡的狀態："dirty"（有沒存的修改）、"open"（開著、沒有修改），沒開著是 None。"""

    def before_write(self, name: str, folder: Path) -> None:
        """AI 要寫入 .py 檔之前：保留使用者的版本（確認對話框用來顯示差異，見 ai/state.py）。"""

    def script_written(self, name: str, file: str, created: bool, meta_changed: bool) -> None:
        """AI 寫入檔案之後：記下「AI 改過」、重新整理腳本清單、重新載入編輯器。"""

    def log(self, text: str) -> None:
        """在主視窗日誌與 logs\\ai.log 記一筆。"""

    # 以下是等級 2 的工具用的（要和正在執行的腳本、等待佇列、確認對話框打交道，只有 GUI 做得到）
    def run_script(self, info: ScriptInfo, timeout: int) -> PendingResult:
        """排進等待佇列執行；需要時先讓使用者確認。腳本結束（或逾時、被拒絕）時交回結果。"""

    def run_code(self, code: str, timeout: int) -> PendingResult:
        """把一段程式存成暫存腳本執行（一定先讓使用者確認，除非使用者允許這個連線不用再問）。"""

    def stop_script(self) -> dict[str, Any]:
        """停止正在執行的腳本（等同按 F10）。"""

    def status(self) -> dict[str, Any]:
        """正在執行什麼、佇列裡有什麼、有沒有確認對話框在等使用者。"""

    def schedules_paused(self) -> bool:
        """使用者有沒有暫停「Button Wizard 開著時」的排程。"""

    def set_schedules(self, info: ScriptInfo, schedules: list[Schedule]) -> PendingResult:
        """一定先讓使用者確認，確認後才寫入 meta.json（並更新 Windows 工作排程器）。"""

    # 等級 3 用的
    def background(self, work: Callable[[], ToolResult]) -> PendingResult:
        """
        在背景執行緒執行 work（截圖、文字辨識要花一點時間，不能卡住介面），結果交回 PendingResult。
        work 丟出的 ToolError 會變成工具錯誤。測試用的假物件可以直接在同一個執行緒執行。
        """


@dataclass
class ToolResult:
    """
    工具的結果。data 是結構化的內容（MCP 的 structuredContent）；
    text 是給 AI 讀的文字版，沒給的話就用 data 的 JSON。
    """

    data: dict[str, Any]
    text: str | None = None
    is_error: bool = False
    images: list[bytes] = field(default_factory=list)     # PNG 圖片（截圖）；放在 content 的 image 項目

    @classmethod
    def error(cls, message: str) -> ToolResult:
        """建立一個錯誤結果：AI 會看到 message，可以依說明修正後再試。"""
        return cls({"error": message}, text=message, is_error=True)

    def to_mcp(self) -> dict[str, Any]:
        """換成 MCP 的 CallToolResult：content（文字與圖片）、isError、structuredContent（結構化資料）。"""
        text = self.text if self.text is not None else json.dumps(self.data, ensure_ascii=False, indent=2)
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for png in self.images:
            content.append({"type": "image", "data": base64.b64encode(png).decode("ascii"), "mimeType": "image/png"})
        result: dict[str, Any] = {"content": content, "isError": self.is_error}
        # 一般的錯誤只有訊息；執行腳本「沒有成功」（逾時、被拒絕）時還有狀態與日誌，也一起交給 AI
        if not self.is_error or set(self.data) - {"error"}:
            result["structuredContent"] = self.data
        return result


def error_result(message: str) -> dict[str, Any]:
    """MCP 的工具錯誤：isError=true 的結果（不是 JSON-RPC 錯誤），AI 看得到訊息、可以自己修正。"""
    return ToolResult.error(message).to_mcp()


class PendingResult:
    """
    還沒有結果的工具呼叫：執行腳本要等它跑完，設定排程要等使用者按確認。

    GUI 在結果出來時呼叫 resolve()；ai_service 在那之前先保留管道連線，等結果出來才回覆 MCP 行程。
    AI 工具取消這次呼叫（或 MCP 行程結束）時呼叫 cancel()，由 on_cancel 停止腳本、關閉確認對話框。
    """

    def __init__(self, on_cancel: Callable[[], None] | None = None):
        """on_cancel：AI 工具取消這次呼叫時要做的事（停止腳本、關閉確認對話框）。"""
        self.result: ToolResult | None = None
        self.on_cancel = on_cancel
        self._callbacks: list[Callable[[ToolResult], None]] = []

    @property
    def done(self) -> bool:
        """結果是否已經出來。"""
        return self.result is not None

    def resolve(self, result: ToolResult) -> None:
        """交出結果（只有第一次有效）。"""
        if self.result is not None:
            return
        self.result = result
        for callback in self._callbacks:
            callback(result)
        self._callbacks.clear()

    def add_done_callback(self, callback: Callable[[ToolResult], None]) -> None:
        """結果出來時呼叫 callback；已經有結果就立刻呼叫。"""
        if self.result is not None:
            callback(self.result)
        else:
            self._callbacks.append(callback)

    def cancel(self) -> None:
        """取消這次呼叫；已經有結果時不做任何事（來不及取消了）。"""
        if self.result is None and self.on_cancel is not None:
            self.on_cancel()


@dataclass(frozen=True)
class Tool:
    """
    一個 AI 工具的定義：名稱、說明、參數格式、處理函式，以及開放等級與給 AI 工具的提示旗標。

    level：1 = 讀寫腳本，2 = 執行與排程，3 = 看畫面；使用者在設定裡分別開放。
    read_only／destructive／idempotent／open_world 會變成 MCP 的 annotations，讓 AI 工具決定要不要先問使用者。
    """
    name: str
    title: str
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...]
    handler: Callable[[ToolContext, dict[str, Any]], ToolResult]
    level: int = 1
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True
    defaults: dict[str, Any] = field(default_factory=dict)
    effect: str | None = None       # 說明最後那一句「會有什麼影響」；None = 依 read_only 自動產生
    open_world: bool = False        # 會不會影響這台電腦上 Button Wizard 腳本以外的東西（執行腳本會）

    def full_description(self) -> str:
        """
        說明文字，最後自動加上「會不會改檔案」。

        annotations 的 readOnlyHint 也有同樣的資訊，但不是每個 AI 工具都會把 annotations 給模型看
        （實測 Claude Code 的模型就只看得到說明文字），所以在文字裡再寫一次。由旗標自動產生，之後新增的工具也不會漏掉。
        """
        if self.effect is not None:
            effect = self.effect
        elif self.read_only:
            effect = "Read-only: changes nothing."
        else:
            effect = "Changes files on disk; the previous version is backed up to ai_history first."
        return f"{self.description} {effect}"

    def definition(self) -> dict[str, Any]:
        """MCP tools/list 裡的一項。"""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.full_description(),
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
                "additionalProperties": False,
            },
            # 給 AI 工具決定「這個動作要不要先問使用者」的提示
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                # 等級 1 只動這台電腦上的 Button Wizard 腳本；執行腳本就可能動到任何東西
                "openWorldHint": self.open_world,
            },
        }


TOOLS: dict[str, Tool] = {}


def _register(name: str, *, title: str, description: str, properties: dict[str, dict[str, Any]] | None = None,
              required: tuple[str, ...] = (), level: int = 1, read_only: bool = True,
              destructive: bool = False, idempotent: bool = True, effect: str | None = None,
              open_world: bool = False):
    """裝飾器：把處理函式註冊成一個工具，放進 TOOLS。參數的預設值從 properties 的 default 取出。"""
    def decorator(func: Callable[[ToolContext, dict[str, Any]], ToolResult | PendingResult]):
        """真正做註冊的函式；回傳原本的函式，所以被裝飾的函式還是可以直接呼叫（測試用）。"""
        props = properties or {}
        defaults = {k: v["default"] for k, v in props.items() if "default" in v}
        TOOLS[name] = Tool(name, title, description, props, required, func, level,
                           read_only, destructive, idempotent, defaults, effect, open_world)
        return func
    return decorator


def _levels(allowed: int | Collection[int]) -> frozenset[int]:
    """開放的等級：一個整數 n 代表 1～n（測試與舊的呼叫方式），也可以直接給集合。"""
    if isinstance(allowed, int):
        return frozenset(range(1, allowed + 1))
    return frozenset(allowed)


def list_tools(allowed: int | Collection[int]) -> list[dict[str, Any]]:
    """目前開放的工具。"""
    levels = _levels(allowed)
    return [t.definition() for t in TOOLS.values() if t.level in levels]


def call_tool(ctx: ToolContext, name: str, args: dict[str, Any] | None,
              allowed: int | Collection[int]) -> dict[str, Any] | PendingResult:
    """
    執行工具，回傳 MCP 的 CallToolResult；要等一下才有結果的工具（執行腳本、截圖等）回傳 PendingResult。
    沒有這個工具（或沒有開放）時丟出 ToolNotFoundError；其他錯誤都轉成 isError 的結果交給 AI。
    """
    tool = TOOLS.get(name)
    if tool is None or tool.level not in _levels(allowed):
        raise ToolNotFoundError(name)
    try:
        values = _validate(tool, args or {})
        result = tool.handler(ctx, values)
        return result if isinstance(result, PendingResult) else result.to_mcp()
    except ToolError as e:
        return error_result(str(e))
    except OSError as e:
        return error_result(f"檔案操作失敗：{e}")


# ---------------------------------------------------------------------------
# 參數檢查：AI 工具不一定會先依 inputSchema 檢查，這裡再擋一次
# ---------------------------------------------------------------------------
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def _validate(tool: Tool, args: dict[str, Any]) -> dict[str, Any]:
    """
    依工具的參數格式檢查 AI 給的參數，回傳「預設值 + 收到的值」。

    檢查：沒有多餘的參數、必要的參數都有、型別正確、數字在範圍內。
    錯誤訊息會列出可以用的參數，AI 看了就知道怎麼改。
    """
    if not isinstance(args, dict):
        raise ToolError("參數要是 JSON 物件")
    unknown = sorted(set(args) - set(tool.properties))
    if unknown:
        allowed = ", ".join(tool.properties) or "無"
        raise ToolError(f"{tool.name} 沒有這些參數：{', '.join(unknown)}（可以用的參數：{allowed}）")
    for key in tool.required:
        if args.get(key) is None:
            raise ToolError(f"{tool.name} 缺少參數 {key}")
    values = dict(tool.defaults)
    for key, value in args.items():
        if value is None:
            continue                      # null 當作沒給
        expected = tool.properties[key].get("type")
        py_type = _TYPES.get(expected)
        # bool 是 int 的子類別：integer、number 參數不接受 true/false
        numeric = expected in ("integer", "number")
        if py_type and (not isinstance(value, py_type) or (numeric and isinstance(value, bool))):
            raise ToolError(f"參數 {key} 要是 {expected}，收到的是 {type(value).__name__}")
        schema = tool.properties[key]
        if numeric:
            low, high = schema.get("minimum"), schema.get("maximum")
            if (low is not None and value < low) or (high is not None and value > high):
                raise ToolError(f"參數 {key} 要在 {low}～{high} 之間，收到的是 {value}")
        values[key] = value
    return values


# ---------------------------------------------------------------------------
# 共用：腳本與檔案路徑
# ---------------------------------------------------------------------------
def _script(ctx: ToolContext, name: str) -> ScriptInfo:
    """取得已經存在的腳本。名稱一定要先檢查：".." 之類的名稱會指到腳本資料夾外面。"""
    problem = validate_name(name)
    if problem:
        raise ToolError(f"腳本名稱不正確：{problem}")
    info = ctx.library.get(name)
    if info is None:
        raise ToolError(f"找不到腳本「{name}」。可以用 list_scripts 看有哪些腳本，或用 write_script 建立新的腳本。")
    return info


def _relative_file(file: str, for_write: bool) -> str:
    """
    檢查腳本資料夾裡的相對路徑，回傳統一用 / 分隔的寫法。
    不接受：絕對路徑、磁碟代號、..、空白的路徑段、不能讀寫的副檔名；寫入時也不接受 meta.json。
    """
    text = (file or "").strip().replace("\\", "/")
    if not text:
        raise ToolError("檔案名稱不能是空白")
    win = PureWindowsPath(text)
    if win.drive or win.root or text.startswith("/"):
        raise ToolError(f"「{file}」要是腳本資料夾裡的相對路徑，例如 main.py 或 data/names.txt")
    parts = PurePosixPath(text).parts
    if any(p in ("", ".", "..") for p in parts) or any(p != p.strip() or p.endswith(".") for p in parts):
        raise ToolError(f"「{file}」不是正確的相對路徑（不能有 ..、前後空白或以句點結尾的名稱）")
    for p in parts:
        problem = validate_name(p)
        if problem:
            raise ToolError(f"「{file}」：{problem}")
    rel = "/".join(parts)
    suffix = PurePosixPath(rel).suffix.lower()
    if suffix not in TEXT_SUFFIXES:
        raise ToolError(f"只能{'寫入' if for_write else '讀取'}這些類型的檔案：{'、'.join(sorted(TEXT_SUFFIXES))}")
    if for_write and rel.lower() == META_FILE:
        raise ToolError("不能直接寫入 meta.json：標題與說明請用 write_script 的 title、description 參數設定")
    if parts[0].lower() == "__pycache__":
        raise ToolError("不能讀寫 __pycache__ 裡的檔案")
    return rel


def _resolve(info: ScriptInfo, rel: str) -> Path:
    """相對路徑 → 實際路徑，並確認真的在腳本資料夾裡（擋住指向外面的連結、捷徑）。"""
    folder = info.folder.resolve()
    path = (folder / rel).resolve()
    if not path.is_relative_to(folder):
        raise ToolError(f"「{rel}」在腳本資料夾外面")
    return path


def _read_text(path: Path) -> str:
    """讀文字檔；統一成 \\n 換行。不是 UTF-8 時改用系統編碼（舊的記事本存的檔案）。"""
    if path.stat().st_size > MAX_READ_BYTES:
        raise ToolError(f"檔案太大（{path.stat().st_size // 1024} KB），最多只能讀 {MAX_READ_BYTES // 1024} KB")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("mbcs", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _list_files(folder: Path) -> list[dict[str, Any]]:
    """列出腳本資料夾裡的檔案（相對路徑與大小），略過 __pycache__；最多 MAX_LISTED_FILES 個。"""
    files = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if not path.is_file() or "__pycache__" in rel.parts:
            continue
        files.append({"path": rel.as_posix(), "bytes": path.stat().st_size})
        if len(files) >= MAX_LISTED_FILES:
            break
    return files


def _backup(ctx: ToolContext, info: ScriptInfo, rel: str, path: Path) -> str | None:
    """
    覆寫之前把舊的檔案複製到 ai_history\\<腳本>\\<日期時間>\\<相對路徑>。
    每個腳本最多保留 HISTORY_KEEP 份，多的刪掉最舊的。回傳備份的位置（相對於 ai_history\\）。
    """
    if not path.is_file():
        return None
    base = history_dir(ctx.library.root) / info.name
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]   # 精確到毫秒，連續寫入也不會撞名
    target = base / stamp / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)
    versions = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in versions[:-HISTORY_KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return f"{info.name}/{stamp}/{rel}"


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _write(ctx: ToolContext, info: ScriptInfo, rel: str, content: str) -> tuple[str | None, int]:
    """寫入檔案（先備份舊的）。回傳 (備份位置, 行數)。"""
    data = content.encode("utf-8")
    if len(data) > MAX_WRITE_BYTES:
        raise ToolError(f"內容太大（{len(data) // 1024} KB），一次最多寫入 {MAX_WRITE_BYTES // 1024} KB")
    path = _resolve(info, rel)
    if path.is_dir():
        raise ToolError(f"「{rel}」是資料夾")
    backup = _backup(ctx, info, rel, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    return backup, content.count("\n") + (0 if content.endswith("\n") or not content else 1)


def _is_python(rel: str) -> bool:
    return rel.lower().endswith(".py")


def _check(info_folder: Path | None, rel: str, content: str) -> dict[str, Any] | None:
    """寫入 .py 檔之後的自動檢查。"""
    if not rel.lower().endswith(".py"):
        return None
    return checker.check_source(content, info_folder, PurePosixPath(rel).name)


def _refuse_if_editing(ctx: ToolContext, name: str, rel: str) -> None:
    """使用者正在編輯器裡改這個腳本、還沒存檔時不能寫入，不然兩邊的修改會互相覆蓋。"""
    if rel == MAIN_FILE and ctx.editor_state(name) == "dirty":
        raise ToolError(f"使用者正在 Button Wizard 的編輯器裡修改「{name}」，還沒有存檔。"
                        "請等使用者存檔（或請使用者放棄修改）後再寫入。")


# ===========================================================================
# 工具：等級 1（寫腳本）
# ===========================================================================
@_register(
    "get_environment",
    title="Button Wizard environment",
    description=(
        "Get Button Wizard's version, the scripts folder, each monitor's area in physical pixels and its "
        "display scaling, the Windows version, the Python packages scripts can import, and which tool "
        "permissions the user has enabled. Call this before writing coordinate-related code."
    ),
)
def _get_environment(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    packages = {}
    for module, dist in (("numpy", "numpy"), ("cv2", "opencv-python-headless"), ("mss", "mss")):
        try:
            packages[module] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            packages[module] = "bundled"
    data = {
        "button_wizard_version": __version__,
        "scripts_dir": str(ctx.library.root),
        "monitors": _monitors(),
        "windows": f"{platform.system()} {platform.release()} (build {sys.getwindowsversion().build})",
        "python": platform.python_version(),
        "packages": packages,
        "notes": [
            "Coordinates are physical pixels; with several monitors they can be negative.",
            "Scripts can also import the Python standard library, and pure-Python packages placed in "
            "scripts/<name>/libs/.",
        ],
        "permissions": ctx.permissions(),
    }
    return ToolResult(data)


def _monitors() -> list[dict[str, Any]]:
    """每個螢幕的範圍與縮放比例（例如 1.25 = 125%）。"""
    result = []
    try:
        user32, shcore = ctypes.WinDLL("user32"), ctypes.WinDLL("shcore")
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
    except (AttributeError, OSError):
        user32 = shcore = None
    for m in bw.monitors():
        scale = None
        if user32 is not None:
            # 螢幕中央那一點所在的螢幕，問它的 DPI（96 = 100%）
            center = wintypes.POINT(m.left + m.width // 2, m.top + m.height // 2)
            hmon = user32.MonitorFromPoint(center, 2)          # MONITOR_DEFAULTTONEAREST
            dpi_x, dpi_y = ctypes.c_uint(), ctypes.c_uint()
            if hmon and shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                scale = round(dpi_x.value / 96, 2)
        result.append({
            "left": m.left, "top": m.top, "width": m.width, "height": m.height,
            "primary": (m.left, m.top) == (0, 0),     # 主螢幕的左上角一定是 (0, 0)
            "scale": scale,
        })
    return result


@_register(
    "get_guide",
    title="Script writing guide and reference",
    description=(
        "Without a topic: the rules for writing good Button Wizard scripts plus the reference's table of "
        "contents. With a topic: the full reference for one bw function (e.g. 'click_text', 'find_image', "
        "'Window.find'), a chapter number (e.g. '10'), or a word in a chapter title (e.g. '視窗'). "
        "Read the guide before writing your first script."
    ),
    properties={"topic": {"type": "string", "description": "Function name, chapter number or title word."}},
)
def _get_guide(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """get_guide 工具：不給 topic 回傳寫腳本的規則與目錄；給 topic 回傳指令參考的那一段。"""
    topic = (args.get("topic") or "").strip()
    if not topic:
        text = guide.guide_text()
        return ToolResult({"topic": None, "text": text}, text=text)
    text, found = guide.lookup(topic)
    if not text:
        hint = f"是不是要找：{', '.join(found)}？" if found else "不指定 topic 可以看到所有章節與指令名稱。"
        raise ToolError(f"指令參考裡找不到「{topic}」。{hint}")
    return ToolResult({"topic": topic, "sections": found, "text": text}, text=text)


@_register(
    "list_scripts",
    title="List scripts",
    description=(
        "List all scripts in the Button Wizard scripts folder with their title, description, number of "
        "enabled schedules and last modification time."
    ),
)
def _list_scripts(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """list_scripts 工具：所有腳本的名稱、標題、說明、啟用中的排程數與修改時間。"""
    scripts = []
    for info in ctx.library.list():
        try:
            modified = dt.datetime.fromtimestamp(info.main_file.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            modified = None
        scripts.append({
            "name": info.name,
            "title": info.title,
            "description": info.description,
            "schedules": sum(1 for s in info.schedules if s.enabled),
            "modified": modified,
        })
    return ToolResult({"scripts_dir": str(ctx.library.root), "scripts": scripts})


@_register(
    "read_script",
    title="Read a script file",
    description=(
        "Read a text file of a script (main.py by default) and list the files in the script folder. "
        "The content is returned exactly as saved on disk, without line numbers."
    ),
    properties={
        "name": {"type": "string", "description": "Script name (folder name in the scripts folder)."},
        "file": {"type": "string", "default": MAIN_FILE,
                 "description": "Relative path inside the script folder, e.g. main.py or data/names.txt."},
    },
    required=("name",),
)
def _read_script(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """read_script 工具：讀腳本裡的一個檔案。使用者正在編輯器裡改、還沒存檔時，提醒 AI 讀到的是存檔的版本。"""
    info = _script(ctx, args["name"])
    rel = _relative_file(args["file"], for_write=False)
    path = _resolve(info, rel)
    if not path.is_file():
        existing = ", ".join(f["path"] for f in _list_files(info.folder))
        raise ToolError(f"「{info.name}」裡沒有 {rel}。資料夾裡的檔案：{existing}")
    content = _read_text(path)
    data: dict[str, Any] = {
        "name": info.name, "file": rel, "content": content,
        "lines": len(content.splitlines()), "files": _list_files(info.folder),
    }
    header = f"# {info.name}/{rel}（{data['lines']} 行）"
    if rel == MAIN_FILE and ctx.editor_state(info.name) == "dirty":
        data["editor_has_unsaved_changes"] = True
        header += "\n# 注意：使用者正在編輯器裡修改這個腳本、還沒存檔，這是存檔的版本；現在寫入會被拒絕。"
    ctx.log(f"AI：讀取「{info.name}」的 {rel}")
    return ToolResult(data, text=f"{header}\n\n{content}")


# 寫入工具共用的說明：失敗時回什麼、檢查結果在哪裡（實測 AI 看不出兩種回覆的差別）
_RESULT_NOTE = (
    "If the request cannot be carried out (unknown script, bad path, old_text not found, the user has "
    "unsaved changes in the editor, ...), nothing is written and the result is a tool error (isError) "
    "whose text explains what to do. Problems in the code itself are not errors: the file is written and "
    "they are reported in check (same format as check_script: ok, problems)."
)

_CODE_PROPS = {
    "name": {"type": "string", "description": "Script name. A new script is created if it does not exist."},
    "file": {"type": "string", "default": MAIN_FILE,
             "description": "Relative path inside the script folder (.py .txt .csv .json .md). Not meta.json."},
}


@_register(
    "write_script",
    title="Write a script file",
    description=(
        "Create a new script, or replace the whole content of one of its text files (main.py by default). "
        "Python files are checked automatically after writing (syntax errors, misspelled bw names, missing "
        "modules). Use edit_script for small changes. Writing does not run anything. " + _RESULT_NOTE
    ),
    properties={
        **_CODE_PROPS,
        "code": {"type": "string", "description": "The complete new file content."},
        "title": {"type": "string", "description": (
            "Display title shown in Button Wizard's script list (stored in meta.json; the folder name stays "
            "`name`). Recommended for new scripts. Omit to keep the current title; an empty string resets it "
            "to the script name.")},
        "description": {"type": "string", "description": (
            "One-line description shown under the title in Button Wizard's script list. Recommended for new "
            "scripts. Omit to keep the current description; an empty string clears it.")},
    },
    required=("name", "code"),
    read_only=False,
    destructive=True,          # 會覆寫檔案（有備份，但對 AI 工具來說仍然是覆寫）
    idempotent=True,
)
def _write_script(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """
    write_script 工具：寫入整個檔案；腳本不存在時建立新腳本。

    寫入 .py 檔前先通知 AiState（記下使用者的版本，之後執行前要使用者確認）；覆寫前會先備份。
    寫完自動檢查程式碼，結果放在 check 裡回給 AI。
    """
    name = args["name"]
    problem = validate_name(name)
    if problem:
        raise ToolError(f"腳本名稱不正確：{problem}")
    rel = _relative_file(args["file"], for_write=True)
    code = _normalize_newlines(args["code"])
    info = ctx.library.get(name)
    created = False
    if info is None:
        if rel != MAIN_FILE:
            raise ToolError(f"還沒有「{name}」這個腳本：請先用 file=main.py 建立腳本，再寫入其他檔案")
        if (ctx.library.root / name).exists():
            raise ToolError(f"腳本資料夾裡已經有「{name}」資料夾，但裡面沒有 main.py；請換一個名稱")
        ctx.before_write(name, ctx.library.root / name)
        info = ctx.library.create(name, code)
        created, backup = True, None
        # 行數：換行的數量，最後一行沒有換行結尾時再加 1
        lines = code.count("\n") + (0 if code.endswith("\n") or not code else 1)
    else:
        _refuse_if_editing(ctx, name, rel)
        if _is_python(rel):
            ctx.before_write(info.name, info.folder)
        backup, lines = _write(ctx, info, rel, code)

    meta_changed = _update_meta(info, args.get("title"), args.get("description"))
    ctx.script_written(info.name, rel, created, meta_changed)
    ctx.log(f"AI：{'建立腳本' if created else '寫入'}「{info.name}」的 {rel}（{lines} 行）")
    data = {"name": info.name, "file": rel, "created": created, "lines": lines, "backup": backup,
            "check": _check(info.folder, rel, code)}
    return ToolResult(data)


def _update_meta(info: ScriptInfo, title: str | None, description: str | None) -> bool:
    """設定 meta.json 的標題與說明（只改這兩個欄位，排程等其他欄位不動）。"""
    if title is None and description is None:
        return False
    meta = load_meta(info.folder)
    if title is not None:
        meta["title"] = title.strip() or info.name
    if description is not None:
        meta["description"] = description.strip()
    save_meta(info.folder, meta)
    return True


@_register(
    "edit_script",
    title="Edit part of a script file",
    description=(
        "Replace one exact piece of text in a script file (main.py by default). old_text must appear "
        "exactly once (include a few surrounding lines to make it unique), unless replace_all is true. "
        "Whitespace and indentation must match the file exactly - read_script first. "
        "Python files are checked after editing. The result lists the changed line ranges and shows "
        "the edited region with line numbers, so you usually do not need to read the file again. "
        + _RESULT_NOTE
    ),
    properties={
        **_CODE_PROPS,
        "name": {"type": "string", "description": "Script name."},
        "old_text": {"type": "string", "description": "Exact text to replace."},
        "new_text": {"type": "string", "description": "Replacement text (may be empty to delete)."},
        "replace_all": {"type": "boolean", "default": False,
                        "description": "Replace every occurrence instead of requiring exactly one."},
    },
    required=("name", "old_text", "new_text"),
    read_only=False,
    destructive=True,
    idempotent=False,
)
def _edit_script(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """
    edit_script 工具：把檔案裡的一段文字換成新的文字（old_text 必須剛好出現一次，除非 replace_all）。

    回傳改到的行號範圍與附行號的預覽，AI 通常不用再讀一次檔案。
    """
    info = _script(ctx, args["name"])
    rel = _relative_file(args["file"], for_write=True)
    path = _resolve(info, rel)
    if not path.is_file():
        raise ToolError(f"「{info.name}」裡沒有 {rel}；要建立新檔案請用 write_script")
    _refuse_if_editing(ctx, info.name, rel)
    old, new = _normalize_newlines(args["old_text"]), _normalize_newlines(args["new_text"])
    if not old:
        raise ToolError("old_text 不能是空白")
    content = _read_text(path)
    # 先數出現幾次：0 次代表 AI 記得的內容已經過時；多次代表無法確定要改哪一處
    count = content.count(old)
    if count == 0:
        raise ToolError(f"{rel} 裡找不到 old_text。請先用 read_script 讀取最新的內容，注意空白與縮排要完全一樣。")
    if count > 1 and not args["replace_all"]:
        raise ToolError(f"old_text 在 {rel} 裡出現了 {count} 次。請多包含幾行上下文讓它只出現一次，"
                        "或設定 replace_all=true 全部取代。")
    updated, changes = _replace(content, old, new)
    if _is_python(rel):
        ctx.before_write(info.name, info.folder)
    backup, lines = _write(ctx, info, rel, updated)
    ctx.script_written(info.name, rel, False, False)
    ctx.log(f"AI：修改「{info.name}」的 {rel}（取代 {count} 處）")
    preview = _preview(updated, changes)
    data = {"name": info.name, "file": rel, "replacements": count, "lines": lines,
            "changes": changes, "preview": preview, "backup": backup, "check": _check(info.folder, rel, updated)}
    # 文字版：預覽要原樣顯示（放在 JSON 裡換行會變成 \n，很難讀），其他欄位照樣用 JSON
    rest = {k: v for k, v in data.items() if k != "preview"}
    text = (f"已修改 {info.name}/{rel}（取代 {count} 處，現在共 {lines} 行）。修改後的內容：\n\n{preview}\n\n"
            + json.dumps(rest, ensure_ascii=False, indent=2))
    return ToolResult(data, text=text)


PREVIEW_CONTEXT = 2          # 預覽時，改到的地方上下各多顯示幾行
PREVIEW_MAX_CHANGES = 3      # 最多預覽幾處（replace_all 改了很多處時，其餘只列行號）
PREVIEW_MAX_LINES = 60       # 預覽最多幾行


def _replace(content: str, old: str, new: str) -> tuple[str, list[dict[str, int]]]:
    """
    把每一處 old 換成 new，同時記下每一處在「新內容」裡的行號範圍（從 1 開始）。

    刪除（new 是空字串）時，start_line == end_line == 刪除位置所在的那一行。
    """
    parts: list[str] = []
    changes: list[dict[str, int]] = []
    position = 0
    line = 1                  # 新內容目前寫到第幾行
    while True:
        found = content.find(old, position)
        if found < 0:
            break
        before = content[position:found]
        parts.append(before)
        line += before.count("\n")
        parts.append(new)
        end = line + max(new.count("\n") - (1 if new.endswith("\n") else 0), 0)
        changes.append({"start_line": line, "end_line": end})
        line += new.count("\n")
        position = found + len(old)
    parts.append(content[position:])
    return "".join(parts), changes


def _preview(content: str, changes: list[dict[str, int]]) -> str:
    """改到的地方（含上下幾行）加上行號，讓 AI 不用再讀一次檔案就能確認。"""
    lines = content.split("\n")
    shown: list[str] = []
    last = 0
    for change in changes[:PREVIEW_MAX_CHANGES]:
        start = max(1, change["start_line"] - PREVIEW_CONTEXT, last + 1)
        end = min(len(lines), change["end_line"] + PREVIEW_CONTEXT)
        if start > end:
            continue
        if shown and start > last + 1:
            shown.append("...")
        shown.extend(f"{n:>4} | {lines[n - 1]}" for n in range(start, end + 1))
        last = end
    if len(shown) > PREVIEW_MAX_LINES:
        shown = [*shown[:PREVIEW_MAX_LINES], "...（太長，省略）"]
    if len(changes) > PREVIEW_MAX_CHANGES:
        rest = ", ".join(str(c["start_line"]) for c in changes[PREVIEW_MAX_CHANGES:])
        shown.append(f"...（另外 {len(changes) - PREVIEW_MAX_CHANGES} 處，在第 {rest} 行）")
    return "\n".join(shown)


@_register(
    "check_script",
    title="Check a script without running it",
    description=(
        "Check Python code for syntax errors, undefined or misspelled names (e.g. 'clik' instead of "
        "'click'), modules that cannot be imported, and common mistakes (time.sleep, input(), bare except). "
        "Give either a script name (checks its main.py or another .py file) or code. Nothing is run. "
        "Returns ok (false only when there is at least one error) and problems: a list of "
        "{line, column, message, severity} where severity is 'error' or 'warning'."
    ),
    properties={
        "name": {"type": "string", "description": "Script name to check."},
        "file": {"type": "string", "default": MAIN_FILE, "description": "Python file inside the script folder."},
        "code": {"type": "string", "description": "Code to check instead of a saved script."},
    },
)
def _check_script(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """check_script 工具：不執行、只檢查程式碼（已存檔的腳本或一段程式碼，兩者擇一）。"""
    name, code = args.get("name"), args.get("code")
    # 兩個都給或兩個都沒給都不行
    if (name is None) == (code is None):
        raise ToolError("請給 name（檢查已存檔的腳本）或 code（檢查一段程式碼），兩個只能給一個")
    if code is not None:
        result = checker.check_source(_normalize_newlines(code))
        return ToolResult({"source": "code", **result})
    info = _script(ctx, name)
    rel = _relative_file(args["file"], for_write=False)
    if not rel.lower().endswith(".py"):
        raise ToolError("只能檢查 .py 檔")
    path = _resolve(info, rel)
    if not path.is_file():
        raise ToolError(f"「{info.name}」裡沒有 {rel}")
    result = checker.check_source(_read_text(path), info.folder, PurePosixPath(rel).name)
    return ToolResult({"source": f"{info.name}/{rel}", **result})


# ===========================================================================
# 工具：等級 2（執行與除錯）
# ===========================================================================
RUN_LOG_HEAD = 20           # 日誌太長時，保留開頭幾行……
RUN_LOG_TAIL = 180          # ……與最後幾行（避免一次塞爆 AI 的上下文）

# run_script／run_code 的結果狀態（AI 看的是英文代碼，訊息是繁體中文）
RUN_STATUS_TEXT = {
    "finished": "執行完畢",
    "error": "發生錯誤",
    "stopped": "被停止",
    "killed": "沒有回應停止要求，被強制結束",
    "timeout": "超過時間限制，已經停止",
    "rejected": "使用者拒絕執行",
    "no_response": "使用者沒有回應確認對話框，沒有執行",
    "not_run": "沒有執行",
    "cancelled": "AI 工具取消了這次執行",
}

_CONFIRM_NOTE = (
    "Scripts really control this computer's mouse and keyboard. If the code was changed by AI and the user "
    "has not reviewed it yet, Button Wizard first shows the user a confirmation dialog with the changes "
    "(up to 5 minutes; that time does not count toward timeout). If the user declines, status is 'rejected' - "
    "do not retry; ask the user what to change instead."
)


def run_result(name: str, status: str, *, seconds: float | None, waited: float, logs: list[tuple[float, str, str]],
               error: str | None = None, error_line: int | None = None, message: str | None = None) -> ToolResult:
    """
    run_script／run_code 的結果。logs 是 (時間, 等級, 文字)；error 是 traceback（只留使用者腳本的部分）。
    status 是 finished／error 以外的狀態時，結果標成 isError：AI 工具比較會注意到「沒有成功」。
    """
    lines = [f"[{dt.datetime.fromtimestamp(t):%H:%M:%S}] [{level}] {text}" for t, level, text in logs]
    if len(lines) > RUN_LOG_HEAD + RUN_LOG_TAIL:
        skipped = len(lines) - RUN_LOG_HEAD - RUN_LOG_TAIL
        lines = [*lines[:RUN_LOG_HEAD], f"……（省略 {skipped} 行）……", *lines[-RUN_LOG_TAIL:]]
    summary = message or f"「{name}」{RUN_STATUS_TEXT.get(status, status)}"
    if seconds is not None:
        summary += f"，執行了 {seconds:.1f} 秒"
    if waited >= 1:
        summary += f"（先在佇列裡等了 {waited:.0f} 秒）"
    data: dict[str, Any] = {
        "name": name, "status": status, "seconds": None if seconds is None else round(seconds, 2),
        "queued_seconds": round(waited, 1), "log": lines,
    }
    if error:
        data["error"] = error
        data["error_line"] = error_line
    text = summary + "。"
    text += "\n\n日誌：\n" + "\n".join(lines) if lines else "\n\n（沒有日誌）"
    if error:
        where = f"（main.py 第 {error_line} 行）" if error_line else ""
        text += f"\n\n錯誤{where}：\n{error.rstrip()}"
    data["summary"] = summary
    return ToolResult(data, text=text, is_error=status not in ("finished", "error"))


_TIMEOUT = {"type": "integer", "minimum": 1, "maximum": 600}


@_register(
    "run_script",
    title="Run a script",
    description=(
        "Run a saved script in Button Wizard and wait until it ends, then return its status "
        "(finished, error, stopped, timeout, killed, rejected, no_response), how long it ran, its log "
        "(long logs are shortened in the middle) and, on error, the traceback and line number. "
        "If another script is running, it waits in Button Wizard's queue (waiting counts toward timeout); "
        "after timeout seconds the script is stopped. "
        "Use it to test and debug: read the log and error, fix the script with edit_script, run again. "
        + _CONFIRM_NOTE
    ),
    properties={
        "name": {"type": "string", "description": "Script name."},
        "timeout": {**_TIMEOUT, "default": 60, "description": "Seconds before the script is stopped (1-600)."},
    },
    required=("name",),
    level=2,
    read_only=False,
    destructive=True,
    idempotent=False,
    open_world=True,
    effect="Runs code on the user's computer.",
)
def _run_script(ctx: ToolContext, args: dict[str, Any]) -> PendingResult:
    return ctx.run_script(_script(ctx, args["name"]), args["timeout"])


@_register(
    "run_code",
    title="Run a piece of code",
    description=(
        "Run a short piece of Python without saving it as a script, and wait for the result (same result "
        "format as run_script). `from bw import *` is added automatically. Good for quick experiments such as "
        "`log(find_text('確定'))` or `log(find_window(title='記事本'))` before writing them into a script. "
        "The code runs in a temporary folder, so relative paths do not point into any script. "
        "The user is always asked to confirm the code first (unless they allowed this AI connection for the "
        "next 30 minutes). " + _CONFIRM_NOTE.split(". ", 1)[0] + "."
    ),
    properties={
        "code": {"type": "string", "description": "Python code using the bw functions."},
        "timeout": {**_TIMEOUT, "maximum": 300, "default": 30,
                    "description": "Seconds before the code is stopped (1-300)."},
    },
    required=("code",),
    level=2,
    read_only=False,
    destructive=True,
    idempotent=False,
    open_world=True,
    effect="Runs code on the user's computer.",
)
def _run_code(ctx: ToolContext, args: dict[str, Any]) -> PendingResult:
    """run_code 工具：執行一小段程式碼（暫存成腳本後執行），等它跑完再回傳日誌。實際執行交給 ctx.run_code。"""
    code = _normalize_newlines(args["code"])
    if not code.strip():
        raise ToolError("code 不能是空白")
    if len(code.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ToolError(f"程式碼太長，最多 {MAX_WRITE_BYTES // 1024} KB；長的程式請用 write_script 存成腳本")
    return ctx.run_code(code, args["timeout"])


@_register(
    "stop_script",
    title="Stop the running script",
    description=(
        "Stop the script that is running in Button Wizard now (same as the user pressing F10), whoever "
        "started it. Returns which script was asked to stop; use get_status to see when it has ended."
    ),
    level=2,
    read_only=False,
    destructive=False,
    idempotent=True,
    effect="Stops the running script.",
)
def _stop_script(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    data = ctx.stop_script()
    return ToolResult(data, text=data.get("message"))


@_register(
    "get_status",
    title="Button Wizard status",
    description=(
        "What Button Wizard is doing now: the running script (and who started it), scripts waiting in the "
        "queue, whether a confirmation dialog is waiting for the user, whether schedules are paused, and "
        "which scripts were changed by AI and still need the user's review."
    ),
    level=2,
)
def _get_status(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    return ToolResult(ctx.status())


_SCHEDULE_HELP = (
    "Each schedule is an object: kind 'daily' (time 'HH:MM', optional weekdays [0-6], 0 = Monday), "
    "'interval' (every N minutes, from time to until, optional weekdays), 'once' (date 'YYYY-MM-DD' and time), "
    "or 'startup' (when Button Wizard starts, optional delay seconds). Optional mode: 'app' (default, runs "
    "while Button Wizard is open) or 'windows' (Windows Task Scheduler, runs even when Button Wizard is "
    "closed); optional enabled (default true)."
)


@_register(
    "list_schedules",
    title="List schedules",
    description=(
        "List the schedules of one script (or of every script that has any): each schedule's settings, "
        "a readable description and the next time it will run. " + _SCHEDULE_HELP
    ),
    properties={"name": {"type": "string", "description": "Script name; omit to list all scripts."}},
    level=2,
)
def _list_schedules(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    """list_schedules 工具：一個（或全部有排程的）腳本的排程設定、白話說明與下次執行時間。"""
    if args.get("name") is not None:
        infos = [_script(ctx, args["name"])]
    else:
        infos = [i for i in ctx.library.list() if i.schedules or i.schedule_errors]
    now = dt.datetime.now()
    scripts = []
    for info in infos:
        items = []
        for index, schedule in enumerate(info.schedules):
            upcoming = schedule.next_run(now) if schedule.enabled else None
            items.append({
                "index": index, "schedule": schedule.to_dict(), "description": schedule.describe(),
                "next_run": upcoming.isoformat(timespec="minutes") if upcoming else None,
            })
        entry: dict[str, Any] = {"name": info.name, "schedules": items}
        if info.schedule_errors:
            entry["errors"] = info.schedule_errors
        scripts.append(entry)
    return ToolResult({"paused": ctx.schedules_paused(), "scripts": scripts})


@_register(
    "set_schedules",
    title="Set a script's schedules",
    description=(
        "Replace all schedules of a script (give an empty list to remove them). The user always has to "
        "confirm in a dialog first, because schedules run scripts when nobody is watching; the call waits "
        "for the answer (up to 5 minutes). " + _SCHEDULE_HELP
    ),
    properties={
        "name": {"type": "string", "description": "Script name."},
        "schedules": {"type": "array", "items": {"type": "object"}, "description": "The complete new list."},
    },
    required=("name", "schedules"),
    level=2,
    read_only=False,
    destructive=True,
    idempotent=True,
    open_world=True,
    effect="Changes when scripts run, after the user confirms.",
)
def _set_schedules(ctx: ToolContext, args: dict[str, Any]) -> PendingResult:
    """set_schedules 工具：取代腳本的所有排程。先檢查每一個排程的格式，再交給 ctx.set_schedules 跳出確認對話框。"""
    info = _script(ctx, args["name"])
    schedules = []
    for number, item in enumerate(args["schedules"], 1):
        try:
            schedules.append(Schedule.from_dict(item))
        except ScheduleError as e:
            raise ToolError(f"第 {number} 個排程有誤：{e}") from None
    return ctx.set_schedules(info, schedules)


# 等級 3 的工具在另一個檔案（註冊到同一個 TOOLS）；放在最後 import，那時 _register 等都已經定義好了
from . import screen_tools  # noqa: E402, F401
