"""
AI 接口的工具（bwapp/ai/tools.py）、程式碼檢查（checker.py）與指南（guide.py）的單元測試。
用假的 ToolContext，不需要 Qt 與管道。
"""

import subprocess

import pytest

from bwapp.ai import checker, guide, paths, tools
from bwapp.ai.state import AiState
from bwapp.library import ScriptLibrary, load_meta


class FakeContext:
    """代替主視窗的假環境：真的腳本庫與 AI 紀錄，但編輯器狀態、寫入通知與日誌只記在清單裡給測試檢查。"""
    def __init__(self, root):
        """root：腳本資料夾（在 tmp_path 裡）。"""
        self.library = ScriptLibrary(root)
        self.state = AiState(root)    # 真的「AI 改過」紀錄（ai_state.json 在 tmp_path 裡）
        self.editor = {}             # 腳本名稱 → "dirty"／"open"
        self.written = []
        self.logs = []

    def before_write(self, name, folder):
        self.state.before_write(name, folder)

    def permissions(self):
        return {"write_scripts": True, "run_scripts": False, "screen": False, "input": False}

    def editor_state(self, name):
        return self.editor.get(name)

    def script_written(self, name, file, created, meta_changed):
        """AI 寫入檔案後的通知：記下來，.py 檔另外記為「AI 改過」。"""
        self.written.append((name, file, created, meta_changed))
        if file.endswith(".py"):
            self.state.after_write(name, self.library.get(name).folder, "測試 AI")

    def log(self, text):
        self.logs.append(text)


@pytest.fixture
def ctx(tmp_path):
    """空的腳本庫加上假環境。"""
    root = tmp_path / "scripts"
    root.mkdir()
    return FakeContext(root)


def call(ctx, name, args=None, level=1):
    return tools.call_tool(ctx, name, args, level)


def ok(result):
    assert not result["isError"], result["content"][0]["text"]
    return result["structuredContent"]


def error_text(result):
    """確認結果是錯誤（而且沒有 structuredContent），回傳錯誤訊息。"""
    assert result["isError"]
    assert "structuredContent" not in result
    return result["content"][0]["text"]


# ---------------------------------------------------------------------------
# 工具清單與參數
# ---------------------------------------------------------------------------
def test_list_tools_levels():
    names = [t["name"] for t in tools.list_tools(1)]
    assert names == ["get_environment", "get_guide", "list_scripts", "read_script", "write_script",
                     "edit_script", "check_script"]
    assert tools.list_tools(0) == []
    write = next(t for t in tools.list_tools(1) if t["name"] == "write_script")
    assert write["inputSchema"]["required"] == ["name", "code"]
    assert write["inputSchema"]["additionalProperties"] is False
    assert write["annotations"]["readOnlyHint"] is False
    assert write["annotations"]["openWorldHint"] is False
    read = next(t for t in tools.list_tools(1) if t["name"] == "read_script")
    assert read["annotations"]["readOnlyHint"] is True


def test_unknown_or_hidden_tool(ctx):
    """不存在的工具、或權限等級不夠的工具，都當成「沒有這個工具」。"""
    with pytest.raises(tools.ToolNotFoundError):
        call(ctx, "delete_everything")
    with pytest.raises(tools.ToolNotFoundError):
        call(ctx, "list_scripts", level=0)         # 沒有開放的等級 = 沒有這個工具


def test_argument_validation(ctx):
    """參數缺少、拼錯、型態不對時，回傳看得懂的錯誤。"""
    assert "缺少參數 name" in error_text(call(ctx, "read_script", {}))
    assert "沒有這些參數：nmae" in error_text(call(ctx, "read_script", {"nmae": "x"}))
    assert "要是 string" in error_text(call(ctx, "read_script", {"name": 3}))
    assert "要是 boolean" in error_text(call(ctx, "edit_script",
                                             {"name": "a", "old_text": "x", "new_text": "y", "replace_all": 1}))


