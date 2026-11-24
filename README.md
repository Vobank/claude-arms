# claude-arms

[**English**](README.md) | [Русский](README.ru.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Türkçe](README.tr.md) | [Polski](README.pl.md) | [Українська](README.uk.md)

**Hands and eyes for Claude Code on Windows:** screenshots, mouse, keyboard and window control for Claude, in a
disposable Windows desktop, so you keep using your own mouse and keyboard.

**Needs** Windows 10/11 **Pro, Enterprise or Education** for Windows Sandbox (one-time admin step + reboot, and CPU
virtualization enabled in BIOS/UEFI); on Windows Home use a VM. Python 3.9+, standard library only, nothing to
pip-install (for the sandbox a regular python.org install, not the Microsoft Store one).

Two terms used throughout:

- **World** - a throwaway Windows Sandbox (or VM) desktop where Claude works by default. A sandbox is discarded when
  it is closed.
- **Host** - your real desktop. Claude can use it only after you enable it **and** click Allow in a consent window.

## Quickstart

1. **Install the plugin** from the shared Vobank marketplace:

   ```
   /plugin marketplace add Vobank/claude-code-autopilot
   /plugin install arms@vobank
   ```

   or directly from this repository's marketplace:

   ```
   /plugin marketplace add Vobank/claude-arms
   /plugin install arms@vobank-arms
   ```

2. **Enable Windows Sandbox** once: open PowerShell as Administrator, run
   `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`, then reboot.
3. **Ask Claude:** "open Notepad in the sandbox and type hello". It starts the world (`world_start`, 30-90 s) and
   works there while you keep your own mouse and keyboard.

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

