"""錄製器「事件 → 程式碼」的轉換規則測試（使用假事件，不需要真的按鍵盤滑鼠）。"""

import ast
import datetime

from bwapp.recorder import (
    CodegenOptions,
    KeyEvent,
    MouseButtonEvent,
    MouseMoveEvent,
    Recording,
    WheelEvent,
    generate_body,
    generate_script,
)

VK = {"shift": 0xA0, "ctrl": 0xA2, "alt": 0xA4, "win": 0x5B, "enter": 0x0D, "tab": 0x09,
      "down": 0x28, "caps": 0x14, "f10": 0x79, "f12": 0x7B, "space": 0x20, "back": 0x08}


class Rec:
    """用來寫測試的小工具：依序加入事件，時間自動往後推。"""

    def __init__(self, caps=False):
        """caps：錄製開始時 Caps Lock 是不是開著。"""
        self.events = []
        self.t = 0.0
        self.caps = caps

    def wait(self, seconds):
        self.t += seconds
        return self

    def key(self, vk, hold=0.05, gap=0.1):
        """按一下鍵（按下、按住 hold 秒、放開，再等 gap 秒）。vk 可以是字元或 VK 裡的名稱。"""
        if isinstance(vk, str):
            vk = ord(vk.upper()) if len(vk) == 1 else VK[vk]
        self.events.append(KeyEvent(self.t, vk, True))
        self.t += hold
        self.events.append(KeyEvent(self.t, vk, False))
        self.t += gap
        return self

    def down(self, name):
        """按下（不放開）一個修飾鍵等按鍵。"""
        self.events.append(KeyEvent(self.t, VK[name], True))
        self.t += 0.05
        return self

    def up(self, name):
        """放開一個按鍵。"""
        self.events.append(KeyEvent(self.t, VK[name], False))
        self.t += 0.05
        return self

    def type(self, text, gap=0.1):
        """一個字一個字地打 text。"""
        for ch in text:
            self.key(ch, gap=gap)
        return self

    def click(self, x, y, button="left", hold=0.05, gap=0.1, to=None):
        """點一下滑鼠；給 to 時放開的位置不同，就成了拖曳。"""
        self.events.append(MouseButtonEvent(self.t, button, True, x, y))
        self.t += hold
        ex, ey = to or (x, y)
        self.events.append(MouseButtonEvent(self.t, button, False, ex, ey))
        self.t += gap
        return self

    def move(self, x, y, gap=0.02):
        """滑鼠移動到 (x, y)。"""
        self.events.append(MouseMoveEvent(self.t, x, y))
        self.t += gap
        return self

    def wheel(self, delta, x=500, y=400, gap=0.05):
        """轉一次滾輪（120 = 往上一格）。"""
        self.events.append(WheelEvent(self.t, delta, False, x, y))
        self.t += gap
        return self

    def recording(self):
        return Recording(events=list(self.events), duration=self.t, caps_lock=self.caps,
                         double_click_time=0.5, double_click_size=4, drag_threshold=4)


def body(rec, **options):
    """產生程式碼；預設不加 sleep，讓測試專注在動作本身。"""
    options.setdefault("delay_mode", "none")
    return generate_body(rec.recording(), CodegenOptions(**options))


# ---------------------------------------------------------------------------
# 滑鼠
# ---------------------------------------------------------------------------
def test_click_double_click_and_triple():
    assert body(Rec().click(100, 200)) == ["click(100, 200)"]
    assert body(Rec().click(100, 200).click(101, 201)) == ["double_click(100, 200)"]
    assert body(Rec().click(100, 200).click(100, 200).click(100, 200)) == ["click(100, 200, clicks=3)"]


def test_slow_or_far_clicks_are_separate():
    """間隔太久或距離太遠的兩次點擊不會合併成雙擊。"""
    rec = Rec().click(100, 200).wait(1.0).click(100, 200)          # 間隔超過雙擊時間
    assert body(rec) == ["click(100, 200)", "click(100, 200)"]
    rec = Rec().click(100, 200).click(300, 200)                    # 距離太遠
    assert body(rec) == ["click(100, 200)", "click(300, 200)"]


def test_other_buttons():
    """右鍵、中鍵、側鍵的點擊，以及右鍵雙擊。"""
    assert body(Rec().click(5, 6, "right")) == ["right_click(5, 6)"]
    assert body(Rec().click(5, 6, "middle")) == ["middle_click(5, 6)"]
    assert body(Rec().click(5, 6, "x1")) == ['click(5, 6, button="x1")']
    assert body(Rec().click(5, 6, "right").click(5, 6, "right")) == ['click(5, 6, button="right", clicks=2)']


