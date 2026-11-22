"""Key names, key-combo parsing and text-to-keystroke planning (platform neutral data).

``press_keys`` accepts strings like ``"ctrl+s"``, ``"ctrl+shift+esc"`` or a sequence of
combos separated by spaces: ``"ctrl+a delete"``. Names are case-insensitive.

Virtual-key codes are the Windows ones; other backends can map names themselves.
Punctuation keys use their US-layout positions. To *type* text use ``type_text``,
which sends Unicode characters and does not depend on the keyboard layout.
"""

from __future__ import annotations

from typing import Dict, List, Tuple


class KeySpecError(ValueError):
    """Unknown key name or malformed combo."""


MODIFIERS = ("ctrl", "alt", "shift", "win")

# name -> (virtual-key code, extended-key flag)
VK: Dict[str, Tuple[int, bool]] = {
    "ctrl": (0x11, False), "lctrl": (0xA2, False), "rctrl": (0xA3, True),
    "alt": (0x12, False), "lalt": (0xA4, False), "ralt": (0xA5, True), "altgr": (0xA5, True),
    "shift": (0x10, False), "lshift": (0xA0, False), "rshift": (0xA1, False),
    "win": (0x5B, True), "rwin": (0x5C, True),
    "enter": (0x0D, False), "esc": (0x1B, False), "tab": (0x09, False), "space": (0x20, False),
    "backspace": (0x08, False), "delete": (0x2E, True), "insert": (0x2D, True),
    "home": (0x24, True), "end": (0x23, True), "pageup": (0x21, True), "pagedown": (0x22, True),
    "up": (0x26, True), "down": (0x28, True), "left": (0x25, True), "right": (0x27, True),
    "capslock": (0x14, False), "numlock": (0x90, True), "scrolllock": (0x91, False),
    "printscreen": (0x2C, True), "pause": (0x13, False), "apps": (0x5D, True),
    "multiply": (0x6A, False), "add": (0x6B, False), "subtract": (0x6D, False),
    "decimal": (0x6E, False), "divide": (0x6F, True),
    "volumemute": (0xAD, True), "volumedown": (0xAE, True), "volumeup": (0xAF, True),
    "medianext": (0xB0, True), "mediaprev": (0xB1, True), "mediastop": (0xB2, True),
    "mediaplaypause": (0xB3, True), "browserback": (0xA6, True), "browserforward": (0xA7, True),
    "browserrefresh": (0xA8, True),
    # US-layout punctuation (OEM keys)
    "semicolon": (0xBA, False), "equals": (0xBB, False), "comma": (0xBC, False),
    "minus": (0xBD, False), "period": (0xBE, False), "slash": (0xBF, False),
    "backquote": (0xC0, False), "bracketleft": (0xDB, False), "backslash": (0xDC, False),
    "bracketright": (0xDD, False), "quote": (0xDE, False), "plus": (0xBB, False),
}

ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "option": "alt", "menu": "alt",
    "meta": "win", "super": "win", "cmd": "win", "command": "win", "windows": "win", "lwin": "win",
    "return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
    "pgup": "pageup", "page_up": "pageup", "pgdn": "pagedown", "page_down": "pagedown",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "bksp": "backspace", "back": "backspace", "spacebar": "space", "prtsc": "printscreen",
    "printscr": "printscreen", "print": "printscreen", "break": "pause", "contextmenu": "apps",
    ";": "semicolon", "=": "equals", ",": "comma", "-": "minus", ".": "period", "/": "slash",
    "`": "backquote", "[": "bracketleft", "\\": "backslash", "]": "bracketright", "'": "quote",
    "dot": "period", "grave": "backquote", "tilde": "backquote", "apostrophe": "quote",
}

for _i in range(1, 25):
    VK["f%d" % _i] = (0x6F + _i, False)
for _i in range(10):
    VK["numpad%d" % _i] = (0x60 + _i, False)
    VK[str(_i)] = (0x30 + _i, False)
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK[_c] = (ord(_c.upper()), False)

MAX_COMBOS = 32


