"""
腳本包：把一個或多個腳本（程式碼、圖片、資料檔、說明與排程）打包成一個 .bwpack 檔，方便分享或搬到另一台電腦。

.bwpack 就是 zip 檔（可以用任何解壓縮程式打開看）：
    bwpack.json              說明：格式版本、Button Wizard 版本、建立時間、有哪些腳本
    <腳本名稱>/main.py
    <腳本名稱>/meta.json
    <腳本名稱>/images/...

匯入時也接受一般的 .zip（使用者照教學 22.1 自己把腳本資料夾壓縮的）：
- 最上層是一個或多個腳本資料夾（裡面有 main.py）；
- 或最上層直接就是 main.py（壓縮的是資料夾裡面的檔案）：腳本名稱用 zip 的檔名。

安全（腳本包可能是別人給的）：
- zip 裡的路徑全部檢查：絕對路徑、磁碟代號、..、Windows 不允許的名稱都拒絕，只會解壓縮到新的腳本資料夾裡；
- 檔案數量、單一檔案大小、解壓縮後的總大小都有上限（避免「zip 炸彈」塞爆硬碟）；
- 加密的、符號連結都拒絕；
- **匯入的排程一律先停用**：別人的腳本不能在你還沒看過之前就自動執行。使用者看過程式碼、確定沒問題再自己打開。
- 匯入時先解壓縮到暫存資料夾，全部成功才換到正式的位置；失敗時不會留下一半的腳本。

這個模組不 import Qt，介面（gui/package_ui.py）和命令列（cli.py 的 export、import）共用。
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from . import __version__
from .fsutil import send_to_recycle_bin, validate_name
from .library import MAIN_FILE, META_FILE, ScriptInfo, ScriptLibrary, load_meta, save_meta

PACKAGE_SUFFIX = ".bwpack"
MANIFEST = "bwpack.json"
FORMAT = "bwpack"
FORMAT_VERSION = 1

MAX_FILES = 5000                         # 一個腳本包最多幾個檔案
MAX_FILE_BYTES = 100 * 1024 * 1024       # 單一檔案最大 100 MB
MAX_TOTAL_BYTES = 500 * 1024 * 1024      # 解壓縮後全部最多 500 MB
MAX_PREVIEW_BYTES = 256 * 1024           # 預覽 main.py 最多讀多少
SKIP_DIRS = frozenset({"__pycache__"})   # 匯出時略過（執行時自動產生的快取）
SKIP_SUFFIXES = frozenset({".pyc"})
_TEMP_PREFIX = ".bwpack-"                # 匯入時的暫存資料夾（在腳本資料夾裡，換位置才是同一個磁碟、瞬間完成）


class PackageError(Exception):
    """腳本包有問題（訊息給使用者看）。"""


# ===========================================================================
# 匯出
# ===========================================================================
@dataclass
class ExportResult:
    path: Path
    scripts: list[str]
    files: int
    bytes: int                   # 原始大小（解壓縮後）


def script_files(folder: Path) -> list[Path]:
    """腳本資料夾裡要打包的檔案（略過 __pycache__ 等快取）。"""
    files = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(part in SKIP_DIRS for part in rel.parts) or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        if path.is_file() and not path.is_symlink():
            files.append(path)
    return files


def export_scripts(library: ScriptLibrary, names: list[str], dest: str | Path,
                   include_schedules: bool = True) -> ExportResult:
    """
    把 names 這些腳本打包成 dest（.bwpack）。先寫到暫存檔，完成才換成正式的檔名，寫到一半失敗不會留下壞掉的檔案。
    include_schedules=False 時，打包的 meta.json 拿掉排程（只分享程式，不分享自己的排程時間）。
    """
    if not names:
        raise PackageError("請至少選一個腳本")
    dest = Path(dest)
    infos: list[ScriptInfo] = []
    for name in names:
        info = library.get(name)
        if info is None:
            raise PackageError(f"找不到腳本「{name}」")
        infos.append(info)
    manifest = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "app": "Button Wizard",
        "app_version": __version__,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "scripts": [{"name": i.name, "title": i.title, "description": i.description} for i in infos],
    }
    tmp = dest.with_name(dest.name + ".tmp")
    count = total = 0
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
            for info in infos:
                for path in script_files(info.folder):
                    arcname = f"{info.name}/{path.relative_to(info.folder).as_posix()}"
                    if path.name == META_FILE and path.parent == info.folder and not include_schedules:
                        meta = load_meta(info.folder)
                        meta.pop("schedules", None)
                        data = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                        zf.writestr(arcname, data)
                        total += len(data)
                    else:
                        zf.write(path, arcname)
                        total += path.stat().st_size
                    count += 1
        tmp.replace(dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return ExportResult(dest, [i.name for i in infos], count, total)


# ===========================================================================
# 讀取（匯入前的預覽與檢查）
# ===========================================================================
@dataclass
class PackageScript:
    """腳本包裡的一個腳本。"""

    name: str                              # 腳本包裡的名稱（匯入時的預設名稱）
    prefix: str                            # zip 裡這個腳本的路徑開頭，例如 "名單輸入/"；整個 zip 就是一個腳本時是 ""
    files: list[tuple[str, int]] = field(default_factory=list)   # (相對路徑, 大小)
    meta: dict[str, Any] = field(default_factory=dict)
    main_code: str = ""                    # main.py 的內容（預覽用）

    @property
    def title(self) -> str:
        return str(self.meta.get("title") or self.name)

    @property
    def description(self) -> str:
        return str(self.meta.get("description") or "")

    @property
    def schedules(self) -> int:
        items = self.meta.get("schedules")
        return len(items) if isinstance(items, list) else 0

    @property
    def size(self) -> int:
        return sum(size for _, size in self.files)


@dataclass
class Package:
    """讀取好的腳本包：檔案位置、裡面的腳本，以及 bwpack.json 的內容（建立的版本與時間）。"""
    path: Path
    scripts: list[PackageScript]
    manifest: dict[str, Any] | None        # 沒有 bwpack.json（一般的 zip）時是 None

    @property
    def app_version(self) -> str | None:
        """建立這個腳本包的 Button Wizard 版本（不知道時為 None）。"""
        return str(self.manifest.get("app_version")) if self.manifest and self.manifest.get("app_version") else None

    @property
    def created(self) -> str | None:
        """腳本包建立的時間（ISO 格式；不知道時為 None）。"""
        return str(self.manifest.get("created")) if self.manifest and self.manifest.get("created") else None


def _safe_parts(name: str) -> tuple[str, ...]:
    """檢查 zip 裡的一個路徑，回傳路徑的每一段；不安全時丟出 PackageError。"""
    text = name.replace("\\", "/")
    if PureWindowsPath(text).drive or text.startswith("/"):
        raise PackageError(f"腳本包裡有不安全的路徑：{name}")
    parts = tuple(p for p in PurePosixPath(text).parts if p != "")
    if not parts or any(p in (".", "..") for p in parts):
        raise PackageError(f"腳本包裡有不安全的路徑：{name}")
    for p in parts:
        problem = validate_name(p)
        if problem:
            raise PackageError(f"腳本包裡有不能用的檔名「{name}」：{problem}")
    return parts


def _decoded_name(info: zipfile.ZipInfo) -> str:
    """
    zip 裡的檔名。沒有標示 UTF-8 的檔名（Windows 檔案總管「傳送到 → 壓縮的資料夾」做的 zip）其實是系統編碼
    （繁體中文 Windows 是 Big5），Python 卻當成 cp437 解讀，中文會變亂碼，這裡改用系統編碼重新解讀。
    """
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("mbcs")
    except (UnicodeError, LookupError):
        return info.filename


def _check_entries(zf: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, tuple[str, ...]]]:
    """檢查每個項目（路徑、大小、加密、連結），回傳檔案項目與它的路徑段。"""
    infos = zf.infolist()
    if len(infos) > MAX_FILES + 1:
        raise PackageError(f"腳本包裡的檔案太多（{len(infos)} 個，最多 {MAX_FILES} 個）")
    entries = []
    seen: set[str] = set()
    total = 0
    for info in infos:
        parts = _safe_parts(_decoded_name(info))
        if info.is_dir():
            continue
        if info.flag_bits & 0x1:
            raise PackageError(f"腳本包裡有加密的檔案，無法匯入：{info.filename}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise PackageError(f"腳本包裡有連結（捷徑），基於安全不能匯入：{info.filename}")
        if info.file_size > MAX_FILE_BYTES:
            raise PackageError(f"「{info.filename}」太大（{info.file_size // (1024 * 1024)} MB），"
                               f"單一檔案最多 {MAX_FILE_BYTES // (1024 * 1024)} MB")
        total += info.file_size
        if total > MAX_TOTAL_BYTES:
            raise PackageError(f"腳本包解壓縮後超過 {MAX_TOTAL_BYTES // (1024 * 1024)} MB，無法匯入")
        key = "/".join(parts).lower()            # Windows 的檔名不分大小寫
        if key in seen:
            raise PackageError(f"腳本包裡有重複的檔案：{info.filename}")
        seen.add(key)
        entries.append((info, parts))
    files = len(entries) - (MANIFEST in seen)    # bwpack.json 不算
    if files > MAX_FILES:
        raise PackageError(f"腳本包裡的檔案太多（{files} 個，最多 {MAX_FILES} 個）")
    return entries


def _read_text(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> str:
    """
    讀取壓縮檔裡的文字檔（最多 limit 位元組，避免超大檔案吃光記憶體）。
    先當 UTF-8（可以有 BOM）解碼，不行就用 Windows 的系統編碼（舊的 Big5 檔案）。
    """
    with zf.open(info) as f:
        data = f.read(limit)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("mbcs", errors="replace")


def read_package(path: str | Path) -> Package:
    """讀取並檢查腳本包（不解壓縮）。有問題時丟出 PackageError。"""
    path = Path(path)
    try:
        zf = zipfile.ZipFile(path)
    except FileNotFoundError:
        raise PackageError(f"找不到檔案：{path}") from None
    except (zipfile.BadZipFile, OSError) as e:
        raise PackageError(f"「{path.name}」不是腳本包（也不是 zip 檔）：{e}") from None
    with zf:
        entries = _check_entries(zf)
        manifest = None
        by_path = {"/".join(parts).lower(): info for info, parts in entries}   # 不分大小寫找檔案用
        if MANIFEST in by_path:
            try:
                data = json.loads(_read_text(zf, by_path[MANIFEST], 1024 * 1024))
            except ValueError:
                raise PackageError("腳本包的 bwpack.json 格式錯誤") from None
            if not isinstance(data, dict) or data.get("format") != FORMAT:
                raise PackageError("腳本包的 bwpack.json 格式錯誤")
            if int(data.get("version", 0) or 0) > FORMAT_VERSION:
                raise PackageError("這個腳本包是新版的 Button Wizard 做的，請先更新 Button Wizard")
            manifest = data
        files = [(info, parts) for info, parts in entries if "/".join(parts) != MANIFEST]

        scripts: dict[str, PackageScript] = {}
        if any(parts[0].lower() == MAIN_FILE for _, parts in files if len(parts) == 1):
            # 最上層直接就是 main.py：整個 zip 是一個腳本，名稱用檔名
            name = path.stem
            problem = validate_name(name)
            scripts[name] = PackageScript(name if not problem else "匯入的腳本", "")
            for info, parts in files:
                scripts[next(iter(scripts))].files.append(("/".join(parts), info.file_size))
        else:
            tops = {parts[0] for _, parts in files if len(parts) == 2 and parts[1].lower() == MAIN_FILE}
            for info, parts in files:
                if parts[0] not in tops:
                    continue                      # 不屬於任何腳本的檔案（例如說明文字）略過
                script = scripts.setdefault(parts[0], PackageScript(parts[0], parts[0] + "/"))
                script.files.append(("/".join(parts[1:]), info.file_size))
        if not scripts:
            raise PackageError(f"「{path.name}」裡沒有腳本（找不到 main.py）")
        for script in scripts.values():
            script.main_code = _read_text(zf, by_path[(script.prefix + MAIN_FILE).lower()], MAX_PREVIEW_BYTES)
            meta_info = by_path.get((script.prefix + META_FILE).lower())
            if meta_info is not None:
                try:
                    meta = json.loads(_read_text(zf, meta_info, 1024 * 1024))
                    script.meta = meta if isinstance(meta, dict) else {}
                except ValueError:
                    script.meta = {}
        return Package(path, sorted(scripts.values(), key=lambda s: s.name.lower()), manifest)


# ===========================================================================
# 匯入
# ===========================================================================
@dataclass
class ImportItem:
    """要匯入的一個腳本：source 是腳本包裡的名稱，target 是匯入後的名稱；replace=True 會取代同名的腳本。"""

    source: str
    target: str
    replace: bool = False


@dataclass
class ImportResult:
    """匯入的結果，給介面顯示摘要。"""
    imported: list[str] = field(default_factory=list)     # 匯入後的名稱
    replaced: list[str] = field(default_factory=list)     # 取代掉的（舊的移到資源回收筒）
    disabled_schedules: int = 0                           # 停用了幾個排程


def free_name(library: ScriptLibrary, name: str, taken: set[str] | None = None) -> str:
    """沒有被用掉的名稱：「名稱」、「名稱 (2)」、「名稱 (3)」……（不分大小寫）。"""
    taken = {t.lower() for t in (taken or set())}

    def used(n: str) -> bool:
        return (library.root / n).exists() or n.lower() in taken

    if not used(name):
        return name
    n = 2
    while used(f"{name} ({n})"):
        n += 1
    return f"{name} ({n})"


def _disable_schedules(meta: dict[str, Any]) -> int:
    """把排程全部停用，回傳停用了幾個（原本就停用的不算）。"""
    items = meta.get("schedules")
    if not isinstance(items, list):
        return 0
    count = 0
    for item in items:
        if isinstance(item, dict) and item.get("enabled", True) is not False:
            item["enabled"] = False
            count += 1
    return count


def import_scripts(library: ScriptLibrary, package: Package, items: list[ImportItem]) -> ImportResult:
    """
    把腳本包裡的 items 匯入腳本資料夾。先全部解壓縮到暫存資料夾、檢查完，才換到正式的位置。
    匯入的排程一律停用（見模組說明）。meta.json 的 title 和腳本包裡的名稱相同、但匯入時改了名稱時，title 也跟著改。
    """
    scripts = {s.name: s for s in package.scripts}
    targets: set[str] = set()
    for item in items:
        if item.source not in scripts:
            raise PackageError(f"腳本包裡沒有「{item.source}」")
        problem = validate_name(item.target)
        if problem:
            raise PackageError(f"「{item.target}」不能當作腳本名稱：{problem}")
        if item.target.lower() in targets:
            raise PackageError(f"有兩個腳本要匯入成同一個名稱「{item.target}」")
        targets.add(item.target.lower())
        if (library.root / item.target).exists() and not item.replace:
            raise PackageError(f"已經有「{item.target}」這個腳本了：請換一個名稱，或選擇取代")

    library.root.mkdir(parents=True, exist_ok=True)
    staging = library.root / f"{_TEMP_PREFIX}{uuid.uuid4().hex[:8]}"
    result = ImportResult()
    try:
        staging.mkdir()
        with zipfile.ZipFile(package.path) as zf:
            entries = {"/".join(parts).lower(): info for info, parts in _check_entries(zf)}
            for item in items:
                script = scripts[item.source]
                folder = staging / item.target
                for rel, _size in script.files:
                    info = entries.get((script.prefix + rel).lower())
                    if info is None:
                        raise PackageError(f"腳本包在讀取之後被改過了（找不到 {script.prefix + rel}），請重新選擇檔案")
                    target = folder.joinpath(*rel.split("/"))
                    if not target.resolve().is_relative_to(folder.resolve()):
                        raise PackageError(f"腳本包裡有不安全的路徑：{rel}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                (folder / "images").mkdir(exist_ok=True)
                meta = load_meta(folder)
                result.disabled_schedules += _disable_schedules(meta)
                if item.target != item.source and meta.get("title") in (None, "", item.source):
                    meta["title"] = item.target
                if not meta.get("title"):
                    meta["title"] = item.target
                save_meta(folder, meta)
        # 全部解壓縮成功：把同名的舊腳本移到資源回收筒，再把新的換過去
        for item in items:
            existing = library.root / item.target
            if existing.exists():
                send_to_recycle_bin(existing)
                result.replaced.append(item.target)
            (staging / item.target).rename(existing)
            result.imported.append(item.target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return result


def cleanup_staging(library: ScriptLibrary) -> None:
    """清掉上次匯入到一半（程式當掉）留下的暫存資料夾。"""
    if library.root.is_dir():
        for p in library.root.glob(_TEMP_PREFIX + "*"):
            shutil.rmtree(p, ignore_errors=True)


def describe_size(size: int) -> str:
    """給使用者看的檔案大小。"""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"
