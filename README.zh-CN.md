# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [**简体中文**](README.zh-CN.md) | [한국어](README.ko.md)

**网站:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/zh-CN/index.html) — Vobank 全部 Claude Code 插件一览

**Claude Code 在 Windows 上的双手和双眼。** 这是一个 MCP 服务器（Claude Code 插件 `arms`），为 Claude 提供截图、鼠标、键盘和窗口控制。默认情况下，Claude 在**平行世界**中工作，即一个独立的、用完即弃的 Windows 桌面，因此你可以继续使用自己的鼠标和键盘。纯 Python 3.9+ 标准库，无任何依赖。

> **威胁模型简述。** 主机控制——Claude 在你真实桌面上操作——默认关闭。一旦你允许，Claude 在那里可以做你用鼠标和键盘能做的事。主机防护（禁止 shell、禁止脚本文件名、启动器 / 任务栏规则、关机拒绝列表、紧急停止）阻止的是**意外损坏和模型的明显失误**——向 shell 输入、保存脚本并运行、电源按键和输入的电源命令——而不是一个有决心的对手通过许多普通界面步骤来操纵模型。对于不受信任的任务或内容，请使用平行世界（Windows Sandbox / 虚拟机）：它才是真正的隔离边界。详情以及防护看不到之处的如实清单：[SECURITY.md](SECURITY.md)。

## 为什么需要平行世界

大多数桌面控制工具直接操作你的真实桌面：模型点击时你无法碰鼠标，一次误点还会落在你真实的文件和账户上。claude-arms 把操作发送到 Windows Sandbox（关闭即丢弃的全新桌面）或虚拟机。你照常工作，Claude 使用它自己的屏幕。真实桌面（“host”）只有在你主动选择后才可用。

## 安装

作为插件：

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

从克隆的仓库：

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

需要 PATH 中有 Python 3.9+。在 Windows 上，启动器先尝试 `py -3`，再尝试 `python`；其他系统上 `launcher/claude-arms` 先尝试 `python3`，再尝试 `python`。无需 pip 安装任何东西。

## 平行世界配置

### Windows Sandbox（推荐）

