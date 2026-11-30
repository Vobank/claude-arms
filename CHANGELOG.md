# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added (show the world your project)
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

### Added (shared world, doctor, first run)
- World ownership lock (`world/owner.json`: session id, pid, since, heartbeat refreshed every 30 s): a second session
  gets "the world is in use by another session since HH:MM; call world_stop there or wait" from `world_start`,
  `world_stop` and every world tool; a lock silent for more than 10 min is taken over.
- Idle auto-stop: `ARMS_WORLD_IDLE_STOP_MIN` (default 30, 0 = never) stops the sandbox this session started after that
  many minutes without an arms tool call (same guarded stop as `world_stop`); a world it did not start is never
  stopped. Session exit releases the lock and leaves the sandbox as it is.
- `python -m claude_arms doctor` and MCP tool `doctor`: read-only green/red check (Python, Windows Sandbox feature,
  Docker, token/config files, state folder, world owner) with exact fixes; never enables anything.
- Tests: tests/test_world_lock.py (fakes only).

### Changed (docs)
- README quickstart: the first prompt now uses Command Prompt (the 24H2 sandbox has no Notepad) and says up front
  that enabling Windows Sandbox needs admin rights and one reboot; mirrored in README.ru.md. The ~900-word UI
  elements paragraph is split into bullets (meaning unchanged).

### Added (Linux world in Docker Desktop, experimental)
- X11 hardening: setup keycode range validated, per-request reply caps, 30 s deadline per request (connection dropped
  on expiry); guest `--x11` refuses to start outside a container unless `--x11-allow-real-display`.
- docs/linux-world.md: loopback mode verified live from Windows 11 + Docker Desktop 29.9; PowerShell `docker run`
  block, Git Bash path note, LF for `arms-world.sh` (`.gitattributes`), Linux-only steps marked, xterm with DejaVu font.
- `ARMS_WORLD_CONTAINER=1` (startup warning): `ARMS_WORLD_URL` may be an IPv4 loopback literal (127.0.0.0/8), the
  published port of a Docker Desktop container. Nothing else is relaxed. A loopback world must prove it is not this
  PC: `WorldManager` refuses `world_start`, `world_status` and every tool unless the agent's `/v1/info` reports
  backend `x11` (checked per connection and again after a reconnect).
- Guest `--advertise IP:PORT` (repeatable, max 4): extra exact `Host` header values for a published port; IP
  literals only, loopback or private; refused without `--x11` / `--fake`; forwarded by `--supervise`.
  `arms-world.sh` reads `ARMS_ADVERTISE`. docs/linux-world.md: "Windows or macOS host (Docker Desktop)".

### Added (Linux world, experimental; 686 tests)
- `claude_arms/backends/x11/`: a minimal pure-stdlib X11 protocol client and backend for a Linux world - DISPLAY
  parsing (unix socket, abstract socket, TCP), MIT-MAGIC-COOKIE-1 from `$XAUTHORITY`, connection setup, `GetImage`
  (ZPixmap, in bands, LSB/MSB, 16/24/32 bpp) scaled with 2x2 supersampling and encoded by `png.py` with a pointer
  arrow, XTEST `FakeInput` for move / click / drag / wheel / keys, keysym mapping for key names and typed text
  (spare-keycode binding for characters the map lacks, restored afterwards), EWMH window list / focus / foreground
  with a `QueryTree` fallback when there is no window manager.
- Guest: `python -m claude_arms.guest --x11`; off Windows the guest refuses to start without `--x11` or `--fake`.
- `docs/linux-world.md`: Dockerfile (Debian slim + Xvfb + openbox + the guest), start script, network setup without
  port publishing, lifecycle. README section; SECURITY.md "The Linux world" (isolation model).
- `tests/test_x11.py` + `tests/fakex.py`: encoding/decoding against byte fixtures written from the X11/XTEST specs,
  a fake X server over a socketpair, parity with the `Backend` interface and `FakeBackend`, the guest HTTP API on
  top of the X11 backend.
- First live run (Docker Desktop, Debian bookworm + Xvfb + openbox, host side over the real HTTP protocol from a
  second container): screenshots, window list, focus, move / click / drag / wheel, keys and Unicode typing work. Found
  and fixed in the documented start script: xterm started before openbox owned the display stayed unmapped (empty
  `_NET_CLIENT_LIST`) - apps now start once `_NET_SUPPORTING_WM_CHECK` is set; the C locale made xterm drop every
  typed character outside Latin-1 - `LANG=C.UTF-8`; a wheel over the empty desktop switched to another of openbox's
  four desktops - one desktop. The X11 window list now also marks `active` (exactly `_NET_ACTIVE_WINDOW`), like the
  Windows guest.

### Fixed (recipes, live run in Windows Sandbox)
- No typing or key step of a recipe could be recorded or replayed in the world: the world backend did not report the
  foreground window, so it was always "unknown" (fail closed). It now comes from the guest's window list (the one
  window marked foreground; none, several or a malformed entry stays unknown). Verified live: a recipe recorded in
  the sandbox (focus Explorer, click Downloads by id, focus cmd, type a parameterised line) replayed with another
  parameter value.
- The guest's window list marks `active` (exactly the foreground window); with a dialog open both the dialog and its
  owner are marked `foreground`, so the world's foreground is taken from `active` - and if the foreground window is
  not in the list (an untitled or tool-window dialog) it stays unknown rather than falling back to its owner. Older
  guests without `active`: the single `foreground` entry.

### Fixed (recipes, round 5)
- A step whose input was sent but whose follow-up screenshot then raised (`BackendUnavailable`: the world dropped or
  the host backend went away; other backend errors only become a text note and the step is recorded) is no longer lost
  from the recording: the recording becomes unsavable instead of silently missing the step. Its problem text says "the
  input was sent but the call failed afterwards".
- Docs: example parameters are substituted only in typed text and the expected window title of typing steps.

