# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [**Français**](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Site web :** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/fr/index.html) — tous les plugins Vobank pour Claude Code au même endroit

**Des mains et des yeux pour Claude Code sous Windows.** Un serveur MCP (plugin Claude Code `arms`) qui donne à Claude des captures d'écran, la souris, le clavier et le contrôle des fenêtres. Par défaut, Claude travaille dans un **monde parallèle**, un bureau Windows distinct et jetable, afin que vous gardiez votre propre souris et votre clavier. Bibliothèque standard Python 3.9+ pure, aucune dépendance.

> **Modèle de menace en bref.** Le contrôle de l'hôte - Claude sur votre vrai bureau - est désactivé par défaut. Une fois que vous l'autorisez, Claude peut y faire ce que vous pourriez faire avec la souris et le clavier. Les garde-fous de l'hôte (shells interdits, pas de noms de fichier de script, règles sur les lanceurs / la barre des tâches, la liste de refus d'arrêt, le fail-safe) empêchent **les dégâts accidentels et les erreurs évidentes du modèle** - taper dans un shell, enregistrer un script puis le lancer, touches d'alimentation et commandes d'alimentation saisies -, pas un adversaire déterminé qui guiderait le modèle à travers de nombreuses étapes ordinaires de l'interface. Pour des tâches ou des contenus non fiables, utilisez le monde parallèle (Windows Sandbox / une VM) : c'est la véritable frontière d'isolation. Détails et liste honnête de ce que les garde-fous ne voient pas : [SECURITY.md](SECURITY.md).

## Pourquoi un monde parallèle

La plupart des outils de contrôle du bureau pilotent votre vrai bureau : pendant que le modèle clique, vous ne pouvez pas toucher à la souris, et un mauvais clic tombe sur vos vrais fichiers et comptes. claude-arms envoie les actions à Windows Sandbox (un bureau neuf, jeté à la fermeture) ou à une VM. Vous continuez à travailler ; Claude utilise son propre écran. Le vrai bureau (« host ») n'est disponible que si vous l'activez explicitement.

## Installation

Comme plugin :

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Depuis un clone :

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Nécessite Python 3.9+. Sous Windows, le lanceur essaie d'abord `py -3`, puis `python` ; ailleurs `launcher/claude-arms` essaie `python3`, puis `python`. Rien à installer avec pip.

## Mise en place du monde parallèle

### Windows Sandbox (recommandé)

