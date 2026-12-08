# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [**한국어**](README.ko.md)

**웹사이트:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ko/index.html) — Claude Code용 Vobank 플러그인을 한곳에서

**Windows의 Claude Code를 위한 손과 눈:** Claude를 위한 스크린샷, 마우스, 키보드, 창 제어를 일회용
Windows 데스크톱에서 제공하므로 여러분은 자신의 마우스와 키보드를 계속 사용합니다.

<p align="center"><img src="docs/screenshots/sandbox-world.jpg" alt="claude-arms driving a disposable Windows Sandbox desktop: it opened cmd and ran a command there, not on the real desktop" width="720"></p>

## 기능

- Claude Code를 위한 스크린샷, 마우스, 키보드, 창 제어를 일회용 병렬 세계(Windows Sandbox 또는 VM)에서 제공합니다.
- 내 마우스와 키보드는 그대로 사용합니다. Claude는 자신의 화면을 사용합니다.
- 실제 데스크톱("호스트")은 기본적으로 꺼져 있으며, 사용자가 활성화하고 동의 창에서 허용을 클릭한 뒤에만 Claude가 사용할 수 있습니다.
- 픽셀을 추측하는 대신 Windows UI Automation으로 UI 요소를 읽습니다.
- Claude의 구조적 동작을 이름 있는 레시피로 기록하고 다시 재생합니다.

## 요구 사항

Windows Sandbox에는 Windows 10/11 **Pro, Enterprise 또는 Education**이 필요합니다(최초 1회 관리자 작업 + 재부팅, BIOS/UEFI에서 CPU 가상화 사용). Windows Home에서는 VM을 사용하세요.
Python 3.9+, 표준 라이브러리만 사용하며 pip로 설치할 것은 없습니다(샌드박스에는 Microsoft Store 버전이 아닌 python.org의 일반 설치 사용).

## 설치

```
/plugin marketplace add Vobank/claude-arms
/plugin install arms@vobank-arms
```

다른 방법(공용 Vobank 마켓플레이스, 클론, Claude Desktop 원클릭): 가이드의 [Install](docs/guide.md#install)과 [Quickstart](docs/guide.md#quickstart)(영어).

## 도구

| 도구 | 기능 |
|---|---|
| `screenshot` | 대상 화면의 PNG |
| `click`, `move`, `drag`, `scroll` | 마우스 제어 |
| `type_text`, `press_keys` | 키보드 입력 |
| `list_windows`, `focus_window` | 창과 포커스 |
| `list_elements`, `click_element` | Windows UI Automation을 통한 UI 요소 |
| `world_start`, `world_stop`, `world_status` | 병렬 세계 |
| `doctor` | 정확한 해결 방법을 알려 주는 읽기 전용 상태 점검 |
| `record_recipe`, `run_recipe`, `list_recipes` | 이름 있는, 재생 가능한 레시피 |

## 문서

- [가이드](docs/guide.md)(영어): 설치, 모든 도구, 구성, 안전, 제한 사항, 문제 해결
- [SECURITY.md](SECURITY.md): 위협 모델과 비공개 취약점 신고
- [Linux 월드](docs/linux-world.md)(실험적, 영어)
- [CHANGELOG.md](CHANGELOG.md)

## Vobank의 다른 프로젝트

[claude-code-autopilot](https://github.com/Vobank/claude-code-autopilot) 및
[fresh-web](https://github.com/Vobank/fresh-web).

## 라이선스

[MIT](LICENSE)
