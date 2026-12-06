# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [**Italiano**](README.it.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Українська](README.uk.md)

**Sito web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/it/index.html) — tutti i plugin Vobank per Claude Code in un unico posto

**Mani e occhi per Claude Code su Windows.** Un server MCP (plugin di Claude Code `arms`) che dà a Claude screenshot, mouse, tastiera e controllo delle finestre. Per impostazione predefinita Claude lavora in un **mondo parallelo**, un desktop Windows separato e usa e getta, così puoi continuare a usare il tuo mouse e la tua tastiera. Solo libreria standard di Python 3.9+, nessuna dipendenza.

> **Modello di minaccia in breve.** Il controllo dell'host - Claude sul tuo desktop reale - è disattivato per impostazione predefinita. Una volta che lo consenti, Claude può fare lì ciò che potresti fare tu con mouse e tastiera. Le protezioni dell'host (shell off-limits, nessun nome di file di script, regole per launcher / barra delle applicazioni, la denylist per lo spegnimento, l'interruttore di emergenza) prevengono **danni accidentali ed errori evidenti del modello** - scrivere in una shell, salvare e avviare uno script, tasti di alimentazione e comandi di alimentazione digitati -, non un aggressore determinato che guidi il modello attraverso molti normali passaggi dell'interfaccia. Per attività o contenuti non attendibili usa il mondo parallelo (Windows Sandbox / una VM): è il vero confine di isolamento. Dettagli e l'elenco onesto di ciò che le protezioni non vedono: [SECURITY.md](SECURITY.md).

## Perché un mondo parallelo

La maggior parte degli strumenti di controllo del desktop opera sul tuo desktop reale: mentre il modello clicca non puoi toccare il mouse, e un clic sbagliato colpisce i tuoi file e i tuoi account reali. claude-arms invece invia le azioni a Windows Sandbox (un desktop nuovo che viene scartato alla chiusura) o a una VM. Tu continui a lavorare; Claude usa il suo schermo. Il desktop reale («host») è disponibile solo se lo abiliti esplicitamente.

## Installazione

Come plugin:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Da un clone:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Richiede Python 3.9+. Su Windows il launcher prova prima `py -3`, poi `python`; altrove `launcher/claude-arms` prova `python3`, poi `python`. Niente da installare con pip.

## Configurazione del mondo parallelo

### Windows Sandbox (consigliato)

Richiede Windows 10/11 **Pro, Enterprise o Education** (non Home) e la virtualizzazione della CPU attivata nel BIOS/UEFI. Configurazione una tantum come amministratore:
1. Apri PowerShell come amministratore.
2. Esegui: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Riavvia.

Poi chiedi a Claude di usare il computer; chiamerà `world_start` (30-90 s). Il Python dell'host deve essere un'installazione normale (l'installer di python.org), non quella del Microsoft Store: la Sandbox monta la tua cartella di Python in sola lettura.

### In alternativa, una VM o un altro PC

Avvia l'agente guest nella VM Windows (Hyper-V, VirtualBox, un'altra macchina) e punta l'host verso di esso:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(copia lì la cartella `claude_arms`; basta la libreria standard). Metti il file del token sotto `%LOCALAPPDATA%` (lì solo il tuo account può leggerlo; su Linux/macOS viene creato con modalità 0600), mai in una cartella condivisa come `C:\`. Se il file contiene già un token, l'agente continua a usarlo; elimina il file per ottenerne uno nuovo. L'agente stampa un avviso ben visibile se si metterebbe in ascolto su un indirizzo non privato. Poi, nell'ambiente in cui si avvia Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

Il token è composto da 32-512 caratteri tra lettere, cifre e `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` deve essere un percorso assoluto su un'unità locale e contenere solo il token; qualsiasi altra cosa viene rifiutata con un errore e mai inviata. `ARMS_WORLD_URL` deve essere l'indirizzo IP dell'altra macchina in una rete privata (`10.x`, `172.16-31.x`, `192.168.x` o IPv6 `fc00::/7`). Nomi host, loopback (`127.x`, `::1`, `localhost`), gli indirizzi di questo stesso PC e gli indirizzi link-local (`169.254.x`, `fe80::`) vengono rifiutati, perché un «mondo» su questo PC, senza la finestra di consenso, sarebbe il tuo desktop reale. Viene rifiutato anche un indirizzo pubblico, perché il token viene inviato lì, a meno che tu non imposti anche `ARMS_WORLD_ALLOW_PUBLIC=1` (pericoloso: token e ogni screenshot passano allora per reti che non controlli).

### Il desktop reale (opt-in)

Imposta **entrambe** le variabili `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host` nell'ambiente in cui si avvia Claude Code, poi avvialo (o riavvialo). Il modello non può passare al tuo desktop reale durante l'esecuzione: `set_target host` funziona solo in un server avviato così; in qualsiasi altro risponde che l'utente deve riavviare con queste impostazioni.

Queste variabili rendono il controllo dell'host solo *possibile*; anche il `.claude/settings.json` di un progetto clonato potrebbe impostarle. Al primo accesso effettivo all'host, una finestra di Windows (sempre in primo piano) ti chiede se Claude può controllare il tuo mouse e la tua tastiera reali; mostra la cartella del progetto, come fermarlo con le tue impostazioni effettive e un blocco AVVERTENZA che elenca ogni impostazione che indebolisce la protezione (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, un `ARMS_FAILSAFE_HOTKEY` non predefinito, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, un limite di frequenza elevato, `ARMS_CONSENT_IDLE_MINUTES` oltre 30, `ARMS_AUDIT_SCREENSHOTS=1` con la cartella di destinazione degli screenshot, `ARMS_AUTO_SCREENSHOT=0`). Solo un clic del mouse su **Allow** attiva il controllo, finché il server MCP non termina, non blocchi lo schermo o cambi utente, una richiesta UAC non passa al desktop sicuro o Claude non usa il tuo desktop per 30 minuti (`ARMS_CONSENT_IDLE_MINUTES`); dopo ti viene chiesto di nuovo alla successiva chiamata all'host (mai a schermo bloccato). Allow non ha scorciatoie da tastiera, la tastiera non può proprio premerlo, e diventa cliccabile solo circa 1,5 s dopo l'attivazione della finestra, così né un tasto appena digitato né un clic vagante possono rispondere. **Deny**, Esc, la chiusura della finestra o nessuna risposta entro 2 minuti tengono Claude nel mondo parallelo per il resto della sessione; lo stesso vale per una sessione senza desktop interattivo (schermo bloccato, servizio). Nessuna impostazione salta la finestra e nulla in claude-arms le risponde. Conta solo un clic che Windows segnala come proveniente da un vero mouse; i clic iniettati via software (`SendInput`, messaggi di finestra, UI Automation) vengono ignorati. Limite onesto: un programma con privilegi di amministratore (per esempio un driver di input virtuale) potrebbe comunque simulare un clic hardware, e un modello con uno strumento shell ha altre vie verso il tuo desktop (vedi SECURITY.md).

## Strumenti

| Strumento | Cosa fa |
|---|---|
| `screenshot` | PNG dello schermo di destinazione (lato lungo <= `ARMS_MAX_SIDE`); facoltativi `monitor` e `region` per lo zoom |
| `click` | Clic in x,y (tasto, doppio clic, modificatori) |
| `move` | Sposta il mouse (hover) |
| `drag` | Premi, trascina, rilascia |
| `scroll` | Rotellina del mouse su/giù/sinistra/destra |
| `type_text` | Digita testo (in qualsiasi lingua); rifiuta il testo che sembra un segreto |
| `press_keys` | Tasto o combinazione, per esempio `ctrl+s`, oppure una sequenza |
| `list_windows` | Finestre di primo livello con titolo, processo, stato, rettangolo |
| `focus_window` | Porta una finestra in primo piano per titolo/processo, con verifica |
| `list_elements`, `click_element` | Elenca gli elementi dell'interfaccia di una finestra (Windows UI Automation: nome, tipo, rettangolo) e cliccali per nome/tipo/ID di automazione, con gli stessi controlli di `click` |
| `wait` | Attende l'interfaccia, poi screenshot |
| `world_status` | Stato del mondo e della destinazione attiva |
| `world_start` | Avvia il mondo parallelo e lo imposta come destinazione |
| `world_stop` | Chiude il mondo (una Sandbox viene scartata) |
| `set_target` | `world` o `host` (host solo in un server avviato con `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host`, dopo il tuo clic su Allow nella finestra) |

Le azioni restituiscono per impostazione predefinita uno screenshot aggiornato (`ARMS_AUTO_SCREENSHOT`). Le coordinate si riferiscono all'ultimo screenshot.

## Configurazione

Variabili d'ambiente, lette all'avvio del server MCP. I valori fuori intervallo vengono riportati nei limiti.

| Variabile | Predefinito | Significato |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Consente il desktop reale (richiede anche `ARMS_TARGET=host` e il tuo Allow nella finestra) |
| `ARMS_TARGET` | `world` | Destinazione iniziale; `host` insieme a `ARMS_ALLOW_HOST=1` attiva il desktop reale |
| `ARMS_MAX_SIDE` | `1280` | Lato lungo dello screenshot in px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Allega uno screenshot a ogni azione |
| `ARMS_SETTLE_MS` | `400` | Attesa dopo un'azione prima dello screenshot, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Disegna il cursore negli screenshot |
| `ARMS_RATE_LIMIT` | `120` | Azioni al minuto (1-6000) |
| `ARMS_RATE_BURST` | `20` | Dimensione del burst (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Qualsiasi angolo di qualsiasi schermo ferma il controllo dell'host |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Combinazione di tasti che ferma il controllo dell'host (non disattivabile: un valore vuoto o non valido ripiega con un avviso su `ctrl+alt+f12`) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Ferma/rifiuta le azioni sull'host quando una persona usa il PC |
| `ARMS_ALLOW_SECRETS` | `0` | Consente a `type_text` di digitare testo che sembra un segreto |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Pericoloso.** Consente input da tastiera e clic in shell di comandi, terminali e launcher sul desktop reale, nelle barre degli indirizzi e sui nomi di file di script (resta di ostacolo solo la denylist); elencato nella finestra di consenso |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | Il permesso per l'host scade dopo tanti minuti senza uso dell'host (1-1440); all'uso successivo viene richiesto di nuovo |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Cartella di stato (file del mondo, log di audit); percorso locale assoluto, non in una cartella di avvio automatico |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Percorso del log di audit; percorso locale assoluto con estensione `.jsonl`, non in una cartella di avvio automatico |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Salva in aggiunta gli screenshot accanto al log |
| `ARMS_WORLD_URL` | - | URL dell'agente guest (modalità VM): solo IP di rete privata; nomi host, loopback, link-local, indirizzi pubblici e quelli di questo stesso PC vengono rifiutati |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Pericoloso.** Consente un indirizzo pubblico (non privato) per `ARMS_WORLD_URL`; il token viene inviato lì |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Token dell'agente guest o percorso assoluto di un file che contiene solo il token |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Secondi di attesa per il mondo (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Memoria della Sandbox in MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Attiva la vGPU nella Sandbox |
| `ARMS_GUEST_PORT` | `47801` | Porta dell'agente guest (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | IP dell'interfaccia a cui si lega l'agente guest |

## Sicurezza

- **Mondo contro host.** Per impostazione predefinita il mondo parallelo. Il desktop reale richiede `ARMS_ALLOW_HOST=1` e `ARMS_TARGET=host`, impostati da te prima dell'avvio del server, **e** il tuo clic del mouse su Allow in una finestra di conferma nativa al primo utilizzo. Il modello non può passarvi da solo. Limite onesto: un modello che ha anche una shell (lo strumento Bash di Claude Code) può raggiungere il tuo desktop per altre vie; la finestra protegge il percorso di arms da un'escalation accidentale o indotta e dalle impostazioni che arrivano con un repository.
- **Finestra di consenso.** Sempre in primo piano; mostra la cartella del progetto, come fermare con le impostazioni effettive e un blocco AVVERTENZA per ogni impostazione che indebolisce la protezione. Solo un clic del mouse su Allow attiva il controllo dell'host; scade quando il server MCP termina, al blocco dello schermo o al cambio di utente, al passaggio al desktop sicuro (UAC) o dopo inattività (30 minuti, `ARMS_CONSENT_IDLE_MINUTES`); alla successiva chiamata all'host viene richiesto di nuovo. Nessuna scorciatoia da tastiera, la tastiera non può premerlo e diventa cliccabile solo circa 1,5 s dopo l'attivazione della finestra. Deny, Esc, la chiusura della finestra, 2 minuti senza risposta o una sessione senza desktop interattivo tengono Claude nel mondo parallelo per il resto della sessione. Nessuna impostazione salta la finestra e nulla in claude-arms le risponde.
- **Interruttore di emergenza (fail-safe).** Il mouse in un qualsiasi angolo di qualsiasi schermo oppure `ctrl+alt+f12` ferma il controllo dell'host finché il server MCP non si riavvia. Viene controllato anche tra i blocchi di input, quindi un `type_text` lungo si ferma a metà; finché è attivato, ogni chiamata all'host (anche gli screenshot, compreso quello dopo un'azione) viene rifiutata.
- **Dare la precedenza alla persona.** Il tuo input fa rifiutare la successiva azione sull'host e ne ferma una in corso (a campione; vedi SECURITY.md). Passare al mondo e tornare indietro non dimentica il tuo input nel frattempo, e Claude deve fare un nuovo screenshot dell'host prima di agire.
- **Le shell dell'host sono off-limits (la regola primaria dell'host).** Sul desktop reale né input da tastiera né clic vanno in shell di comandi, terminali o launcher (cmd, PowerShell, Windows Terminal, bash/WSL, finestra Esegui, Gestione attività, Start/ricerca, PowerToys Run e simili) né nelle barre degli indirizzi (Esplora file, finestre Apri/Salva); nemmeno il mouse: clic e trascinamenti su queste finestre vengono rifiutati. Nelle finestre Salva, nei campi di rinomina o nell'elenco file di Esplora file non si può digitare un nome di file con estensione di script o eseguibile (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` e altre): scrivere e poi avviare è bloccato. `win+r` viene rifiutato; i tasti che aprono Start o cambiano finestra (`win...`, `alt+tab`) devono essere l'ultimo tasto di una chiamata, e prima della successiva chiamata da tastiera serve uno screenshot aggiornato, anche dopo un clic sulla barra delle applicazioni o sul desktop; niente clic destro/centrale sulla barra delle applicazioni. Una finestra il cui programma non si riesce a identificare è trattata come una shell. È un elenco di programmi noti. Il lavoro in shell appartiene al mondo parallelo; solo tu puoi togliere la regola con `ARMS_ALLOW_HOST_SHELL=1` (pericoloso; mostrato nella finestra di consenso).
- **Denylist dell'host.** Sul desktop reale `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` su desktop/barra delle applicazioni (ricontrollato poco prima dell'invio) e i comandi digitati di spegnimento/riavvio/disconnessione/blocco vengono rifiutati, anche se composti tasto per tasto (Maiusc, tastierino numerico, Backspace), scritti con trattini/virgolette Unicode o spezzati su più chiamate. È un'euristica: un'offuscazione determinata la aggira.
- **Euristica dei segreti.** Il testo che sembra una password, una chiave, un PIN o un codice monouso non viene digitato, nemmeno se composto con `press_keys` (euristica, non una garanzia). `ARMS_ALLOW_SECRETS=1` la disattiva.
- **Audit e limitazione della frequenza.** Log di audit di ogni azione; sull'host il testo digitato e i tasti premuti vengono salvati solo come lunghezza più impronta con chiave. Limitazione della frequenza (token bucket).
- **Agente guest.** Autenticazione con token, backoff per indirizzo, legame a una singola interfaccia, controlli contro il DNS rebinding e sull'origine del browser. Il testo proveniente dal mondo parallelo viene accorciato, ripulito dai caratteri di controllo e contrassegnato come non attendibile.
- **Cosa le protezioni non vedono** (SECURITY.md ha l'elenco completo): un menu contestuale di Esplora file («Apri con», «Esegui con PowerShell»), un doppio clic su uno script già presente sul disco, il trascinamento di un file su un interprete in Esplora file, app con funzioni di esecuzione proprie (Run/Tasks di un editor, macro), terminali incorporati in altre app, launcher non presenti nell'elenco. Un clic sul pulsante di riavvio/spegnimento di un'app («Riavvia ora» in Windows Update, installer, menu nella barra di sistema dei produttori) non viene intercettato e può riavviare l'host. Per questo il lavoro non attendibile appartiene al mondo parallelo.
- **Limiti.** Host e Sandbox solo su Windows. Windows Home non ha Windows Sandbox; usa una VM. Le euristiche (segreti, attività umana) riducono il rischio ma non lo eliminano. Un'esecuzione dal vivo in Windows Sandbox è stata effettuata (Windows 11 24H2, 2026-11-23/24); i dettagli sono in [README.md](README.md) (in inglese).

Dettagli e modello di minaccia: [SECURITY.md](SECURITY.md). Log di audit: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON Lines) oppure `ARMS_AUDIT_LOG`.

Documentazione completa: [README.md](README.md) (in inglese)
