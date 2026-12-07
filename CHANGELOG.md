# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

- MCPB bundle for Claude Desktop (one click) and the MCP Registry: `tools/build_mcpb.py` builds it (same sources, same
  bytes), the release workflow attaches it, `server.json` describes it for the registry.
- `Dockerfile`: the server in a container (python:3.12-slim, non-root, MCP over stdio) for MCP directories such as
  Glama that start it and list its tools.

## [0.1.0] - 2026-12-05

First public release.

### Changed (launcher folder)
- The launchers moved from `bin/` to `launcher/` (`launcher/claude-arms`, `launcher/claude-arms.cmd`): claude.ai refuses a
  plugin with files in `bin/` (`claude plugin validate --strict` now says so). The plugin itself starts the server
  through `.mcp.json`, which points to the new path; a manual `claude mcp add` uses `.../launcher/claude-arms`.

### Added

#### The Vobank family profile
- `~/.claude/vobank.conf` (`$CLAUDE_CONFIG_DIR/vobank.conf`), section `[arms]`, sets the same options as the `ARMS_*`
  variables (`max_side = 900` is `ARMS_MAX_SIDE`); environment variables win; tokens stay in the environment or the
  token file. Every key that can weaken safety (all but the visual and timing ones) is honoured only from a file no
  other user can write (POSIX) and is named in a `doctor` warning; host control still needs Allow in the consent
  window. A broken, linked or oversized file is ignored as a whole. The loader `claude_arms/vobank_conf.py` is
  byte-identical to fresh-web's (a test checks it when both are checked out side by side).

