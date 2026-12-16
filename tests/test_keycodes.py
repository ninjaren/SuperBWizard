"""按鍵名稱解析的測試。"""

import pytest

from bw import _win32 as w32
from bw.keycodes import is_extended, parse_hotkey, resolve_key


def test_named_keys_are_case_insensitive():
    assert resolve_key("Enter").vk == 0x0D
    assert resolve_key("ENTER").vk == 0x0D
    assert resolve_key("esc").vk == resolve_key("escape").vk == 0x1B


def test_function_and_numpad_keys():
    assert resolve_key("F1").vk == 0x70
    assert resolve_key("f24").vk == 0x87
    assert resolve_key("num5").vk == resolve_key("numpad5").vk == 0x65


def test_letters_and_digits():
    assert resolve_key("a") == (ord("A"), False)
    # 大寫字母要自動加 Shift
    assert resolve_key("A") == (ord("A"), True)
    assert resolve_key("7") == (ord("7"), False)


def test_integer_is_raw_vk():
    assert resolve_key(0x41).vk == 0x41


def test_symbol_uses_keyboard_layout():
    # 美式配置下 "!" 是 Shift+1；其他配置至少要能解析出某個按鍵
    spec = resolve_key("!")
    assert spec.vk != 0


def test_unknown_key_raises():
    with pytest.raises(ValueError):
        resolve_key("not-a-key")
    with pytest.raises(ValueError):
        resolve_key("")


def test_extended_keys():
    assert is_extended(resolve_key("left").vk)
    assert is_extended(resolve_key("delete").vk)
    assert not is_extended(resolve_key("a").vk)


def test_parse_hotkey():
    assert parse_hotkey("F10") == (0, 0x79)
    mods, vk = parse_hotkey("Ctrl+Shift+S")
    assert mods == w32.MOD_CONTROL | w32.MOD_SHIFT
    assert vk == ord("S")
    with pytest.raises(ValueError):
        parse_hotkey("a+b")
