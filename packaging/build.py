"""
建置 Button Wizard 的發佈版本。

用法（在專案資料夾執行）：
    .\\.venv\\Scripts\\python.exe packaging\\build.py

步驟：
    1. 用 PyInstaller 依 button_wizard.spec 打包成 dist/ButtonWizard/ 資料夾
    2. 放入範例腳本、教學文件、第三方授權檔
    3. 壓縮成 dist/ButtonWizard-<版本>-win64.zip，可以直接傳給別人
"""

from __future__ import annotations

import importlib.metadata
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
APP_DIR = DIST / "ButtonWizard"
WORK = ROOT / "build" / "pyinstaller"

# 隨程式附上的範例腳本（不包含執行後才產生的檔案）
# 放進發佈版的範例腳本（scripts/ 底下的資料夾名稱）
SAMPLE_SCRIPTS = [
    "auto_clicker", "hello", "image_search_practice", "keep_awake", "key_sequence", "notepad_demo",
    "notepad_names", "paint_spiral", "point_logger", "screen_watch", "text_reader", "timed_screenshots",
    "window_tiler",
]
# 範例執行時產生的檔案不要打包：output/ 資料夾、找圖練習存的樣板、notepad_demo 的截圖
SAMPLE_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "notepad.png", "output", "target.png")

# 打包進去的第三方套件（發佈時必須附上它們的授權條款）
BUNDLED_PACKAGES = {
    "PySide6": "LGPL-3.0（Qt for Python）",
    "PySide6_Essentials": "LGPL-3.0（Qt 主要模組）",
    "shiboken6": "LGPL-3.0（PySide6 的繫結產生器）",
    "numpy": "BSD-3-Clause",
    "opencv-python-headless": "Apache-2.0（OpenCV）",
    "mss": "MIT",
    "tzdata": "Apache-2.0（IANA 時區資料庫）",
    # 文字辨識（RapidOCR）與它用到的套件
    "rapidocr": "Apache-2.0（RapidOCR；PP-OCR 模型授權見 MODEL_LICENSES.md）",
    "onnxruntime": "MIT（ONNX Runtime；第三方元件見 ThirdPartyNotices.txt）",
    "protobuf": "BSD-3-Clause",
    "flatbuffers": "Apache-2.0",
    "packaging": "Apache-2.0 或 BSD-2-Clause",
    "omegaconf": "BSD-3-Clause（含 ANTLR4 runtime，BSD-3-Clause）",
    "PyYAML": "MIT",
    "shapely": "BSD-3-Clause（內含 GEOS，LGPL-2.1，以動態連結方式使用）",
    "pyclipper": "MIT（Clipper：Boost Software License）",
    "pillow": "MIT-CMU",
    "requests": "Apache-2.0",
    "urllib3": "MIT",
    "idna": "BSD-3-Clause",
    "charset-normalizer": "MIT",
    "certifi": "MPL-2.0",
    "tqdm": "MPL-2.0 與 MIT",
    "colorlog": "MIT",
    "colorama": "BSD-3-Clause",
    "six": "MIT",
}

# Qt 相關套件：共用 packaging/licenses/ 中的 LGPL-3.0 與 GPL-3.0 條文
QT_PACKAGES = {"PySide6", "PySide6_Essentials", "shiboken6"}
LICENSE_TEXTS = ROOT / "packaging" / "licenses"

# 放進發佈版 docs\ 的文件：功能說明、小學生教學、完整教學、指令參考
DOCS = ["FEATURES.md", "KIDS_GUIDE.md", "TUTORIAL.md", "REFERENCE.md"]

