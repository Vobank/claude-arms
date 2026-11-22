# claude-arms

[**English**](README.md) | [Русский](README.ru.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Türkçe](README.tr.md) | [Polski](README.pl.md) | [Українська](README.uk.md)

**Hands and eyes for Claude Code on Windows.** An MCP server (Claude Code plugin `arms`) that gives Claude
screenshots, mouse, keyboard and window control. By default Claude works in a **parallel world**, a separate
disposable Windows desktop, so you keep using your own mouse and keyboard. Pure Python 3.9+ standard library, no
dependencies.

> **Threat model in short.** Host control - Claude on your real desktop - is off by default. Once you allow it,
> Claude can do there what you could do with your mouse and keyboard. The host guards (shells off-limits, no
> script file names, launcher / taskbar rules, the shut-down denylist, the fail-safe) stop **accidental damage and
> obvious mistakes by the model** - typing into a shell, saving a script and launching it, power keys and typed power commands - not a
> determined adversary steering the model through many ordinary UI steps. For untrusted tasks or untrusted content
> use the parallel world (Windows Sandbox / a VM): it is the real isolation boundary. Details and the honest list
> of what the guards cannot see: [SECURITY.md](SECURITY.md).

## Why a parallel world

Most desktop-control tools drive your real desktop: while the model clicks, you cannot touch the mouse, and a
wrong click lands on your real files and accounts. claude-arms sends actions to Windows Sandbox (a fresh desktop
that is thrown away when closed) or to a VM instead. You keep working; Claude uses its own screen. The real
desktop ("host") is available only if you opt in.

## Install

As a plugin:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

