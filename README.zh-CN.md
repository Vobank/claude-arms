# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [**简体中文**](README.zh-CN.md) | [한국어](README.ko.md)

**网站:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/zh-CN/index.html) — Vobank 全部 Claude Code 插件一览

**Claude Code 在 Windows 上的双手和双眼：** 为 Claude 提供截图、鼠标、键盘和窗口控制，运行在
一次性的 Windows 桌面中，因此你可以继续使用自己的鼠标和键盘。

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## 功能

- 为 Claude Code 提供截图、鼠标、键盘和窗口控制，运行在一次性的平行世界中（Windows Sandbox 或虚拟机）。
- 你继续使用自己的鼠标和键盘：Claude 使用它自己的屏幕。
- 你的真实桌面（“主机”）默认关闭；只有在你启用并在同意窗口中点击“允许”之后，Claude 才能使用。
- 通过 Windows UI Automation 读取界面元素，而不是靠猜测像素。
- 将 Claude 的结构化操作录制为命名配方并回放。

## 系统要求

Windows Sandbox 需要 Windows 10/11 **专业版、企业版或教育版**（一次性的管理员步骤 + 重启，并在 BIOS/UEFI 中启用 CPU 虚拟化）；Windows 家庭版请使用虚拟机。
Python 3.9+，仅使用标准库，无需 pip 安装任何东西（沙盒需使用 python.org 的常规安装，而非 Microsoft Store 版本）。

## 安装

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

其他方式（共享的 Vobank 市场、克隆仓库、Claude Desktop 一键安装）：见指南中的 [Install](docs/guide.md#install) 和 [Quickstart](docs/guide.md#quickstart)（英文）。

## 工具

| 工具 | 作用 |
|---|---|
| `screenshot` | 目标屏幕的 PNG 截图 |
| `click`, `move`, `drag`, `scroll` | 鼠标控制 |
| `type_text`, `press_keys` | 键盘输入 |
| `list_windows`, `focus_window` | 窗口与焦点 |
| `list_elements`, `click_element` | 通过 Windows UI Automation 操作界面元素 |
| `world_start`, `world_stop`, `world_status` | 平行世界 |
| `doctor` | 只读健康检查，并给出确切的修复方法 |
| `record_recipe`, `run_recipe`, `list_recipes` | 命名的、可回放的配方 |

## 文档

- [指南](docs/guide.md)（英文）：安装、全部工具、配置、安全、限制、故障排查
- [SECURITY.md](SECURITY.md)：威胁模型与私下漏洞报告
- [Linux 世界](docs/linux-world.md)（实验性，英文）
- [CHANGELOG.md](CHANGELOG.md)

## Vobank 的其他项目

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) 和
[fresh-web](https://github.com/Vobank/fresh-web)。

## 许可证

[MIT](LICENSE)