### Fixed (recipes, rounds 3-4)
- The password-field check while recording fails closed also when the walk hit the element limit or max depth, or
  skipped a subtree of another process (a hosted WebView2 / RDP child could hide a focused password field).
- `record_recipe` refuses a link (symlink / junction) at the recipe folder or file up front.
- Validation: a click without an automation id needs a name that is not empty or only wildcards / spaces.
- Docs: replay does not repeat the password-field check; the context title match and the ordinary checks guard it.

### Fixed (recipes, strict review)
- A recorded click always stores the element's shown name (never "any name"); a click on an element with neither a
  name nor an automation id is not recorded (the recording becomes unsavable and the model is told why).
- `type_text` / `press_keys` steps carry the foreground window's program and title (a template with the example
  parameters) and a replay stops, before sending anything, when another window or an unexpected dialog is in front.
  Recipe files without that context are not usable.
- Recipe store: refuses a link as the folder or a file (`is_link` / `open_plain_file`), unique temporary file per write.
- Example parameter values must be 3+ characters and replace whole tokens only ("ab" no longer rewrites "table").
- Replay reads elements with `offscreen=False` like `click_element`; an unexpected exception inside a step still writes
  the "stopped" audit line. Tests for a truncated walk (errors / time / nodes / limit) stopping the click.
- Docs: `on_host` is advisory (host consent is the real gate), `recorded_on` is not enforced on replay.

### Added (recipes)
- `record_recipe` / `stop_recipe` / `run_recipe` / `list_recipes`: record the model's own `focus_window`,
  `click_element`, `type_text`, `press_keys` and `wait` calls as a named recipe addressed by structure (window:
  program + title pattern; element: control type, automation id, name pattern, ancestor path; text with `{param}`
  placeholders made from example values) and replay it. A replay re-resolves every step and runs it through the same
  tool methods and checks; it stops at the first missing / ambiguous / refused step and reports where. World only
  unless `on_host: true`. Recordings with pixel actions, target changes, partial input, secret-looking text or
  typing into password fields are not saved. JSON in `<state dir>\recipes`, validated on every load, size-bounded.
- UI element records carry `path` (control type + automation id of each ancestor), set by `uia.walk` in every
  backend and passed through the guest.

### Fixed (first live run in Windows Sandbox; 533 tests)
- `list_elements` / `click_element` found nothing in the parallel world: inside Windows Sandbox UI Automation reports
  ProcessId 0 for every element, so every subtree counted as "another program" (seen live with File Explorer and cmd).
  Only when UI Automation reports no process for the listed window itself (no-pid mode): an element with its own
  window takes the process of that window from Win32, one without a window takes its parent's (it is served by that
  window's provider). Wherever UI Automation reports processes (the host) nothing changes: an unknown process stays
  foreign. Limit of the world mode documented in SECURITY.md. A VM memory process alone counts as a running sandbox.
- `world_start` refused for ~10 minutes after `world_stop` ("a Windows Sandbox is already running"), and `world_stop`
  answered "stopping": on Windows 11 26100 the sandbox's windowless viewer process (WindowsSandboxRemoteSession.exe)
  outlives the VM. A viewer alone - no server/client process, no VM memory process - no longer counts as a running
  sandbox; stop now reports "stopped" (~14 s) and a new world starts right away.

### Security (hidden-text / "ASCII smuggling"; 525 tests)
- `sanitize.clean` / `clean_tail` (UI element names and ids, window titles, guest data, log tails, consent dialog text) now remove control characters, U+2028/U+2029 and every Unicode format character (category Cf: tag characters U+E0000-E007F, zero-width characters including ZWJ/ZWNJ, word joiner and invisible operators U+2060-2064, soft hyphen, U+180E, U+061C, interlinear annotation, bidi controls, BOM), plus Hangul fillers, U+034F, U+17B4/5 and variation selectors (both blocks). Single linear pass over at most 4x the field limit. When invisible characters were removed the field ends with "[hidden characters removed]" (inside the field limit). ZWJ is stripped as well: emoji sequences fall apart into their parts, which is harmless in UI names.

### Fixed (round 14; 520 tests)
- `read_handshake` treats a deeply nested `guest.json` (RecursionError within the 16 KiB cap) as malformed instead of
  failing `world_status`/start.
- `open_plain_file` compares st_dev as well as st_ino (an inode of 0 is no longer skipped); a refused link log shows
  "(log not shown: it is a link)"; tests create a real Windows junction (`mklink /J`).

### Fixed (round 13; 517 tests)
- Element name filters on the host match exactly the name shown (a secret-looking name hidden as `(hidden: ...)` can no longer be
  probed piece by piece). Unused import removed; README: elements without a RuntimeId get no id.
- `guest.json` and the `boot.log`/`guest.log` tails are opened only if they are regular files: symlinks, junctions
  and other reparse points are refused (lstat + reparse attribute, `O_NOFOLLOW` where available); reads stay bounded.
- Documented that the remote VM mode is plain HTTP (the token can be sniffed on any LAN); use a host-only/NAT network or SSH tunnel.
- Deeply nested JSON bodies/responses (RecursionError) give a clean 400 / invalid-response error.

### Fixed (UI elements, round 10; 513 tests)
- `click_element` point check: a matching RuntimeId is no longer enough. The element's current control type,
  automation id, name and class are hashed (same keyed hash as the id) and compared with the id's hash, so a legacy
  positional RuntimeId that moved to the neighbour after the walk (list box item deleted) is refused. The id goes through
  the backend call and `POST /v1/element_at_point` (the guest compares with its own key and echoes `element_id`; an
  old guest is refused). Fake backend re-indexes positional ids and does the same.
- A failing input probe inside the click's final human check is reported as a probe failure, not as "a human is using
  this PC". `exact` stays only for the wire echo (commented). SECURITY.md: the gap before the click is no longer
  called microseconds.

### Fixed (UI elements, nits; 502 tests)
- `before_action`: a failing input probe no longer drops pending human activity or the baseline, so the human refusal
  still fires once on the next good probe.
