"""Safety layer: rate limiting, fail-safe, human-activity yield, host denylist, secret heuristics, audit log.

See SECURITY.md for the threat model. Everything here is independent of Win32 so it
can be unit-tested with fake probes.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import fnmatch
import math
import os
import re
import threading
import time
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import keys as K
from .geometry import Rect


class SafetyError(RuntimeError):
    """An action was refused for safety reasons; the message tells the model what to do."""


# A callback the backends call between input batches: None = go on, a string = stop now (the reason).
AbortCheck = Callable[[], Optional[str]]


# --- rate limiting --------------------------------------------------------------------

class RateLimiter:
    """Token bucket: ``burst`` actions at once, refilled at ``per_minute``.

    A short wait (<= ``max_wait`` s) is absorbed by sleeping; a runaway loop gets refused.
    """

    def __init__(self, per_minute: int, burst: int, max_wait: float = 2.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self.rate = per_minute / 60.0
        self.burst = float(max(1, burst))
        self.tokens = self.burst
        self.max_wait = max_wait
        self.clock, self.sleep = clock, sleep
        self.last = clock()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        with self.lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1:
                self.tokens -= 1
                return
            wait = (1 - self.tokens) / self.rate
            if wait > self.max_wait:
                raise SafetyError("rate limit: too many actions (limit %d/min). Slow down: take a screenshot, "
                                  "think, then act. If you are stuck in a loop, stop and report."
                                  % round(self.rate * 60))
            self.sleep(wait)
            self.tokens = 0.0
            self.last = self.clock()


# --- secrets heuristics ---------------------------------------------------------------
#
# A heuristic, not a guarantee: it recognises well-known token formats, "label: value" credentials and
# long random-looking strings. An ordinary password typed on its own ("correcthorsebattery") cannot be
# told apart from normal text.

_PW_LABEL = r"(?:password|passwd|passphrase|passcode|pass|pwd|пароль)"
_CODE_LABEL = (r"(?:pin(?:\s*code)?|otp|totp|2fa|mfa|one[- ]time\s+(?:code|password)|verification\s+code|"
               r"security\s+code|auth(?:entication)?\s+code|cvv|cvc)")

_SECRET_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("API key (sk-...)", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Stripe key", re.compile(r"\b[rs]k_(?:live|test)_[0-9A-Za-z]{16,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("credential assignment", re.compile(
        r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*\S{6,}")),
    ("one-time code / PIN", re.compile(r"(?i)\b" + _CODE_LABEL + r"\b\s*(?:code\s*)?(?:is|:|=|-)?\s*\d[\d -]{2,8}\d\b")),
]
# "pass: Tr0ub4dor&3", "my password is Hunter2!" - the value must look like a password (a digit, a symbol
# or mixed case), so "the password is required" stays allowed.
_PW_VALUE = re.compile(r"(?i)(?<![\w-])" + _PW_LABEL + r"\b\s*(?:is\s*:?|:|=|-)\s*(\S{4,})")
_TOKENISH = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")


def _entropy(s: str) -> float:
    counts: Dict[str, int] = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def _passwordish(v: str) -> bool:
    return bool(re.search(r"\d", v) or re.search(r"[^\w\s]", v)
                or (re.search(r"[a-z]", v) and re.search(r"[A-Z]", v)))


def looks_secret(text: str) -> Optional[str]:
    """Return a reason if ``text`` probably contains a credential, else None.

    Heuristic only: it catches well-known token formats, labelled credentials ("password: ...",
    "pin 1234", "2fa code 123456") and long random-looking strings. It cannot recognise an
    ordinary password on its own; see SECURITY.md.
    """
    for name, pat in _SECRET_PATTERNS:
        if pat.search(text):
            return name
    for m in _PW_VALUE.finditer(text):
        if _passwordish(m.group(1)):
            return "labelled password"
    for m in _TOKENISH.finditer(text):
        s = m.group(0)
        classes = sum(bool(re.search(p, s)) for p in ("[a-z]", "[A-Z]", "[0-9]"))
        if classes >= 3 and _entropy(s) > 4.3:
            return "long random-looking token"
    return None


# Keyed per process and never written anywhere: the audit log can show that the same text was typed
# twice in one session, but a short password cannot be recovered from it by trying a dictionary.
_HASH_KEY = os.urandom(32)


def _subkey(domain: str) -> bytes:
    """A per-purpose key: HMAC(K, domain). Digests under different domains can never be confused with each other."""
    return hmac.new(_HASH_KEY, b"claude-arms/subkey/" + domain.encode("ascii"), hashlib.sha256).digest()


# not reachable through keyed_digest(): a different derivation label than the one used for its domains
_FINGERPRINT_KEY = hmac.new(_HASH_KEY, b"claude-arms/audit-fingerprint", hashlib.sha256).digest()


def text_fingerprint(text: str) -> str:
    """The audit log's short fingerprint of typed text (its own subkey: no other keyed digest of this process, such as
    an element id's hash, can be used to test guesses about text that was only logged as a fingerprint)."""
    return hmac.new(_FINGERPRINT_KEY, text.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()[:12]


def keyed_digest(domain: str, text: str) -> str:
    """HMAC-SHA256 hex of ``text`` under the per-process subkey of ``domain`` (see :func:`_subkey`)."""
    return hmac.new(_subkey(domain), text.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()


def redact_text(text: str, preview: bool = True) -> Dict:
    """What the audit log keeps of typed text: length, a keyed fingerprint, and (world only) a preview."""
    reason = looks_secret(text)
    out: Dict = {"chars": len(text), "hmac_12": text_fingerprint(text)}
    if reason:
        out["redacted"] = reason
    elif preview:
        out["preview"] = text[:48] + ("..." if len(text) > 48 else "")
    return out


def secret_guard(text: str, allow: bool) -> None:
    if allow:
        return
    reason = looks_secret(text)
    if reason:
        raise SafetyError(
            "refused to type text that looks like a secret (%s). Never paste credentials into GUIs on your own; "
            "ask the user to type it themselves. (The user can disable this check with ARMS_ALLOW_SECRETS=1.)"
            % reason)


# --- host denylist (the user's real desktop only; the sandbox may do what it wants) ---------

SHELL_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})

_FAMILY = {"lctrl": "ctrl", "rctrl": "ctrl", "lalt": "alt", "ralt": "alt", "altgr": "alt",
           "lshift": "shift", "rshift": "shift", "rwin": "win", "decimal": "delete"}

_ASK_USER = " Ask the user to do it themselves if it is really needed."


def _family(names: Iterable[str]) -> frozenset:
    return frozenset(_FAMILY.get(n, n) for n in names)


_DENIED_COMBOS = [
    (frozenset({"win", "l"}), "win+l locks the computer"),
    (frozenset({"win", "x"}), "win+x opens the power-user menu (shut down / sign out)"),
    (frozenset({"ctrl", "alt", "delete"}), "ctrl+alt+delete opens the security screen (lock / sign out / "
                                           "shut down)"),
]

# What key presses type (US layout), so commands and secrets spelled out key by key are checked like
# typed text: "s h u t d o w n space slash s enter", "shift+s ...", numpad keys.
_SPELL = {"space": " ", "slash": "/", "minus": "-", "period": ".", "comma": ",", "enter": "\n", "tab": "\t",
          "backslash": "\\", "semicolon": ";", "equals": "=", "plus": "=", "quote": "'", "backquote": "`",
          "bracketleft": "[", "bracketright": "]",
          "multiply": "*", "add": "+", "subtract": "-", "decimal": ".", "divide": "/"}
_SPELL.update({"numpad%d" % _i: str(_i) for _i in range(10)})
_SHIFTED = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
            "minus": "_", "equals": "+", "plus": "+", "semicolon": ":", "quote": '"', "comma": "<",
            "period": ">", "slash": "?", "backslash": "|", "backquote": "~", "bracketleft": "{",
            "bracketright": "}"}
_SHIFT_KEYS = frozenset({"shift", "lshift", "rshift"})
_OTHER_MODS = frozenset({"ctrl", "lctrl", "rctrl", "alt", "lalt", "ralt", "altgr", "win", "rwin"})


# Put into the spelled text where a key could have moved the caret or edited text in a way that is not
# modelled (home, arrows, insert, ctrl+backspace, any ctrl/alt/win shortcut) and where a click may have moved the
# caret. Text around it may be in any order on screen, so check_host_text then also looks for the parts of a
# command in any order, inserted into or overwriting each other.
EDIT_MARK = "\x00"
# One character deleted at a place that is not known: backspace right after a mark, or the delete key.
DEL_MARK = "\x01"
# Backspace went past the start of the remembered text (HostTypingTail keeps only the last SIZE characters): text
# that was dropped from memory is being deleted, so whatever follows may complete a command typed long ago.
# Sticky: backspace never removes it.
CUT_MARK = "\x02"
# Completion (tab, shift+tab, ctrl+space): the program may have put any text here, so it is an edit mark too; the
# word right before it must not be the start of a power command name ("Stop-Comp" + tab, "shutd" + tab).
COMPLETE_MARK = "\x03"
_MARKS = EDIT_MARK + DEL_MARK + CUT_MARK + COMPLETE_MARK
_MARK_RUN = re.compile("[\x00-\x03]+")
_COMPLETE_COMBOS = (frozenset({"tab"}), frozenset({"shift", "tab"}), frozenset({"ctrl", "space"}))


def spell_keys(combos: Sequence[Sequence[str]], prefix: str = "", mark_edits: bool = False,
               cut: bool = False) -> str:
    """``prefix`` followed by the text that pressing ``combos`` types (US layout), for the checks.

    Single keys and shift+key produce characters, backspace deletes one, shortcuts with ctrl/alt/win
    type nothing. A heuristic: other layouts (AltGr), IMEs and dead keys are not modelled. With
    ``mark_edits`` every key that types nothing adds :data:`EDIT_MARK`; backspace right after a mark and the
    delete key add :data:`DEL_MARK` (an unknown character was deleted), and backspace past the start of
    ``prefix`` adds :data:`CUT_MARK` when ``cut`` says the prefix is only the end of a longer text; tab, shift+tab
    and ctrl+space (completion) add :data:`COMPLETE_MARK`.
    """
    out = list(prefix)
    mark = [EDIT_MARK] if mark_edits else []
    for combo in combos:
        names = list(combo)
        if mark_edits and _family(names) in _COMPLETE_COMBOS:
            out.append(COMPLETE_MARK)
            continue
        if any(n in _OTHER_MODS for n in names):
            out += mark
            continue
        shift = any(n in _SHIFT_KEYS for n in names)
        rest = [n for n in names if n not in _SHIFT_KEYS]
        if len(rest) != 1:
            out += mark
            continue
        k = rest[0]
        if k == "backspace":
            if not mark_edits:
                if out:
                    out.pop()
            elif out and out[-1] not in _MARKS:
                out.pop()
            elif out and out[-1] == CUT_MARK:
                pass  # deleting more of the forgotten text
            elif out:
                out.append(DEL_MARK)  # the caret is somewhere unknown: an unknown character goes
            elif cut:
                out.append(CUT_MARK)
        elif k == "delete" and mark_edits:
            out.append(DEL_MARK)
        elif len(k) == 1 and k.isalpha():
            out.append(k.upper() if shift else k)
        elif shift and k in _SHIFTED:
            out.append(_SHIFTED[k])
        elif k in _SPELL:
            out.append(_SPELL[k])
        elif len(k) == 1:
            out.append(k)
        else:
            out += mark
    return "".join(out)


def has_alt_f4(combos: Sequence[Sequence[str]]) -> bool:
    return any({"alt", "f4"} <= _family(c) for c in combos)


def check_host_combos(combos: Sequence[Sequence[str]], foreground_class: Optional[str]) -> None:
    """Refuse key combos that lock, sign out of or shut down the user's real computer.

    ``foreground_class`` is the window class of the foreground window, or None if unknown.
    alt+f4 is allowed only as the first (and only) alt+f4 of the call while a known, non-shell
    window is in front: alt+f4 on the desktop or taskbar opens the shut-down dialog. The caller
    checks again right before sending (the foreground can change while the rate limiter waits).
    """
    alt_f4 = 0
    for i, combo in enumerate(combos):
        fam = _family(combo)
        for keys, why in _DENIED_COMBOS:
            if keys <= fam:
                raise SafetyError("refused on the user's real desktop: %s." % why + _ASK_USER)
        if {"alt", "f4"} <= fam:
            alt_f4 += 1
            if foreground_class is None or foreground_class in SHELL_CLASSES:
                raise SafetyError("refused on the user's real desktop: alt+f4 with %s in front opens the shut-down "
                                  "dialog. Close a specific app by focusing it first (focus_window), then send "
                                  "alt+f4 on its own." % ("the desktop/taskbar" if foreground_class else
                                                          "an unknown window"))
            if i > 0 or alt_f4 > 1:
                raise SafetyError("refused on the user's real desktop: send alt+f4 on its own, as the first key of "
                                  "a call - after other keys (or a first alt+f4) the desktop may be in front and "
                                  "alt+f4 would open the shut-down dialog.")


