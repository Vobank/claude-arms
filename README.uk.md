# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [**Українська**](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Сайт:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/uk/index.html) — усі плагіни Vobank для Claude Code в одному місці

**Руки й очі для Claude Code у Windows:** знімки екрана, миша, клавіатура та керування вікнами для Claude — в
одноразовому робочому столі Windows, тож ви й далі користуєтеся своєю мишею та клавіатурою.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Що вміє

- Знімки екрана, миша, клавіатура та керування вікнами для Claude Code в одноразовому паралельному світі (Windows Sandbox або ВМ).
- Ви зберігаєте власну мишу та клавіатуру: Claude користується своїм екраном.
- Ваш справжній робочий стіл («хост») типово вимкнено; Claude може його використовувати лише після того, як ви його ввімкнете й натиснете «Дозволити» у вікні згоди.
- Читає елементи інтерфейсу через Windows UI Automation, а не вгадує пікселі.
- Записує структурні дії Claude як іменовані рецепти й відтворює їх.

## Вимоги

Windows 10/11 **Pro, Enterprise або Education** для Windows Sandbox (одноразовий крок адміністратора + перезавантаження, віртуалізація ЦП увімкнена в BIOS/UEFI); у Windows Home використовуйте ВМ.
Python 3.9+, лише стандартна бібліотека, нічого встановлювати через pip (для sandbox — звичайне встановлення з python.org, а не з Microsoft Store).

## Встановлення

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Інші способи (спільний маркетплейс Vobank, клон, Claude Desktop одним кліком): [Install](docs/guide.md#install) і [Quickstart](docs/guide.md#quickstart) у посібнику (англійською).

## Інструменти

| Інструмент | Що робить |
|---|---|
| `screenshot` | PNG цільового екрана |
| `click`, `move`, `drag`, `scroll` | Керування мишею |
| `type_text`, `press_keys` | Введення з клавіатури |
| `list_windows`, `focus_window` | Вікна та фокус |
| `list_elements`, `click_element` | Елементи інтерфейсу через Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Паралельний світ |
| `doctor` | Перевірка стану лише для читання з точними виправленнями |
| `record_recipe`, `run_recipe`, `list_recipes` | Іменовані рецепти, які можна відтворювати |

## Документація

- [Посібник](docs/guide.md) (англійською): встановлення, усі інструменти, конфігурація, безпека, обмеження, усунення несправностей
- [SECURITY.md](SECURITY.md): модель загроз і приватні повідомлення про вразливості
- [Світ Linux](docs/linux-world.md) (експериментальний, англійською)
- [CHANGELOG.md](CHANGELOG.md)

## Також від Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) та
[fresh-web](https://github.com/Vobank/fresh-web).

## Ліцензія

[MIT](LICENSE)
