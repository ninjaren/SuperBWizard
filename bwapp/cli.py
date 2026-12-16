"""
命令列介面。

    python main.py                        開啟圖形介面（已經開著時，把原本的視窗叫出來）
    python main.py --tray                 開啟圖形介面但只放在系統匣（登入時自動啟動用）
    python main.py run <腳本名稱或路徑>   執行腳本（F10 停止、F9 暫停/繼續）
    python main.py list                   列出所有腳本
    python main.py schedules              列出所有排程與下一次執行的時間
    python main.py inspect                即時顯示滑鼠座標、顏色、游標下的視窗（寫腳本時查座標用）
    python main.py mcp                    AI 接口（MCP 伺服器，由 Claude、Cursor 等 AI 工具啟動，見 bwapp/ai）

打包後是 ButtonWizard.exe run <腳本名稱>。Windows 工作排程器的工作會加上
--via-app --optional-hotkeys --log-file <紀錄檔>（見 scheduler/windows_tasks.py）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import threading
import time
from pathlib import Path

from . import instance
from .library import ScriptLibrary
from .logfile import LogFile as BaseLogFile
from .runner import HotkeyError, HotkeyManager, RunnerMessage, ScriptRunner
from .scheduler import describe_when

# 結束代碼
EXIT_OK = 0
EXIT_SCRIPT_ERROR = 1
EXIT_USAGE = 2

_STATUS_TEXT = {
    "finished": "腳本執行完畢",
    "stopped": "腳本已停止",
    "error": "腳本發生錯誤",
    "killed": "腳本沒有回應，已強制終止",
    "running": "開始執行",
    "paused": "已暫停",
    "resumed": "繼續執行",
}


class LogFile(BaseLogFile):
    """
    把執行過程附加到紀錄檔（工作排程器執行時沒有主控台，看不到輸出）。
    每一行都有完整的日期時間；寫入失敗（例如磁碟滿了）不影響腳本執行。
    """

    def message(self, msg: RunnerMessage) -> None:
        """把 Runner 的一則訊息寫成紀錄檔的一行：日誌、錯誤、狀態變化（開始、結束…）都寫。"""
        if msg.kind == "log":
            level, text = msg.data
            self.write(text if level in ("info", "print") else f"[{level}] {text}", msg.time)
        elif msg.kind == "error":
            self.write(f"腳本錯誤：\n{msg.data}", msg.time)
        elif msg.kind in ("status", "exit") and msg.data in _STATUS_TEXT:
            self.write(f"=== {_STATUS_TEXT[msg.data]} ===", msg.time)


def _print_message(msg: RunnerMessage) -> None:
    """把 Runner 的訊息印到主控台（圖形介面版的 exe 沒有主控台，print 什麼都不會做）。"""
    stamp = time.strftime("%H:%M:%S", time.localtime(msg.time))
    if msg.kind == "log":
        level, text = msg.data
        prefix = "" if level in ("info", "print") else f"[{level}] "
        stream = sys.stderr if level == "error" else sys.stdout
        print(f"[{stamp}] {prefix}{text}", file=stream, flush=True)
    elif msg.kind == "error":
        print(f"[{stamp}] 腳本錯誤：\n{msg.data}", file=sys.stderr, flush=True)
    elif msg.kind == "status" and msg.data in _STATUS_TEXT:
        print(f"[{stamp}] === {_STATUS_TEXT[msg.data]} ===", flush=True)
    elif msg.kind == "exit":
        print(f"[{stamp}] === {_STATUS_TEXT.get(msg.data, msg.data)} ===", flush=True)


def _unconfirmed_ai_change(library: ScriptLibrary, script: Path) -> str | None:
    """腳本被 AI 改過、還沒確認時回傳說明；不是腳本庫裡的腳本、或不需要確認時回傳 None。"""
    from .ai.state import AiState, confirm_required

    folder = script.parent
    try:
        if folder.parent.resolve() != library.root.resolve():
            return None                   # 直接執行某個 .py 檔（不在腳本資料夾裡）：沒有 AI 紀錄
    except OSError:
        return None
    if not confirm_required(library.root) or not AiState(library.root).needs_confirm(folder.name, folder):
        return None
    return (f"「{folder.name}」被 AI 改過、還沒確認，所以沒有執行。"
            "請開啟 Button Wizard，選這個腳本按「執行」（或右鍵 →「檢視 AI 的修改…」）確認後再執行。")


def cmd_run(args: argparse.Namespace) -> int:
    """
    run 子命令：執行一個腳本，等它結束才返回。

    流程：找出腳本 → （--via-app）Button Wizard 開著就交給它 → 檢查 AI 修改是否已確認
    → 註冊 F10／F9 熱鍵 → 在子行程執行腳本 → 等待結束，依結果回傳結束代碼。
    """
    library = ScriptLibrary(args.scripts_dir)
    log_file = LogFile(args.log_file) if args.log_file else None
    try:
        script = library.resolve(args.script)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        if log_file:
            log_file.write(f"無法執行：{e}")
        return EXIT_USAGE

    if args.via_app and _run_in_app(library, script, log_file):
        return EXIT_OK

    # AI 改過、使用者還沒確認的腳本不執行（Windows 工作排程器的工作在 Button Wizard 沒開著時走這裡）。
    # 開著的 Button Wizard 會自己檢查（見上面的 --via-app），這裡是沒開著的情況。
    problem = _unconfirmed_ai_change(library, script)
    if problem:
        print(problem, file=sys.stderr)
        if log_file:
            log_file.write(f"沒有執行：{problem}")
        return EXIT_USAGE

    def on_message(msg: RunnerMessage) -> None:
        """腳本每送一則訊息：印到主控台，有紀錄檔的話也寫進去。"""
        _print_message(msg)
        if log_file:
            log_file.message(msg)

    runner = ScriptRunner(script, on_message=on_message)
    if log_file:
        log_file.write(f"==== 執行腳本：{script} ====")

    hotkeys = None
    if not args.no_hotkeys:
        hotkeys = HotkeyManager()
        # 停止要另開執行緒處理：stop() 會等待最多數秒，不能卡住熱鍵執行緒
        hotkeys.register(args.stop_hotkey, lambda: threading.Thread(target=runner.stop, daemon=True).start())
        hotkeys.register(args.pause_hotkey, runner.toggle_pause)
        try:
            hotkeys.start()
        except HotkeyError as e:
            if not args.optional_hotkeys:
                print(f"{e}\n可以用 --stop-hotkey / --pause-hotkey 換一組熱鍵，或用 --no-hotkeys 停用。",
                      file=sys.stderr)
                if log_file:
                    log_file.write(f"無法執行：{e}")
                return EXIT_USAGE
            # 工作排程器執行時：熱鍵被佔用就不用熱鍵，照常執行（排程不能因為這樣就不執行）
            hotkeys = None
            if log_file:
                log_file.write(f"{e}，這次執行不能用熱鍵停止")

    print(f"執行腳本：{script}")
    if hotkeys:
        print(f"熱鍵：{args.stop_hotkey} 停止、{args.pause_hotkey} 暫停/繼續（主控台也可按 Ctrl+C 停止）")

    runner.start()
    try:
        # 用短逾時重複等待，讓 Ctrl+C 能即時被處理
        while runner.wait(0.2) in ("starting", "running", "paused"):
            pass
    except KeyboardInterrupt:
        runner.stop()
    finally:
        if hotkeys:
            hotkeys.stop()

    return EXIT_OK if runner.status in ("finished", "stopped") else EXIT_SCRIPT_ERROR


def _run_in_app(library: ScriptLibrary, script: Path, log_file: LogFile | None) -> bool:
    """
    Button Wizard 開著的話，請它執行這個腳本（日誌看得到、F10 可以停止、不會和其他腳本同時執行）。
    交出去了回傳 True；沒有開著、或腳本不在它的腳本資料夾裡時回傳 False（由這裡自己執行）。
    """
    if script.name.lower() != "main.py" or script.parent.parent != library.root:
        return False
    reply = instance.send(library.root, {"cmd": "run", "script": script.parent.name, "source": "工作排程器"})
    if reply is None:
        return False
    text = str(reply.get("message", ""))
    print(text)
    if log_file:
        log_file.write(text)
    # 開著的 Button Wizard 說不能執行（例如找不到腳本）時，也不要自己再執行一次
    return True


def cmd_schedules(args: argparse.Namespace) -> int:
    """列出所有腳本的排程與下一次執行的時間。"""
    library = ScriptLibrary(args.scripts_dir)
    now = dt.datetime.now().replace(second=0, microsecond=0)
    found = False
    for info in library.list():
        for error in info.schedule_errors:
            print(f"  {info.name}：{error}", file=sys.stderr)
        for index, schedule in enumerate(info.schedules):
            found = True
            way = "Windows 工作排程器" if schedule.mode == "windows" else "Button Wizard 開著時"
            nxt = schedule.next_run(now)
            if not schedule.enabled:
                state = "（已停用）"
            elif nxt is not None:
                state = f"下一次：{describe_when(nxt, now)}"
            elif schedule.kind == "startup":
                state = ""
            else:
                state = "（已經不會再執行）"
            print(f"  {info.name}  #{index + 1}  {schedule.describe()}  [{way}]  {state}".rstrip())
    if not found:
        print("沒有任何排程")
    return EXIT_OK


def cmd_list(args: argparse.Namespace) -> int:
    """list 子命令：列出所有腳本與說明。"""
    library = ScriptLibrary(args.scripts_dir)
    scripts = library.list()
    if not scripts:
        print(f"沒有任何腳本（腳本資料夾：{library.root}）")
        return EXIT_OK
    print(f"腳本資料夾：{library.root}")
    for info in scripts:
        desc = f"  - {info.description}" if info.description else ""
        print(f"  {info.name}{desc}")
    return EXIT_OK


def cmd_export(args: argparse.Namespace) -> int:
    """把腳本打包成 .bwpack（見 package.py）。"""
    from . import package

    library = ScriptLibrary(args.scripts_dir)
    # 沒指定輸出檔時：只有一個腳本就用腳本名稱，多個就叫「腳本包」
    out = Path(args.output) if args.output else Path.cwd() / (
        (args.scripts[0] if len(args.scripts) == 1 else "腳本包") + package.PACKAGE_SUFFIX)
    if out.suffix.lower() != package.PACKAGE_SUFFIX:
        out = out.with_name(out.name + package.PACKAGE_SUFFIX)
    try:
        result = package.export_scripts(library, args.scripts, out, include_schedules=not args.no_schedules)
    except (package.PackageError, OSError) as e:
        print(f"無法匯出：{e}", file=sys.stderr)
        return EXIT_USAGE
    print(f"已匯出 {len(result.scripts)} 個腳本（{result.files} 個檔案，{package.describe_size(result.bytes)}）"
          f"到 {result.path}")
    return EXIT_OK


def cmd_import(args: argparse.Namespace) -> int:
    """匯入腳本包。同名的腳本預設改名匯入（名稱 (2)）；--replace 取代（舊的移到資源回收筒）。"""
    from . import package

    library = ScriptLibrary(args.scripts_dir)
    try:
        pkg = package.read_package(args.file)
        wanted = args.only or [s.name for s in pkg.scripts]
        items, taken = [], set()
        for name in wanted:
            if args.replace:
                target = name
            else:
                target = package.free_name(library, name, taken)
            # 記下這次已經用掉的名稱：同一個包裡兩個腳本改名時不會撞在一起
            taken.add(target)
            items.append(package.ImportItem(name, target, replace=args.replace))
        result = package.import_scripts(library, pkg, items)
    except (package.PackageError, OSError) as e:
        print(f"無法匯入：{e}", file=sys.stderr)
        return EXIT_USAGE
    for item in items:
        renamed = f"（同名，改名為「{item.target}」）" if item.target != item.source else ""
        replaced = "（取代了原本的腳本，舊的在資源回收筒）" if item.target in result.replaced else ""
        print(f"已匯入「{item.target}」{renamed}{replaced}")
    if result.disabled_schedules:
        print(f"匯入的 {result.disabled_schedules} 個排程已先停用："
              "看過程式碼、確定沒問題後，在 Button Wizard 的排程裡打開。")
    print("腳本就是程式，執行前請先看過內容（教學 22.2）。")
    return EXIT_OK


def cmd_inspect(_args: argparse.Namespace) -> int:
    """持續顯示游標位置、顏色與底下的視窗資訊，按 Ctrl+C 結束。"""
    from bw import Window, pixel_hex, position

    print("移動滑鼠查看資訊，按 Ctrl+C 結束。")
    last = ""
    try:
        while True:
            pos = position()
            color = pixel_hex(pos)
            root = Window.from_point(pos)
            deep = Window.from_point(pos, root=False)
            if root is not None:
                client = root.screen_to_client(pos)
                info = (f"視窗「{root.title}」 類別={root.class_name} "
                        f"程式={root.process_name} 視窗內座標=({client.x}, {client.y})")
                if deep is not None and deep != root:
                    info += f" 控制項類別={deep.class_name}"
            else:
                info = "（沒有視窗）"
            line = f"螢幕座標=({pos.x}, {pos.y}) 顏色={color} {info}"
            # 內容有變才印，滑鼠沒動時不會一直洗版
            if line != last:
                print(line, flush=True)
                last = line
            time.sleep(0.2)
    except KeyboardInterrupt:
        print()
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """建立命令列參數的解析器：全域參數（--scripts-dir、--tray）與各個子命令。"""
    parser = argparse.ArgumentParser(prog="ButtonWizard", description="Button Wizard 按鍵精靈")
    parser.add_argument("--scripts-dir", help="腳本資料夾位置（預設為程式旁的 scripts/）")
    parser.add_argument("--tray", action="store_true", help="開啟圖形介面但只放在系統匣（登入時自動啟動用）")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="執行腳本")
    p_run.add_argument("script", help="腳本名稱、腳本資料夾或 .py 檔路徑")
    p_run.add_argument("--stop-hotkey", default="F10", help="停止熱鍵（預設 F10）")
    p_run.add_argument("--pause-hotkey", default="F9", help="暫停/繼續熱鍵（預設 F9）")
    p_run.add_argument("--no-hotkeys", action="store_true", help="不註冊全域熱鍵")
    p_run.add_argument("--optional-hotkeys", action="store_true",
                       help="熱鍵被其他程式佔用時不用熱鍵、照常執行（預設是不執行並結束）")
    p_run.add_argument("--via-app", action="store_true",
                       help="Button Wizard 開著時交給它執行（Windows 工作排程器使用）")
    p_run.add_argument("--log-file", help="把執行過程附加到這個紀錄檔")
    p_run.set_defaults(func=cmd_run)

    p_sched = sub.add_parser("schedules", help="列出所有排程與下一次執行的時間")
    p_sched.set_defaults(func=cmd_schedules)

    p_list = sub.add_parser("list", help="列出所有腳本")
    p_list.set_defaults(func=cmd_list)

    p_export = sub.add_parser("export", help="把腳本打包成 .bwpack 腳本包（分享、備份用）")
    p_export.add_argument("scripts", nargs="+", help="腳本名稱（可以給好幾個）")
    p_export.add_argument("-o", "--output", help="輸出的檔案（預設是目前資料夾的 <腳本名稱>.bwpack）")
    p_export.add_argument("--no-schedules", action="store_true", help="不包含排程設定")
    p_export.set_defaults(func=cmd_export)

    p_import = sub.add_parser("import", help="匯入 .bwpack 腳本包（或壓縮成 zip 的腳本資料夾）")
    p_import.add_argument("file", help="腳本包檔案")
    p_import.add_argument("--only", nargs="+", help="只匯入這些腳本")
    p_import.add_argument("--replace", action="store_true",
                          help="取代同名的腳本（舊的移到資源回收筒）；預設是改名匯入")
    p_import.set_defaults(func=cmd_import)

    p_inspect = sub.add_parser("inspect", help="即時顯示滑鼠座標、顏色與視窗資訊")
    p_inspect.set_defaults(func=cmd_inspect)

    p_mcp = sub.add_parser("mcp", help="AI 接口：MCP 伺服器（由 AI 工具啟動，透過 stdin/stdout 溝通）")
    p_mcp.add_argument("--no-launch", action="store_true",
                       help="Button Wizard 沒開著時不要自動啟動它")
    p_mcp.set_defaults(func=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    """程式進入點：解析參數、執行子命令，回傳結束代碼。沒有子命令時開啟圖形介面。"""
    # 主控台編碼可能不是 UTF-8（例如 cp936），遇到無法顯示的字元時以 ? 取代，避免程式崩潰
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # 沒有指定子命令：開啟圖形介面
        return cmd_gui(args)
    return args.func(args)


def cmd_mcp(args: argparse.Namespace) -> int:
    """mcp 子命令：當 AI 工具的 MCP 伺服器（stdin／stdout），把請求轉給開著的 Button Wizard。"""
    from .ai.proxy import run_mcp

    if sys.stdin is None or sys.stdout is None:
        return EXIT_USAGE      # 視窗版的 ButtonWizard.exe 沒有 stdin／stdout，請用 ButtonWizardCLI.exe mcp
    return run_mcp(ScriptLibrary(args.scripts_dir).root, launch=not args.no_launch)


def cmd_gui(args: argparse.Namespace) -> int:
    """開啟圖形介面。PySide6 是比較大的套件，用到時才匯入；沒裝的話給出安裝說明。"""
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print("開啟圖形介面需要 PySide6，請先安裝：pip install -r requirements.txt", file=sys.stderr)
        return EXIT_USAGE
    from .gui import run_gui

    return run_gui([sys.argv[0]], args.scripts_dir, start_in_tray=args.tray)
