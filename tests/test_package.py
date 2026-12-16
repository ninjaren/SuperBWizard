"""
腳本包（bwapp/package.py）的測試：匯出、匯入、同名處理、排程停用、不安全的 zip，以及命令列與介面。
"""

from __future__ import annotations

import json
import shutil
import stat
import zipfile
from pathlib import Path

import pytest

from bwapp import cli
from bwapp import package as pk
from bwapp.library import ScriptLibrary
from bwapp.scheduler.rules import Schedule


@pytest.fixture
def library(tmp_path):
    """來源腳本庫：「名單輸入」（有圖片、資料檔、快取檔與兩個排程）和「第二個」。"""
    lib = ScriptLibrary(tmp_path / "src")
    lib.root.mkdir()
    info = lib.create("名單輸入", "from bw import *\nlog('名單')\n")
    (info.folder / "images" / "確定.png").write_bytes(b"\x89PNG fake")
    (info.folder / "data.csv").write_text("a,b\n", encoding="utf-8")
    (info.folder / "__pycache__").mkdir()
    (info.folder / "__pycache__" / "main.cpython-313.pyc").write_bytes(b"cache")
    lib.save_schedules("名單輸入", [Schedule.from_dict({"kind": "daily", "time": "08:00"}),
                                  Schedule.from_dict({"kind": "startup", "delay": 30, "enabled": False})])
    lib.create("第二個", "log(2)\n")
    return lib


@pytest.fixture
def target(tmp_path):
    """空的目的腳本庫（匯入到這裡）。"""
    lib = ScriptLibrary(tmp_path / "dst")
    lib.root.mkdir()
    return lib


@pytest.fixture
def recycled(monkeypatch):
    """把「移到資源回收筒」換成記錄後刪除（測試不要真的動到回收筒）。"""
    calls: list[Path] = []

    def fake(path):
        calls.append(Path(path))
        shutil.rmtree(path)

    monkeypatch.setattr(pk, "send_to_recycle_bin", fake)
    return calls


def _zip(path: Path, files: dict[str, bytes | str]) -> Path:
    """建立一個內容為 files 的 zip 檔（測試一般的 zip 與壞掉的腳本包）。"""
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


# ---------------------------------------------------------------------------
# 匯出
# ---------------------------------------------------------------------------
def test_export_contents_and_manifest(library, tmp_path):
    result = pk.export_scripts(library, ["名單輸入", "第二個"], tmp_path / "out.bwpack")
    assert result.scripts == ["名單輸入", "第二個"]
    with zipfile.ZipFile(result.path) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read(pk.MANIFEST).decode("utf-8"))
    assert {"名單輸入/main.py", "名單輸入/meta.json", "名單輸入/data.csv", "名單輸入/images/確定.png",
            "第二個/main.py"} <= names
    assert not any("__pycache__" in n for n in names)        # 快取不打包
    assert manifest["format"] == pk.FORMAT and manifest["version"] == pk.FORMAT_VERSION
    assert [s["name"] for s in manifest["scripts"]] == ["名單輸入", "第二個"]
    assert result.files == len(names) - 1
    assert not (tmp_path / "out.bwpack.tmp").exists()


def test_export_without_schedules(library, tmp_path):
    """匯出時不包含排程：meta.json 裡沒有 schedules，原本的腳本不受影響。"""
    path = pk.export_scripts(library, ["名單輸入"], tmp_path / "a.bwpack", include_schedules=False).path
    with zipfile.ZipFile(path) as zf:
        meta = json.loads(zf.read("名單輸入/meta.json").decode("utf-8"))
    assert "schedules" not in meta and meta["title"] == "名單輸入"
    # 原本的腳本不受影響
    assert len(library.get("名單輸入").schedules) == 2


def test_export_errors(library, tmp_path):
    """沒有選腳本、或腳本不存在時不能匯出，也不會留下半個檔案。"""
    with pytest.raises(pk.PackageError):
        pk.export_scripts(library, [], tmp_path / "a.bwpack")
    with pytest.raises(pk.PackageError, match="找不到"):
        pk.export_scripts(library, ["沒有這個"], tmp_path / "a.bwpack")
    assert not (tmp_path / "a.bwpack").exists()