# ---------------------------------------------------------------------------
# 寫入、讀取、修改
# ---------------------------------------------------------------------------
def test_write_creates_script_and_checks(ctx):
    data = ok(call(ctx, "write_script", {"name": "示範", "code": "from bw import *\r\nclik(1, 2)\r\n",
                                         "title": "我的示範", "description": "測試用"}))
    assert data["created"] is True and data["backup"] is None and data["lines"] == 2
    assert data["check"]["ok"] is False
    assert "是不是要寫「click」" in data["check"]["problems"][0]["message"]
    info = ctx.library.get("示範")
    assert info.main_file.read_bytes() == b"from bw import *\nclik(1, 2)\n"     # 統一成 \n 換行
    meta = load_meta(info.folder)
    assert meta["title"] == "我的示範" and meta["description"] == "測試用"
    assert ctx.written == [("示範", "main.py", True, True)]
    assert ctx.logs == ["AI：建立腳本「示範」的 main.py（2 行）"]


def test_overwrite_is_backed_up(ctx, monkeypatch):
    """覆寫前先備份到腳本資料夾外面，只保留最新的 HISTORY_KEEP 份。"""
    monkeypatch.setattr(tools, "HISTORY_KEEP", 2)
    ok(call(ctx, "write_script", {"name": "a", "code": "v1\n"}))
    backups = [ok(call(ctx, "write_script", {"name": "a", "code": f"v{i}\n"}))["backup"] for i in range(2, 5)]
    assert all(b and b.startswith("a/") and b.endswith("/main.py") for b in backups)
    history = paths.history_dir(ctx.library.root) / "a"
    versions = sorted(p.name for p in history.iterdir())
    assert len(versions) == 2                                   # 只保留最新的 2 份
    assert (history / versions[-1] / "main.py").read_text() == "v3\n"
    # 備份在腳本資料夾外面（AI 改不到）
    assert not history.resolve().is_relative_to(ctx.library.root.resolve())


def test_write_other_files(ctx):
    """可以寫入其他檔案（要先有 main.py），非 .py 檔不做檢查。"""
    assert "請先用 file=main.py 建立腳本" in error_text(
        call(ctx, "write_script", {"name": "new", "file": "data.txt", "code": "x"}))
    ok(call(ctx, "write_script", {"name": "new", "code": "from bw import *\n"}))
    data = ok(call(ctx, "write_script", {"name": "new", "file": "data/names.txt", "code": "小明\n小華\n"}))
    assert data["check"] is None                                  # 不是 .py 檔，不檢查
    assert (ctx.library.root / "new" / "data" / "names.txt").read_text(encoding="utf-8") == "小明\n小華\n"
    files = ok(call(ctx, "read_script", {"name": "new"}))["files"]
    assert {"main.py", "meta.json", "data/names.txt"} <= {f["path"] for f in files}


@pytest.mark.parametrize("file, message", [
    ("../outside.py", "不是正確的相對路徑"),
    ("a/../../x.py", "不是正確的相對路徑"),
    ("C:/Windows/x.py", "要是腳本資料夾裡的相對路徑"),
    ("\\\\server\\share\\x.py", "要是腳本資料夾裡的相對路徑"),
    ("/etc/x.py", "要是腳本資料夾裡的相對路徑"),
    ("meta.json", "不能直接寫入 meta.json"),
    ("META.JSON", "不能直接寫入 meta.json"),
    ("tool.exe", "只能寫入這些類型的檔案"),
    ("images/a.png", "只能寫入這些類型的檔案"),
    ("__pycache__/x.py", "__pycache__"),
    ("con.py", "保留名稱"),
    ("a:b.py", "相對路徑"),                 # Windows 會把 a: 當成磁碟代號
])
def test_write_rejects_bad_paths(ctx, file, message):
    ok(call(ctx, "write_script", {"name": "s", "code": "pass\n"}))
    assert message in error_text(call(ctx, "write_script", {"name": "s", "file": file, "code": "x"}))