Nécessite Windows 10/11 **Pro, Enterprise ou Education** (pas Home) et la virtualisation du processeur activée dans le BIOS/UEFI. Configuration unique, en administrateur :
1. Ouvrez PowerShell en tant qu'administrateur.
2. Exécutez : `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Redémarrez.

Demandez ensuite à Claude d'utiliser l'ordinateur ; il appelle `world_start` (30-90 s). Le Python de l'hôte doit être une installation classique (installateur python.org), pas celle du Microsoft Store : le sandbox mappe votre dossier Python en lecture seule.

### Une VM ou un autre PC à la place

Lancez l'agent invité dans la VM Windows (Hyper-V, VirtualBox, autre machine) et pointez l'hôte vers lui :

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(copiez-y le dossier `claude_arms` ; la bibliothèque standard suffit). Gardez le fichier de jeton sous `%LOCALAPPDATA%` (seul votre compte peut y lire ; sous Linux/macOS il est créé en mode 0600), jamais dans un dossier partagé comme `C:\`. Si le fichier contient déjà un jeton, l'agent le réutilise ; supprimez le fichier pour en obtenir un nouveau. L'agent affiche un avertissement bien visible s'il devait écouter sur une adresse non privée. Ensuite, dans l'environnement qui lance Claude Code :

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

Le jeton fait 32 à 512 caractères parmi lettres, chiffres et `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` doit être un chemin absolu sur un disque local et ne contenir que le jeton ; tout autre contenu est refusé avec une erreur et jamais envoyé. `ARMS_WORLD_URL` doit être l'adresse IP de l'autre machine sur un réseau privé (`10.x`, `172.16-31.x`, `192.168.x` ou IPv6 `fc00::/7`). Un nom d'hôte, le bouclage (`127.x`, `::1`, `localhost`), les adresses propres à ce PC et les adresses link-local (`169.254.x`, `fe80::`) sont refusés, car un « monde » sur ce PC serait votre vrai bureau sans la fenêtre de consentement. Une adresse publique est aussi refusée, puisque le jeton lui est envoyé, sauf si vous définissez en plus `ARMS_WORLD_ALLOW_PUBLIC=1` (dangereux : le jeton et chaque capture traversent des réseaux que vous ne contrôlez pas).

### Le vrai bureau (opt-in)

Définissez **les deux** variables `ARMS_ALLOW_HOST=1` et `ARMS_TARGET=host` dans l'environnement qui lance Claude Code, puis démarrez-le (ou redémarrez-le). Le modèle ne peut pas passer à votre vrai bureau en cours d'exécution : `set_target host` ne fonctionne que dans un serveur démarré ainsi ; dans tout autre, il répond que l'utilisateur doit redémarrer avec ces réglages.

Ces variables ne rendent le contrôle de l'hôte que *possible* : le `.claude/settings.json` d'un projet cloné pourrait aussi les définir. La première fois que Claude utilise réellement l'hôte, une fenêtre Windows (toujours au premier plan) vous demande si Claude peut contrôler votre vraie souris et votre vrai clavier ; elle affiche le dossier du projet, comment l'arrêter avec vos réglages réels et un bloc d'AVERTISSEMENT listant chaque réglage qui affaiblit les protections (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, un `ARMS_FAILSAFE_HOTKEY` non par défaut, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, une limite de débit relevée, `ARMS_CONSENT_IDLE_MINUTES` au-dessus de 30, `ARMS_AUDIT_SCREENSHOTS=1` avec le dossier où vont les captures, `ARMS_AUTO_SCREENSHOT=0`). Seul un clic de souris sur **Allow** l'active, jusqu'à l'arrêt du serveur MCP, au verrouillage de l'écran ou au changement d'utilisateur, au passage d'une invite UAC sur le bureau sécurisé, ou après 30 minutes sans que Claude utilise votre bureau (`ARMS_CONSENT_IDLE_MINUTES`) ; ensuite on vous redemande à l'appel suivant vers l'hôte (jamais pendant que l'écran est verrouillé). Allow n'a pas de raccourci clavier, le clavier ne peut pas du tout l'actionner, et il n'est cliquable qu'environ 1,5 s après l'activation de la fenêtre, de sorte qu'une touche en cours de frappe ou un clic parasite ne peuvent pas y répondre. **Deny**, Échap, la fermeture de la fenêtre ou l'absence de réponse en 2 minutes maintiennent Claude dans le monde parallèle pour le reste de la session ; de même pour une session sans bureau interactif (écran verrouillé, service). Aucun réglage ne contourne la fenêtre et rien dans claude-arms n'y répond. Seul compte un clic que Windows signale comme venant d'une vraie souris : les clics injectés par logiciel (`SendInput`, messages de fenêtre, UI Automation) sont ignorés. Limite honnête : un programme avec des droits d'administrateur (p. ex. un pilote d'entrée virtuel) pourrait quand même simuler un clic matériel, et un modèle disposant d'un outil shell a d'autres chemins vers votre bureau (voir SECURITY.md).

## Outils

| Outil | Ce qu'il fait |
|---|---|
| `screenshot` | PNG de l'écran cible (grand côté <= `ARMS_MAX_SIDE`) ; `monitor` et `region` de zoom facultatifs |
| `click` | Clic en x,y (bouton, double, modificateurs) |
| `move` | Déplacer la souris (survol) |
| `drag` | Appuyer, glisser, relâcher |
| `scroll` | Molette vers le haut/bas/gauche/droite |
| `type_text` | Saisir du texte (toute langue) ; refuse un texte ressemblant à un secret |
| `press_keys` | Touche ou combinaison, p. ex. `ctrl+s`, ou une séquence |
| `list_windows` | Fenêtres de premier niveau avec titre, processus, état, rect |
| `focus_window` | Amener une fenêtre au premier plan par titre/processus, avec vérification |
| `list_elements`, `click_element` | Lister les éléments d'interface d'une fenêtre (Windows UI Automation : nom, type, rectangle) et cliquer sur l'un d'eux par nom/type/automation id, avec les mêmes contrôles que `click` |
| `wait` | Attendre l'interface, puis capturer l'écran |
| `world_status` | État du monde et de la cible active |
| `world_start` | Démarrer le monde parallèle et le cibler |
| `world_stop` | Fermer le monde (un sandbox est jeté) |
| `set_target` | `world` ou `host` (host seulement dans un serveur démarré avec `ARMS_ALLOW_HOST=1` et `ARMS_TARGET=host`, après votre clic sur Allow dans la fenêtre) |

Les actions renvoient par défaut une capture fraîche (`ARMS_AUTO_SCREENSHOT`). Les coordonnées se rapportent à la dernière capture.

## Configuration

Variables d'environnement, lues au démarrage du serveur MCP. Les nombres hors plage sont ramenés dans la plage.

| Variable | Défaut | Signification |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Autorise le vrai bureau (exige aussi `ARMS_TARGET=host` et votre Allow dans la fenêtre) |
| `ARMS_TARGET` | `world` | Cible initiale ; `host` avec `ARMS_ALLOW_HOST=1` active le vrai bureau |
| `ARMS_MAX_SIDE` | `1280` | Grand côté de la capture en px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Joint une capture à chaque action |
| `ARMS_SETTLE_MS` | `400` | Attente après une action avant la capture, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Dessine le curseur dans les captures |
| `ARMS_RATE_LIMIT` | `120` | Actions par minute (1-6000) |
| `ARMS_RATE_BURST` | `20` | Taille de la rafale (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Un coin de n'importe quel écran arrête le contrôle de l'hôte |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Raccourci qui arrête le contrôle de l'hôte (ne peut pas être désactivé : une valeur vide ou invalide revient à `ctrl+alt+f12` avec un avertissement) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Arrête/refuse les actions sur l'hôte quand une personne utilise le PC |
| `ARMS_ALLOW_SECRETS` | `0` | Autorise `type_text` à saisir un texte ressemblant à un secret |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Dangereux.** Autorise la saisie clavier et les clics dans les shells de commandes, terminaux et lanceurs du vrai bureau, les barres d'adresse et les noms de fichier de script (seule la liste de refus reste en travers) ; listé dans la fenêtre de consentement |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | L'autorisation de l'hôte expire après ce nombre de minutes sans usage de l'hôte (1-1440) ; on la redemande à l'usage suivant |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Dossier d'état (fichiers du monde, journal d'audit) ; chemin local absolu, hors dossier de démarrage/autorun |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Chemin du journal d'audit ; chemin local absolu se terminant par `.jsonl`, hors dossier de démarrage/autorun |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Enregistre aussi les captures à côté du journal |
| `ARMS_WORLD_URL` | - | URL de l'agent invité (mode VM) : IP de réseau privé uniquement ; noms d'hôte, bouclage, link-local, publiques et adresses propres à ce PC sont refusés |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Dangereux.** Autorise une adresse publique (non privée) pour `ARMS_WORLD_URL` ; le jeton y est envoyé |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Jeton de l'agent invité, ou chemin absolu d'un fichier ne contenant que lui |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Secondes d'attente du monde (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Mémoire du sandbox, Mo (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Active le vGPU dans le sandbox |
| `ARMS_GUEST_PORT` | `47801` | Port de l'agent invité (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | IP de l'interface sur laquelle l'agent invité se lie |

## Sécurité

- **Monde ou hôte.** Monde parallèle par défaut. Le vrai bureau exige `ARMS_ALLOW_HOST=1` et `ARMS_TARGET=host` définis par vous avant le démarrage du serveur **et** votre clic de souris sur Allow dans une fenêtre de confirmation native à la première utilisation. Le modèle ne peut pas y basculer. Limite honnête : un modèle qui dispose aussi d'un shell (l'outil Bash de Claude Code) peut atteindre votre bureau par d'autres moyens ; la fenêtre protège la voie arms contre une escalade accidentelle ou injectée et contre des réglages venus avec un dépôt.
- **Fenêtre de consentement.** Toujours au premier plan ; affiche le dossier du projet, comment arrêter avec les réglages réels et un bloc d'AVERTISSEMENT pour chaque réglage qui affaiblit les protections. Seul un clic de souris sur Allow active le contrôle de l'hôte ; il expire à l'arrêt du serveur MCP, au verrouillage de l'écran ou au changement d'utilisateur, au passage sur le bureau sécurisé (UAC) ou après inactivité (30 minutes, `ARMS_CONSENT_IDLE_MINUTES`) ; on redemande à l'appel suivant vers l'hôte. Pas de raccourci clavier, le clavier ne peut pas l'actionner, et il n'est cliquable qu'environ 1,5 s après l'activation de la fenêtre. Deny, Échap, fermer la fenêtre, 2 minutes sans réponse ou une session sans bureau interactif maintiennent Claude dans le monde parallèle pour le reste de la session. Aucun réglage ne contourne la fenêtre et rien dans claude-arms n'y répond.
- **Coupe-circuit (fail-safe).** La souris dans un coin de n'importe quel écran, ou `ctrl+alt+f12`, arrête le contrôle de l'hôte jusqu'au redémarrage du serveur MCP. Il est aussi vérifié entre les lots d'entrée, donc un long `type_text` s'arrête en cours de route ; tant qu'il est déclenché, tout appel à l'hôte (captures comprises, y compris celle qui suit une action) est refusé.
- **Priorité à l'humain.** Votre propre saisie fait refuser la prochaine action sur l'hôte et arrête celle en cours (par échantillonnage ; voir SECURITY.md). Passer au monde puis revenir n'oublie pas votre saisie entre-temps, et Claude doit prendre une nouvelle capture de l'hôte avant d'agir.
- **Les shells de l'hôte sont interdits (la règle primaire de l'hôte).** Sur le vrai bureau, aucune saisie clavier ni aucun clic ne va vers les shells de commandes, terminaux ou lanceurs (cmd, PowerShell, Windows Terminal, bash/WSL, la boîte Exécuter, le Gestionnaire des tâches, Démarrer/recherche, PowerToys Run et similaires), ni vers les barres d'adresse (Explorateur de fichiers, boîtes Ouvrir / Enregistrer sous) ; la souris non plus : les clics et glisser-déposer sur ces fenêtres sont refusés. Aucun nom de fichier à extension de script ou exécutable ne peut être saisi dans une boîte Enregistrer, un champ de renommage ou la liste de fichiers de l'Explorateur (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` et d'autres) : écrire puis lancer est bloqué. `win+r` est refusé ; les touches qui ouvrent Démarrer ou changent de fenêtre (`win...`, `alt+tab`) doivent être la dernière touche d'un appel, et l'appel clavier suivant exige une nouvelle capture d'écran, y compris après un clic sur la barre des tâches ou le bureau ; pas de clic droit/milieu sur la barre des tâches. Une fenêtre dont le programme ne peut pas être identifié compte comme un shell. C'est une liste de programmes connus. Le travail en shell se fait dans le monde parallèle ; vous seul pouvez lever cette règle, avec `ARMS_ALLOW_HOST_SHELL=1` (dangereux ; affiché dans la fenêtre de consentement).
- **Liste de refus de l'hôte.** Sur le vrai bureau sont refusés `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` sur le bureau/la barre des tâches (revérifié juste avant l'envoi) et les commandes saisies d'arrêt/redémarrage/déconnexion/verrouillage, y compris épelées touche par touche (shift, pavé numérique, retour arrière), écrites avec des tirets/guillemets Unicode ou réparties sur plusieurs appels. C'est une heuristique : une obfuscation déterminée passe au travers.
- **Heuristique des secrets.** Un texte qui ressemble à un mot de passe, une clé, un PIN ou un code à usage unique n'est pas saisi, y compris épelé avec `press_keys` (heuristique, pas une garantie). `ARMS_ALLOW_SECRETS=1` la désactive.
- **Audit et limitation de débit.** Journal d'audit de chaque action ; sur l'hôte, le texte saisi et les touches pressées ne sont conservés que sous forme de longueur plus empreinte à clé. Limitation du débit d'actions (token bucket).
- **Agent invité.** Authentification par jeton, temporisation par adresse, liaison à une seule interface, contrôles anti DNS-rebinding et d'origine du navigateur. Le texte venant du monde parallèle est plafonné, débarrassé des caractères de contrôle et signalé comme non fiable.
- **Ce que les garde-fous ne voient pas** (SECURITY.md donne la liste complète) : un menu contextuel de l'Explorateur (« Ouvrir avec », « Exécuter avec PowerShell »), un double-clic sur un script déjà présent sur le disque, le glisser d'un fichier sur un interpréteur dans l'Explorateur, les applications ayant leurs propres fonctions d'exécution (Run/Tasks d'un éditeur, macros), les terminaux intégrés à d'autres applications, les lanceurs absents de la liste. Un clic sur le bouton de redémarrage ou d'arrêt propre à une application (« Redémarrer maintenant » de Windows Update, installateurs, menus de la zone de notification des éditeurs) n'est pas intercepté et peut redémarrer l'hôte. C'est pourquoi le travail non fiable relève du monde parallèle.
- **Limites.** Hôte et sandbox sous Windows uniquement. Windows Home n'a pas Windows Sandbox ; utilisez une VM. Les heuristiques (secrets, activité humaine) réduisent le risque sans le supprimer. L'essai réel du sandbox reste à faire.

Détails et modèle de menace : [SECURITY.md](SECURITY.md). Journal d'audit : `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines), ou `ARMS_AUDIT_LOG`.

Documentation complète : [README.md](README.md) (en anglais)
