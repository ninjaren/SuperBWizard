# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包設定。請用 packaging/build.py 執行，不要直接呼叫 PyInstaller。

產生的是「資料夾版」（one-folder）：
    ButtonWizard.exe      圖形介面（不開主控台視窗）；也能用 run 子命令給工作排程器執行
    ButtonWizardCLI.exe   命令列版（有主控台），list / inspect / run 的輸出看得到
    _internal/            Python、Qt、OpenCV 等執行環境
兩個 exe 共用同一份 _internal，所以只多佔幾 MB。

為什麼不做成單一 exe：PySide6（Qt）是 LGPL 授權，Qt 的 DLL 必須保持獨立檔案、
讓使用者可以替換，資料夾版剛好符合；而且單一 exe 每次啟動都要解壓縮，啟動很慢。
"""

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - SPECPATH 由 PyInstaller 提供

# ---------------------------------------------------------------------------
# 使用者腳本可能 import 的標準函式庫
# ---------------------------------------------------------------------------
# PyInstaller 只會打包「主程式用得到」的模組，但使用者的腳本是執行時才載入的，
# 可能 import csv、random、datetime、urllib.request…… 所以要把標準函式庫全部列進來。
# 排除：圖形介面 tkinter（沒有附 Tcl/Tk）、測試套件、IDLE、安裝工具、只有 Unix 才有的模組。
_STDLIB_EXCLUDE = {
    "tkinter", "turtle", "turtledemo", "idlelib", "test", "lib2to3", "ensurepip", "venv",
    "pydoc_data", "antigravity", "this", "__phello__", "_pyrepl",
}


def _stdlib_modules() -> list[str]:
    names = []
    for name in sorted(sys.stdlib_module_names):
        if name in _STDLIB_EXCLUDE or name.startswith("_"):
            continue
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            continue
        if spec is None:
            continue  # 這個平台沒有（例如 Windows 上的 curses、termios）
        if spec.submodule_search_locations:
            # 套件：連子模組一起（例如 urllib.request、xml.etree.ElementTree、email.mime.text）
            names += collect_submodules(
                name,
                filter=lambda m: not any(part in ("test", "tests", "idle_test") for part in m.split(".")),
                on_error="ignore",
            )
        else:
            names.append(name)
    return names


hidden = _stdlib_modules() + collect_submodules("bw") + collect_submodules("bwapp")
# 時區資料庫：Windows 沒有內建，腳本用 zoneinfo 時需要（資料檔也要一起打包）
hidden += collect_submodules("tzdata")
datas = collect_data_files("tzdata")

# 文字辨識：RapidOCR 的模型（.onnx）與設定檔（.yaml）都是資料檔，要一起打包。
# 只用 ONNX Runtime 引擎；其他引擎（PyTorch、Paddle、OpenVINO、TensorRT、MNN）不打包，
# 否則建置的電腦上有裝這些套件時會被整包拉進來（PyTorch 就超過 1 GB）。
_OCR_UNUSED_ENGINES = ("pytorch", "paddle", "openvino", "tensorrt", "mnn")
hidden += collect_submodules(
    "rapidocr",
    filter=lambda m: not any(f".inference_engine.{e}" in m for e in _OCR_UNUSED_ENGINES),
    on_error="ignore",
)
datas += collect_data_files("rapidocr", excludes=["**/inference_engine/pytorch/**", "**/__pycache__/**"])
_OCR_EXCLUDES = {"torch", "torchvision", "paddle", "openvino", "tensorrt", "MNN"} | {
    f"rapidocr.inference_engine.{e}" for e in _OCR_UNUSED_ENGINES
}

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    hiddenimports=hidden,
    datas=datas,
    excludes=sorted((_STDLIB_EXCLUDE - {"__phello__", "_pyrepl"}) | _OCR_EXCLUDES),
    noarchive=False,
)

# ---------------------------------------------------------------------------
# 去掉用不到的大型檔案（約可省下 100 MB）
# ---------------------------------------------------------------------------
# 這些是被「用不到的 Qt 外掛」連帶拉進來的：PDF 圖片格式外掛 → Qt6Pdf、
# 虛擬鍵盤外掛 → Qt6Quick/Qt6Qml、網路/TLS 外掛（不連網路，用不到）。
# Qt6Network 本身要保留：「同一份只開一個」與工作排程器交給開著的 Button Wizard 執行，
# 用的是 QtNetwork 的 QLocalServer（本機具名管道，不連網路）。
# opengl32sw.dll 是沒有顯示卡驅動時的軟體 OpenGL，只有 Qt Quick/OpenGL 畫面需要。
# opencv_videoio_ffmpeg 是 OpenCV 讀寫影片用的，找圖不需要。
_DROP_FILES = {
    "opengl32sw.dll",
    "qt6quick.dll", "qt6qml.dll", "qt6qmlmodels.dll", "qt6qmlmeta.dll", "qt6qmlworkerscript.dll",
    "qt6pdf.dll", "qt6virtualkeyboard.dll",
    "qpdf.dll", "qtvirtualkeyboardplugin.dll", "qnetworklistmanager.dll",
    "qcertonlybackend.dll", "qopensslbackend.dll", "qschannelbackend.dll",
}
# Qt 內建元件的翻譯只保留繁中、簡中與英文
_KEEP_TRANSLATIONS = ("_zh_tw.qm", "_zh_cn.qm", "_en.qm")


def _keep(dest: str) -> bool:
    path = dest.replace("\\", "/").lower()
    name = path.rsplit("/", 1)[-1]
    if name in _DROP_FILES or name.startswith("opencv_videoio_ffmpeg"):
        return False
    # Pillow 是 RapidOCR 的相依套件，但辨識時直接傳圖片陣列，不會讀 AVIF 檔；AVIF 解碼器約 7.5 MB
    if "/pil/" in f"/{path}" and name.startswith("_avif"):
        return False
    if "pyside6/translations/" in path and not path.endswith(_KEEP_TRANSLATIONS):
        return False
    return True


a.binaries = [entry for entry in a.binaries if _keep(entry[0])]
a.datas = [entry for entry in a.datas if _keep(entry[0])]

pyz = PYZ(a.pure)

exe_gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ButtonWizard",
    console=False,      # 圖形介面：不開黑色主控台視窗
    upx=False,          # 不壓縮：UPX 壓過的 exe 常被防毒軟體誤判
)
exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ButtonWizardCLI",
    console=True,       # 命令列版：在 PowerShell 中看得到輸出
    upx=False,
)

coll = COLLECT(
    exe_gui,
    exe_cli,
    a.binaries,
    a.datas,
    upx=False,
    name="ButtonWizard",
)