# ---------------------------------------------------------------------------
# 讀取與匯入
# ---------------------------------------------------------------------------
def test_round_trip_disables_schedules(library, target, tmp_path):
    path = pk.export_scripts(library, ["名單輸入"], tmp_path / "a.bwpack").path
    pkg = pk.read_package(path)
    assert pkg.app_version and pkg.created
    script = pkg.scripts[0]
    assert script.name == "名單輸入" and script.schedules == 2
    assert "log('名單')" in script.main_code
    assert ("images/確定.png", len(b"\x89PNG fake")) in script.files

    result = pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "名單輸入")])
    assert result.imported == ["名單輸入"] and result.replaced == []
    assert result.disabled_schedules == 1          # 原本就停用的不算
    info = target.get("名單輸入")
    assert info.main_file.read_text(encoding="utf-8") == "from bw import *\nlog('名單')\n"
    assert (info.folder / "images" / "確定.png").read_bytes() == b"\x89PNG fake"
    assert all(not s.enabled for s in info.schedules)
    assert len(info.schedules) == 2
    assert not list(target.root.glob(".bwpack-*"))   # 暫存資料夾清掉了


def test_import_conflict_rename_and_replace(library, target, tmp_path, recycled):
    """同名時：不指定就拒絕；可以改名成「名稱 (2)」匯入，或取代（舊的移到資源回收筒）。"""
    target.create("名單輸入", "old\n")
    path = pk.export_scripts(library, ["名單輸入"], tmp_path / "a.bwpack").path
    pkg = pk.read_package(path)
    with pytest.raises(pk.PackageError, match="已經有"):
        pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "名單輸入")])

    name = pk.free_name(target, "名單輸入")
    assert name == "名單輸入 (2)"
    pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", name)])
    assert target.get(name).title == "名單輸入 (2)"            # title 跟著新名稱
    assert target.get("名單輸入").main_file.read_text(encoding="utf-8") == "old\n"
    assert pk.free_name(target, "名單輸入") == "名單輸入 (3)"
    assert pk.free_name(target, "名單輸入", {"名單輸入 (3)"}) == "名單輸入 (4)"

    result = pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "名單輸入", replace=True)])
    assert result.replaced == ["名單輸入"]
    assert recycled == [target.root / "名單輸入"]
    assert "log('名單')" in target.get("名單輸入").main_file.read_text(encoding="utf-8")


def test_import_item_validation(library, target, tmp_path):
    """匯入清單有錯（腳本不存在、名稱不合法、兩個匯入成同名）時全部不匯入。"""
    pkg = pk.read_package(pk.export_scripts(library, ["名單輸入", "第二個"], tmp_path / "a.bwpack").path)
    with pytest.raises(pk.PackageError, match="沒有"):
        pk.import_scripts(target, pkg, [pk.ImportItem("不存在", "x")])
    with pytest.raises(pk.PackageError, match="不能當作"):
        pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "a/b")])
    with pytest.raises(pk.PackageError, match="同一個名稱"):
        pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "X"), pk.ImportItem("第二個", "x")])
    assert target.list() == []


def test_import_failure_leaves_nothing(library, target, tmp_path, monkeypatch):
    """解壓縮到一半失敗：不留下半個腳本，也不留下暫存資料夾。"""
    pkg = pk.read_package(pk.export_scripts(library, ["名單輸入", "第二個"], tmp_path / "a.bwpack").path)
    calls = {"n": 0}
    real = shutil.copyfileobj

    def flaky(src, dst, *args):
        """第 4 次複製時模擬磁碟已滿，其他時候照常複製。"""
        calls["n"] += 1
        if calls["n"] == 4:
            raise OSError("磁碟已滿")
        return real(src, dst, *args)

    monkeypatch.setattr(pk.shutil, "copyfileobj", flaky)
    with pytest.raises(OSError):
        pk.import_scripts(target, pkg, [pk.ImportItem("名單輸入", "名單輸入"), pk.ImportItem("第二個", "第二個")])
    assert list(target.root.iterdir()) == []


