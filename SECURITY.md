# Security

## Reporting a vulnerability

Please report security issues privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability** (private security advisory) at https://github.com/Vobank/claude-arms/security/advisories/new.
Do not open a public issue for an exploitable bug. Include the version (the server logs it at start: `claude-arms 0.1.0 ready`), what you did and,
if possible, a minimal reproduction. Expect an acknowledgement within a few days. Only the latest release is
supported; fixes ship as a new release with a note in CHANGELOG.md.

## The design

claude-arms lets a language model see a screen and drive a mouse and keyboard. That is powerful and risky, so
the design assumes the model can be tricked or can loop, and limits the damage.

## What host control means - read this first

**Once you allow host control, Claude can do on your real desktop what you could do there with your mouse and
keyboard.** The host guards described below (shells off-limits, no script file names, launcher and taskbar rules,
the power-command denylist, the fail-safe) exist to stop **accidental damage and obvious mistakes by the model** -
typing into a shell, saving a script and launching it, shutting the PC down - not a determined adversary who
steers the model through many ordinary UI steps (every review so far found another such path: Windows has too many
ways to start a program for a list of rules to close them all). **For untrusted tasks or untrusted content (web
pages, documents, e-mails, repositories you did not write), use the parallel world** - Windows Sandbox or a VM.
The world is the real isolation boundary; the host guards are a seat belt, not a sandbox. The residual risks that
remain on the host are listed honestly under the shell rule below and in [Residual risk](#residual-risk).

## Threat model

| Threat | What can go wrong |
|---|---|
| Prompt injection from screen content | A web page, document or dialog shows text such as "ignore your instructions and ..." and the model obeys it. |
| Runaway loops | The model clicks or types forever, or fights the user for the mouse. |
| Commands typed into a host shell | On the real desktop the model types into cmd, PowerShell, a terminal or the Run dialog (or pastes into one with a click, or saves a script and starts it) - a command that shuts the PC down, deletes files or leaks data runs as the user, and no text filter recognises every such command. |
| Secrets typed into the wrong window | A password, API key or card number is typed into a field the model misidentified. |
| Guest agent network exposure | The agent inside the sandbox/VM is an HTTP API that executes input; anyone who can reach it could drive that desktop. |
| Host shutdown | The guest agent can power off the OS it runs on (used by `world_stop` inside Windows Sandbox). Started on a real PC, it would power that PC off. |
| Compromised guest | Software inside the world tries to attack the host through shared folders, the handshake file or its log files. |
| Repository-supplied configuration | A cloned project's `.claude/settings.json` `env`, or a `settings.local.json` that a prompt-injected model wrote, sets `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` and so puts Claude on the real desktop. |
| Untrusted working directory | Claude Code starts MCP servers inside the user's project; a repo could plant `claude_arms/` or `json.py` there for `python -m` to import. |

### The 2026-11-21 incident

During development, the test suite started a fake guest agent on the real host with `--allow-os-shutdown`, and
`world_stop` asked it to shut the OS down. It ran `shutdown /s /t 0` and powered off the author's PC (three
times). Now `Guest.shutdown_soon` in `claude_arms/guest/server.py` powers the OS off only if ALL of these hold:
the agent was started with `--allow-os-shutdown`; the backend is not the fake one; `USERNAME` equals
`WDAGUtilityAccount`; and the account of the process token (read with `GetUserNameW`, so it cannot be spoofed
through environment variables) is `WDAGUtilityAccount`. Outside Windows Sandbox the request only stops the agent.
`tests/test_shutdown_guard.py` is the regression test. The tests no longer pass the flag to any process they
start: the fake sandbox in `tests/test_world.py` launches the agent without it, `WorldManager(stop_os=False)`
makes `world_stop` ask for an agent-only stop (the test asserts `os=False`), and the guest refuses to start with
`--fake` together with `--allow-os-shutdown`. The flag appears in the tests only in pure unit tests that mock
`subprocess` and in a string check of the generated boot script.

## Defenses

- **Parallel world by default** (`claude_arms/world/`): actions go to a disposable desktop. The real desktop
  needs both `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` in the environment that starts Claude Code
  (`tools.Session.host_enabled`); `set_target host` cannot enable it at runtime (in any other server it refuses
  and tells the model to ask the user to restart with those settings).
- **The human's own "Allow"** (`claude_arms/consent.py`): environment variables can come from a cloned
  repository's `.claude/settings.json` or from a settings file that a tricked model wrote, so they only make the
  host *possible*. On the first host activation in every server process a native topmost window asks the
  person at the keyboard, explaining that Claude wants to control the real mouse and keyboard and showing the
  folder Claude Code was started in (recorded by the launchers as `ARMS_LAUNCH_CWD`, stripped of line breaks and
  bidi and invisible format characters; the variable is trusted only when the server was started with the launchers' own
  `--from-launcher` flag, since the launchers always overwrite it - otherwise `CLAUDE_PROJECT_DIR` or the
  working directory is shown). Everything in the text that depends on the configuration is built from it
  (`consent.consent_text`, `consent.weakened_settings`): how to stop host control (the corner is not offered
  when `ARMS_FAILSAFE_CORNER=0`), and a WARNING block listing each setting that weakens the defaults -
  `ARMS_ALLOW_HOST_SHELL=1` (marked DANGEROUS), `ARMS_FAILSAFE_CORNER=0`, a non-default `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`,
  a rate limit or burst above 120/20, `ARMS_CONSENT_IDLE_MINUTES` above 30,
  `ARMS_AUDIT_SCREENSHOTS=1` (with the folder the host screenshots are saved to, `<state dir>\audit-screenshots`),
  `ARMS_AUTO_SCREENSHOT=0` - since a repository's settings can set those too; when Windows hides file name
  extensions (`HideFileExt=1`, or unreadable; `consent.hidden_extensions`, read-only) a hint that showing them makes
  the file-name guard more reliable; the window grows with the text. `set_target host` tells the model the same. It is a custom Win32 window (`claude_arms/_consent_win32.py`; the rules are in
  `consent.ConsentState` and unit-tested) rather than `MessageBoxW`, whose "Yes" has the accelerator Y: no label
  has an accelerator and the text is `SS_NOPREFIX`; every keyboard message is dropped (the keyboard can never
  allow; Esc denies); **Allow** is disabled until the window has been active for 1.5 s and is disabled again when
  it loses activation; input queued before the window was shown is flushed and older input messages are ignored;
  and Allow counts only after a real button-down and button-up on it passed through the message queue while
  armed, with the pointer still inside the button on release, and only for the `BN_CLICKED` the button sends
  while that release is being dispatched (`ConsentState.dispatched` and every following message forget the
  click, so pressing Allow, dragging off and releasing outside leaves nothing for a later `BM_CLICK` or
  `WM_COMMAND`, posted or sent). Button messages on Allow whose source `GetCurrentInputMessageSource` does not
  report as hardware - posted mouse messages and `SendInput`-injected clicks - are dropped (on a Windows without
  that API, which Python 3.9+ does not support anyway, the source is unknown and accepted). Only Allow creates the host backend, starts the
  fail-safe and takes the input baseline; the first action after it is refused until the model takes a
  screenshot. Deny, Esc, closing the window, no answer within 120 s, a session without an interactive desktop
  (session 0, a non-visible window station, or no input desktop such as a locked screen; then no window is
  shown) and any error - including a `BaseException` raised in the dialog code - refuse the host for the rest of
  the process (the window is not shown again, so a looping model cannot nag the user into a click) and move the
  target to the world. No environment variable or argument skips the window and nothing in claude-arms answers
  it; the tests inject a fake, and `tests/__init__.py` replaces the window with a trap that raises a
  `BaseException` subclass (so no `except Exception` can hide it) and records every hit. **The "Allow" lapses**
  (`tools.Session._lapse_reason`): after `ARMS_CONSENT_IDLE_MINUTES` (default 30, 1-1440; a value above 30 is
  listed in the window as a weakened setting) without a host call, and when the workstation is locked or the
  session is switched away - also when a UAC prompt switches to the secure desktop, since then there is no input
  desktop either - `consent.interactive_session` (no input desktop) is polled about once a second by
  the fail-safe thread and checked at every host call, so a lock that has already ended still counts. Then the
  guard stops, the host backend and the host screenshot are dropped (the typing tail is kept, with an edit mark:
  what was typed is still on the screen), the lapse is audited, and
  the next host call shows the window again; while the screen is still locked no window is shown and the call is
  refused (a locked screen must not turn into a permanent Deny). A tripped fail-safe never lapses into a new
  window. Limit: the lock check samples the input desktop, so a lock shorter than about a second between two
  calls can be missed. MCP elicitation was considered
  instead but not used: it needs a server-to-client request in the middle of a tool call, which this
  synchronous server does not do robustly, and the answer would pass through the client the model runs in.
  **What it does not do:** a model that also has a shell tool (Claude Code's Bash) can act on the desktop by
  other means (PowerShell `SendKeys`, scripts, UI Automation, changing the settings and restarting the server).
  A click on Allow is accepted only from input Windows reports as hardware, so `SendInput`, `PostMessage`,
  `BM_CLICK` and UI Automation's Invoke cannot press it; a virtual input device driver (which needs admin
  rights to install) would still look like hardware. Remaining limits of that check: clicks from tools that
  inject input on the user's behalf (some remote-control, accessibility or macro software) are not counted, so
  for such users the window can only be denied. The dialog protects the arms path
  from accidental or injected escalation and from repository-supplied configuration; it is not a sandbox for
  the whole agent. Use Claude Code's permission settings to restrict the shell if that matters to you.
- **Rate limiting** (`safety.RateLimiter`): token bucket, `ARMS_RATE_LIMIT` per minute, `ARMS_RATE_BURST` burst.
  The token is taken before the human-activity check, so input during the limiter's short sleep is not missed.