- `click_element` no longer passes the always-false `exact` argument (the wire field and its echo check stay).
- Docs: editable combo boxes (click the inner Edit / drop-down Button), README.ru.md describes the point check.

### Fixed (UI elements, round 8; 501 tests)
- `click_element` point check: replaces the control-type allowlist (`LEAF_CONTROL_TYPES` is gone). A hit inside the target is
  allowed only if the hit element and every element up to the target are Text or Image; any other type on the path
  (Button, Hyperlink, Group...) refuses: a TabItem whose center is its close Button, a TextBlock with an inline Hyperlink.
  Win32 reads the ControlType of each element it walks; Fake and the guest apply the same rule; the guest echoes
  `passive: true` and an old guest is refused.
- `click_element` on the host refuses when the window at the point cannot be determined (fail closed; the world is
  unchanged). `before_action` fails closed when the input probe throws. Duplicate "out of date" removed from a message.

### Fixed (UI elements, round 7; 496 tests)
- `click_element`: the container denylist is now an allowlist (`LEAF_CONTROL_TYPES`: Button, Hyperlink, CheckBox,
  RadioButton, MenuItem, TabItem, Text, Image, Edit, ComboBox). Only those may be hit through a descendant; every other
  type (Tab, MenuBar, Menu, ToolBar, StatusBar, Header, Calendar, SplitButton, templated rows, unknown / custom types)
  needs the element at the point to be the element itself. The refusal text is unchanged.
- The guest echoes `exact` and the checked RuntimeId; `RemoteBackend` refuses an answer without the echo (an old guest
  silently ignored `exact`): "the guest is out of date: update the world".
- A click refused after the slow point check keeps human input that happened meanwhile pending (the refusal's
  re-baseline used to swallow it). `human_since_check` fails closed when the input probe throws.
- `Bounded` (the UI Automation worker runner) no longer calls a worker "stuck" while it has finished its query but its
  thread has not exited yet: this refused back-to-back element queries at random (the flaky `PositionalIdTest`).
- Tests that kill the round-7 mutants (win32 `exact` early return, guest `exact` handling / validation, remote
  backend sending `exact`, the abort check before the click); allowlist moved out from between the imports; long
  docstring wrapped.

### Fixed (UI elements, round 6; 474 tests)
- `click_element`: the UI Automation point check now runs first and the window under the point / foreground window are
  read afterwards, so the covered-window compare and the shell / taskbar pointer rules judge a fresh snapshot; the
  fail-safe and the human-yield are checked once more right before SendInput. The point check is repeated after the
  rate limiter in every case (host with the shell rule off, and the world), not only on the host.
- Clicking a container (Document, Pane, Group, List, Tree, Table, DataGrid, Custom, Window) now needs the element at
  the point to be the container itself (a cookie banner inside a Document is a descendant and passed before); the
  refusal says to click a specific child element. New `exact` flag of `element_at_point_matches` (guest route too).
- `_safearray_ints` checks the array's element type (VT_I4) and fails closed otherwise; formatting restored in the fake
  backend and `_safearray_ints`.
- Docs: the world has no "window at a point" call, so only the element point check applies there.
- Name / index clicks on elements that have no RuntimeId are now refused (their click point cannot be checked); click by
  coordinates after a screenshot instead.

### Fixed (UI elements, round 5; 469 tests)
- `click_element` now checks the click point with UI Automation: just before the click `ElementFromPoint` must return
  the target element or one of its descendants (RuntimeId comparison, walking up at most 25 control-view parents), so a
  sibling control of the same window or a web modal / cookie banner over a still-listed element is refused instead of
  pressed. Bounded worker thread with a hard timeout, every COM pointer released, fails closed (COM error, timeout,
  no answer, backend without the call). New backend method `element_at_point_matches` (Win32, fake, remote) and an
  authenticated guest route `POST /v1/element_at_point`, so the world gets the same check.
- The audit fingerprint (`hmac_12` of typed text) and the keyed digests (element-id hash) now use separate subkeys;
  before, the fingerprint of `"element-id\0" + ident` equalled the id hash, so the audit log was an oracle for hidden names.
- The stale-id refusal mentions that ids are per process (a restart invalidates them); the skill says so too.

### Fixed (UI elements, round 4; 451 tests)
- An element `id`'s identity hash is now an HMAC-SHA256 under a random per-process key over the unredacted, uncut
  type, automation id, name and class. Before, on the host secret-looking names were replaced by the hidden
  placeholder before hashing, so all such items of one type shared a hash and after a positional shift
  (`LB_DELETESTRING 0`) a stale id clicked the neighbour; the unkeyed hash over the first 300 characters also let the
  model test guesses about a hidden name offline. Ids are verified by the process that made them (the guest's by the
  guest).
- Standard combo box drop-downs (`ComboLBox`) and menus (`#32768`) are unowned top-level windows; a click on an element
  that lives in one, of the listed window's process, is now allowed (same window checks); other covering windows are
  refused with their class named and a hint to list that window directly.
- README: the id hash description includes the automation id; the skill notes that a changing name invalidates an id.

