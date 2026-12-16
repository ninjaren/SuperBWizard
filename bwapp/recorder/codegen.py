"""
把錄製到的原始事件整理成 bw 腳本程式碼。

整理規則：
- 原地按下放開 → click()；快速連點兩下 → double_click()；更多下 → click(..., clicks=n)
- 按下後移動超過一定距離才放開 → drag()（或在「記錄滑鼠移動」時展開成 mouse_down / move / mouse_up）
- 一般按鍵連續輸入 → 合併成 type_text("...")（處理 Shift 與 Caps Lock 的大小寫）
- Ctrl／Alt／Win + 按鍵 → hotkey("ctrl", "c")
- 同一個鍵連按 → press("down", times=5)
- 按住 0.5 秒以上的鍵 → key_down() … key_up()（例如遊戲中按住 W 前進）
- 按著 Ctrl／Shift 點滑鼠 → key_down("ctrl")、click()、key_up("ctrl")
- 連續滾動 → 合併成一個 scroll(n, x, y)
- 動作之間的間隔 → sleep(秒數)
- 點在文字上的點擊（錄製結束後辨識快照得知，見 snapshots.py）→
  `if not click_text("確定", region=...): click(x, y)`：先找文字，找不到才點錄製時的座標

所有規則都只依賴事件本身與 Recording 中的系統設定，可以用假事件測試。
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any

from bw import _win32 as w32
from bw.keycodes import KEY_MAP

from .events import InputEvent, KeyEvent, MouseButtonEvent, MouseMoveEvent, Recording, WheelEvent

# 按住超過這個時間（秒）的按鍵，產生 key_down / key_up 而不是單純按一下
HOLD_THRESHOLD = 0.5
# 打字時兩個字之間停頓超過這個時間（秒），就分成兩個 type_text
TEXT_GAP = 1.0
# 同一個鍵連按、連續滾動，間隔在這個時間（秒）內才合併
MERGE_GAP = 0.5
# 記錄滑鼠移動時，每隔多久取一個點（秒）
MOVE_SAMPLE = 0.1
# 停頓超過這個時間（秒）再移動，視為新的一段移動
MOVE_IDLE = 0.3

# 左右分開的修飾鍵 → 統一名稱
_MODIFIERS = {
    0x10: "shift", 0xA0: "shift", 0xA1: "shift",
    0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl",
    0x12: "alt", 0xA4: "alt", 0xA5: "alt",
    0x5B: "win", 0x5C: "win",
}
_MOD_ORDER = ("ctrl", "alt", "shift", "win")
_CAPS_LOCK = 0x14
_VK_PACKET = 0xE7

# 數字鍵盤上的字元鍵（Num Lock 開著時）
_NUMPAD_CHARS = {**{0x60 + i: str(i) for i in range(10)},
                 0x6A: "*", 0x6B: "+", 0x6D: "-", 0x6E: ".", 0x6F: "/"}

# 虛擬鍵碼 → 名稱（取 KEY_MAP 中第一個出現的名稱，例如 0x0D → "enter"）
_VK_NAMES: dict[int, str] = {}
for _name, _vk in KEY_MAP.items():
    _VK_NAMES.setdefault(_vk, _name)


@dataclass
class CodegenOptions:
    """把錄製結果變成程式碼的選項（錄製結果對話框可以調整，預覽會立即更新）。"""
    # 延遲："recorded" = 照錄製時的間隔；"fixed" = 每個動作之間固定 fixed_delay 秒；"none" = 不加
    delay_mode: str = "recorded"
    fixed_delay: float = 0.3
    min_delay: float = 0.05          # 比這個短的間隔不寫 sleep
    record_moves: bool = False       # 是否記錄滑鼠移動軌跡
    merge_text: bool = True          # 是否把連續的按鍵合併成 type_text
    ignore_vks: frozenset[int] = frozenset()   # 不要錄進去的按鍵（例如停止錄製的 F10）
    use_click_text: bool = True      # 點在文字上的點擊改用 click_text（需要 Recording.click_texts）


# ---------------------------------------------------------------------------
# 按鍵 → 字元、名稱
# ---------------------------------------------------------------------------
_char_table: dict[tuple[int, bool], str] | None = None


def _chars() -> dict[tuple[int, bool], str]:
    """(虛擬鍵碼, 是否按著 Shift) → 打出來的字元。依目前的鍵盤配置建立。"""
    global _char_table
    if _char_table is None:
        table: dict[tuple[int, bool], str] = {}
        for code in range(0x20, 0x7F):
            ch = chr(code)
            result = w32.VkKeyScanW(ch)
            if result == -1:
                continue
            vk, state = result & 0xFF, (result >> 8) & 0xFF
            if state & ~1:
                continue  # 需要 Ctrl/Alt 才打得出來的字元（例如部分歐洲鍵盤的 AltGr 字元）
            table.setdefault((vk, bool(state & 1)), ch)
        _char_table = table
    return _char_table


def char_for(vk: int, shift: bool, caps: bool) -> str | None:
    """這個按鍵會打出什麼字元；不是字元鍵回傳 None。"""
    if vk in _NUMPAD_CHARS:
        return _NUMPAD_CHARS[vk]
    if 0x41 <= vk <= 0x5A:  # 英文字母：Shift 與 Caps Lock 互相抵消
        ch = chr(vk)
        return ch if shift != caps else ch.lower()
    return _chars().get((vk, shift))


def key_name(vk: int) -> str:
    """產生程式碼用的按鍵名稱（不含引號）。不認識的鍵回傳十六進位數字字串。"""
    if vk in _MODIFIERS:
        return _MODIFIERS[vk]
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk).lower()
    if vk in _VK_NAMES:
        return _VK_NAMES[vk]
    ch = _chars().get((vk, False))
    if ch and ch != " ":
        return ch  # 符號鍵，例如 ";"、","
    return f"0x{vk:02X}"


def _key_arg(vk: int) -> str:
    """按鍵在程式碼中的寫法：一般是字串，不認識的鍵是數字。"""
    name = key_name(vk)
    return name if name.startswith("0x") else quote(name)


def quote(text: str) -> str:
    """產生 Python 字串字面值（雙引號，保留中文）。"""
    escaped = (text.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r"))
    return f'"{escaped}"'


def _join_surrogates(text: str) -> str:
    """把成對的 UTF-16 代理字元（表情符號拆成的兩半）合併成一個字元。"""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _seconds(value: float) -> str:
    """秒數的寫法：最多兩位小數，去掉多餘的 0。"""
    text = f"{max(0.0, value):.2f}".rstrip("0").rstrip(".")
    return text or "0"


# ---------------------------------------------------------------------------
# 整理後的動作
# ---------------------------------------------------------------------------
@dataclass
class _Action:
    start: float
    end: float
    kind: str                     # code / click / press / text / scroll / move
    code: list[str] = field(default_factory=list)
    button: str = ""
    x: int = 0
    y: int = 0
    count: int = 1                # 點擊次數、按鍵次數
    intervals: list[float] = field(default_factory=list)
    key: int = 0
    text: str = ""
    delta: int = 0
    horizontal: bool = False
    click_text: Any = None        # 點在文字上時：text_spot.ClickText

    def render(self, options: CodegenOptions) -> list[str]:
        """把這個動作寫成程式碼（一行或幾行）：點擊、按鍵、打字、滾輪、移動，或已經寫好的程式碼。"""
        if self.kind == "click":
            plain = _click_code(self.button, self.x, self.y, self.count)
            if self.click_text is not None and options.use_click_text:
                return _click_text_code(self.click_text, self.button, self.count, plain)
            return [plain]
        if self.kind == "press":
            args = [_key_arg(self.key)]
            if self.count > 1:
                args.append(f"times={self.count}")
                if options.delay_mode == "recorded" and self.intervals:
                    avg = sum(self.intervals) / len(self.intervals)
                    if abs(avg - 0.05) > 0.02:  # 和 press() 預設的間隔差很多才寫出來
                        args.append(f"interval={_seconds(avg)}")
            return [f"press({', '.join(args)})"]
        if self.kind == "text":
            return [f"type_text({quote(_join_surrogates(self.text))})"]
        if self.kind == "scroll":
            clicks = round(self.delta / w32.WHEEL_DELTA)
            func = "hscroll" if self.horizontal else "scroll"
            return [f"{func}({clicks}, {self.x}, {self.y})"] if clicks else []
        if self.kind == "move":
            duration = self.end - self.start
            if duration < 0.02:
                return [f"move({self.x}, {self.y})"]
            return [f"move({self.x}, {self.y}, duration={_seconds(duration)})"]
        return list(self.code)


def _click_code(button: str, x: int, y: int, count: int) -> str:
    """點擊的程式碼：依按鍵與次數選最好讀的函式（click、double_click、right_click……）。"""
    if button == "left":
        if count == 1:
            return f"click({x}, {y})"
        if count == 2:
            return f"double_click({x}, {y})"
        return f"click({x}, {y}, clicks={count})"
    if count == 1 and button == "right":
        return f"right_click({x}, {y})"
    if count == 1 and button == "middle":
        return f"middle_click({x}, {y})"
    extra = f", clicks={count}" if count > 1 else ""
    return f'click({x}, {y}, button="{button}"{extra})'


def _click_text_code(found, button: str, count: int, plain: str) -> list[str]:
    """先用文字找、找不到才點錄製時的座標（找不到文字時，腳本至少和只用座標一樣）。"""
    r = found.search
    args = [quote(found.text), f"region=({r.left}, {r.top}, {r.width}, {r.height})"]
    if button != "left":
        args.append(f"button={quote(button)}")
    if count > 1:
        args.append(f"clicks={count}")
    return [f"if not click_text({', '.join(args)}):", f"    {plain}"]


@dataclass
class _Modifier:
    """按下中的修飾鍵（Ctrl、Shift、Alt、Win）：要等放開時才知道它是單獨按的，還是組合鍵的一部分。"""
    t: float
    used: bool = False            # 已經用在組合鍵、文字或滑鼠操作上
    emitted_down: bool = False    # 已經產生 key_down（放開時要產生 key_up）


class _Builder:
    """依時間順序處理事件，產生 _Action 清單。"""

    def __init__(self, recording: Recording, options: CodegenOptions):
        """recording：錄製結果；options：產生程式碼的選項。下面這些欄位記錄處理事件過程中的狀態。"""
        self.rec = recording
        self.opt = options
        self.actions: list[_Action] = []
        self.mods: dict[str, _Modifier] = {}
        self.caps = recording.caps_lock
        self.held: set[int] = set()                  # 正在用 key_down 按住的鍵
        self.down_since: dict[int, float] = {}       # 鍵盤：按下中的鍵 → 第一次按下的時間
        self.buttons: dict[str, MouseButtonEvent] = {}   # 按下中的滑鼠鍵
        self.drag_moves: list[MouseMoveEvent] = []   # 按著滑鼠鍵時的移動
        self.pending_moves: list[MouseMoveEvent] = []    # 沒按滑鼠鍵時的移動（下一個動作前才決定要不要輸出）
        self.hold_time: dict[int, float] = {}        # 事件索引 → 這次按住了多久
        self.click_keys: list[tuple[float, int, int]] = []   # 每個點擊動作「第一下按下」的 (時間, x, y)

    # ---------------------------------------------------------------- 主流程
    def build(self) -> list[_Action]:
        events = self.rec.events
        self._measure_holds(events)
        for index, ev in enumerate(events):
            if isinstance(ev, KeyEvent):
                self._key(index, ev)
            elif isinstance(ev, MouseButtonEvent):
                self._button(ev)
            elif isinstance(ev, MouseMoveEvent):
                if self.buttons:
                    self.drag_moves.append(ev)
                else:
                    self.pending_moves.append(ev)
            elif isinstance(ev, WheelEvent):
                self._wheel(ev)
        self._finish()
        return self.actions

    def _measure_holds(self, events: list[InputEvent]) -> None:
        """先掃一遍：每個「第一次按下」的鍵按住了多久（沒放開就算到錄製結束）。"""
        first_down: dict[int, tuple[int, float]] = {}
        for index, ev in enumerate(events):
            if not isinstance(ev, KeyEvent):
                continue
            if ev.down:
                first_down.setdefault(ev.vk, (index, ev.t))
            elif ev.vk in first_down:
                i, t0 = first_down.pop(ev.vk)
                self.hold_time[i] = ev.t - t0
        for i, t0 in first_down.values():
            self.hold_time[i] = self.rec.duration - t0

    # ---------------------------------------------------------------- 加入動作
    def _last(self) -> _Action | None:
        return self.actions[-1] if self.actions else None

    def _add(self, action: _Action) -> None:
        self._flush_moves(action.start)
        self.actions.append(action)

    def _code(self, t: float, *lines: str) -> None:
        self._add(_Action(t, t, "code", list(lines)))

    def _merged(self) -> None:
        """新事件併入了上一個動作（例如雙擊的第二下）：中間的小幅移動不用輸出。"""
        self.pending_moves.clear()

    def _flush_moves(self, until: float) -> None:
        """下一個動作要開始了：決定之前累積的滑鼠移動要不要輸出（有勾「記錄移動軌跡」才輸出）。"""
        moves, self.pending_moves = self.pending_moves, []
        if self.opt.record_moves:
            self._emit_moves(moves, until)

    def _emit_moves(self, moves: list[MouseMoveEvent], until: float) -> None:
        """把移動事件抽樣成 move() 動作（每 MOVE_SAMPLE 秒一個點）。"""
        last_sample: _Action | None = None
        for ev in moves:
            if ev.t > until:
                break
            if last_sample is not None and ev.t - last_sample.end > MOVE_IDLE:
                last_sample = None  # 停頓太久：新的一段，從這裡瞬間開始
            if last_sample is None:
                last_sample = _Action(ev.t, ev.t, "move", x=ev.x, y=ev.y)
                self.actions.append(last_sample)
            elif ev.t - last_sample.end >= MOVE_SAMPLE:
                if abs(ev.x - last_sample.x) + abs(ev.y - last_sample.y) >= 3:
                    last_sample = _Action(last_sample.end, ev.t, "move", x=ev.x, y=ev.y)
                    self.actions.append(last_sample)

    def _use_modifiers_for_mouse(self, t: float) -> None:
        """滑鼠操作時還按著修飾鍵：在操作前先產生 key_down。"""
        for name in _MOD_ORDER:
            mod = self.mods.get(name)
            if mod is not None and not mod.emitted_down:
                mod.used = mod.emitted_down = True
                self._code(t, f"key_down({quote(name)})")

    # ---------------------------------------------------------------- 鍵盤
    def _key(self, index: int, ev: KeyEvent) -> None:
        vk = ev.vk
        if vk in self.opt.ignore_vks:
            if ev.down:
                # 停止錄製的熱鍵：連同一起按的修飾鍵都不要錄（例如 ctrl+F12 的 ctrl）
                for mod in self.mods.values():
                    mod.used = True
            return

        if vk == _VK_PACKET:
            # 直接送出的字元：一定是文字輸入
            if ev.down and ev.char:
                if self.opt.merge_text:
                    self._text(ev.t, ev.char)
                else:
                    self._add(_Action(ev.t, ev.t, "code", [f"type_text({quote(ev.char)})"]))
            return

        mod_name = _MODIFIERS.get(vk)
        if mod_name is not None:
            self._modifier(mod_name, ev)
            return

        if not ev.down:
            self.down_since.pop(vk, None)
            if vk in self.held:
                self.held.discard(vk)
                self._code(ev.t, f"key_up({_key_arg(vk)})")
            return

        repeat = vk in self.down_since
        if not repeat:
            self.down_since[vk] = ev.t
        if vk in self.held:
            return  # 按住時的自動重複：已經用 key_down 表示了

        combo = [name for name in _MOD_ORDER if name in self.mods and name != "shift"]
        shift = "shift" in self.mods
        if combo:
            if shift:
                combo.insert(combo.index("win") if "win" in combo else len(combo), "shift")
            for name in combo:
                self.mods[name].used = True
            args = ", ".join(quote(n) for n in combo) + ", " + _key_arg(vk)
            self._code(ev.t, f"hotkey({args})")
            return

        if vk == _CAPS_LOCK:
            self.caps = not self.caps
            if not self.opt.merge_text:
                self._press(ev.t, vk)
            return

        if not repeat and self.hold_time.get(index, 0) >= HOLD_THRESHOLD:
            # 長按：遊戲中按住方向鍵、W 前進等
            if shift:
                self._use_modifiers_for_mouse(ev.t)  # 同時按著 Shift：也要按住
            self.held.add(vk)
            self._code(ev.t, f"key_down({_key_arg(vk)})")
            return

        ch = char_for(vk, shift, self.caps)
        if ch is not None:
            if shift:
                self.mods["shift"].used = True
            if self.opt.merge_text:
                self._text(ev.t, ch)
            else:
                self._add(_Action(ev.t, ev.t, "code", [f"press({quote(ch)})"]))
            return

        if self.opt.merge_text and vk in (0x0D, 0x09) and not shift:
            last = self._last()
            if last is not None and last.kind == "text" and ev.t - last.end <= TEXT_GAP:
                # 打字中途的 Enter／Tab：併進文字裡，例如 type_text("第一行\n第二行")
                last.text += "\n" if vk == 0x0D else "\t"
                last.end = ev.t
                self._merged()
                return

        if shift:
            self.mods["shift"].used = True
            self._code(ev.t, f"hotkey(\"shift\", {_key_arg(vk)})")
            return
        self._press(ev.t, vk)

    def _modifier(self, name: str, ev: KeyEvent) -> None:
        """
        處理修飾鍵：按下時先記著；放開時，如果用過 key_down 就補 key_up，
        沒和其他鍵一起用過就當成單獨按一下（例如按 Win 開開始功能表）。
        """
        if ev.down:
            if name not in self.mods:
                self.mods[name] = _Modifier(ev.t)
            return
        mod = self.mods.pop(name, None)
        if mod is None:
            return
        if mod.emitted_down:
            self._code(ev.t, f"key_up({quote(name)})")
        elif not mod.used:
            self._press(ev.t, ev.vk)  # 單獨按一下修飾鍵，例如按 Win 開開始功能表

    def _press(self, t: float, vk: int) -> None:
        """按一個鍵：和上一個按同一個鍵、而且間隔很短時合併成 press(..., times=N)。"""
        last = self._last()
        if (last is not None and last.kind == "press" and last.key == vk
                and t - last.end <= MERGE_GAP):
            last.intervals.append(t - last.end)
            last.count += 1
            last.end = t
            self._merged()
            return
        self._add(_Action(t, t, "press", key=vk))

    def _text(self, t: float, ch: str) -> None:
        """打一個字：和上一段文字間隔很短時接在後面，合併成一個 type_text()。"""
        last = self._last()
        if last is not None and last.kind == "text" and t - last.end <= TEXT_GAP:
            last.text += ch
            last.end = t
            self._merged()
            return
        self._add(_Action(t, t, "text", text=ch))

    # ---------------------------------------------------------------- 滑鼠
    def _button(self, ev: MouseButtonEvent) -> None:
        if ev.down:
            if ev.button in self.buttons:
                return
            self._use_modifiers_for_mouse(ev.t)
            self.buttons[ev.button] = ev
            self.drag_moves = []
            return

        start = self.buttons.pop(ev.button, None)
        if start is None:
            return  # 錄製開始前就按下的鍵
        moves, self.drag_moves = self.drag_moves, []
        distance = max(abs(ev.x - start.x), abs(ev.y - start.y))

        # 按下和放開的位置差不多：是點擊（可能和上一次點擊合併成雙擊）；否則是拖曳
        if distance <= self.rec.drag_threshold:
            last = self._last()
            if (last is not None and last.kind == "click" and last.button == ev.button
                    and start.t - last.end <= self.rec.double_click_time
                    and max(abs(start.x - last.x), abs(start.y - last.y)) <= self.rec.double_click_size):
                last.count += 1
                last.end = ev.t
                self._merged()
                return
            self._add(_Action(start.t, ev.t, "click", button=ev.button, x=start.x, y=start.y,
                              click_text=self.rec.click_texts.get((start.t, start.x, start.y))))
            self.click_keys.append((start.t, start.x, start.y))
            return

        # 拖曳
        button_arg = "" if ev.button == "left" else f", button={quote(ev.button)}"
        if self.opt.record_moves:
            down_arg = "" if ev.button == "left" else quote(ev.button)
            self._code(start.t, f"move({start.x}, {start.y})", f"mouse_down({down_arg})")
            self._emit_moves(moves, ev.t)
            self._add(_Action(ev.t, ev.t, "code", [f"move({ev.x}, {ev.y})", f"mouse_up({down_arg})"]))
        else:
            duration = _seconds(ev.t - start.t)
            self._add(_Action(start.t, ev.t, "code", [
                f"drag(({start.x}, {start.y}), ({ev.x}, {ev.y}){button_arg}, duration={duration})"]))

    def _wheel(self, ev: WheelEvent) -> None:
        """滾輪：同方向、同位置附近、間隔很短的連續滾動合併成一個 scroll()。"""
        last = self._last()
        if (last is not None and last.kind == "scroll" and last.horizontal == ev.horizontal
                and (last.delta > 0) == (ev.delta > 0) and ev.t - last.end <= MERGE_GAP
                and abs(ev.x - last.x) + abs(ev.y - last.y) <= 10):
            last.delta += ev.delta
            last.end = ev.t
            self._merged()
            return
        self._use_modifiers_for_mouse(ev.t)
        self._add(_Action(ev.t, ev.t, "scroll", x=ev.x, y=ev.y, delta=ev.delta, horizontal=ev.horizontal))

    # ---------------------------------------------------------------- 收尾
    def _finish(self) -> None:
        """錄製結束時還按著的鍵：補上放開，避免執行時卡住。"""
        end = self.rec.duration
        self.pending_moves.clear()
        for vk in sorted(self.held):
            self._code(end, f"key_up({_key_arg(vk)})")
        for name in _MOD_ORDER:
            mod = self.mods.get(name)
            if mod is not None and mod.emitted_down:
                self._code(end, f"key_up({quote(name)})")


# ---------------------------------------------------------------------------
# 對外介面
# ---------------------------------------------------------------------------
def generate_body(recording: Recording, options: CodegenOptions | None = None) -> list[str]:
    """產生腳本本體的每一行（不含 import 與標題註解）。"""
    options = options or CodegenOptions()
    actions = _Builder(recording, options).build()
    lines: list[str] = []
    previous_end: float | None = None
    for action in actions:
        code = action.render(options)
        if not code:
            continue
        # 連續移動的取樣點彼此相接（間隔為 0），停頓後的第一個點前面才會有 sleep
        if previous_end is not None:
            gap = action.start - previous_end
            if options.delay_mode == "recorded" and gap >= options.min_delay:
                lines.append(f"sleep({_seconds(gap)})")
            elif options.delay_mode == "fixed":
                lines.append(f"sleep({_seconds(options.fixed_delay)})")
        lines.extend(code)
        previous_end = action.end
    return lines


def click_keys(recording: Recording) -> list[tuple[float, int, int]]:
    """
    會變成「點擊」的按下事件（拖曳不算；雙擊只算第一下）。
    錄製結束後只需要辨識這些點擊的快照，可以省下不少時間。
    """
    builder = _Builder(recording, CodegenOptions())
    builder.build()
    return builder.click_keys


def count_actions(lines: list[str]) -> int:
    """動作數量（不含 sleep，以及 click_text 找不到時的備用點擊那一行），用來顯示在介面上。"""
    return sum(1 for line in lines if not line.startswith(("sleep(", " ")))


def generate_script(recording: Recording, options: CodegenOptions | None = None,
                    standalone: bool = True, now: datetime.datetime | None = None) -> str:
    """
    產生完整的程式碼。
    standalone=True：獨立腳本（含 from bw import *）；False：要插入到現有腳本中的片段。
    """
    body = generate_body(recording, options)
    stamp = (now or datetime.datetime.now()).strftime("%Y-%m-%d %H:%M")
    summary = f"錄製於 {stamp}，長度 {recording.duration:.1f} 秒，{count_actions(body)} 個動作"
    if not body:
        body = ["# （沒有錄到任何動作）"]
    notes = []
    if any(line.startswith("if not click_text(") for line in body):
        notes.append("# 點在文字上的點擊會先用 click_text 找文字，找不到才點錄製時的座標")
    if standalone:
        header = [f"# {summary}", "# 按 F10 執行／停止，F9 暫停／繼續", *notes, "from bw import *", ""]
        return "\n".join(header + body) + "\n"
    return "\n".join([f"# ---- {summary} ----", *notes, *body, "# ---- 錄製結束 ----"]) + "\n"