From a clone:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/bin/claude-arms
```

Requires Python 3.9+. On Windows the launcher (`bin/claude-arms.cmd`) uses the Python launcher `py -3` if it
is installed and finds 3.9+, otherwise `python` from PATH; elsewhere `bin/claude-arms` tries `python3`, then
`python`. Nothing to pip-install.

## Parallel world setup

### Windows Sandbox (recommended)

Needs Windows 10/11 **Pro, Enterprise or Education** (not Home) and CPU virtualization enabled in BIOS/UEFI.
One-time setup, as administrator:

1. Open PowerShell as Administrator.
2. Run: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Reboot.

Then ask Claude to use the computer; it calls `world_start` (30-90 s). The host Python must be a regular
installation (python.org installer), not the Microsoft Store one: the sandbox maps your Python folder read-only.

### A VM or another PC instead

Run the guest agent inside the Windows VM (Hyper-V, VirtualBox, another machine) and point the host at it:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(copy the `claude_arms` folder there; the standard library is all it needs). Keep the token file under
`%LOCALAPPDATA%` (only your account can read it there; on Linux/macOS it is created with mode 0600), never in a
shared folder such as `C:\`. If the file already holds a token the agent reuses it, also after a restart (with
`--supervise` too); delete the file to get a new token. The agent prints a loud warning if it would listen on a
non-private address. Then, in the environment that starts Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

The token is 32-512 characters of letters, digits and `- . _ ~ + /` (the agent's own tokens are).
`ARMS_WORLD_TOKEN_FILE` must be an absolute path on a local drive (no relative or `\\server\share` paths); the
file may be UTF-8 (with or without BOM) or UTF-16 with BOM (what PowerShell's `>` writes) and must hold only the
token - anything else (a credentials file, JSON, several lines, over 4 KB) is refused with an error and never
sent. The agent binds to one interface address, never to all interfaces; keep it on a private network.

`ARMS_WORLD_URL` must be the other machine's IP address on a private network (`10.x`, `172.16-31.x`,
`192.168.x` or IPv6 `fc00::/7`). A host name, loopback (`127.x`, `::1`, `localhost`) or one of this PC's own IPv4
or IPv6 addresses is refused, because a "world" on this PC would be your real desktop without the consent dialog;
link-local addresses (`169.254.x`, `fe80::`) are always refused. A public address is refused too, because the
token is sent to it - unless you also set `ARMS_WORLD_ALLOW_PUBLIC=1` (dangerous: the token and every screenshot
then cross networks you do not control; a project's settings could set it as well, so a startup warning is shown).

### The real desktop (opt-in)

Set **both** `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` in the environment that starts Claude Code, then start
(or restart) it. The model cannot switch to your real desktop at runtime: `set_target host` works only in a
server started this way (Claude can then move between `world` and `host`); in any other server it answers that
the user has to restart with those settings.

Those variables only make host control *possible* - a cloned project's `.claude/settings.json` could set them
too. The first time Claude actually uses the host, a Windows window (always on top) asks you whether Claude may
control your real mouse and keyboard, and shows the project folder, how to stop it with your actual settings,
and a warning listing every setting that weakens the protections (`ARMS_ALLOW_HOST_SHELL=1`,
`ARMS_FAILSAFE_CORNER=0`, a non-default `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, a
raised rate limit, `ARMS_CONSENT_IDLE_MINUTES` above 30,
`ARMS_AUDIT_SCREENSHOTS=1` with the folder the screenshots go to, `ARMS_AUTO_SCREENSHOT=0`). Only a mouse click
on **Allow** enables it, until the MCP server stops, you lock the screen or switch user, a UAC prompt switches to
the secure desktop, or Claude has not used your desktop for 30 minutes (`ARMS_CONSENT_IDLE_MINUTES`);
after that you are asked again on the next host call (never while the screen is locked). Allow has no keyboard shortcut, the keyboard cannot press it at all, and it becomes
clickable only about 1.5 s after the window became active, so a key you were typing or a stray click cannot
answer it. **Deny**, Esc, closing the window or no answer within 2 minutes keep Claude in the parallel world for
the rest of the session; so does a session without an interactive desktop (locked screen, service), where no
window can be shown. No setting skips the window and nothing in claude-arms answers it. Only a click that
Windows reports as coming from a real mouse counts: clicks injected by software (`SendInput`, window messages,
UI Automation) are ignored, and a press released outside Allow does not count. Honest limit: a program with
administrator rights (e.g. a virtual input driver) could still fake a hardware click, and a model with a shell
tool has other ways to your desktop (see SECURITY.md). On the host, command shells and launchers are
off-limits for keyboard input, clicks and drags (cmd, PowerShell, terminals, the Run dialog, Task Manager,
Start/search), and
fail-safe corners and a hotkey, yield-to-human and a denylist for lock / sign-out / shut-down keys and commands
protect you (see below).

## Tools

| Tool | What it does |
|---|---|
| `screenshot` | PNG of the target screen (long side <= `ARMS_MAX_SIDE`); optional `monitor` and zoom `region` |
| `click` | Click at x,y (button, double, modifiers) |
| `move` | Move the mouse (hover) |
| `drag` | Press, drag, release |
| `scroll` | Mouse wheel up/down/left/right |
| `type_text` | Type text (any language); refuses secret-looking text |
| `press_keys` | Key or combo, e.g. `ctrl+s`, or a sequence |
| `list_windows` | Top-level windows with title, process, state, rect |
| `focus_window` | Raise a window by title/process, verified |
| `wait` | Wait for the UI, then screenshot |
| `world_status` | State of the world and the active target |
| `world_start` | Start the parallel world and target it |
| `world_stop` | Close the world (a sandbox is discarded) |
| `set_target` | `world` or `host` (host only in a server started with `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host`, after you click Allow in the dialog) |

Actions return a fresh screenshot by default (`ARMS_AUTO_SCREENSHOT`). Coordinates refer to the last screenshot.

## Configuration

Environment variables, read when the MCP server starts. Out-of-range numbers are clamped.