def test_drag_and_drag_with_moves():
    """拖曳變成 drag()；勾選記錄移動時，改成 mouse_down、move……、mouse_up。"""
    rec = Rec().click(100, 100, hold=0.4, to=(300, 250))
    assert body(rec) == ["drag((100, 100), (300, 250), duration=0.4)"]

    rec = Rec()
    rec.events.append(MouseButtonEvent(0.0, "left", True, 100, 100))
    for i in range(1, 6):
        rec.events.append(MouseMoveEvent(i * 0.1, 100 + i * 40, 100))
    rec.events.append(MouseButtonEvent(0.6, "left", False, 300, 100))
    rec.t = 0.7
    lines = body(rec, record_moves=True)
    assert lines[:2] == ["move(100, 100)", "mouse_down()"]
    assert lines[-2:] == ["move(300, 100)", "mouse_up()"]
    assert any(line.startswith("move(") and "duration=" in line for line in lines[2:-2])


def test_jitter_does_not_turn_click_into_drag():
    assert body(Rec().click(100, 100, to=(103, 102))) == ["click(100, 100)"]


def test_scroll_is_merged():
    """連續同方向的滾動合併成一個 scroll()，方向相反就分開。"""
    rec = Rec().wheel(-120).wheel(-120).wheel(-120)
    assert body(rec) == ["scroll(-3, 500, 400)"]
    rec = Rec().wheel(120).wheel(-120)                           # 方向相反：分開
    assert body(rec) == ["scroll(1, 500, 400)", "scroll(-1, 500, 400)"]


def test_moves_are_optional():
    """滑鼠移動預設不輸出，勾選記錄移動時才輸出。"""
    rec = Rec().move(10, 10).move(50, 50, gap=0.15).move(90, 90, gap=0.15).click(100, 100)
    assert body(rec) == ["click(100, 100)"]
    lines = body(rec, record_moves=True)
    assert lines[0] == "move(10, 10)" and lines[-1] == "click(100, 100)"
    assert len(lines) >= 3


# ---------------------------------------------------------------------------
# 鍵盤
# ---------------------------------------------------------------------------
def test_text_is_merged_with_shift_and_caps():
    rec = Rec().type("hi").down("shift").key("a").key("1").up("shift").key("space").type("ok")
    assert body(rec) == ['type_text("hiA! ok")']
    rec = Rec(caps=True).type("ab").down("shift").key("c").up("shift")
    assert body(rec) == ['type_text("ABc")']
    rec = Rec().type("a").key("caps").type("b").key("caps").type("c")   # 中途切換 Caps Lock
    assert body(rec) == ['type_text("aBc")']


def test_enter_inside_text_and_alone():
    """打字中間的 Enter 併進文字（\\n），單獨按的 Enter 是 press("enter")。"""
    rec = Rec().type("ab").key("enter").type("cd")
    assert body(rec) == ['type_text("ab\\ncd")']
    assert body(Rec().key("enter")) == ['press("enter")']


def test_long_pause_splits_text():
    rec = Rec().type("ab").wait(2.0).type("cd")
    assert body(rec) == ['type_text("ab")', 'type_text("cd")']


def test_without_merge_text():
    rec = Rec().type("a").down("shift").key("b").up("shift")
    assert body(rec, merge_text=False) == ['press("a")', 'press("B")']


def test_hotkeys():
    """按著修飾鍵再按其他鍵變成 hotkey()；按著 Ctrl 連按兩個鍵是兩個 hotkey。"""
    rec = Rec().down("ctrl").key("c").up("ctrl")
    assert body(rec) == ['hotkey("ctrl", "c")']
    rec = Rec().down("ctrl").down("shift").key("enter").up("shift").up("ctrl")
    assert body(rec) == ['hotkey("ctrl", "shift", "enter")']
    rec = Rec().down("shift").key("tab").up("shift")
    assert body(rec) == ['hotkey("shift", "tab")']
    rec = Rec().down("ctrl").key("c").key("v").up("ctrl")           # 按著 Ctrl 連按兩個鍵
    assert body(rec) == ['hotkey("ctrl", "c")', 'hotkey("ctrl", "v")']


def test_modifier_tapped_alone():
    assert body(Rec().key("win")) == ['press("win")']


def test_repeated_press_is_merged():
    """連續按同一個鍵合併成 press(..., times=N)；間隔太久就分開。"""
    rec = Rec().key("down").key("down").key("down")
    assert body(rec) == ['press("down", times=3)']
    rec = Rec().key("down").wait(1.0).key("down")
    assert body(rec) == ['press("down")', 'press("down")']


