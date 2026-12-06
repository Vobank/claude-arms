# claude-arms

[English](README.md) | [**Deutsch**](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Українська](README.uk.md)

**Website:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/de/index.html) — alle Vobank-Plugins für Claude Code an einem Ort

**Hände und Augen für Claude Code unter Windows.** Ein MCP-Server (Claude-Code-Plugin `arms`), der Claude Screenshots, Maus, Tastatur und Fenstersteuerung gibt. Standardmäßig arbeitet Claude in einer **Parallelwelt**, einem separaten Wegwerf-Windows-Desktop, sodass du deine eigene Maus und Tastatur weiter benutzen kannst. Reine Python-3.9+-Standardbibliothek, keine Abhängigkeiten.

> **Bedrohungsmodell in Kürze.** Host-Steuerung - Claude auf deinem echten Desktop - ist standardmäßig aus. Sobald du sie erlaubst, kann Claude dort tun, was du mit Maus und Tastatur tun könntest. Die Host-Schutzmaßnahmen (Shells tabu, keine Skript-Dateinamen, Regeln für Launcher / Taskleiste, die Denylist fürs Herunterfahren, der Notausschalter) verhindern **versehentlichen Schaden und offensichtliche Fehler des Modells** - Tippen in eine Shell, ein Skript speichern und starten, Power-Tasten und getippte Power-Befehle -, nicht einen entschlossenen Angreifer, der das Modell durch viele gewöhnliche UI-Schritte lenkt. Für nicht vertrauenswürdige Aufgaben oder Inhalte die Parallelwelt (Windows Sandbox / eine VM) nutzen: Sie ist die echte Isolationsgrenze. Details und die ehrliche Liste dessen, was die Schutzmaßnahmen nicht sehen: [SECURITY.md](SECURITY.md).

## Warum eine Parallelwelt

Die meisten Desktop-Steuerungstools bedienen deinen echten Desktop: Während das Modell klickt, kannst du die Maus nicht anfassen, und ein falscher Klick trifft deine echten Dateien und Konten. claude-arms schickt Aktionen stattdessen an Windows Sandbox (ein frischer Desktop, der beim Schließen verworfen wird) oder an eine VM. Du arbeitest weiter; Claude nutzt seinen eigenen Bildschirm. Der echte Desktop («Host») steht nur zur Verfügung, wenn du ihn ausdrücklich freigibst.

## Installation

Als Plugin:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Aus einem Klon:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Benötigt Python 3.9+. Unter Windows probiert der Launcher zuerst `py -3`, dann `python`; anderswo probiert `launcher/claude-arms` `python3`, dann `python`. Nichts per pip zu installieren.

## Einrichtung der Parallelwelt

### Windows Sandbox (empfohlen)

Benötigt Windows 10/11 **Pro, Enterprise oder Education** (nicht Home) und aktivierte CPU-Virtualisierung im BIOS/UEFI. Einmalige Einrichtung als Administrator:
1. PowerShell als Administrator öffnen.
2. Ausführen: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Neu starten.

Danach Claude bitten, den Computer zu benutzen; er ruft `world_start` auf (30-90 s). Das Host-Python muss eine normale Installation sein (python.org-Installer), nicht die aus dem Microsoft Store: Die Sandbox bindet deinen Python-Ordner schreibgeschützt ein.

### Stattdessen eine VM oder ein anderer PC