| Variable | Default | Meaning |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Allow the real desktop (needs `ARMS_TARGET=host` too, and your Allow in the dialog) |
| `ARMS_TARGET` | `world` | Initial target; `host` together with `ARMS_ALLOW_HOST=1` enables the real desktop |
| `ARMS_MAX_SIDE` | `1280` | Screenshot long side in px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Attach a screenshot to every action |
| `ARMS_SETTLE_MS` | `400` | Wait after an action before the screenshot (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Draw the cursor into screenshots |
| `ARMS_RATE_LIMIT` | `120` | Actions per minute (1-6000) |
| `ARMS_RATE_BURST` | `20` | Burst size (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Any corner of any screen stops host control |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Hotkey that stops host control. It cannot be turned off or made unpressable: only modifiers (ctrl, alt, shift, win - not the right-hand rctrl/ralt/altgr/rwin, which many laptops lack) with letters, digits, F1-F12 and the main editing/punctuation keys, at most 4 keys, not a combo Windows takes itself (`win+l`, `ctrl+alt+delete`); an empty, invalid or other value (F13-F24, numpad, media keys, ...) falls back to `ctrl+alt+f12` with a warning, so with `ARMS_FAILSAFE_CORNER=0` a working fail-safe remains. A non-default hotkey is listed in the consent window |
| `ARMS_YIELD_TO_HUMAN` | `1` | Stop/refuse host actions when a human uses the PC |
| `ARMS_ALLOW_SECRETS` | `0` | Allow `type_text` to type secret-looking text |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Dangerous.** Allow keyboard input and clicks into command shells, terminals and launchers on the real desktop, address bars and script file names (only the denylist is left in the way); listed in the consent window |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | The host permission lapses after this many minutes without host use (1-1440); asked again on next use |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | State folder (world files, audit log); absolute local path, not in a Startup/autorun folder. The default comes from the LocalAppData known folder; a different `%LOCALAPPDATA%` (e.g. from a project's settings) is ignored with a warning |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Audit log path; absolute local path ending in `.jsonl`, not in a Startup/autorun folder |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Also save screenshots next to the log |
| `ARMS_WORLD_URL` | empty | Guest agent URL (VM mode): `http://<vm-ip>:<port>` on a private network; host names, loopback, link-local, public and this PC's own addresses are refused |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Dangerous.** Let `ARMS_WORLD_URL` be a public (non-private) address; the token is sent there |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | empty | Guest agent token, or the absolute path of a file containing only it (validated, see above) |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Seconds to wait for the world (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Sandbox memory (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Enable vGPU in the sandbox |
| `ARMS_GUEST_PORT` | `47801` | Guest agent port (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | Interface IP the guest agent binds to |

## Safety

- Parallel world by default; the real desktop needs `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` set by you
  before the server starts **and** your mouse click on Allow in a native confirmation window on first use. The model cannot
  switch to it. Honest limit: a model that also has a shell (Claude Code's Bash tool) can reach your desktop by
  other means; the dialog protects the arms path from accidental or injected escalation and from settings that
  come with a repository.
- Rate limiting (token bucket).
- Fail-safe: the mouse in any corner of any screen, or `ctrl+alt+f12`, stops host control until the MCP server
  restarts. It is also checked between input batches, so a long `type_text` stops mid-way; while it is tripped
  every host call (screenshots too, including the one after an action) is refused.
- Yield to human: your own input refuses the next host action and stops a running one (sampled; see SECURITY.md).
  It is checked after the rate limiter's wait, so input during that wait counts too. Switching to the world and
  back does not forget your input from meanwhile, and Claude must take a fresh host screenshot before it acts.
- **Host shells are off-limits** (the primary host rule): on the real desktop, `type_text` and `press_keys`
  (paste shortcuts too) are refused while a command shell, terminal or launcher is in front - cmd, PowerShell
  (also ISE), pwsh, Windows Terminal, conhost/OpenConsole, bash/WSL (WSLg windows too), mintty, alacritty,
  WezTerm, PuTTY/KiTTY, ConEmu and similar, IDLE, MMC, Task Manager (its "Run new task"), Registry Editor,
  Start/search, PowerToys Run and Command Palette, Flow Launcher, Wox, Fluent Search, Raycast, Keypirinha,
  Listary, ueli, Total Commander (its keys go to its command line), the Run dialog (recognised by its "Open:" box,
  control 12298, so localised titles do not matter; the refusal says what was detected) and the Create Shortcut
  wizard. This is a list of known programs - see SECURITY.md for what it cannot cover. The window in front is
  identified by its program at every input call and again before every key combo / text chunk, so input stops if
  a shell comes to the front mid-way; a window whose program cannot be identified counts as a shell.
  - **The mouse too**: clicks of any button (left included - console window icon > Edit > Paste, PowerShell
    ISE's Run Script) and both ends of drags are refused on those windows and on their popup menus, and
    `focus_window` does not bring one to the front.
  - **Address bars**: File Explorer takes keys only while its focus is in the file list (and its rename box), the
    folder tree or the Windows 10 search box - on Windows 11 the address bar and the search box cannot be told
    apart, so both are refused; the address bar of Open / Save As dialogs is refused in every program, and so are
    `alt+d`, `ctrl+l` and `f4` there; `f6` (focus cycling) only as the last key of a call.
  - **Write it, then launch it**: no file name with an executable extension may be typed into a Save dialog, a
    rename box or File Explorer's file list (Save As `x.bat`, renaming, type-ahead + Enter); Open dialogs (they
    only hand a path to the program: an editor opening `tool.py`, an upload of `setup.exe`) and search boxes
    (`*.exe`) are not restricted - `.bat .cmd .ps1 .psm1 .vbs .vbe .js .jse .wsf
    .wsh .hta .lnk .reg .scr .msc .com .exe .pif .cpl .msi .appref-ms .py .pyw .pyz .pyzw .url .website .psc1 .msp
    .application .settingcontent-ms .jar`, everything in the machine's `PATHEXT` (read from the registry), and any
    extension whose file association runs an interpreter or launcher (Python, PowerShell, cmd, wscript, mshta,
    rundll32, msiexec, Java, Node ...; a rundll32 handler that only opens a Windows viewer - Windows Photo Viewer,
    the certificate viewer / import wizard, the theme switcher - is exempt, judged by the DLL and entry point it
    calls). A Save dialog's file name box that shows one (read wherever the focus is - in Save As it is the `Edit`
    1001 inside a `ComboBox`) or a rename box that shows one (or cannot be read - a hung dialog - or, in a Save
    dialog, cannot be found: both fail closed) - also when it got there mid-call by `ctrl+v` or autocomplete
    (checked again before every key / text chunk) - takes only keys that edit it (or esc); while Explorer's rename
    box shows one, clicks anywhere, scrolling, `focus_window` and `alt+tab` / `win+d` are refused too (losing the
    focus would commit the rename). A **double-click** in a Save dialog or File Explorer sends its first click,
    about 30 ms later re-reads a Save dialog's name box and a rename box (only those) and holds the second click
    back if one now shows a script name or cannot be read (a double-click on `run.bat` in a Save As list would
    select it and save over it); a double-click that starts an existing `run.bat` in File Explorer's file list is
    not caught (a residual risk, see SECURITY.md). In the **"Replace?" prompt** of a Save dialog whose name box
    shows one only esc (= No) is allowed. **Hidden extensions**: with Windows' default of hiding file name
    extensions (and always for shortcuts) the name box shows `run` for `run.bat`, so the guard reads the dialog's
    folder from its address bar (a path, or a known folder's localised name such as "Desktop", "Documents",
    "Downloads", the profile folder's account name, "Libraries\Documents") and looks for `run.*` there - in every
    folder the view shows: all locations of a library, the Public Desktop with Desktop - a script / program file of
    that name counts as the name in the box. Saving with a bare name works in those folders and in any folder on a
    fixed drive; the folder cannot be read - and a bare name (no extension) takes no Save / Enter / clicks until the
    name is typed with its extension - in old-style dialogs, "This PC" and other virtual places, the OneDrive root
    (its subfolders such as Desktop or Documents work), other libraries or a library with a location that cannot be
    read, network folders, USB / CD/DVD drives, cloud-only / offline folders, folders that take longer than 0.5 s to
    check, and address text it does not recognise (see SECURITY.md). Showing file name extensions in File Explorer makes this more reliable
    (the consent window says so when they are hidden).
  - **Launchers and switching**: `win+r` is refused; keys that bring up another window (`win...`, `alt+tab`,
    `ctrl+esc`, `ctrl+shift+esc` - opening Task Manager is fine) must be the last key of a call, and the next
    keyboard call needs a fresh screenshot first (Start takes keystrokes as soon as it opens) - also after a click
    on the taskbar or the desktop; no keys while the taskbar, the desktop or the task switcher is in front.
  - **Taskbar**: no right / middle clicks on the taskbar (the Start button's context menu is the power-user menu:
    Terminal, Run, Shut down), and no clicks into a taskbar / Start menu of Explorer - except right-clicks on the
    icons of the notification area (next to the clock), and clicks into the menu that a left or right click on a
    notification-area icon (also in the hidden-icons overflow) opened; a click on the Start button unlocks
    nothing.
  - **What the guards cannot see** (SECURITY.md has the full list): an Explorer context menu ("Open with",
    "Run with PowerShell"), a double-click on a script that is already on disk (or Enter after typing the start of its name in
    the file list), dragging any file onto an
    interpreter in Explorer, apps with their own run features (an editor's Run / Tasks, macros), terminals
    embedded in other apps, launchers not on the list, and a click on an app's own restart / shut-down button
    (Windows Update "Restart now", installers, vendor tray menus), which is not intercepted and can reboot the
    host. This is why untrusted work belongs in the parallel world.
  Do shell work in the parallel world. Only you can lift this, with `ARMS_ALLOW_HOST_SHELL=1` (dangerous; shown
  in the consent window).
- Host denylist (a second, heuristic layer): `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` on the desktop/taskbar
  (re-checked right before sending), and typed shutdown/restart/sign-out/lock commands are refused on the real
  desktop - also when spelled key by key (shift, numpad, backspace), written with Unicode dashes/quotes,
  concatenated (`('shut'+'down')`), looked up by wildcard (`&(gcm Stop-Comp*)`), split over several calls, or put
  together with editing keys, clicks or focus changes: what is typed after one of those is also tried typed into
  or over the text before it, deleted characters are tried taken out of the text before the deletion, up to six
  pieces are joined in every order, and two-word commands (`wmic ... shutdown`, `Win32_OperatingSystem` +
  `Shutdown()`) count in any order. A splice counts only when it puts a command name together at a word boundary,
  so ordinary forms and prose pass. Tab / ctrl+space (completion) right after the start of a power command name
  (3+ characters: `Stop-Comp`, `shutd`) are refused - a form field ending in `Stop`, `Log` or `shut` before a tab
  is refused too. Backspacing past the 256 remembered characters cannot wipe that memory, nor can a lapse of the
  permission. It is a heuristic: a determined obfuscation gets past it - which is why shells are off-limits.
- Secret heuristics refuse to type text that looks like a password, key, PIN or one-time code, also when it is
  spelled out with `press_keys` (a heuristic, not a guarantee).
- Audit log of every action; on the host typed text and pressed keys are stored only as length + a keyed
  fingerprint.
- Guest agent: token auth with per-address back-off (immediate 401/429, no waiting while holding a connection),
  single-interface bind, DNS-rebinding and browser-origin checks, request deadline, connection cap and a cap on
  unauthenticated connections per address.
- Text from the parallel world (agent errors, window titles, logs) is capped, stripped of control characters and
  labelled as untrusted; neither the handshake nor `ARMS_WORLD_URL` can point the host at one of its own
  addresses (IPv4 or IPv6) or at a link-local one, the handshake must use `ARMS_GUEST_PORT`, and
  `ARMS_WORLD_URL` must be private unless `ARMS_WORLD_ALLOW_PUBLIC=1`.
- The launchers run from the plugin folder with `python -E -s`, so code planted in your project folder, a
  `PYTHONPATH` (or other `PYTHON*` variable) injected by a project's `.claude/settings.json` and your user
  site-packages are never imported.
- The agent powers off an OS only inside Windows Sandbox (guard against the host being shut down).

Details and the threat model: [SECURITY.md](SECURITY.md).

**Audit log:** `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines), or `ARMS_AUDIT_LOG`. At 10 MB it is
renamed to `audit.jsonl.1` (older files shift up to `.9`), so about 100 MB of history is kept. If the log cannot
be written, every tool result says so. `ARMS_AUDIT_LOG` and `ARMS_STATE_DIR` must be absolute paths on a local
drive, the log must end in `.jsonl`, and neither may lie in a folder whose contents run automatically (the
Startup folders, Group Policy scripts, scheduled tasks; autostart/cron/LaunchAgents folders elsewhere); a refused
value is reported in `world_status` and the default is used instead.

## Status and limitations

- Tested with the fake backend and unit tests; **live sandbox run pending** (Windows Sandbox was not yet enabled
  on the author's PC). Host mode was checked on a real PC: a 2560x1440 screenshot is scaled to 1280x720 in about
  0.08 s and coordinates map correctly; `claude --plugin-dir . mcp list` shows the server Connected.
- Windows only for host and sandbox. No macOS/Linux host backend (the guest agent can still serve a Windows VM
  from any machine).
- Windows Home has no Windows Sandbox; use a VM.
- Windows Sandbox has network access, and runs one instance at a time.
- Heuristics (secrets, human activity) reduce risk; they do not remove it.

## Comparison

- **Anthropic computer-use reference implementation**: runs in a Docker Linux VM; excellent for Linux GUI and
  isolated, but you cannot automate Windows apps with it. claude-arms targets Windows apps, in a Windows Sandbox
  or VM.
- **Typical desktop-automation MCP servers**: act on your real desktop, so you cannot work meanwhile and mistakes
  hit your real data. claude-arms isolates by default and treats the real desktop as an opt-in.

## Development

```
python -m unittest discover -s tests -t .
```

336 tests, fake backends only (nothing touches the real mouse, keyboard or power state, and no real dialog is
shown). CI runs them on Windows and Ubuntu with Python 3.9 and 3.13; the tests that need Windows (Windows Sandbox
preparation, the `.cmd` launcher) skip themselves on Ubuntu.

## Troubleshooting

- **"Windows Sandbox is not enabled"**: do the one-time setup above (admin + reboot). Home edition: use a VM.
- **Server not Connected**: `claude mcp list`; check that `py -3 --version` (Windows) or `python3` / `python`
  is 3.9+.
- **"FAIL-SAFE TRIPPED"**: you or the corner/hotkey stopped host control; reconnect the server with `/mcp`.
- **"a human is using this PC"**: the action was skipped because you touched the mouse/keyboard; take a screenshot
  and retry, or use the world.
- **"STOPPED after N of M ..."**: a host action was interrupted (fail-safe or your input); only the first N
  characters/keys were sent.
- **"refused on the user's real desktop"**: lock, sign-out and shut-down keys or commands, keyboard input or
  clicks on a shell / terminal / launcher, an address bar, or a script file name (`x.bat`) in a file dialog; do
  it yourself (or let Claude do shell work in the parallel world).
- **"Keyboard input NOT performed ... fresh screenshot"**: Claude pressed a key that may open Start or switch
  windows; it must look before typing again.
- **"switching to the user's real desktop needs the user's own decision"**: restart Claude Code with
  `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` if you want host control.
- **`world_status` says `agent-error`**: the agent answered, but with an error or garbage (wrong token, a
  different service on that address, a broken agent); the note says what it answered.
- **World does not start**: read `boot.log` and `guest.log` in `<state dir>\world\exchange`;
  the Microsoft Store Python cannot be shared with the sandbox.
- **Refused to type text**: it looked like a secret; type it yourself, or set `ARMS_ALLOW_SECRETS=1`.

## License

[MIT](LICENSE)