@pytest.mark.parametrize("name", ["..", ".", "a/b", "..\\x", "", " a"])
def test_bad_script_names(ctx, name):
    assert "腳本名稱不正確" in error_text(call(ctx, "read_script", {"name": name}))
    assert "腳本名稱不正確" in error_text(call(ctx, "write_script", {"name": name, "code": "x"}))


def test_link_out_of_script_folder_is_rejected(ctx, tmp_path):
    """透過目錄連接（junction）指到腳本資料夾外面的路徑：讀寫都拒絕。"""
    ok(call(ctx, "write_script", {"name": "s", "code": "pass\n"}))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("秘密", encoding="utf-8")
    link = ctx.library.root / "s" / "link"
    # 目錄連接（junction）不需要系統管理員權限
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
    if done.returncode != 0:
        pytest.skip("無法建立目錄連接")
    assert "在腳本資料夾外面" in error_text(call(ctx, "read_script", {"name": "s", "file": "link/secret.txt"}))
    assert "在腳本資料夾外面" in error_text(
        call(ctx, "write_script", {"name": "s", "file": "link/new.txt", "code": "x"}))
    assert not (outside / "new.txt").exists()


def test_read_script(ctx):
    """read_script 回傳原始內容與行數；編輯器有未存修改時加上提示；找不到腳本時說明。"""
    ctx.library.create("r", code="from bw import *\nlog('嗨')\n")
    result = call(ctx, "read_script", {"name": "r"})
    data = ok(result)
    assert data["content"] == "from bw import *\nlog('嗨')\n" and data["lines"] == 2
    assert result["content"][0]["text"].endswith("from bw import *\nlog('嗨')\n")   # 文字版是原始內容，沒有行號
    assert "editor_has_unsaved_changes" not in data
    ctx.editor["r"] = "dirty"
    assert ok(call(ctx, "read_script", {"name": "r"}))["editor_has_unsaved_changes"] is True
    assert "找不到腳本「沒有」" in error_text(call(ctx, "read_script", {"name": "沒有"}))
    assert "裡沒有 x.py" in error_text(call(ctx, "read_script", {"name": "r", "file": "x.py"}))


def test_read_old_encoding(ctx):
    """舊的 Big5（系統編碼）腳本也能讀，換行統一成 \\n。"""
    info = ctx.library.create("big5")
    info.main_file.write_bytes("log('中文')\r\n".encode("mbcs"))
    assert ok(call(ctx, "read_script", {"name": "big5"}))["content"] == "log('中文')\n"


def test_refuse_when_editor_has_unsaved_changes(ctx):
    """編輯器裡有沒存的修改時不能改 main.py（避免蓋掉使用者的修改）；其他檔案、沒有修改時可以。"""
    ctx.library.create("e", code="a = 1\n")
    ctx.editor["e"] = "dirty"
    assert "還沒有存檔" in error_text(call(ctx, "write_script", {"name": "e", "code": "b = 2\n"}))
    assert "還沒有存檔" in error_text(call(ctx, "edit_script", {"name": "e", "old_text": "a", "new_text": "b"}))
    assert ctx.library.get("e").main_file.read_text() == "a = 1\n"
    # 其他檔案不在編輯器裡，可以寫
    ok(call(ctx, "write_script", {"name": "e", "file": "notes.txt", "code": "x"}))
    # 編輯器開著但沒有修改：可以寫（GUI 會重新載入）
    ctx.editor["e"] = "open"
    ok(call(ctx, "write_script", {"name": "e", "code": "b = 2\n"}))