Starte den Guest-Agent in der Windows-VM (Hyper-V, VirtualBox, anderer Rechner) und richte den Host darauf aus:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(den Ordner `claude_arms` dorthin kopieren; die Standardbibliothek genügt). Lege die Token-Datei unter `%LOCALAPPDATA%` ab (dort kann nur dein Konto sie lesen; unter Linux/macOS wird sie mit Modus 0600 angelegt), niemals in einem freigegebenen Ordner wie `C:\`. Enthält die Datei schon ein Token, verwendet der Agent es weiter; lösche die Datei, um ein neues zu erhalten. Der Agent gibt eine deutliche Warnung aus, wenn er auf einer nicht privaten Adresse lauschen würde. Dann, in der Umgebung, die Claude Code startet:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

Das Token hat 32-512 Zeichen aus Buchstaben, Ziffern und `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` muss ein absoluter Pfad auf einem lokalen Laufwerk sein und nur das Token enthalten; alles andere wird mit einem Fehler abgelehnt und nie gesendet. `ARMS_WORLD_URL` muss die IP-Adresse der anderen Maschine in einem privaten Netz sein (`10.x`, `172.16-31.x`, `192.168.x` oder IPv6 `fc00::/7`). Hostnamen, Loopback (`127.x`, `::1`, `localhost`), die eigenen Adressen dieses PCs und Link-Local-Adressen (`169.254.x`, `fe80::`) werden abgelehnt, weil eine «Welt» auf diesem PC ohne den Zustimmungsdialog dein echter Desktop wäre. Auch eine öffentliche Adresse wird abgelehnt, weil das Token dorthin gesendet wird, es sei denn, du setzt zusätzlich `ARMS_WORLD_ALLOW_PUBLIC=1` (gefährlich: Token und jeder Screenshot laufen dann durch Netze, die du nicht kontrollierst).

### Der echte Desktop (Opt-in)

Setze **beide** Variablen `ARMS_ALLOW_HOST=1` und `ARMS_TARGET=host` in der Umgebung, die Claude Code startet, und starte es dann (neu). Das Modell kann zur Laufzeit nicht auf deinen echten Desktop wechseln: `set_target host` funktioniert nur in einem so gestarteten Server; in jedem anderen antwortet es, dass der Benutzer mit diesen Einstellungen neu starten muss.

Diese Variablen machen Host-Steuerung nur *möglich*, die `.claude/settings.json` eines geklonten Projekts könnte sie ebenfalls setzen. Beim ersten tatsächlichen Host-Zugriff fragt dich ein Windows-Fenster (immer im Vordergrund), ob Claude deine echte Maus und Tastatur steuern darf; es zeigt den Projektordner, wie du es mit deinen tatsächlichen Einstellungen stoppst, und einen WARNUNGS-Block, der jede Einstellung auflistet, die den Schutz schwächt (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, ein nicht standardmäßiger `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, ein erhöhtes Ratenlimit, `ARMS_CONSENT_IDLE_MINUTES` über 30, `ARMS_AUDIT_SCREENSHOTS=1` mit dem Zielordner der Screenshots, `ARMS_AUTO_SCREENSHOT=0`). Nur ein Mausklick auf **Allow** aktiviert die Steuerung, bis der MCP-Server endet, du den Bildschirm sperrst oder den Benutzer wechselst, eine UAC-Abfrage auf den sicheren Desktop umschaltet oder Claude deinen Desktop 30 Minuten lang nicht benutzt hat (`ARMS_CONSENT_IDLE_MINUTES`); danach wirst du beim nächsten Host-Aufruf erneut gefragt (nie bei gesperrtem Bildschirm). Allow hat keine Tastenkombination, die Tastatur kann es gar nicht betätigen, und es ist erst etwa 1,5 s nach Aktivierung des Fensters anklickbar, sodass weder eine gerade getippte Taste noch ein verirrter Klick es beantworten kann. **Deny**, Esc, Schließen des Fensters oder keine Antwort innerhalb von 2 Minuten halten Claude für den Rest der Sitzung in der Parallelwelt; ebenso eine Sitzung ohne interaktiven Desktop (gesperrter Bildschirm, Dienst). Keine Einstellung überspringt das Fenster, und nichts in claude-arms beantwortet es. Nur ein Klick zählt, den Windows als von einer echten Maus stammend meldet; per Software eingespeiste Klicks (`SendInput`, Fensternachrichten, UI Automation) werden ignoriert. Ehrliche Grenze: Ein Programm mit Administratorrechten (z. B. ein virtueller Eingabetreiber) könnte einen Hardware-Klick dennoch vortäuschen, und ein Modell mit Shell-Tool hat andere Wege zu deinem Desktop (siehe SECURITY.md).