def canonical(name: str) -> str:
    n = name.strip().lower()
    n = ALIASES.get(n, n)
    if n not in VK:
        raise KeySpecError("unknown key %r. Examples: ctrl, alt, shift, win, enter, esc, tab, f5, a, 7, "
                        "up, pagedown, delete, plus, minus. To type text use type_text." % name)
    return n


def parse_combo(combo: str) -> List[str]:
    """``"Ctrl+Shift+S"`` -> ``["ctrl", "shift", "s"]`` (modifiers first, order kept)."""
    c = combo.strip()
    if not c:
        raise KeySpecError("empty key combo")
    # a literal '+' key: "ctrl++" or "+"
    parts: List[str] = []
    if c == "+":
        parts = ["plus"]
    else:
        if c.endswith("++"):
            c = c[:-2] + "+plus"
        parts = [p for p in c.split("+")]
        if any(p.strip() == "" for p in parts):
            raise KeySpecError("malformed combo %r (use 'plus' for the + key)" % combo)
    names = [canonical(p) for p in parts]
    if len(set(names)) != len(names):
        raise KeySpecError("key repeated in combo %r" % combo)
    return names


def parse_keys(keys: str) -> List[List[str]]:
    """Parse a space-separated sequence of combos."""
    if not isinstance(keys, str) or not keys.strip():
        raise KeySpecError("keys must be a non-empty string such as 'ctrl+s' or 'alt+tab'")
    combos = [parse_combo(c) for c in keys.split()]
    if len(combos) > MAX_COMBOS:
        raise KeySpecError("at most %d combos per call" % MAX_COMBOS)
    return combos


def combo_events(names: List[str]) -> List[Tuple[str, bool]]:
    """Press order for one combo: all keys down in order, then up in reverse."""
    return [(n, True) for n in names] + [(n, False) for n in reversed(names)]


# --- text typing plan ---------------------------------------------------------------

MAX_TEXT = 20000


def text_plan(text: str) -> List[Tuple[str, int]]:
    """Plan keystrokes for ``text``.

    Returns ``("vk", code)`` for Enter/Tab (more reliable than Unicode CR/TAB) and
    ``("unicode", utf16_code_unit)`` for everything else. Characters outside the
    BMP become surrogate pairs, which is what KEYEVENTF_UNICODE expects.
    ``\\r\\n`` and lone ``\\r`` both become a single Enter.
    """
    if not isinstance(text, str):
        raise KeySpecError("text must be a string")
    if len(text) > MAX_TEXT:
        raise KeySpecError("text too long (%d > %d characters); split it" % (len(text), MAX_TEXT))
    plan: List[Tuple[str, int]] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\r":
            plan.append(("vk", VK["enter"][0]))
            if i + 1 < len(text) and text[i + 1] == "\n":
                i += 1
        elif ch == "\n":
            plan.append(("vk", VK["enter"][0]))
        elif ch == "\t":
            plan.append(("vk", VK["tab"][0]))
        else:
            cp = ord(ch)
            if cp < 0x20 or cp == 0x7F:
                raise KeySpecError("control character U+%04X cannot be typed; use press_keys" % cp)
            if cp > 0xFFFF:
                cp -= 0x10000
                plan.append(("unicode", 0xD800 + (cp >> 10)))
                plan.append(("unicode", 0xDC00 + (cp & 0x3FF)))
            else:
                plan.append(("unicode", cp))
        i += 1
    return plan


TEXT_CHUNK = 20


def text_chunks(text: str, size: int = TEXT_CHUNK) -> List[str]:
    """Split ``text`` into pieces of about ``size`` characters for interruptible typing.

    A ``\\r\\n`` pair is never split (it is a single Enter), and an Enter or tab always starts a new piece (the host
    checks the window in front again before each piece). Joining the pieces gives ``text`` back.
    """
    out: List[str] = []
    i = 0
    while i < len(text):
        j = min(len(text), i + max(1, size))
        if j < len(text) and text[j - 1] == "\r" and text[j] == "\n":
            j += 1
        for k in range(i + 1, j):  # Enter / tab start a new piece: the host checks the window again before them
            if text[k] in "\r\t" or (text[k] == "\n" and text[k - 1] != "\r"):
                j = k
                break
        out.append(text[i:j])
        i = j
    return out