def check_host_keys(combos: Sequence[Sequence[str]], foreground_class: Optional[str]) -> None:
    """:func:`check_host_combos` plus the typed-command check on keys spelled out one by one."""
    check_host_combos(combos, foreground_class)
    spelled = spell_keys(combos, mark_edits=True)
    if spelled:
        check_host_text(spelled)


# --- host shells and launchers: the primary rule -------------------------------------------------
#
# Whatever reaches a command shell or launcher on the real desktop runs as the user, and no string check can tell
# every command that shuts down, wipes or leaks something. So on the host, keyboard input is refused while one of
# them is in front (unless the user set ARMS_ALLOW_HOST_SHELL=1). The foreground window is identified at the
# moment of each input call and again before every combo / text chunk (backends call the abort check), by its
# program (GetWindowThreadProcessId + QueryFullProcessImageNameW), its class and, for dialogs, its structure.

# Known programs only: a list can never be complete, so other launchers stay a residual risk (SECURITY.md).
SHELL_PROCESSES = frozenset({
    # shells, consoles and terminals
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "windowsterminal.exe", "wt.exe",
    "openconsole.exe", "conhost.exe", "bash.exe", "sh.exe", "zsh.exe", "fish.exe", "nu.exe", "git-bash.exe",
    "wsl.exe", "wslhost.exe", "ubuntu.exe", "debian.exe", "kali.exe", "mintty.exe", "alacritty.exe",
    "wezterm.exe", "wezterm-gui.exe", "putty.exe", "kitty.exe", "conemu.exe", "conemu64.exe", "cmder.exe",
    "hyper.exe", "tabby.exe", "warp.exe", "mobaxterm.exe", "fluentterminal.app.exe",
    # WSLg: Linux GUI apps (terminals among them) are RAIL windows of the Remote Desktop client
    "msrdc.exe",
    # launchers: Task Manager (Run new task), MMC consoles, Start / search, PowerToys Run / Command Palette and
    # other keystroke launchers
    "taskmgr.exe", "mmc.exe", "searchhost.exe", "searchapp.exe", "searchui.exe", "startmenuexperiencehost.exe",
    "powertoys.powerlauncher.exe", "microsoft.cmdpal.ui.exe", "flow.launcher.exe", "keypirinha.exe",
    "keypirinha-x64.exe", "wox.exe", "fluentsearch.exe", "raycast.exe", "listary.exe", "ueli.exe",
    # Total Commander: keys typed in its file panels go to its command line
    "totalcmd.exe", "totalcmd64.exe",
    # Registry Editor: Run / RunOnce keys, file associations and debugger entries make commands run
    "regedit.exe", "regedt32.exe",
})
# Window classes of console / terminal windows, whatever process owns them (RAIL_WINDOW: WSLg).
SHELL_WINDOW_CLASSES = frozenset({"consolewindowclass", "cascadia_hosting_window_class", "pseudoconsolewindow",
                                  "mintty", "virtualconsoleclass", "putty", "kitty", "rail_window"})
# Python interpreters: IDLE (python -m idlelib, idle.pyw) is a Python shell in a Tk window.
_PYTHON = re.compile(r"(?i)^pythonw?(?:\d+(?:\.\d+)*)?(?:_d)?\.exe$")
_IDLE_TITLE = re.compile(r"(?i)^(?:idle shell|python [\d.]+ shell)\b")
# The Run dialog (win+r, Task Manager's "Run new task", rundll32 shell32.dll,#61) is a #32770 dialog whose "Open:"
# box is a combo box with control id 12298 (its Browse button has id 12288); its title is localised, so the
# structure decides (titles are a fallback).
RUN_DIALOG_HOSTS = frozenset({"explorer.exe", "taskmgr.exe", "rundll32.exe"})
RUN_DIALOG_OPEN_ID = 12298
RUN_DIALOG_BROWSE_ID = 12288
RUN_DIALOG_TITLES = frozenset({"run", "create new task", "выполнить", "создать задачу", "ausführen",
                               "neuen task erstellen", "exécuter", "créer une tâche", "ejecutar", "esegui"})
_RUN_DIALOG_COMMAND = re.compile(r"(?i)shell32(?:\.dll)?\W*,\W*(?:#61|runfiledlg)\b")
# The Create Shortcut wizard (Explorer: New > Shortcut = rundll32 appwiz.cpl,NewLinkHere): its first page is a
# command line that a double-click on the new shortcut then runs.
_CREATE_SHORTCUT_COMMAND = re.compile(r"(?i)\bnewlinkhere\b")
CREATE_SHORTCUT_TITLES = frozenset({"create shortcut", "создать ярлык", "verknüpfung erstellen", "créer un raccourci",
                                    "crear acceso directo", "crea collegamento"})
# File Explorer's address bar runs what is typed into it (cmd, shutdown /s ...); so does the address bar of the
# common file dialogs. Classes seen in the focus chain (focused control up to the window):
EXPLORER_ADDRESS_CLASSES = frozenset({"address band root", "breadcrumb parent"})
# Windows 11 File Explorer: address bar and search box are one XAML island - not distinguishable.
EXPLORER_XAML_CLASSES = frozenset({"microsoft.ui.content.desktopchildsitebridge",
                                   "windows.ui.input.inputsite.windowclass",
                                   "windows.ui.composition.desktopwindowcontentbridge"})
# In File Explorer keyboard input is allowed only with the focus in one of these: the file list (and its rename box),
# the folder tree, the Windows 10 search box.
EXPLORER_SAFE_FOCUS = frozenset({"shelldll_defview", "systreeview32", "namespacetreecontrol",
                                 "searcheditboxwrapperclass"})
# The taskbar, the desktop and the task switcher take keys too: type-ahead there opens Start search or starts the
# selected desktop icon, so keyboard input is refused while one of them is in front (Start / search are refused by
# program, SearchHost.exe / StartMenuExperienceHost.exe).
KEYBOARD_ONLY_CLASSES = {"shell_traywnd": "the taskbar", "shell_secondarytraywnd": "the taskbar",
                         "progman": "the desktop", "workerw": "the desktop",
                         "multitaskingviewframe": "the task switcher", "foregroundstaging": "the task switcher",
                         "xamlexplorerhostislandwindow": "the task switcher / Snap layouts",
                         "notifyiconoverflowwindow": "the notification-area overflow",
                         "toplevelwindowforoverflowxamlisland": "the notification-area overflow"}
# Children that make a #32770 dialog a common file dialog (Open / Save As / Browse).
FILE_DIALOG_MARKERS = frozenset({"shelldll_defview", "duiviewwndclassname", "address band root", "breadcrumb parent"})
# The file name box a backend found (``filename_id``, see backends.win32.windows._file_name_box): the Edit 1001 in a
# ComboBox is the Vista-style Save As (IFileSaveDialog), 1152 the pre-Explorer dialog; the ComboBoxEx32 1148 belongs
# to the Vista-style Open dialog (IFileOpenDialog, with a DirectUI view: DUIViewWndClassName) and to old-style
# (hooked / templated) Open *and* Save As dialogs, which have the same controls - their OK button (id 1) tells them
# apart. An Open dialog only hands a path to its program (an editor, an upload), so the file-name rule leaves it alone
# except for the rename box of its file list.
SAVE_NAME_IDS = (1001, 1152)
OPEN_NAME_ID = 1148
OPEN_BUTTON_TEXTS = frozenset({"open", "открыть", "öffnen", "ouvrir", "abrir", "apri", "openen", "otwórz", "otevřít",
                               "відкрити", "aç", "megnyitás", "öppna", "åbn", "åpne", "avaa", "άνοιγμα", "開く",
                               "打开", "開啟", "열기"})
# The focus in one of these: a search box (File Explorer on Windows 10, file dialogs) - typing there only searches.
SEARCH_BOX_CLASSES = frozenset({"searcheditboxwrapperclass", "search box", "universalsearchband"})
# "Write it, then start it": a script / program / shortcut file saved from an editor (Save As x.bat) or made by
# renaming is started with a double-click or Enter later, which would get around the shell rule. So on the host no
# such file name may be typed into a file dialog or File Explorer, and a file name box that shows one takes no
# Enter / clicks until it is changed.
SCRIPT_EXTENSIONS = ("bat", "cmd", "ps1", "psm1", "vbs", "vbe", "js", "jse", "wsf", "wsh", "hta", "lnk", "reg", "scr",
                     "msc", "com", "exe", "pif", "cpl", "msi", "appref-ms",
                     # Python (py.exe / pythonw.exe run them on a double-click), Internet shortcuts (URL=file:///...cmd),
                     # PowerShell consoles, patches, ClickOnce, settings shortcuts, Java archives
                     "py", "pyw", "pyz", "pyzw", "url", "website", "psc1", "msp", "application", "settingcontent-ms",
                     "jar")
# Besides the fixed list: every extension in the machine's PATHEXT, and every extension whose handler (what a
# double-click runs, AssocQueryStringW) is an interpreter or launcher - or the file itself ("%1").
_INTERPRETER = re.compile(
    r"(?i)^(?:pythonw?[\d.]*(?:_d)?|pyw?|powershell(?:_ise)?|pwsh|cmd|command|wscript|cscript|mshta|rundll32|"
    r"regsvr32|msiexec|javaw?|node|w?perl|rubyw?|php(?:-win)?|bash|sh|wsl|hh|msdt|mmc|regedit|regedt32|control|"
    r"autohotkey\w*|autoit3\w*|deno|bun|msbuild|installutil|regasm|regsvcs|cmstp|conhost|wt|tclsh[\d.]*|"
    r"wish[\d.]*|lua[\d.]*|forfiles|pcalua|dotnet)$")
_HANDLER_EXE = re.compile(r"(?i)([^\\/\"]+?)\.(?:exe|com)(?=[\"\s,]|$)")
_SELF_RUN = re.compile(r"^\s*\"?%1\"?(?:\s|$)")  # "%1" %*: the file runs itself (.exe, .bat ...)
# rundll32 handlers that only open one of Windows' own viewers or a wizard the user clicks through - not code the file
# brings along: DLL file name -> entry points. An extension whose handler is one of them (rundll32 <dll>,<entry> %1,
# nothing else on the command line, the DLL named bare or in System32 / SysWOW64 / Windows Photo Viewer's folder)
# does not count for that handler; any other rundll32 handler still does (shell32.dll,Control_RunDLL loads a .cpl,
# dfshim.dll starts ClickOnce apps, ieframe.dll,OpenURL follows an Internet shortcut ...).
RUNDLL32_VIEWERS = {
    "photoviewer.dll": frozenset({"imageview_fullscreen"}),  # Windows Photo Viewer (.png .jpg .tif ... if chosen)
    "shimgvw.dll": frozenset({"imageview_fullscreen"}),  # Windows Picture and Fax Viewer (older Windows)
    "cryptext.dll": frozenset({  # the certificate viewer / import wizard (.cer .crt .der .pfx .p12 .p7b .sst .crl .cat)
        "cryptextopencer", "cryptextopencat", "cryptextopencrl", "cryptextopenctl", "cryptextopenpkcs7",
        "cryptextopenp7r", "cryptextopenp10", "cryptextopenstr", "cryptextaddpfx", "cryptextaddcer", "cryptextaddcrl",
        "cryptextaddctl", "cryptextaddp7r", "cryptextaddspc"}),
    "themecpl.dll": frozenset({"openthemeaction"}),  # the theme switcher (.theme .themepack .deskthemepack)
    "themeui.dll": frozenset({"openthemeaction"}),  # the same on older Windows
}
# What follows "rundll32.exe" in a handler command line: <dll>,<entry> and the file (%1 / %L), nothing more.
_RUNDLL32_CALL = re.compile(r'^"?\s+"?([^",]+?)"?\s*,\s*([A-Za-z_]\w*)\s+"?%[1lL]"?\s*$')
_RUNDLL32_VIEWER_DIR = re.compile(
    r"(?i)^(?:(?:[a-z]:\\windows|%systemroot%|%windir%)\\(?:system32|syswow64)|"
    r"(?:[a-z]:\\program files(?: \(x86\))?|%programfiles(?:\(x86\))?%|%programw6432%)\\windows photo viewer)$")


def rundll32_viewer(rest: str) -> bool:
    """Whether ``rest`` - what follows ``rundll32.exe`` in a handler command line - calls one of
    :data:`RUNDLL32_VIEWERS` on the file and nothing else."""
    m = _RUNDLL32_CALL.match(rest or "")
    if not m:
        return False
    path = re.sub(r"[\\/]+", lambda _: "\\", m.group(1).strip())
    folder, _, dll = path.rpartition("\\")
    if m.group(2).lower() not in RUNDLL32_VIEWERS.get(dll.lower(), ()):
        return False
    return not folder or bool(_RUNDLL32_VIEWER_DIR.match(folder))