The plugin install is in the [Quickstart](#quickstart). From a clone instead:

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

**The connection is plain HTTP**: the bearer token and every screenshot are sent unencrypted, so on any LAN (not only
across public addresses) anyone on the same network segment can sniff the token and drive the world. Use a host-only
or NAT network for the VM, or an SSH tunnel (`ssh -L`) and point `ARMS_WORLD_URL` at the tunnel's private end.

### A Linux world (experimental)

The guest agent can also drive a Linux desktop: `python3 -m claude_arms.guest --x11` inside a container or Linux VM
that runs **Xvfb** (a virtual X server) and a small window manager. `claude_arms/backends/x11/` is a pure-stdlib X11
client (GetImage screenshots, XTEST mouse and keyboard, EWMH window list and focus); the host connects with the same
`ARMS_WORLD_URL` / `ARMS_WORLD_TOKEN_FILE` as above, to the container's own private IP (no `-p` port publishing).
`--x11` is never chosen automatically. UI element tools are Windows-only; use screenshots there. Dockerfile, start
script and network setup: [docs/linux-world.md](docs/linux-world.md). Verified live in Docker (screenshots, windows,
focus, mouse, keys, Unicode typing); the Dockerfile is not yet built in CI.

### The real desktop (opt-in)

Set **both** `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host` in the environment that starts Claude Code, then start
(or restart) it. The model cannot switch to your real desktop at runtime: `set_target host` works only in a
server started this way (Claude can then move between `world` and `host`); in any other server it answers that
the user has to restart with those settings.

Those variables only make host control *possible* - a cloned project's `.claude/settings.json` could set them
too. The first time Claude actually uses the host, an always-on-top Windows window asks whether Claude may control
your real mouse and keyboard, shows the project folder and how to stop it, and lists every setting that weakens
the protections. Only a click of a real mouse on **Allow** enables it: it has no keyboard shortcut, it becomes
clickable about 1.5 s after the window became active, and clicks injected by software are ignored. **Deny**, Esc,
closing the window, no answer within 2 minutes, or a session without an interactive desktop keep Claude in the
parallel world for the rest of the session. The permission lapses when the MCP server stops, the screen is locked,
you switch user, a UAC prompt appears, or Claude has not used the host for 30 minutes
(`ARMS_CONSENT_IDLE_MINUTES`); you are then asked again. No setting skips the window. Honest limit: a program with
administrator rights (e.g. a virtual input driver) could still fake a hardware click, and a model with a shell
tool has other ways to your desktop. Full detail: [SECURITY.md](SECURITY.md#defenses), first bullets "Parallel
world by default" and "The human's own Allow". On the host, command shells and launchers are off-limits (see
[Safety](#safety)).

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
| `list_elements` | UI elements of a window (Windows UI Automation): name, type, automation id, rect / center, enabled, focused; filters and caps |
| `click_element` | Click an element found by name / type / automation id - through the same checks as `click` |
| `wait` | Wait for the UI, then screenshot |
| `world_status` | State of the world and the active target |
| `world_start` | Start the parallel world and target it |
| `world_stop` | Close the world (a sandbox is discarded) |
| `set_target` | `world` or `host` (host only in a server started with `ARMS_ALLOW_HOST=1` and `ARMS_TARGET=host`, after you click Allow in the dialog) |
| `record_recipe` / `stop_recipe` | Record Claude's own structural actions as a named recipe, then save it |
| `run_recipe` | Replay a recipe (with `params`); world only unless `on_host: true` |
| `list_recipes` | The saved recipes, their parameters and steps |

Actions return a fresh screenshot by default (`ARMS_AUTO_SCREENSHOT`). Coordinates refer to the last screenshot.

### UI elements instead of pixel guessing

`list_elements` reads the controls of the foreground window (or one given by `title`, `process` or `handle`) through
Windows UI Automation: name, control type, automation id, rectangle and center in last-screenshot pixels, enabled
and focused. Filter by `name` (substring), `control_type` (`Button`, `Edit`, `MenuItem` ...) and `automation_id`;
the output is capped (`limit` <= 200, `max_depth` <= 25, at most 4000 elements walked) and every query has a hard
time limit (`timeout_ms`, default 4 s), so a hung app cannot stall the server. `click_element` finds one element by
such a query and clicks the center of its rectangle through the ordinary `click` path - consent, the host shell
rule, the taskbar rules, fail-safe corners, human yield and the rate limit apply unchanged; nothing is invoked or
set through UI Automation. Element names are untrusted screen text (cleaned and labelled), password fields are
listed without their name, field values are never read, and the elements of the consent window, Windows' security
prompts (UAC, credentials, lock screen) and - on the host - shells and launchers are not listed at all; windows of
other programs owned by the listed one (a credential prompt owned by a browser) are left out and counted, and on the
host minimized, hidden, off-screen or fully transparent windows are not read and secret-looking names are hidden before
the filters run. Every listed element with a UI Automation RuntimeId has an `id` (one without a RuntimeId gets none and cannot be clicked; the id is its runtime id plus a keyed hash of its type, automation id, name and class, so that
the shifted positions of list boxes and tabs cannot redirect it): pass it to `click_element` and the click goes only
to that very element, or is refused if it is gone or changed; an `index` needs `expected_name`, and a search by name
or type that was cut short by errors, time, the element budget or depth never clicks (an `id` or `index` click names
its element exactly: only errors, time and the budget refuse it). A click only goes ahead if the window at that point
is the listed window itself, or - for an element that lives in it - one of its own popups (an owned window, a combo box drop-down or a menu), and just before it UI Automation is asked which element is at that point (`ElementFromPoint`): it must be the target, or inside it with only passive Text / Image elements on the way (a tab's own close button, a link inside a paragraph, any Button / Hyperlink / Group on the path refuses and says to click that element directly; for an editable combo box click its inner Edit or drop-down Button), so a sibling control, a web modal or a cookie banner over a still-listed element refuses the click (no answer refuses too; the world's agent does the same check); a name / index click on an element without a RuntimeId is refused. Standard library only (raw ctypes COM calls to `IUIAutomation`), in the world and on the host. Details:
[SECURITY.md](SECURITY.md#defenses) ("UI elements").

### Recipes

A task done once can be saved and replayed. `record_recipe` (a name, optional example `params`) starts recording
Claude's **own** `focus_window`, `click_element`, `type_text`, `press_keys` and `wait` calls - never your mouse and
keyboard. Steps are stored by structure, not by pixels or ids: a window by program and title pattern, an element by
control type, automation id, name and ancestor path, typed text as a template where the example values became
`{param}` placeholders (only in typed text and in the window title a typing step expects - not in element names, window
patterns or `focus_window` titles; `press_keys` values are stored literally, never parameterised). `stop_recipe` saves it as JSON in `%LOCALAPPDATA%\claude-arms\recipes` (at most 100 steps,
128 KB per file, 200 recipes). Nothing is saved if the recording used `click` / `move` / `drag` / `scroll`, changed
the target, had input stopped part-way or sent and then followed by a failed call (the follow-up screenshot), or typed secret-looking text or into a password field. `run_recipe` finds
every step again (`list_windows` / `list_elements`) and performs it through the very same tool code and checks
(consent, host shell rule, point check, rate limit, human yield, fail-safe); it stops at the first window or element
that is missing or ambiguous and says which step. Typing steps are replayed only while the same program and window title are in front (an unexpected dialog stops the
run before a key is pressed). Recipes run only in the parallel world unless `on_host: true` is passed (and you have
allowed host control); `on_host` is advisory - your Allow and the host rules are the real gate - and the recorded
target (`recorded_on`) is not enforced on replay. Details: [SECURITY.md](SECURITY.md#defenses) ("Recipes").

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
  Switching to the world and back does not forget your input from meanwhile, and Claude must take a fresh host
  screenshot before it acts.
- **Host shells are off-limits** (the primary host rule). On the real desktop, keyboard input, clicks and drags are
  refused while a command shell, terminal or launcher is in front (cmd, PowerShell, Windows Terminal, bash/WSL, the
  Run dialog, Task Manager, Start/search and other known programs; a window that cannot be identified counts as a
  shell), in File Explorer / dialog address bars, and for file names with an executable or script extension in Save
  and rename boxes (no "write it, then launch it"). `win+r` is refused, keys that open another window must end a
  call and need a fresh screenshot after them, and right / middle clicks on the taskbar are refused. Do shell work
  in the parallel world. Only you can lift this, with `ARMS_ALLOW_HOST_SHELL=1` (dangerous; shown in the consent
  window). **The guards cannot see** (residual risk): Explorer context menus ("Open with", "Run with PowerShell"), a
  double-click or Enter on a script already on disk, dragging a file onto an interpreter, apps with their own run
  features (an editor's Run / Tasks, macros), terminals embedded in other apps, launchers not on the list, and a
  click on an app's own restart / shut-down button (Windows Update "Restart now", installers, vendor tray menus),
  which is not intercepted and can reboot the host. This is why untrusted work belongs in the parallel world. The
  full rules, the program list and the complete residual-risk list:
  [SECURITY.md](SECURITY.md#defenses) ("Host shells are off-limits") and [Residual risk](SECURITY.md#residual-risk).
- Host denylist (a second, heuristic layer): `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` on the desktop/taskbar and
  typed shutdown / restart / sign-out / lock commands are refused on the real desktop, also when obfuscated, split
  over several calls or assembled with editing keys. It is a heuristic: a determined obfuscation gets past it, which
  is why shells are off-limits. Details: [SECURITY.md](SECURITY.md#defenses) ("Host denylist").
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

- Live run in Windows Sandbox (Windows 11 24H2, 2026-11-23/24) through the MCP server, as Claude Code drives it:
  start (~70 s the first time, ~11-17 s later), screenshots, keys, typing (Cyrillic and emoji), window list,
  `list_elements` and `click_element` by id in File Explorer, stop and an immediate restart. It found two bugs that
  only show up in the sandbox (UI Automation reports no process ids there; the sandbox viewer outlives the VM),
  both fixed. The 24H2 sandbox has no Notepad (it is a Store app) - use cmd, Explorer or your own apps. Host mode
  was checked on a real PC: a 2560x1440 screenshot is scaled to 1280x720 in about
  0.08 s and coordinates map correctly; `claude --plugin-dir . mcp list` shows the server Connected.
- Windows only for host and sandbox. No macOS/Linux host backend (the guest agent can still serve a Windows VM
  from any machine). A Linux *world* (Xvfb in a container / VM, `--x11`) is experimental (verified live in Docker, see
  [docs/linux-world.md](docs/linux-world.md)).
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

668 tests, fake backends only (the X11 backend against a fake X server over a socketpair) (nothing touches the real mouse, keyboard or power state, and no real dialog is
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

## Also by Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) and
[fresh-web](https://github.com/Vobank/fresh-web).

## License

[MIT](LICENSE)
