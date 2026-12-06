# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md) | [**Polski**](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Українська](README.uk.md)

**Strona:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/pl/index.html) — wszystkie wtyczki Vobank dla Claude Code w jednym miejscu

**Ręce i oczy dla Claude Code w Windows.** Serwer MCP (wtyczka Claude Code `arms`), który daje Claude zrzuty ekranu, mysz, klawiaturę i sterowanie oknami. Domyślnie Claude pracuje w **równoległym świecie**, czyli osobnym, jednorazowym pulpicie Windows, więc nadal korzystasz z własnej myszy i klawiatury. Czysta biblioteka standardowa Pythona 3.9+, bez zależności.

> **Model zagrożeń w skrócie.** Kontrola hosta - Claude na twoim prawdziwym pulpicie - jest domyślnie wyłączona. Gdy ją zezwolisz, Claude może tam robić to, co ty mógłbyś robić myszą i klawiaturą. Zabezpieczenia hosta (powłoki zakazane, brak nazw plików skryptów, reguły dla programów uruchamiających / paska zadań, lista zakazanych poleceń wyłączania, wyłącznik awaryjny) powstrzymują **przypadkowe szkody i oczywiste błędy modelu** - pisanie w powłoce, zapisanie skryptu i jego uruchomienie, klawisze zasilania i wpisane polecenia zasilania -, a nie zdeterminowanego przeciwnika, który prowadzi model przez wiele zwykłych kroków interfejsu. Do niezaufanych zadań lub treści używaj świata równoległego (Windows Sandbox / maszyny wirtualnej): to prawdziwa granica izolacji. Szczegóły i uczciwa lista tego, czego zabezpieczenia nie widzą: [SECURITY.md](SECURITY.md).

## Po co równoległy świat

Większość narzędzi do sterowania pulpitem obsługuje twój prawdziwy pulpit: gdy model klika, nie możesz ruszyć myszą, a błędne kliknięcie trafia w twoje prawdziwe pliki i konta. claude-arms wysyła akcje do Windows Sandbox (świeży pulpit wyrzucany po zamknięciu) albo do maszyny wirtualnej. Ty pracujesz dalej, a Claude używa własnego ekranu. Prawdziwy pulpit («host») jest dostępny tylko wtedy, gdy sam go włączysz.

## Instalacja

Jako wtyczka:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Z klonu:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Wymaga Pythona 3.9+. W Windows launcher próbuje najpierw `py -3`, potem `python`; gdzie indziej `launcher/claude-arms` próbuje `python3`, potem `python`. Nic do instalowania przez pip.

## Konfiguracja równoległego świata

### Windows Sandbox (zalecane)

Wymaga Windows 10/11 **Pro, Enterprise lub Education** (nie Home) oraz włączonej wirtualizacji procesora w BIOS/UEFI. Jednorazowa konfiguracja jako administrator:
1. Otwórz PowerShell jako administrator.
2. Uruchom: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Uruchom ponownie komputer.

Potem poproś Claude o użycie komputera; wywoła `world_start` (30-90 s). Python na hoście musi być zwykłą instalacją (instalator z python.org), a nie wersją z Microsoft Store: sandbox mapuje twój folder Pythona tylko do odczytu.

### Zamiast tego maszyna wirtualna lub inny komputer