END_USER_README = """\
Button Wizard {version}
================================

通用型 Windows 按鍵精靈，腳本使用 Python 撰寫。

開始使用
--------
1. 雙擊 ButtonWizard.exe 開啟程式。
2. 左邊選擇腳本（例如 hello），按 F10 執行，再按一次 F10 停止，F9 暫停／繼續。
3. 說明文件都在 docs 資料夾（可以用記事本、VS Code 或任何 Markdown 檢視器開啟）：
   FEATURES.md     能做什麼：功能總覽與應用情境
   KIDS_GUIDE.md   小學生教學：給孩子和完全沒寫過程式的人
   TUTORIAL.md     完整教學
   REFERENCE.md    指令參考：每個指令的完整參數

資料夾內容
----------
ButtonWizard.exe      圖形介面
ButtonWizardCLI.exe   命令列版，例如：ButtonWizardCLI.exe list、ButtonWizardCLI.exe run hello
scripts\\              你的腳本（一個腳本一個資料夾）
settings.ini          程式設定（第一次關閉程式後產生）
logs\\                工作排程器執行腳本時的紀錄（用到時才產生）
_internal\\            執行環境，請勿修改或刪除
licenses\\             第三方元件的授權條款
LICENSE.txt           Button Wizard 本身的授權條款（個人、非商業用途可以免費執行；修改、散布、商業用途要先取得作者同意）

注意事項
--------
- 整個資料夾可以放在任何地方（桌面、隨身碟），但請放在有寫入權限的位置，
  不要放在 C:\\Program Files 裡，否則無法儲存腳本與設定。
- 要操作「以系統管理員身分執行」的程式時，Button Wizard 也必須以系統管理員身分執行。
- 腳本可以控制滑鼠鍵盤、讀寫檔案。別人給你的腳本，執行前請先看過內容。
- 有排程時，關閉視窗會縮到螢幕右下角的系統匣，排程照常執行；
  要結束程式，請在系統匣的圖示上按右鍵 →「結束 Button Wizard」。
- 部分防毒軟體可能把模擬鍵盤滑鼠的程式誤判為可疑程式，如被攔截請自行加入信任清單。

升級
----
解壓縮新版本後，把舊版的 scripts 資料夾與 settings.ini 複製到新版資料夾即可。
資料夾位置改變時，交給「Windows 工作排程器」的排程請打開再按一次「確定」，
「登入 Windows 時自動啟動」也請重新勾選一次。
"""


def _version() -> str:
    """讀取 bwapp.__version__（版本號只寫在一個地方）。"""
    sys.path.insert(0, str(ROOT))
    from bwapp import __version__

    return __version__


def run_pyinstaller() -> None:
    """用 PyInstaller 依 button_wizard.spec 打包成 dist\\ButtonWizard\\（先刪掉上一次的結果）。"""
    print("== 執行 PyInstaller ==", flush=True)
    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", str(ROOT / "packaging" / "button_wizard.spec"),
         "--noconfirm", "--clean", "--distpath", str(DIST), "--workpath", str(WORK)],
        check=True, cwd=ROOT,
    )


def copy_extras(version: str) -> None:
    """把範例腳本、說明文件、純文字說明、授權條款與第三方套件授權放進打包好的資料夾。"""
    print("== 放入範例腳本、文件與授權 ==", flush=True)
    scripts = APP_DIR / "scripts"
    scripts.mkdir(exist_ok=True)
    for name in SAMPLE_SCRIPTS:
        shutil.copytree(ROOT / "scripts" / name, scripts / name, ignore=SAMPLE_IGNORE)

    docs = APP_DIR / "docs"
    docs.mkdir(exist_ok=True)
    for doc in DOCS:
        shutil.copy2(ROOT / "docs" / doc, docs / doc)
    # 純文字說明：用 UTF-8 含 BOM，舊版記事本開啟才不會變亂碼
    (APP_DIR / "README.txt").write_text(END_USER_README.format(version=version), encoding="utf-8-sig")
    # Button Wizard 本身的授權條款（儲存庫根目錄的 LICENSE）：同樣用 UTF-8 含 BOM，記事本開啟不會變亂碼
    (APP_DIR / "LICENSE.txt").write_text((ROOT / "LICENSE").read_text(encoding="utf-8"), encoding="utf-8-sig")

    copy_licenses(APP_DIR / "licenses")


