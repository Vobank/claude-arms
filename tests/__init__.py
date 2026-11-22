"""Test package. Importing it disables the real host-consent dialog for every test in this process.

A test must never show a real consent window (nobody is there to answer it, and an accidental "Allow" would
hand the real desktop to a test). Tests that need the dialog mock ``consent._show_dialog`` themselves;
anything else that reaches it hits this trap instead.

The trap raises a ``BaseException`` subclass, not an ``Exception``: no ``except Exception`` on the way can
quietly turn it into something else, and ``consent.ask_host_consent`` (which treats every BaseException
but KeyboardInterrupt/SystemExit as "Deny") is tested against exactly that. Every hit is recorded in
:data:`TRAP_HITS`.
"""

from claude_arms import consent as _consent

TRAP_HITS = []


class RealDialogTrap(BaseException):
    """A test tried to show the real host-consent window."""


def _no_real_dialog(*args, **kwargs):
    TRAP_HITS.append(args)
    raise RealDialogTrap("a test tried to show the real host-consent window")


_consent._show_dialog = _no_real_dialog

# The host file-name rule asks the OS which extensions run code (PATHEXT in the registry, file associations). Tests
# get a fixed, typical answer instead, so they do not depend on what is installed here.
from claude_arms import safety as _safety  # noqa: E402

FAKE_PATHEXT = ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC;.PL".split(";")
FAKE_HANDLERS = {
    "txt": [r"C:\Windows\system32\NOTEPAD.EXE", r"C:\Windows\system32\NOTEPAD.EXE %1"],
    "docx": [r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE"],
    "html": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r'"C:\Program Files\Google\Chrome\Application\chrome.exe" --single-argument %1'],
    "zip": [r"C:\Windows\Explorer.exe", r"C:\Windows\Explorer.exe /idlist,%I,%L"],
    "chm": [r"C:\Windows\hh.exe", r'"C:\Windows\hh.exe" %1'],
    "diagcab": [r"C:\Windows\system32\msdt.exe", r'C:\Windows\system32\msdt.exe /cab "%1"'],
    "rb": [r"C:\Ruby33-x64\bin\ruby.exe", r'"C:\Ruby33-x64\bin\ruby.exe" "%1" %*'],
    "mjs": [r"C:\Program Files\nodejs\node.exe", r'"C:\Program Files\nodejs\node.exe" "%1"'],
    # the real associations on Windows 11 (read with AssocQueryStringW): rundll32 viewers / wizards
    "theme": [r"C:\WINDOWS\system32\themecpl.dll",
              r"C:\WINDOWS\system32\rundll32.exe C:\WINDOWS\system32\themecpl.dll,OpenThemeAction %1"],
    "deskthemepack": [r"C:\WINDOWS\system32\themecpl.dll",
                      r"C:\WINDOWS\system32\rundll32.exe C:\WINDOWS\system32\themecpl.dll,OpenThemeAction %1"],
    "cer": [r"C:\WINDOWS\system32\cryptext.dll", r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtOpenCER %1"],
    "pfx": [r"C:\WINDOWS\system32\cryptext.dll", r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtAddPFX %1"],
    "p7b": [r"C:\WINDOWS\system32\cryptext.dll",
            r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtOpenPKCS7 %1"],
    "cpl2": [r"C:\WINDOWS\system32\rundll32.exe", r"C:\WINDOWS\system32\rundll32.exe shell32.dll,Control_RunDLL %1"],
    "ahk": [r"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe", r'"C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe" "%1"'],
    "xyz": ['"%1" %*'],
}
_safety.set_extension_lookups(lambda: FAKE_PATHEXT, lambda ext: FAKE_HANDLERS.get(ext, []))
