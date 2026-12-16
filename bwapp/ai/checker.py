"""
不執行腳本、只檢查程式碼：語法錯誤、拼錯的名稱（例如 clik）、找不到的模組，以及常見的寫法問題。

給 AI 寫完腳本後馬上知道哪裡有問題（AI 接口的 check_script，以及 write_script／edit_script 寫完後自動檢查）。
這是「盡量找出問題」的檢查，不保證找得完：例如物件的方法名稱拼錯（w.clik）要執行時才知道。
"""

from __future__ import annotations

import ast
import builtins
import difflib
import importlib.util
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import bw

# 模組本身就有的名稱（不是內建函式，但在模組裡可以直接用）
_MODULE_NAMES = {"__file__", "__name__", "__doc__", "__builtins__", "__spec__", "__loader__", "__package__"}
BW_NAMES = frozenset(bw.__all__)
# Python 3.12 加入的型別參數節點；3.11 沒有，用空的 tuple 讓 isinstance 永遠是 False
_TYPE_PARAMS = tuple(getattr(ast, n) for n in ("TypeVar", "ParamSpec", "TypeVarTuple") if hasattr(ast, n))


@dataclass
class Problem:
    """檢查出的一個問題：在第幾行第幾欄、說明文字、嚴重程度。"""
    line: int
    column: int
    message: str
    severity: str        # "error"（一定會失敗）或 "warning"（很可能有問題）


def check_source(source: str, folder: Path | None = None, filename: str = "main.py") -> dict:
    """
    檢查一段程式碼。folder 是腳本資料夾（用來判斷 import 的是不是腳本自己的 .py 檔或 libs\\ 裡的套件）。
    回傳 {"ok": 沒有 error, "problems": [...]}，problems 依行號排序。
    """
    problems: list[Problem] = []
    try:
        tree = ast.parse(source, filename=filename)
        compile(tree, filename, "exec")     # 有些錯誤（例如 return 在函式外面）要編譯時才知道
    except SyntaxError as e:
        problems.append(Problem(e.lineno or 1, e.offset or 0, f"語法錯誤：{e.msg}", "error"))
        return _result(problems)

    problems += _check_names(tree)
    problems += _check_imports(tree, folder)
    problems += _check_patterns(tree)
    return _result(problems)


def _result(problems: list[Problem]) -> dict:
    """把問題依位置排序，包成回傳給 AI 的格式；只要有一個 error 就算沒通過。"""
    problems.sort(key=lambda p: (p.line, p.column))
    return {
        "ok": not any(p.severity == "error" for p in problems),
        "problems": [asdict(p) for p in problems],
    }