### Added
- **UI elements by structure** - `list_elements` lists the controls of the foreground window (or one by title /
  process / handle) through Windows UI Automation: name, control type, automation id, rectangle and center in
  screenshot pixels, enabled / focused; filters by name substring, control type and automation id; capped output and
  depth; a hard timeout per query (UI Automation can hang on unresponsive apps). `click_element` clicks an element
  found by such a query at the center of its rectangle through the existing click path, so consent, the host shell
  rule, the taskbar rules, fail-safe, human yield and the rate limit apply unchanged; no UI Automation Invoke /
  SetValue. Password fields are listed without their name and values are never read; the consent window, Windows'
  security prompts and (on the host) shells and launchers are never listed. Raw ctypes COM calls to
  `IUIAutomation` (no comtypes, no PowerShell); also in the world via a new authenticated guest route
  `POST /v1/elements`; the fake backend supports it (374 tests).
  Hardened after review: owned windows of other processes (a credential prompt owned by a browser) are left out of a
  listing and counted; on the host minimized, cloaked and other-virtual-desktop windows are not read, and
  secret-looking names, automation ids and classes are hidden before the filters run (so match counts cannot leak
  them) and in click messages; `click_element`'s `index` is the number `list_elements` shows for the same query, and
  an unclickable element at that number is refused instead of being replaced; a click is refused unless the window
  at the click point is exactly the listed window (not just the same program); an element that vanishes mid-walk
  or times out gives a partial result instead of an error; a guest's refusal is audited as "refused" (HTTP 422); the
  server's own pid is only compared on the host (393 tests).
- **UI elements, second review round** (430 tests): every listed element has an opaque `id` (its UI Automation
  RuntimeId, read from the cache request and freed properly; the fake and guest backends carry it too) and
  `click_element` takes `id` (preferred) - the click goes only to that element and is refused if it is gone; `index`
  now needs `expected_name` and is refused if the element at that number is not the one the model saw; a click-time
  walk that was cut short by errors, the time limit or the element budget never clicks (and neither does a lone match
  from a depth-limited walk); a child that cannot be fetched from a UI Automation array now counts as an error.
  On the host, windows parked outside every monitor and fully transparent layered windows (alpha 0) are refused like
  minimized ones, and a failing cloaked-state query counts as cloaked. An owned popup of the same process as the
  listed window (combo box drop-down, menu) no longer counts as "another window covering the element" (other guards
  unchanged); UWP frames (`ApplicationFrameHost.exe`) read their one hosted `Windows.UI.Core.CoreWindow` process
  after the same window check (not verified live: documented in SECURITY.md). Name filters match only the shown
  (150-character) name, and the secret check runs on the whole name before it is cut. The after-read re-check of the
  Win32 backend, the fake backend and the guest's 422 -> refused mapping are covered by tests.

- **UI elements, third review round** (446 tests): an element `id` now also binds the element's identity (a hash of
  control type, automation id, name and class after the RuntimeId): the RuntimeId of legacy Win32 controls (tabs, list
  boxes, menus, toolbars, combo lists) is positional, so after deleting item 0 the old id of item 1 pointed at the
  next item and `click_element(id=...)` clicked the neighbour (reproduced live on own windows); now such a click is
  refused ("list again"); the fake backend can reuse positional ids (`"positional": True`) for the regression
  test. `MAX_ID` is 160 so the longest real id (155) can be passed back, and id validation no longer accepts a trailing
  newline. An owned popup of the listed window is only allowed for an element that lives in it (the element carries
  its top-level window, UIA NativeWindowHandle resolved with `GA_ROOT`); the program's own "Save changes?" box over a
  listed element now counts as covering it (the old test asserted the opposite). UWP: only a CoreWindow whose real
  window is a child of the listed ApplicationFrameHost frame and belongs to its own process is adopted; the window
  check sees its real class and title; the adopted window is re-checked after the read. Host visibility: a layered
  window with constant alpha below 8 is treated as invisible. Docs now say exactly which clicks a depth-limited search
  refuses (name / type queries) and which it does not (`id`, `index` + `expected_name`).

