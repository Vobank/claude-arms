# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [**한국어**](README.ko.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Українська](README.uk.md)

**웹사이트:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ko/index.html) — Claude Code용 Vobank 플러그인을 한곳에서

**Windows의 Claude Code를 위한 손과 눈.** Claude에게 스크린샷, 마우스, 키보드, 창 제어를 제공하는 MCP 서버(Claude Code 플러그인 `arms`)입니다. 기본적으로 Claude는 **병렬 세계**, 즉 별도의 일회용 Windows 데스크톱에서 작업하므로 사용자는 자신의 마우스와 키보드를 계속 쓸 수 있습니다. 순수 Python 3.9+ 표준 라이브러리만 사용하며 의존성이 없습니다.

> **위협 모델 요약.** 호스트 제어 - Claude가 실제 데스크톱에서 작동하는 것 - 는 기본적으로 꺼져 있습니다. 허용하면 Claude는 그곳에서 마우스와 키보드로 할 수 있는 일을 할 수 있습니다. 호스트 보호 장치(셸 사용 금지, 스크립트 파일 이름 금지, 런처 / 작업 표시줄 규칙, 종료 거부 목록, 페일세이프)는 **우발적 피해와 모델의 명백한 실수** - 셸에 입력하기, 스크립트를 저장하고 실행하기, 전원 키와 입력된 전원 명령 - 를 막을 뿐, 수많은 평범한 UI 단계를 거쳐 모델을 조종하는 결심한 공격자를 막지는 않습니다. 신뢰할 수 없는 작업이나 콘텐츠에는 병렬 세계(Windows Sandbox / VM)를 사용하세요. 그것이 진짜 격리 경계입니다. 세부 내용과 보호 장치가 보지 못하는 것의 정직한 목록: [SECURITY.md](SECURITY.md).

## 왜 병렬 세계인가

대부분의 데스크톱 제어 도구는 실제 데스크톱을 조작합니다. 모델이 클릭하는 동안 마우스를 만질 수 없고, 잘못된 클릭은 실제 파일과 계정에 가해집니다. claude-arms는 동작을 Windows Sandbox(닫으면 폐기되는 새 데스크톱) 또는 VM으로 보냅니다. 사용자는 계속 작업하고, Claude는 자신의 화면을 사용합니다. 실제 데스크톱(“host”)은 사용자가 직접 옵트인한 경우에만 사용할 수 있습니다.

## 설치

플러그인으로:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

클론에서:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Python 3.9+가 필요합니다. Windows에서는 런처가 먼저 `py -3`을 시도하고 그다음 `python`을 시도하며, 그 외 환경에서는 `launcher/claude-arms`가 `python3`, 그다음 `python`을 시도합니다. pip로 설치할 것은 없습니다.

## 병렬 세계 설정

### Windows Sandbox(권장)

Windows 10/11 **Pro, Enterprise 또는 Education**(Home 불가)과 BIOS/UEFI에서 CPU 가상화가 켜져 있어야 합니다. 관리자 권한으로 한 번만 설정합니다:
1. PowerShell을 관리자 권한으로 엽니다.
2. 실행: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. 재부팅합니다.

그런 다음 Claude에게 컴퓨터를 사용하라고 요청하면 `world_start`를 호출합니다(30-90초). 호스트의 Python은 일반 설치(python.org 설치 프로그램)여야 하며 Microsoft Store 버전은 안 됩니다. 샌드박스가 Python 폴더를 읽기 전용으로 매핑하기 때문입니다.

### 대신 VM 또는 다른 PC 사용

