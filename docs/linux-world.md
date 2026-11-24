# The Linux world (experimental)

A parallel world does not have to be Windows. The guest agent can drive an X display instead: run it inside a
container (or a Linux VM) next to **Xvfb** (a virtual X server with no real screen, mouse or keyboard) and a
lightweight window manager, and point the host at it exactly like at a Windows VM
([README: A VM or another PC instead](../README.md#a-vm-or-another-pc-instead)). The host side does not change: the
same authenticated HTTP protocol (`claude_arms/backends/remote.py` <-> `claude_arms/guest/server.py`), the same
token rules, the same refusal of loopback / own / public addresses.

> **Status.** Verified live on 24.11.2026 with Docker Desktop 29.9 (Debian bookworm, Xvfb, openbox) built from
> exactly the two files below: the host side (`RemoteBackend`, the same HTTP protocol and token) ran in a second
> container on the same bridge network and took screenshots, listed and focused windows, moved / clicked / dragged /
> scrolled, pressed keys and typed `arms-was-here-Привет-✓` into xterm (also Japanese and `ẞ`). Not yet built in CI;
> on a Windows host see [No port publishing](#no-port-publishing--p) for how the host reaches the container.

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

Put these two files next to a copy of the `claude_arms` folder (the repository root works).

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
xterm &
# Announce the world (token file) only once the first window is managed, so a client that connects right away
# finds the terminal instead of an empty desktop.
i=0
until xprop -root _NET_CLIENT_LIST 2>/dev/null | grep -q 'window id # 0x' || [ "$i" -ge 50 ]; do
  i=$((i + 1)); sleep 0.1
done

# --x11 is required: the agent never picks the X11 backend on its own (on a Linux desktop $DISPLAY is the user's
# real session). --bind auto = the container's own address. The token file lands in the mounted folder.
exec python3 -s -m claude_arms.guest --x11 --supervise --bind auto --port 47801 \
     --token-file /run/arms/guest-token.txt --log /run/arms/guest.log
```

## Build and run

```sh
docker build -t claude-arms-linux-world .

# A dedicated bridge network with a fixed address, so the host can talk to the container directly.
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

### No port publishing (`-p`)

The agent answers only requests whose `Host` header is exactly the address it bound (a DNS-rebinding defence), and
the host refuses `ARMS_WORLD_URL` values that are loopback or one of the host's own addresses (a "world" on the host
itself would be the real desktop without the consent dialog). Both rule out `-p 47801:47801`. The host must reach
the container at the container's own IP:

- **Linux host** (Docker Engine): the bridge network above works as is.
- **Windows host**: Docker Desktop's containers are not routable from Windows. Run the container inside a Linux VM
  (Hyper-V with an internal switch, VirtualBox host-only network) with `--network host`, so `--bind auto` binds the
  VM's private address, and set `ARMS_WORLD_URL=http://<vm-ip>:47801`; copy the token file out of the VM.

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
