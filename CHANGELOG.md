# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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