def test_edit_script(ctx):
    """edit_script：找不到、出現多次、空白的 old_text 都回報錯誤；換行不同也找得到；replace_all 全部取代。"""
    ctx.library.create("ed", code="x = 1\ny = 1\nx = 1\n")
    assert "找不到 old_text" in error_text(call(ctx, "edit_script", {"name": "ed", "old_text": "z", "new_text": ""}))
    assert "出現了 2 次" in error_text(call(ctx, "edit_script", {"name": "ed", "old_text": "x = 1", "new_text": "x"}))
    assert "不能是空白" in error_text(call(ctx, "edit_script", {"name": "ed", "old_text": "", "new_text": "x"}))
    data = ok(call(ctx, "edit_script", {"name": "ed", "old_text": "y = 1\r\n", "new_text": "y = 2\n"}))
    assert data["replacements"] == 1 and data["backup"] and data["check"]["ok"]
    data = ok(call(ctx, "edit_script", {"name": "ed", "old_text": "x = 1", "new_text": "x = 3",
                                        "replace_all": True}))
    assert data["replacements"] == 2
    assert ctx.library.get("ed").main_file.read_text() == "x = 3\ny = 2\nx = 3\n"
    assert "要建立新檔案請用 write_script" in error_text(
        call(ctx, "edit_script", {"name": "ed", "file": "new.py", "old_text": "a", "new_text": "b"}))


def test_list_scripts(ctx):
    """list_scripts 依名稱排序，並附上排程數量與修改時間。"""
    ctx.library.create("b")
    ctx.library.create("a")
    data = ok(call(ctx, "list_scripts"))
    assert [s["name"] for s in data["scripts"]] == ["a", "b"]
    assert data["scripts"][0]["schedules"] == 0 and data["scripts"][0]["modified"]


def test_environment(ctx):
    """get_environment 回報螢幕、可用的套件、權限與腳本資料夾。"""
    data = ok(call(ctx, "get_environment"))
    assert data["monitors"] and any(m["primary"] for m in data["monitors"])
    assert all(m["width"] > 0 for m in data["monitors"])
    assert set(data["packages"]) == {"numpy", "cv2", "mss"}
    assert data["permissions"]["run_scripts"] is False
    assert data["scripts_dir"] == str(ctx.library.root)


# ---------------------------------------------------------------------------
# 檢查程式碼
# ---------------------------------------------------------------------------
def _messages(source, folder=None):
    return [(p["line"], p["severity"], p["message"]) for p in checker.check_source(source, folder)["problems"]]


def test_checker_finds_problems():
    """檢查器找得到語法錯誤、少了 from bw import *、拼錯的指令、不存在的模組，以及常見的壞習慣。"""
    assert checker.check_source("from bw import *\nclick(1, 2)\nsleep(1)\n") == {"ok": True, "problems": []}
    assert _messages("def f(:\n")[0][1:] == ("error", "語法錯誤：invalid syntax")
    assert "return" in _messages("return 1\n")[0][2] or "語法錯誤" in _messages("return 1\n")[0][2]
    assert _messages("click(1, 2)\n") == [(1, "error", "「click」是 bw 的指令，但腳本沒有 from bw import *")]
    assert "是不是要寫「wait_text」" in _messages("from bw import *\nwiat_text('x')\n")[0][2]
    assert "找不到模組「pyautogui」" in _messages("import pyautogui\n")[0][2]
    warnings = _messages("import time\nfrom bw import *\ntry:\n    time.sleep(1)\nexcept:\n    input()\n")
    assert [w[1] for w in warnings] == ["warning", "warning", "warning"]
    assert {w[0] for w in warnings} == {4, 5, 6}


def test_checker_knows_defined_names():
    """各種定義名稱的寫法（import、函式參數、global、例外、with、match……）都不會被誤判成未定義。"""
    source = (
        "from bw import *\n"
        "import os.path\n"
        "from math import sqrt as root\n"
        "def f(a, *args, b=1, **kw):\n    global G\n    G = a\n    return [x for x in args] + [root(b), os.path]\n"
        "class C:\n    pass\n"
        "try:\n    pass\nexcept ValueError as err:\n    print(err)\n"
        "with open(__file__) as fh:\n    data = fh.read()\n"
        "match data:\n    case [first, *rest]:\n        print(first, rest)\n    case {'k': v, **others}:\n"
        "        print(v, others)\n"
        "lam = lambda q: q\n"
        "print(f, C, G, lam, script_dir(), Window, config)\n"
    )
    assert checker.check_source(source) == {"ok": True, "problems": []}


