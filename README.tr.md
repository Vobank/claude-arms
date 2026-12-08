# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [**Türkçe**](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Web sitesi:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/tr/index.html) — Claude Code için tüm Vobank eklentileri tek yerde

**Windows'ta Claude Code için eller ve gözler:** Claude için ekran görüntüsü, fare, klavye ve pencere kontrolü; tek kullanımlık
bir Windows masaüstünde, böylece kendi farenizi ve klavyenizi kullanmaya devam edersiniz.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## Ne yapar

- Claude Code için ekran görüntüsü, fare, klavye ve pencere kontrolü; tek kullanımlık bir paralel dünyada (Windows Sandbox veya bir VM).
- Kendi farenizi ve klavyenizi kullanmaya devam edersiniz: Claude kendi ekranını kullanır.
- Gerçek masaüstünüz ("host") varsayılan olarak kapalıdır; Claude onu ancak siz etkinleştirip bir onay penceresinde İzin Ver'e tıkladıktan sonra kullanabilir.
- Pikselleri tahmin etmek yerine arayüz öğelerini Windows UI Automation ile okur.
- Claude'un yapısal eylemlerini adlandırılmış tarifler olarak kaydeder ve yeniden oynatır.

## Gereksinimler

Windows Sandbox için Windows 10/11 **Pro, Enterprise veya Education** (bir kerelik yönetici adımı + yeniden başlatma, BIOS/UEFI'de CPU sanallaştırması açık); Windows Home'da bir VM kullanın.
Python 3.9+, yalnızca standart kütüphane, pip ile kurulacak bir şey yok (sandbox için Microsoft Store sürümü değil, normal python.org kurulumu).

## Kurulum

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

Diğer yollar (ortak Vobank marketplace'i, bir klon, Claude Desktop tek tıkla): kılavuzdaki [Install](docs/guide.md#install) ve [Quickstart](docs/guide.md#quickstart) (İngilizce).

## Araçlar

| Araç | Ne yapar |
|---|---|
| `screenshot` | Hedef ekranın PNG görüntüsü |
| `click`, `move`, `drag`, `scroll` | Fare kontrolü |
| `type_text`, `press_keys` | Klavye girişi |
| `list_windows`, `focus_window` | Pencereler ve odak |
| `list_elements`, `click_element` | Windows UI Automation ile arayüz öğeleri |
| `world_start`, `world_stop`, `world_status` | Paralel dünya |
| `doctor` | Kesin çözümlerle salt okunur sağlık denetimi |
| `record_recipe`, `run_recipe`, `list_recipes` | Adlandırılmış, yeniden oynatılabilir tarifler |

## Belgeler

- [Kılavuz](docs/guide.md) (İngilizce): kurulum, tüm araçlar, yapılandırma, güvenlik, sınırlamalar, sorun giderme
- [SECURITY.md](SECURITY.md): tehdit modeli ve özel güvenlik açığı bildirimleri
- [Linux dünyası](docs/linux-world.md) (deneysel, İngilizce)
- [CHANGELOG.md](CHANGELOG.md)

## Vobank'tan diğerleri

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) ve
[fresh-web](https://github.com/Vobank/fresh-web).

## Lisans

[MIT](LICENSE)