### Documentation
- The repository is also a one-plugin marketplace (`vobank-arms`), so `arms` can be installed straight from it as well as from the `vobank` marketplace; a clean install was checked to connect.
- Power-button residual (an app's own Restart now / Shut down button is not intercepted) added to README, SECURITY and the skill; the guards are described as covering power keys and typed power commands; the condensed translations now match the English README on the Python launcher and the consent window; regression test that a library's plain display name is not mapped (336 tests).

### Security
- Reviews #14–#15: a library is known only by its "Libraries\X" address, not by its plain display name, so "Address: Documents" (Pictures, Music, Videos) means the folder itself again: saving a bare name there works even when the library has extra or unreadable locations. A name shared by two folders with the same save location maps to the union of their folders.
- Host guard fixed after review #13:
  - **Libraries and Desktop merge several folders**: a library view shows the files of every location in it and
    Desktop also the Public Desktop's items, but only the default save location / the user's Desktop was looked
    into - `run.bat` in another location showed as a bare `run` that was allowed. A library now stands for every
    `simpleLocation` of its `.library-ms` file (default save location first, at most 8) and Desktop for the user's
    Desktop and `FOLDERID_PublicDesktop`; a bare name is looked up in each folder (bounded as before), and one
    folder that cannot be resolved, used or listed makes the view unknown - a bare name then fails closed.
  - **OneDrive root**: its names come back only as `::{018D5C66-...}` (also from
    `SHGetKnownFolderItem` -> `IShellItem::GetDisplayName`, checked on Windows 11), so it was never found by name
    although the docs listed it; it is no longer read and is now listed among the folders that cannot be read.
    Folders redirected into OneDrive (Desktop, Documents, Pictures) still resolve by their own names.
  - **Known-folder map build**: only one build thread runs at a time; while one is in flight the answer is
    "unknown" at once (no new thread, no pile-up of hung threads), a late result is still used, and after a build
    outlived its 3 s no retry blocks an action again.
- Host guard fixed after review #12:
  - **Known folders shown by name** (a false positive from #11): a real Save dialog's address bar shows Desktop,
    Documents, Downloads, Pictures, Music, Videos by their localised names, the profile folder by the account's
    display name and a library as `Libraries\Documents` - not by path - so a bare name failed closed in the default
    folder of nearly every app while extensions are hidden. `window_info` now looks such a name up among the user's
    known folders (`SHGetKnownFolderIDList` + `SHGetNameFromIDList`, `SIGDN_DESKTOPABSOLUTEEDITING` /
    `SIGDN_NORMALDISPLAY`; the path from `SHGetKnownFolderPath`, a library's default save location from its
    `.library-ms` file; read once per process on a COM thread of its own; a name shared by two folders is left
    out) and accepts a full-width `：` after the prefix. Checked read-only on real Windows 11 Save dialogs
    (Desktop, Documents, Downloads, Music, the profile folder).
  - **Bare-name refusal message**: quotes what the address bar shows instead of blaming "not a local folder", and
    says to type the name with its extension.
  - **Folder lookups bounded**: each folder check / listing runs on a thread of its own and counts as unknown after
    0.5 s (at most 1 s of waiting within 2 s; none while one is stuck), answers are kept for 1.5 s, and removable /
    CD-ROM drives and cloud-only / offline folders (`FILE_ATTRIBUTE_OFFLINE`, `RECALL_ON_OPEN`,
    `RECALL_ON_DATA_ACCESS`) are not looked into.
  - Docs: which folders still cannot be read (old-style dialogs, "This PC" and other virtual places, other
    libraries, network, USB, CD/DVD, cloud-only / offline or slow folders, unrecognised address text) - there a
    bare name fails closed and a second hidden extension (`notes.txt` for `notes.txt.vbs`) stays a residual risk.
- Host guard fixed after review #11:
  - **Hidden extensions**: with `HideFileExt=1` (Windows' default; `.lnk` `.url` `.pif` `.website` always) a Save
    dialog's name box shows `run` for `run.bat`, so every name-box check was blind - selecting or double-clicking
    `run.bat` in Save As overwrote it. `window_info` now also reports a Save dialog's folder (the address bar's
    breadcrumb `ToolbarWindow32` 1001, "Address: <path>" with localised prefixes, else its edit box; only an
    existing local folder), `HideFileExt` and the files `<name>.*` there (one `FindFirstFileExW` query, at most 64
    names, no network folders); a file `<name>.<ext>` with a script / program extension (fixed list, `PATHEXT`,
    handler-flagged) makes the box count as showing that file's name. A bare name whose folder cannot be read
    fails closed (only esc and keys that edit the name; the message says to type the full name with its
    extension). (This also failed closed for known folders shown by name - fixed after review #12, above.)
  - **Consent window hint**: when extensions are hidden it says that showing them makes the file-name guard more
    reliable.
  - Docs: the double-click re-check covers only Save-dialog name boxes and rename boxes (double-clicking an
    existing `run.bat` in File Explorer stays a residual risk); a first click not yet processed by the dialog's
    thread is a residual case too.
- Host guards fixed after review #10:
  - **Double-clicks are checked between their clicks**: a double-click on `run.bat` in a Save As file list
    selects it (the name box then shows `run.bat`) and presses Save over it - the check ran only before the first
    click. A double-click on a Save dialog, File Explorer or a rename box now sends its first click, reads the
    window in front and under the pointer again about 30 ms later (inside the double-click time) and holds the
    second click back if a name box now shows a script name or cannot be read or found, the window cannot be
    identified, or it is a shell (`Backend.click` takes a `between` check).
  - **Replace prompts of Save dialogs**: the "Confirm Save As - x already exists. Replace?" prompt (a dialog
    without a name box owned by a Save dialog; `window_info` reports the owner via `GW_OWNER`) counts as showing
    the owner's name box: while it shows a script name or cannot be read only esc is allowed there - no clicks, no
    Enter, no letters (`y` presses Yes), no text.
  - **A Save dialog whose name box is not found fails closed** like an unreadable one (only esc and editing keys,
    no clicks, Enter or tab), with its own message.
  - **Tray menus after left clicks and in the overflow**: a left click on a notification-area icon (Safely Remove
    Hardware opens its menu on a left click) and left / right clicks on icons in the hidden-icons overflow
    (`TopLevelWindowForOverflowXamlIsland`, `NotifyIconOverflowWindow`) also unlock a click into the
    `explorer.exe` menu they open; the Start button still unlocks nothing. Tested on Windows 10 and vertical
    taskbar layouts too.
  - **rundll32 viewers by DLL and entry point**: the exemption no longer goes by extension but by what `rundll32`
    calls - Windows Photo Viewer (`PhotoViewer.dll` / `shimgvw.dll` `ImageView_Fullscreen`), the certificate
    viewer / import wizard (`cryptext.dll` `CryptExtOpen*` / `CryptExtAdd*`) and the theme switcher
    (`themecpl.dll` / `themeui.dll` `OpenThemeAction`), on the file and nothing else, with the DLL bare or in
    `System32` / `SysWOW64` / Photo Viewer's folder (`safety.RUNDLL32_VIEWERS` replaces
    `RUNDLL32_VIEWER_EXTENSIONS`). `.png` with Photo Viewer as its default no longer counts as a script; every
    other `rundll32` handler still counts.
- Host guards fixed after review #9:
  - **The Save As name box is found**: the real Vista-style Save As (`IFileSaveDialog`, `GetSaveFileName`) has no
    control 1148 / 1152 - its file name box is an `Edit` with id 1001 inside a `ComboBox` (id 0). It was not read,
    so with the focus elsewhere (`run.bat` selected in the file list, then a click on Save) the file-name rule did
    not see the name. `window_info` now reads that `Edit` (not the address bar's `ToolbarWindow32`, which also
    has id 1001, nor an `Edit` under `Address Band Root`) and reports `filename_id`; structural tests run
    `window_info` on the control trees of real Save As / Open / old-style dialogs.
  - **Open dialogs and search boxes are free**: the typed-name and box-state rules now apply to Save dialogs
    (name box `Edit` 1001 / 1152, or an old-style 1148 dialog whose OK button does not say Open; a file dialog
    whose name box was not found counts as Save), to the rename box of a file list (an `Edit` inside
    `SHELLDLL_DefView`, in File Explorer or any file dialog) and to File Explorer's file list - not to Open
    dialogs, which only hand a path to their program (an editor opening `tool.py`, an upload of `setup.exe`), and
    not to search boxes (`*.exe` only searches).
  - **An unreadable name box fails closed**: if `WM_GETTEXT` on a Save dialog's name box or a focused rename box
    times out or fails (a hung dialog), it counts as showing a script name - only esc and editing keys, no
    clicks, Enter or focus changes - with a message saying the box cannot be read.
  - **Certificates and themes are not scripts**: `.cer .crt .der .pfx .p12 .p7b .p7c .p7r .p7s .spc .sst .stl
    .crl .cat .theme .themepack .deskthemepack` open through `rundll32` in Windows' certificate viewer / import
    wizard or theme switcher, not as code - for them a `rundll32` handler no longer makes the extension count
    (another interpreter as their handler, `PATHEXT` and the fixed list still do).
  - **Tray icons can be right-clicked**: right-clicks (not drags or middle clicks) inside the taskbar's
    notification area (`TrayNotifyWnd`, outside the `Start` child; `window_info_at` reports `tray_area`) are
    allowed, and so are clicks into the `explorer.exe` menu such a right-click opened (volume, network); the Start
    button and the rest of the taskbar stay refused.
  - **Residual risk named**: Enter on a script already on disk also covers type-ahead of a prefix of its name
    (`ru` + Enter starts `run.bat` - only whole names ending in the extension are refused).
- **Threat model stated plainly** (README, README.ru, SECURITY, SKILL): host control, once the human allows it,
  lets Claude do what the user could do with mouse and keyboard; the host guards stop accidental damage and
  obvious model mistakes (typing into a shell, saving and launching scripts, power actions), not a determined
  adversary steering the model through many UI steps; untrusted tasks and content belong in the parallel world,
  the real isolation boundary. The residual-risk list now also names dragging a file onto an interpreter in
  Explorer, Explorer context menus and apps with their own run features.
- Host guards hardened after review #8:
  - **More executable extensions**: `.py .pyw .pyz .pyzw .url .website .psc1 .msp .application
    .settingcontent-ms .jar` join the list; every extension in the machine `PATHEXT` (from the registry, not the
    server's environment) and every extension whose file association runs an interpreter or launcher
    (`AssocQueryStringW`: Python, PowerShell, cmd, wscript, mshta, rundll32, msiexec, Java, Node ...) or the file
    itself counts too (read-only lookups, cached per process).
  - **Mid-call file name check**: the file name box is read again before every key combo / text chunk, so
    `ctrl+a ctrl+v enter` with `x.bat` on the clipboard and dialog autocomplete + Enter stop before the Enter
    (Enter and tab always start a new text chunk).
  - **Rename box keeps the focus**: while the foreground window's file name / rename box shows a script name,
    clicks and drags anywhere, scrolling, `focus_window` and leaving keys (`alt+tab`, `win+d` ...) are refused -
    losing the focus commits a rename.
  - **Taskbar**: right / middle clicks on the taskbar (the Start button's power-user menu, jump lists) and clicks
    into taskbar / Start menus of `explorer.exe` are refused; a click on the taskbar, desktop or task switcher
    requires a fresh screenshot before the next keyboard call, like the `win` key.
  - **f6** in File Explorer and file dialogs (focus cycling into the address bar) only as the last key of a call.
- **Host shells are off-limits by default** - the new primary host rule, replacing the escalation of string
  heuristics: on the real desktop `type_text` and `press_keys` (paste shortcuts included) are refused while a
  command shell, terminal or launcher is in front (cmd, PowerShell/ISE, pwsh, Windows Terminal, conhost, WSL/bash,
  mintty, alacritty, WezTerm, PuTTY/KiTTY, ConEmu ..., MMC, Task Manager, Start/search, PowerToys Run, the Run
  dialog recognised by its structure, File Explorer's address bar), and when the window in front cannot be
  identified. The foreground program is read via Win32 at every call and before every combo / text chunk, so input
  stops if a shell comes to the front mid-way. Right/middle clicks and drops onto such windows are refused,
  `win+r` is refused, and window-switching keys (`win...`, `alt+tab`, `ctrl+esc`, `ctrl+shift+esc`) must be the
  last key of a call. `ARMS_ALLOW_HOST_SHELL=1` (dangerous, listed in the consent window) lifts it.
- Host shell rule hardened after review #7:
  - **Clicks too**: clicks of any button (left included - console window icon > Edit > Paste, PowerShell ISE's
    Paste / Run Script, the Run dialog's OK) and both ends of drags of any button are refused on shell / launcher
    windows and their popup menus; `focus_window` refuses to bring one to the front; unidentified windows take no
    clicks.
  - **Address bars**: File Explorer takes keys only with the focus in its file list, folder tree or Windows 10
    search box (the Windows 11 XAML address/search bar and an unknown focus are refused); the address bar of
    common file dialogs is refused in every program, `alt+d` / `ctrl+l` / `f4` in file dialogs too.
  - **Write it, then launch it**: no file name ending in a script / program / shortcut extension (`.bat .cmd
    .ps1 .psm1 .vbs .vbe .js .jse .wsf .wsh .hta .lnk .reg .scr .msc .com .exe .pif .cpl .msi .appref-ms`) may be
    typed into a file dialog or File Explorer; a file name box showing one takes only editing keys and no clicks.
    What cannot be checked (context menus, a double-click on an existing script, shortcut Properties, own save
    dialogs) is listed in SECURITY.md, and SKILL.md forbids working around the rule.
  - **Launcher race**: after a key that may open a launcher or switch windows the next keyboard call needs a
    fresh screenshot; no keys while the taskbar, the desktop or the task switcher is in front.
  - **More launchers** (a list of known programs): PowerToys Command Palette, Wox, Fluent Search, Raycast,
    Listary, ueli, Total Commander, Registry Editor, WSLg (`msrdc.exe`, `RAIL_WINDOW`), IDLE (by command line),
    the Create Shortcut wizard.
  - **Run dialog** recognised by its "Open:" box (control 12298) or `rundll32 shell32.dll,#61`, titles as a
    fallback; the refusal says what was detected (Folder Options, Mouse Properties, shortcut Properties are no
    longer refused).
  - SECURITY.md lists the caret reaching text that has left the denylist's memory (`shut`, 300 characters,
    `ctrl+home`, `right` x4, `down /s`) among what gets past the denylist.
- Host denylist reworked as the second layer. False positives removed: edits are reasoned about only in the text
  typed before them (`ctrl+a delete` then "Open Windows Security" passes), a name put together by an edit must
  start at a word boundary (7-field forms with "Results" + "Contoso Ltd" no longer read as `tscon`), the
  "power keyword plus a switch anywhere" and ">6 pieces assemble any name" rules are gone, `WindowsSecurity` /
  `ShutdownWindows` count only as method calls, and a refusal no longer sticks to unrelated typing. Bypasses closed:
  Tab / shift+tab / ctrl+space completion is an edit mark and refused after a 3+ character start of a power
  command (`Stop-Comp<tab>`, `shutd<tab> /s`); `focus_window` and clicks mark the memory; a consent lapse keeps it;
  two-word commands get the full matcher when an insertion completes a word (`wmc` -> `wmic`,
  `Win32_OperatingSytem` -> `...System`, `Shell.Applicaion`, `systemctl suspnd`) and count in any order after a
  mark. The work is bounded: a 20,000-character `type_text` after many marks is checked in ~30 ms (was 12-17 s).
- The fail-safe hotkey may not use the right-hand `rctrl`, `ralt`, `altgr` or `rwin` (missing on many laptops).
- The fail-safe hotkey can no longer be made unpressable: only modifiers with keys every standard keyboard has
  (letters, digits, F1-F12, main editing/punctuation keys), at most 4 keys, not a combo Windows takes itself;
  anything else (e.g. `ARMS_FAILSAFE_HOTKEY=f24` with `ARMS_FAILSAFE_CORNER=0`) falls back to `ctrl+alt+f12` with a
  warning. A non-default hotkey is listed in the consent window's WARNING block.
- OS paths no longer come from environment variables a repository's settings can set: `world_start` runs
  `WindowsSandbox.exe` from the Windows folder reported by `GetSystemWindowsDirectoryW` (not `%SystemRoot%`), and
  the default state folder / audit log live in the LocalAppData known folder; a different `%LOCALAPPDATA%` is
  ignored with a startup warning instead of silently moving them.
- Host denylist after editing keys or clicks: the mark-separated pieces are joined in every order and each order
  gets the full check (`down /s`, `home`, `shut` and `puter`, `home`, `Stop-Com` were let through); pieces typed
  into the middle of the rest or
  over it (insert/overwrite mode) and characters deleted at an unknown place (backspace after an editing key, the
  `delete` key, which no longer erase the mark) are modelled.
- Host denylist: backspacing past the 256 remembered characters no longer wipes the memory (`shut`, 300 `x`,
  300 backspaces, `down /s` was let through); a sticky mark makes what follows count as the end of a power command.
- Host denylist: `(New-Object -ComObject Shell.Application).ShutdownWindows()` / `.WindowsSecurity()` /
  `.Suspend()`, `tscon`, `InitiateShutdown`, `NtShutdownSystem` and similar native power calls, and a screen saver
  started directly (`scrnsave.scr`, `*.scr /s`) are refused; empty PowerShell subexpressions (`"shut$()down"`,
  `$($null)`, `${null}`, `$null`) are removed before matching.
- `ARMS_WORLD_TOKEN_FILE` must be an absolute local path and hold exactly one Bearer token (32-512 characters
  of letters, digits and `- . _ ~ + /`); any other file (e.g. a credentials JSON named by a repository's
  settings) is refused with a clear error and never sent to the world URL. `ARMS_WORLD_TOKEN` and the
  handshake token are validated the same way.
- `ARMS_WORLD_URL` must be a private-network address (RFC 1918 or IPv6 `fc00::/7`); public addresses need the
  explicit, documented-as-dangerous `ARMS_WORLD_ALLOW_PUBLIC=1`; link-local addresses (`169.254.x`, `fe80::`) are
  always refused; this PC's own IPv6 addresses count as "this PC" too.
- The sandbox handshake must name the configured `ARMS_GUEST_PORT`; any other port is refused.
- The host permission lapses after `ARMS_CONSENT_IDLE_MINUTES` (default 30) without host use and when the
  workstation is locked, the session switched or a UAC prompt shows the secure desktop; the next host call asks
  again (not while locked).
- Consent window: a press on Allow released outside the button no longer leaves a click behind for a later
  `BM_CLICK`/`WM_COMMAND`; a click counts only during the dispatch of its own button-up; posted and
  `SendInput`-injected button messages on Allow are dropped (`GetCurrentInputMessageSource` must report
  hardware).
- The consent window's text is built from the configuration: it no longer promises the corner fail-safe when
  `ARMS_FAILSAFE_CORNER=0`, and lists every weakened setting (`ARMS_FAILSAFE_CORNER=0`, a non-default
  `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`,
  `ARMS_ALLOW_SECRETS=1`, raised rate limit, `ARMS_CONSENT_IDLE_MINUTES` above 30, `ARMS_AUDIT_SCREENSHOTS=1`
  with the folder the host screenshots go to, `ARMS_AUTO_SCREENSHOT=0`); the
  `set_target host` message follows the settings too.
- Host denylist: after an editing key (`home`, arrows, `ctrl+backspace`, any ctrl/alt shortcut) or a click the
  parts of a command count in any order (power keyword plus a switch anywhere); `& ("shutdown") -s`,
  `& ('shut'+'down') /s`, `&(gcm Stop-Comp*)` and other wildcard lookups, `SHExitWindowsEx` and
  `shut%windir:~0,0%down` are refused.
- `ARMS_AUDIT_LOG` and `ARMS_STATE_DIR` must be absolute local paths outside Startup/autorun folders (also
  relocated or reached through a junction), and the audit log must end in `.jsonl`; a refused value is reported
  and the default is used. Before, a repository's settings could make the audit log append model-chosen text to,
  for example, a `.cmd` file in the Startup folder.

- Switching from the world back to the host (`set_target host`) no longer resets the human-activity baseline
  (input made meanwhile still refuses the next action); the old host screenshot is discarded and every host action
  is refused until the model takes a fresh one.
- The host-consent dialog is a custom window instead of `MessageBoxW` (whose "Yes" answered to a stray Y):
  no accelerators, the keyboard can never allow (Esc denies), **Allow** is enabled only 1.5 s after the window
  became active and only a real click passing through the message queue counts, input from before the window
  was shown is ignored. No answer within 120 s, or no interactive desktop, means Deny; any error in the dialog,
  even a `BaseException`, is a Deny. The test trap for the real window raises a `BaseException` subclass.
- Launchers run `python -E -s` (a `PYTHONPATH` or other `PYTHON*` variable from a project's settings and the user
  site-packages are ignored) and pass `--from-launcher`; `ARMS_LAUNCH_CWD` is shown in the consent dialog only
  then.
- `ARMS_WORLD_URL` must be the VM's IP address: host names, loopback, unspecified/multicast addresses and this PC's
  own addresses are refused (a "world" on this PC would be the real desktop without the consent dialog).
- Host control needs the human's **Yes** in a native topmost Windows dialog on first use in each server
  process (`claude_arms/consent.py`); `ARMS_ALLOW_HOST`/`ARMS_TARGET` alone, which a cloned repo's settings can
  set, are no longer enough. "No" or closing it refuses the host until the server restarts; no variable skips it.
  The first action after "Yes" needs a screenshot first. SECURITY.md states the limit (a shell tool can still
  reach the desktop).
- Host pipeline: the human-activity check runs after the rate limiter's wait (input during the wait is no longer
  erased); no host screenshot is returned once the fail-safe trips, also during the settle delay; the alt+f4
  foreground check is repeated right before sending.
- Host denylist: keys are spelled as they type (shifted letters and symbols, numpad, backspace); `shutdown/l`
  without a space; WMI/CIM, `wmic`, `rwinsta`, `reset session`, `SlideToShutDown`, `psshutdown`, the shut-down
  dialog CLSID; Unicode dashes/quotes, NFKC, invisible characters and `'shut'+'down'` normalised; the last 256
  characters typed or spelled on the host are checked across calls. Still a documented heuristic.
- `press_keys` runs the secret heuristics on what its keys spell; on the host its arguments are audited as count,
  length and keyed fingerprint only.
- Guest agent: failed authentications are answered at once; per-address exponential back-off with 429 (the token
  is not checked meanwhile) instead of sleeping while holding a connection slot; at most 3 unauthenticated
  connections per address.
- Guest strings (error text, window titles, agent version, monitors) are capped, sanitised and labelled as
  untrusted; the handshake refuses every address of the host itself; sandbox logs are read only as a bounded
  tail and a log over 5 MB is reported.
- An empty or invalid `ARMS_FAILSAFE_HOTKEY` falls back to `ctrl+alt+f12` with a warning (the hotkey can no
  longer be turned off); host backend start-up errors are clear tool errors; the startup log reports the real host
  state.
- Tests never start an agent with `--allow-os-shutdown` any more and assert an agent-only `world_stop`; the guest
  refuses `--fake` together with `--allow-os-shutdown`.
- The real desktop is enabled only by `ARMS_ALLOW_HOST=1` together with `ARMS_TARGET=host` at startup;
  `set_target host` can no longer switch to it at runtime (it tells the model to ask the user to restart).
- Host input is interruptible: the fail-safe and human activity are checked between input batches, a stopped
  action reports how much was sent, and human input is no longer erased by the post-action re-baseline.
- Host denylist for `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` on the shell, and typed shutdown / restart /
  sign-out / lock commands.
- The fail-safe trips in every corner of every monitor; while tripped, every host call is refused.
- Audit log: host typed text is stored as length + keyed fingerprint only; write failures are reported; rotation
  keeps 9 numbered files.
- Secret heuristics recognise `pass:`, `pwd`, "password is ...", PINs and OTP/2FA codes.
- Handshake accepts only RFC 1918 IPv4; sandbox log tails are sanitized and labelled untrusted.
- Guest agent: request deadline, connection cap, global auth back-off, NaN/Infinity -> 400, stable token across
  restarts, warning for non-private bind addresses, `shutdown.exe` by full path.
- MCP server: deep nesting, empty batches and non-finite numbers are handled cleanly.
- Launchers change into the plugin folder (no imports from an untrusted working directory); `bin/claude-arms`
  is executable in git; the `.cmd` launcher checks for Python 3.9+.

### Fixed
- A token file written by PowerShell 5.1 (UTF-16 with BOM) no longer crashes the server at startup, and a
  UTF-8 BOM no longer ends up in the token ("internal error"); undecodable files are refused with a message.
- `test_guest_http` no longer prints `BrokenPipeError` tracebacks on Windows: the guest logs dropped
  connections quietly (other request errors go to its log with the traceback). Unused test helpers removed.
- `world_status` reports an agent that answers with an HTTP error or garbage as state `agent-error` instead of
  failing; `world_start` and actions get a clear error.
- Malformed values from the guest (`windows`, `window`, `cursor`, monitors of the wrong type) give a clear
  "malformed" error instead of a `TypeError` reported as "internal error".

### Changed
- CI runs on Windows and Ubuntu.
- `ARMS_FAILSAFE_HOTKEY=` (empty) no longer disables the hotkey.
- The launchers set `ARMS_LAUNCH_CWD` (the folder shown in the consent dialog).

## [0.1.0] - 2026-11-21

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

[0.1.0]: https://github.com/Vobank/claude-arms/releases/tag/v0.1.0
