# claude-arms

English | [Русский](README.ru.md)

**Hands and eyes for Claude Code on Windows.** An MCP server (Claude Code plugin `arms`) that gives Claude
screenshots, mouse, keyboard and window control. By default Claude works in a **parallel world**, a separate
disposable Windows desktop, so you keep using your own mouse and keyboard. Pure Python 3.9+ standard library, no
dependencies.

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

Requires Python 3.9+ on PATH (`python3` or `python`). Nothing to pip-install.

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
python -m claude_arms.guest --bind auto --token-file C:\arms-token.txt
```

(copy the `claude_arms` folder there; the standard library is all it needs). Then, in the environment that starts
Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<path to a copy of the token file>
```

The token is at least 32 characters. The agent binds to one interface address, never to all interfaces; keep
it on a private network.

### The real desktop (opt-in)

Set `ARMS_ALLOW_HOST=1` in the environment that starts Claude Code, then Claude must call `set_target host`
(or set `ARMS_TARGET=host`). The model cannot enable this itself. On the host, a fail-safe corner/hotkey and
yield-to-human protect you (see below).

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
| `set_target` | `world` or `host` (host only if allowed) |

Actions return a fresh screenshot by default (`ARMS_AUTO_SCREENSHOT`). Coordinates refer to the last screenshot.

## Configuration

Environment variables, read when the MCP server starts. Out-of-range numbers are clamped.

| Variable | Default | Meaning |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Allow targeting the real desktop |
| `ARMS_TARGET` | `world` | Initial target: `world` or `host` |
| `ARMS_MAX_SIDE` | `1280` | Screenshot long side in px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Attach a screenshot to every action |
| `ARMS_SETTLE_MS` | `400` | Wait after an action before the screenshot (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Draw the cursor into screenshots |
| `ARMS_RATE_LIMIT` | `120` | Actions per minute (1-6000) |
| `ARMS_RATE_BURST` | `20` | Burst size (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Top-left corner stops host control |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Hotkey that stops host control (empty = off) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Pause host actions after human input |
| `ARMS_ALLOW_SECRETS` | `0` | Allow `type_text` to type secret-looking text |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | State folder (world files, audit log) |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Audit log path |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Also save screenshots next to the log |
| `ARMS_WORLD_URL` | empty | Guest agent URL (VM mode) |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | empty | Guest agent token, or a file containing it |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Seconds to wait for the world (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Sandbox memory (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Enable vGPU in the sandbox |
| `ARMS_GUEST_PORT` | `47801` | Guest agent port (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | Interface IP the guest agent binds to |

## Safety

- Parallel world by default; real desktop needs `ARMS_ALLOW_HOST=1` plus `set_target host`.
- Rate limiting (token bucket).
- Fail-safe: mouse to the top-left corner or `ctrl+alt+f12` stops host control until the MCP server restarts.
- Yield to human: your own input pauses the next host action.
- Secret heuristics refuse to type passwords/keys/card numbers.
- Audit log of every action, typed text redacted.
- Guest agent: token auth, single-interface bind, DNS-rebinding and browser-origin checks.
- The agent powers off an OS only inside Windows Sandbox (guard against the host being shut down).

Details and the threat model: [SECURITY.md](SECURITY.md).

**Audit log:** `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines), or `ARMS_AUDIT_LOG`.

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

80 tests, fake backend. CI runs them on Windows with Python 3.9 and 3.13. Three tests in `tests/test_world.py`
need a Windows Python install and fail on Linux, so Linux is not in the CI matrix.

## Troubleshooting

- **"Windows Sandbox is not enabled"**: do the one-time setup above (admin + reboot). Home edition: use a VM.
- **Server not Connected**: `claude mcp list`; check that `python` or `python3` is 3.9+ on PATH.
- **"FAIL-SAFE TRIPPED"**: you or the corner/hotkey stopped host control; reconnect the server with `/mcp`.
- **"a human is using this PC"**: the action was skipped because you touched the mouse/keyboard; take a screenshot
  and retry, or use the world.
- **World does not start**: read `boot.log` and `guest.log` in `<state dir>\world\exchange`;
  the Microsoft Store Python cannot be shared with the sandbox.
- **Refused to type text**: it looked like a secret; type it yourself, or set `ARMS_ALLOW_SECRETS=1`.

## License

[MIT](LICENSE)
