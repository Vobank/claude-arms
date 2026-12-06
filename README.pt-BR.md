# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [**Português (Brasil)**](README.pt-BR.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Українська](README.uk.md)

**Site:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pt-BR/index.html) — todos os plugins Vobank para Claude Code em um só lugar

**Mãos e olhos para o Claude Code no Windows.** Um servidor MCP (plugin `arms` do Claude Code) que dá ao Claude capturas de tela, mouse, teclado e controle de janelas. Por padrão o Claude trabalha em um **mundo paralelo**, uma área de trabalho Windows separada e descartável, então você continua usando seu próprio mouse e teclado. Python 3.9+ puro com a biblioteca padrão, sem dependências.

> **Modelo de ameaças em resumo.** O controle do host - Claude na sua área de trabalho real - vem desativado por padrão. Depois que você o permite, Claude pode fazer ali o que você poderia fazer com o mouse e o teclado. As proteções do host (shells proibidos, sem nomes de arquivo de script, regras de lançadores / barra de tarefas, a lista de bloqueio de desligamento, o fail-safe) impedem **danos acidentais e erros óbvios do modelo** - digitar em um shell, salvar um script e executá-lo, teclas de energia e comandos de energia digitados -, não um adversário determinado que conduza o modelo por muitas etapas comuns da interface. Para tarefas ou conteúdo não confiáveis, use o mundo paralelo (Windows Sandbox / uma VM): ele é o verdadeiro limite de isolamento. Detalhes e a lista honesta do que as proteções não enxergam: [SECURITY.md](SECURITY.md).

## Por que um mundo paralelo

A maioria das ferramentas de controle de desktop dirige a sua área de trabalho real: enquanto o modelo clica, você não pode tocar no mouse, e um clique errado cai nos seus arquivos e contas reais. O claude-arms envia as ações para o Windows Sandbox (uma área de trabalho nova que é descartada ao fechar) ou para uma VM. Você continua trabalhando; o Claude usa a tela dele. A área de trabalho real («host») só fica disponível se você optar por isso.

## Instalação

Como plugin:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

A partir de um clone:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Requer Python 3.9+. No Windows o inicializador tenta primeiro `py -3` e depois `python`; em outros sistemas `launcher/claude-arms` tenta `python3` e depois `python`. Nada para instalar com pip.

## Configuração do mundo paralelo

### Windows Sandbox (recomendado)

Requer Windows 10/11 **Pro, Enterprise ou Education** (não Home) e virtualização de CPU ativada na BIOS/UEFI. Configuração única, como administrador:
1. Abra o PowerShell como administrador.
2. Execute: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Reinicie.

Depois peça ao Claude para usar o computador; ele chama `world_start` (30-90 s). O Python do host precisa ser uma instalação normal (instalador do python.org), não a da Microsoft Store: o sandbox mapeia sua pasta do Python como somente leitura.

### Uma VM ou outro PC