Uruchom agenta gościa wewnątrz maszyny wirtualnej Windows (Hyper-V, VirtualBox, inny komputer) i wskaż go hostowi:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(skopiuj tam folder `claude_arms`; wystarczy biblioteka standardowa). Trzymaj plik tokenu w `%LOCALAPPDATA%` (tylko twoje konto może go tam czytać; w Linux/macOS jest tworzony z trybem 0600), nigdy we współdzielonym folderze takim jak `C:\`. Jeśli plik już zawiera token, agent używa go ponownie; usuń plik, aby dostać nowy. Agent wypisuje głośne ostrzeżenie, jeśli miałby nasłuchiwać na adresie nieprywatnym. Następnie, w środowisku uruchamiającym Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

Token ma 32-512 znaków: litery, cyfry i `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` musi być ścieżką bezwzględną na dysku lokalnym i zawierać wyłącznie token; wszystko inne jest odrzucane z błędem i nigdy nie jest wysyłane. `ARMS_WORLD_URL` musi być adresem IP drugiej maszyny w sieci prywatnej (`10.x`, `172.16-31.x`, `192.168.x` lub IPv6 `fc00::/7`). Nazwy hostów, pętla zwrotna (`127.x`, `::1`, `localhost`), własne adresy tego komputera i adresy link-local (`169.254.x`, `fe80::`) są odrzucane, bo «świat» na tym komputerze byłby twoim prawdziwym pulpitem bez okna zgody. Adres publiczny też jest odrzucany, ponieważ token jest tam wysyłany, chyba że dodatkowo ustawisz `ARMS_WORLD_ALLOW_PUBLIC=1` (niebezpieczne: token i każdy zrzut ekranu przechodzą przez sieci, których nie kontrolujesz).

### Prawdziwy pulpit (opt-in)

Ustaw **obie** zmienne, `ARMS_ALLOW_HOST=1` i `ARMS_TARGET=host`, w środowisku uruchamiającym Claude Code, a następnie uruchom go (lub zrestartuj). Model nie może przełączyć się na twój prawdziwy pulpit w trakcie działania: `set_target host` działa tylko na serwerze uruchomionym w ten sposób; na każdym innym odpowiada, że użytkownik musi zrestartować z tymi ustawieniami.

Te zmienne tylko *umożliwiają* kontrolę hosta - ustawić je może też `.claude/settings.json` sklonowanego projektu. Gdy Claude faktycznie użyje hosta po raz pierwszy, okno Windows (zawsze na wierzchu) pyta, czy Claude może sterować twoją prawdziwą myszą i klawiaturą; pokazuje folder projektu, jak to zatrzymać przy twoich rzeczywistych ustawieniach oraz blok OSTRZEŻENIA z każdym ustawieniem osłabiającym zabezpieczenia (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, niedomyślny `ARMS_FAILSAFE_HOTKEY`, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, podniesiony limit szybkości, `ARMS_CONSENT_IDLE_MINUTES` powyżej 30, `ARMS_AUDIT_SCREENSHOTS=1` wraz z folderem, do którego trafiają zrzuty, `ARMS_AUTO_SCREENSHOT=0`). Tylko kliknięcie myszą w **Allow** to włącza - aż serwer MCP się zatrzyma, zablokujesz ekran lub przełączysz użytkownika, monit UAC przełączy na bezpieczny pulpit albo Claude nie użyje twojego pulpitu przez 30 minut (`ARMS_CONSENT_IDLE_MINUTES`); potem zostaniesz zapytany ponownie przy następnym wywołaniu hosta (nigdy przy zablokowanym ekranie). Allow nie ma skrótu klawiszowego, klawiatura w ogóle nie może go nacisnąć, a staje się klikalny dopiero ok. 1,5 s po uaktywnieniu okna, więc wpisywany właśnie klawisz ani przypadkowe kliknięcie nie mogą na nie odpowiedzieć. **Deny**, Esc, zamknięcie okna lub brak odpowiedzi w ciągu 2 minut zostawiają Claude'a w świecie równoległym do końca sesji; tak samo sesja bez interaktywnego pulpitu (zablokowany ekran, usługa). Żadne ustawienie nie pomija okna i nic w claude-arms na nie nie odpowiada. Liczy się tylko kliknięcie, które Windows zgłasza jako pochodzące z prawdziwej myszy: kliknięcia wstrzyknięte programowo (`SendInput`, komunikaty okien, UI Automation) są ignorowane. Uczciwe ograniczenie: program z uprawnieniami administratora (np. wirtualny sterownik wejścia) mógłby nadal sfałszować sprzętowe kliknięcie, a model z narzędziem powłoki ma inne drogi do twojego pulpitu (zob. SECURITY.md).

## Narzędzia

| Narzędzie | Co robi |
|---|---|
| `screenshot` | PNG docelowego ekranu (dłuższy bok <= `ARMS_MAX_SIDE`); opcjonalnie `monitor` i `region` powiększenia |
| `click` | Kliknięcie w x,y (przycisk, podwójne, modyfikatory) |
| `move` | Przesunięcie myszy (hover) |
| `drag` | Wciśnij, przeciągnij, puść |
| `scroll` | Kółko myszy w górę/dół/lewo/prawo |
| `type_text` | Wpisuje tekst (dowolny język); odrzuca tekst wyglądający na sekret |
| `press_keys` | Klawisz lub kombinacja, np. `ctrl+s`, albo sekwencja |
| `list_windows` | Okna najwyższego poziomu z tytułem, procesem, stanem, rect |
| `focus_window` | Wysuwa okno na wierzch według tytułu/procesu, z weryfikacją |
| `list_elements`, `click_element` | Lista elementów interfejsu okna (Windows UI Automation: nazwa, typ, prostokąt) i kliknięcie jednego z nich po nazwie/typie/automation id, z tymi samymi kontrolami co `click` |
| `wait` | Czeka na interfejs, potem zrzut ekranu |
| `world_status` | Stan świata i aktywnego celu |
| `world_start` | Uruchamia równoległy świat i ustawia go jako cel |
| `world_stop` | Zamyka świat (sandbox jest odrzucany) |
| `set_target` | `world` lub `host` (host tylko na serwerze uruchomionym z `ARMS_ALLOW_HOST=1` i `ARMS_TARGET=host`, po twoim kliknięciu Allow w oknie) |

Akcje domyślnie zwracają świeży zrzut ekranu (`ARMS_AUTO_SCREENSHOT`). Współrzędne odnoszą się do ostatniego zrzutu.

## Konfiguracja

Zmienne środowiskowe, odczytywane przy starcie serwera MCP. Liczby spoza zakresu są ograniczane do granic.

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Zezwala na prawdziwy pulpit (wymaga też `ARMS_TARGET=host` i twojego Allow w oknie) |
| `ARMS_TARGET` | `world` | Cel początkowy; `host` razem z `ARMS_ALLOW_HOST=1` włącza prawdziwy pulpit |
| `ARMS_MAX_SIDE` | `1280` | Dłuższy bok zrzutu w px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Dołącza zrzut ekranu do każdej akcji |
| `ARMS_SETTLE_MS` | `400` | Oczekiwanie po akcji przed zrzutem, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Rysuje kursor na zrzutach |
| `ARMS_RATE_LIMIT` | `120` | Akcji na minutę (1-6000) |
| `ARMS_RATE_BURST` | `20` | Rozmiar serii (burst) (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Dowolny róg dowolnego ekranu zatrzymuje sterowanie hostem |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Skrót zatrzymujący sterowanie hostem (nie da się wyłączyć: pusta lub błędna wartość wraca z ostrzeżeniem do `ctrl+alt+f12`) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Zatrzymuje/odrzuca akcje na hoście, gdy człowiek używa komputera |
| `ARMS_ALLOW_SECRETS` | `0` | Pozwala `type_text` wpisywać tekst wyglądający na sekret |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Niebezpieczne.** Pozwala na wpisywanie z klawiatury i kliknięcia w powłokach poleceń, terminalach i programach uruchamiających na prawdziwym pulpicie, paskach adresu i nazwach plików skryptów (na drodze zostaje tylko lista zakazanych poleceń); wymienione w oknie zgody |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | Zgoda na host wygasa po tylu minutach bez użycia hosta (1-1440); przy następnym użyciu pytanie powtórzone |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Folder stanu (pliki świata, dziennik audytu); bezwzględna ścieżka lokalna, nie w folderze Autostartu |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Ścieżka dziennika audytu; bezwzględna ścieżka lokalna kończąca się na `.jsonl`, nie w folderze Autostartu |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Zapisuje też zrzuty ekranu obok dziennika |
| `ARMS_WORLD_URL` | - | URL agenta gościa (tryb VM): tylko IP z sieci prywatnej; nazwy hostów, pętla zwrotna, link-local, publiczne i własne adresy tego komputera są odrzucane |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Niebezpieczne.** Zezwala na adres publiczny (nieprywatny) w `ARMS_WORLD_URL`; token jest tam wysyłany |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Token agenta gościa albo bezwzględna ścieżka pliku zawierającego wyłącznie token |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Sekundy oczekiwania na świat (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Pamięć sandboxa, MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Włącza vGPU w sandboxie |
| `ARMS_GUEST_PORT` | `47801` | Port agenta gościa (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | IP interfejsu, do którego wiąże się agent gościa |

## Bezpieczeństwo

- **Świat a host.** Domyślnie równoległy świat. Prawdziwy pulpit wymaga `ARMS_ALLOW_HOST=1` i `ARMS_TARGET=host` ustawionych przez ciebie przed startem serwera **oraz** twojego kliknięcia myszą w Allow w natywnym oknie potwierdzenia przy pierwszym użyciu. Model nie może się na niego przełączyć. Uczciwe ograniczenie: model, który ma też powłokę (narzędzie Bash w Claude Code), może dotrzeć do twojego pulpitu innymi drogami; okno chroni ścieżkę arms przed przypadkową lub wstrzykniętą eskalacją i przed ustawieniami dołączonymi do repozytorium.
- **Okno zgody.** Zawsze na wierzchu; pokazuje folder projektu, jak zatrzymać przy rzeczywistych ustawieniach oraz blok OSTRZEŻENIA dla każdego ustawienia osłabiającego zabezpieczenia. Tylko kliknięcie myszą w Allow włącza kontrolę hosta; wygasa, gdy serwer MCP się zatrzyma, przy zablokowaniu ekranu lub zmianie użytkownika, przy przejściu na bezpieczny pulpit (UAC) lub po bezczynności (30 minut, `ARMS_CONSENT_IDLE_MINUTES`); przy następnym wywołaniu hosta pytanie wraca. Brak skrótu klawiszowego, klawiatura nie może go nacisnąć, a staje się klikalny dopiero ok. 1,5 s po uaktywnieniu okna. Deny, Esc, zamknięcie okna, 2 minuty bez odpowiedzi lub sesja bez interaktywnego pulpitu zostawiają Claude'a w świecie równoległym do końca sesji. Żadne ustawienie nie pomija okna i nic w claude-arms na nie nie odpowiada.
- **Wyłącznik awaryjny (fail-safe).** Mysz w dowolnym rogu dowolnego ekranu albo `ctrl+alt+f12` zatrzymuje sterowanie hostem do restartu serwera MCP. Jest sprawdzany także między partiami wejścia, więc długie `type_text` zatrzymuje się w połowie; gdy zadziała, każde wywołanie hosta (także zrzuty ekranu, w tym ten po akcji) jest odrzucane.
- **Ustępowanie człowiekowi.** Twoje własne wejście powoduje odrzucenie następnej akcji na hoście i zatrzymanie trwającej (próbkowanie; zob. SECURITY.md). Przełączenie na świat i z powrotem nie zapomina twojego wejścia w międzyczasie, a Claude musi zrobić świeży zrzut hosta, zanim zadziała.
- **Powłoki hosta są zakazane (główna reguła hosta).** Na prawdziwym pulpicie żadne wpisywanie z klawiatury ani kliknięcia nie trafiają do powłok poleceń, terminali ani programów uruchamiających (cmd, PowerShell, Windows Terminal, bash/WSL, okno Uruchom, Menedżer zadań, Start/wyszukiwanie, PowerToys Run i podobne) ani do pasków adresu (Eksplorator plików, okna Otwórz / Zapisz jako); myszą też nie: kliknięcia i przeciągnięcia na tych oknach są odrzucane. Do okna Zapisz, pola zmiany nazwy ani listy plików Eksploratora nie wolno wpisać nazwy pliku z rozszerzeniem skryptu lub pliku wykonywalnego (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` i inne): napisanie, a potem uruchomienie jest zablokowane. `win+r` jest odrzucane; klawisze otwierające Start lub przełączające okna (`win...`, `alt+tab`) muszą być ostatnim klawiszem wywołania, a przed następnym wywołaniem klawiatury potrzebny jest świeży zrzut ekranu, także po kliknięciu paska zadań lub pulpitu; brak kliknięć prawym / środkowym przyciskiem na pasku zadań. Okno, którego programu nie da się zidentyfikować, liczy się jako powłoka. To lista znanych programów. Pracę w powłoce wykonuj w świecie równoległym; tylko ty możesz zdjąć tę regułę, przez `ARMS_ALLOW_HOST_SHELL=1` (niebezpieczne; pokazane w oknie zgody).
- **Lista zakazów hosta.** Na prawdziwym pulpicie odrzucane są `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` na pulpicie/pasku zadań (sprawdzane ponownie tuż przed wysłaniem) oraz wpisywane polecenia zamknięcia/restartu/wylogowania/blokady, także literowane klawisz po klawiszu (shift, klawiatura numeryczna, backspace), zapisane unikodowymi myślnikami/cudzysłowami lub rozbite na kilka wywołań. To heurystyka: zdeterminowana obfuskacja ją obejdzie.
- **Heurystyka sekretów.** Tekst wyglądający na hasło, klucz, PIN lub kod jednorazowy nie jest wpisywany, także gdy jest literowany przez `press_keys` (heurystyka, nie gwarancja). `ARMS_ALLOW_SECRETS=1` ją wyłącza.
- **Audyt i ograniczanie tempa.** Dziennik audytu każdej akcji; na hoście wpisany tekst i naciśnięte klawisze są zapisywane tylko jako długość plus odcisk z kluczem. Ograniczenie tempa akcji (token bucket).
- **Agent gościa.** Uwierzytelnianie tokenem, narastające opóźnienia per adres, wiązanie z jednym interfejsem, kontrole DNS rebinding i origin przeglądarki. Tekst z równoległego świata jest ograniczany długością, pozbawiany znaków sterujących i oznaczany jako niezaufany.
- **Czego zabezpieczenia nie widzą** (pełna lista w SECURITY.md): menu kontekstowe Eksploratora («Otwórz za pomocą», «Uruchom za pomocą PowerShell»), dwukrotne kliknięcie skryptu już leżącego na dysku, przeciągnięcie pliku na interpreter w Eksploratorze, aplikacje z własnymi funkcjami uruchamiania (Run/Tasks edytora, makra), terminale wbudowane w inne aplikacje, programy uruchamiające spoza listy. Kliknięcie własnego przycisku ponownego uruchomienia lub wyłączenia w aplikacji („Uruchom ponownie teraz” w Windows Update, instalatory, menu w zasobniku producentów) nie jest przechwytywane i może zrestartować host. Dlatego niezaufana praca należy do świata równoległego.
- **Ograniczenia.** Host i sandbox tylko na Windows. Windows Home nie ma Windows Sandbox; użyj VM. Heurystyki (sekrety, aktywność człowieka) zmniejszają ryzyko, ale go nie eliminują. Rzeczywiste uruchomienie sandboxa nadal czeka na sprawdzenie.

Szczegóły i model zagrożeń: [SECURITY.md](SECURITY.md). Dziennik audytu: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines) lub `ARMS_AUDIT_LOG`.

Pełna dokumentacja: [README.md](README.md) (po angielsku)
