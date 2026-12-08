# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [**Français**](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site web :** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/fr/index.html) — tous les plugins Vobank pour Claude Code au même endroit

**Des mains et des yeux pour Claude Code sous Windows :** captures d'écran, souris, clavier et contrôle des fenêtres pour Claude, dans un
bureau Windows jetable, pour que vous gardiez votre propre souris et votre propre clavier.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Ce que ça fait

- Captures d'écran, souris, clavier et contrôle des fenêtres pour Claude Code, dans un monde parallèle jetable (Windows Sandbox ou une VM).
- Vous gardez votre propre souris et votre propre clavier : Claude utilise son propre écran.
- Votre vrai bureau (l'« hôte ») est désactivé par défaut ; Claude ne peut l'utiliser qu'après que vous l'avez activé et cliqué sur Autoriser dans une fenêtre de consentement.
- Lit les éléments d'interface via Windows UI Automation au lieu de deviner des pixels.
- Enregistre les actions structurelles de Claude sous forme de recettes nommées et les rejoue.

## Prérequis

Windows 10/11 **Pro, Entreprise ou Éducation** pour Windows Sandbox (une étape administrateur unique + redémarrage, virtualisation du processeur activée dans le BIOS/UEFI) ; sous Windows Famille, utilisez une VM.
Python 3.9+, bibliothèque standard uniquement, rien à installer avec pip (pour la sandbox, une installation ordinaire depuis python.org, pas celle du Microsoft Store).

## Installation

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Autres méthodes (le marketplace Vobank commun, un clone, Claude Desktop en un clic) : [Install](docs/guide.md#install) et [Quickstart](docs/guide.md#quickstart) dans le guide (en anglais).

## Outils

| Outil | Ce qu'il fait |
|---|---|
| `screenshot` | PNG de l'écran cible |
| `click`, `move`, `drag`, `scroll` | Contrôle de la souris |
| `type_text`, `press_keys` | Saisie au clavier |
| `list_windows`, `focus_window` | Fenêtres et focus |
| `list_elements`, `click_element` | Éléments d'interface via Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Le monde parallèle |
| `doctor` | Contrôle d'état en lecture seule avec les corrections exactes |
| `record_recipe`, `run_recipe`, `list_recipes` | Recettes nommées et rejouables |

## Documentation

- [Le guide](docs/guide.md) (en anglais) : installation, tous les outils, configuration, sécurité, limites, dépannage
- [SECURITY.md](SECURITY.md) : modèle de menaces et signalements privés de vulnérabilités
- [Le monde Linux](docs/linux-world.md) (expérimental, en anglais)
- [CHANGELOG.md](CHANGELOG.md)

## Du même auteur, Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) et
[fresh-web](https://github.com/Vobank/fresh-web).

## Licence

[MIT](LICENSE)