#### Show the world your project
- `world_start(project=<folder>, project_mode="snapshot"|"live", project_git, project_include_deps)` and
  `ARMS_WORLD_PROJECT` / `ARMS_WORLD_PROJECT_MODE`. Default `snapshot`: a filtered copy (left out at any depth, any
  case: `.env`, `.env.*`, `*.env`, `.envrc`, `*.pem`, `*.key`, `*.p8`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `key.properties`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`, `id_ed25519*`, `id_xmss*`, `*.ppk`, `*.kdbx`, `*.ovpn`, `.npmrc`, `.pypirc`, `.netrc`, `_netrc`, `.yarnrc.yml`, `.pgpass`, `.vault-token`, `.git-credentials`, `credentials.json`, `service-account*.json`, `.htpasswd`, `kubeconfig`, `*.kubeconfig`, `*.tfstate`, `*.tfstate.*`, `*.tfvars`, `*.tfvars.json`, `.env-*`, `credentials.toml`, `secrets.toml`, `.terraformrc`, `terraform.rc`, `.dockercfg`, `.s3cfg`, `.boto`, `local.settings.json`, `secring.gpg` (`id_*.pub` kept); the folders `.ssh`, `.aws`, `.gnupg`, `.azure`, `.kube`, `.config`, `.docker`, `.gcloud`, `.password-store`, `login data`, `keychains` at any depth and `credentials`, `credential`, `cookies`, `vault` at the top level only (ordinary source folders like `src/cookies` are kept); links, junctions and hard links; names ending in a dot or space; `.git` at any depth, nested clones included (`project_git=true` keeps them, minus `hooks`, with every git config file rewritten to an allowlist: `core` basics, `extensions`, `remote.<name>.url`/`fetch`/`promisor`/`partialclonefilter`, `branch.<name>.remote`/`merge`, `submodule.<name>.path`/`url`/`active`/`branch`; every URL loses any userinfo, query and fragment, and a value joined over several lines, a value with whitespace (a submodule `path` may contain spaces) or control characters, or a URL that still looks like it holds part of a password, is dropped; at each git-dir root `hooks`, `logs` (reflogs can hold a `pull https://user:TOKEN@...`), `remotes`, `branches` and `FETCH_HEAD` are left out; `credential`, `http` (`extraheader`), `url.<base>.insteadOf`, `include`, `user`, `lfs`, core executables and everything else are dropped); `node_modules`/`.venv`/`venv`/`__pycache__`/`dist`/`build`/`target`; sizes checked before
  reading, chunked copy; refused over 2 GB / 50,000 files / 200,000 `.git` files) is mapped read-only at
  `C:\project` and copied by the boot script, after the agent has started, to `C:\work\project` (`world_start`
  waits for it, `world_status` shows `project_copy`), so builds and dev servers run inside the world; deleted on
  `world_stop` once the sandbox has closed. `live` maps the real folder read-only and
  warns that its secrets are readable. Drive roots, profile folders (any user's) and their `AppData` / `Library` /
  `.config` / `.ssh`, `C:\Users\Public`, system folders and credential folders are refused. `world_status` shows the project (the `ARMS_WORLD_PROJECT` default marked "not started" until a world is
  started), `doctor` checks it like `world_start` does and warns about `live`; a remote/container world refuses
  `project=` (mount `-v <project>:/project:ro` at `docker run`); the Linux world reports whether `/project` exists
  (`-v <project>:/project:ro`, docs/linux-world.md).

#### Shared world, doctor, first run
- World ownership lock (`world/owner.json`: session id, pid, since, heartbeat refreshed every 30 s): a second session
  gets "the world is in use by another session since HH:MM; call world_stop there or wait" from `world_start`,
  `world_stop` and every world tool; a lock silent for more than 10 min is taken over.
- Idle auto-stop: `ARMS_WORLD_IDLE_STOP_MIN` (default 30, 0 = never) stops the sandbox this session started after that
  many minutes without an arms tool call (same guarded stop as `world_stop`); a world it did not start is never
  stopped. Session exit releases the lock and leaves the sandbox as it is.
- `python -m claude_arms doctor` and MCP tool `doctor`: read-only green/red check (Python, Windows Sandbox feature,
  Docker, token/config files, state folder, world owner) with exact fixes; never enables anything.
- The repository is also a one-plugin marketplace (`vobank-arms`), so `arms` can be installed straight from it as
  well as from the `vobank` marketplace.

#### UI elements by structure
- `list_elements` lists the controls of the foreground window (or one by title / process / handle) through Windows UI
  Automation (raw ctypes COM calls to `IUIAutomation`, no comtypes, no PowerShell; also in the world via the
  authenticated guest route `POST /v1/elements`): name, control type, automation id, rectangle and center in
  screenshot pixels, enabled / focused; filters by name substring, control type and automation id; capped output and
  depth; a hard timeout per query (UI Automation can hang on unresponsive apps); an element that vanishes mid-walk or
  times out gives a partial result instead of an error. Name filters match only the shown (150-character) name, and
  the secret check runs on the whole name before it is cut; secret-looking names, automation ids and classes are
  hidden before the filters run (match counts cannot leak them) and in click messages.
- Password fields are listed without their name and values are never read; the consent window, Windows' security
  prompts and (on the host) shells and launchers are never listed. Owned windows of other processes (a credential
  prompt owned by a browser) are left out of a listing and counted; on the host minimized, cloaked,
  other-virtual-desktop and parked-outside-every-monitor windows and layered windows with constant alpha below 8 are
  not read.
- Every element has an opaque `id` (its UI Automation RuntimeId plus a hash of control type, automation id, name and
  class). The hash is an HMAC-SHA256 under a random per-process key over the unredacted, uncut values; ids are
  verified by the process that made them (the guest's by the guest), so a restart invalidates them and a changing
  name invalidates an id. Elements without a RuntimeId get no id. UI element records carry `path` (control type +
  automation id of each ancestor), set by `uia.walk` in every backend.
- `click_element` clicks an element found by such a query at the center of its rectangle through the existing click
  path, so consent, the host shell rule, the taskbar rules, fail-safe, human yield and the rate limit apply unchanged;
  no UI Automation Invoke / SetValue. `id` is preferred and the click goes only to that element (refused if it is gone
  or if a legacy positional RuntimeId, e.g. a list box item after a deletion, now belongs to the neighbour: "list
  again"); `index` is the number `list_elements` shows for the same query, needs `expected_name`, and an unclickable
  element at that number is refused instead of being replaced. Name / index clicks on elements without a RuntimeId are
  refused (their click point cannot be checked): click by coordinates after a screenshot instead.
- A click-time walk that was cut short (errors, time limit, element budget) never clicks, and neither does a lone match
  from a depth-limited walk (name / type queries; `id` and `index` + `expected_name` are not affected).
- Point check before every click: `ElementFromPoint` must return the target or one of its descendants (RuntimeId
  comparison, at most 25 control-view parents up), and the element's current identity hash must still match the id.
  A hit inside the target is allowed only if the hit element and every element up to the target are Text or Image;
  any other type on the path (Button, Hyperlink, Group...) refuses (a TabItem whose center is its close Button, a
  TextBlock with an inline Hyperlink; click the inner Edit / drop-down Button of editable combo boxes). A sibling
  control or a web modal / cookie banner over a still-listed element is refused. Bounded worker thread with a hard
  timeout, every COM pointer released, fails closed (COM error, timeout, no answer, backend without the call); on the
  host also when the window at the point cannot be determined. The check is repeated after the rate limiter (host and
  world), the fail-safe and human yield are checked again right before SendInput, and a click is refused unless the
  window at the click point is exactly the listed window; the world has no "window at a point" call, so only the
  element point check applies there. Backend method `element_at_point_matches` and guest route
  `POST /v1/element_at_point` (the guest echoes `element_id` and `passive: true`; an old guest is refused with "the
  guest is out of date: update the world").
- Windows of the listed program that are not "another window covering the element": owned popups of the same process
  (combo box drop-down, menu), only for an element that lives in them; standard combo box drop-downs (`ComboLBox`)
  and menus (`#32768`) are unowned top-level windows and are allowed the same way. Other covering windows are refused
  with their class named and a hint to list that window directly; the program's own "Save changes?" box counts as
  covering. UWP frames (`ApplicationFrameHost.exe`) read their one hosted `Windows.UI.Core.CoreWindow` (a child of the
  frame, of its own process); not verified live (SECURITY.md).

#### Recipes: record and replay
- `record_recipe` / `stop_recipe` / `run_recipe` / `list_recipes`: record the model's own `focus_window`,
  `click_element`, `type_text`, `press_keys` and `wait` calls as a named recipe addressed by structure (window:
  program + title pattern; element: control type, automation id, name pattern, ancestor path; text with `{param}`
  placeholders made from example values) and replay it. A replay re-resolves every step and runs it through the same
  tool methods and checks; it stops at the first missing / ambiguous / refused step and reports where, and an
  unexpected exception inside a step still writes the "stopped" audit line. World only unless `on_host: true`
  (advisory: host consent is the real gate; `recorded_on` is not enforced on replay). JSON in `<state dir>\recipes`,
  validated on every load, size-bounded; a link (symlink / junction) as the folder or a file is refused.
- Recordings with pixel actions, target changes, partial input, secret-looking text or typing into password fields are
  not saved. The password-field check fails closed also when the walk hit the element limit or max depth or skipped a
  subtree of another process; replay does not repeat it (the context title match and the ordinary checks guard it).
- A step whose input was sent but whose follow-up screenshot raised (`BackendUnavailable`) makes the recording
  unsavable ("the input was sent but the call failed afterwards") instead of silently missing the step.
- A recorded click always stores the element's shown name; a click on an element with neither a name nor an automation
  id is not recorded (the recording becomes unsavable and the model is told why); a click without an automation id
  needs a name that is not empty or only wildcards / spaces.
- `type_text` / `press_keys` steps carry the foreground window's program and title (a template with the example
  parameters); a replay stops, before sending anything, when another window or an unexpected dialog is in front.
  Recipe files without that context are not usable. Example parameter values must be 3+ characters and replace whole
  tokens only ("ab" does not rewrite "table"); they are substituted only in typed text and the expected window title
  of typing steps. Replay reads elements with `offscreen=False` like `click_element`.
- Verified live in Windows Sandbox: a recipe recorded in the sandbox (focus Explorer, click Downloads by id, focus cmd,
  type a parameterised line) replayed with another parameter value.

#### Linux world in Docker Desktop (experimental)
- `claude_arms/backends/x11/`: a minimal pure-stdlib X11 protocol client and backend for a Linux world: DISPLAY
  parsing (unix socket, abstract socket, TCP), MIT-MAGIC-COOKIE-1 from `$XAUTHORITY`, `GetImage` (ZPixmap, in bands,
  LSB/MSB, 16/24/32 bpp) scaled with 2x2 supersampling and encoded with a pointer arrow, XTEST `FakeInput` for move /
  click / drag / wheel / keys, keysym mapping for key names and typed text (spare-keycode binding for characters the
  map lacks, restored afterwards), EWMH window list / focus / foreground (with `active`, exactly
  `_NET_ACTIVE_WINDOW`, like the Windows guest) with a `QueryTree` fallback when there is no window manager.
- Guest: `python -m claude_arms.guest --x11`; off Windows the guest refuses to start without `--x11` or `--fake`, and
  `--x11` refuses to start outside a container unless `--x11-allow-real-display`.
- X11 hardening: setup keycode range validated, per-request reply caps, 30 s deadline per request (connection dropped
  on expiry).
- `ARMS_WORLD_CONTAINER=1` (startup warning): `ARMS_WORLD_URL` may be an IPv4 loopback literal (127.0.0.0/8), the
  published port of a Docker Desktop container. Nothing else is relaxed. A loopback world must prove it is not this
  PC: `WorldManager` refuses `world_start`, `world_status` and every tool unless the agent's `/v1/info` reports
  backend `x11` (checked per connection and again after a reconnect).
- Guest `--advertise IP:PORT` (repeatable, max 4): extra exact `Host` header values for a published port; IP
  literals only, loopback or private; refused without `--x11` / `--fake`; forwarded by `--supervise`.
  `arms-world.sh` reads `ARMS_ADVERTISE`.
- docs/linux-world.md: Dockerfile (Debian slim + Xvfb + openbox + the guest), start script (LF via `.gitattributes`;
  apps start once `_NET_SUPPORTING_WM_CHECK` is set, `LANG=C.UTF-8` so xterm keeps non-Latin-1 text, one openbox
  desktop), network setup without port publishing, "Windows or macOS host (Docker Desktop)", PowerShell `docker run`
  block, Git Bash path note, lifecycle. README section; SECURITY.md "The Linux world" (isolation model). Verified
  live from Windows 11 + Docker Desktop 29.9: screenshots, window list, focus, move / click / drag / wheel, keys and
  Unicode typing.

### Changed
- README quickstart: the first prompt uses Command Prompt (the 24H2 sandbox has no Notepad) and says up front that
  enabling Windows Sandbox needs admin rights and one reboot; mirrored in README.ru.md.
- The launchers set `ARMS_LAUNCH_CWD` (the folder shown in the consent dialog) and change into the plugin folder (no
  imports from an untrusted working directory).
- `ARMS_FAILSAFE_HOTKEY=` (empty) no longer disables the hotkey.
- CI runs on Windows and Ubuntu.

### Fixed
- First live run in Windows Sandbox: `list_elements` / `click_element` found nothing because UI Automation reports
  ProcessId 0 for every element there, so every subtree counted as "another program". Only when UI Automation reports
  no process for the listed window itself (no-pid mode): an element with its own window takes the process of that
  window from Win32, one without a window takes its parent's. Wherever UI Automation reports processes (the host) an
  unknown process stays foreign. Limit of the world mode documented in SECURITY.md.
- `world_start` was refused for ~10 minutes after `world_stop` ("a Windows Sandbox is already running") and
  `world_stop` answered "stopping": the sandbox's windowless viewer process (WindowsSandboxRemoteSession.exe) outlives
  the VM on Windows 11 26100. A viewer alone no longer counts as a running sandbox (a VM memory process alone does);
  stop reports "stopped" (~14 s) and a new world starts right away.
- Recipes could not record or replay any typing or key step in the world: the world backend never reported the
  foreground window. It now comes from the guest's window list, which marks `active` (exactly the foreground window;
  with a dialog open both the dialog and its owner are marked `foreground`); if the foreground window is not in the
  list, or the entry is malformed or ambiguous, it stays unknown (fail closed). Older guests without `active`: the
  single `foreground` entry.
- `Bounded` (the UI Automation worker runner) no longer calls a worker "stuck" while it has finished its query but its
  thread has not exited yet (back-to-back element queries were refused at random).
- A click refused after the slow point check keeps human input that happened meanwhile pending, and a failing input
  probe fails closed without dropping pending human activity (it is reported as a probe failure, not as "a human is
  using this PC"). `_safearray_ints` checks the array's element type (VT_I4) and fails closed otherwise.
- The audit fingerprint (`hmac_12` of typed text) and the keyed digests (element-id hash) use separate subkeys; before,
  the audit log was an oracle for hidden names.
- `read_handshake` treats a deeply nested `guest.json` (RecursionError within the 16 KiB cap) as malformed; deeply
  nested JSON bodies/responses give a clean 400 / invalid-response error.
- A token file written by PowerShell 5.1 (UTF-16 with BOM) no longer crashes the server at startup, and a UTF-8 BOM no
  longer ends up in the token ("internal error"); undecodable files are refused with a message.
- `world_status` reports an agent that answers with an HTTP error or garbage as state `agent-error` instead of
  failing; `world_start` and actions get a clear error. Malformed values from the guest (`windows`, `window`,
  `cursor`, monitors of the wrong type) give a clear "malformed" error instead of "internal error".
- The guest logs dropped connections quietly (other request errors go to its log with the traceback).

### Security

#### Hidden-text protection ("ASCII smuggling")
- `sanitize.clean` / `clean_tail` (UI element names and ids, window titles, guest data, log tails, consent dialog text)
  remove control characters, U+2028/U+2029 and every Unicode format character (category Cf: tag characters
  U+E0000-E007F, zero-width characters including ZWJ/ZWNJ, word joiner and invisible operators U+2060-2064, soft
  hyphen, U+180E, U+061C, interlinear annotation, bidi controls, BOM), plus Hangul fillers, U+034F, U+17B4/5 and
  variation selectors (both blocks). Single linear pass over at most 4x the field limit. When invisible characters were
  removed the field ends with "[hidden characters removed]" (inside the field limit). ZWJ is stripped as well: emoji
  sequences fall apart into their parts, which is harmless in UI names.
- Element name filters on the host match exactly the name shown (a secret-looking name hidden as `(hidden: ...)`
  cannot be probed piece by piece). Guest strings (error text, window titles, agent version, monitors) are capped,
  sanitised and labelled untrusted; sandbox log tails are read only as a bounded tail (a log over 5 MB is reported),
  sanitized and labelled untrusted.

#### Real desktop: consent and fail-safe
- The real desktop is enabled only by `ARMS_ALLOW_HOST=1` together with `ARMS_TARGET=host` at startup; `set_target host`
  cannot switch to it at runtime (it tells the model to ask the user to restart). Host control also needs the human's
  **Yes** in a native topmost Windows dialog on first use in each server process (`claude_arms/consent.py`); the
  variables alone, which a cloned repo's settings can set, are not enough. "No" or closing it refuses the host until
  the server restarts; no variable skips it. The first action after "Yes" needs a screenshot first. SECURITY.md
  states the limit (a shell tool can still reach the desktop).
- The consent dialog is a custom window (not `MessageBoxW`, whose "Yes" answered to a stray Y): no accelerators, the
  keyboard can never allow (Esc denies), **Allow** is enabled only 1.5 s after the window became active and only a
  real click passing through the message queue counts (a press released outside the button leaves nothing behind;
  posted and `SendInput`-injected button messages are dropped; input from before the window was shown is ignored).
  No answer within 120 s, or no interactive desktop, means Deny; any error in the dialog, even a `BaseException`, is a
  Deny.
- The consent text is built from the configuration: it lists every weakened setting (`ARMS_FAILSAFE_CORNER=0`, a
  non-default `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, raised rate limit,
  `ARMS_CONSENT_IDLE_MINUTES` above 30, `ARMS_AUDIT_SCREENSHOTS=1` with the folder the host screenshots go to,
  `ARMS_AUTO_SCREENSHOT=0`, `ARMS_ALLOW_HOST_SHELL=1`) and does not promise the corner fail-safe when
  `ARMS_FAILSAFE_CORNER=0`; the `set_target host` message follows the settings too. When file extensions are hidden it
  says that showing them makes the file-name guard more reliable.
- The host permission lapses after `ARMS_CONSENT_IDLE_MINUTES` (default 30) without host use and when the workstation
  is locked, the session switched or a UAC prompt shows the secure desktop; the next host call asks again (not while
  locked).
- Fail-safe: trips in every corner of every monitor; while tripped, every host call is refused and no host screenshot
  is returned (also during the settle delay). The hotkey cannot be turned off or made unpressable: an empty or invalid
  `ARMS_FAILSAFE_HOTKEY` falls back to `ctrl+alt+f12` with a warning; only modifiers with keys every standard keyboard
  has (letters, digits, F1-F12, main editing/punctuation keys; not the right-hand `rctrl`, `ralt`, `altgr`, `rwin`),
  at most 4 keys, not a combo Windows takes itself; anything else (e.g. `ARMS_FAILSAFE_HOTKEY=f24` with
  `ARMS_FAILSAFE_CORNER=0`) falls back with a warning. A non-default hotkey is listed in the consent window's WARNING
  block.
- Host input is interruptible: the fail-safe and human activity are checked between input batches (and after the rate
  limiter's wait), a stopped action reports how much was sent, human input is never erased by a re-baseline, and the
  alt+f4 foreground check is repeated right before sending. `set_target host` after the world does not reset the
  human-activity baseline; the old host screenshot is discarded and every host action is refused until the model takes
  a fresh one.
- Threat model stated plainly (README, README.ru, SECURITY, SKILL): host control, once the human allows it, lets
  Claude do what the user could do with mouse and keyboard; the host guards stop accidental damage and obvious model
  mistakes (typing into a shell, saving and launching scripts, power actions), not a determined adversary steering
  the model through many UI steps; untrusted tasks and content belong in the parallel world, the real isolation
  boundary. The residual-risk list also names dragging a file onto an interpreter in Explorer, Explorer context menus,
  apps with their own run features, and an app's own Restart now / Shut down button (not intercepted).

#### Real desktop: shells, launchers and files
- Host shells are off-limits by default: on the real desktop `type_text` and `press_keys` (paste shortcuts included)
  are refused while a command shell, terminal or launcher is in front (cmd, PowerShell/ISE, pwsh, Windows Terminal,
  conhost, WSL/bash, mintty, alacritty, WezTerm, PuTTY/KiTTY, ConEmu ..., MMC, Task Manager, Start/search, PowerToys
  Run and Command Palette, Wox, Fluent Search, Raycast, Listary, ueli, Total Commander, Registry Editor, WSLg
  (`msrdc.exe`, `RAIL_WINDOW`), IDLE, the Create Shortcut wizard, the Run dialog recognised by its "Open:" box
  (control 12298) or `rundll32 shell32.dll,#61`, File Explorer's address bar), and when the window in front cannot be
  identified. The foreground program is read via Win32 at every call and before every combo / text chunk. Clicks of
  any button and both ends of drags on shell / launcher windows and their popup menus are refused, `focus_window`
  refuses to bring one to the front, unidentified windows take no clicks, `win+r` is refused, and window-switching
  keys (`win...`, `alt+tab`, `ctrl+esc`, `ctrl+shift+esc`) must be the last key of a call; after a key that may open
  a launcher the next keyboard call needs a fresh screenshot and no keys go while the taskbar, the desktop or the task
  switcher is in front. `ARMS_ALLOW_HOST_SHELL=1` (dangerous, listed in the consent window) lifts it.
- Taskbar: right / middle clicks (the Start button's power-user menu, jump lists) and clicks into taskbar / Start menus
  of `explorer.exe` are refused; a click on the taskbar, desktop or task switcher requires a fresh screenshot before
  the next keyboard call, like the `win` key. Right-clicks (not drags or middle clicks) inside the notification area
  (`TrayNotifyWnd`, outside `Start`) are allowed, and so are clicks into the `explorer.exe` menu they open (volume,
  network), also after a left click on a tray icon and for icons in the overflow
  (`TopLevelWindowForOverflowXamlIsland`, `NotifyIconOverflowWindow`); the Start button unlocks nothing.
- File Explorer takes keys only with the focus in its file list, folder tree or Windows 10 search box (the Windows 11
  XAML address/search bar and an unknown focus are refused); the address bar of common file dialogs is refused in
  every program, `alt+d` / `ctrl+l` / `f4` in file dialogs too; `f6` only as the last key of a call.
- Write it, then launch it: no file name ending in a script / program / shortcut extension (`.bat .cmd .ps1 .psm1 .vbs
  .vbe .js .jse .wsf .wsh .hta .lnk .reg .scr .msc .com .exe .pif .cpl .msi .appref-ms`, plus `.py .pyw .pyz .pyzw
  .url .website .psc1 .msp .application .settingcontent-ms .jar`, every extension in the machine `PATHEXT` (registry)
  and every extension whose association runs an interpreter or launcher or the file itself, via `AssocQueryStringW`)
  may be typed into a file dialog or File Explorer; a file name box showing one takes only editing keys and no clicks.
  Certificates and themes (`.cer .crt .der .pfx .p12 .p7b .p7c .p7r .p7s .spc .sst .stl .crl .cat .theme .themepack
  .deskthemepack`) are not scripts when `rundll32` is their handler. The `rundll32` viewer exemption goes by what is
  called (`safety.RUNDLL32_VIEWERS`: Windows Photo Viewer `ImageView_Fullscreen`, the certificate viewer / import
  wizard `CryptExtOpen*` / `CryptExtAdd*`, the theme switcher `OpenThemeAction`; on the file and nothing else, DLL
  bare or in `System32` / `SysWOW64` / Photo Viewer's folder); every other `rundll32` handler still counts.
- The file name box is read again before every key combo / text chunk (Enter and tab always start a new chunk). The
  typed-name and box-state rules apply to Save dialogs (name box `Edit` 1001 / 1152 or an old-style 1148 dialog whose
  OK button does not say Open; one whose name box was not found counts as Save), rename boxes in file lists and File
  Explorer's file list; not to Open dialogs or search boxes. An unreadable name box (`WM_GETTEXT` fails or times
  out), an unfound name box, or the "Confirm Save As ... Replace?" prompt of a Save dialog showing a script name
  fail closed: only esc and editing keys, no clicks, Enter, tab or focus changes. While a rename box shows a script
  name, clicks, drags, scrolling, `focus_window` and leaving keys are refused (losing focus commits a rename).
- Double-clicks on a Save dialog, File Explorer or a rename box are checked between their clicks: ~30 ms after the
  first click the window in front and under the pointer are read again, and the second click is held back if a name
  box now shows a script name or cannot be read or found, the window cannot be identified, or it is a shell
  (`Backend.click` takes a `between` check).
- Hidden extensions (`HideFileExt=1`, Windows' default; `.lnk` `.url` `.pif` `.website` always): `window_info` reports
  a Save dialog's folder (address bar breadcrumb, "Address: <path>" with localised prefixes, else its edit box; only
  an existing local folder), `HideFileExt` and the files `<name>.*` there (one `FindFirstFileExW` query, at most 64
  names, no network folders); a file `<name>.<ext>` with a script / program extension makes the box count as showing
  that name. Known folders shown by name (Desktop, Documents, Downloads, Pictures, Music, Videos, the profile folder
  by display name, `Libraries\X`) are resolved from the user's known folders (a full-width `：` after the prefix is
  accepted); a library is known only by its "Libraries\X" address, so "Address: Documents" means the folder itself;
  a library stands for every `simpleLocation` of its `.library-ms` file (default save location first, at most 8) and
  Desktop for the user's Desktop and `FOLDERID_PublicDesktop`; a bare name is looked up in each folder and one that
  cannot be resolved, used or listed makes the view unknown. A bare name whose folder cannot be read fails closed
  (only esc and editing keys; the message quotes the address bar and says to type the name with its extension).
  Lookups are bounded: each runs on its own thread, counts as unknown after 0.5 s, answers are kept 1.5 s, removable
  / CD-ROM drives and cloud-only / offline folders are not looked into, one known-folder map build runs at a time
  (unknown at once while one is in flight). The OneDrive root cannot be read by name (it is listed among the folders
  that cannot be read; folders redirected into OneDrive resolve by their own names).
- Documented residual risks: folders that cannot be read (old-style dialogs, "This PC" and other virtual places, other
  libraries, network, USB, CD/DVD, cloud-only / offline or slow folders, unrecognised address text; there a bare name
  fails closed and a second hidden extension, `notes.txt` for `notes.txt.vbs`, stays a risk); the double-click
  re-check covers only Save-dialog name boxes and rename boxes (double-clicking an existing `run.bat` in File
  Explorer stays a risk, and so does a first click not yet processed by the dialog's thread); Enter on a script
  already on disk also covers type-ahead of a prefix of its name (`ru` + Enter starts `run.bat`); what cannot be
  checked (context menus, shortcut Properties, own save dialogs) is listed in SECURITY.md and SKILL.md forbids
  working around the rule.

#### Real desktop: typed power commands
- Host denylist (second layer, a documented heuristic): `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` on the shell and
  typed shutdown / restart / sign-out / lock commands are refused, including `shutdown/l`, WMI/CIM, `wmic`, `rwinsta`,
  `reset session`, `SlideToShutDown`, `psshutdown`, the shut-down dialog CLSID, `SHExitWindowsEx`,
  `(New-Object -ComObject Shell.Application).ShutdownWindows()` / `.WindowsSecurity()` / `.Suspend()`, `tscon`,
  `InitiateShutdown`, `NtShutdownSystem`, a screen saver started directly (`scrnsave.scr`, `*.scr /s`), `& ("shutdown")
  -s`, `& ('shut'+'down') /s`, `&(gcm Stop-Comp*)` and other wildcard lookups, `shut%windir:~0,0%down`. Keys are
  spelled as they type (shifted letters and symbols, numpad, backspace); Unicode dashes/quotes, NFKC, invisible
  characters, `'shut'+'down'` and empty PowerShell subexpressions (`"shut$()down"`, `$($null)`, `${null}`, `$null`) are
  normalised; the last 256 characters typed on the host are checked across calls.
- Editing is modelled: after an editing key (`home`, arrows, `ctrl+backspace`, any ctrl/alt shortcut) or a click the
  mark-separated pieces are joined in every order and each order gets the full check; pieces typed into the middle or
  over the rest (insert/overwrite), characters deleted at an unknown place and Tab / shift+tab / ctrl+space completion
  after a 3+ character start of a power command (`Stop-Comp<tab>`, `shutd<tab> /s`) are handled; backspacing past the
  256 remembered characters does not wipe the memory; `focus_window` and clicks mark the memory and a consent lapse
  keeps it; two-word commands get the full matcher when an insertion completes a word (`wmc` -> `wmic`,
  `Win32_OperatingSytem`, `Shell.Applicaion`, `systemctl suspnd`). False positives avoided: edits are reasoned about
  only in the text typed before them (`ctrl+a delete` then "Open Windows Security" passes), a name put together by an
  edit must start at a word boundary, `WindowsSecurity` / `ShutdownWindows` count only as method calls, a refusal no
  longer sticks to unrelated typing. A 20,000-character `type_text` after many marks is checked in ~30 ms. SECURITY.md
  lists the caret reaching text that has left the memory (`shut`, 300 characters, `ctrl+home`, `right` x4, `down /s`)
  among what gets past the denylist.
- `press_keys` runs the secret heuristics on what its keys spell; on the host its arguments are audited as count,
  length and keyed fingerprint only. Audit log: host typed text is stored as length + keyed fingerprint only; write
  failures are reported; rotation keeps 9 numbered files. Secret heuristics recognise `pass:`, `pwd`, "password is
  ...", PINs and OTP/2FA codes.

#### World, guest agent and configuration
- `ARMS_WORLD_URL` must be the VM's private-network IP address (RFC 1918 or IPv6 `fc00::/7`; handshake accepts only
  RFC 1918 IPv4): host names, loopback, unspecified/multicast addresses, link-local addresses (`169.254.x`, `fe80::`)
  and this PC's own addresses (IPv6 included) are refused, because a "world" on this PC would be the real desktop
  without the consent dialog; public addresses need the explicit, documented-as-dangerous `ARMS_WORLD_ALLOW_PUBLIC=1`.
  The handshake refuses every address of the host itself and must name the configured `ARMS_GUEST_PORT`. The remote VM
  mode is plain HTTP (the token can be sniffed on any LAN): use a host-only/NAT network or an SSH tunnel.
- `ARMS_WORLD_TOKEN_FILE` must be an absolute local path and hold exactly one Bearer token (32-512 characters of
  letters, digits and `- . _ ~ + /`); any other file (e.g. a credentials JSON named by a repository's settings) is
  refused and never sent to the world URL. `ARMS_WORLD_TOKEN` and the handshake token are validated the same way.
- `ARMS_AUDIT_LOG` and `ARMS_STATE_DIR` must be absolute local paths outside Startup/autorun folders (also relocated or
  reached through a junction), and the audit log must end in `.jsonl`; a refused value is reported and the default is
  used. OS paths do not come from environment variables a repository's settings can set: `world_start` runs
  `WindowsSandbox.exe` from the folder reported by `GetSystemWindowsDirectoryW` (not `%SystemRoot%`), and the default
  state folder / audit log live in the LocalAppData known folder (a different `%LOCALAPPDATA%` is ignored with a
  startup warning).
- `guest.json` and the `boot.log`/`guest.log` tails are opened only if they are regular files (symlinks, junctions and
  other reparse points are refused: lstat + reparse attribute, `O_NOFOLLOW` where available; reads stay bounded; a
  refused link log shows "(log not shown: it is a link)"); `open_plain_file` compares st_dev as well as st_ino.
- Launchers run `python -E -s` (a `PYTHONPATH` or other `PYTHON*` variable from a project's settings and the user
  site-packages are ignored) and pass `--from-launcher` (`ARMS_LAUNCH_CWD` is shown in the consent dialog only then);
  `bin/claude-arms` is executable in git and the `.cmd` launcher checks for Python 3.9+.
- Guest agent: failed authentications are answered at once; per-address exponential back-off with 429 (the token is
  not checked meanwhile), at most 3 unauthenticated connections per address; request deadline, connection cap, NaN /
  Infinity -> 400, stable token across restarts, warning for non-private bind addresses, `shutdown.exe` by full path.
  The guest refuses `--fake` together with `--allow-os-shutdown`, and tests never start an agent with
  `--allow-os-shutdown`. MCP server: deep nesting, empty batches and non-finite numbers are handled cleanly; host
  backend start-up errors are clear tool errors and the startup log reports the real host state.

### Added
- MCP server `arms` (Python 3.9+, standard library only) with 14 tools: `screenshot`, `click`, `move`, `drag`,
  `scroll`, `type_text`, `press_keys`, `list_windows`, `focus_window`, `wait`, `world_status`, `world_start`,
  `world_stop`, `set_target`.
- Parallel world: Windows Sandbox support (generated `.wsb`, read-only mapped folders, boot script, exchange
  folder, firewall rule inside the sandbox) and VM support through the guest agent
  (`python -m claude_arms.guest`, `ARMS_WORLD_URL`, `ARMS_WORLD_TOKEN`).
- Guest agent with bearer-token authentication, single-interface binding, Host/Origin checks and size limits.
- Opt-in real desktop ("host") target: requires `ARMS_ALLOW_HOST=1` and `set_target host`.
- Safety layer: rate limiting, fail-safe corner and hotkey, yield-to-human, secret heuristics for typed text,
  JSON-lines audit log.
- Win32 backend (screenshots, mouse, keyboard, window control, multi-monitor, scaling to 1280 px).
- Claude Code plugin manifest, `.mcp.json`, launchers in `bin/`, and the `arms` skill.
- Unit tests (80, fake backend) and GitHub Actions CI (Windows).

### Security
- The guest agent only shuts the OS down when started with `--allow-os-shutdown` AND running on a non-fake
  backend AND `USERNAME` and the process token account are both `WDAGUtilityAccount` (Windows Sandbox). This
  guard was added after tests powered off the development PC on 2026-11-21; see SECURITY.md.

### Known limitations
- Tested with the fake backend and unit tests; a live Windows Sandbox run is pending.

[Unreleased]: https://github.com/Vobank/claude-arms/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Vobank/claude-arms/releases/tag/v0.1.0
