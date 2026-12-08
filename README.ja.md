# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [**日本語**](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**ウェブサイト:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ja/index.html) — Claude Code 向け Vobank プラグインをまとめて紹介

**Windows 上の Claude Code に手と目を:** Claude にスクリーンショット、マウス、キーボード、ウィンドウ操作を提供します。使い捨ての
Windows デスクトップ内で動くので、あなたは自分のマウスとキーボードをそのまま使えます。

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## 機能

- Claude Code にスクリーンショット、マウス、キーボード、ウィンドウ操作を提供します。使い捨ての並行世界（Windows Sandbox または VM）内で動作します。
- 自分のマウスとキーボードはそのまま使えます。Claude は自分専用の画面を使います。
- 実際のデスクトップ（「ホスト」）は既定でオフです。有効にして、同意ウィンドウで「許可」をクリックした後にのみ、Claude が使えます。
- ピクセルを推測するのではなく、Windows UI Automation で UI 要素を読み取ります。
- Claude の構造的な操作を名前付きレシピとして記録し、再生します。

## 要件

Windows Sandbox には Windows 10/11 **Pro、Enterprise、Education** が必要です（初回のみ管理者の手順 + 再起動、BIOS/UEFI で CPU 仮想化を有効にする）。Windows Home では VM を使います。
Python 3.9 以上、標準ライブラリのみ、pip でインストールするものはありません（Sandbox では Microsoft Store 版ではなく、python.org の通常のインストール）。

## インストール

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

その他の方法（共有の Vobank マーケットプレイス、クローン、Claude Desktop のワンクリック）: ガイドの [Install](docs/guide.md#install) と [Quickstart](docs/guide.md#quickstart)（英語）。

## ツール

| ツール | 内容 |
|---|---|
| `screenshot` | 対象画面の PNG |
| `click`, `move`, `drag`, `scroll` | マウス操作 |
| `type_text`, `press_keys` | キーボード入力 |
| `list_windows`, `focus_window` | ウィンドウとフォーカス |
| `list_elements`, `click_element` | Windows UI Automation による UI 要素 |
| `world_start`, `world_stop`, `world_status` | 並行世界 |
| `doctor` | 読み取り専用のヘルスチェック（具体的な修正方法つき） |
| `record_recipe`, `run_recipe`, `list_recipes` | 名前付きで再生できるレシピ |

## ドキュメント

- [ガイド](docs/guide.md)（英語）: インストール、全ツール、設定、安全性、制限事項、トラブルシューティング
- [SECURITY.md](SECURITY.md): 脅威モデルと脆弱性の非公開報告
- [Linux ワールド](docs/linux-world.md)（実験的、英語）
- [CHANGELOG.md](CHANGELOG.md)

## Vobank のその他のプロジェクト

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) と
[fresh-web](https://github.com/Vobank/fresh-web)。

## ライセンス

[MIT](LICENSE)