def test_checker_other_star_import_and_local_modules(tmp_path):
    """其他模組的 import * 不檢查名稱；腳本資料夾與 libs 裡的模組算存在。"""
    assert checker.check_source("from os.path import *\nprint(join('a', 'b'), whatever)\n")["ok"]
    (tmp_path / "helper.py").write_text("x = 1\n")
    (tmp_path / "libs" / "extra").mkdir(parents=True)
    assert checker.check_source("import helper\nimport extra\n", tmp_path)["ok"]
    assert not checker.check_source("import helper\n")["ok"]


def test_check_script_tool(ctx):
    """check_script 可以檢查腳本或一段程式碼（只能給其中一個），只能檢查 .py 檔。"""
    ctx.library.create("c", code="from bw import *\nclik()\n")
    data = ok(call(ctx, "check_script", {"name": "c"}))
    assert data["source"] == "c/main.py" and not data["ok"]
    assert ok(call(ctx, "check_script", {"code": "x = 1\n"}))["ok"]
    assert "只能給一個" in error_text(call(ctx, "check_script", {"name": "c", "code": "x"}))
    assert "只能給一個" in error_text(call(ctx, "check_script", {}))
    assert "只能檢查 .py 檔" in error_text(call(ctx, "check_script", {"name": "c", "file": "notes.txt"}))


# ---------------------------------------------------------------------------
# 指南與指令參考
# ---------------------------------------------------------------------------
def test_guide_without_topic(ctx):
    result = call(ctx, "get_guide")
    text = result["content"][0]["text"]
    assert text.startswith("# Writing Button Wizard scripts")
    assert "never `time.sleep()`" in text
    assert "- 10. 文字辨識: TextResult, ocr, read_text" in text
    assert "Window.find" in text and "目錄" not in text


@pytest.mark.parametrize("topic, heading_part", [
    ("click_text", "`click_text("),
    ("CLICK_TEXT()", "`click_text("),
    ("Window.find", "`Window.find("),
    ("find_all_images", "`find_all_images("),
    ("10", "10. 文字辨識"),
    ("視窗", "11. 視窗"),
    ("背景滑鼠", "11.6 背景滑鼠"),
])
def test_guide_topics(ctx, topic, heading_part):
    """get_guide 每個主題都找得到對應的章節，而且長度不超過上限。"""
    data = ok(call(ctx, "get_guide", {"topic": topic}))
    assert any(heading_part in h for h in data["sections"]), data["sections"]
    assert len(data["text"]) <= guide.MAX_SECTION_CHARS + 100


def test_guide_unknown_topic(ctx):
    assert "是不是要找：click_text" in error_text(call(ctx, "get_guide", {"topic": "clik_text"}))
    assert "不指定 topic" in error_text(call(ctx, "get_guide", {"topic": "zzzz"}))


def test_reference_names_are_real_bw_functions():
    """目錄列出的指令名稱都真的存在（避免 REFERENCE.md 改了標題格式後，目錄出現奇怪的名稱）。"""
    import bw

    for section in guide.sections():
        if not section.names:
            continue
        # 第一個名稱是標題原本的寫法（例如 Window.find）；後面是方便查詢的簡寫（find）
        target = bw
        for part in section.names[0].split("."):
            assert hasattr(target, part), section.names[0]
            target = getattr(target, part)


# ---------------------------------------------------------------------------
# Claude Code 實測回報後的改進
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("typo", "expected"), [
    ("lgo", "log"), ("clik", "click"), ("slep", "sleep"), ("prnt", "print"),
    ("find_imag", "find_image"), ("click_txt", "click_text"), ("Windw", "Window"),
])
def test_checker_suggests_short_typos(typo, expected):
    message = checker.check_source(f"from bw import *\n{typo}\n")["problems"][0]["message"]
    assert f"是不是要寫「{expected}」" in message


@pytest.mark.parametrize("name", ["x", "ab", "foo", "my_counter_value"])
def test_checker_does_not_guess_wildly(name):
    message = checker.check_source(f"from bw import *\n{name}\n")["problems"][0]["message"]
    assert "是不是" not in message