需要 Windows 10/11 **专业版、企业版或教育版**（不含家庭版），并在 BIOS/UEFI 中启用 CPU 虚拟化。一次性配置，需管理员权限：
1. 以管理员身份打开 PowerShell。
2. 运行：`Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. 重启。

之后让 Claude 使用电脑即可，它会调用 `world_start`（30-90 秒）。宿主机的 Python 必须是常规安装（python.org 安装程序），不能是 Microsoft Store 版：沙盒以只读方式映射你的 Python 文件夹。

### 改用虚拟机或另一台电脑

在 Windows 虚拟机（Hyper-V、VirtualBox、另一台机器）内运行 guest agent，并让宿主机指向它：

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

（把 `claude_arms` 文件夹复制过去；只需标准库）。令牌文件请放在 `%LOCALAPPDATA%` 下（只有你的账户能读取；在 Linux/macOS 上以 0600 权限创建），切勿放在 `C:\` 这类共享文件夹中。文件中已有令牌时 agent 会复用它；删除文件即可获得新令牌。如果 agent 将监听非私有地址，会打印醒目警告。然后在启动 Claude Code 的环境中设置：

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

令牌为 32-512 个字符，由字母、数字和 `- . _ ~ + /` 组成。`ARMS_WORLD_TOKEN_FILE` 必须是本地磁盘上的绝对路径，且只包含令牌，其他内容一律被拒绝并且绝不会发送。`ARMS_WORLD_URL` 必须是另一台机器在私有网络中的 IP 地址（`10.x`、`172.16-31.x`、`192.168.x` 或 IPv6 `fc00::/7`）。主机名、回环地址（`127.x`、`::1`、`localhost`）、本机自己的地址以及链路本地地址（`169.254.x`、`fe80::`）都会被拒绝，因为本机上的“世界”将在没有确认对话框的情况下变成你的真实桌面。公网地址同样被拒绝，因为令牌会发往那里，除非你另外设置 `ARMS_WORLD_ALLOW_PUBLIC=1`（危险：令牌和每张截图都会经过你无法控制的网络）。

### 真实桌面（需主动启用）

在启动 Claude Code 的环境中**同时**设置 `ARMS_ALLOW_HOST=1` 和 `ARMS_TARGET=host`，然后启动（或重启）。模型无法在运行时切换到你的真实桌面：`set_target host` 只在以这种方式启动的服务器中有效；在其他服务器中它会回答说用户必须用这些设置重启。

这些变量只是让主机控制成为*可能*——克隆来的项目的 `.claude/settings.json` 也可能设置它们。Claude 第一次真正使用主机时，会弹出一个 Windows 窗口（始终置顶），询问 Claude 是否可以控制你真实的鼠标和键盘；窗口会显示项目文件夹、按你的实际设置如何停止，以及一个警告块，列出每一项削弱防护的设置（`ARMS_ALLOW_HOST_SHELL=1`、`ARMS_FAILSAFE_CORNER=0`、非默认的 `ARMS_FAILSAFE_HOTKEY`、`ARMS_YIELD_TO_HUMAN=0`、`ARMS_ALLOW_SECRETS=1`、调高的速率限制、高于 30 的 `ARMS_CONSENT_IDLE_MINUTES`、`ARMS_AUDIT_SCREENSHOTS=1` 及截图保存的文件夹、`ARMS_AUTO_SCREENSHOT=0`）。只有用鼠标点击 **Allow** 才会启用，直到 MCP 服务器停止、你锁屏或切换用户、UAC 提示切换到安全桌面，或 Claude 已有 30 分钟未使用你的桌面（`ARMS_CONSENT_IDLE_MINUTES`）；之后在下一次主机调用时会再次询问（锁屏期间绝不询问）。Allow 没有键盘快捷键，键盘完全无法按下它，并且在窗口激活约 1.5 秒后才可点击，因此你正在敲的按键或误点都无法回答它。**Deny**、Esc、关闭窗口或 2 分钟内无应答，都会让 Claude 在本次会话剩余时间内留在平行世界；没有交互式桌面的会话（锁屏、服务）也一样。没有任何设置可以跳过该窗口，claude-arms 中也没有任何东西会代为应答。只有 Windows 报告为来自真实鼠标的点击才算数：由软件注入的点击（`SendInput`、窗口消息、UI Automation）会被忽略。如实的局限：拥有管理员权限的程序（例如虚拟输入驱动）仍可能伪造硬件点击，而拥有 shell 工具的模型还有其他途径触及你的桌面（见 SECURITY.md）。

## 工具

| 工具 | 作用 |
|---|---|
| `screenshot` | 目标屏幕的 PNG（长边 <= `ARMS_MAX_SIDE`）；可选 `monitor` 和缩放 `region` |
| `click` | 在 x,y 处点击（按键、双击、修饰键） |
| `move` | 移动鼠标（悬停） |
| `drag` | 按下、拖动、释放 |
| `scroll` | 鼠标滚轮 上/下/左/右 |
| `type_text` | 输入文本（任何语言）；拒绝输入看起来像机密的文本 |
| `press_keys` | 按键或组合键，例如 `ctrl+s`，或一个序列 |
| `list_windows` | 顶层窗口：标题、进程、状态、矩形 |
| `focus_window` | 按标题/进程置顶窗口，并验证 |
| `list_elements`, `click_element` | 列出窗口的界面元素（Windows UI Automation：名称、类型、矩形），并按名称/类型/automation id 点击其中之一，经过与 `click` 相同的检查 |
| `wait` | 等待界面，然后截图 |
| `world_status` | 世界的状态和当前目标 |
| `world_start` | 启动平行世界并以其为目标 |
| `world_stop` | 关闭世界（沙盒会被丢弃） |
| `set_target` | `world` 或 `host`（`host` 仅在以 `ARMS_ALLOW_HOST=1` 和 `ARMS_TARGET=host` 启动的服务器中可用，且需你在对话框中点击 Allow） |

操作默认返回一张新截图（`ARMS_AUTO_SCREENSHOT`）。坐标以最近一次截图为准。

## 配置

环境变量，在 MCP 服务器启动时读取。超出范围的数值会被截断到范围内。

| 变量 | 默认值 | 含义 |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | 允许真实桌面（还需要 `ARMS_TARGET=host` 以及你在对话框中的 Allow） |
| `ARMS_TARGET` | `world` | 初始目标；`host` 与 `ARMS_ALLOW_HOST=1` 一起启用真实桌面 |
| `ARMS_MAX_SIDE` | `1280` | 截图长边像素（256-4096） |
| `ARMS_AUTO_SCREENSHOT` | `1` | 每个操作都附带截图 |
| `ARMS_SETTLE_MS` | `400` | 操作后、截图前的等待毫秒数（0-10000） |
| `ARMS_DRAW_CURSOR` | `1` | 在截图中绘制光标 |
| `ARMS_RATE_LIMIT` | `120` | 每分钟操作数（1-6000） |
| `ARMS_RATE_BURST` | `20` | 突发大小（1-1000） |
| `ARMS_FAILSAFE_CORNER` | `1` | 任何屏幕的任何一个角都会停止 host 控制 |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | 停止 host 控制的热键（不能关闭：空值或无效值会回退到 `ctrl+alt+f12` 并给出警告） |
| `ARMS_YIELD_TO_HUMAN` | `1` | 当有人在使用电脑时，停止/拒绝 host 操作 |
| `ARMS_ALLOW_SECRETS` | `0` | 允许 `type_text` 输入看起来像机密的文本 |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **危险。** 允许在真实桌面上向命令 shell、终端和启动器、地址栏以及脚本文件名输入键盘内容和点击（只剩拒绝列表挡路）；会在同意窗口中列出 |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | 主机许可在这么多分钟未使用主机后失效（1-1440）；下次使用时再次询问 |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | 状态文件夹（世界文件、审计日志）；本地绝对路径，不得位于启动/自启动文件夹 |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | 审计日志路径；以 `.jsonl` 结尾的本地绝对路径，不得位于启动/自启动文件夹 |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | 同时把截图保存在日志旁边 |
| `ARMS_WORLD_URL` | - | guest agent 的 URL（虚拟机模式）：仅限私有网络 IP；主机名、回环、链路本地、公网和本机自己的地址均被拒绝 |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **危险。** 允许 `ARMS_WORLD_URL` 使用公网（非私有）地址；令牌会发往那里 |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | guest agent 令牌，或仅包含令牌的文件的绝对路径 |
| `ARMS_WORLD_START_TIMEOUT` | `180` | 等待世界启动的秒数（10-1800） |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | 沙盒内存，MB（1024-65536） |
| `ARMS_SANDBOX_VGPU` | `0` | 在沙盒中启用 vGPU |
| `ARMS_GUEST_PORT` | `47801` | guest agent 端口（1024-65535） |
| `ARMS_GUEST_BIND` | `auto` | guest agent 绑定的网卡 IP |

## 安全

- **世界 vs host。** 默认是平行世界。真实桌面需要你在服务器启动前设置 `ARMS_ALLOW_HOST=1` 和 `ARMS_TARGET=host`，**并且**首次使用时你在原生确认窗口中用鼠标点击 Allow。模型无法自行切换。坦白的限制：同时拥有 shell（Claude Code 的 Bash 工具）的模型可以通过其他途径触及你的桌面；该对话框保护的是 arms 这条路径，防止意外的或被注入的提权，以及随仓库而来的设置。
- **同意窗口。** 始终置顶；显示项目文件夹、按实际设置如何停止，以及针对每一项削弱防护的设置的警告块。只有用鼠标点击 Allow 才会启用主机控制；它会在 MCP 服务器停止、锁屏或切换用户、切换到安全桌面（UAC）或空闲（30 分钟，`ARMS_CONSENT_IDLE_MINUTES`）时失效；下次主机调用时再次询问。没有键盘快捷键，键盘无法按下它，并且在窗口激活约 1.5 秒后才可点击。Deny、Esc、关闭窗口、2 分钟无应答或没有交互式桌面的会话，都会让 Claude 在本次会话剩余时间内留在平行世界。没有任何设置可以跳过该窗口，claude-arms 中也没有任何东西会替你应答它。
- **紧急开关（fail-safe）。** 鼠标移到任何屏幕的任何一个角，或按 `ctrl+alt+f12`，就会停止 host 控制，直到 MCP 服务器重启。输入批次之间也会检查，因此很长的 `type_text` 会在中途停止；触发后，每一次 host 调用（包括截图，也包括操作之后的那张）都会被拒绝。
- **让位于人类。** 你自己的输入会使下一次 host 操作被拒绝，并停止正在运行的操作（采样检测；详见 SECURITY.md）。切换到世界再切回来不会忘记这期间你的输入，Claude 必须先重新截取 host 截图才能操作。
- **主机上的 shell 禁止使用（主机的首要规则）。** 在真实桌面上，不会向命令 shell、终端或启动器（cmd、PowerShell、Windows Terminal、bash/WSL、运行对话框、任务管理器、开始菜单/搜索、PowerToys Run 及类似程序）发送键盘输入或点击，也不会向地址栏（文件资源管理器、打开 / 另存为对话框）发送；鼠标同样如此：在这些窗口上的点击和拖动会被拒绝。不得在另存为对话框、重命名框或资源管理器的文件列表中输入带脚本或可执行扩展名的文件名（`.bat .cmd .ps1 .vbs .js .lnk .exe .py` 等）：先写后运行被阻止。`win+r` 被拒绝；会打开开始菜单或切换窗口的按键（`win...`、`alt+tab`）必须是一次调用的最后一个按键，下一次键盘调用之前需要新的截图，点击任务栏或桌面之后同样如此；不允许对任务栏右键 / 中键点击。无法识别其程序的窗口按 shell 处理。这是一份已知程序的清单。shell 相关工作请在平行世界中进行；只有你能用 `ARMS_ALLOW_HOST_SHELL=1` 解除此规则（危险；会在同意窗口中显示）。
- **host 拒绝清单。** 在真实桌面上，`win+l`、`win+x`、`ctrl+alt+delete`、桌面/任务栏上的 `alt+f4`（发送前会再次检查），以及输入的关机/重启/注销/锁屏命令都会被拒绝，逐键拼写（shift、小键盘、退格）、使用 Unicode 破折号/引号书写或拆分到多次调用中的情况同样如此。这只是启发式规则：刻意的混淆可以绕过。
- **机密启发式。** 看起来像密码、密钥、PIN 或一次性验证码的文本会被拒绝输入，用 `press_keys` 逐个拼出时也一样（启发式，不是保证）。`ARMS_ALLOW_SECRETS=1` 可关闭。
- **审计与限速。** 记录每个操作的审计日志；在 host 上，输入的文本和按下的键只保存为长度加带密钥的指纹。操作限速（令牌桶）。
- **guest agent。** 令牌认证、按地址退避、只绑定单个网卡、DNS 重绑定和浏览器来源检查。来自平行世界的文本会被限长、去除控制字符并标记为不可信。
- **防护看不到的内容**（完整清单见 SECURITY.md）：资源管理器的右键菜单（「打开方式」、「使用 PowerShell 运行」）、对磁盘上已有脚本的双击、在资源管理器中把文件拖到解释器上、带有自身运行功能的应用（编辑器的 Run / Tasks、宏）、嵌入其他应用的终端、不在清单中的启动器。点击应用自带的重启/关机按钮（Windows 更新的“立即重启”、安装程序、厂商托盘菜单）不会被拦截，可能使主机重启。这就是为什么不受信任的工作应放在平行世界。
- **局限。** host 和沙盒仅支持 Windows。Windows 家庭版没有 Windows Sandbox，请用虚拟机。启发式（机密、人类活动）可降低风险，但不能消除风险。真实沙盒的实际运行尚待验证。

细节和威胁模型：[SECURITY.md](SECURITY.md)。审计日志：`%LOCALAPPDATA%\claude-arms\audit.jsonl`（JSON lines），或 `ARMS_AUDIT_LOG`。

完整文档：[README.md](README.md)（英文）