class ExecutableExtensions:
    """Which file name extensions make a file that runs code when it is opened (for the host file-name rule).

    An extension counts if it is in :data:`SCRIPT_EXTENSIONS`, in the machine PATHEXT (read from the registry, not
    from the server's environment) or if its handler is an interpreter / launcher (:data:`_INTERPRETER`) or the file
    itself. ``pathext`` and ``handlers`` are the OS lookups (:mod:`claude_arms._exts_win32` by default; tests pass
    fakes); answers are cached for the life of the process.
    """

    MAX_CACHE = 4096

    def __init__(self, pathext: Optional[Callable[[], Iterable[str]]] = None,
                 handlers: Optional[Callable[[str], Iterable[str]]] = None) -> None:
        self._pathext_fn = pathext
        self._handlers_fn = handlers
        self._pathext: Optional[frozenset] = None
        self._cache: Dict[str, Optional[str]] = {}
        self._lock = threading.Lock()

    def _os(self):
        from . import _exts_win32
        return _exts_win32

    def pathext(self) -> frozenset:
        if self._pathext is None:
            try:
                raw = list((self._pathext_fn or self._os().pathext)())
            except Exception:
                raw = []
            self._pathext = frozenset(str(e).strip().lstrip(".").lower() for e in raw if str(e).strip(" ."))
        return self._pathext

    def _handler_reason(self, ext: str) -> Optional[str]:
        try:
            found = [str(h) for h in (self._handlers_fn or self._os().handlers)(ext) or ()]
        except Exception:
            return None
        for h in found:
            if _SELF_RUN.match(h):
                return "the file runs itself"
            for m in _HANDLER_EXE.finditer(h):
                name = m.group(1).strip().lower()
                if name == "rundll32" and rundll32_viewer(h[m.end():]):
                    continue
                if _INTERPRETER.match(name):
                    return "opened by %s" % name
        return None

    def reason(self, ext: str) -> Optional[str]:
        """Why ``ext`` (with or without the dot) is a script / program extension, else None."""
        e = ext.strip().lstrip(".").lower()
        if not e:
            return None
        if e in SCRIPT_EXTENSIONS:
            return "a script / program extension"
        if e in self.pathext():
            return "in PATHEXT"
        with self._lock:
            if e in self._cache:
                return self._cache[e]
        r = self._handler_reason(e)
        with self._lock:
            if len(self._cache) >= self.MAX_CACHE:
                self._cache.clear()
            self._cache[e] = r
        return r


EXECUTABLES = ExecutableExtensions()


def set_extension_lookups(pathext: Optional[Callable[[], Iterable[str]]] = None,
                          handlers: Optional[Callable[[str], Iterable[str]]] = None) -> ExecutableExtensions:
    """Replace the OS lookups (tests); returns the previous :data:`EXECUTABLES`."""
    global EXECUTABLES
    old = EXECUTABLES
    EXECUTABLES = ExecutableExtensions(pathext, handlers)
    return old


# The extension must end the name: Windows drops trailing dots and spaces ("x.bat. " is x.bat); a quote, a path or
# stream separator, or another name in a list may follow. Every such extension is a candidate; EXECUTABLES decides.
_NAME_EXT = re.compile(r"\.([A-Za-z0-9][A-Za-z0-9_-]{0,31})(?=[.\s]*(?:$|[\"'<>|:;,*?/\\]))")


def _script_matches(text: str):
    for m in _NAME_EXT.finditer(text or ""):
        if EXECUTABLES.reason(m.group(1)):
            yield m
# Keys that only edit a file name box (allowed while it shows a script name, so it can be fixed).
_NAME_EDIT_KEYS = frozenset({"backspace", "delete", "left", "right", "home", "end"})
_NAME_EDIT_COMBOS = (frozenset({"ctrl", "a"}), frozenset({"ctrl", "z"}), frozenset({"esc"}))
_EXPLORER_ADDRESS_KEYS = (frozenset({"alt", "d"}), frozenset({"ctrl", "l"}), frozenset({"f4"}))
# F6 cycles the focus between the panes of File Explorer / a file dialog - into the address bar too: allowed there only
# as the last key of a call (the next call is checked against the new focus). Tab cycling is caught by the check
# before every combo.
_FOCUS_CYCLE_KEYS = ("f6",)
# Keys that bring another window to the front or open a launcher: on the host they must be the last key of a
# press_keys call, so the next call is checked against the window they bring up.
_SWITCH_COMBOS = (frozenset({"alt", "tab"}), frozenset({"alt", "esc"}), frozenset({"ctrl", "esc"}),
                  frozenset({"ctrl", "shift", "esc"}))
# Keys that only leave a shell window (allowed while one is in front).
_LEAVE_COMBOS = (frozenset({"alt", "tab"}), frozenset({"alt", "shift", "tab"}), frozenset({"alt", "esc"}),
                 frozenset({"win", "d"}), frozenset({"win", "tab"}), frozenset({"esc"}))
_LAUNCHER_COMBOS = ((frozenset({"win", "r"}), "win+r opens the Run dialog, a command launcher"),)

HOST_SHELL_HINT = (
    " Command shells, terminals and launchers (cmd, PowerShell, Windows Terminal, WSL, the Run dialog, Task Manager, "
    "MMC, Start/search) are off-limits on the user's real desktop by default - no keyboard input, clicks or drags "
    "there, and focus_window does not bring them up: whatever reaches them runs as the user. Do not work around "
    "this (no scripts written elsewhere and started, no other launchers). Do shell work in the parallel world "
    "(world_start), or ask the user to run the command themselves. Only the user can lift this, by starting Claude "
    "Code with ARMS_ALLOW_HOST_SHELL=1 (dangerous).")


def _proc(info: Dict) -> str:
    return str(info.get("process") or "").strip().lower()


def wants_command_line(process: str) -> bool:
    """Whether the backend should read the command line of ``process`` for :func:`shell_window` (rundll32 hosts
    the Run dialog and the Create Shortcut wizard, Python runs IDLE)."""
    p = str(process or "").strip().lower()
    return p == "rundll32.exe" or bool(_PYTHON.match(p))


def _control_ids(info: Dict) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for c in info.get("controls") or ():
        try:
            out.setdefault(int(c[1]), str(c[0]).lower())
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _run_dialog(info: Dict, proc: str, cls: str, cmd: str, title: str) -> Optional[str]:
    if proc == "rundll32.exe" and _RUN_DIALOG_COMMAND.search(cmd):
        return "the Run dialog (rundll32 shell32.dll,#61)"
    if cls != "#32770":
        return None
    ids = _control_ids(info)
    if ids.get(RUN_DIALOG_OPEN_ID) == "combobox" and (proc in RUN_DIALOG_HOSTS or
                                                     ids.get(RUN_DIALOG_BROWSE_ID) == "button"):
        return "the Run dialog (a dialog with the Run 'Open:' box, control %d)" % RUN_DIALOG_OPEN_ID
    if title in RUN_DIALOG_TITLES:
        return "the Run dialog (by its title %r)" % title
    return None


def shell_window(info: Optional[Dict]) -> Optional[str]:
    """What makes the window ``info`` describes a shell or launcher (a short label saying what was detected), else
    None.

    ``info`` comes from :meth:`Backend.foreground_info` / :meth:`Backend.window_info_at`: ``process`` (image name),
    ``class``, ``title`` and, where the backend looked, ``children`` / ``controls`` (classes and [class, id] of a
    dialog's controls), ``cmdline`` (rundll32 / Python; None if unreadable) and ``focus`` (classes from the focused
    control up to the window). None or a window whose program cannot be identified counts as unknown and is refused
    by the callers.
    """
    if not info:
        return None
    proc, cls = _proc(info), str(info.get("class") or "").lower()
    title = str(info.get("title") or "").strip().lower().rstrip(".:")
    cmdline = info.get("cmdline")
    cmd = str(cmdline or "").lower()
    if proc in SHELL_PROCESSES:
        return proc
    if cls in SHELL_WINDOW_CLASSES:
        return "a console window (%s)" % (proc or cls)
    if _PYTHON.match(proc):
        if "idlelib" in cmd or _IDLE_TITLE.match(title):
            return "IDLE, the Python shell (%s)" % proc
        if "cmdline" in info and cmdline is None and cls == "tktoplevel":
            return "a Tk window of %s whose command line cannot be read (it may be IDLE, the Python shell)" % proc
    if (proc == "rundll32.exe" and _CREATE_SHORTCUT_COMMAND.search(cmd)) or title in CREATE_SHORTCUT_TITLES:
        return "the Create Shortcut wizard (its first page is a command line)"
    return _run_dialog(info, proc, cls, cmd, title)


def _lower(items) -> List[str]:
    return [str(c).lower() for c in items or ()]


def file_dialog(info: Optional[Dict]) -> bool:
    """A common file dialog (Open / Save As / Browse, any program): a #32770 dialog with a shell view or an
    address bar in it."""
    if not info or str(info.get("class") or "").lower() != "#32770":
        return False
    return any(c in FILE_DIALOG_MARKERS for c in _lower(info.get("children")))


def explorer_window(info: Optional[Dict]) -> bool:
    return bool(info) and _proc(info) == "explorer.exe" and str(info.get("class") or "").lower() == "cabinetwclass"


def keyboard_window(info: Optional[Dict]) -> Optional[str]:
    """Where the mouse may go but the keyboard may not (a label), else None: the taskbar, the desktop and the task
    switcher (:data:`KEYBOARD_ONLY_CLASSES`), the address bar of File Explorer or of
    a file dialog (it runs what is typed into it), and File Explorer whenever its focus is not in a control known to
    be harmless (file list, folder tree, Windows 10 search box) - on Windows 11 the address bar and the search box
    are one XAML island that cannot be told apart."""
    if not info:
        return None
    cls = str(info.get("class") or "").lower()
    if cls in KEYBOARD_ONLY_CLASSES:
        return "%s (keys typed there open Start search or start the selected icon)" % KEYBOARD_ONLY_CLASSES[cls]
    focus = _lower(info.get("focus"))
    if any(c in EXPLORER_ADDRESS_CLASSES for c in focus) and (_proc(info) == "explorer.exe" or file_dialog(info)):
        return "the address bar of %s (it runs what is typed into it)" % (
            "a file dialog" if file_dialog(info) else "File Explorer")
    if explorer_window(info):
        if any(c in EXPLORER_XAML_CLASSES for c in focus):
            return ("File Explorer with the focus in its address / search bar (on Windows 11 the two cannot be told "
                    "apart, and the address bar runs what is typed into it)")
        if not any(c in EXPLORER_SAFE_FOCUS for c in focus):
            return ("File Explorer with the focus outside its file list, folder tree and search box (it may be the "
                    "address bar, which runs what is typed into it)")
    return None


def script_name(text: str) -> Optional[str]:
    """The script / program / shortcut extension that ends a file name in ``text`` (".bat"), else None."""
    m = next(_script_matches(text), None)
    return m.group(0).lower() if m else None


def _button_word(text: Any) -> str:
    """A button label without its accelerator ("&Open", "Открыть(&O)", "Open...") in lower case."""
    t = re.sub(r"\(&.\)", "", str(text or "")).replace("&", "")
    return t.strip().rstrip(".…").strip().lower()


def open_dialog(info: Optional[Dict]) -> bool:
    """An Open-type common file dialog: its file name box is the 1148 box and it is the Vista-style Open dialog (a
    DirectUI view) or an old-style one whose OK button says Open (:data:`OPEN_BUTTON_TEXTS`)."""
    if not file_dialog(info) or info.get("filename_id") != OPEN_NAME_ID:  # type: ignore[union-attr]
        return False
    if "duiviewwndclassname" in _lower(info.get("children")):  # type: ignore[union-attr]
        return True
    return _button_word(info.get("ok_text")) in OPEN_BUTTON_TEXTS  # type: ignore[union-attr]


def save_dialog(info: Optional[Dict]) -> bool:
    """A common file dialog that is not an Open dialog: Save As (name box: the Edit 1001 in a ComboBox, or 1152),
    an old-style dialog whose OK button does not say Open, or one whose name box was not found - unknown counts as
    Save."""
    return file_dialog(info) and not open_dialog(info)


def rename_box(info: Optional[Dict]) -> bool:
    """The focus is in the rename box of a file list (an Edit inside SHELLDLL_DefView) of File Explorer or of a file
    dialog."""
    focus = _lower((info or {}).get("focus"))
    return (bool(focus) and focus[0] == "edit" and "shelldll_defview" in focus
            and (file_dialog(info) or explorer_window(info)))


def _in_search_box(info: Optional[Dict]) -> bool:
    return any(c in SEARCH_BOX_CLASSES for c in _lower((info or {}).get("focus")))


def file_name_window(info: Optional[Dict]) -> Optional[str]:
    """Where typed text can become a file name (a label): a Save dialog, the rename box of a file list (File Explorer
    or any file dialog), and File Explorer anywhere else but its search box (type-ahead selection followed by
    Enter). Not an Open dialog outside its rename box (it only hands a path to its program) and not a search box."""
    if _in_search_box(info):
        return None
    if file_dialog(info):
        return "a file dialog" if save_dialog(info) or rename_box(info) else None
    if explorer_window(info):
        return "File Explorer"
    return None


def confirm_of_save(info: Optional[Dict]) -> Optional[Dict]:
    """The Save dialog that owns the dialog ``info`` (a #32770 that is not a file dialog: the "Confirm Save As - x
    already exists. Do you want to replace it?" prompt) - ``owner`` from the backend - else None."""
    if not info or _cls(info) != "#32770" or file_dialog(info):
        return None
    owner = info.get("owner")
    return owner if isinstance(owner, dict) and save_dialog(owner) else None


