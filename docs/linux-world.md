# The Linux world (experimental)

A parallel world does not have to be Windows. The guest agent can drive an X display instead: run it inside a
container (or a Linux VM) next to **Xvfb** (a virtual X server with no real screen, mouse or keyboard) and a
lightweight window manager, and point the host at it exactly like at a Windows VM
([README: A VM or another PC instead](../README.md#a-vm-or-another-pc-instead)). The host side does not change: the
same authenticated HTTP protocol (`claude_arms/backends/remote.py` <-> `claude_arms/guest/server.py`), the same
token rules, the same refusal of loopback / own / public addresses.

> **Status.** The loopback mode for Windows / macOS hosts was verified live on 25.11.2026 from a Windows 11 host with
> Docker Desktop 29.9 (screenshot, windows, focus, typing, click / drag; the refusals were tested too). Before that,
> on 24.11.2026 with Docker Desktop 29.9 (Debian bookworm, Xvfb, openbox) built from
> exactly the two files below: the host side (`RemoteBackend`, the same HTTP protocol and token) ran in a second
> container on the same bridge network and took screenshots, listed and focused windows, moved / clicked / dragged /
> scrolled, pressed keys and typed `arms-was-here-Привет-✓` into xterm (also Japanese and `ẞ`). Not yet built in CI;
> on a Windows or macOS host see [Windows or macOS host (Docker Desktop)](#windows-or-macos-host-docker-desktop)
> for how the host reaches the container.

## What runs where

```
host (Claude Code + claude-arms MCP server, target "world")
   |  HTTP + Bearer token, to the container's own IP (no port publishing, see below)
   v
container: python3 -m claude_arms.guest --x11   ->  X11Backend  ->  unix socket /tmp/.X11-unix/X99
           Xvfb :99 (MIT-MAGIC-COOKIE-1, no TCP)  +  openbox  +  your apps (xterm, a browser, ...)
```

`claude_arms/backends/x11/` is a minimal X11 protocol client in pure standard-library Python (no Xlib, no
python-xlib, no xdotool):

| Need | X11 request |
|---|---|
| connect | connection setup over the unix socket (or TCP for `DISPLAY=host:n`), MIT-MAGIC-COOKIE-1 from `$XAUTHORITY` (`~/.Xauthority`) |
| screenshot | `GetImage` (ZPixmap) on the root window in bands, scaled in Python (2x2 supersampling), PNG via `claude_arms/png.py`; a small arrow marks the pointer |
| mouse, keys | XTEST `FakeInput` (motion, buttons 1-3, wheel buttons 4-7, key press/release) |
| typing | the keysym of each character (ASCII, Latin-1, `0x01000000 + code point` for the rest); a character the keyboard map lacks is bound to a spare keycode with `ChangeKeyboardMapping` for the moment and unbound afterwards |
| windows | `_NET_CLIENT_LIST_STACKING`, `_NET_ACTIVE_WINDOW`, `_NET_WM_NAME` / `WM_NAME`, `_NET_WM_PID` (process name from `/proc/<pid>/comm`), `WM_CLASS`, `_NET_WM_STATE`, `GetGeometry` + `TranslateCoordinates`; without a window manager `QueryTree` + `WM_STATE` |
| focus | an EWMH `_NET_ACTIVE_WINDOW` client message (or `MapWindow` + raise + `SetInputFocus` without a WM), then verified |

Not supported in the Linux world: `list_elements` / `click_element` (UI Automation is Windows-only; there is no
AT-SPI bridge) - use screenshots; multiple monitors (one Xvfb screen); `world_start` / `world_stop` do not start or
stop the container (see [Lifecycle](#lifecycle)).

## Files

Put these two files next to a copy of the `claude_arms` folder (the repository root works). `arms-world.sh` must
have LF line endings (the repository's `.gitattributes` forces that for `*.sh`); with CRLF the container fails with
`exec format error`.

### `Dockerfile`

```dockerfile
FROM debian:bookworm-slim

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 xvfb xauth openbox xterm x11-utils fonts-dejavu-core ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# An unprivileged user owns the desktop and the agent; nothing in the world runs as root.
RUN useradd --create-home --uid 1000 --shell /bin/sh world \
 && mkdir -p /run/arms && chown world:world /run/arms

COPY claude_arms /opt/claude-arms/claude_arms
COPY arms-world.sh /usr/local/bin/arms-world
RUN chmod 0755 /usr/local/bin/arms-world

USER world
WORKDIR /opt/claude-arms
ENV ARMS_SCREEN=1280x800x24
EXPOSE 47801
ENTRYPOINT ["/usr/local/bin/arms-world"]
```

### `arms-world.sh`

```sh
#!/bin/sh
# Start Xvfb with a fresh cookie, a window manager, a terminal, then the guest agent on the container's own IP.
set -eu
export DISPLAY=:99
# A UTF-8 locale: in the default C locale xterm and many apps drop every typed character outside Latin-1.
export LANG=C.UTF-8
umask 077
# --user may name an account the image does not know (then HOME=/): keep everything under the /tmp tmpfs.
mkdir -p /tmp/home && export HOME=/tmp/home
export XAUTHORITY=/tmp/home/.Xauthority
: > "$XAUTHORITY"
xauth -q -f "$XAUTHORITY" add "$DISPLAY" MIT-MAGIC-COOKIE-1 "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"

# -nolisten tcp: the display is reachable only through the unix socket inside this container.
Xvfb "$DISPLAY" -screen 0 "$ARMS_SCREEN" -nolisten tcp -auth "$XAUTHORITY" +extension XTEST &
i=0
while [ ! -S /tmp/.X11-unix/X99 ] && [ "$i" -lt 100 ]; do i=$((i + 1)); sleep 0.1; done

# One desktop: with openbox's default four, a mouse wheel over the empty desktop switches to another, empty one.
mkdir -p "$HOME/.config/openbox"
sed 's#<number>4</number>#<number>1</number>#' /etc/xdg/openbox/rc.xml > "$HOME/.config/openbox/rc.xml"
openbox &
# Start apps only once the window manager owns the display: a window mapped while openbox is still starting
# stays unmanaged and unmapped (seen live: an invisible xterm and an empty _NET_CLIENT_LIST).
i=0
until xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q 'window id # 0x' || [ "$i" -ge 100 ]; do
  i=$((i + 1)); sleep 0.1
done
sleep 0.3
xterm -fa "DejaVu Sans Mono" -fs 11 &
# Announce the world (token file) only once the first window is managed, so a client that connects right away
# finds the terminal instead of an empty desktop.
i=0
until xprop -root _NET_CLIENT_LIST 2>/dev/null | grep -q 'window id # 0x' || [ "$i" -ge 50 ]; do
  i=$((i + 1)); sleep 0.1
done

# --x11 is required: the agent never picks the X11 backend on its own (on a Linux desktop $DISPLAY is the user's
# real session). --bind auto = the container's own address. The token file lands in the mounted folder.
# ARMS_ADVERTISE (optional, e.g. 127.0.0.1:47801): the host address of a published port, see "Windows or macOS
# host (Docker Desktop)"; unset = nothing changes.
if [ -n "${ARMS_ADVERTISE:-}" ]; then set -- --advertise "$ARMS_ADVERTISE"; else set --; fi
exec python3 -s -m claude_arms.guest --x11 --supervise --bind auto --port 47801 \
     --token-file /run/arms/guest-token.txt --log /run/arms/guest.log "$@"
```

## Build and run

The `network create` and `--user` steps below are for a **Linux host** only; on Docker Desktop (Windows / macOS)
build the image the same way, skip them and continue with
[Windows or macOS host](#windows-or-macos-host-docker-desktop).

```sh
docker build -t claude-arms-linux-world .

# Linux hosts only: a dedicated bridge network with a fixed address, so the host can talk to the container directly.
docker network create --subnet 172.30.0.0/24 arms-world

mkdir -p "$HOME/.local/state/claude-arms/linux-world" && chmod 700 "$HOME/.local/state/claude-arms/linux-world"
docker run -d --rm --name arms-world --network arms-world --ip 172.30.0.10 \
  --user "$(id -u):$(id -g)" \
  --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 --memory 2g \
  --read-only --tmpfs /tmp \
  -v "$HOME/.local/state/claude-arms/linux-world:/run/arms" \
  claude-arms-linux-world
```

`--user "$(id -u):$(id -g)"` makes the token file (mode 0600) readable by your own account on the host. Then, in
the environment that starts Claude Code:

```sh
export ARMS_WORLD_URL=http://172.30.0.10:47801
export ARMS_WORLD_TOKEN_FILE="$HOME/.local/state/claude-arms/linux-world/guest-token.txt"
```

(That is the Linux-host setup. On Windows or macOS with Docker Desktop use the next section.)

### No port publishing (`-p`)

The agent answers only requests whose `Host` header is exactly the address it bound (a DNS-rebinding defence), and
the host refuses `ARMS_WORLD_URL` values that are loopback or one of the host's own addresses (a "world" on the host
itself would be the real desktop without the consent dialog). Both rule out `-p 47801:47801`. The host must reach
the container at the container's own IP:

- **Linux host** (Docker Engine): the bridge network above works as is.
- **Windows / macOS host**: Docker Desktop's container addresses are not routable from the host. Either use the
  opt-in loopback mode below, or - the stronger boundary - run the container inside a Linux VM (Hyper-V with an
  internal switch, VirtualBox host-only network) with `--network host`, so `--bind auto` binds the VM's private
  address, and set `ARMS_WORLD_URL=http://<vm-ip>:47801`; copy the token file out of the VM.

Both rules have one narrow, explicit exception for Docker Desktop, described next.

### Windows or macOS host (Docker Desktop)

Docker Desktop runs containers in a hidden VM, so the bridge network above is not reachable. Publish the agent's
port on the host's loopback instead and tell both sides about it:

```bash
# bash (macOS, WSL); create the folder first: mkdir -p "$HOME/arms-world"
docker run -d --rm --name arms-world \
  -p 127.0.0.1:47801:47801 \
  -e ARMS_ADVERTISE=127.0.0.1:47801 \
  --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 --memory 2g \
  --read-only --tmpfs /tmp \
  -v "$HOME/arms-world:/run/arms" \
  claude-arms-linux-world
```

On Windows use PowerShell (backtick continuations); the folder must exist first:

```powershell
New-Item -ItemType Directory -Force C:\Users\you\arms-world | Out-Null
docker run -d --rm --name arms-world `
  -p 127.0.0.1:47801:47801 `
  -e ARMS_ADVERTISE=127.0.0.1:47801 `
  --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 --memory 2g `
  --read-only --tmpfs /tmp `
  -v "C:\Users\you\arms-world:/run/arms" `
  claude-arms-linux-world
```

In Git Bash a `C:\...` mount path is mangled (`invalid mount path: 'C'`): use PowerShell, or set
`MSYS_NO_PATHCONV=1` and write the path as `//c/Users/you/arms-world`.

- **Only `-p 127.0.0.1:47801:47801`.** Never `-p 47801:47801` (or `-p 0.0.0.0:...`): without the address Docker
  listens on *all* host interfaces, so everyone on your LAN could reach the agent (the token would be the only
  protection, over plain HTTP).
- `ARMS_ADVERTISE` makes `arms-world.sh` start the agent with `--advertise 127.0.0.1:47801`. The agent pins the
  `Host` header to its bound address (a DNS-rebinding defence); through the published port the header is
  `127.0.0.1:47801`, so that exact value must be allowed. `--advertise` takes `IP:PORT` literals only (loopback or
  private, at most four), is repeatable, and is refused without `--x11` / `--fake`: a Windows agent can never be made
  reachable through a published port. `--supervise` forwards it.
- The token file lands in the bind-mounted host folder (`/run/arms` in the container). With `--user` on Linux
  Docker use `$(id -u):$(id -g)`; on Docker Desktop the folder is shared by the VM layer and the token is readable
  by your account as usual.
- On the host (the environment that starts Claude Code):

```powershell
$env:ARMS_WORLD_CONTAINER = "1"
$env:ARMS_WORLD_URL = "http://127.0.0.1:47801"
$env:ARMS_WORLD_TOKEN_FILE = "C:\Users\you\arms-world\guest-token.txt"
```

`ARMS_WORLD_CONTAINER=1` is the only thing that lets `ARMS_WORLD_URL` be loopback, and only an IPv4 `127.x`
literal (not `::1`, `0.0.0.0`, `localhost` or any of the PC's own addresses). Because a loopback URL could also be an
agent on this very PC, the host asks the agent for its backend (`/v1/info`) before any action and refuses every
call - `world_start`, `world_status`, all tools - unless it is `x11`. An agent reporting `win32` there is this PC's
own desktop and is refused with an explanation. The check runs again after every reconnect. It stops accidents and
misconfiguration (a forgotten local agent, a wrong port); it is not a defence against a malicious process that
already runs as you - see [SECURITY.md](../SECURITY.md#the-linux-world-x11-in-a-container).

The Linux-VM variant above stays the stronger boundary (a container shares the host kernel).

### Fonts

xterm uses `DejaVu Sans Mono` (`fonts-dejavu-core`, started with `-fa ... -fs 11`). Verified live: Latin, Cyrillic and
symbols such as the check mark are drawn; Japanese typed into xterm arrives as correct UTF-8 but shows as empty
boxes, because DejaVu has no CJK glyphs. For CJK add a CJK font package to the Dockerfile (not tested here).

### Safety check of `--x11`

`python -m claude_arms.guest --x11` refuses to start unless it runs in a container (`/.dockerenv`,
`/run/.containerenv`, the `container` environment variable or a container cgroup), because `$DISPLAY` on a Linux
desktop is your real session. In a Linux VM with its own Xvfb pass `--x11-allow-real-display`; never on your own
desktop. This is a best-effort guard against operator mistakes, not a security boundary (the marker files and the
`container` variable can be set by whoever starts the agent). WSL / WSLg is not treated as a container, because
WSLg draws on the real Windows desktop: it needs `--x11-allow-real-display`. (The Dockerfile above needs nothing extra.)

### Showing the container your project

A container cannot get a mount after it has started, and `world_start` never runs `docker run` for you, so add the
project to **your own** `docker run` (read-only, so nothing inside can change your files):

```bash
-v "/home/you/code/app:/project:ro"          # PowerShell: -v "C:\code\app:/project:ro"
```

Inside the world the project is at `/project`. It is read-only; copy it (`cp -r /project /tmp/work`; `--tmpfs /tmp`
needs room, and Docker mounts a tmpfs `noexec` by default, so native modules or binaries built there would not load:
use `--tmpfs /tmp:size=1g,exec`), reinstall the dependencies inside (a host `node_modules` built for another OS does
not run here) and build or run the dev server there, then open the browser inside the
container. `world_status` reports `project_mount`: whether `/project` exists. Do not mount a folder with secrets
(`.env`, `.ssh`, cloud credentials); unlike the Windows Sandbox world (whose default `snapshot` mode filters
secrets, credential folders, links and `.git`, and skips `node_modules`, `.venv`, `venv`, `__pycache__`, `dist`, `build`, `target`), nothing is filtered
for you here: mount a clean copy of the project, not the real folder.

### Lifecycle

`world_start` only checks that the agent answers; `world_stop` only disconnects (as for any remote world). Start
and stop the container yourself; with `--rm` a stopped container is discarded, and the next `docker run` is a
fresh desktop with a new cookie and - after you delete the old token file - a new token. The agent never powers
anything off: OS shutdown is limited to Windows Sandbox (`Guest.shutdown_soon`).

## Isolation model

See [SECURITY.md - The Linux world](../SECURITY.md#the-linux-world-x11-in-a-container). In short: the container (or
VM) is the boundary; Xvfb has no access to your real screen, input devices or clipboard; the display is reachable
only through a unix socket inside the container and needs a per-container cookie; the agent is the same
token-authenticated, single-interface, Host-checked HTTP API as in Windows Sandbox. A container shares the host
kernel, so it is a weaker boundary than a VM: for untrusted content prefer a Linux VM, or a hardened runtime
(gVisor, Kata), and never mount your home directory, the Docker socket or `/tmp/.X11-unix` of your real session
into it.