# ---------------------------------------------------------------------------
# 名稱：用到了但沒有定義的名稱
# ---------------------------------------------------------------------------
def _defined_names(tree: ast.AST) -> set[str]:
    """
    整個檔案裡「有定義」的所有名稱（不分範圍）。
    故意寬鬆：只要在任何地方被指定過、當過參數、被 import 過就算，寧可漏報也不要誤報。
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name != "*":
                    names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        elif isinstance(node, ast.MatchAs) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchStar) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
        elif isinstance(node, _TYPE_PARAMS):        # def f[T](x: T)（Python 3.12 以後的寫法）
            names.add(node.name)
    return names


def _star_imports(tree: ast.AST) -> list[str]:
    """列出所有 from X import * 的模組名稱（相對匯入 from . import * 是空字串）。"""
    return [node.module or "" for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names)]


def _check_names(tree: ast.AST) -> list[Problem]:
    """
    找出「用到了但沒有定義」的名稱，例如拼錯的 clik，並猜測正確的寫法。

    只有 from bw import * 這種「知道帶進哪些名稱」的萬用匯入可以檢查；
    有其他萬用匯入時無從判斷，乾脆不檢查，免得誤報。
    """
    stars = _star_imports(tree)
    has_bw = "bw" in stars
    if any(module != "bw" for module in stars):
        return []     # 還有其他 from X import *，不知道它帶進了哪些名稱，不檢查
    # 所有「可以直接用」的名稱：檔案裡定義的、Python 內建的（print、len…）、模組本身的（__file__…）
    known = _defined_names(tree) | set(dir(builtins)) | _MODULE_NAMES
    if has_bw:
        known |= BW_NAMES

    problems = []
    reported: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)):
            continue
        name = node.id
        if name in known or name in reported:
            continue
        reported.add(name)          # 同一個名稱只報一次（第一次出現的位置）
        if name in BW_NAMES:
            problems.append(Problem(node.lineno, node.col_offset,
                                    f"「{name}」是 bw 的指令，但腳本沒有 from bw import *", "error"))
            continue
        hint = suggest_name(name, known | BW_NAMES)
        message = f"沒有定義「{name}」" + (f"，是不是要寫「{hint}」？" if hint else "")
        problems.append(Problem(node.lineno, node.col_offset, message, "error"))
    return problems


def suggest_name(name: str, candidates: set[str]) -> str | None:
    """
    拼錯的名稱最可能是哪一個（找不到就回傳 None）。

    只用 difflib 的相似度不夠：短的名稱差一個字，相似度就掉很多（lgo 和 log 只有 0.67），
    門檻放低又會對長名稱亂猜。所以先算「編輯距離」（插入、刪除、替換、相鄰兩個字對調都算一步）：
    3～4 個字的名稱允許差 1 步，更長的允許差 2 步；同樣步數時選 difflib 相似度高的。
    都沒有才用 difflib（門檻 0.75）。1～2 個字的名稱（x、i 之類）太容易誤猜，不建議。
    """
    if len(name) < 3:
        return None
    limit = 1 if len(name) <= 4 else 2
    lowered = name.lower()
    best: tuple[int, float, str] | None = None
    for candidate in candidates:
        # 長度差太多，編輯距離一定超過上限，不用算
        if abs(len(candidate) - len(name)) > limit:
            continue
        distance = _edit_distance(lowered, candidate.lower(), limit)
        if distance > limit:
            continue
        ratio = difflib.SequenceMatcher(None, name, candidate).ratio()
        key = (distance, -ratio, candidate)
        if best is None or key < best:
            best = key
    if best is not None:
        return best[2]
    hint = difflib.get_close_matches(name, sorted(candidates), n=1, cutoff=0.75)
    return hint[0] if hint else None


def _edit_distance(a: str, b: str, limit: int) -> int:
    """
    兩個字串的編輯距離（Damerau-Levenshtein 的「相鄰對調」版本：lgo → log 算 1 步）。
    超過 limit 就提早結束，回傳 limit + 1（只需要知道「夠不夠近」）。
    """
    if a == b:
        return 0
    previous2: list[int] | None = None
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            if previous2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], previous2[j - 2] + 1)      # 相鄰兩個字對調
        if min(current) > limit:
            return limit + 1
        previous2, previous = previous, current
    return previous[-1]


# ---------------------------------------------------------------------------
# import：找不到的模組
# ---------------------------------------------------------------------------
def _local_module(folder: Path | None, name: str) -> bool:
    """腳本資料夾或 libs\\ 裡有這個模組（腳本執行時這兩個位置都在 sys.path 裡）。"""
    if folder is None:
        return False
    for base in (folder, folder / "libs"):
        if (base / f"{name}.py").is_file() or (base / name / "__init__.py").is_file() or (base / name).is_dir():
            return True
    return False


def _check_imports(tree: ast.AST, folder: Path | None) -> list[Problem]:
    """找出 import 不到的模組：不是內建模組、不在腳本資料夾或 libs\\ 裡、目前的環境也找不到。"""
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [(alias.name.split(".")[0], node) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # level == 0 才是絕對匯入；from . import x 這種相對匯入不檢查
            modules = [(node.module.split(".")[0], node)]
        else:
            continue
        for name, where in modules:
            if name in sys.builtin_module_names or _local_module(folder, name):
                continue
            try:
                # find_spec 只查找、不真的匯入，不會執行模組裡的程式
                found = importlib.util.find_spec(name) is not None
            except (ImportError, ValueError):
                found = False
            if not found:
                problems.append(Problem(
                    where.lineno, where.col_offset,
                    f"找不到模組「{name}」。Button Wizard 內建 numpy、cv2（OpenCV）、mss 與 Python 標準函式庫；"
                    "其他純 Python 套件請放在腳本資料夾的 libs\\ 裡", "error"))
    return problems


# ---------------------------------------------------------------------------
# 常見的寫法問題（不一定是錯，但幾乎都不是想要的）
# ---------------------------------------------------------------------------
def _check_patterns(tree: ast.AST) -> list[Problem]:
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Attribute) and func.attr == "sleep"
                    and isinstance(func.value, ast.Name) and func.value.id == "time"):
                problems.append(Problem(node.lineno, node.col_offset,
                                        "time.sleep() 等待中無法用 F10 停止，請改用 sleep()", "warning"))
            elif isinstance(func, ast.Name) and func.id == "input":
                problems.append(Problem(node.lineno, node.col_offset,
                                        "腳本沒有主控台，input() 會出錯", "warning"))
        elif isinstance(node, ast.ExceptHandler):
            catches_all = node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "BaseException")
            if catches_all:
                problems.append(Problem(node.lineno, node.col_offset,
                                        "except: 或 except BaseException: 會攔下 F10 的停止，請改成 except Exception:",
                                        "warning"))
    return problems
