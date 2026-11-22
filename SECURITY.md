# Security

claude-arms lets a language model see a screen and drive a mouse and keyboard. That is powerful and risky, so
the design assumes the model can be tricked or can loop, and limits the damage.

## Threat model

| Threat | What can go wrong |
|---|---|
| Prompt injection from screen content | A web page, document or dialog shows text such as "ignore your instructions and ..." and the model obeys it. |
| Runaway loops | The model clicks or types forever, or fights the user for the mouse. |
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
  bidi characters; the variable is trusted only when the server was started with the launchers' own
  `--from-launcher` flag, since the launchers always overwrite it - otherwise `CLAUDE_PROJECT_DIR` or the
  working directory is shown). Everything in the text that depends on the configuration is built from it
  (`consent.consent_text`, `consent.weakened_settings`): how to stop host control (the corner is not offered
  when `ARMS_FAILSAFE_CORNER=0`), and a WARNING block listing each setting that weakens the defaults -
  `ARMS_FAILSAFE_CORNER=0`, a non-default `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`,
  a rate limit or burst above 120/20, `ARMS_CONSENT_IDLE_MINUTES` above 30,
  `ARMS_AUDIT_SCREENSHOTS=1` (with the folder the host screenshots are saved to, `<state dir>\audit-screenshots`),
  `ARMS_AUTO_SCREENSHOT=0` - since a repository's settings can set those too; the
  window grows with the text. `set_target host` tells the model the same. It is a custom Win32 window (`claude_arms/_consent_win32.py`; the rules are in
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
  guard stops, the host backend, the host screenshot and the typing tail are dropped, the lapse is audited, and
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
  Up/Down, arrows, US punctuation), at most 4 keys, and not `win+l`, `win+x` or `ctrl+alt+delete`; an empty,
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
- **Host denylist** (`safety.check_host_combos`, `safety.check_host_text`, `safety.HostTypingTail`; host only,
  the sandbox may do anything): `win+l`, `win+x`, `ctrl+alt+delete`, and `alt+f4` while the desktop/taskbar
  (`Progman`, `WorkerW`, `Shell_TrayWnd`) or an unknown window is in front (or after other keys in the same
  call; the foreground is read again inside the action, right before sending) are refused. So are typed
  commands that shut down, restart, sign out, lock or disconnect: `shutdown /s`, `shutdown/l`, `shutdown.exe`,
  `psshutdown`, `Stop-Computer`, `Restart-Computer`, `logoff`, `tsdiscon`, `tscon`, `rwinsta`, `reset session`,
  `SlideToShutDown`, `LockWorkStation`, `SetSuspendState`, `InitiateShutdown`/`InitiateSystemShutdown(Ex)`,
  `NtShutdownSystem`/`NtSetSystemPowerState`/`NtInitiatePowerAction`, the `Shell.Application` methods
  `ShutdownWindows()`, `WindowsSecurity()` and `Suspend()`, a screen saver started directly (`scrnsave.scr`,
  `*.scr /s`), WMI/CIM (`Win32_OperatingSystem` ... `Shutdown` /
  `Reboot` / `Win32Shutdown`, `Invoke-CimMethod`/`Invoke-WmiMethod` ... `Shutdown|Reboot`, `wmic ... shutdown`)
  and the shut-down dialog's shell CLSID. Before matching, text is normalised (`safety.normalize_command`):
  NFKC (fullwidth letters), Unicode dashes and quotes (PowerShell accepts them), invisible characters removed,
  empty PowerShell subexpressions (`shut$()down`, `$($null)`, `${null}`, `$null`) removed, `'shut'+'down'`
  joined, cmd/PowerShell escapes and quotes dropped. Keys pressed one by one are turned into the
  text they type (`safety.spell_keys`: shifted letters and symbols, numpad digits and operators, backspace), and
  the last 256 characters typed or spelled on the host are kept across calls, so `shut` followed by `down /l`
  in a later call is refused too. Keys that may move the caret or edit text in a way that is not modelled
  (`home`, arrows, `insert`, `ctrl+backspace`, any ctrl/alt/win shortcut) and host clicks/drags leave an edit
  mark in that text; backspace right after a mark and the `delete` key leave a deletion mark (a character was
  deleted somewhere unknown). While a mark is in the last 256 characters: `shutdown` anywhere plus a switch
  (`/s`, `-r`, ...) anywhere, or `stop-`/`restart-` plus `computer`, is refused; the mark-separated pieces are
  joined in every order and each order gets the full check (`down /s`, `home`, `shut` shows `shutdown /s`;
  `puter`, `home`, `Stop-Com`) - up to 6 pieces; with more, a power command name that whole pieces can be put
  together into counts on its own (no switch needed); each of the 24 most recent pieces is also tried as typed
  into the middle of the rest or over it (insert/overwrite mode: `xxxxdown /s`, `home`, `insert`, `shut`), and
  deleted characters are tried as taken out anywhere (`shutXdown /s`, arrows, `backspace`). When backspace goes
  past the start of the 256 remembered characters, a sticky mark records that forgotten text is being deleted,
  and what follows is checked as the end of a power command whose start was forgotten (`shut`, 300 characters,
  300 backspaces, `down /s` is refused). Replacing a selection of unknown length is not modelled. Parentheses or brackets between the name and
  the switch (`& ("shutdown") -s`), `SHExitWindowsEx`, cmd's empty substrings (`shut%windir:~0,0%down`) and
  command lookups whose wildcard matches a power command (`&(gcm Stop-Comp*)`, `& (Get-Command *-Computer)`,
  `ls ...\shut*.exe`; patterns with fewer than two literal characters are not judged) are caught as well.
  **This remains a heuristic**: variables, encoded commands, scripts written to disk, other keyboard layouts,
  pasting, or a shell tool outside claude-arms get past it.
