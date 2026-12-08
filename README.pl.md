# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [**Polski**](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Strona:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pl/index.html) — wszystkie wtyczki Vobank dla Claude Code w jednym miejscu

**Ręce i oczy dla Claude Code w Windows:** zrzuty ekranu, mysz, klawiatura i sterowanie oknami dla Claude, w
jednorazowym pulpicie Windows, dzięki czemu nadal używasz własnej myszy i klawiatury.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Co robi

- Zrzuty ekranu, mysz, klawiatura i sterowanie oknami dla Claude Code, w jednorazowym równoległym świecie (Windows Sandbox lub maszyna wirtualna).
- Zachowujesz własną mysz i klawiaturę: Claude używa własnego ekranu.
- Twój prawdziwy pulpit („host”) jest domyślnie wyłączony; Claude może go użyć dopiero po jego włączeniu i kliknięciu Zezwól w oknie zgody.
- Odczytuje elementy interfejsu przez Windows UI Automation zamiast zgadywać piksele.
- Nagrywa strukturalne działania Claude jako nazwane przepisy i odtwarza je.

## Wymagania

Windows 10/11 **Pro, Enterprise lub Education** dla Windows Sandbox (jednorazowy krok administratora + restart, wirtualizacja procesora włączona w BIOS/UEFI); w Windows Home użyj maszyny wirtualnej.
Python 3.9+, tylko biblioteka standardowa, nic do zainstalowania przez pip (dla sandboxa zwykła instalacja z python.org, nie ze Sklepu Microsoft).

## Instalacja

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Inne sposoby (wspólny marketplace Vobank, klon repozytorium, Claude Desktop jednym kliknięciem): [Install](docs/guide.md#install) i [Quickstart](docs/guide.md#quickstart) w przewodniku (po angielsku).

## Narzędzia

| Narzędzie | Co robi |
|---|---|
| `screenshot` | PNG docelowego ekranu |
| `click`, `move`, `drag`, `scroll` | Sterowanie myszą |
| `type_text`, `press_keys` | Wprowadzanie z klawiatury |
| `list_windows`, `focus_window` | Okna i fokus |
| `list_elements`, `click_element` | Elementy interfejsu przez Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Równoległy świat |
| `doctor` | Sprawdzenie stanu tylko do odczytu z dokładnymi poprawkami |
| `record_recipe`, `run_recipe`, `list_recipes` | Nazwane, odtwarzalne przepisy |

## Dokumentacja

- [Przewodnik](docs/guide.md) (po angielsku): instalacja, wszystkie narzędzia, konfiguracja, bezpieczeństwo, ograniczenia, rozwiązywanie problemów
- [SECURITY.md](SECURITY.md): model zagrożeń i prywatne zgłoszenia podatności
- [Świat Linux](docs/linux-world.md) (eksperymentalny, po angielsku)
- [CHANGELOG.md](CHANGELOG.md)

## Także od Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) i
[fresh-web](https://github.com/Vobank/fresh-web).

## Licencja

[MIT](LICENSE)
