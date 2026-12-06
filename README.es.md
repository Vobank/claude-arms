# claude-arms

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [**Español**](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**Sitio web:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/es/index.html) — todos los plugins de Vobank para Claude Code en un solo lugar

**Manos y ojos para Claude Code en Windows.** Un servidor MCP (plugin de Claude Code `arms`) que da a Claude capturas de pantalla, ratón, teclado y control de ventanas. Por defecto Claude trabaja en un **mundo paralelo**, un escritorio de Windows aparte y desechable, así que sigues usando tu propio ratón y teclado. Python 3.9+ puro con la biblioteca estándar, sin dependencias.

> **Modelo de amenazas en breve.** El control del host - Claude en tu escritorio real - está desactivado por defecto. Una vez que lo permites, Claude puede hacer allí lo que tú podrías hacer con el ratón y el teclado. Las protecciones del host (shells vetadas, sin nombres de archivo de script, reglas de lanzadores / barra de tareas, la lista de denegación de apagado, el interruptor de seguridad) detienen **el daño accidental y los errores evidentes del modelo** - escribir en un shell, guardar un script y ejecutarlo, teclas de energía y comandos de energía escritos -, no a un adversario decidido que dirija al modelo a través de muchos pasos corrientes de la interfaz. Para tareas o contenido no confiables usa el mundo paralelo (Windows Sandbox / una VM): es el verdadero límite de aislamiento. Detalles y la lista honesta de lo que las protecciones no ven: [SECURITY.md](SECURITY.md).

## Por qué un mundo paralelo

La mayoría de las herramientas de control de escritorio manejan tu escritorio real: mientras el modelo hace clic no puedes tocar el ratón, y un clic equivocado cae sobre tus archivos y cuentas reales. claude-arms envía las acciones a Windows Sandbox (un escritorio nuevo que se descarta al cerrarlo) o a una VM. Tú sigues trabajando; Claude usa su propia pantalla. El escritorio real («host») solo está disponible si lo activas tú.

## Instalación

Como plugin:

```
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install arms@vobank
```

Desde un clon:

```
git clone https://github.com/Vobank/claude-arms
claude mcp add arms -- <path>/claude-arms/launcher/claude-arms
```

Requiere Python 3.9+. En Windows el lanzador prueba primero `py -3` y luego `python`; en otros sistemas `launcher/claude-arms` prueba `python3` y luego `python`. No hay nada que instalar con pip.

## Configuración del mundo paralelo

### Windows Sandbox (recomendado)

Necesita Windows 10/11 **Pro, Enterprise o Education** (no Home) y la virtualización de CPU activada en BIOS/UEFI. Configuración única, como administrador:
1. Abre PowerShell como administrador.
2. Ejecuta: `Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`
3. Reinicia.

Después pide a Claude que use el ordenador; llamará a `world_start` (30-90 s). El Python del host debe ser una instalación normal (instalador de python.org), no la de Microsoft Store: el sandbox mapea tu carpeta de Python en solo lectura.

### Una VM u otro PC en su lugar

Ejecuta el agente invitado dentro de la VM de Windows (Hyper-V, VirtualBox, otra máquina) y apunta el host hacia ella:

```
python -m claude_arms.guest --bind auto --token-file %LOCALAPPDATA%\claude-arms\guest-token.txt
```

