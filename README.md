# claude-arms

[**English**](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/en/index.html) — all Vobank plugins for Claude Code in one place

**Hands and eyes for Claude Code on Windows:** screenshots, mouse, keyboard and window control for Claude, in a
disposable Windows desktop, so you keep using your own mouse and keyboard.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## What it does

- Screenshots, mouse, keyboard and window control for Claude Code, in a disposable parallel world (Windows Sandbox or a VM).
- You keep your own mouse and keyboard: Claude uses its own screen.
- Your real desktop ("host") is off by default; Claude can use it only after you enable it and click Allow in a consent window.
- Reads UI elements through Windows UI Automation instead of guessing pixels.
- Records Claude's structural actions as named recipes and replays them.

## Requirements

Windows 10/11 **Pro, Enterprise or Education** for Windows Sandbox (one-time admin step + reboot, CPU virtualization enabled in BIOS/UEFI); on Windows Home use a VM.
Python 3.9+, standard library only, nothing to pip-install (for the sandbox a regular python.org install, not the Microsoft Store one).

## Install

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Other ways (the shared Vobank marketplace, a clone, Claude Desktop one-click): [Install](docs/guide.md#install) and [Quickstart](docs/guide.md#quickstart) in the guide.

## Tools

| Tool | What it does |
|---|---|
| `screenshot` | PNG of the target screen |
| `click`, `move`, `drag`, `scroll` | Mouse control |
| `type_text`, `press_keys` | Keyboard input |
| `list_windows`, `focus_window` | Windows and focus |
| `list_elements`, `click_element` | UI elements via Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | The parallel world |
| `doctor` | Read-only health check with exact fixes |
| `record_recipe`, `run_recipe`, `list_recipes` | Named, replayable recipes |

## Documentation

- [The guide](docs/guide.md): setup, all tools, configuration, safety, limitations, troubleshooting
- [SECURITY.md](SECURITY.md): threat model and private vulnerability reports
- [The Linux world](docs/linux-world.md) (experimental)
- [CHANGELOG.md](CHANGELOG.md)

## Also by Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) and
[fresh-web](https://github.com/Vobank/fresh-web).

## License

[MIT](LICENSE)
