"""Button Wizard 程式入口。"""

import importlib.util
import multiprocessing
import sys
from pathlib import Path

# 執行所需的第三方套件：(import 名稱, pip 套件名稱)
_REQUIRED = [("numpy", "numpy"), ("cv2", "opencv-python-headless"), ("mss", "mss")]


def _check_dependencies() -> bool:
    """
    檢查必要套件是否已安裝。缺少時印出清楚的說明並回傳 False。

    最常見的原因是用了系統的 Python（例如 `py main.py`），
    而套件只裝在專案的虛擬環境 .venv 裡。
    """
    missing = [pip_name for module, pip_name in _REQUIRED if importlib.util.find_spec(module) is None]
    if not missing:
        return True

    root = Path(__file__).resolve().parent
    venv_python = root / ".venv" / "Scripts" / "python.exe"
    print(f"缺少必要的套件：{', '.join(missing)}", file=sys.stderr)
    print(f"目前使用的 Python：{sys.executable}", file=sys.stderr)
    if venv_python.is_file() and Path(sys.executable).resolve() != venv_python.resolve():
        print("\n專案的虛擬環境已經裝好套件，請改用虛擬環境的 Python 執行：", file=sys.stderr)
        print(f"    .\\.venv\\Scripts\\python.exe main.py {' '.join(sys.argv[1:])}".rstrip(), file=sys.stderr)
    else:
        print("\n請先安裝套件：", file=sys.stderr)
        print(f"    \"{sys.executable}\" -m pip install -r requirements.txt", file=sys.stderr)
    return False


if __name__ == "__main__":
    # 打包成 exe 後，multiprocessing 的子行程也是用同一個 exe 啟動，
    # freeze_support() 讓子行程能正確辨識自己的身分，而不是又開一個主程式。
    multiprocessing.freeze_support()

    # 打包後的 exe 已內含所有套件，不需要檢查
    if not getattr(sys, "frozen", False) and not _check_dependencies():
        sys.exit(2)

    from bwapp.cli import main

    sys.exit(main())