def test_plain_zip_layouts(tmp_path, target):
    """一般的 zip（不是匯出的腳本包）也能匯入：各種資料夾結構都認得，沒有 meta.json 時補一個。"""
    # 最上層就是 main.py：名稱用 zip 的檔名
    pkg = pk.read_package(_zip(tmp_path / "自動回覆.zip", {"main.py": "log(1)\n", "images/a.png": b"x"}))
    assert [(s.name, s.prefix) for s in pkg.scripts] == [("自動回覆", "")]
    assert pkg.manifest is None
    pk.import_scripts(target, pkg, [pk.ImportItem("自動回覆", "自動回覆")])
    info = target.get("自動回覆")
    assert (info.folder / "images" / "a.png").read_bytes() == b"x"
    assert info.title == "自動回覆"                  # 沒有 meta.json 時會補一個

    # 最上層是好幾個腳本資料夾；不屬於任何腳本的檔案略過
    pkg = pk.read_package(_zip(tmp_path / "many.zip", {"A/main.py": "1", "B/main.py": "2", "說明.txt": "hi",
                                                       "C/notes.txt": "no main"}))
    assert [s.name for s in pkg.scripts] == ["A", "B"]


def test_system_encoded_names_from_windows_explorer(tmp_path):
    """
    檔案總管做的 zip 檔名是系統編碼（繁體中文 Windows 是 Big5、簡體是 GBK），沒有標示 UTF-8：
    要用系統編碼讀才不會變亂碼。
    """
    try:
        raw = "測試".encode("mbcs", errors="strict")
    except UnicodeError:
        pytest.skip("系統編碼沒有中文")
    if len(raw) != 4 or raw.decode("mbcs") != "測試":
        pytest.skip("系統編碼沒有中文")
    path = _zip(tmp_path / "x.zip", {"abcd/main.py": "log(1)\n"})
    path.write_bytes(path.read_bytes().replace(b"abcd", raw))   # 同樣長度，直接換掉檔名的 bytes
    assert [s.name for s in pk.read_package(path).scripts] == ["測試"]


@pytest.mark.parametrize("name", ["../evil/main.py", "x/../../main.py", "/abs/main.py", "C:/x/main.py",
                                  "x/CON/main.py", "x/a:b.py"])
def test_unsafe_paths_rejected(tmp_path, name):
    """危險的路徑（絕對路徑、..、磁碟代號等，見 parametrize）一律拒絕。"""
    path = _zip(tmp_path / "bad.zip", {"x/main.py": "1", name: "evil"})
    with pytest.raises(pk.PackageError):
        pk.read_package(path)