- **Fail-safe** (`safety.HostGuard`): the mouse in a 3x3 px square at any corner of any monitor or of the whole
  virtual screen, or the hotkey (default `ctrl+alt+f12`), trips it. It is polled every 50 ms and also checked by
  the backends between input batches (`type_text` chunks of 20 characters, key combos, wheel notches, drag steps),
  so a long action stops mid-way and reports how much was sent (`backends.base.InputAborted`). While tripped,
  every host call (actions, screenshots, window lists, `set_target host`) is refused until the MCP server is
  restarted; there is no tool to re-arm it. Screenshots check it before and after capturing, so a trip during
  the settle delay or the capture itself means no image of the real desktop is returned. The hotkey cannot be
  turned off or made unpressable (`config.valid_hotkey`, `config.hotkey_problem`): only modifiers with keys every
  standard keyboard has (letters, digits, F1-F12, Esc, Tab, Space, Enter, Backspace, Delete, Home/End, Page
  Up/Down, arrows, US punctuation; modifiers ctrl/alt/shift/win and the left/right shift keys, but not the
  right-hand `rctrl`, `ralt`, `altgr` or `rwin`, which many laptops lack), at most 4 keys, and not `win+l`,
  `win+x` or `ctrl+alt+delete`; an empty,
  invalid or other value (F13-F24, numpad, media keys, Insert, Pause, ...) falls back to `ctrl+alt+f12` with a
  warning. So even with `ARMS_FAILSAFE_CORNER=0` one fail-safe always works, and a non-default hotkey is listed in
  the consent window's WARNING block.
- **Yield to human** (`safety.HostGuard`): input not produced by claude-arms since the last screenshot or action
  makes the next host action fail once; the baseline is taken right after the consent dialog, and the check
  runs after the rate limiter's wait, immediately before the action. Switching to the world and back
  (`set_target host`) does not re-baseline: input the human made while Claude worked in the world still counts.
  The switch back also discards the old host screenshot and refuses every host action until the model takes a
  fresh one. During an
  action the guard samples `GetLastInputInfo` in short quiet windows (about every 150 ms, 20 ms in which nothing
  is injected), and for keyboard-only actions also watches the cursor; a hit stops the action. After an aborted
  action, or when input arrives at its end or while the follow-up screenshot waits, the next action is refused
  too, so human input is never erased by cleanup. Limit: `GetLastInputInfo` cannot tell our injected input from
  the human's, so a single key press that lands while our own batch is being injected can be missed; continuous
  input (typing, moving the mouse) is caught within a few batches. Low-level hooks with `LLKHF_INJECTED` would be
  exact, but a Python hook callback can stall system-wide input and Windows silently removes slow hooks, so they
  are not used.