Windows VM(Hyper-V, VirtualBox, 다른 머신) 안에서 게스트 에이전트를 실행하고 호스트가 그것을 가리키게 합니다:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(`claude_arms` 폴더를 그쪽으로 복사하세요. 표준 라이브러리만 있으면 됩니다.) 토큰 파일은 `%LOCALAPPDATA%` 아래에 두세요(그곳에서는 사용자 계정만 읽을 수 있고, Linux/macOS에서는 모드 0600으로 생성됩니다). `C:\` 같은 공유 폴더에는 절대 두지 마세요. 파일에 이미 토큰이 있으면 에이전트는 재시작 후에도 그것을 재사용합니다. 새 토큰이 필요하면 파일을 삭제하세요. 에이전트가 비공개가 아닌 주소에서 수신하게 되면 눈에 띄는 경고를 출력합니다. 그런 다음 Claude Code를 시작하는 환경에서:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

토큰은 영문자, 숫자, `- . _ ~ + /`로 이루어진 32-512자입니다. `ARMS_WORLD_TOKEN_FILE`은 로컬 드라이브의 절대 경로여야 하며 토큰만 담고 있어야 합니다. 그 외의 내용은 오류와 함께 거부되며 절대 전송되지 않습니다. `ARMS_WORLD_URL`은 사설 네트워크에 있는 다른 머신의 IP 주소(`10.x`, `172.16-31.x`, `192.168.x` 또는 IPv6 `fc00::/7`)여야 합니다. 호스트 이름, 루프백(`127.x`, `::1`, `localhost`), 이 PC 자신의 주소, 링크 로컬(`169.254.x`, `fe80::`)은 거부됩니다. 이 PC의 “세계”는 동의 대화 상자 없이 실제 데스크톱이 되어 버리기 때문입니다. 공인 주소도 토큰이 그곳으로 전송되므로 거부됩니다. 단, `ARMS_WORLD_ALLOW_PUBLIC=1`을 함께 설정한 경우는 예외입니다(위험: 토큰과 모든 스크린샷이 통제할 수 없는 네트워크를 지나갑니다).

### 실제 데스크톱(옵트인)

Claude Code를 시작하는 환경에서 `ARMS_ALLOW_HOST=1`과 `ARMS_TARGET=host`를 **둘 다** 설정한 뒤 시작(또는 재시작)하세요. 모델은 실행 중에 실제 데스크톱으로 전환할 수 없습니다. `set_target host`는 이렇게 시작한 서버에서만 동작하며, 다른 서버에서는 사용자가 그 설정으로 재시작해야 한다고 응답합니다.

이 변수들은 호스트 제어를 *가능하게* 할 뿐이며, 복제한 프로젝트의 `.claude/settings.json`도 이를 설정할 수 있습니다. Claude가 처음 실제로 호스트를 사용할 때, Windows 창(항상 맨 위)이 Claude가 실제 마우스와 키보드를 제어해도 되는지 묻고, 프로젝트 폴더, 실제 설정으로 중지하는 방법, 그리고 보호를 약화시키는 모든 설정을 나열한 경고 블록을 보여줍니다(`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, 기본값이 아닌 `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, 상향된 속도 제한, 30을 넘는 `ARMS_CONSENT_IDLE_MINUTES`, 스크린샷이 저장되는 폴더와 함께 `ARMS_AUDIT_SCREENSHOTS=1`, `ARMS_AUTO_SCREENSHOT=0`). **Allow**를 마우스로 클릭해야만 활성화되며, MCP 서버가 멈추거나, 화면을 잠그거나 사용자를 전환하거나, UAC 프롬프트가 보안 데스크톱으로 전환하거나, Claude가 30분 동안 데스크톱을 사용하지 않을 때(`ARMS_CONSENT_IDLE_MINUTES`)까지 유지됩니다. 그 후에는 다음 호스트 호출에서 다시 묻습니다(화면이 잠긴 동안에는 절대 묻지 않음). Allow에는 키보드 단축키가 없고, 키보드로는 아예 누를 수 없으며, 창이 활성화된 지 약 1.5초 뒤에야 클릭할 수 있으므로 입력 중이던 키나 잘못된 클릭이 답이 될 수 없습니다. **Deny**, Esc, 창 닫기, 또는 2분 내 무응답이면 Claude는 세션 나머지 동안 병렬 세계에 머뭅니다. 대화형 데스크톱이 없는 세션(잠긴 화면, 서비스)도 마찬가지입니다. 이 창을 건너뛰는 설정은 없고 claude-arms의 어떤 것도 대신 응답하지 않습니다. Windows가 실제 마우스에서 왔다고 보고한 클릭만 인정되며, 소프트웨어가 주입한 클릭(`SendInput`, 창 메시지, UI Automation)은 무시됩니다. 정직한 한계: 관리자 권한을 가진 프로그램(예: 가상 입력 드라이버)은 하드웨어 클릭을 여전히 위조할 수 있고, 셸 도구를 가진 모델에게는 데스크톱에 닿는 다른 경로가 있습니다(SECURITY.md 참조).

## 도구

| 도구 | 기능 |
|---|---|
| `screenshot` | 대상 화면의 PNG(긴 변 <= `ARMS_MAX_SIDE`), 선택적으로 `monitor`와 확대 `region` |
| `click` | x,y 클릭(버튼, 더블, 수정 키) |
| `move` | 마우스 이동(호버) |
| `drag` | 누르기, 드래그, 놓기 |
| `scroll` | 마우스 휠 위/아래/왼쪽/오른쪽 |
| `type_text` | 텍스트 입력(모든 언어). 비밀처럼 보이는 텍스트는 거부 |
| `press_keys` | 키 또는 조합(예: `ctrl+s`), 혹은 시퀀스 |
| `list_windows` | 최상위 창 목록(제목, 프로세스, 상태, rect) |
| `focus_window` | 제목/프로세스로 창을 앞으로 가져오고 확인 |
| `list_elements`, `click_element` | 창의 UI 요소(Windows UI Automation: 이름, 유형, 사각형)를 나열하고 이름/유형/automation id로 클릭(`click`과 같은 검사를 거침) |
| `wait` | UI를 기다린 뒤 스크린샷 |
| `world_status` | 세계와 활성 대상의 상태 |
| `world_start` | 병렬 세계를 시작하고 대상으로 지정 |
| `world_stop` | 세계 닫기(샌드박스는 폐기됨) |
| `set_target` | `world` 또는 `host`(host는 `ARMS_ALLOW_HOST=1`과 `ARMS_TARGET=host`로 시작한 서버에서만, 대화 상자에서 Allow를 클릭한 뒤) |

동작은 기본적으로 새 스크린샷을 반환합니다(`ARMS_AUTO_SCREENSHOT`). 좌표는 마지막 스크린샷을 기준으로 합니다.

## 설정

환경 변수이며 MCP 서버가 시작될 때 읽습니다. 범위를 벗어난 숫자는 범위 안으로 조정됩니다.

| 변수 | 기본값 | 의미 |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | 실제 데스크톱 허용(`ARMS_TARGET=host`와 대화 상자에서의 Allow도 필요) |
| `ARMS_TARGET` | `world` | 초기 대상. `ARMS_ALLOW_HOST=1`과 함께 `host`이면 실제 데스크톱이 활성화됨 |
| `ARMS_MAX_SIDE` | `1280` | 스크린샷 긴 변(px, 256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | 모든 동작에 스크린샷 첨부 |
| `ARMS_SETTLE_MS` | `400` | 동작 후 스크린샷 전 대기(ms, 0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | 스크린샷에 커서 그리기 |
| `ARMS_RATE_LIMIT` | `120` | 분당 동작 수(1-6000) |
| `ARMS_RATE_BURST` | `20` | 버스트 크기(1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | 어느 화면이든 모서리 하나로 host 제어 중지 |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | host 제어를 중지하는 단축키(끌 수 없음: 비었거나 잘못된 값은 경고와 함께 `ctrl+alt+f12`로 되돌아감) |
| `ARMS_YIELD_TO_HUMAN` | `1` | 사람이 PC를 사용 중이면 host 동작을 중지/거부 |
| `ARMS_ALLOW_SECRETS` | `0` | `type_text`가 비밀처럼 보이는 텍스트를 입력하도록 허용 |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **위험.** 실제 데스크톱의 명령 셸, 터미널, 런처, 주소 표시줄, 스크립트 파일 이름에 키보드 입력과 클릭을 허용합니다(거부 목록만 남아 막음). 동의 창에 표시됩니다 |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | 호스트를 사용하지 않은 채 이 시간(분)이 지나면 호스트 허가가 만료됩니다(1-1440). 다음 사용 시 다시 묻습니다 |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | 상태 폴더(세계 파일, 감사 로그). 로컬 절대 경로이며 시작프로그램/자동 실행 폴더 안은 불가 |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | 감사 로그 경로. `.jsonl`로 끝나는 로컬 절대 경로이며 시작프로그램/자동 실행 폴더 안은 불가 |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | 로그 옆에 스크린샷도 저장 |
| `ARMS_WORLD_URL` | - | 게스트 에이전트 URL(VM 모드). 사설 네트워크 IP만 가능하며 호스트 이름, 루프백, 링크 로컬, 공인, 이 PC 자신의 주소는 거부 |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **위험.** `ARMS_WORLD_URL`에 공인(비사설) 주소 허용. 토큰이 그곳으로 전송됨 |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | 게스트 에이전트 토큰, 또는 토큰만 담은 파일의 절대 경로 |
| `ARMS_WORLD_START_TIMEOUT` | `180` | 세계를 기다리는 시간(초, 10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | 샌드박스 메모리(MB, 1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | 샌드박스에서 vGPU 활성화 |
| `ARMS_GUEST_PORT` | `47801` | 게스트 에이전트 포트(1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | 게스트 에이전트가 바인드할 인터페이스 IP |

## 안전

- **세계 대 host.** 기본은 병렬 세계입니다. 실제 데스크톱에는 서버 시작 전에 사용자가 `ARMS_ALLOW_HOST=1`과 `ARMS_TARGET=host`를 설정해야 하며, **그리고** 첫 사용 시 기본 확인 창에서 Allow를 마우스로 클릭해야 합니다. 모델은 전환할 수 없습니다. 솔직한 한계: 셸(Claude Code의 Bash 도구)도 가진 모델은 다른 수단으로 데스크톱에 닿을 수 있습니다. 이 대화 상자는 arms 경로를 우발적이거나 주입된 권한 상승, 그리고 저장소와 함께 오는 설정으로부터 보호합니다.
- **동의 창.** 항상 맨 위에 표시되며, 프로젝트 폴더, 실제 설정으로 중지하는 방법, 보호를 약화시키는 각 설정에 대한 경고 블록을 보여줍니다. Allow를 마우스로 클릭해야만 호스트 제어가 활성화되며, MCP 서버 중지, 화면 잠금 또는 사용자 전환, 보안 데스크톱(UAC)으로의 전환, 또는 유휴(30분, `ARMS_CONSENT_IDLE_MINUTES`) 시 만료됩니다. 다음 호스트 호출에서 다시 묻습니다. 단축키가 없고, 키보드로는 누를 수 없으며, 창이 활성화된 지 약 1.5초 뒤에야 클릭할 수 있습니다. Deny, Esc, 창 닫기, 2분 무응답, 또는 대화형 데스크톱이 없는 세션이면 Claude는 세션 나머지 동안 병렬 세계에 머뭅니다. 이 창을 건너뛰게 하는 설정은 없으며 claude-arms의 어떤 것도 이에 응답하지 않습니다.
- **킬 스위치(fail-safe).** 어느 화면이든 모서리에 마우스를 두거나 `ctrl+alt+f12`를 누르면 MCP 서버가 재시작될 때까지 host 제어가 중지됩니다. 입력 배치 사이에도 확인하므로 긴 `type_text`도 도중에 멈춥니다. 작동 중에는 모든 host 호출(스크린샷도, 동작 뒤의 것까지)이 거부됩니다.
- **사람에게 양보.** 사용자 자신의 입력이 있으면 다음 host 동작은 거부되고 실행 중인 동작은 중지됩니다(샘플링 방식, SECURITY.md 참고). 세계로 전환했다가 돌아와도 그사이의 입력은 잊히지 않으며, Claude는 동작하기 전에 새 host 스크린샷을 찍어야 합니다.
- **호스트 셸은 사용 금지입니다(호스트의 최우선 규칙).** 실제 데스크톱에서는 명령 셸, 터미널, 런처(cmd, PowerShell, Windows Terminal, bash/WSL, 실행 대화 상자, 작업 관리자, 시작/검색, PowerToys Run 및 유사한 것)와 주소 표시줄(파일 탐색기, 열기 / 다른 이름으로 저장 대화 상자)로 키보드 입력도 클릭도 가지 않습니다. 마우스도 마찬가지여서, 이 창들에서의 클릭과 드래그는 거부됩니다. 저장 대화 상자, 이름 바꾸기 상자, 탐색기의 파일 목록에는 스크립트나 실행 파일 확장자를 가진 파일 이름을 입력할 수 없습니다(`.bat .cmd .ps1 .vbs .js .lnk .exe .py` 등). 작성한 뒤 실행하기는 차단됩니다. `win+r`은 거부됩니다. 시작을 열거나 창을 전환하는 키(`win...`, `alt+tab`)는 호출의 마지막 키여야 하고, 다음 키보드 호출 전에 새 스크린샷이 필요하며, 작업 표시줄이나 바탕 화면을 클릭한 뒤에도 같습니다. 작업 표시줄에 대한 오른쪽 / 가운데 클릭은 불가합니다. 프로그램을 식별할 수 없는 창은 셸로 간주합니다. 이것은 알려진 프로그램의 목록입니다. 셸 작업은 병렬 세계에서 하세요. 이 규칙은 `ARMS_ALLOW_HOST_SHELL=1`로 사용자만 해제할 수 있습니다(위험하며 동의 창에 표시됨).
- **host 거부 목록.** 실제 데스크톱에서는 `win+l`, `win+x`, `ctrl+alt+delete`, 바탕 화면/작업 표시줄에서의 `alt+f4`(전송 직전에 다시 확인), 그리고 입력된 종료/재시작/로그아웃/잠금 명령이 거부됩니다. 키를 하나씩 철자로 입력(shift, 숫자 패드, 백스페이스)하거나, 유니코드 대시/따옴표로 쓰거나, 여러 번의 호출로 나눠도 마찬가지입니다. 이는 휴리스틱이며 작정한 난독화는 통과합니다.
- **비밀 휴리스틱.** 비밀번호, 키, PIN, 일회용 코드처럼 보이는 텍스트는 `press_keys`로 한 글자씩 입력하는 경우에도 입력이 거부됩니다(휴리스틱이며 보장이 아닙니다). `ARMS_ALLOW_SECRETS=1`로 끌 수 있습니다.
- **감사와 속도 제한.** 모든 동작의 감사 로그. host에서는 입력한 텍스트와 누른 키가 길이와 키 기반 지문으로만 저장됩니다. 동작 속도 제한(토큰 버킷).
- **게스트 에이전트.** 토큰 인증, 주소별 백오프, 단일 인터페이스 바인드, DNS 리바인딩 및 브라우저 오리진 검사. 병렬 세계에서 온 텍스트는 길이가 제한되고 제어 문자가 제거되며 신뢰할 수 없는 것으로 표시됩니다.
- **보호 장치가 보지 못하는 것**(전체 목록은 SECURITY.md): 탐색기의 상황에 맞는 메뉴(「연결 프로그램」, 「PowerShell로 실행」), 이미 디스크에 있는 스크립트의 더블 클릭, 탐색기에서 파일을 인터프리터로 끌어다 놓기, 자체 실행 기능이 있는 앱(편집기의 Run / Tasks, 매크로), 다른 앱에 내장된 터미널, 목록에 없는 런처. 앱 자체의 재시작/종료 버튼(Windows Update의 "지금 다시 시작", 설치 프로그램, 제조사 트레이 메뉴)에 대한 클릭은 차단되지 않으며 호스트를 재부팅시킬 수 있습니다. 신뢰할 수 없는 작업을 병렬 세계에서 해야 하는 이유입니다.
- **한계.** host와 샌드박스는 Windows 전용입니다. Windows Home에는 Windows Sandbox가 없으므로 VM을 쓰세요. 휴리스틱(비밀, 사람의 활동)은 위험을 줄일 뿐 없애지는 못합니다. 실제 샌드박스 실행 검증은 아직 남아 있습니다.

상세 내용과 위협 모델: [SECURITY.md](SECURITY.md). 감사 로그: `%LOCALAPPDATA%\claude-arms\audit.jsonl`(JSON lines) 또는 `ARMS_AUDIT_LOG`.

전체 문서: [README.md](README.md) (영어)
