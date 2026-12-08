# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [**Italiano**](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sito web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/it/index.html) — tutti i plugin Vobank per Claude Code in un unico posto

**Mani e occhi per Claude Code su Windows:** screenshot, mouse, tastiera e controllo delle finestre per Claude, in un
desktop Windows usa e getta, così continui a usare il tuo mouse e la tua tastiera.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Cosa fa

- Screenshot, mouse, tastiera e controllo delle finestre per Claude Code, in un mondo parallelo usa e getta (Windows Sandbox o una VM).
- Mantieni il tuo mouse e la tua tastiera: Claude usa il suo schermo.
- Il tuo vero desktop (l'«host») è disattivato per impostazione predefinita; Claude può usarlo solo dopo che lo abiliti e fai clic su Consenti in una finestra di consenso.
- Legge gli elementi dell'interfaccia tramite Windows UI Automation invece di indovinare i pixel.
- Registra le azioni strutturali di Claude come ricette con nome e le riesegue.

## Requisiti

Windows 10/11 **Pro, Enterprise o Education** per Windows Sandbox (un passaggio da amministratore una tantum + riavvio, virtualizzazione della CPU attivata nel BIOS/UEFI); su Windows Home usa una VM.
Python 3.9+, solo libreria standard, nulla da installare con pip (per la sandbox un'installazione normale da python.org, non quella del Microsoft Store).

## Installazione

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Altri modi (il marketplace Vobank condiviso, un clone, Claude Desktop con un clic): [Install](docs/guide.md#install) e [Quickstart](docs/guide.md#quickstart) nella guida (in inglese).

## Strumenti

| Strumento | Cosa fa |
|---|---|
| `screenshot` | PNG dello schermo di destinazione |
| `click`, `move`, `drag`, `scroll` | Controllo del mouse |
| `type_text`, `press_keys` | Input da tastiera |
| `list_windows`, `focus_window` | Finestre e focus |
| `list_elements`, `click_element` | Elementi dell'interfaccia tramite Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Il mondo parallelo |
| `doctor` | Controllo di integrità in sola lettura con le correzioni esatte |
| `record_recipe`, `run_recipe`, `list_recipes` | Ricette con nome, riproducibili |

## Documentazione

- [La guida](docs/guide.md) (in inglese): installazione, tutti gli strumenti, configurazione, sicurezza, limiti, risoluzione dei problemi
- [SECURITY.md](SECURITY.md): modello di minaccia e segnalazioni private di vulnerabilità
- [Il mondo Linux](docs/linux-world.md) (sperimentale, in inglese)
- [CHANGELOG.md](CHANGELOG.md)

## Anche di Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) e
[fresh-web](https://github.com/Vobank/fresh-web).

## Licenza

[MIT](LICENSE)