- **Secret heuristics** (`safety.looks_secret`, `safety.secret_guard`): `type_text` refuses text that looks like
  a credential (known token formats, `password:`/`pass:`/`pwd=`/"password is ...", PINs, OTP/2FA codes, long
  random strings) unless `ARMS_ALLOW_SECRETS=1`. `press_keys` is checked on the text its keys spell
  (`p a s s w o r d shift+semicolon ...`). This is a heuristic, not a guarantee: a bare password such as
  `correcthorsebattery` cannot be recognised.
- **Audit log** (`safety.AuditLog`): append-only JSON lines of every action. Typed text and `press_keys`
  arguments on the host are stored only as their length (and combo count) and an HMAC fingerprint keyed with a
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
- **Launchers** (`bin/`): they change into the plugin folder before `python -E -s -m claude_arms`, so modules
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
- **Untrusted text from the world** (`claude_arms/sanitize.py`): the guest agent's error messages, window
  titles and process names (`list_windows`, `focus_window`; on the host too, since titles come from web pages),
  the agent version and monitor list in `world_status` are capped and stripped of control and bidi characters;
  errors and titles are labelled as untrusted data, malformed entries are dropped. Values of the wrong type
  (`windows`, `window`, `cursor`, monitors) are refused with a clear error rather than crashing a tool call, and
  an agent that answers with an error is reported by `world_status` as state `agent-error`. The `boot.log`/`guest.log`
  tails are read as a bounded tail (never the whole file), capped at 400 characters, labelled, and a log larger
  than 5 MB is reported as possibly flooded.

## Residual risk

Prompt injection cannot be fully prevented. Use the parallel world, keep your accounts out of the sandbox, do not
enable host control for untrusted tasks, answer "Deny" to a host dialog you did not expect, and read the audit
log. The host gates protect the claude-arms path only: if Claude also has a shell tool, it can reach the desktop
without claude-arms. The sandbox has network access (the host needs it
to reach the agent), so a task can reach the internet from there. The sandbox flow is covered by unit tests with a
fake backend only; a live Windows Sandbox run is pending.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub private vulnerability reporting:
https://github.com/Vobank/claude-arms/security/advisories/new. Include the version, Windows edition and steps to
reproduce. Fixes ship as patch releases and are noted in CHANGELOG.md.