## Werkzeuge

| Werkzeug | Was es tut |
|---|---|
| `screenshot` | PNG des Zielbildschirms (lange Seite <= `ARMS_MAX_SIDE`); optional `monitor` und Zoom-`region` |
| `click` | Klick bei x,y (Taste, Doppelklick, Modifikatoren) |
| `move` | Maus bewegen (Hover) |
| `drag` | Drücken, ziehen, loslassen |
| `scroll` | Mausrad hoch/runter/links/rechts |
| `type_text` | Text tippen (jede Sprache); lehnt geheimnisartigen Text ab |
| `press_keys` | Taste oder Kombination, z. B. `ctrl+s`, oder eine Folge |
| `list_windows` | Top-Level-Fenster mit Titel, Prozess, Zustand, Rechteck |
| `focus_window` | Fenster nach Titel/Prozess nach vorn holen, verifiziert |
| `list_elements`, `click_element` | UI-Elemente eines Fensters (Windows UI Automation: Name, Typ, Rechteck) auflisten und per Name/Typ/Automation-ID anklicken, über dieselben Prüfungen wie `click` |
| `wait` | Auf die Oberfläche warten, dann Screenshot |
| `world_status` | Zustand der Welt und des aktiven Ziels |
| `world_start` | Parallelwelt starten und als Ziel setzen |
| `world_stop` | Welt schließen (eine Sandbox wird verworfen) |
| `set_target` | `world` oder `host` (host nur in einem mit `ARMS_ALLOW_HOST=1` und `ARMS_TARGET=host` gestarteten Server, nach deinem Klick auf Allow im Dialog) |

Aktionen liefern standardmäßig einen frischen Screenshot (`ARMS_AUTO_SCREENSHOT`). Koordinaten beziehen sich auf den letzten Screenshot.

## Konfiguration

Umgebungsvariablen, gelesen beim Start des MCP-Servers. Werte außerhalb des Bereichs werden begrenzt.

