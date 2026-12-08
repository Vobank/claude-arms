# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [**Русский**](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Сайт:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ru/index.html) — все плагины Vobank для Claude Code в одном месте

**Руки и глаза для Claude Code на Windows:** скриншоты, управление мышью, клавиатурой и окнами для Claude — в
одноразовом рабочем столе Windows, так что вы продолжаете пользоваться своей мышью и клавиатурой.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Что умеет

- Скриншоты, управление мышью, клавиатурой и окнами для Claude Code — в одноразовом параллельном мире (Windows Sandbox или виртуальная машина).
- Вы пользуетесь своими мышью и клавиатурой: у Claude свой экран.
- Настоящий рабочий стол («host») по умолчанию выключен; Claude может им пользоваться только после того, как вы его включили и нажали Allow в окне подтверждения.
- Читает элементы интерфейса через Windows UI Automation, а не угадывает пиксели.
- Записывает структурные действия Claude как именованные рецепты и воспроизводит их.

## Требования

Windows 10/11 **Pro, Enterprise или Education** для Windows Sandbox (разовый шаг от администратора + перезагрузка, виртуализация CPU включена в BIOS/UEFI); на Windows Home используйте виртуальную машину.
Python 3.9+, только стандартная библиотека, ничего ставить через pip не нужно (для песочницы — обычная установка с python.org, а не версия из Microsoft Store).

## Установка

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Другие способы (общий маркетплейс Vobank, клон, установка в один клик для Claude Desktop): [Установка](docs/guide.ru.md#установка) и [быстрый старт](docs/guide.ru.md#быстрый-старт) в руководстве.

## Инструменты

| Инструмент | Что делает |
|---|---|
| `screenshot` | PNG целевого экрана |
| `click`, `move`, `drag`, `scroll` | Управление мышью |
| `type_text`, `press_keys` | Ввод с клавиатуры |
| `list_windows`, `focus_window` | Окна и фокус |
| `list_elements`, `click_element` | Элементы интерфейса через Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | Параллельный мир |
| `doctor` | Проверка состояния только для чтения, с точными исправлениями |
| `record_recipe`, `run_recipe`, `list_recipes` | Именованные воспроизводимые рецепты |

## Документация

- [Руководство](docs/guide.ru.md): настройка, все инструменты, конфигурация, безопасность, ограничения, решение проблем
- [SECURITY.md](SECURITY.md): модель угроз и приватные сообщения об уязвимостях
- [Linux-мир](docs/linux-world.md) (экспериментально)
- [CHANGELOG.md](CHANGELOG.md)

## Ещё от Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) и
[fresh-web](https://github.com/Vobank/fresh-web).

## Лицензия

[MIT](LICENSE)
