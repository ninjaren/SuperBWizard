"""
範例腳本的基本檢查（不實際執行，因為範例會操作滑鼠鍵盤、開啟程式）：

- 每個範例都有 main.py 與格式正確的 meta.json（有標題與說明）；
- main.py 語法正確，而且使用到的 bw 名稱都存在；
- 依照專案規則，程式碼中的名稱（變數、函式、類別、參數）一律是英文；
- 範例會被打包進發佈版。
"""

import ast
import builtins
import json
from pathlib import Path

import pytest

import bw

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
EXAMPLES = sorted(p.name for p in SCRIPTS.iterdir() if (p / "main.py").is_file())


def test_examples_exist():
    assert len(EXAMPLES) >= 10


@pytest.mark.parametrize("name", EXAMPLES)
def test_meta(name):
    meta = json.loads((SCRIPTS / name / "meta.json").read_text(encoding="utf-8"))
    assert meta["title"].strip() and meta["description"].strip()


@pytest.mark.parametrize("name", EXAMPLES)
def test_code_is_valid_and_uses_known_names(name):
    """範例腳本語法正確，而且用到的名稱都有定義（內建、bw 的指令，或腳本自己定義的），拼錯會被抓出來。"""
    tree = ast.parse((SCRIPTS / name / "main.py").read_text(encoding="utf-8"))
    defined = set(dir(builtins)) | set(bw.__all__)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            defined.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            defined |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
    unknown = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - defined
    assert not unknown, f"未定義的名稱：{unknown}"


@pytest.mark.parametrize("name", EXAMPLES)
def test_identifiers_are_english(name):
    """專案規則：不用中文命名（註解與字串可以是中文）。"""
    assert name.isascii(), "腳本資料夾名稱請用英文"
    tree = ast.parse((SCRIPTS / name / "main.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    assert all(n.isascii() for n in names), [n for n in names if not n.isascii()]


def test_examples_are_packaged():
    """新增的範例要記得加進打包清單，否則發佈版裡不會有。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("build", SCRIPTS.parent / "packaging" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    assert sorted(build.SAMPLE_SCRIPTS) == EXAMPLES


def test_docs_are_packaged():
    """docs/ 裡給使用者看的文件都要打包（給開發者看的設計與評估文件不打包）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("build", SCRIPTS.parent / "packaging" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    developer_docs = {"ARCHITECTURE.md", "AI_INTERFACE_PLAN.md", "LINUX_PORT_ASSESSMENT.md"}
    docs = sorted(p.name for p in (SCRIPTS.parent / "docs").glob("*.md") if p.name not in developer_docs)
    # AI 接口的 get_guide 會讀打包版的 docs\REFERENCE.md
    assert "REFERENCE.md" in build.DOCS
    assert sorted(build.DOCS) == docs
