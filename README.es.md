# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [**Español**](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sitio web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/es/index.html) — todos los plugins de Vobank para Claude Code en un solo lugar

**Manos y ojos para Claude Code en Windows:** capturas de pantalla, ratón, teclado y control de ventanas para Claude, en un
escritorio de Windows desechable, para que sigas usando tu propio ratón y teclado.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Qué hace

- Capturas de pantalla, ratón, teclado y control de ventanas para Claude Code, en un mundo paralelo desechable (Windows Sandbox o una VM).
- Conservas tu propio ratón y teclado: Claude usa su propia pantalla.
- Tu escritorio real (el «host») está desactivado por defecto; Claude solo puede usarlo después de que lo actives y hagas clic en Permitir en una ventana de consentimiento.
- Lee los elementos de la interfaz mediante Windows UI Automation en lugar de adivinar píxeles.
- Graba las acciones estructurales de Claude como recetas con nombre y las reproduce.

## Requisitos

Windows 10/11 **Pro, Enterprise o Education** para Windows Sandbox (un paso de administrador una sola vez + reinicio, virtualización de la CPU activada en la BIOS/UEFI); en Windows Home usa una VM.
Python 3.9+, solo biblioteca estándar, nada que instalar con pip (para la sandbox, una instalación normal de python.org, no la de Microsoft Store).

## Instalación

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Otras formas (el marketplace compartido de Vobank, un clon, Claude Desktop con un clic): [Install](docs/guide.md#install) y [Quickstart](docs/guide.md#quickstart) en la guía (en inglés).

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `screenshot` | PNG de la pantalla de destino |
| `click`, `move`, `drag`, `scroll` | Control del ratón |
| `type_text`, `press_keys` | Entrada de teclado |
| `list_windows`, `focus_window` | Ventanas y foco |
| `list_elements`, `click_element` | Elementos de la interfaz mediante Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | El mundo paralelo |
| `doctor` | Comprobación de estado de solo lectura con las correcciones exactas |
| `record_recipe`, `run_recipe`, `list_recipes` | Recetas con nombre, reproducibles |

## Documentación

- [La guía](docs/guide.md) (en inglés): instalación, todas las herramientas, configuración, seguridad, limitaciones, solución de problemas
- [SECURITY.md](SECURITY.md): modelo de amenazas e informes privados de vulnerabilidades
- [El mundo Linux](docs/linux-world.md) (experimental, en inglés)
- [CHANGELOG.md](CHANGELOG.md)

## También de Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) y
[fresh-web](https://github.com/Vobank/fresh-web).

## Licencia

[MIT](LICENSE)