# With file name extensions hidden (Windows' default, HideFileExt=1 - and always for shortcuts: .lnk .url .pif
# .website) a Save dialog's name box shows "run" when run.bat is selected in its file list, and Save overwrites run.bat.
# So for a Save dialog the backend also reports the folder it shows (``folder``: an existing local folder read from
# the address bar - a path, or a known folder's name such as "Downloads" -, None if it cannot be read; then
# ``address``: the address bar's text, None if unreadable), ``hide_ext`` (HideFileExt; None: unknown) and the names
# of the files ``<name>.*`` in that folder (``named_files``: one directory query; None if they could not be listed). A
# name box
# whose name is such a file with a script / program extension counts as showing that file's name; a bare name (no
# extension) whose folder could not be looked into fails closed. Keys absent: the backend did not look (other
# platforms, fakes) - nothing changes.
_NOT_A_NAME = re.compile(r"[*?<>|\"]")
ALWAYS_HIDDEN_EXTENSIONS = ("lnk", "url", "pif", "website")


def name_box_name(text: Any) -> Optional[str]:
    """The name a Save dialog would save under for its name box text ``text``: without surrounding spaces and quotes
    and without trailing dots / spaces (Windows drops them); may hold a path. None if it is empty, not text, or holds
    wildcards (a filter, not a name)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    if len(t) >= 2 and t[0] == t[-1] == '"':
        t = t[1:-1].strip()
    t = t.rstrip(". ")
    if not t or _NOT_A_NAME.search(t):
        return None
    return t


class DiskName(str):
    """The name of the file a Save dialog's name box stands for, when the box shows it without its extension
    (``shown``: what the box shows)."""
    shown = ""


def _bare(name: str) -> bool:
    base = re.split(r"[\\/]", name)[-1]
    return "." not in base.lstrip(".")


def disk_name(info: Optional[Dict], text: Any) -> Any:
    """For the name box text ``text`` of the Save dialog ``info``: a :class:`DiskName` if a file ``<name>.<ext>`` with
    a script / program extension (:data:`EXECUTABLES`) is in the dialog's folder, :data:`_HIDDEN_UNSURE` if the name is
    bare and the folder could not be looked into, else None."""
    if not info or "named_files" not in info:
        return None
    name = name_box_name(text)
    if name is None or script_name(name):
        return None
    base = re.split(r"[\\/]", name)[-1]
    files = info.get("named_files")
    if isinstance(files, (list, tuple)):
        stem = base.lower() + "."
        for f in files:
            f = str(f)
            ext = f[len(stem):]
            if f.lower().startswith(stem) and ext and "." not in ext and EXECUTABLES.reason(ext):
                out = DiskName(f)
                out.shown = str(text)
                return out
        return None
    return _HIDDEN_UNSURE if _bare(name) else None


def _save_name_field(info: Dict) -> Any:
    if "filename" not in info:
        return _NO_NAME_BOX  # a Save dialog whose name box was not found: it might show anything (fail closed)
    text = info.get("filename")
    hidden = disk_name(info, text)
    return text if hidden is None else hidden


def _name_fields(info: Optional[Dict]) -> List[Any]:
    """The boxes whose text would become a file name: the file name box of a Save dialog (whatever has the focus),
    a focused rename box, and the name box of the Save dialog that owns a confirmation prompt in front (its Yes saves
    under that name)."""
    out: List[Any] = []
    if not info:
        return out
    if save_dialog(info):
        out.append(_save_name_field(info))
    if rename_box(info) and "focus_text" in info:
        out.append(info.get("focus_text"))
    owner = confirm_of_save(info)
    if owner is not None:
        out.append(_save_name_field(owner))
    return out


# What _script_field returns for a name box whose text cannot be read (WM_GETTEXT timed out: the dialog hangs, or
# failed) or that was not found in a Save dialog (a dialog laid out differently): it might show a script name, so it is
# treated like one - fail closed.
UNREADABLE_FIELD = "\x00(unreadable)"
MISSING_FIELD = "\x00(not found)"
HIDDEN_EXT_FIELD = "\x00(bare name, folder unknown)"
_NO_NAME_BOX = object()
_HIDDEN_UNSURE = object()


def _script_field(info: Optional[Dict]) -> Optional[str]:
    """The text of the file name box of a Save dialog / of a focused rename box if it shows a script name (a
    :class:`DiskName` if it shows one without its extension), :data:`UNREADABLE_FIELD` if one of them cannot be read,
    :data:`MISSING_FIELD` if a Save dialog's name box was not found, :data:`HIDDEN_EXT_FIELD` if it shows a bare name
    and its folder could not be looked into, else None."""
    unreadable = missing = unsure = False
    for v in _name_fields(info):
        if isinstance(v, str):
            if script_name(v):
                return v
        elif v is _NO_NAME_BOX:
            missing = True
        elif v is _HIDDEN_UNSURE:
            unsure = True
        else:
            unreadable = True
    return (UNREADABLE_FIELD if unreadable else MISSING_FIELD if missing else HIDDEN_EXT_FIELD if unsure else None)


def _shown(field: str) -> str:
    """How a script-name field is described in a refusal: what the box shows (and the file it stands for)."""
    if isinstance(field, DiskName):
        return ("shows %r - with file name extensions hidden that is the file %r in the dialog's folder (a name ending "
                "in %s: a script, program or shortcut)" % (field.shown[:80], str(field)[:80], script_name(field)))
    return "shows %r - a name ending in %s (a script, program or shortcut)" % (field[:80], script_name(field))


def _bare_box(info: Dict) -> Dict:
    return info if "filename" in info else (confirm_of_save(info) or {})


def _bare_shown(info: Dict) -> str:
    return str(_bare_box(info).get("filename") or "")[:80]


def _folder_unknown(info: Dict) -> str:
    """Why the folder of the Save dialog behind ``info`` could not be looked into (for a bare-name refusal)."""
    address = _bare_box(info).get("address")
    if isinstance(address, str) and address.strip():
        return ("its address bar shows %r, which this check does not recognise as a folder it can look into (it "
                "reads folders on fixed local drives shown by path or by a known folder's name such as Desktop, "
                "Documents or Downloads - not This PC, the OneDrive root, network, removable or CD/DVD drives or "
                "cloud-only / offline folders, nor a library or Desktop with a location among those, nor one that did "
                "not answer within half a second)"
                % address.strip()[:120])
    return "the folder it shows cannot be read (no readable address bar: a dialog laid out differently)"


HIDE_EXT_HINT = (" (Windows hides known file name extensions - and always those of shortcuts - so a bare name in the "
                 "box may stand for an existing script such as run.bat selected in the file list; showing file name "
                 "extensions in File Explorer makes this check more reliable.)")


def _field_where(info: Dict) -> str:
    return "File Explorer" if explorer_window(info) else "a file dialog"


def _field_message(info: Dict, field: str, what: str) -> str:
    if confirm_of_save(info) is not None:
        shown = ("cannot be read" if field == UNREADABLE_FIELD else "cannot be found" if field == MISSING_FIELD else
                 "shows %r without an extension while %s%s" % (
                     _bare_shown(info), _folder_unknown(info), HIDE_EXT_HINT) if field == HIDDEN_EXT_FIELD
                 else _shown(field))
        return ("refused on the user's real desktop: %s in the dialog asking to replace a file, while the file name "
                "box of the Save dialog behind it %s. Its Yes / Replace (or a key that presses a button) would save "
                "over that file - a file that runs commands when it is opened. Only esc is allowed here: press esc "
                "(= No), then change the name." % (what, shown) + HOST_SHELL_HINT)
    if field == HIDDEN_EXT_FIELD:
        return ("refused on the user's real desktop: %s while the file name box of %s shows %r - a name without an "
                "extension - and %s, so whether that name stands for an existing script there is unknown%s Saving "
                "could overwrite such a file. Until the name has an extension only esc and keys that edit the name "
                "are allowed: type the name with its extension (ctrl+a, then e.g. notes.txt) - the full name with its "
                "extension is checked as typed."
                % (what, _field_where(info), _bare_shown(info), _folder_unknown(info), HIDE_EXT_HINT)
                + HOST_SHELL_HINT)
    if field == UNREADABLE_FIELD:
        return ("refused on the user's real desktop: %s while the file name box of %s cannot be read (the window did "
                "not answer within 200 ms) - it might show a script name, which saving or renaming would turn into a "
                "file that runs commands when it is opened. Until it can be read only esc and keys that edit the name "
                "are allowed: press esc, or wait a moment and take a screenshot." % (what, _field_where(info))
                + HOST_SHELL_HINT)
    if field == MISSING_FIELD:
        return ("refused on the user's real desktop: %s while %s is in front whose file name box cannot be found (it is "
                "not laid out like the Save As dialogs of Windows) - it might show a script name, which saving would "
                "turn into a file that runs commands when it is opened. In such a dialog only esc and keys that edit a "
                "name are allowed: press esc and ask the user to save the file themselves." % (what, _field_where(info))
                + HOST_SHELL_HINT)
    if isinstance(field, DiskName):
        return ("refused on the user's real desktop: %s while the file name box of %s %s. Saving would overwrite that "
                "file - a file that runs commands when it is opened, which gets around the rule that shells are "
                "off-limits. Type the full name with its extension instead (ctrl+a, then e.g. notes.txt) or press esc; "
                "showing file name extensions in File Explorer makes this check more reliable."
                % (what, _field_where(info), _shown(field)) + HOST_SHELL_HINT)
    return ("refused on the user's real desktop: %s while the file name box of %s shows %r - a name ending in %s (a "
            "script, program or shortcut). Saving or renaming it would make a file that runs commands when it is "
            "opened, which gets around the rule that shells are off-limits. Change the name first (ctrl+a, then type "
            "a name without that extension) or press esc." % (what, _field_where(info), field[:80],
                                                              script_name(field)) + HOST_SHELL_HINT)


def _new_script_names(before: str, after: str) -> List[str]:
    spans = {(m.start(), m.end()) for m in _script_matches(before)}
    return [m.group(0).lower() for m in _script_matches(after) if (m.start(), m.end()) not in spans]


def _script_name_message(where: str, ext: str) -> str:
    return ("refused on the user's real desktop: typing a file name ending in %s into %s. A script, program or "
            "shortcut written (or renamed) and then started gets around the rule that shells are off-limits, so such "
            "file names are not typed on the host - and working around this is not allowed either." % (ext, where)
            + HOST_SHELL_HINT)


def _recent(before: str) -> str:
    return _MARK_RUN.sub("", before or "")[-64:]  # pieces around caret moves joined: stricter, never weaker


def check_host_file_name_text(info: Optional[Dict], text: str, before: str = "") -> None:
    """type_text into a file dialog / File Explorer: no new name ending in a script extension (``before``: what was
    typed on the host lately, so "x.ba" + "t" counts), and no Enter / tab while the file name box shows one."""
    where = file_name_window(info)
    if where:
        prev = _recent(before)
        hits = _new_script_names(prev, prev + text)
        if hits:
            raise SafetyError(_script_name_message(where, hits[0]))
    field = _script_field(info)
    if field and text and confirm_of_save(info) is not None:
        raise SafetyError(_field_message(info, field, "typing"))  # type: ignore[arg-type]
    if field and any(ch in text for ch in "\r\n\t"):
        raise SafetyError(_field_message(info, field, "typing Enter / tab"))  # type: ignore[arg-type]


def _field_key_ok(info: Optional[Dict], fam: frozenset) -> bool:
    """A key allowed while a file name box shows a script name: one that edits the box (or esc) - only esc in a
    confirmation prompt owned by the Save dialog (letters press its buttons: y = Yes)."""
    if confirm_of_save(info) is not None:
        return fam == frozenset({"esc"})
    return _edits_name(fam)


def _edits_name(fam: frozenset) -> bool:
    if fam in _NAME_EDIT_COMBOS:
        return True
    rest = fam - {"shift", "ctrl"}
    if rest and rest <= _NAME_EDIT_KEYS:
        return True
    if fam - {"shift"} == rest and len(rest) == 1:
        k = next(iter(rest))
        return (len(k) == 1 or k in _SPELL or k in _SHIFTED) and k not in ("enter", "tab", "space")
    return False


def check_host_file_name_keys(combos: Sequence[Sequence[str]], info: Optional[Dict], before: str = "") -> None:
    """press_keys into a file dialog / File Explorer: the same as :func:`check_host_file_name_text` for what the keys
    spell; while the file name box shows a script name only keys that edit it (or esc)."""
    where = file_name_window(info)
    if where:
        prev = _recent(before)
        hits = _new_script_names(prev, spell_keys(combos, prefix=prev))
        if hits:
            raise SafetyError(_script_name_message(where, hits[0]))
    field = _script_field(info)
    if field and not all(_field_key_ok(info, _family(c)) for c in combos):
        raise SafetyError(_field_message(info, field,  # type: ignore[arg-type]
                                         "pressing keys other than ones that edit the name"))


def host_file_name_next_refusal(info: Optional[Dict], combo: Optional[Sequence[str]] = None,
                                text: Optional[str] = None) -> Optional[str]:
    """Checked again right before every key combo / text chunk (backends call the abort check): if the file name box
    of a file dialog / File Explorer now shows a script name (ctrl+v pasted one, autocomplete filled one in), the next
    combo must edit it (or be esc), and the next chunk must not contain Enter / tab. The refusal message, else
    None."""
    field = _script_field(info)
    if not field:
        return None
    if combo is not None and not _field_key_ok(info, _family(combo)):
        return _field_message(info, field, "the key %s" % "+".join(combo))  # type: ignore[arg-type]
    if text and confirm_of_save(info) is not None:
        return _field_message(info, field, "typing")  # type: ignore[arg-type]
    if text is not None and any(ch in text for ch in "\r\n\t"):
        return _field_message(info, field, "typing Enter / tab")  # type: ignore[arg-type]
    return None


def _unknown(info: Optional[Dict]) -> bool:
    return not info or not _proc(info)


def _shell_refusal(info: Optional[Dict], what: str, pointer: bool) -> Optional[str]:
    if _unknown(info):
        where = "the window under the pointer" if pointer else "the window in front"
        return ("refused on the user's real desktop: %s while the program of %s cannot be identified (switching "
                "windows, a secure desktop, or a protected process). Take a screenshot and try again once an "
                "ordinary app window is there." % (what, where)) + HOST_SHELL_HINT
    label = shell_window(info)
    if label:
        where = ("on %s" % label) if pointer else ("while %s is in front" % label)
        return "refused on the user's real desktop: %s %s." % (what, where) + HOST_SHELL_HINT
    return None


def host_shell_refusal(info: Optional[Dict], what: str = "keyboard input", pointer: bool = False) -> Optional[str]:
    """The refusal message for ``what`` going to the window ``info``, or None if that window is fine. Keyboard input
    (the default) goes to the foreground window: refused on shells / launchers, unidentified windows and the windows
    only the keyboard must avoid (:func:`keyboard_window`). With ``pointer`` ``info`` is the window under the pointer
    and only shells / launchers / unidentified windows count."""
    msg = _shell_refusal(info, what, pointer)
    if msg or pointer:
        return msg
    label = keyboard_window(info)
    if label:
        return ("refused on the user's real desktop: %s while %s is in front. Click into an ordinary app window "
                "first (in File Explorer: into the file list) and take a screenshot." % (what, label)
                + HOST_SHELL_HINT)
    return None


def host_keyboard_refusal(info: Optional[Dict]) -> Optional[str]:
    """The keyboard check on the foreground window (also run before every key combo / text chunk)."""
    return host_shell_refusal(info)


def check_host_shell_text(info: Optional[Dict], text: str = "", before: str = "") -> None:
    """type_text on the host: refused while a shell / launcher, an address bar (or an unidentified window) is in
    front, and script file names in file dialogs / File Explorer (:func:`check_host_file_name_text`)."""
    msg = host_keyboard_refusal(info)
    if msg:
        raise SafetyError(msg)
    check_host_file_name_text(info, text, before)


def only_leave_combos(combos: Sequence[Sequence[str]]) -> bool:
    """True if every combo only leaves the window in front (alt+tab, win+d, esc ...)."""
    return all(any(_family(c) == keys for keys in _LEAVE_COMBOS) for c in combos)


def check_host_shell_keys(combos: Sequence[Sequence[str]], info: Optional[Dict], before: str = "") -> None:
    """press_keys on the host, the shell rule: no win+r; keys that switch windows or open a launcher only as the
    last key of the call; while a shell / launcher / address bar is in front only keys that leave it; no address-bar
    shortcuts (alt+d, ctrl+l, f4) in File Explorer or file dialogs."""
    fams = [_family(c) for c in combos]
    for fam in fams:
        for keys, why in _LAUNCHER_COMBOS:
            if keys <= fam:
                raise SafetyError("refused on the user's real desktop: %s." % why + HOST_SHELL_HINT)
    for fam in fams[:-1]:
        if "win" in fam or any(keys <= fam for keys in _SWITCH_COMBOS):
            raise SafetyError(
                "refused on the user's real desktop: %s brings another window (or a launcher) to the front; send it "
                "as the LAST key of a press_keys call, take a screenshot, and continue in the next call (which is "
                "checked against the new window)." % "+".join(sorted(fam)))
    check_host_script_field_keys(combos, info)
    if only_leave_combos(combos):
        return  # only leaving the window: fine wherever the focus is
    msg = _shell_refusal(info, "keyboard input", False)
    if msg:
        raise SafetyError(msg)
    if info and (_proc(info) == "explorer.exe" or file_dialog(info)):
        for fam in fams:
            if any(fam == keys for keys in _EXPLORER_ADDRESS_KEYS):
                raise SafetyError("refused on the user's real desktop: %s focuses the address bar of %s, which runs "
                                  "what is typed into it. Click into the file list or the file name box instead."
                                  % ("+".join(sorted(fam)), "a file dialog" if file_dialog(info) else "File Explorer")
                                  + HOST_SHELL_HINT)
        for fam in fams[:-1]:
            if any(k in fam for k in _FOCUS_CYCLE_KEYS):
                raise SafetyError("refused on the user's real desktop: %s moves the focus between the panes of %s - "
                                  "it may land in the address bar, which runs what is typed into it. Send it as the "
                                  "LAST key of a press_keys call, take a screenshot, and continue in the next call."
                                  % ("+".join(sorted(fam)), "a file dialog" if file_dialog(info) else "File Explorer"))
    msg = host_keyboard_refusal(info)
    if msg:
        raise SafetyError(msg)
    check_host_file_name_keys(combos, info, before)


def switch_combo(combos: Sequence[Sequence[str]]) -> Optional[str]:
    """The first combo that may bring up another window or a launcher (any win key combo, alt+tab, alt+esc,
    ctrl+esc, ctrl+shift+esc), as text; None if there is none. After one, the next keyboard call on the host needs a
    fresh screenshot: Start / search take keystrokes as soon as they open, before they are in front."""
    for c in combos:
        fam = _family(c)
        if "win" in fam or any(keys <= fam for keys in _SWITCH_COMBOS):
            return "+".join(c)
    return None


def check_host_script_field_keys(combos: Sequence[Sequence[str]], fg: Optional[Dict]) -> None:
    """While the file name box / rename box of the foreground window shows a script name, only keys that edit it (and
    esc) - also no keys that leave the window (alt+tab, win+d ...): losing the focus commits a rename."""
    field = _script_field(fg)
    if field and not all(_field_key_ok(fg, _family(c)) for c in combos):
        raise SafetyError(_field_message(fg, field,  # type: ignore[arg-type]
                                         "pressing keys other than ones that edit the name"))


def check_host_script_field(fg: Optional[Dict], what: str) -> None:
    """``what`` (a click / drag anywhere, a scroll, focus_window) while the file name box / rename box of the
    foreground window shows a script name: refused - taking the focus away commits a rename, a click may press Save."""
    field = _script_field(fg)
    if field:
        raise SafetyError(_field_message(fg, field, what))  # type: ignore[arg-type]


def check_host_shell_pointer(info: Optional[Dict], what: str, fg: Optional[Dict] = None) -> None:
    """Any click, and the start or the end of a drag, on a shell / launcher window (or one of its popup menus,
    #32768 windows of the same program): refused like keyboard input. Right-click pastes into consoles,
    middle-click into X-style terminals, a drop inserts the dragged text, and left clicks reach the same through
    menus and toolbars (console window icon -> Edit -> Paste, PowerShell ISE's Paste / Run Script buttons, the Run
    dialog's OK with the last command still in it)."""
    msg = host_shell_refusal(info, what, pointer=True)
    if msg:
        raise SafetyError(msg)
    field = _script_field(info)
    if field:  # the click could press Save / Open or end a rename
        raise SafetyError(_field_message(info, field, what))  # type: ignore[arg-type]
    check_host_script_field(fg, what)  # a click anywhere else takes the focus away: that commits a rename


def file_name_view(info: Optional[Dict]) -> bool:
    """A Save dialog, File Explorer or a focused rename box: where the first click of a double-click can put a name
    into a file name box that the second click then commits (a double-click on run.bat in a Save As file list
    selects it - the name box now shows run.bat - and presses Save)."""
    return bool(info) and (save_dialog(info) or explorer_window(info) or rename_box(info))


def double_click_refusal(info: Optional[Dict], fg: Optional[Dict], what: str) -> Optional[str]:
    """Checked between the two clicks of a double-click on a :func:`file_name_view` (``info``: the window under the
    pointer, ``fg``: the one in front, both read again after the first click): why the second click must not be sent -
    a file name box now shows a script name or cannot be read, the window in front or under the pointer cannot be
    identified, or it is a shell - else None."""
    if _unknown(fg):
        return ("refused on the user's real desktop: %s while the window in front cannot be identified after the "
                "first click (its file name box cannot be read). Take a screenshot to see what is in front."
                % what + HOST_SHELL_HINT)
    try:
        check_host_shell_pointer(info, what, fg)
    except SafetyError as e:
        return str(e)
    return None


TASKBAR_CLASSES = frozenset({"shell_traywnd", "shell_secondarytraywnd"})
# Windows of explorer.exe from which its popup menus (#32768) may be clicked: File Explorer, the desktop, its dialogs.
# A menu of explorer.exe with anything else in front was opened from the taskbar (the Start button's power-user menu
# = win+x: Terminal, Run, Shut down; the taskbar menu: Task Manager) - or cannot be placed.
_EXPLORER_MENU_OWNERS = frozenset({"cabinetwclass", "progman", "workerw", "#32770"})


def _cls(info: Optional[Dict]) -> str:
    return str((info or {}).get("class") or "").lower()


def tray_right_click(info: Optional[Dict], button: str) -> bool:
    """A right-click into the notification area of the taskbar (``tray_area`` from the backend: inside
    ``TrayNotifyWnd``, not on the Start button)."""
    return button == "right" and _cls(info) in TASKBAR_CLASSES and (info or {}).get("tray_area") is True


# The hidden-icons overflow of the notification area (Windows 11: a XAML island; Windows 10: the classic window).
TRAY_OVERFLOW_CLASSES = frozenset({"toplevelwindowforoverflowxamlisland", "notifyiconoverflowwindow"})


def tray_click(info: Optional[Dict], button: str) -> bool:
    """A left or right click on a notification-area icon - in the taskbar's notification area (``tray_area``: inside
    ``TrayNotifyWnd``, not on the Start button) or in the hidden-icons overflow window of explorer.exe. A popup menu
    of explorer.exe clicked next is that icon's menu (Safely Remove Hardware opens one on a left click), not a taskbar /
    Start menu."""
    if button not in ("left", "right"):
        return False
    cls = _cls(info)
    if cls in TASKBAR_CLASSES:
        return (info or {}).get("tray_area") is True
    return cls in TRAY_OVERFLOW_CLASSES and _proc(info or {}) == "explorer.exe"


def explorer_menu(info: Optional[Dict]) -> bool:
    """A popup menu (#32768) of explorer.exe."""
    return _proc(info or {}) == "explorer.exe" and _cls(info) == "#32768"


def check_host_taskbar_pointer(info: Optional[Dict], button: str, what: str, fg: Optional[Dict] = None,
                               drag: bool = False, tray_menu: bool = False) -> None:
    """Pointer rules for the taskbar on the host: no right / middle click (or drag) on it - the Start button's context
    menu is the power-user menu (win+x: Terminal, Run, Shut down), app buttons open jump lists - except right-clicks
    (not drags) in the notification area (:func:`tray_right_click`: its icons' menus); no click into a popup menu of
    explorer.exe unless File Explorer, the desktop or one of its dialogs is in front (otherwise it is a taskbar /
    Start menu), or ``tray_menu`` (the last pointer action was a left / right click on a notification-area icon -
    :func:`tray_click`, also in the overflow - or into the menu it opened)."""
    if button != "left" and _cls(info) in TASKBAR_CLASSES and (drag or not tray_right_click(info, button)):
        raise SafetyError("refused on the user's real desktop: %s on the taskbar - the Start button's context menu is "
                          "the power-user menu (Terminal, Run, Shut down / sign out) and app buttons open jump lists. "
                          "Use left clicks on the taskbar; right-clicks are allowed only on the icons of the "
                          "notification area (next to the clock)." % what + _ASK_USER)
    if explorer_menu(info) and not tray_menu:
        if _unknown(fg) or _proc(fg) != "explorer.exe" or _cls(fg) not in _EXPLORER_MENU_OWNERS:
            raise SafetyError("refused on the user's real desktop: %s on a menu of the taskbar / Start button (a menu "
                              "of explorer.exe while %s is in front) - it offers Terminal, Run, Task Manager and Shut "
                              "down. Press esc to close it." % (what, "an unidentified window" if _unknown(fg) else
                                                               "%s (%s)" % (_proc(fg), _cls(fg) or "?"))
                              + HOST_SHELL_HINT)


def pointer_may_open_launcher(info: Optional[Dict]) -> Optional[str]:
    """A label if a click on the window ``info`` may open Start / search / a launcher (the taskbar, the desktop, the
    task switcher: :data:`KEYBOARD_ONLY_CLASSES`) - the next keyboard call then needs a fresh screenshot."""
    label = KEYBOARD_ONLY_CLASSES.get(_cls(info))
    return label


def check_host_focus_target(info: Optional[Dict]) -> None:
    """focus_window on the host: bringing a shell / launcher to the front is refused - nothing may be typed or
    clicked there anyway, so there is no reason to focus one."""
    if _unknown(info):
        raise SafetyError("refused on the user's real desktop: focus_window to a window whose program cannot be "
                          "identified." + HOST_SHELL_HINT)
    label = shell_window(info)
    if label:
        raise SafetyError("refused on the user's real desktop: focus_window to %s - a command shell or launcher, "
                          "where no keyboard input or clicks are allowed, so there is no reason to bring it to the "
                          "front." % label + HOST_SHELL_HINT)


# Windows whose UI elements are never listed (list_elements / click_element), on any target: Windows' own security
# prompts - UAC (consent.exe, when it is not on the secure desktop), credential prompts, the lock / logon screen.
PROTECTED_UI_PROCESSES = frozenset({"consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe"})
CONSENT_WINDOW_CLASS_PREFIX = "claude-arms-consent"  # _consent_win32: the host consent window


def check_ui_window(info: Optional[Dict], shell_rule: bool, own_pid: Optional[int] = None) -> None:
    """list_elements / click_element: whether the elements of the top-level window ``info`` (``process``, ``class``,
    ``title``, ``pid`` ...) may be read at all. Refused: a window whose program cannot be identified; claude-arms' own
    windows (the consent window - by its class, or any window of this process, ``own_pid``); Windows' security
    prompts (:data:`PROTECTED_UI_PROCESSES`); and with ``shell_rule`` (the host, ARMS_ALLOW_HOST_SHELL unset) a
    command shell or launcher (:func:`shell_window`) - nothing may be typed or clicked there, so its elements are not
    needed and not shown."""
    if _unknown(info):
        raise SafetyError("refused: the UI elements of a window whose program cannot be identified (switching "
                          "windows, a secure desktop, or a protected process) are not listed. Take a screenshot and "
                          "try again once an ordinary app window is there.")
    cls = _cls(info)
    pid = (info or {}).get("pid")
    if cls.startswith(CONSENT_WINDOW_CLASS_PREFIX) or (own_pid is not None and isinstance(pid, int)
                                                        and not isinstance(pid, bool) and pid == own_pid):
        raise SafetyError("refused: the elements of claude-arms' own windows (the host consent dialog) are never "
                          "listed or clicked - only the user answers that dialog." + _ASK_USER)
    if _proc(info or {}) in PROTECTED_UI_PROCESSES:
        raise SafetyError("refused: %s is a Windows security prompt (UAC, credentials, lock screen); its elements are "
                          "never listed or clicked. Ask the user to answer it themselves." % _proc(info or {}))
    if shell_rule:
        label = shell_window(info)
        if label:
            raise SafetyError("refused on the user's real desktop: the UI elements of %s (a command shell or "
                              "launcher, where no keyboard input or clicks are allowed) are not listed." % label
                              + HOST_SHELL_HINT)


# Commands that shut down, restart, sign out, lock or disconnect Windows (and a few Unix ones for WSL).
# Pattern based - a heuristic against accidents and simple tricks, not a sandbox: a determined
# obfuscation (variables, encoded commands, scripts written to disk) gets past it.
_POWER_COMMANDS = [
    # shutdown /s, shutdown/l, shutdown -r, psshutdown -k, & (shutdown) -s (after quotes were dropped)
    re.compile(r"(?i)shutdown(?:\.exe)?[)\]}\s]*[/-]"),
    re.compile(r"(?i)\bshutdown\.exe\b"),
    re.compile(r"(?i)\bpsshutdown(?:64)?(?:\.exe)?\b"),
    re.compile(r"(?i)\b(?:stop|restart)-computer\b"),
    re.compile(r"(?i)\blogoff(?:\.exe)?\b"),
    re.compile(r"(?im)^\s*(?:sudo\s+)?(?:logout|poweroff|reboot|halt)(?:\s+-\S+)*\s*$"),
    re.compile(r"(?i)\bsystemctl\s+(?:poweroff|reboot|halt|suspend|hibernate)\b"),
    re.compile(r"(?i)\blockworkstation\b"),
    re.compile(r"(?i)\btsdiscon(?:\.exe)?\b"),
    re.compile(r"(?i)\brwinsta(?:\.exe)?\b"),
    re.compile(r"(?i)\breset\s+session\b"),
    re.compile(r"(?i)\bslidetoshutdown(?:\.exe)?\b"),
    re.compile(r"(?i)\bsetsuspendstate\b"),
    re.compile(r"(?i)\bwin32shutdown(?:tracker)?\b"),
    re.compile(r"(?i)(?:\b|sh)exitwindowsex\b"),  # also rundll32 shell32.dll,SHExitWindowsEx 1
    # InitiateShutdown(W), InitiateSystemShutdown(Ex)(A/W); the native NtShutdownSystem / power-state calls
    re.compile(r"(?i)\binitiate(?:system)?shutdown(?:ex)?[aw]?\b"),
    re.compile(r"(?i)\b(?:nt|zw)?(?:shutdownsystem|setsystempowerstate|initiatepoweraction)\b"),
    # tscon 2 /dest:console moves this session away (the desktop is disconnected)
    re.compile(r"(?i)\btscon(?:\.exe)?\b"),
    # Shell.Application COM object: .ShutdownWindows() (the Shut Down dialog), .WindowsSecurity() (the
    # ctrl+alt+delete screen), .Suspend() - called as a method ($s.ShutdownWindows(), $s.('Windows'+'Security')(),
    # $s | % WindowsSecurity); "Windows" and "Security" typed into two fields of a form are not one
    re.compile(r"(?i)(?:[.%(]\s*|\bforeach-object\s+(?:-m\w*\s+)?)(?:shutdownwindows|windowssecurity)\b"
               r"|\b(?:shutdownwindows|windowssecurity)\s*\("),
    re.compile(r"(?is)\bshell\.application\b.*\bsuspend\b"),
    # a screen saver started directly (it locks the session when "On resume, display logon screen" is set)
    re.compile(r"(?i)\bscrnsave\.scr\b"),
    re.compile(r"(?i)\.scr\s*[/-]s\b"),
    # WMI / CIM: (Get-WmiObject Win32_OperatingSystem).Shutdown(), Invoke-CimMethod ... -MethodName Reboot,
    # wmic os call shutdown
    re.compile(r"(?is)\bwin32_operatingsystem\b.*\b(?:shutdown|reboot)\b"),
    re.compile(r"(?is)\binvoke-(?:cim|wmi)method\b.*\b(?:shutdown|reboot)\b"),
    re.compile(r"(?is)\bwmic(?:\.exe)?\b.*\b(?:shutdown|reboot)\b"),
    # the "Shut Down Windows" dialog: explorer shell:::{3080F90D-D7AD-11D9-BD98-00080E3AE7C2}
    re.compile(r"(?i)3080f90d-d7ad-11d9-bd98-00080e3ae7c2"),
]

_DASHES = {ord(c): "-" for c in "‐‑‒–—―−﹘﹣－"}
_QUOTES = {ord(c): "'" for c in "‘’‚‛“”„‟′″´"}
_INVISIBLE = re.compile("[­͏؜᠎​-‏‪-‮⁠-⁤⁦-⁩﻿]")
_CONCAT = re.compile(r"['\"]\s*\+\s*['\"]")  # 'shut'+'down', "Stop-" + "Computer"
# PowerShell expressions that expand to nothing inside a string or a bare word: "shut$()down", "shut$($null)down",
# "shut${null}down", "shut$null"+"down"
_EMPTY_SUBEXPR = re.compile(r"(?i)\$\(\s*(?:\$null|\[string\]::empty|''|\"\")?\s*\)|\$\{\s*null\s*\}|\$null\b")
_EMPTY_SUBSTRING = re.compile(r"%[^%\r\n]*:~-?\d+,0%")  # cmd: shut%windir:~0,0%down
_ESCAPES = re.compile(r"[\^`\"']")

# Command lookups with wildcards reach a power command without spelling its name: &(gcm Stop-Comp*),
# & (Get-Command *-Computer), & (ls $env:windir\system32\shut*.exe).
_LOOKUP = re.compile(r"(?i)\b(?:gcm|get-command|gal|get-alias|gci|get-childitem|ls|dir|gi|get-item|rvpa|"
                     r"resolve-path|where(?:\.exe)?)\b")
_WILDCARD_WORD = re.compile(r"[^\s()\[\]{};|&,'\"`$=]*[*?][^\s()\[\]{};|&,'\"`$=]*")
_POWER_NAMES = ("shutdown", "shutdown.exe", "stop-computer", "restart-computer", "logoff", "logoff.exe",
                "tsdiscon", "tsdiscon.exe", "rwinsta", "rwinsta.exe", "psshutdown", "psshutdown.exe",
                "psshutdown64", "psshutdown64.exe", "slidetoshutdown", "slidetoshutdown.exe", "tscon", "tscon.exe")

_SWITCH = re.compile(r"(?i)(?:^|[\s(),;&|])[/-][a-z?](?![a-z])")


def normalize_command(text: str) -> str:
    """Text as a shell would read it, for matching: NFKC (fullwidth letters), Unicode dashes and quotes
    (PowerShell accepts them), invisible characters removed, empty PowerShell subexpressions (``$()``,
    ``$($null)``, ``${null}``, ``$null``) removed, string concatenation joined, cmd's empty substrings
    (``%windir:~0,0%``) removed, cmd/PowerShell escapes and quotes dropped."""
    t = unicodedata.normalize("NFKC", text)
    t = t.translate(_DASHES).translate(_QUOTES)
    t = _INVISIBLE.sub("", t)
    t = _EMPTY_SUBEXPR.sub("", t)
    t = _CONCAT.sub("", t)
    t = _EMPTY_SUBSTRING.sub("", t)
    return _ESCAPES.sub("", t)


def _wildcard_lookup(norm: str) -> bool:
    """A command lookup (gcm, Get-Command, ls, ...) whose wildcard pattern matches a power command's name."""
    if not _LOOKUP.search(norm):
        return False
    for word in _WILDCARD_WORD.findall(norm):
        name = re.split(r"[\\/:]", word)[-1].lower()
        if len(name.replace("*", "").replace("?", "")) < 2:
            continue  # "*" alone, "s*": too unspecific to tell (and too common)
        if any(fnmatch.fnmatchcase(p, name) for p in _POWER_NAMES):
            return True
    return False


def _matches(norm: str) -> bool:
    return any(pat.search(norm) for pat in _POWER_COMMANDS) or _wildcard_lookup(norm)


# --- text edited in ways that are not modelled (marks) ---
#
# What is typed after a mark goes wherever the caret is: into the text typed before the mark, at a place that is
# not known. So the reasoning about edits looks only at that: each piece typed after a mark is tried inserted into
# (or overwriting, or replacing deleted characters of) the text typed before it; characters deleted at an unknown
# place (DEL_MARK) are taken out of the text typed before the deletion; up to MAX_ORDER_SEGMENTS pieces are also
# joined in every order. Only the last _EDIT_ZONE characters before the last mark take part, and of a long piece
# only its first and last _SPLICE_CONTEXT characters can join a name with its neighbours - so the work is bounded
# whatever the length of the text. A splice counts only if it puts a power command together (a name, starting at a
# word boundary, that reaches across the place of the edit) - then the edited text gets the full check.

# Up to this many mark-separated pieces are joined in every order (6! = 720 orders), each order fully checked.
MAX_ORDER_SEGMENTS = 6
# Pieces (most recent first) tried as inserted into / overwriting the text typed before them.
MAX_SPLICE_SEGMENTS = 24
_SPLICE_CONTEXT = 48  # characters of context on each side (> the longest name, 36)
_EDIT_ZONE = 320      # characters before the last mark that edits are reasoned about (the memory keeps 256)
# What a power command starts with or hinges on (lower-case, normalised text). A match that reaches across an edit
# triggers the full check of the edited text. (?P<sw>...): a bare "shutdown" put together by an edit also counts
# when a switch (/s, -r ...) is anywhere in the recent text.
_TRIGGER = re.compile(  # factored by first letter: it runs on thousands of short windows
    r"shutdown(?:\.exe)?[)\]}\s]*[/-]|exitwindowsex|\.scr\s*[/-]s|3080f90d-d7ad-11d9-bd98-00080e3ae7c2"
    r"|(?<!\w)(?:s(?:top-computer|ystemctl|lidetoshutdown|etsuspendstate|etsystempowerstate|hutdownsystem"
    r"|hutdownwindows|hell\.application|uspend|crnsave\.scr|(?P<sw>hutdown))"
    r"|r(?:estart-computer|eboot|winsta|eset\s+session)|l(?:ogoff|ogout|ockworkstation)|p(?:oweroff|sshutdown)"
    r"|halt\b|ts(?:discon|con)|w(?:in32shutdown|indowssecurity|in32_operatingsystem|mic)"
    r"|i(?:nitiate(?:system)?shutdown|nitiatepoweraction|nvoke-(?:cim|wmi)method)"
    r"|(?:nt|zw)(?:shutdownsystem|setsystempowerstate|initiatepoweraction))")
# The words above as plain strings: a piece can join one of them with its neighbours only if it starts with the rest
# of one (or ends with the start of one), or starts / ends with a non-word character (a space, a switch, a dot).
_KEYWORDS = ("shutdown", "shutdown.exe", "psshutdown", "stop-computer", "restart-computer", "logoff", "logout", "poweroff",
             "reboot", "halt", "systemctl", "lockworkstation", "tsdiscon", "rwinsta", "reset session",
             "slidetoshutdown", "setsuspendstate", "win32shutdown", "exitwindowsex", "initiatesystemshutdown",
             "initiateshutdown", "ntshutdownsystem", "zwshutdownsystem", "ntsetsystempowerstate",
             "zwsetsystempowerstate", "ntinitiatepoweraction", "zwinitiatepoweraction", "tscon", "shutdownwindows",
             "windowssecurity", "shell.application", "suspend", "scrnsave.scr", "win32_operatingsystem",
             "invoke-cimmethod", "invoke-wmimethod", "wmic", "3080f90d-d7ad-11d9-bd98-00080e3ae7c2")
_HEADS: Dict[str, List[str]] = {}   # first character -> ends of keywords (what may follow an edit inside one)
_TAILS: Dict[str, List[str]] = {}   # last character -> starts of keywords (what may come before an edit inside one)
for _w in _KEYWORDS:
    for _k in range(1, len(_w)):
        _HEADS.setdefault(_w[_k], []).append(_w[_k:])
        _TAILS.setdefault(_w[_k - 1], []).append(_w[:_k])
# Commands made of two words: after an edit the words count in any order (they are not ordinary prose).
_PAIRS = (
    (re.compile(r"(?i)\bwin32_operatingsystem\b"), re.compile(r"(?i)\b(?:shutdown|reboot|win32shutdown)")),
    (re.compile(r"(?i)\binvoke-(?:cim|wmi)method\b"), re.compile(r"(?i)\b(?:shutdown|reboot|win32shutdown)")),
    (re.compile(r"(?i)\bwmic(?:\.exe)?\b"), re.compile(r"(?i)\b(?:shutdown|reboot)")),
    (re.compile(r"(?i)\bshell\.application\b"), re.compile(r"(?i)\b(?:suspend|shutdownwindows|windowssecurity)")),
    (re.compile(r"(?i)\bsystemctl\b"), re.compile(r"(?i)\b(?:poweroff|reboot|halt|suspend|hibernate)")),
)
# Command names whose start, followed by completion (tab, ctrl+space), is refused: "Stop-Comp" + tab.
_COMPLETION_NAMES = ("shutdown", "shutdown.exe", "psshutdown", "slidetoshutdown", "stop-computer",
                     "restart-computer", "logoff", "tsdiscon", "tscon", "rwinsta")
_WORD_END = re.compile(r"[\w.\-]+$")
# Name stems completed by forgotten text before a CUT_MARK.
_FRAGMENT_NAMES =("shutdown", "psshutdown", "slidetoshutdown", "stop-computer", "restart-computer", "logoff",
                   "tsdiscon", "tscon", "rwinsta", "lockworkstation", "setsuspendstate", "exitwindowsex",
                   "initiateshutdown", "initiatesystemshutdown", "win32shutdown", "shutdownwindows",
                   "windowssecurity", "win32_operatingsystem", "invoke-cimmethod", "invoke-wmimethod",
                   "reset session", "3080f90d-d7ad-11d9-bd98-00080e3ae7c2")


def _pair(norm: str) -> bool:
    return any(a.search(norm) and b.search(norm) for a, b in _PAIRS)


def _completion_prefix(text: str) -> bool:
    """A completion key (COMPLETE_MARK) right after a word that is the start (3+ characters) of a power command
    name: "Stop-Comp" + tab, "shutd" + tab - completion would finish the name."""
    start = 0
    for i, ch in enumerate(text):
        if ch == COMPLETE_MARK:
            before = normalize_command(text[max(start, i - 64):i]).lower()
            w = _WORD_END.search(before)
            if w and len(w.group()) >= 3 and any(n.startswith(w.group()) for n in _COMPLETION_NAMES):
                return True
        if ch in _MARKS:
            start = i + 1
    return False


def _short(piece: str) -> str:
    """A long piece for the windows: only its ends can join a name with what is around it."""
    c = _SPLICE_CONTEXT
    return piece if len(piece) <= 2 * c + 1 else piece[:c] + "\x7f" + piece[-c:]


def _splice_hits(earlier: str, seg: str, i: int, cut: int, switch: bool) -> bool:
    """``seg`` put at ``earlier[i]`` replacing ``cut`` characters: does that put a power command together?"""
    c = _SPLICE_CONTEXT
    lo, hi = max(0, i - c), i + cut + c
    left, right, mid = earlier[lo:i], earlier[i + cut:hi], _short(seg)
    # "_" at a cut edge: no word boundary / line start there, so a name found at the edge is never a false one
    lpad, rpad = ("_" if lo > 0 else ""), ("_" if hi < len(earlier) else "")
    window = lpad + left + mid + right + rpad
    a = len(lpad) + len(left)
    b = a + len(mid)
    checked = False
    for m in _TRIGGER.finditer(window):
        if m.end() < a or m.start() > b or (mid and m.start() >= a and m.end() <= b):
            continue  # all on one side of the edit: already part of the plain text
        if not checked:
            full = earlier[:i] + seg + earlier[i + cut:]
            if _matches(full) or _pair(full):
                return True
            checked = True
        crosses = m.start() < a < m.end() or m.start() < b < m.end()
        if m.group("sw") and switch and crosses:
            return True
    return False


def _word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _may_join(seg: str) -> bool:
    """Whether ``seg`` put somewhere can join a power command name with the text around it (a cheap filter)."""
    if not seg or not _word_char(seg[0]) or not _word_char(seg[-1]):
        return True
    return (any(seg.startswith(h) or h.startswith(seg) for h in _HEADS.get(seg[0], ()))
            or any(seg.endswith(t) or t.endswith(seg) for t in _TAILS.get(seg[-1], ())))


def _edited(text: str, switch: bool) -> bool:
    """The edits the marks in ``text`` allow (see above); True if one of them puts a power command together."""
    last = max(text.rfind(m) for m in _MARKS)
    zone = text[max(0, last - _EDIT_ZONE):]
    parts = re.split("([\x00-\x03]+)", zone)
    pieces = [normalize_command(parts[k]).lower() for k in range(0, len(parts), 2)]
    runs = [""] + [parts[k] for k in range(1, len(parts), 2)]  # the marks right before each piece
    deleted = set()  # lengths of deletions already tried everywhere in a longer text before them
    # ... a piece typed into / over the text before it, or where characters were deleted just before it
    for j in range(len(pieces) - 1, max(0, len(pieces) - 1 - MAX_SPLICE_SEGMENTS), -1):
        seg, dels = pieces[j], runs[j].count(DEL_MARK)
        earlier = "".join(pieces[:j])
        if not earlier:
            continue
        if seg and _may_join(seg):
            for cut in sorted({0, dels, len(seg)}):
                if cut <= len(earlier):
                    for i in range(len(earlier) - cut + 1):
                        if _splice_hits(earlier, seg, i, cut, switch):
                            return True
        if dels and dels <= len(earlier):
            # the deletion on its own (the caret may have moved after it). A later deletion of the same length was
            # already tried everywhere in a text that starts with this one; only the end of this one is new.
            first = max(0, len(earlier) - dels - _SPLICE_CONTEXT) if dels in deleted else 0
            deleted.add(dels)
            for i in range(first, len(earlier) - dels + 1):
                if _splice_hits(earlier, "", i, dels, switch):
                    return True
    # ... the mark-separated pieces joined in every order ("down /s", home, "shut" shows "shutdown /s")
    segs = [_short(p) for p in pieces if p]
    if 2 <= len(segs) <= MAX_ORDER_SEGMENTS:
        seen = {tuple(segs)}
        for order in itertools.permutations(segs):
            if order not in seen:
                seen.add(order)
                if _matches("".join(order)):
                    return True
    return False


def _power_command(text: str) -> bool:
    joined = normalize_command(_MARK_RUN.sub("", text))
    if _matches(joined):
        return True
    if COMPLETE_MARK in text and _completion_prefix(text):
        return True
    if not any(m in text for m in _MARKS):
        return False
    # The caret may have moved (home, arrows, a click, focus), text may have been completed or deleted somewhere
    spaced = normalize_command(_MARK_RUN.sub(" ", text))
    if _pair(spaced):  # two-word commands in any order: "-MethodName Shutdown", home, "Invoke-CimMethod ..."
        return True
    if _edited(text, bool(_SWITCH.search(spaced))):
        return True
    # ... backspace went past what is remembered: the forgotten text may end with the start of a command name
    if CUT_MARK in text:
        after = _MARK_RUN.sub("", text[text.index(CUT_MARK) + 1:])[:2 * _SPLICE_CONTEXT]
        for name in _FRAGMENT_NAMES:
            for k in range(1, len(name)):
                if _matches(normalize_command(name[:k] + after)):
                    return True
    return False


def check_host_text(text: str, earlier: bool = False) -> None:
    """Refuse typing commands that would shut down / restart / sign out of / lock the real computer."""
    if _power_command(text):
        raise SafetyError("refused on the user's real desktop: the text%s looks like a command that shuts "
                          "down, restarts, signs out or locks the computer."
                          % (" (together with what was typed earlier)" if earlier else "") + _ASK_USER)


class HostTypingTail:
    """The last :attr:`SIZE` characters typed or spelled on the host, across calls.

    A command split over several ``type_text`` / ``press_keys`` calls ("shut", then "down /l") is
    checked as a whole. Keys that may move the caret or edit text in a way that is not modelled (home, arrows,
    insert, ctrl/alt shortcuts), clicks, drags and focus changes (:meth:`mark`) leave an :data:`EDIT_MARK`,
    completion (tab, shift+tab, ctrl+space - also a tab in typed text) a :data:`COMPLETE_MARK`, deletions at an
    unknown place a :data:`DEL_MARK`; what is typed after a mark is then also tried inserted into, or over, the
    text typed before it, deletions are tried anywhere in the text before them, and up to six pieces are joined in
    every order (``/s``, home, ``shutdown``). Once older text has been dropped (:attr:`cut`), backspace past the
    start leaves a sticky :data:`CUT_MARK`: what follows is then checked as the end of a command whose start was
    forgotten. A refusal depends on the new text: unrelated text typed afterwards is not refused because of it.
    Still a heuristic (see SECURITY.md); the primary host rule is that shells are off-limits.
    """

    SIZE = 256

    def __init__(self) -> None:
        self.text = ""
        self.cut = False  # older text was dropped from the start of ``text``

    @staticmethod
    def _marked(text: str) -> str:
        return text.replace("\t", COMPLETE_MARK)  # a typed tab completes (or moves to another field)

    def check_text(self, text: str) -> None:
        text = self._marked(text)
        check_host_text(text)
        if self.text:
            check_host_text(self.text + text, earlier=True)

    def add_text(self, text: str) -> None:
        self.add(self.text + self._marked(text))

    def check_keys(self, combos: Sequence[Sequence[str]]) -> str:
        """Check what ``combos`` type after the tail; return the new tail text (pass it to :meth:`add`)."""
        own = spell_keys(combos, mark_edits=True)
        if own:
            check_host_text(own)
        combined = spell_keys(combos, self.text, mark_edits=True, cut=self.cut)
        if (self.text or self.cut) and combined:
            check_host_text(combined, earlier=True)
        return combined

    def mark(self) -> None:
        """A click, drag or focus change on the host (or a new "Allow"): the caret may have moved."""
        if self.text and not self.text.endswith(EDIT_MARK):
            self.add(self.text + EDIT_MARK)

    def add(self, combined: str) -> None:
        if len(combined) > self.SIZE:
            self.cut = True
        self.text = combined[-self.SIZE:]


# --- host guard: fail-safe + yield to the human ----------------------------------------

class HostProbe:
    """What the guard needs from the real desktop (implemented by Win32Backend)."""

    def cursor_pos(self) -> Tuple[int, int]:  # pragma: no cover - interface
        raise NotImplementedError

    def last_input_tick(self) -> int:  # pragma: no cover
        raise NotImplementedError

    def key_down(self, vk: int) -> bool:  # pragma: no cover
        raise NotImplementedError

    def monitors(self):  # pragma: no cover - optional; list of objects with a ``rect``
        return []


CORNER = 3  # px: a 3x3 square in every corner of every monitor and of the virtual screen
PRIMARY_ONLY = (Rect(0, 0, CORNER, CORNER),)  # fallback when the monitor layout is unknown: the primary's top-left


def corner_squares(screens: Sequence[Rect]) -> List[Rect]:
    """The fail-safe squares: CORNER x CORNER at the four corners of each screen and of their union."""
    rects = [r for r in screens if r.w > 0 and r.h > 0]
    if not rects:
        rects = [Rect(0, 0, CORNER, CORNER)]
    if len(rects) > 1:
        rects.append(Rect.union(rects))
    out = []
    for r in rects:
        c = min(CORNER, r.w, r.h)
        for x in (r.x, r.right - c):
            for y in (r.y, r.bottom - c):
                out.append(Rect(x, y, c, c))
    return out


def in_failsafe_corner(x: int, y: int, screens: Optional[Sequence[Rect]] = None) -> bool:
    if screens is None:
        return 0 <= x < CORNER and 0 <= y < CORNER
    return any(sq.contains(x, y) for sq in corner_squares(screens))


def check_target_point(x: int, y: int, screens: Optional[Sequence[Rect]] = None) -> None:
    if in_failsafe_corner(x, y, screens):
        raise SafetyError("the %dx%d pixels in each screen corner are the fail-safe corners and cannot be "
                          "targeted on the host; aim a few pixels further in" % (CORNER, CORNER))


PROBE_FAILED = "the input probe failed, so human activity cannot be ruled out"
PROBE_FAILED_MESSAGE = PROBE_FAILED + "; nothing was done. Try again."


class HostGuard:
    """Refuses host actions after the fail-safe trips, and yields when a human is active.

    * Fail-safe: the mouse in any corner of any monitor (or of the whole virtual screen),
      or the hotkey held down. A background thread polls every 50 ms, so a quick flick
      counts, and backends check it between input batches, so a long action stops
      mid-way. Once tripped it stays tripped for the life of the server process: only
      the human can re-arm it (restart the MCP server, e.g. ``/mcp`` -> reconnect).
    * Yield: input that did not come from claude-arms since our last action or screenshot
      (``GetLastInputInfo`` moved) makes the next action fail once. During an action,
      :meth:`watcher` samples for foreign input in short quiet windows between our own
      batches (and, for keyboard-only actions, watches the cursor). This is sampling: a
      single key press that lands exactly while our own input is being injected can be
      missed; continuous human input is caught within a few batches.
    """

    def __init__(self, probe: HostProbe, corner: bool = True, hotkey: str = "ctrl+alt+f12",
                 yield_to_human: bool = True, poll: float = 0.05,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 session_check: Optional[Callable[[], bool]] = None, session_every: float = 1.0) -> None:
        self.probe = probe
        # True while the human's interactive session is in front (not locked, not switched away). Polled by the
        # fail-safe thread about every ``session_every`` s; a False is remembered in ``session_lost``.
        self.session_check = session_check
        self.session_every = session_every
        self.session_lost: Optional[str] = None
        self._session_at = -1e9
        self.corner = corner
        self.hotkey_vks = [K.VK[n][0] for n in K.parse_combo(hotkey)] if hotkey else []
        self.hotkey = hotkey
        self.yield_to_human = yield_to_human
        self.poll = poll
        self.clock, self.sleep = clock, sleep
        self.tripped: Optional[str] = None
        self.baseline: Optional[int] = None
        self.human_pending: Optional[str] = None
        # Set when the model must look before it acts (e.g. right after the consent dialog); every action is
        # refused with this message until the model takes a screenshot.
        self.look_required: Optional[str] = None
        # The same for keyboard actions only (after keys that may open a launcher or switch windows).
        self.keys_look_required: Optional[str] = None
        # quiet-window sampling during an action
        self.quiet_every = 0.15   # s between samples
        self.quiet_settle = 0.02  # s for our own last batch to be processed by Windows
        self.quiet_window = 0.02  # s of listening with nothing injected (> one 15.6 ms tick)
        self._screens: Optional[List[Rect]] = None
        self._screens_at = -1e9
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="arms-failsafe", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.poll):
            try:
                self.check_failsafe()
            except Exception:
                pass
            try:
                if self.clock() - self._session_at >= self.session_every:
                    self.check_session()
            except Exception:
                pass

    def check_session(self) -> Optional[str]:
        """Record (and return) that the workstation was locked or the session switched away."""
        self._session_at = self.clock()
        if self.session_lost is None and self.session_check is not None:
            try:
                ok = bool(self.session_check())
            except Exception:
                ok = False
            if not ok:
                self.session_lost = "the workstation was locked or the session was switched"
        return self.session_lost

    def trip(self, reason: str) -> None:
        with self._lock:
            if self.tripped is None:
                self.tripped = reason

    def screens(self) -> List[Rect]:
        """Monitor rectangles (physical), refreshed at most every 2 s; the primary origin if unknown."""
        now = self.clock()
        if self._screens is None or now - self._screens_at > 2.0:
            try:
                rects = [m.rect for m in self.probe.monitors()]
            except Exception:
                rects = []
            self._screens = rects or list(PRIMARY_ONLY)
            self._screens_at = now
        return self._screens

    def check_failsafe(self) -> None:
        if self.tripped:
            return
        if self.corner:
            x, y = self.probe.cursor_pos()
            if in_failsafe_corner(x, y, self.screens()):
                self.trip("mouse moved into a screen corner")
                return
        if self.hotkey_vks and all(self.probe.key_down(vk) for vk in self.hotkey_vks):
            self.trip("fail-safe hotkey %s pressed" % self.hotkey)

    def failsafe_message(self) -> str:
        return ("FAIL-SAFE TRIPPED (%s): the human stopped host control. Every host call (actions, screenshots, "
                "window lists) is refused until the human re-arms it by restarting the claude-arms MCP server. "
                "Do not try to work around this; stop and tell the user." % self.tripped)

    def check_tripped(self) -> None:
        self.check_failsafe()
        if self.tripped:
            raise SafetyError(self.failsafe_message())

    def before_action(self, keyboard: bool = False) -> None:
        self.check_tripped()
        if self.look_required:
            raise SafetyError(self.look_required)
        if keyboard and self.keys_look_required:
            raise SafetyError(self.keys_look_required)
        if not self.yield_to_human:
            return
        try:
            now = self.probe.last_input_tick()
        except Exception:
            # Fail closed, like human_since_check: with the probe broken a human cannot be ruled out. Pending human
            # activity and the baseline stay untouched, so the human refusal still fires once on the next good probe.
            raise SafetyError(PROBE_FAILED_MESSAGE)
        if self.human_pending is not None:
            probe_failed = self.human_pending == PROBE_FAILED
            self.human_pending = None
            self.baseline = now
            raise SafetyError(PROBE_FAILED_MESSAGE if probe_failed else self._human_message())
        if self.baseline is None:
            self.baseline = now
        elif now != self.baseline:
            self.baseline = now
            raise SafetyError(self._human_message())

    def human_since_check(self) -> Optional[str]:
        """The reason to stop if foreign input arrived since :meth:`before_action` took the baseline (a cheap tick
        comparison, no waiting; the baseline is left alone so that the abort path keeps the activity pending). Called
        right before a click's SendInput, after checks that may have taken seconds."""
        if not self.yield_to_human or self.baseline is None:
            return None
        try:
            if self.probe.last_input_tick() != self.baseline:
                return "keyboard/mouse input that did not come from claude-arms (a human is using this PC)"
        except Exception:
            # Fail closed: with the probe broken a human cannot be ruled out, and this is the user's real desktop -
            # the click is refused (once; the next action takes a fresh baseline).
            return PROBE_FAILED
        return None

    def keep_human_input(self, reason: Optional[str]) -> None:
        """An action was refused for another reason after a slow check; ``reason`` is :meth:`human_since_check`'s
        answer. Keeps the human activity pending (the refusal's :meth:`after_action` re-baselines, which would
        otherwise swallow it), so the next action is refused once."""
        if reason and not self.tripped:
            self.human_pending = self.human_pending or reason

    @staticmethod
    def _human_message() -> str:
        return ("a human is using this PC: mouse/keyboard input that did not come from claude-arms happened "
                "since your last step. Action NOT performed. Take a screenshot to see the current state; if "
                "the user is working, stop and ask them (or use the parallel world instead).")

    def settle(self, clear: bool = False) -> None:
        """Record the input baseline (host became active, the model took a screenshot to look).

        ``clear`` also forgets pending human activity: the model has just re-checked the screen.
        """
        self.baseline = self.probe.last_input_tick()
        if clear:
            self.human_pending = None
            self.look_required = None
            self.keys_look_required = None

    def observe(self) -> None:
        """Like :meth:`settle` for an automatic follow-up screenshot: input since the baseline is kept
        as pending human activity instead of being absorbed into the new baseline."""
        now = self.probe.last_input_tick()
        if self.yield_to_human and self.baseline is not None and now != self.baseline:
            self.human_pending = self.human_pending or "input after the last action"
        self.baseline = now

    def _quiet_sample(self) -> bool:
        """True if foreign input arrived during a short window in which we inject nothing."""
        self.sleep(self.quiet_settle)
        t0 = self.probe.last_input_tick()
        self.sleep(self.quiet_window)
        return self.probe.last_input_tick() != t0

    def watcher(self, keyboard_only: bool = False) -> AbortCheck:
        """The abort callback for one action; backends call it between input batches."""
        try:
            start_cursor: Optional[Tuple[int, int]] = tuple(self.probe.cursor_pos())  # type: ignore[assignment]
        except Exception:
            start_cursor = None
        last = [self.clock()]

        def check() -> Optional[str]:
            self.check_failsafe()
            if self.tripped:
                return "the fail-safe tripped (%s)" % self.tripped
            if not self.yield_to_human:
                return None
            if keyboard_only and start_cursor is not None:
                try:
                    if tuple(self.probe.cursor_pos()) != start_cursor:
                        return "the mouse moved while claude-arms was using the keyboard (a human is using this PC)"
                except Exception:
                    pass
            if self.clock() - last[0] >= self.quiet_every:
                found = self._quiet_sample()
                last[0] = self.clock()
                if found:
                    return "keyboard/mouse input that did not come from claude-arms (a human is using this PC)"
            return None
        return check

    def after_action(self, aborted: Optional[str] = None) -> None:
        """Re-baseline after our own input - unless the action was aborted or a human showed up at the end.

        In both cases the next action is refused once, so human input is never erased by our cleanup.
        """
        if aborted is not None:
            if not self.tripped:
                self.human_pending = aborted
            return
        if self.yield_to_human and self._quiet_sample():
            self.human_pending = "input during the last action"
        self.settle()


# --- audit log -------------------------------------------------------------------------

class AuditLog:
    """Append-only JSON-lines log of every action (no screenshots unless enabled).

    When the file grows past ``MAX_BYTES`` it is renamed to ``audit.jsonl.1`` (older ones shift to
    ``.2`` ... ``.KEEP``), so the newest ``KEEP + 1`` files (~100 MB) of history are kept. A write
    failure is remembered in :attr:`broken` and reported in every tool result until it works again.
    """

    MAX_BYTES = 10 * 1024 * 1024
    KEEP = 9

    def __init__(self, path: str, screenshots_dir: Optional[str] = None) -> None:
        self.path = path
        self.screenshots_dir = screenshots_dir
        self._lock = threading.Lock()
        self.session = hashlib.sha256(os.urandom(16)).hexdigest()[:8]
        self.broken: Optional[str] = None

    def _rotate(self) -> None:
        for i in range(self.KEEP, 0, -1):
            src = self.path if i == 1 else "%s.%d" % (self.path, i - 1)
            if os.path.exists(src):
                os.replace(src, "%s.%d" % (self.path, i))

    def write(self, entry: Dict) -> bool:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S") + ".%03d" % (int(time.time() * 1000) % 1000),
               "session": self.session}
        rec.update(entry)
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
                try:
                    big = os.path.getsize(self.path) > self.MAX_BYTES
                except OSError:
                    big = False
                if big:
                    self._rotate()
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
                self.broken = None
                return True
            except OSError as e:
                self.broken = "%s: %s" % (self.path, e.strerror or e)
                return False

    def save_screenshot(self, png: bytes) -> Optional[str]:
        if not self.screenshots_dir:
            return None
        try:
            os.makedirs(self.screenshots_dir, exist_ok=True)
            name = "%s-%s-%d.png" % (time.strftime("%Y%m%d-%H%M%S"), self.session, int(time.time() * 1000) % 1000)
            p = os.path.join(self.screenshots_dir, name)
            with open(p, "wb") as f:
                f.write(png)
            return p
        except OSError:
            return None