def test_repeated_press_interval_is_kept_when_timing_recorded():
    """照錄製時的間隔時，連按的間隔和預設差很多就寫出 interval。"""
    rec = Rec().key("down", gap=0.25).key("down", gap=0.25).key("down")
    lines = body(rec, delay_mode="recorded")
    assert lines == ['press("down", times=3, interval=0.3)']


def test_held_key_becomes_key_down_up():
    """按住不放（會重複收到按下）的鍵變成 key_down、sleep、key_up。"""
    rec = Rec()
    rec.events += [KeyEvent(0.0, ord("W"), True), KeyEvent(0.5, ord("W"), True),
                   KeyEvent(0.53, ord("W"), True), KeyEvent(1.2, ord("W"), False)]
    rec.t = 1.3
    assert body(rec, delay_mode="recorded") == ['key_down("w")', "sleep(1.2)", 'key_up("w")']


def test_modifier_held_while_clicking():
    rec = Rec().down("ctrl").click(10, 20).click(30, 40).up("ctrl")
    assert body(rec) == ['key_down("ctrl")', "click(10, 20)", "click(30, 40)", 'key_up("ctrl")']


def test_stop_hotkey_and_its_modifiers_are_ignored():
    """停止錄製的熱鍵（以及和它一起按的修飾鍵）不會錄進腳本。"""
    ignore = frozenset({VK["f10"], VK["f12"]})
    rec = Rec().type("ok").key("f10")
    assert body(rec, ignore_vks=ignore) == ['type_text("ok")']
    rec = Rec().type("ok").down("ctrl").key("f12").up("ctrl")        # 熱鍵是 ctrl+F12
    assert body(rec, ignore_vks=ignore) == ['type_text("ok")']


def test_keys_still_held_at_end_are_released():
    """錄製結束時還按著的鍵，最後補上 key_up，執行時才不會卡住。"""
    rec = Rec()
    rec.events += [KeyEvent(0.0, ord("D"), True), KeyEvent(0.6, ord("D"), True)]
    rec.t = 1.0
    assert body(rec) == ['key_down("d")', 'key_up("d")']


# ---------------------------------------------------------------------------
# 延遲與整體輸出
# ---------------------------------------------------------------------------
def test_delays():
    rec = Rec().click(1, 1, gap=0.5).click(50, 50, gap=0.02).click(90, 90)
    recorded = body(rec, delay_mode="recorded")
    assert recorded == ["click(1, 1)", "sleep(0.5)", "click(50, 50)", "click(90, 90)"]  # 0.02 秒太短不寫
    fixed = body(rec, delay_mode="fixed", fixed_delay=0.3)
    assert fixed == ["click(1, 1)", "sleep(0.3)", "click(50, 50)", "sleep(0.3)", "click(90, 90)"]


def test_generated_script_is_valid_python():
    """產生的完整腳本與片段都是合法的 Python（特殊字元有正確跳脫），片段沒有 import。"""
    rec = (Rec().click(1, 2).type('say "hi" \\ ok').down("ctrl").key("s").up("ctrl")
           .wheel(-240).click(10, 10, hold=0.3, to=(200, 200)).key("enter"))
    now = datetime.datetime(2026, 1, 2, 3, 4)
    script = generate_script(rec.recording(), CodegenOptions(), standalone=True, now=now)
    assert script.startswith("# 錄製於 2026-01-02 03:04")
    assert "from bw import *" in script
    ast.parse(script)
    snippet = generate_script(rec.recording(), CodegenOptions(), standalone=False, now=now)
    assert "import" not in snippet
    ast.parse(snippet)


def test_empty_recording():
    script = generate_script(Recording(), standalone=False)
    assert "沒有錄到任何動作" in script


def test_unicode_packets_become_text():
    """type_text、表情符號面板送出的 VK_PACKET 字元要還原成文字（表情符號是兩個代理字元）。"""
    rec = Rec().type("ab")
    data = "你好😀".encode("utf-16-le")
    units = [chr(int.from_bytes(data[i:i + 2], "little")) for i in range(0, len(data), 2)]
    assert len(units) == 4  # 😀 拆成兩半
    for unit in units:
        rec.events.append(KeyEvent(rec.t, 0xE7, True, unit))
        rec.events.append(KeyEvent(rec.t + 0.01, 0xE7, False, unit))
        rec.t += 0.05
    assert body(rec) == ['type_text("ab你好😀")']
