# claude-arms

[English](README.md) | [**Deutsch**](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/de/index.html) — alle Vobank-Plugins für Claude Code an einem Ort

**Hände und Augen für Claude Code unter Windows:** Screenshots, Maus-, Tastatur- und Fenstersteuerung für Claude, in einem
Einweg-Windows-Desktop, sodass Sie weiter Ihre eigene Maus und Tastatur benutzen.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Was es kann

- Screenshots, Maus-, Tastatur- und Fenstersteuerung für Claude Code, in einer Einweg-Parallelwelt (Windows Sandbox oder VM).
- Sie behalten Ihre eigene Maus und Tastatur: Claude nutzt seinen eigenen Bildschirm.
- Ihr echter Desktop („Host“) ist standardmäßig aus; Claude darf ihn erst nutzen, nachdem Sie ihn aktiviert und in einem Zustimmungsfenster auf „Zulassen“ geklickt haben.
- Liest UI-Elemente über Windows UI Automation, statt Pixel zu erraten.
- Zeichnet strukturelle Aktionen von Claude als benannte Rezepte auf und spielt sie wieder ab.

## Voraussetzungen

Windows 10/11 **Pro, Enterprise oder Education** für Windows Sandbox (einmaliger Admin-Schritt + Neustart, CPU-Virtualisierung im BIOS/UEFI aktiviert); unter Windows Home eine VM verwenden.
Python 3.9+, nur Standardbibliothek, nichts per pip zu installieren (für die Sandbox eine reguläre python.org-Installation, nicht die aus dem Microsoft Store).

## Installation

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Weitere Wege (der gemeinsame Vobank-Marketplace, ein Klon, Claude Desktop per Klick): [Install](docs/guide.md#install) und [Quickstart](docs/guide.md#quickstart) in der Anleitung (Englisch).

## Tools

| Tool | Was es tut |
|---|---|
| `screenshot` | PNG des Zielbildschirms |
| `click`, `move`, `drag`, `scroll` | Maussteuerung |
| `type_text`, `press_keys` | Tastatureingabe |
| `list_windows`, `focus_window` | Fenster und Fokus |
| `list_elements`, `click_element` | UI-Elemente über Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Die Parallelwelt |
| `doctor` | Schreibgeschützte Integritätsprüfung mit exakten Lösungen |
| `record_recipe`, `run_recipe`, `list_recipes` | Benannte, wiedergabefähige Rezepte |

## Dokumentation

- [Die Anleitung](docs/guide.md) (Englisch): Installation, alle Tools, Konfiguration, Sicherheit, Einschränkungen, Fehlerbehebung
- [SECURITY.md](SECURITY.md): Bedrohungsmodell und vertrauliche Schwachstellenmeldungen
- [Die Linux-Welt](docs/linux-world.md) (experimentell, Englisch)
- [CHANGELOG.md](CHANGELOG.md)

## Auch von Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) und
[fresh-web](https://github.com/Vobank/fresh-web).

## Lizenz

[MIT](LICENSE)