def test_symlink_encrypted_duplicate_rejected(tmp_path):
    """符號連結、加密的檔案、重複的檔名一律拒絕。"""
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("x/main.py", "1")
        info = zipfile.ZipInfo("x/link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "C:/Windows")
    with pytest.raises(pk.PackageError, match="連結"):
        pk.read_package(path)

    path = tmp_path / "dup.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("x/main.py", "1")
        zf.writestr("X/MAIN.py", "2")
    with pytest.raises(pk.PackageError, match="重複"):
        pk.read_package(path)

    # 加密：zipfile 寫入時會清掉旗標，所以直接改檔頭（本機檔頭第 6 byte、中央目錄第 8 byte 是旗標）
    path = _zip(tmp_path / "enc.zip", {"x/main.py": "1"})
    data = bytearray(path.read_bytes())
    data[6] |= 0x1
    central = data.find(b"PK\x01\x02")
    data[central + 8] |= 0x1
    path.write_bytes(bytes(data))
    with pytest.raises(pk.PackageError, match="加密"):
        pk.read_package(path)


def test_size_and_count_limits(tmp_path, monkeypatch):
    """單一檔案太大、總大小太大、檔案太多時拒絕（避免壓縮炸彈）。"""
    path = _zip(tmp_path / "big.zip", {"x/main.py": "1", "x/data.bin": b"0" * 5000})
    monkeypatch.setattr(pk, "MAX_FILE_BYTES", 1000)
    with pytest.raises(pk.PackageError, match="太大"):
        pk.read_package(path)
    monkeypatch.setattr(pk, "MAX_FILE_BYTES", 10_000)
    monkeypatch.setattr(pk, "MAX_TOTAL_BYTES", 3000)
    with pytest.raises(pk.PackageError, match="超過"):
        pk.read_package(path)
    monkeypatch.setattr(pk, "MAX_TOTAL_BYTES", 10_000)
    monkeypatch.setattr(pk, "MAX_FILES", 1)
    with pytest.raises(pk.PackageError, match="太多"):
        pk.read_package(path)


def test_not_a_package(tmp_path):
    """找不到檔案、不是 zip、裡面沒有腳本、或是更新版本的格式時，給出看得懂的錯誤。"""
    with pytest.raises(pk.PackageError, match="找不到"):
        pk.read_package(tmp_path / "none.bwpack")
    (tmp_path / "text.bwpack").write_text("hello", encoding="utf-8")
    with pytest.raises(pk.PackageError, match="不是腳本包"):
        pk.read_package(tmp_path / "text.bwpack")
    with pytest.raises(pk.PackageError, match="沒有腳本"):
        pk.read_package(_zip(tmp_path / "empty.zip", {"readme.txt": "hi"}))
    newer = _zip(tmp_path / "new.bwpack", {pk.MANIFEST: json.dumps({"format": "bwpack", "version": 99}),
                                          "x/main.py": "1"})
    with pytest.raises(pk.PackageError, match="新版"):
        pk.read_package(newer)


def test_cleanup_staging(target):
    """上一次匯入中斷留下的暫存資料夾會被清掉。"""
    (target.root / ".bwpack-1234abcd" / "x").mkdir(parents=True)
    pk.cleanup_staging(target)
    assert list(target.root.iterdir()) == []


# ---------------------------------------------------------------------------
# 命令列
# ---------------------------------------------------------------------------
def test_cli_export_import(library, target, tmp_path, capsys, recycled):
    out = tmp_path / "share"
    assert cli.main(["--scripts-dir", str(library.root), "export", "名單輸入", "第二個", "-o", str(out)]) == 0
    assert (tmp_path / "share.bwpack").is_file()
    assert "已匯出 2 個腳本" in capsys.readouterr().out

    target.create("第二個", "old\n")
    assert cli.main(["--scripts-dir", str(target.root), "import", str(tmp_path / "share.bwpack")]) == 0
    text = capsys.readouterr().out
    assert "已匯入「名單輸入」" in text and "改名為「第二個 (2)」" in text and "排程已先停用" in text
    assert target.get("第二個").main_file.read_text(encoding="utf-8") == "old\n"

    assert cli.main(["--scripts-dir", str(target.root), "import", str(tmp_path / "share.bwpack"),
                     "--only", "第二個", "--replace"]) == 0
    assert target.get("第二個").main_file.read_text(encoding="utf-8") == "log(2)\n"
    assert recycled == [target.root / "第二個"]

    assert cli.main(["--scripts-dir", str(target.root), "import", str(tmp_path / "none.bwpack")]) == cli.EXIT_USAGE
    assert cli.main(["--scripts-dir", str(library.root), "export", "沒有這個"]) == cli.EXIT_USAGE


# ---------------------------------------------------------------------------
# 介面
# ---------------------------------------------------------------------------
def test_import_dialog_conflicts(ai_app, library, target, tmp_path):
    from bwapp.gui.package_ui import REPLACE, ImportDialog

    target.create("名單輸入", "old\n")
    pkg = pk.read_package(pk.export_scripts(library, ["名單輸入", "第二個"], tmp_path / "a.bwpack").path)
    dialog = ImportDialog(target, pkg, busy=set())
    assert [t.text() for t in dialog._targets] == ["名單輸入 (2)", "第二個"]
    assert dialog.import_button.isEnabled()
    assert [(i.source, i.target, i.replace) for i in dialog.items()] == [
        ("名單輸入", "名單輸入 (2)", False), ("第二個", "第二個", False)]
    assert "排程" in dialog.table.item(0, dialog.COL_INFO).text()
    assert "log('名單')" in dialog.code.toPlainText()

    # 選「取代」：名稱改回原本的名稱
    dialog._actions[0].setCurrentIndex(dialog._actions[0].findData(REPLACE))
    assert dialog._targets[0].text() == "名單輸入"
    assert dialog.items()[0].replace
    assert "取代 1 個" in dialog.import_button.text()

    # 改回改名，但手動打一個已經存在的名稱 → 不能匯入
    dialog._actions[0].setCurrentIndex(0)
    dialog._targets[0].setText("名單輸入")
    assert not dialog.import_button.isEnabled() and "已經有" in dialog.problem_label.text()
    dialog._targets[0].setText("a/b")
    assert not dialog.import_button.isEnabled()
    dialog._targets[0].setText("第二個")
    assert "同一個名稱" in dialog.problem_label.text()
    dialog._targets[0].setText("新名字")
    assert dialog.import_button.isEnabled()

    # 全部不勾 → 不能匯入
    for check in dialog._checks:
        check.setChecked(False)
    assert not dialog.import_button.isEnabled()

    # 正在執行（或沒存）的腳本不能取代
    busy = ImportDialog(target, pkg, busy={"名單輸入"})
    busy._actions[0].setCurrentIndex(busy._actions[0].findData(REPLACE))
    assert not busy.import_button.isEnabled() and "不能取代" in busy.problem_label.text()


def test_export_dialog(ai_app, library):
    """匯出對話框：預設勾選目前的腳本、全選、預設檔名與按鈕文字。"""
    from bwapp.gui.package_ui import ExportDialog

    dialog = ExportDialog(library, "第二個")
    assert dialog.selected == ["第二個"]
    assert dialog.default_file_name() == "第二個.bwpack"
    dialog.all_box.setChecked(True)
    assert dialog.selected == ["名單輸入", "第二個"]
    assert dialog.default_file_name() == "腳本包.bwpack"
    assert "2 個" in dialog.export_button.text()
    dialog.all_box.setChecked(False)
    assert not dialog.export_button.isEnabled()


def test_main_window_export_and_replace_current(gui, tmp_path, recycled, monkeypatch):
    """從主視窗匯出、再匯入取代目前開著的腳本：編輯器重新載入新內容。"""
    from PySide6.QtWidgets import QMessageBox

    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: messages.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: messages.append(a[2]))
    assert {"匯入腳本包…", "匯出腳本包…"} <= {a.text() for a in gui.findChildren(type(gui.act_export))}

    out = tmp_path / "x"                      # 沒有副檔名時自動補 .bwpack
    assert gui.export_package_to(["舊腳本"], out)
    assert (tmp_path / "x.bwpack").is_file()

    # 改一下原本的腳本，再用腳本包取代目前開著的腳本：編輯器要換成腳本包裡的內容
    gui.refresh_scripts(select="舊腳本")
    assert gui.current.name == "舊腳本"
    gui.library.get("舊腳本").main_file.write_text("log('改過')\n", encoding="utf-8")
    gui.refresh_scripts(select="舊腳本")
    pkg = pk.read_package(tmp_path / "x.bwpack")
    assert gui.import_items(pkg, [pk.ImportItem("舊腳本", "舊腳本", replace=True)])
    assert recycled == [gui.library.root / "舊腳本"]
    assert gui.current.name == "舊腳本"
    assert "log('舊')" in gui.editor.toPlainText()
    assert "已匯入 1 個腳本" in messages[-1]

    # 改名匯入
    assert gui.import_items(pkg, [pk.ImportItem("舊腳本", "舊腳本 (2)")])
    assert gui.library.get("舊腳本 (2)") is not None
    assert gui.current.name == "舊腳本 (2)"

    # 匯入失敗會顯示原因
    assert not gui.import_items(pkg, [pk.ImportItem("舊腳本", "舊腳本")])
    assert "已經有" in messages[-1]
