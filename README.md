# Fedorautil

Clon libre de la idea de [WinUtil](https://github.com/ChrisTitusTech/winutil) de
Chris Titus, pero para **Fedora tradicional con KDE Plasma o Xfce**. Instala
aplicaciones, aplica y revierte tweaks de sistema y de escritorio, actualiza el
sistema y limpia cachés desde una sola herramienta con tres interfaces Python
sobre el mismo motor y una GUI de escritorio:

- **TUI** (por defecto): `fedorautil` sin argumentos abre la interfaz de terminal.
- **Web local**: `fedorautil web` sirve una interfaz en `127.0.0.1` y la abre en el navegador.
- **CLI**: subcomandos con `--dry-run`, `--yes` y `--json` para scripting.

> Estado: **v0.1.0 (desarrollo)**. Probado con la suite de tests (188 pruebas)
> usando un sistema Fedora simulado. **Todavía no se ha ejecutado en un Fedora
> real ni se ha construido el RPM**: esa es la siguiente validación pendiente
> (ver *Roadmap* y *Pruebas*).

## Qué incluye el catálogo inicial

| Tipo | Cantidad | Ejemplos |
|---|---|---|
| Apps | 46 | Firefox, Chromium, VLC, mpv, GIMP, Krita, LibreOffice, VS Code, Steam, Lutris, Bottles, Docker/Podman Desktop, btop, fastfetch, Flatseal… |
| Tweaks comunes | 4 | `dnf.parallel`, `dnf.weak-deps`, `systemd.wait-online`, `journald.limit` |
| Tweaks de escritorio | 6 | KDE: `kde.baloo`, `kde.kwin-effects`, `kde.splash` · Xfce: `xfce.compositing`, `xfce.screensaver-lock`, `xfce.dark-theme` |
| Features | 6 | RPM Fusion Free/Nonfree, Flathub, códecs completos, virtualización, plugins de DNF (COPR) |
| Presets | 4 | `recomendado`, `minimal`, `gaming`, `desarrollo` |
| Mantenimiento | 3 | `update` (DNF / Flatpak), `cleanup` (caché, huérfanos, runtimes, diario) |

El preset `gaming` **no instala nada**: solo aplica tweaks de optimización
(comunes + los del escritorio detectado: Baloo, efectos KWin y splash en KDE;
compositor en Xfce). Los lanzadores (Steam, Lutris, Bottles…) se instalan desde
la pestaña Instalar o con `fedorautil install …`.

La pestaña **Instalar** tiene selector de método: **Catálogo** (origen por
defecto de cada app) o **DNF confiable**, que permite instalar desde paquetes
RPM de Fedora oficial o RPM Fusion cuando la app tiene alternativa DNF
verificada (Firefox, Chromium, Thunderbird, VLC, GIMP, Krita, Blender,
LibreOffice, OBS Studio, Kdenlive, etc.). Las apps sin paquete DNF confiable
quedan deshabilitadas en ese modo; no se habilita COPR ni repositorios de
terceros. En CLI: `fedorautil install firefox --source dnf --dry-run` y
`fedorautil remove firefox --source dnf`.

Cada tweak implementa `detect()` (lee el estado real del sistema, no un flag
propio), `apply()` y `revert()`. Las apps se declaran en TOML y las features
de las que dependen se añaden solas al plan (p. ej. instalar Firefox añade
antes «Instalar Flatpak y habilitar Flathub»). El catálogo se valida al
cargarse: IDs duplicados, campos que faltan, referencias a tweaks/apps
inexistentes o presets mal formados detienen la carga con un error claro.

## Uso

### TUI (sin argumentos)

```bash
fedorautil
```

Pestañas **Instalar**, **Features**, **Tweaks** y **Ajustes**. Busca con `/`,
muévete con las flechas, marca con `Espacio`, aplica con `a`, alterna método
de instalación (catálogo / DNF confiable) con `m`, deshaz con `u`, cambia de
pestaña con `1`–`4`, cambia el tema con `t` y sal con `q`. Antes de
ejecutar se muestra un plan con pasos, riesgos, impacto (`toca: paquetes,
archivos, servicios…`) y avisos. La ejecución muestra la salida en vivo.

### Web local

```bash
fedorautil web            # abre el navegador en la URL con token
fedorautil web --no-browser
fedorautil web --port 8765 --no-shutdown
```

El servidor escucha solo en `127.0.0.1`, con puerto y token aleatorios, cookie
`HttpOnly; SameSite=Strict`, comprobación de `Host` y `Origin`, cabecera
`X-FAU` en los POST y CSP estricta. Al cerrar la pestaña, el servidor se apaga
solo (nunca mientras haya un trabajo en curso).

### CLI

```bash
fedorautil list apps|tweaks|features|presets [--json]
fedorautil search torrent
fedorautil status
fedorautil doctor
fedorautil install firefox steam --dry-run
fedorautil install firefox --source dnf --dry-run  # DNF confiable: Fedora/RPM Fusion
fedorautil install firefox vlc --yes
fedorautil remove vlc --yes
fedorautil remove firefox --source dnf --yes
fedorautil apply dnf.parallel kde.baloo --dry-run
fedorautil apply feature.codecs --yes          # añade RPM Fusion Free/Nonfree solos
fedorautil revert kde.baloo --yes
fedorautil update --dry-run                    # dnf y flatpak (o: update dnf / update flatpak)
fedorautil cleanup --yes
fedorautil preset list | show gaming | apply gaming --yes
fedorautil history [--json] [--limit N]
fedorautil undo [JOB_ID] --dry-run
```

Flags comunes: `--dry-run`, `-y/--yes`, `--json` (sin logs: solo JSON válido),
`-v/--verbose`, `--no-color`. Códigos de salida: `0` ok, `1` fallo, `2` error de
uso/plan, `3` autenticación cancelada, `4` sistema no soportado.

## Seguridad y privilegios

- El backend (TUI, CLI, web) **siempre corre como tu usuario**. Si se ejecuta
  como root, las acciones se rechazan.
- Los pasos que necesitan root se agrupan y se ejecutan en **una sola
  autenticación** con el helper `/usr/libexec/fedorautil-helper` vía `pkexec`
  (escritorio) o `sudo` (terminal/SSH; en la TUI se pide la contraseña
  suspendiendo la interfaz y luego se usa `sudo -n`).
- El helper solo acepta **IDs del catálogo instalado en `/usr`** y operaciones
  de una lista cerrada (`app.install`, `app.remove`, `tweak.apply`,
  `tweak.revert`, `update.*`, `maintenance.cleanup`). No acepta comandos libres
  ni lee catálogos modificables por el usuario.
- Cada archivo modificado se respalda antes en
  `~/.local/share/fedorautil/backups/<job_id>/` (usuario) o
  `/var/lib/fedorautil/backups/<job_id>/` (root), con manifiesto JSON.
- Cada trabajo queda en `~/.local/state/fedorautil/history.jsonl` y su log
  completo en `~/.local/state/fedorautil/logs/<job_id>.log`.
- `undo` invierte los pasos del último trabajo reversible (o del indicado):
  revierte tweaks aplicados y desinstala apps instaladas, o al contrario.
- Nunca se desactivan SELinux, firewalld ni las actualizaciones de seguridad.
  Algunas features (códecs, virtualización) no son reversibles automáticamente
  y lo indican con instrucciones manuales.
- Las ediciones de Fedora atómicas (Silverblue, Kinoite, Bazzite…) y otros
  escritorios (GNOME, etc.) se detectan y se bloquean con un aviso claro.

## Ejecutar desde el repositorio

Requisitos: Python 3.11+ (Fedora ya lo trae por `dnf`). La TUI necesita
[Textual](https://github.com/Textualize/textual), empaquetado en Fedora como
`python3-textual` (probado con 4.0.0 y 8.2.8). El núcleo, la CLI y la web solo
usan la biblioteca estándar.

```bash
# En Fedora: sudo dnf install python3-textual   (solo para la TUI)
python3 -m fedorautil                 # TUI
python3 -m fedorautil status
python3 -m fedorautil list apps | head
python3 -m fedorautil web --no-browser
```

Instalación local opcional: en Fedora el Python del sistema está gestionado
por RPM y `pip install --user` puede estar bloqueado (PEP 668). Para uso diario
lo previsto es el RPM; para probar desde el checkout basta con
`python3 -m fedorautil`. Si quieres el comando instalado sin RPM, usa un
entorno virtual:

```bash
python3 -m venv ~/.local/share/fedorautil-venv
~/.local/share/fedorautil-venv/bin/pip install '.[tui]'   # o sin [tui] si no quieres TUI
~/.local/share/fedorautil-venv/bin/fedorautil
```

Empaquetado RPM: `packaging/fedorautil.spec` (referencia, aún sin construir),
`packaging/fedorautil-helper` y `packaging/fedorautil.desktop`. El icono del
menú de aplicaciones ejecuta `fedorautil web`.

> El helper root debe ser siempre el instalado por el RPM en
> `/usr/libexec/fedorautil-helper`. El fallback de desarrollo (ejecutar
> `python -m fedorautil.helper` con `PYTHONPATH` apuntando al checkout) existe
> solo para probar desde el código fuente y no debe usarse en producción.

> Nota: en este repositorio el desarrollo se hizo en un entorno sin Fedora ni
> rpmbuild. Los comandos reales (`pkexec`, `kwriteconfig6`, `xfconf-query`,
> `dnf5`, `flatpak`) están simulados en los tests. Antes de usar en producción
> hay que pasar la matriz de VMs Fedora KDE y Xfce descrita abajo.

## GUI en Rust + iced (modo oscuro, en desarrollo)

En `gui/` hay un cliente de escritorio en **Rust + iced 0.13** con un tema
oscuro propio (`Fedorautil Dark`). Consume la misma API local que la web
(`GET /api/state`, `POST /api/plan`, `POST /api/jobs` y SSE para el log en
vivo); si no se le pasa `--url`, arranca y para el backend `fedorautil web`
por su cuenta.

Incluye las pestañas Instalar/Features/Tweaks/Ajustes, búsqueda, selección
múltiple, panel de detalles, confirmación del plan, diálogo de ejecución con
log en vivo, resultado, mantenimiento, presets y `--check` (prueba de humo sin
ventana). Tiene un set propio de iconos SVG monocromos (rejilla 24×24, trazo
1.8, metáforas simples y siempre con etiqueta de texto) inspirado en las
Human Interface Guidelines de Apple sobre iconos, y usa la tipografía **Inter**
(Regular/Medium/SemiBold/Bold, SIL OFL) incrustada en el binario. La compilación y los tests se hacen en **GitHub Actions**
(`.github/workflows/ci.yml`): el job `gui` ejecuta `cargo test --locked` y
`cargo build --release --locked` y publica el binario como artefacto
`fedorautil-gui-linux-x86_64`. Se renderiza con `wgpu` (fallback `tiny-skia`);
probado con Xvfb y backend simulado, pendiente de validar en Fedora real y
empaquetar. Detalles en [gui/README.md](gui/README.md).

```bash
# Compilación en CI (Actions → job gui → artifact fedorautil-gui-linux-x86_64)
# Si quieres compilarlo tú:
cargo run --release --manifest-path gui/Cargo.toml
```

## Estructura

```text
fedorautil/
├── cli.py, helper.py          # CLI y helper root (protocolo JSONL por stdin/stdout)
├── core/
│   ├── catalog.py             # carga/validación de apps y presets TOML
│   ├── context.py             # ejecución de comandos, archivos con backup, detección
│   ├── distro.py              # Fedora, edición, escritorio, dnf5, atómica
│   ├── runner.py              # planificador, ejecución, undo, estado para las UIs
│   ├── packages.py, updates.py# apps dnf/flatpak/copr, update y cleanup
│   ├── privileges.py          # elección pkexec/sudo y lanzamiento del helper
│   ├── state.py               # backups e historial
│   ├── tweak.py               # contrato de tweaks y registro
│   └── inifile.py             # edición de dnf.conf conservando el resto
├── tweaks/                    # common.py, kde.py, xfce.py, features.py
├── catalog/apps/*.toml        # catálogo de aplicaciones
├── catalog/presets/*.toml     # presets
├── tui/app.py, tui/screens.py # TUI Textual
├── web/server.py, web/static/ # servidor local y frontend sin build
├── gui/                       # GUI Rust + iced (modo oscuro, iconos SVG, fuente Inter), ver gui/README.md
├── AGENTS.md                  # guía para agentes/colaboradores y reglas de mantenimiento
├── tests/                     # 188 pruebas (unittest, stdlib + Textual opcional)
├── docs/linutil.md            # revisión de Linutil y qué adoptar
├── packaging/                 # spec RPM, helper, .desktop
└── pyproject.toml, Makefile
```

## Pruebas

```bash
python3 -W error::RuntimeWarning -m unittest discover -s tests -t .  # 174 sin Textual (14 omitidas), 188 con Textual
make test-tui                                                        # solo TUI (requiere textual)
node --check fedorautil/web/static/app.js                            # sintaxis del frontend
```

- `test_tweaks.py`: cada tweak con un contexto falso que simula rpm, dnf,
  flatpak, systemd, kwriteconfig/kreadconfig y xfconf-query.
- `test_runner.py`: planes, orden de dependencias, bloqueos al revertir,
  ejecución mixta usuario/root, fallos, cancelación de autenticación, undo/redo,
  presets y estado.
- `test_helper.py`: validación estricta del payload y ejecución con backup.
- `test_privileges.py`: elección pkexec/sudo y lanzamiento real con un
  `sudo`/helper falsos.
- `test_tui.py`: 14 pruebas con el `Pilot` de Textual (filtrar, marcar,
  confirmar, ejecutar, resultado, presets, mantenimiento, undo, método DNF,
  sistema no soportado y comprobación de que los tests async quedan envueltos).
  Pasa con Textual 4.0.0 y 8.2.8.
- `test_web.py`: auth por token/cookie, Host/Origin/X-FAU, estáticos, API de
  estado/plan/trabajos, SSE, un solo trabajo a la vez, auto-apagado.
- `test_cli.py`: subcomandos, flags, códigos de salida y salida JSON pura.

**Pendiente de validar en Fedora real** (matriz de VMs con snapshots: Fedora
KDE y Fedora Xfce, versión actual y anterior):

- `pkexec` con agente polkit en KDE y Xfce, y `sudo` por SSH.
- Comandos reales: `dnf5`, `flatpak`, `rpm`, `systemctl`, `kwriteconfig6`,
  `kreadconfig6`, `xfconf-query`, `dbus-send`, `usermod`, `journalctl`.
- Instalación/desinstalación de las 46 apps y efectos reales de cada tweak.
- Construcción e instalación del RPM en COPR.

## Roadmap

- Validación en VMs Fedora KDE/Xfce y publicación en COPR.
- `upgrade` (actualización a la siguiente versión de Fedora con
  `dnf system-upgrade`).
- Feature NVIDIA con precondición de GPU y aviso de Secure Boot.
- Instantáneas Btrfs (btrfs-assistant/snapper), auditorías (Lynis/rkhunter) y
  límite de intentos SSH en firewalld.
- `config-manager` para `fedora-cisco-openh264` y repos tainted.
- Ver [docs/linutil.md](docs/linutil.md) para el análisis completo de Linutil.

## Licencia e inspiración

MIT (ver `LICENSE`). Inspirado en las ideas de WinUtil y Linutil de Chris Titus
Tech; sin código copiado de ellos.
