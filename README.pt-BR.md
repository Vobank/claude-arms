# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [**Português (Brasil)**](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pt-BR/index.html) — todos os plugins Vobank para Claude Code em um só lugar

**Mãos e olhos para o Claude Code no Windows:** capturas de tela, mouse, teclado e controle de janelas para o Claude, em uma
área de trabalho Windows descartável, para você continuar usando seu próprio mouse e teclado.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## O que faz

- Capturas de tela, mouse, teclado e controle de janelas para o Claude Code, em um mundo paralelo descartável (Windows Sandbox ou uma VM).
- Você continua com seu próprio mouse e teclado: o Claude usa a própria tela.
- Sua área de trabalho real (o "host") fica desativada por padrão; o Claude só pode usá-la depois que você a ativar e clicar em Permitir em uma janela de consentimento.
- Lê os elementos da interface pelo Windows UI Automation em vez de adivinhar pixels.
- Grava as ações estruturais do Claude como receitas nomeadas e as reproduz.

## Requisitos

Windows 10/11 **Pro, Enterprise ou Education** para o Windows Sandbox (uma etapa de administrador única + reinicialização, virtualização da CPU ativada na BIOS/UEFI); no Windows Home use uma VM.
Python 3.9+, somente a biblioteca padrão, nada para instalar com pip (para o sandbox, uma instalação normal do python.org, não a da Microsoft Store).

## Instalação

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Outras formas (o marketplace compartilhado da Vobank, um clone, Claude Desktop com um clique): [Install](docs/guide.md#install) e [Quickstart](docs/guide.md#quickstart) no guia (em inglês).

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `screenshot` | PNG da tela de destino |
| `click`, `move`, `drag`, `scroll` | Controle do mouse |
| `type_text`, `press_keys` | Entrada de teclado |
| `list_windows`, `focus_window` | Janelas e foco |
| `list_elements`, `click_element` | Elementos da interface via Windows UI Automation |
| `world_start`, `world_stop`, `world_status` | O mundo paralelo |
| `doctor` | Verificação de integridade somente leitura com as correções exatas |
| `record_recipe`, `run_recipe`, `list_recipes` | Receitas nomeadas e reproduzíveis |

## Documentação

- [O guia](docs/guide.md) (em inglês): instalação, todas as ferramentas, configuração, segurança, limitações, solução de problemas
- [SECURITY.md](SECURITY.md): modelo de ameaças e relatos privados de vulnerabilidades
- [O mundo Linux](docs/linux-world.md) (experimental, em inglês)
- [CHANGELOG.md](CHANGELOG.md)

## Também da Vobank

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) e
[fresh-web](https://github.com/Vobank/fresh-web).

## Licença

[MIT](LICENSE)