def test_suggest_name_and_edit_distance():
    """編輯距離（相鄰對調算 1 步、超過上限提早結束）與拼錯時建議的名稱。"""
    assert checker._edit_distance("lgo", "log", 1) == 1          # 相鄰對調算 1 步
    assert checker._edit_distance("abc", "xyz", 1) == 2          # 超過上限就回傳 limit + 1
    assert checker.suggest_name("clik", {"click", "clock"}) == "click"   # 同距離時選相似度高的


def test_descriptions_say_whether_files_change():
    """每個工具的說明最後都寫明會不會改檔案、有什麼實際影響。"""
    for tool in tools.TOOLS.values():
        text = tool.definition()["description"]
        if tool.effect is not None:
            assert text.endswith(tool.effect)           # 執行腳本、設定排程、看畫面：寫明實際的影響
            assert tool.effect.startswith("Read-only") == tool.read_only
        elif tool.read_only:
            assert text.endswith("Read-only: changes nothing.")
        else:
            assert "Changes files on disk" in text
    descriptions = {t["name"]: t["description"] for t in tools.list_tools(1)}
    assert "tool error (isError)" in descriptions["write_script"]
    assert "tool error (isError)" in descriptions["edit_script"]
    assert "severity" in descriptions["check_script"]
    props = tools.TOOLS["write_script"].properties
    assert "Omit to keep" in props["title"]["description"]
    assert "Omit to keep" in props["description"]["description"]


def test_write_script_title_rules(ctx):
    """write_script 的標題與說明：省略時保留，空字串時重設。"""
    ok(call(ctx, "write_script", {"name": "t", "code": "x = 1\n", "title": "標題", "description": "說明"}))
    ok(call(ctx, "write_script", {"name": "t", "code": "x = 2\n"}))              # 省略：保留
    info = ctx.library.get("t")
    assert (info.title, info.description) == ("標題", "說明")
    ok(call(ctx, "write_script", {"name": "t", "code": "x = 3\n", "title": "", "description": ""}))
    info = ctx.library.get("t")
    assert (info.title, info.description) == ("t", "")                        # 空字串：重設、清除


def test_edit_script_reports_changes(ctx):
    """edit_script 回報改了哪幾行，並附上含前後文的預覽。"""
    ctx.library.create("p", code="".join(f"line{n} = {n}\n" for n in range(1, 11)))
    result = call(ctx, "edit_script", {"name": "p", "old_text": "line5 = 5\n", "new_text": "a = 1\nb = 2\n"})
    data = ok(result)
    assert data["changes"] == [{"start_line": 5, "end_line": 6}]
    assert data["preview"].splitlines() == [
        "   3 | line3 = 3", "   4 | line4 = 4", "   5 | a = 1", "   6 | b = 2", "   7 | line6 = 6", "   8 | line7 = 7"]
    text = result["content"][0]["text"]
    assert "   5 | a = 1\n   6 | b = 2" in text and '"changes"' in text   # 文字版的預覽是原樣、不是 JSON 字串

    # 刪除：行號是刪除的位置；replace_all：每一處都有行號，超過 3 處的只列行號
    data = ok(call(ctx, "edit_script", {"name": "p", "old_text": "line2 = 2\n", "new_text": ""}))
    assert data["changes"] == [{"start_line": 2, "end_line": 2}]
    ctx.library.create("q", code="x\n" * 6)
    data = ok(call(ctx, "edit_script", {"name": "q", "old_text": "x", "new_text": "y", "replace_all": True}))
    assert [c["start_line"] for c in data["changes"]] == [1, 2, 3, 4, 5, 6]
    assert "另外 3 處，在第 4, 5, 6 行" in data["preview"]
    assert ctx.library.get("q").main_file.read_text() == "y\n" * 6


def test_guide_mentions_log_time_and_failures():
    text = guide.guide_text()
    assert "[HH:MM:SS]" in text and "sleep(0.5)" in text and "check.problems" in text