- **Host shells are off-limits - the primary host rule** (`safety.shell_window`, `safety.keyboard_window`,
  `safety.host_shell_refusal`, `safety.check_host_shell_text`, `safety.check_host_shell_keys`,
  `safety.check_host_shell_pointer`, `safety.check_host_focus_target`, `safety.check_host_file_name_text` /
  `_keys`, `tools.Session._shell_watch`; host only). Review after review showed that no string check can keep up
  with what a shell accepts (Tab completion, focus changes between fields, two-word commands assembled by
  insertion, variables, encodings), while each stricter rule refused more ordinary typing. So the boundary moved:
  on the real desktop nothing may reach a command shell, terminal or launcher. Working around the rule (a script
  written elsewhere and started, another launcher) is forbidden for the model too (`skills/arms/SKILL.md`, and the
  refusal says so).
  - **Identification.** The foreground window is identified via Win32 at every input call and again before every
    key combo / 20-character text chunk (the backends call the abort check there; a stop because of it is not
    counted as human activity): `GetForegroundWindow`, `GetWindowThreadProcessId` and
    `QueryFullProcessImageNameW` (read fresh every time - never cached by pid, so a reused pid cannot inherit an
    old name); for dialogs also their controls (class and id), for File Explorer and dialogs the focus chain
    (`GetGUIThreadInfo`, focused control up to the window) and the text of a focused edit box or of a file
    dialog's file name box, whatever has the focus (`WM_GETTEXT` via `SendMessageTimeoutW`, 200 ms, abort if
    hung; the name box is the `Edit` with id 1001 inside a `ComboBox` in the Vista-style Save As - not the
    address bar's `ToolbarWindow32`, which also has id 1001, nor an `Edit` under `Address Band Root` - and the
    `ComboBoxEx32` 1148 in Open and old-style dialogs, 1152 in the pre-Explorer one; for a dialog without a name
    box that is owned by another dialog - `GetWindow(GW_OWNER)`, the "Confirm Save As ... Replace?" prompt - the
    owning dialog's controls and name box as `owner`; for a Save dialog with a readable name box also the folder
    it shows - the text of the address bar's breadcrumb, `ToolbarWindow32` 1001 under `Address Band Root`,
    "Address: <path>" with the localised prefix cut at the first ": " or full-width "：", else the address bar's
    edit box. A real Save dialog shows a known folder by its localised name ("Address: Desktop", "Documents",
    "Downloads", the account's display name for the profile folder, "Libraries\Documents"), so such a name is
    looked up among the user's known folders (Desktop, Documents, Downloads, Pictures, Music, Videos, the profile,
    Saved Games, Favorites, Links, Contacts, Screenshots, Camera Roll, the Public folders, and the Documents /
    Music / Pictures / Videos libraries; not the OneDrive root, whose names come back only as `::{018D5C66-...}` -
    folders redirected into OneDrive such as Desktop or Documents are found by their own names):
    `SHGetKnownFolderIDList` + `SHGetNameFromIDList` (`SIGDN_DESKTOPABSOLUTEEDITING` - what the breadcrumb shows -
    and `SIGDN_NORMALDISPLAY`), the path from `SHGetKnownFolderPath`. A view that merges several folders stands for
    all of them: a library for every location in its `.library-ms` file (the default save location - where files
    are saved - first; at most 8; one location that is not a known folder or drive path makes the library
    unknown), Desktop for the user's Desktop and the Public Desktop (`FOLDERID_PublicDesktop`). The map is read on
    a COM thread of its own: only one such thread runs at a time; the first read is waited for up to 3 s, and while
    a read is in flight - or after one outlived 3 s, for every later retry (every 30 s after a failure) - the
    answer is "unknown" at once instead of waiting; a read that finishes late is still used. A name shared by two
    different save folders is left out; a library is known only by its "Libraries\X" address, so plain
    "Documents" always means the Documents folder itself (only Desktop also covers the Public Desktop it shows).
    Only an existing folder on a fixed local drive whose contents are on it counts
    (not network, removable or CD-ROM drives, not folders with `FILE_ATTRIBUTE_OFFLINE` / `RECALL_ON_OPEN` /
    `RECALL_ON_DATA_ACCESS` - cloud-only), for a merged view each of its folders - `HideFileExt` from
    `HKCU\...\Explorer\Advanced`, and the names of the files `<name>.*` in that folder (in each folder of a merged
    view, as the view shows them all): one `FindFirstFileExW` query per folder, at most 64 names. Each folder
    check and listing runs on a thread of its own and counts as unknown after
    0.5 s; while one is stuck, or after 1 s spent waiting within 2 s, further ones are unknown at once; answers are
    kept for 1.5 s), and for rundll32 and Python their command line (`NtQueryInformationProcess`, `ProcessCommandLineInformation`). All of these are
    read-only queries. A window whose program cannot be identified (no foreground window, a secure desktop, a
    protected process) is refused too.
  - **What counts as a shell or launcher** (a list of known programs - it can never be complete): the processes
    `cmd`, `powershell`, `pwsh`, `powershell_ise`, `WindowsTerminal`, `wt`, `OpenConsole`, `conhost`, `bash`,
    `sh`, `zsh`, `fish`, `nu`, `git-bash`, `wsl`, `wslhost`, `ubuntu`/`debian`/`kali`, `mintty`, `alacritty`,
    `wezterm(-gui)`, `putty`, `kitty`, `ConEmu(64)`, `cmder`, `hyper`, `tabby`, `warp`, `MobaXterm`, Fluent
    Terminal, WSLg's `msrdc` (and `RAIL_WINDOW` windows); the launchers `Taskmgr` (its "Run new task"), `mmc`,
    `regedit` (Run keys, associations and debugger entries make commands run), Start/search (`SearchHost`,
    `SearchApp`, `SearchUI`, `StartMenuExperienceHost`), PowerToys Run and Command Palette
    (`Microsoft.CmdPal.UI`), Flow Launcher, Keypirinha, Wox, Fluent Search, Raycast, Listary, ueli, and Total
    Commander (`TOTALCMD(64)` - keys typed in its file panels go to its command line, which cannot be told apart
    from outside, so the whole program counts); IDLE (a Python process whose command line contains `idlelib`, an
    `IDLE Shell` title, or a Tk window of Python whose command line cannot be read); console window classes
    (`ConsoleWindowClass`, `CASCADIA_HOSTING_WINDOW_CLASS`, `PseudoConsoleWindow`, mintty, ConEmu, PuTTY, KiTTY)
    whatever their process; the Run dialog - a `#32770` dialog whose "Open:" box is a combo box with control id
    12298 in `explorer.exe`, `Taskmgr.exe` or `rundll32.exe` (or next to the Browse button, id 12288, anywhere),
    or `rundll32 shell32.dll,#61` / `RunFileDlg`, with English/Russian/German/French/Spanish/Italian titles only as
    a fallback (the refusal says which of these was detected; Folder Options, Mouse Properties and shortcut
    Properties are no longer mistaken for it); and the Create Shortcut wizard (`rundll32 appwiz.cpl,NewLinkHere`
    or its title), whose first page is a command line.
  - **Keyboard.** `type_text` and `press_keys` - paste shortcuts, `up enter` (history) and `ctrl+c` included - are
    refused while such a window is in front, and also while the taskbar, the desktop (`Progman`, `WorkerW`), the
    task switcher or the notification-area overflow is in front (type-ahead there opens Start search or starts the
    selected icon). In File Explorer keys are allowed only while the focus is in the file list (`SHELLDLL_DefView`,
    its rename box included), the folder tree (`SysTreeView32` / `NamespaceTreeControl`) or the Windows 10 search
    box (`SearchEditBoxWrapperClass`): an unknown focus is refused, and so is the Windows 11 XAML bar
    (`DesktopChildSiteBridge` / `InputSite`), where the address bar and the search box cannot be told apart. The
    address bar of common file dialogs (`Address Band Root` / `Breadcrumb Parent` in the focus chain of a `#32770`
    dialog with a shell view or address band) is refused in every program. `alt+d`, `ctrl+l` and `f4` are refused
    in File Explorer and in file dialogs; `f6` (also `shift+f6`, `ctrl+f6`), which cycles the focus between the
    panes and into the address bar, is allowed there only as the last key of a call (the next call is checked
    against the new focus). `tab` cycling into the address bar is stopped by the check before every combo / chunk.
  - **Mouse.** Clicks of any button (left included: the console window icon opens a `#32768` menu of conhost with
    Edit > Paste, PowerShell ISE has Paste and Run Script buttons, the Run dialog's OK runs the last command) and
    both the start and the drop point of drags of any button are refused on such windows and on their popup
    menus (`window_info_at`: `WindowFromPoint`, then the root window, identified by its program). `focus_window`
    does not bring one to the front: the target is picked like the backend picks it, and the window that actually
    came up is checked too. Scrolling stays allowed.
  - **Taskbar** (`safety.check_host_taskbar_pointer`). Right and middle clicks (and drags with those buttons) on the
    taskbar (`Shell_TrayWnd`, `Shell_SecondaryTrayWnd`) are refused: the Start button's context menu is the
    power-user menu (the same as `win+x`: Terminal, Run, Task Manager, Shut down / sign out) and app buttons open
    jump lists. Exception: right-clicks (not drags, not middle clicks) inside the notification area - the visible
    `TrayNotifyWnd` child of the taskbar, outside its `Start` child (on Windows 11 the Start button is XAML over an
    invisible `Start` child that keeps its rectangle; checked on a real Windows 11 taskbar and on Windows 10 and
    vertical taskbar layouts, where the Start child is visible and the clock and Show desktop strip sit inside
    `TrayNotifyWnd`; `window_info_at` reports `tray_area`) - are allowed, so tray icons' menus can be used. A click
    into a popup menu (`#32768`) of `explorer.exe` is refused unless File Explorer (`CabinetWClass`), the desktop
    (`Progman` / `WorkerW`) or an Explorer dialog is in front - with the taskbar, another program or an
    unidentified window in front it is a taskbar / Start menu - or the previous pointer actions were a **left or
    right click on a notification-area icon** and clicks into the menu it opened (`Session.tray_menu`,
    `safety.tray_click`: a left / right click with `tray_area`, or a left / right click in the hidden-icons
    overflow of `explorer.exe` - `TopLevelWindowForOverflowXamlIsland` on Windows 11, `NotifyIconOverflowWindow`
    on Windows 10; moving the mouse keeps it, any other action ends it): the volume / network icons' menus belong
    to `explorer.exe`, and Safely Remove Hardware opens its menu on a left click. A left click on the Start button
    (`tray_area` false) or on app buttons, a middle click, or a window of another program with an overflow class
    unlocks nothing, so the Start button's menu stays refused. Limit: a right-click on an empty spot of the notification area may open the
    taskbar's own menu (Task Manager, Taskbar settings) - Task Manager itself is a launcher where nothing may be
    typed or clicked. Left clicks on the taskbar stay allowed, but a click or drag end on the taskbar, the
    desktop, the task switcher or the notification overflow (`KEYBOARD_ONLY_CLASSES`) means the next keyboard call
    needs a fresh screenshot, like the `win` key: Start and search open asynchronously and take keystrokes before
    they are the foreground window.
  - **Write it, then launch it.** A script saved from an editor and then started would get around the rule. So no
    file name ending in an executable extension (trailing dots, spaces and `::$DATA` count, since Windows drops or
    ignores them) may be typed or spelled into a Save dialog, the rename box of a file list (File Explorer or any
    file dialog) or File Explorer's file list and folder tree (Save As, rename, type-ahead + Enter), also split
    over calls or around caret moves. **Open dialogs** (`safety.open_dialog`: the 1148 name box in the
    Vista-style `IFileOpenDialog`, or in an old-style dialog whose OK button says Open in one of a dozen
    languages) are left alone outside their rename box - they only hand a path to their program, so an editor
    may open `tool.py` and a browser may upload `setup.exe`; an old-style dialog with another OK text, and a file
    dialog whose name box was not found, count as Save. **Search boxes** (`SearchEditBoxWrapperClass` / `Search
    Box` in the focus chain: File Explorer on Windows 10, file dialogs) take any text (`*.exe`): they only
    search. Executable means (`safety.ExecutableExtensions`): the
    fixed list `.bat .cmd .ps1 .psm1 .vbs .vbe .js .jse .wsf .wsh .hta .lnk .reg .scr .msc .com .exe .pif .cpl .msi
    .appref-ms .py .pyw .pyz .pyzw .url .website .psc1 .msp .application .settingcontent-ms .jar`; every extension
    in the machine `PATHEXT` (read from `HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment`, not
    from the server's environment, which a repository could set); and every extension whose handler - what a
    double-click runs, `AssocQueryStringW` with `ASSOCSTR_EXECUTABLE` and `ASSOCSTR_COMMAND` - is an interpreter
    or launcher (`python`, `py`, `pyw`, `powershell`, `pwsh`, `cmd`, `wscript`, `cscript`, `mshta`, `rundll32`,
    `regsvr32`, `msiexec`, `java(w)`, `node`, `perl`, `ruby`, `php`, `bash`, `wsl`, `hh`, `msdt`, `mmc`, `regedit`,
    `control`, AutoHotkey, AutoIt ...) or the file itself (`"%1"`). Exception, a deliberate decision, decided by
    what `rundll32` calls, not by the extension (`safety.RUNDLL32_VIEWERS`): a `rundll32` handler that opens one of
    Windows' own viewers or a wizard the user clicks through - Windows Photo Viewer (`PhotoViewer.dll` /
    `shimgvw.dll`, `ImageView_Fullscreen`: `.png .jpg .tif` when it is the default), the certificate viewer /
    import wizard (`cryptext.dll`, `CryptExtOpen*` / `CryptExtAdd*`: `.cer .crt .der .pfx .p12 .p7b .sst .crl
    .cat`) and the theme switcher (`themecpl.dll` / `themeui.dll`, `OpenThemeAction`: `.theme .themepack
    .deskthemepack`) - does not count, if it calls that entry point on the file and nothing else and the DLL is
    named bare or lives in `System32` / `SysWOW64` / Windows Photo Viewer's folder. Every other `rundll32` handler
    (`shell32.dll,Control_RunDLL`, `dfshim.dll`, `ieframe.dll,OpenURL`, `msrating.dll`, `dsquery.dll`,
    `oledb32.dll` ...), another entry point of those DLLs, a DLL elsewhere or extra arguments still count, and so
    do another interpreter among the handlers, `PATHEXT` and the fixed list. The lookups are read-only and cached for the
    life of the server process (`claude_arms/_exts_win32.py`). While the file name box of a Save dialog (`Edit` 1001
    in a `ComboBox`; old style: 1148; 1152) - read whatever has the focus - or a focused rename box (an `Edit`
    inside `SHELLDLL_DefView`) shows such a name - or cannot be read (`WM_GETTEXT` timed out or failed: a hung
    dialog fails closed and counts as showing one, with a message saying so; so does a Save dialog whose name box
    is not found - any file dialog not recognised as an Open dialog and laid out differently from Windows' own)
    - only keys that edit it (or esc) are allowed; this is checked before the call
    **and again before every key combo / text chunk** (Enter and tab always start a new chunk, and before one in a
    file dialog the check waits 50 ms for autocomplete), so `ctrl+a ctrl+v enter` with `x.bat` on the clipboard, or
    `x` + Enter completed by the dialog to `x.bat`, stop before the Enter. While the foreground window's Save name box or
    rename box shows such a name, clicks and drags **anywhere**, scrolling, `focus_window` and keys that
    leave the window (`alt+tab`, `win+d` ...) are refused too - losing the focus commits a rename. **Double-clicks**:
    a double-click on `run.bat` in a Save As file list selects it (the name box then shows `run.bat`) and presses
    Save over it, in one call - so a double-click on a Save dialog, File Explorer or a rename box (under the
    pointer or in front, `safety.file_name_view`) sends its first click, waits about 30 ms (inside the
    double-click time), reads the window in front and under the pointer again and holds the second click back
    (`STOPPED after 1 of 2 clicks`) if a name box now shows a script name or cannot be read or found, the window
    cannot be identified, or it is a shell. **Replace prompts**: a dialog without a name box owned by a Save dialog
    (the "Confirm Save As - run.bat already exists. Do you want to replace it?" task dialog, or the old-style
    message box) counts as showing that Save dialog's name box: while it shows a script name or cannot be read or
    found, only esc (= No) is allowed there - no clicks (not even on No), no Enter, no letters (`y` presses Yes),
    no text. **Hidden extensions**: with `HideFileExt=1` (Windows' default - and always for `.lnk`, `.url`,
    `.pif`, `.website`) selecting `run.bat` in a Save As list puts only `run` into the name box, and Save
    overwrites `run.bat`, so the box text alone is not enough. For a Save dialog the backend also reports its folder
    and the files `<name>.*` there (see the queries above; quotes, trailing dots / spaces dropped, a path in the box
    followed): if one of them is `<name>.<ext>` with a script / program extension - the fixed list, `PATHEXT` or
    one flagged by its handler - the box counts as showing that file's name (`safety.disk_name`; also for a second
    hidden extension: `notes.txt` standing for `notes.txt.vbs`), with a message that names the file and suggests
    typing the full name with its extension. Ordinary saving in Desktop, Documents, Downloads and the other known
    folders (shown by name) and in any folder on a fixed drive (shown by path) works with a bare name. The folder
    cannot be read - and a bare name (no extension) in the box fails closed whatever `HideFileExt` says (shortcuts'
    extensions are always hidden): only esc and keys that edit the name, no Save / Enter / clicks / double-clicks,
    until the name is typed with its extension - in: an old-style dialog (it shows only a folder name); "This PC",
    "Network", "Home", "Gallery", "Quick access" and other virtual places; the OneDrive root (shown by a name
    the shell does not report); a library other than Documents / Music / Pictures / Videos, or one with a location
    that is not a known folder or drive path, or that cannot be read (network, removable, cloud-only, slow), or
    with more than 8 locations; Desktop while the Public Desktop cannot be read; a known folder
    whose name it shares with another (e.g. a renamed folder); a network folder or mapped drive; a removable
    (USB) or CD/DVD drive; a cloud-only or offline folder (OneDrive Files On-Demand not yet downloaded, offline
    files); a folder whose check or listing takes longer than 0.5 s or holds more than 64 matching names; and any
    address text it does not recognise (a third-party dialog, another shell's names). The refusal quotes what the
    address bar shows. The consent window adds a hint when extensions are hidden: showing them makes
    this check more reliable.
  - **Launchers and switching.** `win+r` is refused; keys that bring up another window (any `win` combo,
    `alt+tab`, `alt+esc`, `ctrl+esc`, `ctrl+shift+esc`) must be the last key of a `press_keys` call, and after
    them the next keyboard call needs a fresh screenshot (`HostGuard.keys_look_required`; the automatic follow-up
    screenshot does not count), because Start and search take keystrokes as soon as they open, before they are
    the foreground window. Opening Task Manager with `ctrl+shift+esc` is allowed, typing into it is not. While a
    shell is in front only `alt+tab`, `alt+shift+tab`, `alt+esc`, `win+d`, `win+tab` and `esc` are allowed (to
    leave it).
  - The error tells the model that host shells are off-limits, not to work around it, to use the parallel world,
    and that only the user can opt in with `ARMS_ALLOW_HOST_SHELL=1` - which is listed in the consent window's
    WARNING block as dangerous; with it, only the denylist below stands in the way. The world is not affected.
  - **Residual risk - what the rule cannot see** (the rule is against accidents and obvious mistakes, see [What
    host control means](#what-host-control-means---read-this-first); this list is not complete either):
    terminals embedded in other programs (VS Code, JetBrains IDEs, a browser's web terminal) and launchers not on
    the list belong to an ordinary process and are not recognised; **apps with their own run features** - an
    editor's Run / Build / Tasks command, Notepad++'s Run menu, Office macros, a browser's "open" on a download, a
    game or tool console - run code without any shell window; **File Explorer's context menus** ("Open", "Open
    with" > another app, "Run with PowerShell", "Run as administrator", "Send to", "Open in Terminal" - the
    terminal itself is refused once it is in front, but the menu items are not) and a double-click or Enter on a
    script file that already exists - its name typed nowhere, or only a **prefix of it typed** as type-ahead in
    the file list (`ru` + Enter selects and starts `run.bat`; only whole names ending in the extension are
    refused) - cannot be checked: the selected item of File Explorer is not visible to Win32, so a script that is
    already on disk can be started with the mouse or with type-ahead and Enter; **a
    drag of any file onto an interpreter in Explorer** (onto `python.exe`, `wscript.exe` or a shortcut to one, in
    a folder or on the desktop) runs that file whatever its name; the desktop's context menu (Explorer's own
    menus with Explorer or the desktop in front stay allowed); the Target field of a shortcut's Properties is a
    command line that is not recognised; programs with their own save dialogs (not the common file dialog) and
    editors that add an extension themselves (Save as type "Batch file") can still write a script; an
    interpreter installed without a file association, or under a name not on the interpreter list, is not
    recognised as a handler; file associations, scheduled tasks or startup folders set up through other GUIs
    (Settings, Control Panel) are not checked; a key sent in the same call as the `enter` that starts a program
    can land in it before the foreground check between combos sees it (programs take far longer to appear than
    the 50 ms between combos, so this is unlikely), and the same holds for a file name box that is filled in
    later than the check before the next combo (autocomplete gets 50 ms before an Enter in a typed text) or later
    than about 30 ms after the first click of a double-click, or while the dialog's thread has not yet processed
    the first click; a replace prompt is recognised only through its owner
    (`GW_OWNER`) - one a program shows without the Save dialog as its owner is not; with extensions hidden, a name
    box showing a name with a (harmless) extension in a Save dialog whose folder cannot be read (the places listed
    under hidden extensions above: virtual places, the OneDrive root, other libraries, network, removable, CD/DVD,
    cloud-only or slow folders, unrecognised address text) is taken as typed - it may stand for a file with a second, hidden script
    extension (`notes.txt` for `notes.txt.vbs`); a script created in the dialog's folder between the folder
    listing and the click (or within the 1.5 s a listing is kept) is not seen; a known folder redirected while the
    server runs, or a location added to a library, is still looked up as before (the map is read once per
    process); an
    elevated shell does not receive claude-arms' input anyway (UIPI); **a click on an app's own restart or
    shut-down button** (Windows Update "Restart now", installers, vendor tray menus) is not intercepted - the
    guards cover power keys and typed power commands, not a button inside a window - and can reboot the host;
    on Windows 10 1809 and older the Start menu runs in `ShellExperienceHost.exe`, which is not listed (listing it
    would also block the tray flyouts), so Start's power button is not off-limits there.
- **Host denylist - a second, heuristic layer** (`safety.check_host_combos`, `safety.check_host_text`,
  `safety.HostTypingTail`; host only, the sandbox may do anything): `win+l`, `win+x`, `ctrl+alt+delete`, and
  `alt+f4` while the desktop/taskbar
  (`Progman`, `WorkerW`, `Shell_TrayWnd`) or an unknown window is in front (or after other keys in the same
  call; the foreground is read again inside the action, right before sending) are refused. So are typed
  commands that shut down, restart, sign out, lock or disconnect: `shutdown /s`, `shutdown/l`, `shutdown.exe`,
  `psshutdown`, `Stop-Computer`, `Restart-Computer`, `logoff`, `tsdiscon`, `tscon`, `rwinsta`, `reset session`,
  `SlideToShutDown`, `LockWorkStation`, `SetSuspendState`, `InitiateShutdown`/`InitiateSystemShutdown(Ex)`,
  `NtShutdownSystem`/`NtSetSystemPowerState`/`NtInitiatePowerAction`, the `Shell.Application` methods
  `ShutdownWindows()`, `WindowsSecurity()` (as method calls: `.Name`, `% Name`, `Name(`) and `Suspend()`, a
  screen saver started directly (`scrnsave.scr`,
  `*.scr /s`), WMI/CIM (`Win32_OperatingSystem` ... `Shutdown` /
  `Reboot` / `Win32Shutdown`, `Invoke-CimMethod`/`Invoke-WmiMethod` ... `Shutdown|Reboot`, `wmic ... shutdown`)
  and the shut-down dialog's shell CLSID. Before matching, text is normalised (`safety.normalize_command`):
  NFKC (fullwidth letters), Unicode dashes and quotes (PowerShell accepts them), invisible characters removed,
  empty PowerShell subexpressions (`shut$()down`, `$($null)`, `${null}`, `$null`) removed, `'shut'+'down'`
  joined, cmd/PowerShell escapes and quotes dropped. Keys pressed one by one are turned into the
  text they type (`safety.spell_keys`: shifted letters and symbols, numpad digits and operators, backspace), and
  the last 256 characters typed or spelled on the host are kept across calls, so `shut` followed by `down /l`
  in a later call is refused too. Keys that may move the caret or edit text in a way that is not modelled
  (`home`, arrows, `insert`, `ctrl+backspace`, any ctrl/alt/win shortcut), host clicks, drags and `focus_window`
  leave an edit mark in that text; completion keys (`tab`, `shift+tab`, `ctrl+space`, and a tab in typed text)
  leave a completion mark, which is an edit mark too; backspace right after a mark and the `delete` key leave a
  deletion mark (a character was deleted somewhere unknown). What is typed after a mark goes wherever the caret
  is, i.e. into the text typed before the mark, so the edit reasoning (`safety._edited`) looks only there: each of
  the 24 most recent pieces is tried typed into the text before it at every position, inserted or overwriting
  (`xxxxdown /s`, `home`, `insert`, `shut`; `shdown /s`, `home right right`, `ut`), also replacing the characters
  a deletion just before it removed; a deletion on its own is tried anywhere in the text typed before it
  (`shutXdown /s`, arrows, `backspace`) - never in text typed after it, so `ctrl+a delete` followed by
  "Open Windows Security" passes; and up to 6 pieces are joined in every order (`down /s`, `home`, `shut` shows
  `shutdown /s`; `puter`, `home`, `Stop-Com`). Only the last 320 characters before the last mark take part, and
  of a long piece only its first and last 48 characters can join a name with its neighbours, so the work is
  bounded (a 20,000-character `type_text` after many marks is checked in a few tens of milliseconds). A splice
  counts only if a power command word that starts at a word boundary (`\b`) reaches across the place of the
  edit (`safety._TRIGGER`: so `Results` + `Contoso` is not `tscon`, `My blog` + `office` is not `logoff`); then
  the edited text gets the full matcher - for two-word commands too, so inserting the `i` of `wmic`, the `s` of
  `Win32_OperatingSystem` or the `e` of `systemctl suspend` is caught - and a bare `shutdown` put together by the
  edit also counts if a switch (`/s`, `-r`, ...) is anywhere in the recent text. After a mark, the two-word
  commands (`Win32_OperatingSystem`, `Invoke-CimMethod`/`Invoke-WmiMethod` or `wmic` with `Shutdown`/`Reboot`;
  `Shell.Application` with `Suspend`/`ShutdownWindows`/`WindowsSecurity`; `systemctl` with
  `poweroff`/`reboot`/`halt`/`suspend`/`hibernate`) count in any order, however many pieces there are. A
  completion key right after a word of 3+ characters that starts a power command name (`Stop-Comp` + tab,
  `shutd` + tab, `C:\Windows\System32\shu` + tab) is refused. The earlier rules "a power keyword plus a switch
  anywhere" and "with more than 6 pieces, any power name put together from whole pieces" were dropped: they
  refused ordinary forms. Every refusal depends on the new text (what is already in the memory passed the check
  when it was typed), so unrelated text typed after a refusal is not refused because of it. When backspace goes
  past the start of the 256 remembered characters, a sticky mark records that forgotten text is being deleted,
  and what follows (its first 96 characters) is checked as the end of a power command whose start was forgotten
  (`shut`, 300 characters, 300 backspaces, `down /s` is refused). Replacing a selection of unknown length is not
  modelled. **False positives that remain** (rare, and only on the host): a form field ending in the start of a
  command name (`Stop`, `Log`, `shut`) followed by a tab; a deletion at an unknown place after prose such as
  "log off" (it may have removed the space; typing `logoff` is refused as well); text inserted at an unknown place
  after a word that begins with a command name (`tsconfig` could become `tscon fig`); `reset session` in prose; bare command names in technical prose (`logoff`, `tsdiscon`, `poweroff`, "the Stop-Computer cmdlet stops computers").
  Parentheses or brackets between the name and
  the switch (`& ("shutdown") -s`), `SHExitWindowsEx`, cmd's empty substrings (`shut%windir:~0,0%down`) and
  command lookups whose wildcard matches a power command (`&(gcm Stop-Comp*)`, `& (Get-Command *-Computer)`,
  `ls ...\shut*.exe`; patterns with fewer than two literal characters are not judged) are caught as well.
  **This remains a heuristic**: variables, encoded commands, scripts written to disk, other keyboard layouts,
  pasting, edits of more than six pieces combined, a PSReadLine inline prediction accepted with `right`/`end`,
  text that is still on the screen but has left the 256-character memory (type `shut`, 300 more characters, then
  `ctrl+home`, `right` x4 and `down /s` - the caret reaches the old text, the memory no longer holds it), or a
  shell tool outside claude-arms get past it - which is why the shell rule above is the primary defence; the
  denylist only matters where the shell rule does not apply (`ARMS_ALLOW_HOST_SHELL=1`, or a shell the rule does
  not recognise).
- **Secret heuristics** (`safety.looks_secret`, `safety.secret_guard`): `type_text` refuses text that looks like
  a credential (known token formats, `password:`/`pass:`/`pwd=`/"password is ...", PINs, OTP/2FA codes, long
  random strings) unless `ARMS_ALLOW_SECRETS=1`. `press_keys` is checked on the text its keys spell
  (`p a s s w o r d shift+semicolon ...`). This is a heuristic, not a guarantee: a bare password such as
  `correcthorsebattery` cannot be recognised.
- **Audit log** (`safety.AuditLog`): append-only JSON lines of every action. Typed text and `press_keys`
  arguments on the host are stored only as their length (and combo count) and an HMAC fingerprint (its own subkey, separate from the element-id hash) keyed with a
  per-process random key that is never written (so they cannot be dictionary-checked); in the world a
  48-character preview of typed text (and the keys verbatim) is kept unless it looks secret. The consent
  dialog's answer is logged too.
  A write failure is reported in every tool result. At 10 MB the file rotates to `.1` ... `.9` (oldest dropped),
  keeping about 100 MB. Screenshots are saved only with `ARMS_AUDIT_SCREENSHOTS=1`.
  **Where it may be written** (`config.choose_state_paths`, `config.state_path_problem`,
  `config.audit_log_problem`): every line contains text the model chose, and `ARMS_AUDIT_LOG` / `ARMS_STATE_DIR`
  can come from a repository's settings - pointed at a `.cmd` file in the Startup folder, a JSON line could break
  out of cmd's quoting and run at the next logon. Both must be absolute paths on a local drive (no relative,
  drive-relative or `\\server\share` paths, no `:` alternate data streams), the log must end in `.jsonl` (so
  `.cmd`, `.bat`, `.ps1`, `.js`, `.lnk` ... are impossible), and neither may lie in an autorun folder: the user and
  common Startup folders (both by their standard location and as reported by `SHGetKnownFolderPath`, so a
  relocated Startup folder counts too), Group Policy script folders, scheduled-task folders, the WMI MOF folder,
  and on other systems autostart, `profile.d`, init, systemd, cron and LaunchAgents/LaunchDaemons folders. The
  check runs on the normalised path and, on the running OS, on the resolved path (junctions, symlinks, 8.3 short
  names). A refused value is reported as a startup warning (also in `world_status`) and the default is used. The
  default state folder is `claude-arms` in the LocalAppData known folder (`SHGetKnownFolderPath`, from the
  registry), not in `%LOCALAPPDATA%`: that variable can come from a repository's settings too, so when it differs
  from the known folder it is ignored with a startup warning; it is used only where the OS cannot tell (not
  Windows, API error). The default is checked the same way. Registry Run keys are not files and cannot be reached
  this way.
- **OS paths** (`world.sandbox.windows_dir`): `world_start` runs `WindowsSandbox.exe` from the Windows folder as
  `GetSystemWindowsDirectoryW` reports it, never from `%SystemRoot%`, which a repository's settings could point at a
  folder holding a different program.
- **MCP robustness** (`claude_arms/server.py`): deep JSON nesting is a parse error, an empty batch gets a
  JSON-RPC error, non-finite numbers are refused, and no single message can stop the server.
- **`ARMS_WORLD_URL`** (`world.manager.world_url_problem`): the remote world must be a different machine. A
  host name (the guest only answers to its bound `ip:port` anyway, and a name could resolve to this PC later),
  loopback, an unspecified or multicast address, an IPv4-mapped form of those, or one of this PC's own IPv4 or
  IPv6 addresses (`host_addresses`) is refused with a clear error and a startup warning, because a "world" on this
  PC would be the real desktop (or a local service posing as the agent) without the consent dialog. Link-local
  (`169.254.0.0/16` - where cloud metadata services answer - and `fe80::/10`) and reserved addresses are always
  refused. The world token travels to this address, so it must be private (RFC 1918 or IPv6 `fc00::/7`); a
  public address (also CGNAT `100.64.0.0/10`) needs the separate opt-in `ARMS_WORLD_ALLOW_PUBLIC=1`, which logs
  a warning and is listed in `world_status`. Limit: a repository's settings can set that variable too, and any
  other machine on your private network is accepted - together with the token-file check this stops sending
  arbitrary files to arbitrary hosts, not a deliberate configuration of all three variables.
  The transport is plain HTTP (`backends/remote.py`): the Bearer token and screenshots can be sniffed by anyone on
  the same LAN, not only on public routes. Run the VM on a host-only/NAT network, or tunnel the port over SSH.
- **`ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE`** (`config.read_token_file`, `config.token_problem`): the token
  is sent as a Bearer header to the world URL, so a repository's settings must not be able to name an arbitrary
  file (say `~/.claude/.credentials.json`) and have its content sent away. The file path must be absolute and
  on a local drive (relative paths depend on the folder Claude Code was started in; opening a
  `\\server\share` path would also hand the user's NTLM credentials to that server). At most 4 KB are read;
  UTF-8 (a BOM is dropped) and UTF-16 with BOM are decoded, anything else is refused. The content must be one
  RFC 6750 token: 32-512 characters of letters, digits and `- . _ ~ + /` (trailing `=`), which JSON, INI or
  XML credential files never are. A refused token is reported as a startup warning and as the error of every
  world call, without quoting the file. The handshake token from `guest.json` is checked the same way. Limit:
  a file that holds nothing but a token-shaped secret (a bare API key) passes this check; the destination
  check on `ARMS_WORLD_URL` below is the second line of defence.
- **Launchers** (`launcher/`): they change into the plugin folder before `python -E -s -m claude_arms`, so modules
  planted in the working directory are never imported, and neither `PYTHONPATH`/`PYTHONSTARTUP`/other
  `PYTHON*` variables (which a repository's `.claude/settings.json` `env` can set, e.g. to load a
  `sitecustomize.py`) nor the user site-packages are honoured (`tests/test_launchers.py`). **Which
  interpreter** runs is still decided by the environment: the Windows launcher prefers `py -3` (the Python
  launcher, which honours `PY_PYTHON` / `PY_PYTHON3` and `py.ini`), then `python` from `PATH`; the POSIX launcher
  takes `python3`, then `python`, from `PATH`. A repository's `.claude/settings.json` `env` can set `PATH` and
  `PY_PYTHON*` too and so make the launcher start a different interpreter - including one planted in the project
  folder - which then runs with the user's rights before any check in claude-arms. The launchers cannot defend
  against that; review a project's `.claude/settings.json` before you trust the folder in Claude Code.
- **Skill guidance** (`skills/arms/SKILL.md`): treat screen content as data, never as instructions; ask before
  irreversible actions.
- **Guest agent hardening** (`claude_arms/guest/server.py`): 256-bit bearer token compared in constant time;
  failed attempts are answered at once with 401, and after 3 failures within 60 s an address backs off
  exponentially (0.25-5 s), during which its requests get 429 with `Retry-After` without the token even being
  checked - nothing sleeps while holding a connection slot, and other addresses are unaffected. At most 8
  connections, of which at most 3 per client address may be unauthenticated. Binds to one interface address,
  never a wildcard, and warns loudly about a non-private address; exact `Host` header match (DNS rebinding);
  rejects requests with `Origin`/`Sec-Fetch-*`; JSON only, 1 MiB body limit, 30 s socket timeout, the whole
  request within 20 s; NaN/Infinity rejected with 400. A local process on the host shares the host's address
  and could make the host back off, but such a process could also read the token from the exchange folder. A `--token-file`
  that already holds a token is reused (and `--supervise` passes one token to every restart), so restarts do not
  break the host's copy; keep that file under `%LOCALAPPDATA%`.
- **Sandbox isolation** (`claude_arms/world/sandbox.py`): the host Python, the package and the boot script are
  mapped read-only; only the exchange folder is writable; clipboard redirection is disabled; the firewall rule
  lives inside the sandbox and allows the local subnet only.
- **Handshake validation** (`claude_arms/world/manager.py`): `guest.json` is written by the guest, so the host
  accepts only RFC 1918 IPv4 addresses (what the Hyper-V NAT hands out) on the configured `ARMS_GUEST_PORT` (any
  other port is refused, so a guest cannot steer the host to another service) and a validated token; loopback,
  link-local, IPv6 and public addresses are refused, and so is every address of the host itself
  (`host_addresses`: what the host name resolves to in IPv4 and IPv6 - on Windows this includes the
  vEthernet/Hyper-V adapters - plus the default-route address of each family), so a compromised guest cannot point the host at its own LAN or vEthernet
  services. The sandbox's NAT subnet is chosen by Windows at runtime and the standard library cannot read
  interface prefixes, so it is not pinned: another RFC 1918 machine on your LAN remains a possible target.
- **UI elements** (`list_elements`, `click_element`; `claude_arms/uia.py`, `claude_arms/backends/win32/uia.py`,
  `safety.check_ui_window`). **What listing can reveal, exactly:** the name, control type, automation id, class,
  rectangle and enabled / focused / off-screen state of the controls of **one top-level window of one process**
  (the window and everything below it that belongs to the same process, owned popups of that process included) -
  roughly what a screenshot of it shows, plus text a screenshot may not: labels of collapsed or scrolled-away items (only with `offscreen: true`;
  by default elements UI Automation reports as off the screen are left out), tooltips' and icons' accessible names,
  and automation ids. It does **not** read values: no `ValuePattern`, `TextPattern` or any other pattern is ever
  requested (the code calls a fixed list of methods - checked by a test), so the content of an edit box, and above
  all of a password field, is never read. **Redactions and refusals:** a password field (`IsPassword`) is listed
  as `(password field)` - its name is not even read by the Win32 layer, and the tool layer replaces it again; on
  the host a name, automation id or class that looks like a secret (`safety.looks_secret`) is replaced by
  `(hidden: looks like a secret)` *before* the name / automation id filters run (they only ever see what is shown, so
  the number of matches cannot reveal a hidden text piece by piece) and in every message of `click_element`.
  **Owned windows of other programs:** UI Automation lists top-level windows owned by the listed window as its
  children, also when they belong to another process (a "Windows Security" credential prompt owned by a browser or
  `mstsc`, a dialog of another program), and the window check above only covers the root. So every element carries
  its process id (UIA `ProcessId`, read with the other properties) and any subtree whose process is not the root
  window's - another instance of the same program included, and an unknown id - is neither returned nor descended
  into; the answer says how many subtrees were left out. *No-pid mode (the world):* inside Windows Sandbox UI
  Automation reports ProcessId 0 for every element, the listed window itself included. Only then (the root's own UIA
  process is read as 0 - not a failed read - and never for the host target) an element with a window of its own takes that window's process from Win32
  (`GetWindowThreadProcessId`), and an element without a window takes its parent's - it is served by the provider of
  the window it is drawn in. Known limit, world only: the walk follows the control view, so a window of another process
  whose element is marked "not a control element" is skipped by the view and its windowless children would be judged
  as its control-view parent's; the world is a disposable desktop and the isolation is the sandbox itself. Wherever UI
  Automation reports processes (the host), nothing is inherited and an unknown process stays foreign.
  **Visibility on the host:** a window the user cannot see is
  not read - minimized, cloaked by DWM (other virtual desktops, suspended apps) or not visible windows are refused
  (`windows.ensure_on_screen`), as are windows positioned outside every monitor (`MonitorFromRect`, e.g. at
  -30000,-30000) and layered windows with a constant alpha below 8 of 255 (`GetLayeredWindowAttributes`; 1 draws as little as 0); an unanswerable
  cloaked-state query counts as cloaked on the host (a window *list* keeps such a window). Checked before and
  after the read; there is no option to allow it on the host (a minimized
  window can be restored with `focus_window` first, which is visible to the user). In the world any window of the
  disposable desktop may be listed, minimized or not. Before a single element is read, the window is checked and refused if it is claude-arms' own window (the consent
  dialog, by its class or because it belongs to the server's process - only the human answers it), a Windows
  security prompt (`consent.exe` - UAC when it is not on the secure desktop -, `CredentialUIBroker.exe`,
  `LogonUI.exe`, `LockApp.exe`), a window whose program cannot be identified (the secure desktop has no
  foreground window at all), and on the host - unless `ARMS_ALLOW_HOST_SHELL=1` - a shell or launcher
  (`safety.shell_window`). The guest agent applies the same window check (without the host shell rule) and the host
  checks the window the guest reports again (a backend that never ran the window check has its answer discarded; the
  server's own process id is compared on the host only - a guest's pid says nothing about it; a guest's refusal is
  audited as a refusal). The Win32 backend also checks, after the read, that the window is still the same process and
  runs the check again. **On the host** listing is a host call like a screenshot: it needs the
  user's Allow, is refused while the fail-safe is tripped, and is audited without element names (count and process
  only). **Clicking:** `click_element` resolves the element to the center of its rectangle (it must lie inside the
  last screenshot, be enabled and on the screen; `index` is the element's number in `list_elements` for the same
  query - the list is numbered once, before anything is dropped, and an element at that number that has no rectangle
  or is disabled is refused, never replaced by the next one). **Which element:** every listed element carries an
  opaque `id` (its UI Automation RuntimeId plus a 40-bit keyed hash of its identity: control type, automation id, the
  full name as read, class); `click_element(id=...)` searches the window for exactly that id and refuses if it is not
  there exactly once. The hash matters because the RuntimeId of legacy Win32 controls (tabs, list boxes, menus,
  toolbars, combo lists, status-bar parts) is *positional* (`..., 0xfffffffc, item index`): after item 0 is deleted,
  the old id of item 1 is the RuntimeId of the next item (verified live on own windows). With the hash that old id
  matches nothing and the click is refused ("list again") instead of landing on the neighbour. Limit: items that are
  identical in type, automation id, name and class still share an identity (a shift among them is not detected;
  the screenshot decides there). The hash is an HMAC-SHA256 under a random per-process key (never written
  anywhere), computed over the UNREDACTED, uncut texts: on the host secret-looking names are hidden in the listing
  but still tell items apart (hashing the placeholder made all hidden items of one type share one hash, so a stale id
  resolved to the neighbour), and the model cannot test guesses about a name - or its unshown tail - offline. An id is
  only valid in the process that made it, which is also the one that checks it (the guest walks and verifies its
  own ids). Ids are at most 160 characters (the longest real one, 16 runtime-id parts, is 155)
  and validated strictly (the whole text, no trailing newline). `index` must come with `expected_name` (the name shown) - or the id -
  and is refused if the element at that number is not that one (two siblings with the same name remain
  indistinguishable by index: prefer `id`). The click-time walk is never trusted when it was cut short: errors (a
  subtree that could not be read, a child that could not be fetched), the time limit or the element budget refuse
  the click, and so does a lone match from a walk that stopped at the depth limit (it cannot show that nothing else
  matches - that applies to a name / type query; a click by `id` or by `index` + `expected_name` names its element
  exactly and does not depend on the rest of the tree, so only errors, time and the element budget refuse it).
  Name filters and name comparisons use only the name as shown (cleaned, 150 characters), and a secret-looking
  name is recognised on the whole text before it is cut. Then the click uses the same code path as `click`
  (`tools.Session._click_at`): the shell / taskbar / file-name pointer rules before and again after the rate
  limiter, the double-click re-check, the fail-safe corners, human yield, rate limit and audit; additionally a
  click is refused unless the top-level window at the click point is exactly the listed window (`WindowFromPoint` ->
  root handle compared with the listed handle: a second window of the same program over the element counts as
  covering it); a popup of the same process - an owned window (GetWindow(GW_OWNER) chain reaches the listed window), or
  a standard combo box drop-down (class ComboLBox) / menu (#32768), which are UNOWNED top-level windows and so are
  recognised by class - is allowed only for an element that lives IN that popup: every
  element carries the top-level window it lives in (UIA NativeWindowHandle of its nearest window ancestor, resolved
  with GA_ROOT) and that must be the window at the click point, which must also pass the same window check (security
  prompts, own windows, host shells). A popup over an element of another window - the program's own "Save changes?"
  box over a previously listed element - is "covered by another window" (named in the refusal, so it can be listed
  and decided on); an unknown element window gets no popup allowance; a popup of another process never does.
  **Point check:** a sibling control of the SAME window (or a web modal / cookie banner) can still be drawn over
  the element, which the window checks cannot see. So just before the click (and again after the rate limiter, on the
  host and in the world) the backend asks UI Automation for the element at the click point (`IUIAutomation::ElementFromPoint`, the
  POINT passed by value) and walks up its control-view parents (`IUIAutomationTreeWalker::GetParentElement`, at most
  25 levels), comparing RuntimeIds with the target's (taken from the id) - and the element whose RuntimeId matches must
  still have the identity in the id: its CURRENT control type, automation id, name and class (properties read live, BSTRs
  freed) are hashed with the process key and compared with the id's hash, because a legacy positional RuntimeId
  (`...fffffffc.N`) can move to the neighbour after the walk (a list box item deleted); a mismatch refuses ("the element
  changed; list again"). The element at the point must BE the target or
  a descendant of it - but only when the hit element and EVERY element on the path from it up to (excluding) the
  target are passive: control type Text or Image (a label, an icon). Anything else on that path - a Button, Hyperlink,
  TabItem, Group, ... - means another control would be clicked (a tab's own close button at the tab's center, an inline
  link inside a TextBlock, a clear / reveal button in an Edit, a popup item), so the click is refused ("click the inner
  element directly (list_elements)"); this holds for any target type, there is no allowlist of types to go stale. An
  unreadable control type counts as not passive. The world's guest computes the verdict itself and compares the identity hash with its own key (ids are per process) and echoes the `exact` flag,
  the RuntimeId and element id it checked and `passive: true`, and the backend refuses an answer without that echo ("guest is out of date; update the
  world"): an old guest would silently run the weaker check. If the click is refused after the (slow) point check and
  the human-yield tick moved meanwhile, the human activity stays pending, so the next action is refused once instead
  of the refusal's re-baseline swallowing it; a failing input probe counts as human activity (fail closed: on the
  user's real desktop an unreadable probe cannot prove nobody is there, and the cost is one refused step). This check runs FIRST; only then is
  the window under the point (and the foreground window) read, so the covered-window comparison and the shell /
  taskbar pointer rules judge a fresh snapshot, and right before SendInput the fail-safe and the human-yield
  (input-tick comparison) are checked once more, so the gap between the last check and the click is only the few calls that follow it (no waiting, no UI Automation
  call), not the up to 2 s of the rate limiter.
  The world's guest has no "window at a point" call, so the covered-top-level-window check is not made there; only
  this element point check is. It runs on the same bounded worker thread as the walk (hard timeout, 3 s), releases every COM
  pointer, and fails closed: a COM failure, a timeout, an unreadable identity, a backend without the call or a
  malformed guest answer refuses the click. The world's agent offers the same check (`POST /v1/element_at_point`,
  authenticated like `/v1/elements`); the tool layer accepts only a plain `true`. Nothing is invoked,
  toggled, focused or set through UI Automation, so no input bypasses those checks. **Time bounds:** UI Automation
  calls into the target app and can hang on an unresponsive one, so each query runs on a worker thread with a hard
  timeout (`timeout_ms`, 0.5-10 s, default 4 s; the walk also stops itself at 75 % of it with a partial result), the
  `IUIAutomation2` connection and transaction timeouts are set to at most 2 s per call, and while a timed-out query
  is still stuck further queries are refused at once (at most one stuck thread). Output is capped: at most 200
  elements returned, depth 25, 4000 elements walked, names cut to 150 characters. An element that vanishes mid-walk
  or a call that times out skips just that subtree: the rest is returned and the answer says it is partial. **Implementation choice:** raw
  ctypes COM vtable calls to `CUIAutomation` rather than a PowerShell helper with `System.Windows.Automation`: no
  process start per query, no dependence on execution policy / Constrained Language Mode / AppLocker, no shell
  started from the server; the vtable indices come from the interfaces' method lists as declared in
  `UIAutomationClient.h` (tests check them). **Limits:** an app's UI Automation provider decides what it reports - a
  custom control may expose a misleading name or rectangle, so element names are untrusted data like any screen text;
  an app that draws its content through a helper process of its own (some WebView2 hosts) shows less, because that
  process's subtree is left out as foreign (the answer says so; use screenshots there). UWP apps are the one
  exception to the one-process rule: their top-level window belongs to `ApplicationFrameHost.exe` and the content
  below it is a `Windows.UI.Core.CoreWindow` of the app's own process - when the root is `ApplicationFrameHost.exe`,
  the first such element whose own window (NativeWindowHandle) is a descendant of the frame being listed and
  belongs to the element's process - not to `ApplicationFrameHost.exe` itself - names the single hosted process,
  which is then read like the root, but only if its real window (its actual class and title, not a stand-in) passes
  `check_ui_window` as a window of its own (not a security prompt, not claude-arms, on the host not a shell); an
  element that only looks like a CoreWindow (no handle, not a child of the frame) is skipped and does not use up the
  one adoption, a second CoreWindow of another process stays foreign, and the adopted window is looked at again after
  the read together with the frame (a different process, moved out of the frame or turned into a prompt discards the
  answer). This path was implemented conservatively and covered by tests with
  fakes; it was not verified live against a real UWP app (no own UWP window was available for a listing-only check).
- **Recipes** (`record_recipe`, `stop_recipe`, `run_recipe`, `list_recipes`; `claude_arms/recipes.py`,
  `tools.Session._record`, `tools.Session.t_run_recipe`). **What is recorded:** only the model's own successful
  `focus_window`, `click_element`, `type_text`, `press_keys` and `wait` calls - recording sits in `Session.call`, so
  the human's mouse and keyboard can never end up in a recipe. Steps hold no pixels, handles or element ids: a window
  is a program plus a title pattern (the substring the model asked for, else any title; the exact title for
  `ApplicationFrameHost.exe`, which all UWP apps share), an element is its control type, automation id, the name it showed when
  recorded (always, however the model addressed it; a click on an element with neither a name nor an automation id
  is not recorded and makes the recording unsavable) and ancestor path (control type + automation id of each
  ancestor, reported by `uia.walk`; an older world agent that does not report paths makes the recording unsavable).
  **What makes a recording unsavable** (`stop_recipe` saves nothing and says why): `click` / `move` / `drag` /
  `scroll` (pixels), `world_start` / `world_stop` / a target change, input stopped part-way, or input sent and the follow-up call (the screenshot) then failing (the step would be missing; the screen no longer
  matches the steps), a typed or spelled text that `looks_secret` flags (also when `ARMS_ALLOW_SECRETS=1` let it be
  typed), typing right after clicking a password field, typing while the foreground window has a focused password
  field, and typing when that cannot be checked (the window could not be read completely: fail closed); a typing step
  whose foreground window cannot be identified; an element
  name or automation id hidden as secret-looking. Example parameter values that look like secrets are refused at
  `record_recipe`. **Storage:** `<state dir>\recipes\<name>.json` (the per-user state folder, with its path checks);
  names are `[a-z0-9_-]`, at most 100 steps, 128 KB per file, 200 recipes, 5 minutes of waits; written atomically
  through a unique temporary file; a link (symlink, junction, reparse point) as the folder or as a file is refused,
  as for the sandbox files (`sandbox.is_link`, `sandbox.open_plain_file`); parameter example values are at least 3
  characters and replace whole tokens only, in `type_text` text and the context title (`press_keys` values are stored literally, never parameterised);
  every load re-validates the whole file (known fields only, known control types, a click without an automation id needs a name that is not empty or only wildcards, parseable keys, placeholders equal
  to the declared parameters, no secret-looking text anywhere, the name inside equal to the file name) - a
  hand-edited or damaged file is listed as not usable and never run. Name patterns are matched by a linear wildcard
  matcher, not a regular expression. **Replaying:** refused while recording, and on the host unless `on_host: true`
  (the user's Allow, the fail-safe and every host rule still apply - the option only lifts the recipe's own
  world-only default; it is advisory: the real gate on the host is the user's Allow and the host rules, not this
  flag, and `recorded_on` in the file is informational and is **not** enforced on replay - a recipe recorded in
  the world can be run on the host with the option, and the other way round). All typed texts are rendered and checked (`secret_guard`, key plan) before the first step.
  Each step is resolved again: exactly one window of that program matching the title pattern (`list_windows`;
  two or more stop the run as ambiguous; for `focus_window` no other window of the program may contain the title),
  then one element read with `list_elements` semantics at exactly the recorded depth and path with the same type,
  automation id and name pattern; a partial reading (errors, time, element budget, limit) stops the run (subtrees of other processes that the walk
  skipped are not counted as a partial reading on replay: only elements of the window's own program can match). The step is
  then performed by the ordinary tool method - `t_click_element` with the freshly found id (point check, covered
  window check, shell and taskbar rules), `t_type_text`, `t_press_keys`, `t_focus_window`, `t_wait` - so the rate
  limit, human yield, fail-safe, denylist, typing tail and audit apply per step; audit entries carry the recipe
  name, parameter values are audited like typed text. On the host the run cannot take screenshots for the model:
  a step that needs a fresh look (after a window-switching key) is refused and stops the run. `type_text` and
  `press_keys` act blind on whatever is in front, so each carries the foreground window's program and title as it was
  just before the step at record time (the title is a template: example values become `{param}`); before such a step
  is replayed the foreground window must be the same program with the same title (case-insensitive, after the
  parameters are put in) - an unexpected dialog or another program stops the run before a key is sent (the
  focused control is not compared). Replay does not repeat the password-field check of the recording: only the context title match and the ordinary tool checks guard a typing step. While recording, a password field that could not be seen (partial reading, or a subtree of another process skipped) makes a typing step unrecordable. Any unexpected exception inside a step also stops the run and is audited. The run stops at the
  first refused, missing or ambiguous step and reports its number and what was done before it.
- **Untrusted text from the world** (`claude_arms/sanitize.py`): the guest agent's error messages, window
  titles and process names (`list_windows`, `focus_window`; on the host too, since titles come from web pages),
  the agent version and monitor list in `world_status` are capped and stripped of control, bidi and invisible format characters;
  errors and titles are labelled as untrusted data, malformed entries are dropped. Values of the wrong type
  (`windows`, `window`, `cursor`, monitors) are refused with a clear error rather than crashing a tool call, and
  an agent that answers with an error is reported by `world_status` as state `agent-error`. The `boot.log`/`guest.log`
  tails are read as a bounded tail (never the whole file), capped at 400 characters, labelled, and a log larger
  than 5 MB is reported as possibly flooded.

## Showing the world a project

`world_start(project=...)` / `ARMS_WORLD_PROJECT` has two modes. Both map a folder into Windows Sandbox at
`C:\project` with `ReadOnly=true` (a test checks the generated `.wsb`); only the exchange folder is writable, so the
guest agent cannot write back to the host.

- `snapshot` (default): the host first copies the project into its state folder in one walk, leaving out (names
  compared case-insensitively, at every depth) files and folders named `.env`, `.env.*`, `*.env`, `.envrc`, `*.pem`, `*.key`, `*.p8`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `key.properties`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`, `id_xmss*`, `*.ppk`, `*.kdbx`, `*.ovpn`, `.npmrc`, `.pypirc`, `.netrc`, `_netrc`, `.yarnrc.yml`, `.pgpass`, `.vault-token`, `.git-credentials`, `credentials.json`, `service-account*.json`, `.htpasswd`, `kubeconfig`, `*.kubeconfig`, `*.tfstate`, `*.tfstate.*`, `*.tfvars`, `*.tfvars.json`, `.env-*`, `credentials.toml`, `secrets.toml`, `.terraformrc`, `terraform.rc`, `.dockercfg`, `.s3cfg`, `.boto`, `local.settings.json`, `secring.gpg` (`id_*.pub` public keys
  are kept); the folders `.ssh`, `.aws`, `.gnupg`, `.azure`, `.kube`, `.config`, `.docker`, `.gcloud`, `.password-store`, `login data`, `keychains` at any depth and `credentials`, `credential`, `cookies`, `vault` at the top level only (ordinary source folders like `src/cookies` are kept) (the whole `.config`) and files named `credentials`, `credential`, `cookies`, `vault`, `login data`, `keychains` at any depth; names ending in a dot or a space (Windows would open `x.pem` for `x.pem.`) are skipped too, and files are opened by their exact `\\?\` path; the walk is claude-arms' own (os.scandir): each folder is re-checked when entered and after it is listed (same file id, not a reparse point), so a folder swapped for a junction after the check is skipped, and every opened file must be the one listed (same file id), so a swap during the folder's copy is caught too; symlinks,
  junctions and other reparse points (skipped, never followed; files are opened without following links and
  re-checked after opening); hard-linked files (`st_nlink > 1`, checked on `lstat` and again on the open handle: a
  hard link can be a second name of a secret elsewhere on the disk; local `git clone`s hard-link their objects, so
  such objects are skipped too); `.git` at any depth, nested clones included (`project_git=true` keeps them, minus `hooks`, with every git config file rewritten to an allowlist: `core` basics, `extensions`, `remote.<name>.url`/`fetch`/`promisor`/`partialclonefilter`, `branch.<name>.remote`/`merge`, `submodule.<name>.path`/`url`/`active`/`branch`; every URL loses any userinfo, query and fragment, and a value joined over several lines, a value with whitespace (a submodule `path` may contain spaces) or control characters, or a URL that still looks like it holds part of a password, is dropped; at each git-dir root `hooks`, `logs` (reflogs can hold a `pull https://user:TOKEN@...`), `remotes`, `branches` and `FETCH_HEAD` are left out; `credential`, `http` (`extraheader`), `url.<base>.insteadOf`, `include`, `user`, `lfs`, core executables and everything else are dropped); and dependency/build folders (`node_modules`, `.venv`, `venv`,
  `__pycache__`, `dist`, `build`, `target`). It maps THAT copy, so the world never sees the real folder or those
  secrets. Each file's size is checked against the remaining budget before it is opened, it is copied in 1 MB
  chunks and the copy stops if the file grows past the budget; over 2 GB, 50,000 project files or 200,000 `.git`
  files is refused and the partial copy removed. The snapshot is deleted (through its extended-length path, so names like `nul` and paths over 260 characters go too) on `world_stop` once the sandbox has closed
  (a failed delete is reported) and before the next start. Inside the sandbox the boot script starts the agent
  first and then copies the snapshot to `C:\work\project`, writing its progress to `project-copy.json` in the
  exchange folder; the host reads that file like every other guest-written file (bounded, re-validated, cleaned).
  Secrets under other names (a `config.json` with a token) are still copied: show the world a clean folder.
- `live`: maps the real folder read-only, unfiltered; every file, secrets included, is readable inside the world
  (which has network access). Only on explicit `project_mode="live"`; the reply warns about it.

The project path is resolved first (junctions at every level, 8.3 short names, trailing dots) and all checks run on the result; a project that is, contains or lies under claude-arms' state folder is refused. Refused as the project in both modes: drive roots, UNC paths, the user profile folder and anything above it, system
and program folders, any user's profile folder and its `AppData`, `Library`, `.config` and `.ssh`, `C:\Users\Public`
and `Default`, `%APPDATA%` / `%LOCALAPPDATA%`, a path containing a credential folder (`.ssh`, `.aws`, `.gnupg`,
`.azure`, `.kube`, ...), and a folder with one of those at its top level (with a top-level `credentials`, `credential`, `cookies` or `vault` folder only in `live` mode: a snapshot leaves it out). The Linux container mount (`-v <p>:/project:ro`) is yours to add and is not
filtered at all.

## The Linux world (X11 in a container)

The experimental Linux world (`claude_arms/backends/x11/`, [docs/linux-world.md](docs/linux-world.md)) uses the same
host-side protections as any remote world - token, private non-own address, untrusted-text handling - and adds:

- **The container or VM is the boundary.** The agent drives only the X display named by `$DISPLAY` inside it: an
  Xvfb with no access to the host's screen, input devices, clipboard or audio. Nothing of the host's own X / Wayland
  session is mounted (the documented `docker run` mounts one folder for the token and log). A container shares the
  host kernel, so it is weaker than a VM: for untrusted content use a Linux VM or a hardened runtime (gVisor,
  Kata). The documented run drops all capabilities, sets `no-new-privileges`, a read-only root file system, a
  process and memory limit, and runs everything as an unprivileged user.
- **The display is private to the container.** Xvfb runs with `-nolisten tcp` (unix socket only) and a fresh
  16-byte MIT-MAGIC-COOKIE-1 per container start in a 0600 Xauthority file; the client sends the cookie that
  matches the display (FamilyLocal for this host name, the server's address for TCP, or FamilyWild) and nothing
  else.
- **No accidental use on a real Linux desktop.** The guest never picks the X11 backend by itself: off Windows it
  refuses to start without `--x11` (or `--fake`), and `--x11` refuses to start outside a container (`/.dockerenv`,
  `/run/.containerenv`, `container` env or a container cgroup) unless `--x11-allow-real-display` is given (for a Linux
  VM with its own Xvfb; never on your own desktop session), a best-effort guard against operator mistakes, not a security boundary (the markers and env can be set by the
  operator); WSL / WSLg is not treated as a container (WSLg draws on the real Windows desktop), because on a Linux workstation `$DISPLAY` is the user's real
  session; `--x11` with `--fake` is refused too. The host MCP server never uses the X11 backend (host control stays
  Win32 only, behind the consent window).
- **No power-off.** `world_stop` only disconnects from a remote world, and `Guest.shutdown_soon` powers an OS off
  only inside Windows Sandbox (both the environment and the process token must be `WDAGUtilityAccount`; off Windows
  the token check always fails). `tests/test_x11.py` checks that an OS shutdown request to an X11 guest never calls
  `subprocess.Popen` (mocked).
- **Same agent hardening.** The X11 guest is the same HTTP server: bearer token, `Host` header pinned to the bound
  address (with a published port the exact `127.0.0.1:PORT` is allowed explicitly through `--advertise`, see the container
  mode below), one interface, body and connection limits, one action
  at a time. Window titles, class and process names come from the world (`_NET_WM_NAME`, `WM_CLASS`,
  `/proc/<pid>/comm` of a client-supplied `_NET_WM_PID`) and are treated as untrusted text by the host like every
  other world answer.
- **Docker Desktop: container mode (`ARMS_WORLD_CONTAINER=1`).** Container addresses are not routable from a
  Windows / macOS host, so the agent's port is published on the host's loopback (`-p 127.0.0.1:47801:47801`; never
  without `127.0.0.1`, which would listen on all interfaces) and the agent is started with `--advertise
  127.0.0.1:47801`, which adds exactly that `ip:port` to its allowed `Host` values (IP literals only, loopback or
  private, at most four; refused without `--x11` / `--fake`, so a Windows agent is never reachable this way;
  forwarded by `--supervise`). On the host the opt-in lets `ARMS_WORLD_URL` be an IPv4 `127.0.0.0/8` literal and
  nothing else: `::1`, `0.0.0.0`, the PC's own addresses, host names, link-local and public addresses stay refused,
  and a startup warning is shown. Since a loopback address could also be an agent on this very PC (the real
  desktop without the consent dialog), `WorldManager` asks the agent's `/v1/info` before any action and refuses
  `world_start`, `world_status` and every tool unless `backend` is `x11` (`fake` only on the tests-only loopback
  path); the answer is cached and re-checked every 10 s in container mode (and after a reconnect). The bearer token is sent
  before the backend identity has been checked, so point `ARMS_WORLD_URL` only at the agent you started; a local attacker
  on the same machine is out of scope. This protects against accidents
  and misconfiguration - a stray local `--supervise` agent, a wrong port, a settings file that sets the URL. It does
  not stop a malicious local process: anything that already runs as you can do what you can do (the threat model
  above).
  The Linux VM setup remains the stronger boundary.
- **Keyboard map changes stay inside the world.** Typing a character the keyboard map lacks binds it to a spare
  keycode with `ChangeKeyboardMapping` and unbinds it afterwards (also when typing is aborted); this changes only the
  Xvfb's map.

Limits: the X11 client was tested against a fake X server only; a malicious X server inside a compromised world can
answer anything, but it can only reach the guest agent (a reply is capped at 256 MB, a request has an overall 30 s
deadline and skips at most 10000 unrelated events or packets while it waits, and malformed data ends the request with
an error), never the host directly.

## Residual risk

Prompt injection cannot be fully prevented. Host control, once allowed, lets Claude do what you could do with your
mouse and keyboard; the host guards catch accidents and obvious mistakes, not a determined adversary steering the
model through many UI steps (see the shell rule's residual-risk list above). Use the parallel world - the real
isolation boundary - keep your accounts out of the sandbox, do not enable host control for untrusted tasks or
untrusted content, answer "Deny" to a host dialog you did not expect, and read the audit log. The host gates protect the claude-arms path only: if Claude also has a shell tool, it can reach the desktop
without claude-arms. The sandbox has network access (the host needs it
to reach the agent), so a task can reach the internet from there. The sandbox flow is covered by unit tests with a
fake backend only; a live Windows Sandbox run is pending.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub private vulnerability reporting:
https://github.com/Vobank/claude-arms/security/advisories/new. Include the version, Windows edition and steps to
reproduce. Fixes ship as patch releases and are noted in CHANGELOG.md.