| Variable | Standard | Bedeutung |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Echten Desktop erlauben (braucht auch `ARMS_TARGET=host` und dein Allow im Dialog) |
| `ARMS_TARGET` | `world` | Anfangsziel; `host` zusammen mit `ARMS_ALLOW_HOST=1` aktiviert den echten Desktop |
| `ARMS_MAX_SIDE` | `1280` | Lange Seite des Screenshots in px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Jeder Aktion einen Screenshot anhängen |
| `ARMS_SETTLE_MS` | `400` | Wartezeit nach einer Aktion vor dem Screenshot, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Cursor in Screenshots zeichnen |
| `ARMS_RATE_LIMIT` | `120` | Aktionen pro Minute (1-6000) |
| `ARMS_RATE_BURST` | `20` | Burst-Größe (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Jede Ecke jedes Bildschirms stoppt die Host-Steuerung |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Tastenkombination, die die Host-Steuerung stoppt (nicht abschaltbar: ein leerer oder ungültiger Wert fällt mit Warnung auf `ctrl+alt+f12` zurück) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Host-Aktionen stoppen/verweigern, wenn ein Mensch den PC benutzt |
| `ARMS_ALLOW_SECRETS` | `0` | `type_text` erlauben, geheimnisartigen Text zu tippen |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Gefährlich.** Erlaubt Tastatureingaben und Klicks in Befehls-Shells, Terminals und Launcher auf dem echten Desktop, in Adressleisten und auf Skript-Dateinamen (nur die Denylist bleibt im Weg); im Zustimmungsfenster aufgeführt |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | Die Host-Erlaubnis verfällt nach so vielen Minuten ohne Host-Nutzung (1-1440); bei der nächsten Nutzung wird erneut gefragt |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Zustandsordner (Welt-Dateien, Audit-Log); absoluter lokaler Pfad, nicht in einem Autostart-Ordner |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Pfad des Audit-Logs; absoluter lokaler Pfad mit Endung `.jsonl`, nicht in einem Autostart-Ordner |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Screenshots zusätzlich neben dem Log speichern |
| `ARMS_WORLD_URL` | - | URL des Guest-Agents (VM-Modus): nur IP im privaten Netz; Hostnamen, Loopback, Link-Local, öffentliche und die eigenen Adressen dieses PCs werden abgelehnt |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Gefährlich.** Erlaubt eine öffentliche (nicht private) Adresse für `ARMS_WORLD_URL`; das Token wird dorthin gesendet |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Token des Guest-Agents oder der absolute Pfad einer Datei, die nur das Token enthält |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Sekunden, die auf die Welt gewartet wird (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Sandbox-Speicher in MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | vGPU in der Sandbox aktivieren |
| `ARMS_GUEST_PORT` | `47801` | Port des Guest-Agents (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | Interface-IP, an die der Guest-Agent bindet |

## Sicherheit

- **Welt vs. Host.** Standardmäßig die Parallelwelt. Der echte Desktop erfordert `ARMS_ALLOW_HOST=1` und `ARMS_TARGET=host`, von dir vor dem Serverstart gesetzt, **und** deinen Mausklick auf Allow in einem nativen Bestätigungsfenster bei der ersten Nutzung. Das Modell kann nicht dorthin wechseln. Ehrliche Grenze: Ein Modell, das zusätzlich eine Shell hat (das Bash-Tool von Claude Code), kann deinen Desktop auf anderen Wegen erreichen; der Dialog schützt den arms-Pfad vor versehentlicher oder eingeschleuster Eskalation und vor Einstellungen, die mit einem Repository mitkommen.
- **Zustimmungsfenster.** Immer im Vordergrund; zeigt den Projektordner, wie man mit den tatsächlichen Einstellungen stoppt, und einen WARNUNGS-Block für jede Einstellung, die den Schutz schwächt. Nur ein Mausklick auf Allow aktiviert die Host-Steuerung; sie verfällt, wenn der MCP-Server endet, bei Sperren des Bildschirms oder Benutzerwechsel, beim Wechsel auf den sicheren Desktop (UAC) oder nach Leerlauf (30 Minuten, `ARMS_CONSENT_IDLE_MINUTES`); beim nächsten Host-Aufruf wird erneut gefragt. Keine Tastenkombination, die Tastatur kann es nicht betätigen, und es ist erst etwa 1,5 s nach Aktivierung des Fensters anklickbar. Deny, Esc, Fenster schließen, 2 Minuten ohne Antwort oder eine Sitzung ohne interaktiven Desktop halten Claude für den Rest der Sitzung in der Parallelwelt. Keine Einstellung überspringt das Fenster, und nichts in claude-arms beantwortet es.
- **Notausschalter (Fail-safe).** Die Maus in einer beliebigen Ecke eines beliebigen Bildschirms oder `ctrl+alt+f12` stoppt die Host-Steuerung, bis der MCP-Server neu startet. Er wird auch zwischen Eingabeblöcken geprüft, sodass ein langes `type_text` mittendrin stoppt; solange er ausgelöst ist, wird jeder Host-Aufruf (auch Screenshots, einschließlich dem nach einer Aktion) abgelehnt.
- **Dem Menschen den Vorrang lassen.** Deine eigene Eingabe lässt die nächste Host-Aktion ablehnen und stoppt eine laufende (stichprobenartig; siehe SECURITY.md). Der Wechsel in die Welt und zurück vergisst deine Eingabe in der Zwischenzeit nicht, und Claude muss vor dem Handeln einen frischen Host-Screenshot machen.
- **Host-Shells sind tabu (die primäre Host-Regel).** Auf dem echten Desktop gehen weder Tastatureingaben noch Klicks in Befehls-Shells, Terminals oder Launcher (cmd, PowerShell, Windows Terminal, bash/WSL, Ausführen-Dialog, Task-Manager, Start/Suche, PowerToys Run und Ähnliches) und nicht in Adressleisten (Datei-Explorer, Öffnen-/Speichern-Dialoge); auch die Maus nicht: Klicks und Drags auf diesen Fenstern werden abgelehnt. In Speichern-Dialoge, Umbenennen-Felder oder die Dateiliste des Explorers darf kein Dateiname mit Skript- oder ausführbarer Endung getippt werden (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` und weitere): schreiben, dann starten ist gesperrt. `win+r` wird abgelehnt; Tasten, die Start öffnen oder Fenster wechseln (`win...`, `alt+tab`), müssen die letzte Taste eines Aufrufs sein, und vor dem nächsten Tastaturaufruf ist ein frischer Screenshot nötig, auch nach einem Klick auf Taskleiste oder Desktop; keine Rechts-/Mittelklicks auf die Taskleiste. Ein Fenster, dessen Programm sich nicht identifizieren lässt, gilt als Shell. Das ist eine Liste bekannter Programme. Shell-Arbeit gehört in die Parallelwelt; nur du kannst die Regel mit `ARMS_ALLOW_HOST_SHELL=1` aufheben (gefährlich; im Zustimmungsfenster angezeigt).
- **Host-Denylist.** Auf dem echten Desktop werden `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` auf Desktop/Taskleiste (kurz vor dem Senden erneut geprüft) und getippte Befehle zum Herunterfahren/Neustarten/Abmelden/Sperren abgelehnt, auch wenn sie Taste für Taste buchstabiert (Shift, Ziffernblock, Rücktaste), mit Unicode-Strichen/Anführungszeichen geschrieben oder auf mehrere Aufrufe verteilt werden. Es ist eine Heuristik: Entschlossene Verschleierung kommt daran vorbei.
- **Geheimnis-Heuristik.** Text, der wie ein Passwort, Schlüssel, eine PIN oder ein Einmalcode aussieht, wird nicht getippt, auch nicht, wenn er mit `press_keys` buchstabiert wird (Heuristik, keine Garantie). `ARMS_ALLOW_SECRETS=1` schaltet sie ab.
- **Audit und Ratenbegrenzung.** Audit-Log jeder Aktion; auf dem Host werden getippter Text und gedrückte Tasten nur als Länge plus Fingerabdruck mit Schlüssel gespeichert. Ratenbegrenzung (Token-Bucket).
- **Guest-Agent.** Token-Authentifizierung, Backoff pro Adresse, Bindung an eine einzelne Schnittstelle, Prüfungen auf DNS-Rebinding und Browser-Origin. Text aus der Parallelwelt wird gekürzt, von Steuerzeichen befreit und als nicht vertrauenswürdig gekennzeichnet.
- **Was die Schutzmaßnahmen nicht sehen** (SECURITY.md hat die vollständige Liste): ein Explorer-Kontextmenü («Öffnen mit», «Mit PowerShell ausführen»), ein Doppelklick auf ein Skript, das schon auf der Platte liegt, das Ziehen einer Datei auf einen Interpreter im Explorer, Apps mit eigenen Ausführungsfunktionen (Run/Tasks eines Editors, Makros), in andere Apps eingebettete Terminals, Launcher, die nicht auf der Liste stehen. Ein Klick auf die eigene Neustart-/Herunterfahren-Schaltfläche einer App («Jetzt neu starten» in Windows Update, Installer, Tray-Menüs von Herstellern) wird nicht abgefangen und kann den Host neu starten. Deshalb gehört nicht vertrauenswürdige Arbeit in die Parallelwelt.
- **Grenzen.** Host und Sandbox nur unter Windows. Windows Home hat keine Windows Sandbox; nutze eine VM. Heuristiken (Geheimnisse, menschliche Aktivität) senken das Risiko, beseitigen es aber nicht. Ein Live-Lauf der Sandbox steht noch aus.

Details und Bedrohungsmodell: [SECURITY.md](SECURITY.md). Audit-Log: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON Lines) oder `ARMS_AUDIT_LOG`.

Vollständige Dokumentation: [README.md](README.md) (Englisch)
