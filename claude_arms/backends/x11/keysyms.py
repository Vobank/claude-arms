"""Key names (:mod:`claude_arms.keys`) and characters to X keysyms.

``press_keys`` names map to the keysym of the same physical key on a US layout (like the Windows virtual-key codes in
:data:`claude_arms.keys.VK`: ``plus`` is the ``=`` / ``+`` key). ``type_text`` characters map to their own keysym
(ASCII and Latin-1 directly, everything else as ``0x01000000 + code point``); the backend finds the key that
produces it in the current keyboard map, or binds it to a spare keycode for the moment.
"""

from __future__ import annotations

from typing import Dict

from ... import keys as K

KEYSYM: Dict[str, int] = {
    "ctrl": 0xFFE3, "lctrl": 0xFFE3, "rctrl": 0xFFE4,
    "alt": 0xFFE9, "lalt": 0xFFE9, "ralt": 0xFFEA, "altgr": 0xFE03,  # ISO_Level3_Shift
    "shift": 0xFFE1, "lshift": 0xFFE1, "rshift": 0xFFE2,
    "win": 0xFFEB, "rwin": 0xFFEC,  # Super_L / Super_R
    "enter": 0xFF0D, "esc": 0xFF1B, "tab": 0xFF09, "space": 0x0020,
    "backspace": 0xFF08, "delete": 0xFFFF, "insert": 0xFF63,
    "home": 0xFF50, "end": 0xFF57, "pageup": 0xFF55, "pagedown": 0xFF56,
    "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
    "capslock": 0xFFE5, "numlock": 0xFF7F, "scrolllock": 0xFF14,
    "printscreen": 0xFF61, "pause": 0xFF13, "apps": 0xFF67,
    "multiply": 0xFFAA, "add": 0xFFAB, "subtract": 0xFFAD, "decimal": 0xFFAE, "divide": 0xFFAF,
    "volumemute": 0x1008FF12, "volumedown": 0x1008FF11, "volumeup": 0x1008FF13,
    "medianext": 0x1008FF17, "mediaprev": 0x1008FF16, "mediastop": 0x1008FF15, "mediaplaypause": 0x1008FF14,
    "browserback": 0x1008FF26, "browserforward": 0x1008FF27, "browserrefresh": 0x1008FF29,
    "semicolon": 0x003B, "equals": 0x003D, "comma": 0x002C, "minus": 0x002D, "period": 0x002E,
    "slash": 0x002F, "backquote": 0x0060, "bracketleft": 0x005B, "backslash": 0x005C,
    "bracketright": 0x005D, "quote": 0x0027, "plus": 0x003D,  # the "=/+" key, as VK_OEM_PLUS on Windows
}
for _i in range(1, 25):
    KEYSYM["f%d" % _i] = 0xFFBE + _i - 1
for _i in range(10):
    KEYSYM["numpad%d" % _i] = 0xFFB0 + _i
    KEYSYM[str(_i)] = 0x30 + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEYSYM[_c] = ord(_c)

MISSING = sorted(set(K.VK) - set(KEYSYM))  # every canonical key name has a keysym (checked by the tests)

ENTER, TAB = KEYSYM["enter"], KEYSYM["tab"]
SHIFT_L, ISO_LEVEL3_SHIFT = KEYSYM["shift"], KEYSYM["altgr"]


def key_keysym(name: str) -> int:
    """Keysym of a key name (any alias :func:`claude_arms.keys.canonical` accepts)."""
    return KEYSYM[K.canonical(name)]


def char_keysym(ch: str) -> int:
    """Keysym that types ``ch``: Latin-1 code points are their own keysym, others 0x01000000 + code point."""
    cp = ord(ch)
    if ch == "\n" or ch == "\r":
        return ENTER
    if ch == "\t":
        return TAB
    if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF:
        return cp
    return 0x01000000 + cp


def keysym_case_pair(ks: int):
    """(lower, upper) keysyms for a letter keysym; (ks, ks) otherwise - a keyboard map lists a letter key as
    [lower] alone in some layouts, which means [lower, upper]."""
    if 0x61 <= ks <= 0x7A:
        return ks, ks - 0x20
    if 0x41 <= ks <= 0x5A:
        return ks + 0x20, ks
    if 0x01000000 <= ks <= 0x0110FFFF or 0xC0 <= ks <= 0xFF:
        ch = chr(ks - 0x01000000) if ks >= 0x01000000 else chr(ks)
        lo, up = ch.lower(), ch.upper()
        if len(lo) == 1 and len(up) == 1 and lo != up:
            return char_keysym(lo), char_keysym(up)
    return ks, ks