Execute o agente convidado dentro da VM Windows (Hyper-V, VirtualBox, outra máquina) e aponte o host para ele:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(copie a pasta `claude_arms` para lá; a biblioteca padrão é tudo de que ele precisa). Mantenha o arquivo de token em `%LOCALAPPDATA%` (só a sua conta consegue ler ali; no Linux/macOS ele é criado com modo 0600), nunca em uma pasta compartilhada como `C:\`. Se o arquivo já tiver um token, o agente o reutiliza; apague o arquivo para obter um novo. O agente mostra um aviso claro se for escutar em um endereço não privado. Depois, no ambiente que inicia o Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

O token tem de 32 a 512 caracteres entre letras, dígitos e `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` deve ser um caminho absoluto em disco local e conter somente o token; qualquer outra coisa é recusada com erro e nunca é enviada. `ARMS_WORLD_URL` deve ser o IP da outra máquina em uma rede privada (`10.x`, `172.16-31.x`, `192.168.x` ou IPv6 `fc00::/7`). Nomes de host, loopback (`127.x`, `::1`, `localhost`), endereços do próprio PC e endereços link-local (`169.254.x`, `fe80::`) são recusados, porque um «mundo» neste PC seria sua área de trabalho real sem a janela de consentimento. Um endereço público também é recusado, pois o token é enviado a ele, a menos que você defina também `ARMS_WORLD_ALLOW_PUBLIC=1` (perigoso: o token e cada captura passam por redes que você não controla).

### A área de trabalho real (opt-in)

Defina **ambas** as variáveis, `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host`, no ambiente que inicia o Claude Code, e então inicie (ou reinicie) o Claude Code. O modelo não consegue mudar para a sua área de trabalho real em tempo de execução: `set_target host` só funciona em um servidor iniciado assim; em qualquer outro ele responde que o usuário precisa reiniciar com essas configurações.

Essas variáveis apenas tornam o controle do host *possível*: o `.claude/settings.json` de um projeto clonado também poderia defini-las. Na primeira vez que Claude realmente usa o host, uma janela do Windows (sempre por cima) pergunta se Claude pode controlar seu mouse e teclado reais; ela mostra a pasta do projeto, como parar com as suas configurações reais e um bloco de AVISO listando cada configuração que enfraquece as proteções (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, um `ARMS_FAILSAFE_HOTKEY` fora do padrão, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, um limite de taxa elevado, `ARMS_CONSENT_IDLE_MINUTES` acima de 30, `ARMS_AUDIT_SCREENSHOTS=1` com a pasta para onde vão as capturas, `ARMS_AUTO_SCREENSHOT=0`). Somente um clique do mouse em **Allow** o ativa, até o servidor MCP parar, você bloquear a tela ou trocar de usuário, um aviso do UAC mudar para a área de trabalho segura, ou Claude ficar 30 minutos sem usar sua área de trabalho (`ARMS_CONSENT_IDLE_MINUTES`); depois disso você é perguntado de novo na próxima chamada ao host (nunca com a tela bloqueada). Allow não tem atalho de teclado, o teclado não consegue pressioná-lo e só fica clicável cerca de 1,5 s depois de a janela ficar ativa, então uma tecla que você estava digitando ou um clique perdido não podem respondê-la. **Deny**, Esc, fechar a janela ou nenhuma resposta em 2 minutos mantêm Claude no mundo paralelo pelo resto da sessão; o mesmo vale para uma sessão sem área de trabalho interativa (tela bloqueada, serviço). Nenhuma configuração pula a janela e nada no claude-arms a responde. Só conta um clique que o Windows informa vir de um mouse real: cliques injetados por software (`SendInput`, mensagens de janela, UI Automation) são ignorados. Limite honesto: um programa com direitos de administrador (por exemplo, um driver de entrada virtual) ainda poderia falsificar um clique de hardware, e um modelo com uma ferramenta de shell tem outros caminhos até sua área de trabalho (veja SECURITY.md).

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `screenshot` | PNG da tela de destino (lado maior <= `ARMS_MAX_SIDE`); `monitor` e `region` de zoom opcionais |
| `click` | Clique em x,y (botão, duplo, modificadores) |
| `move` | Mover o mouse (hover) |
| `drag` | Pressionar, arrastar, soltar |
| `scroll` | Roda do mouse para cima/baixo/esquerda/direita |
| `type_text` | Digitar texto (qualquer idioma); recusa texto com cara de segredo |
| `press_keys` | Tecla ou combinação, p. ex. `ctrl+s`, ou uma sequência |
| `list_windows` | Janelas de nível superior com título, processo, estado, rect |
| `focus_window` | Trazer uma janela para frente por título/processo, com verificação |
| `list_elements`, `click_element` | Listar os elementos de interface de uma janela (Windows UI Automation: nome, tipo, retângulo) e clicar em um por nome/tipo/automation id, com as mesmas verificações de `click` |
| `wait` | Esperar a interface e depois capturar a tela |
| `world_status` | Estado do mundo e do destino ativo |
| `world_start` | Iniciar o mundo paralelo e defini-lo como destino |
| `world_stop` | Fechar o mundo (um sandbox é descartado) |
| `set_target` | `world` ou `host` (host somente em um servidor iniciado com `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host`, depois do seu clique em Allow na janela) |

As ações retornam por padrão uma captura nova (`ARMS_AUTO_SCREENSHOT`). As coordenadas se referem à última captura.

## Configuração

Variáveis de ambiente, lidas quando o servidor MCP inicia. Números fora do intervalo são ajustados ao limite.

| Variável | Padrão | Significado |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Permite a área de trabalho real (exige também `ARMS_TARGET=host` e o seu Allow na janela) |
| `ARMS_TARGET` | `world` | Destino inicial; `host` junto com `ARMS_ALLOW_HOST=1` habilita a área de trabalho real |
| `ARMS_MAX_SIDE` | `1280` | Lado maior da captura em px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Anexa uma captura a cada ação |
| `ARMS_SETTLE_MS` | `400` | Espera após uma ação antes da captura, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Desenha o cursor nas capturas |
| `ARMS_RATE_LIMIT` | `120` | Ações por minuto (1-6000) |
| `ARMS_RATE_BURST` | `20` | Tamanho da rajada (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Qualquer canto de qualquer tela interrompe o controle do host |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Atalho que interrompe o controle do host (não pode ser desativado: valor vazio ou inválido volta para `ctrl+alt+f12` com um aviso) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Interrompe/recusa ações no host quando uma pessoa usa o PC |
| `ARMS_ALLOW_SECRETS` | `0` | Permite que `type_text` digite texto com cara de segredo |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Perigoso.** Permite entrada de teclado e cliques em shells de comando, terminais e lançadores na área de trabalho real, barras de endereço e nomes de arquivo de script (só a lista de bloqueio fica no caminho); listado na janela de consentimento |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | A permissão do host expira após tantos minutos sem uso do host (1-1440); é perguntado de novo no próximo uso |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Pasta de estado (arquivos do mundo, log de auditoria); caminho local absoluto, fora de pastas de Inicialização/autorun |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Caminho do log de auditoria; caminho local absoluto terminando em `.jsonl`, fora de pastas de Inicialização/autorun |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Salva também as capturas ao lado do log |
| `ARMS_WORLD_URL` | - | URL do agente convidado (modo VM): apenas IP de rede privada; nomes de host, loopback, link-local, públicos e endereços do próprio PC são recusados |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Perigoso.** Permite um endereço público (não privado) em `ARMS_WORLD_URL`; o token é enviado para lá |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Token do agente convidado, ou o caminho absoluto de um arquivo que contenha somente o token |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Segundos de espera pelo mundo (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Memória do sandbox, MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Ativa a vGPU no sandbox |
| `ARMS_GUEST_PORT` | `47801` | Porta do agente convidado (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | IP da interface à qual o agente convidado se associa |

## Segurança

- **Mundo x host.** Mundo paralelo por padrão. A área de trabalho real exige `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host` definidos por você antes de o servidor iniciar **e** o seu clique do mouse em Allow em uma janela de confirmação nativa no primeiro uso. O modelo não pode mudar para ela. Limite honesto: um modelo que também tenha um shell (a ferramenta Bash do Claude Code) pode alcançar sua área de trabalho por outros meios; a janela protege o caminho do arms contra escalada acidental ou injetada e contra configurações que vêm com um repositório.
- **Janela de consentimento.** Sempre por cima; mostra a pasta do projeto, como parar com as configurações reais e um bloco de AVISO para cada configuração que enfraquece as proteções. Somente um clique do mouse em Allow ativa o controle do host; ele expira quando o servidor MCP para, ao bloquear a tela ou trocar de usuário, ao mudar para a área de trabalho segura (UAC) ou por inatividade (30 minutos, `ARMS_CONSENT_IDLE_MINUTES`); na próxima chamada ao host é perguntado de novo. Sem atalho de teclado, o teclado não consegue pressioná-lo e só fica clicável cerca de 1,5 s depois de a janela ficar ativa. Deny, Esc, fechar a janela, 2 minutos sem resposta ou uma sessão sem área de trabalho interativa mantêm Claude no mundo paralelo pelo resto da sessão. Nenhuma configuração pula a janela e nada no claude-arms a responde.
- **Chave de emergência (fail-safe).** O mouse em qualquer canto de qualquer tela, ou `ctrl+alt+f12`, interrompe o controle do host até o servidor MCP reiniciar. Também é verificada entre lotes de entrada, então um `type_text` longo para no meio; enquanto ela estiver acionada, toda chamada ao host (inclusive capturas, até a que vem depois de uma ação) é recusada.
- **Ceder à pessoa.** A sua própria entrada faz a próxima ação no host ser recusada e interrompe a que estiver em andamento (por amostragem; veja SECURITY.md). Trocar para o mundo e voltar não esquece a sua entrada nesse meio-tempo, e o Claude precisa tirar uma nova captura do host antes de agir.
- **Shells do host são proibidos (a regra primária do host).** Na área de trabalho real, nenhuma entrada de teclado nem cliques vão para shells de comando, terminais ou lançadores (cmd, PowerShell, Windows Terminal, bash/WSL, a caixa Executar, Gerenciador de Tarefas, Iniciar/pesquisa, PowerToys Run e semelhantes) nem para barras de endereço (Explorador de Arquivos, diálogos Abrir / Salvar como); o mouse também: cliques e arrastos nessas janelas são recusados. Nenhum nome de arquivo com extensão de script ou executável pode ser digitado em um diálogo Salvar, numa caixa de renomear ou na lista de arquivos do Explorador (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` e outras): escrever e depois executar está bloqueado. `win+r` é recusado; teclas que abrem o Iniciar ou trocam de janela (`win...`, `alt+tab`) devem ser a última tecla de uma chamada, e a próxima chamada de teclado exige uma captura de tela nova, também após um clique na barra de tarefas ou na área de trabalho; sem cliques direito/do meio na barra de tarefas. Uma janela cujo programa não pode ser identificado conta como shell. Isto é uma lista de programas conhecidos. O trabalho de shell vai no mundo paralelo; só você pode suspender a regra, com `ARMS_ALLOW_HOST_SHELL=1` (perigoso; exibido na janela de consentimento).
- **Lista de bloqueio do host.** Na área de trabalho real são recusados `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` na área de trabalho/barra de tarefas (verificado de novo logo antes do envio) e comandos digitados de desligar/reiniciar/sair/bloquear, também quando soletrados tecla por tecla (shift, teclado numérico, backspace), escritos com travessões/aspas Unicode ou divididos em várias chamadas. É uma heurística: uma ofuscação determinada passa por ela.
- **Heurística de segredos.** Texto que pareça senha, chave, PIN ou código de uso único não é digitado, nem quando soletrado com `press_keys` (heurística, não garantia). `ARMS_ALLOW_SECRETS=1` a desativa.
- **Auditoria e limite de taxa.** Log de auditoria de cada ação; no host, o texto digitado e as teclas pressionadas são guardados apenas como comprimento mais uma impressão digital com chave. Limite de ações (token bucket).
- **Agente convidado.** Autenticação por token, recuo progressivo por endereço, associação a uma única interface, verificações de DNS rebinding e de origem do navegador. O texto vindo do mundo paralelo é limitado em tamanho, sem caracteres de controle e marcado como não confiável.
- **O que as proteções não enxergam** (SECURITY.md tem a lista completa): um menu de contexto do Explorador («Abrir com», «Executar com o PowerShell»), um clique duplo em um script que já está no disco, arrastar um arquivo para um interpretador no Explorador, aplicativos com recursos próprios de execução (Run/Tasks de um editor, macros), terminais embutidos em outros aplicativos, lançadores que não estão na lista. Um clique no botão próprio de reiniciar ou desligar de um aplicativo ("Reiniciar agora" do Windows Update, instaladores, menus da bandeja de fabricantes) não é interceptado e pode reiniciar o host. Por isso o trabalho não confiável vai no mundo paralelo.
- **Limitações.** Host e sandbox somente no Windows. O Windows Home não tem Windows Sandbox; use uma VM. As heurísticas (segredos, atividade humana) reduzem o risco, não o eliminam. A execução real no sandbox ainda está pendente.

Detalhes e modelo de ameaças: [SECURITY.md](SECURITY.md). Log de auditoria: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines), ou `ARMS_AUDIT_LOG`.

Documentação completa: [README.md](README.md) (em inglês)