def copy_licenses(target: Path) -> None:
    """複製每個打包進去的套件的授權檔，並寫一份總覽。"""
    target.mkdir(exist_ok=True)
    lines = [
        "Button Wizard 使用了下列第三方元件，各元件依其授權條款發佈。",
        "各元件的完整授權條款在同資料夾的子資料夾中。",
        "",
        "Qt / PySide6 依 LGPL-3.0 授權使用（條文見 Qt_PySide6\\LGPL-3.0.txt 與 GPL-3.0.txt），",
        "以動態連結方式使用（_internal\\PySide6 中的 DLL），使用者可以自行替換為相容的版本。",
        "原始碼：https://code.qt.io/  https://download.qt.io/",
        "",
    ]
    # Python 本身
    py_license = Path(sys.base_prefix) / "LICENSE.txt"
    if py_license.is_file():
        (target / "Python").mkdir(exist_ok=True)
        shutil.copy2(py_license, target / "Python" / "LICENSE.txt")
    lines.append(f"- Python {sys.version.split()[0]}：PSF License")

    # Qt / PySide6：wheel 裡只附了 Qt 商業授權的參考檔，沒有 LGPL 條文，
    # 所以附上專案內保存的 FSF 官方條文（LGPL-3.0 以 GPL-3.0 為基礎，兩份都要附）。
    qt_folder = target / "Qt_PySide6"
    qt_folder.mkdir(exist_ok=True)
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt"):
        shutil.copy2(LICENSE_TEXTS / name, qt_folder / name)

    for dist_name, license_name in BUNDLED_PACKAGES.items():
        try:
            dist = importlib.metadata.distribution(dist_name)
        except importlib.metadata.PackageNotFoundError:
            continue
        lines.append(f"- {dist_name} {dist.version}：{license_name}")
        if dist_name in QT_PACKAGES:
            continue  # 授權條文已放在 Qt_PySide6/
        copied = 0
        for file in dist.files or []:
            parts = file.parts
            if not parts or not parts[0].endswith(".dist-info"):
                continue
            inner = Path(*parts[1:])
            # dist-info/licenses/ 底下的檔案，以及 dist-info 根目錄中名稱像授權檔的檔案
            is_license_dir = len(parts) > 2 and parts[1].lower() == "licenses"
            looks_like_license = any(k in file.name.upper() for k in ("LICENSE", "LICENCE", "COPYING", "NOTICE"))
            if not (is_license_dir or looks_like_license):
                continue
            src = Path(file.locate())
            if src.is_file():
                # 保留原本的子資料夾結構：numpy 有好幾個同名的 LICENSE.md，攤平會互相覆蓋
                dst = target / dist_name / inner
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1
        if not copied:
            # 有些套件（例如 onnxruntime）把授權檔放在套件資料夾裡，而不是 dist-info：
            # 改找套件資料夾第一層中名稱像授權檔的檔案
            for file in dist.files or []:
                parts = file.parts
                if len(parts) != 2 or parts[0].endswith(".dist-info"):
                    continue
                if not any(k in file.name.upper() for k in ("LICENSE", "LICENCE", "COPYING", "NOTICE")):
                    continue
                src = Path(file.locate())
                if src.is_file():
                    dst = target / dist_name / file.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    copied += 1
        if not copied:
            lines[-1] += "（套件未附授權檔，請見官方網站）"
    (target / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def make_zip(version: str) -> Path:
    """把打包好的資料夾壓縮成 ButtonWizard-<版本>-win64.zip，回傳壓縮檔路徑。"""
    print("== 壓縮 ==", flush=True)
    zip_path = DIST / f"ButtonWizard-{version}-win64.zip"
    zip_path.unlink(missing_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(APP_DIR.rglob("*")):
            if path.is_file():
                # zip 內保留最上層的 ButtonWizard/ 資料夾，解壓縮後不會散落一地
                zf.write(path, Path("ButtonWizard") / path.relative_to(APP_DIR))
    return zip_path


def main() -> int:
    """打包流程：讀版本 → PyInstaller → 放入其他檔案 → 壓縮，最後印出大小。"""
    version = _version()
    run_pyinstaller()
    copy_extras(version)
    zip_path = make_zip(version)
    size_mb = sum(p.stat().st_size for p in APP_DIR.rglob("*") if p.is_file()) / 1024 / 1024
    print(f"\n完成：{APP_DIR}（{size_mb:.0f} MB）")
    print(f"壓縮檔：{zip_path}（{zip_path.stat().st_size / 1024 / 1024:.0f} MB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