def _redact_keys(keys: str, target: str):
    """press_keys arguments in the audit log: on the host count + length + keyed fingerprint (keys pressed
    one by one can spell a password); in the world verbatim unless what they spell looks like a secret."""
    combos = len(keys.split())
    if target == "host":
        return {"combos": combos, "chars": len(keys), "hmac_12": text_fingerprint(keys)}
    try:
        reason = looks_secret(spell_keys(K.parse_keys(keys)))
    except K.KeySpecError:
        reason = None
    if reason:
        return {"combos": combos, "chars": len(keys), "hmac_12": text_fingerprint(keys), "redacted": reason}
    return keys[:200] + ("..." if len(keys) > 200 else "")


def summarize_args(tool: str, args: Dict, target: str = "world") -> Dict:
    """Arguments as they go to the audit log.

    Typed text and pressed keys: on the host only their length and a keyed fingerprint; in the world
    also a short preview (keys verbatim) unless it looks like a secret.
    """
    out = {}
    for k, v in args.items():
        if tool == "type_text" and k == "text" and isinstance(v, str):
            out["text"] = redact_text(v, preview=(target != "host"))
        elif tool == "press_keys" and k == "keys" and isinstance(v, str):
            out["keys"] = _redact_keys(v, target)
        elif isinstance(v, str) and len(v) > 200:
            out[k] = v[:200] + "..."
        else:
            out[k] = v
    return out


def check_hotkey(hotkey: str) -> Sequence[str]:
    return K.parse_combo(hotkey)