(copia allí la carpeta `claude_arms`; solo necesita la biblioteca estándar). Guarda el archivo de token bajo `%LOCALAPPDATA%` (solo tu cuenta puede leerlo allí; en Linux/macOS se crea con modo 0600), nunca en una carpeta compartida como `C:\`. Si el archivo ya contiene un token, el agente lo reutiliza; borra el archivo para obtener uno nuevo. El agente muestra una advertencia clara si fuera a escuchar en una dirección no privada. Después, en el entorno que inicia Claude Code:

```
set ARMS_WORLD_URL=http://<vm-ip>:47801
set ARMS_WORLD_TOKEN_FILE=<absolute path to a copy of the token file>
```

El token tiene 32-512 caracteres entre letras, dígitos y `- . _ ~ + /`. `ARMS_WORLD_TOKEN_FILE` debe ser una ruta absoluta en un disco local y contener solo el token; cualquier otra cosa se rechaza con un error y nunca se envía. `ARMS_WORLD_URL` debe ser la IP de la otra máquina en una red privada (`10.x`, `172.16-31.x`, `192.168.x` o IPv6 `fc00::/7`). Se rechazan nombres de host, loopback (`127.x`, `::1`, `localhost`), las direcciones propias de este PC y las link-local (`169.254.x`, `fe80::`), porque un «mundo» en este PC sería tu escritorio real sin el diálogo de consentimiento. También se rechaza una dirección pública, porque el token se envía allí, salvo que además establezcas `ARMS_WORLD_ALLOW_PUBLIC=1` (peligroso: el token y cada captura cruzan redes que no controlas).

### El escritorio real (opt-in)

Define **ambas** variables, `ARMS_ALLOW_HOST=1` y `ARMS_TARGET=host`, en el entorno que inicia Claude Code, y luego inícialo (o reinícialo). El modelo no puede cambiar a tu escritorio real en tiempo de ejecución: `set_target host` solo funciona en un servidor iniciado así; en cualquier otro responde que el usuario debe reiniciar con esos ajustes.

Esas variables solo hacen *posible* el control del host: el `.claude/settings.json` de un proyecto clonado también podría establecerlas. La primera vez que Claude usa realmente el host, una ventana de Windows (siempre encima) te pregunta si Claude puede controlar tu ratón y teclado reales; muestra la carpeta del proyecto, cómo detenerlo con tu configuración real y un bloque de ADVERTENCIA con cada ajuste que debilita las protecciones (`ARMS_ALLOW_HOST_SHELL=1`, `ARMS_FAILSAFE_CORNER=0`, un `ARMS_FAILSAFE_HOTKEY` no predeterminado, `ARMS_YIELD_TO_HUMAN=0`, `ARMS_ALLOW_SECRETS=1`, un límite de frecuencia elevado, `ARMS_CONSENT_IDLE_MINUTES` por encima de 30, `ARMS_AUDIT_SCREENSHOTS=1` con la carpeta donde van las capturas, `ARMS_AUTO_SCREENSHOT=0`). Solo un clic de ratón en **Allow** lo activa, hasta que el servidor MCP se detenga, bloquees la pantalla o cambies de usuario, un aviso de UAC pase al escritorio seguro, o Claude lleve 30 minutos sin usar tu escritorio (`ARMS_CONSENT_IDLE_MINUTES`); después se te vuelve a preguntar en la siguiente llamada al host (nunca con la pantalla bloqueada). Allow no tiene atajo de teclado, el teclado no puede pulsarlo en absoluto y solo se puede hacer clic unos 1,5 s después de activarse la ventana, así que una tecla que estabas escribiendo o un clic perdido no pueden responderla. **Deny**, Esc, cerrar la ventana o no responder en 2 minutos mantienen a Claude en el mundo paralelo el resto de la sesión; también una sesión sin escritorio interactivo (pantalla bloqueada, servicio). Ningún ajuste omite la ventana y nada en claude-arms la responde. Solo cuenta un clic que Windows informa como procedente de un ratón real: los clics inyectados por software (`SendInput`, mensajes de ventana, UI Automation) se ignoran. Límite honesto: un programa con derechos de administrador (p. ej. un controlador de entrada virtual) aún podría falsificar un clic de hardware, y un modelo con una herramienta de shell tiene otras vías a tu escritorio (ver SECURITY.md).

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `screenshot` | PNG de la pantalla objetivo (lado largo <= `ARMS_MAX_SIDE`); `monitor` y `region` de zoom opcionales |
| `click` | Clic en x,y (botón, doble, modificadores) |
| `move` | Mover el ratón (hover) |
| `drag` | Pulsar, arrastrar, soltar |
| `scroll` | Rueda del ratón arriba/abajo/izquierda/derecha |
| `type_text` | Escribir texto (cualquier idioma); rechaza texto que parezca un secreto |
| `press_keys` | Tecla o combinación, p. ej. `ctrl+s`, o una secuencia |
| `list_windows` | Ventanas de nivel superior con título, proceso, estado, rect |
| `focus_window` | Traer una ventana al frente por título/proceso, verificado |
| `list_elements`, `click_element` | Listar los elementos de interfaz de una ventana (Windows UI Automation: nombre, tipo, rectángulo) y hacer clic en uno por nombre/tipo/automation id, con las mismas comprobaciones que `click` |
| `wait` | Esperar a la interfaz y luego capturar |
| `world_status` | Estado del mundo y del objetivo activo |
| `world_start` | Iniciar el mundo paralelo y apuntarlo como objetivo |
| `world_stop` | Cerrar el mundo (un sandbox se descarta) |
| `set_target` | `world` o `host` (host solo en un servidor iniciado con `ARMS_ALLOW_HOST=1` y `ARMS_TARGET=host`, tras tu clic en Allow en el diálogo) |

Las acciones devuelven por defecto una captura nueva (`ARMS_AUTO_SCREENSHOT`). Las coordenadas se refieren a la última captura.

## Configuración

Variables de entorno, leídas al iniciar el servidor MCP. Los números fuera de rango se ajustan al límite.

| Variable | Por defecto | Significado |
|---|---|---|
| `ARMS_ALLOW_HOST` | `0` | Permite el escritorio real (requiere también `ARMS_TARGET=host` y tu Allow en el diálogo) |
| `ARMS_TARGET` | `world` | Objetivo inicial; `host` junto con `ARMS_ALLOW_HOST=1` habilita el escritorio real |
| `ARMS_MAX_SIDE` | `1280` | Lado largo de la captura en px (256-4096) |
| `ARMS_AUTO_SCREENSHOT` | `1` | Adjunta una captura a cada acción |
| `ARMS_SETTLE_MS` | `400` | Espera tras una acción antes de la captura, ms (0-10000) |
| `ARMS_DRAW_CURSOR` | `1` | Dibuja el cursor en las capturas |
| `ARMS_RATE_LIMIT` | `120` | Acciones por minuto (1-6000) |
| `ARMS_RATE_BURST` | `20` | Tamaño de ráfaga (1-1000) |
| `ARMS_FAILSAFE_CORNER` | `1` | Cualquier esquina de cualquier pantalla detiene el control del host |
| `ARMS_FAILSAFE_HOTKEY` | `ctrl+alt+f12` | Atajo que detiene el control del host (no se puede desactivar: un valor vacío o inválido vuelve a `ctrl+alt+f12` con una advertencia) |
| `ARMS_YIELD_TO_HUMAN` | `1` | Detiene/rechaza acciones en el host cuando una persona usa el PC |
| `ARMS_ALLOW_SECRETS` | `0` | Permite que `type_text` escriba texto que parezca un secreto |
| `ARMS_ALLOW_HOST_SHELL` | `0` | **Peligroso.** Permite entrada de teclado y clics en shells de comandos, terminales y lanzadores del escritorio real, barras de direcciones y nombres de archivo de script (solo queda en el camino la lista de denegación); aparece en la ventana de consentimiento |
| `ARMS_CONSENT_IDLE_MINUTES` | `30` | El permiso del host caduca tras tantos minutos sin uso del host (1-1440); se vuelve a preguntar en el siguiente uso |
| `ARMS_STATE_DIR` | `%LOCALAPPDATA%\claude-arms` | Carpeta de estado (archivos del mundo, registro de auditoría); ruta local absoluta, no en una carpeta de inicio/autoarranque |
| `ARMS_AUDIT_LOG` | `<state dir>\audit.jsonl` | Ruta del registro de auditoría; ruta local absoluta terminada en `.jsonl`, no en una carpeta de inicio/autoarranque |
| `ARMS_AUDIT_SCREENSHOTS` | `0` | Guarda también las capturas junto al registro |
| `ARMS_WORLD_URL` | - | URL del agente invitado (modo VM): solo IP de red privada; se rechazan nombres de host, loopback, link-local, públicas y las direcciones propias de este PC |
| `ARMS_WORLD_ALLOW_PUBLIC` | `0` | **Peligroso.** Permite una dirección pública (no privada) en `ARMS_WORLD_URL`; el token se envía allí |
| `ARMS_WORLD_TOKEN` / `ARMS_WORLD_TOKEN_FILE` | - | Token del agente invitado, o la ruta absoluta de un archivo que contenga solo el token |
| `ARMS_WORLD_START_TIMEOUT` | `180` | Segundos de espera para el mundo (10-1800) |
| `ARMS_SANDBOX_MEMORY_MB` | `4096` | Memoria del sandbox, MB (1024-65536) |
| `ARMS_SANDBOX_VGPU` | `0` | Activa vGPU en el sandbox |
| `ARMS_GUEST_PORT` | `47801` | Puerto del agente invitado (1024-65535) |
| `ARMS_GUEST_BIND` | `auto` | IP de la interfaz a la que se enlaza el agente invitado |

## Seguridad

- **Mundo frente a host.** Mundo paralelo por defecto. El escritorio real exige `ARMS_ALLOW_HOST=1` y `ARMS_TARGET=host` definidos por ti antes de iniciar el servidor **y** tu clic de ratón en Allow en una ventana de confirmación nativa en el primer uso. El modelo no puede cambiar a él. Límite honesto: un modelo que además tenga una shell (la herramienta Bash de Claude Code) puede llegar a tu escritorio por otros medios; el diálogo protege la vía de arms frente a escaladas accidentales o inyectadas y frente a ajustes que vienen con un repositorio.
- **Ventana de consentimiento.** Siempre encima; muestra la carpeta del proyecto, cómo detenerlo con tu configuración real y un bloque de ADVERTENCIA por cada ajuste que debilita las protecciones. Solo un clic de ratón en Allow activa el control del host; caduca cuando el servidor MCP se detiene, al bloquear la pantalla o cambiar de usuario, al pasar al escritorio seguro (UAC) o por inactividad (30 minutos, `ARMS_CONSENT_IDLE_MINUTES`); en la siguiente llamada al host se vuelve a preguntar. Sin atajo de teclado, el teclado no puede pulsarlo y solo se puede hacer clic unos 1,5 s después de activarse la ventana. Deny, Esc, cerrar la ventana, 2 minutos sin respuesta o una sesión sin escritorio interactivo mantienen a Claude en el mundo paralelo el resto de la sesión. Ningún ajuste omite la ventana y nada en claude-arms la responde.
- **Interruptor de emergencia (fail-safe).** El ratón en cualquier esquina de cualquier pantalla, o `ctrl+alt+f12`, detiene el control del host hasta que se reinicie el servidor MCP. También se comprueba entre lotes de entrada, así que un `type_text` largo se detiene a mitad; mientras está activado, toda llamada al host (también las capturas, incluida la posterior a una acción) se rechaza.
- **Ceder ante la persona.** Tu propia entrada hace que se rechace la siguiente acción en el host y detiene la que esté en curso (por muestreo; véase SECURITY.md). Cambiar al mundo y volver no olvida tu entrada mientras tanto, y Claude debe tomar una captura nueva del host antes de actuar.
- **Los shells del host están vetados (la regla primaria del host).** En el escritorio real no se envía entrada de teclado ni clics a shells de comandos, terminales o lanzadores (cmd, PowerShell, Windows Terminal, bash/WSL, el cuadro Ejecutar, Administrador de tareas, Inicio/búsqueda, PowerToys Run y similares), ni a las barras de direcciones (Explorador de archivos, diálogos Abrir / Guardar como); tampoco con el ratón: los clics y arrastres en esas ventanas se rechazan. No se puede escribir un nombre de archivo con extensión de script o ejecutable en un diálogo Guardar, un cuadro de renombrar o la lista de archivos del Explorador (`.bat .cmd .ps1 .vbs .js .lnk .exe .py` y otras): escribirlo y luego ejecutarlo está bloqueado. `win+r` se rechaza; las teclas que abren Inicio o cambian de ventana (`win...`, `alt+tab`) deben ser la última tecla de una llamada, y antes de la siguiente llamada de teclado hace falta una captura nueva, también tras un clic en la barra de tareas o el escritorio; sin clics derecho/central en la barra de tareas. Una ventana cuyo programa no se puede identificar cuenta como shell. Es una lista de programas conocidos. El trabajo de shell va en el mundo paralelo; solo tú puedes levantar esta regla, con `ARMS_ALLOW_HOST_SHELL=1` (peligroso; se muestra en la ventana de consentimiento).
- **Lista de denegación del host.** En el escritorio real se rechazan `win+l`, `win+x`, `ctrl+alt+delete`, `alt+f4` en el escritorio/barra de tareas (se vuelve a comprobar justo antes de enviar) y los comandos escritos de apagado/reinicio/cierre de sesión/bloqueo, también si se deletrean tecla a tecla (shift, teclado numérico, retroceso), con guiones o comillas Unicode o repartidos en varias llamadas. Es una heurística: una ofuscación decidida la supera.
- **Heurística de secretos.** Se rechaza escribir texto que parezca una contraseña, clave, PIN o código de un solo uso, también si se deletrea con `press_keys` (heurística, no garantía). `ARMS_ALLOW_SECRETS=1` la desactiva.
- **Auditoría y límite de ritmo.** Registro de auditoría de cada acción; en el host, el texto escrito y las teclas pulsadas se guardan solo como longitud más una huella con clave. Límite de acciones (token bucket).
- **Agente invitado.** Autenticación por token, espera creciente por dirección, enlace a una sola interfaz, comprobaciones de DNS rebinding y de origen del navegador. El texto del mundo paralelo se limita en tamaño, se eliminan los caracteres de control y se marca como no fiable.
- **Lo que las protecciones no ven** (SECURITY.md tiene la lista completa): un menú contextual del Explorador («Abrir con», «Ejecutar con PowerShell»), un doble clic en un script que ya está en disco, arrastrar un archivo a un intérprete en el Explorador, aplicaciones con funciones de ejecución propias (Run/Tasks de un editor, macros), terminales integrados en otras aplicaciones, lanzadores que no están en la lista. Un clic en el botón propio de reinicio o apagado de una aplicación («Reiniciar ahora» de Windows Update, instaladores, menús de bandeja de fabricantes) no se intercepta y puede reiniciar el host. Por eso el trabajo no confiable va en el mundo paralelo.
- **Límites.** Solo Windows para host y sandbox. Windows Home no tiene Windows Sandbox; usa una VM. Las heurísticas (secretos, actividad humana) reducen el riesgo, no lo eliminan. Falta la prueba real del sandbox en vivo.

Detalles y modelo de amenazas: [SECURITY.md](SECURITY.md). Registro de auditoría: `%LOCALAPPDATA%\claude-arms\audit.jsonl` (JSON lines), o `ARMS_AUDIT_LOG`.

Documentación completa: [README.md](README.md) (en inglés)
