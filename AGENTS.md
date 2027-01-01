# AGENTS.md — guía para agentes y colaboradores de Fedorautil

Este archivo resume cómo está organizado Fedorautil, qué reglas no se deben
romper y cómo ampliarlo sin perder mantenibilidad. Está pensado para agentes de
IA y personas que continúen el desarrollo.

## 1. Qué es Fedorautil

Herramienta para **Fedora tradicional con KDE Plasma o Xfce** (inspirada en
WinUtil/Linutil) con un **núcleo Python**, tres frontends Python y una GUI de
escritorio:

- **TUI** (`fedorautil`, Textual) — interfaz por defecto en terminal; tecla `m`
  alterna el método de instalación (`catálogo` / `DNF confiable`).
- **Web local** (`fedorautil web`, servidor HTTP en `127.0.0.1` + frontend sin
  build); selector de método en la pestaña Instalar.
- **CLI** (`fedorautil install/apply/...`, con `--dry-run`, `--yes`, `--json`;
  `install`/`remove` aceptan `--source auto|dnf`).
- **GUI de escritorio** (`gui/`, Rust + iced 0.13, tema oscuro, tipografía Inter
  incrustada e iconos SVG propios). Es un cliente de la API HTTP/SSE del
  backend; no reimplementa lógica de negocio.

Alcance: **solo Fedora tradicional (no atómicas) con KDE Plasma o Xfce**. Otras
ediciones/escritorios se detectan y se bloquean con un aviso.

Estado: v0.1.0 en desarrollo. Probado con tests (Python y Rust en CI) y con el
backend simulado; **falta validación en Fedora real y el RPM** (ver §8).

## 2. Reglas de oro (no negociables)

1. **El backend nunca corre como root.** Solo los pasos que lo necesitan se
   agrupan en un lote y se ejecutan con el helper (`fedorautil/helper.py`) vía
   `pkexec` o `sudo`. El helper solo acepta IDs del catálogo instalado en `/usr`
   y una lista cerrada de operaciones (`ALL_OPS`); nunca comandos libres.
   Cualquier operación nueva debe añadirse a esa lista y validarse en
   `helper.validate_payload` / `_run_step`. En producción se usa siempre el
   helper del RPM (`/usr/libexec/fedorautil-helper`, que ejecuta Python en modo
   aislado `-I` desde `/`); el fallback con `PYTHONPATH` al checkout es solo de
   desarrollo.
2. **No debilitar la seguridad del sistema ni de la propia app**: no desactivar
   SELinux, firewalld ni actualizaciones de seguridad; no abrir puertos por
   defecto; no tocar la autenticación local (token, cookie `HttpOnly` +
   `SameSite=Strict`, comprobación de `Host`/`Origin`, cabecera `X-FAU`, CSP)
   sin actualizar sus tests.
3. **Toda acción del sistema es declarativa o atómica y auditable**:
   - Un tweak implementa `detect()` (lee el estado real, nunca un flag propio),
     `apply()` y `revert()` (o `revertible=False` + `revert_hint` claro).
   - Las apps se declaran en TOML; las features que necesitan se resuelven con
     `requires` y el planificador las ordena.
   - Cada archivo modificado se respalda antes (`Context.write_text`/`edit_text`
     lo hacen solos); cada trabajo queda en `history.jsonl` y
     `logs/<job_id>.log`.
4. **No duplicar lógica de negocio en los frontends.** TUI, web y CLI usan
   `core.JobRunner`; la GUI Rust consume la API (`/api/state`, `/api/plan`,
   `/api/jobs`, SSE). Si falta un dato en la API, se añade al backend y se
   refleja en los modelos de `gui/src/api.rs` (serde con `#[serde(default)]`
   para mantener compatibilidad).
5. **Rust se compila y prueba en GitHub Actions, no en local.** No hace falta
   `cargo` en la máquina de desarrollo. Cualquier cambio en `gui/` se sube y se
   verifica con el workflow `.github/workflows/ci.yml` (jobs `gui` y
   `gui-aarch64`). Un cambio no está terminado hasta que **CI está en verde**.
6. **No commitear secretos** (tokens, PAT, credenciales). El remoto se usa con
   URLs limpias; nunca guardes el token en `.git/config`, archivos del repo ni
   logs.
7. **Idioma**: textos de UI, mensajes de error, docs y comentarios en español;
   identificadores de código en inglés. Los ids de apps/tweaks/presets son
   `kebab`/`dot` en minúsculas (`kde.baloo`, `feature.flathub`, `firefox`).
8. **Dependencias**: núcleo, CLI, web y helper usan **solo la stdlib de Python
   3.11+**. La TUI puede usar Textual (`python3-textual`, probado en 4.0 y 8.x).
   La GUI usa las features fijadas de iced en `gui/Cargo.toml` (`wgpu`,
   `tiny-skia`, `svg`, `tokio`); además `ureq`, `serde` y `serde_json` (y
   `tokio` como dependencia directa). No añadas crates sin justificarlo y sin
   pasar por CI.

## 3. Mapa del repositorio

```text
fedorautil/                  # paquete Python
├── cli.py                   # argparse, subcomandos, salida, códigos 0/1/2/3/4
├── helper.py                # helper root: payload JSON por stdin, eventos JSONL
├── core/
│   ├── models.py            # ops, acciones, Step/Plan, DistroInfo, IMPACT_LABELS
│   ├── distro.py            # Fedora/edición/escritorio/atómica/dnf/atomic
│   ├── catalog.py           # carga y valida apps TOML y presets
│   ├── context.py           # comandos, archivos con backup, rpm/flatpak/grupos
│   ├── tweak.py             # @tweak, TweakMeta, registro global
│   ├── runner.py            # planificador, ejecución, undo, estado para UIs
│   ├── packages.py          # argv dnf/flatpak/copr para instalar/quitar apps
│   ├── updates.py           # update dnf/flatpak y cleanup
│   ├── privileges.py        # elección pkexec/sudo y lanzamiento del helper
│   ├── state.py             # backups, historial, directorios XDG
│   ├── inifile.py           # edición de dnf.conf preservando el resto
│   └── errors.py
├── tweaks/                  # common.py, kde.py, xfce.py, features.py
├── catalog/apps/*.toml      # apps; catalog/presets/*.toml
├── tui/{app.py,screens.py}  # Textual
├── web/server.py            # HTTP + SSE + auth; web/static/ sin build
├── tests/                   # 188 tests unittest (fakes.py, support.py)
├── docs/linutil.md          # análisis de Linutil y qué adoptar
├── gui/                     # GUI Rust + iced (ver gui/README.md)
│   ├── src/{main,api,app,icons,theme}.rs
│   ├── assets/{icons,fonts}/
│   ├── screenshots/
│   └── README.md
├── packaging/               # spec RPM de referencia, helper, .desktop
├── .github/workflows/ci.yml # Python, GUI x86_64 y GUI aarch64
├── AGENTS.md (este archivo), README.md, Makefile, LICENSE
```

## 4. Comandos de desarrollo y verificación

```bash
# Tests Python (local). Sin Textual se omiten los 14 de TUI.
python3 -W error::RuntimeWarning -m unittest discover -s tests -t .  # 188 OK con Textual
python3 -W error::RuntimeWarning -m unittest tests.test_tui          # requiere python3-textual
node --check fedorautil/web/static/app.js             # sintaxis JS

# Ejecutar
python3 -m fedorautil            # TUI (TTY) · fedorautil web · fedorautil --help
python3 -m fedorautil status|doctor|list apps|preset show gaming ...

# Rust (solo CI; no compiles en local)
git push  # Actions: python + gui (x86_64) + gui-aarch64; artefactos:
          # fedorautil-gui-linux-x86_64 y fedorautil-gui-linux-aarch64
# Prueba de humo sin ventana (con el binario del artefacto):
./fedorautil-gui --check --url 'http://127.0.0.1:PUERTO/?token=…'
```

Notas de entorno:

- Ejecutar la app como root está bloqueado a propósito (`_refuse_root`); en
  contenedores de pruebas se usa `WebServer`/`JobRunner` con `FakeContext` y
  `FakeLauncher` desde `tests/support.py`.
- El helper instalado se ejecuta con `cd /` y `python3 -I` para que el cwd o
  `PYTHONPATH` del usuario no puedan sombrear el paquete al correr como root.
  El fallback de desarrollo usa `python3 -P` con el `PYTHONPATH` del repo.

## 5. Cómo ampliar el catálogo

### 5.1 Añadir una app (`fedorautil/catalog/apps/<categoría>.toml`)

```toml
[[apps]]
id = "mi-app"                 # minúsculas, kebab-case, único
name = "Mi App"
summary = "Descripción breve en español."
category = "internet"         # internet|multimedia|graphics|office|development|gaming|system|utilities
source = "flatpak"            # dnf|flatpak|copr
package = "org.ejemplo.MiApp" # id Flatpak o nombre del paquete RPM
# requires = ["feature.rpmfusion-nonfree"]  # solo si depende de un feature
# dnf_package = "firefox"    # alternativa DNF confiable (solo apps flatpak)
# dnf_requires = ["feature.rpmfusion-free"]  # solo Fedora oficial/RPM Fusion
# desktops = ["kde"]          # opcional, raro en apps
# risk = "medium"             # low (defecto)|medium|high
```

- Las apps `flatpak` reciben `feature.flathub` automáticamente.
- `dnf_package` solo se permite en apps `flatpak`; debe ser un paquete real de
  Fedora oficial o RPM Fusion (`dnf_requires` solo admite `feature.rpmfusion-free`
  o `feature.rpmfusion-nonfree`). El método `--source dnf` / selector «DNF
  confiable» usa esas operaciones `app.install.dnf` / `app.remove.dnf`.
- Las `copr` requieren `copr = "owner/proyecto"` y `feature.dnf-plugins-core`.
- Los IDs se validan al cargar el catálogo; si una app no existe o un preset la
  referencia mal, los tests fallan. Añade una entrada a
  `tests/test_core.py` si quieres fijar el caso.

### 5.2 Añadir un tweak (`fedorautil/tweaks/*.py`)

```python
@tweak(
    id="kde.ejemplo", title="Título corto", summary="Qué hace y qué implica.",
    category="rendimiento",           # rendimiento, privacidad, apariencia, sistema...
    desktops=("kde",),                # () = ambos; solo se ofrece en ese escritorio
    root=False,                       # True si toca sistema (se ejecuta en el helper)
    risk="low",                       # low|medium|high (medium/high generan aviso)
    requires=(),                      # ids de otros tweaks que deben aplicarse antes
    relogin=False, reboot=False, revertible=True, revert_hint="",
    impact=("desktop",),              # packages|repos|files|services|user|desktop|cache
)
class MiTweak(Tweak):
    def detect(self, ctx: Context) -> bool: ...   # lee el estado real
    def apply(self, ctx: Context) -> None: ...    # idempotente
    def revert(self, ctx: Context) -> None: ...   # o raise TweakError con hint si no es reversible
```

Reglas prácticas:

- Usa los métodos de `Context`: `ctx.run([...])` (argv, nunca shell),
  `ctx.query(...)` para leer salidas, `ctx.set_ini`, `ctx.write_text`,
  `ctx.remove_file`, `ctx.which`, `ctx.rpm_installed`, `ctx.flatpak_installed`,
  `ctx.user_in_groups`. El backup de archivos es automático.
- `detect()` debe funcionar como usuario normal aunque el tweak sea root.
- `root=True` no puede ejecutar acciones de usuario (el helper rechaza tweaks
  `root=False`). Si un tweak necesita ambas cosas, divídelo en dos.
- Prefiere mecanismos oficiales (`kwriteconfig6`/`kreadconfig6` con fallback 5,
  `xfconf-query`, `systemctl`, drop-ins en `/etc/sysctl.d` o
  `/etc/systemd/journald.conf.d`) antes que editar archivos completos.
- Añade tests en `tests/test_tweaks.py` con `FakeContext`. Si el tweak usa un
  comando nuevo, simúlalo en `tests/fakes.py` (`_handle`). Para features con
  root, añade pruebas de plan en `tests/test_runner.py` y, si toca el helper,
  en `tests/test_helper.py`.
- No incluyas tweaks que Fedora ya aplica por defecto (zram, fstrim, PipeWire)
  ni copias ciegas de ajustes de Windows (p. ej. swappiness con zram).
- Los features van en `tweaks/features.py` con `section="features"`,
  `root=True` y prefijo `feature.`; el decorador rechaza IDs duplicados y
  features sin `root=True` o sin ese prefijo. Si no son reversibles usa
  `revertible=False` y un `revert_hint` con instrucciones manuales.

### 5.3 Añadir un preset (`fedorautil/catalog/presets/<id>.toml`)

```toml
id = "mi-preset"
name = "Mi preset"
summary = "Qué incluye y para quién."
apps = []
features = ["feature.flathub"]
tweaks = ["dnf.parallel"]
[tweaks_by_desktop]
kde = ["kde.baloo"]
xfce = ["xfce.dark-theme"]
```

- `apps` instala apps; `features` y `tweaks` aplican ajustes (los features van
  en su lista y empiezan por `feature.`).
- `gaming` es **solo tweaks** (no instala apps ni features) por decisión de
  producto; no le añadas apps.
- Los presets se validan contra el catálogo real (`validate_catalog`).

### 5.4 Nueva operación del helper / acción de alto nivel

1. Define la constante `OP_*` en `core/models.py` y añádela a `ALL_OPS`.
2. Si es una acción de usuario nueva, añade `ACTION_*` a `ALL_ACTIONS`, su rama
   en `JobRunner.build_plan`, en `cli.py` (subcomando y `--help`), en la TUI
   (`tui/`) y, si aplica, en la web y `gui/` (no obligatorio para toda acción).
3. Implementa la ejecución en `helper._run_step` (root) o en `runner` (usuario).
4. Añade tests en `tests/test_runner.py`, `tests/test_helper.py`,
   `tests/test_web.py` y `tests/test_cli.py` según corresponda.

### 5.5 TUI (Textual)

- Debe funcionar con Textual 4.0 y 8.x (el CI instala la última; en local puede
  probarse con `python3-textual`).
- El foco lo gestiona la app (`AUTO_FOCUS = None`): al cambiar de pestaña se
  suelta el foco antes de activar la pestaña y se enfoca la lista después; no
  lo cambies sin correr `tests/test_tui.py`.
- Las pantallas modales se montan con `call_after_refresh` para evitar carreras
  en `on_mount`; los tests usan `App.run_test()` y `Pilot`.

### 5.6 Web local

- `web/server.py`: sin dependencias, `ThreadingHTTPServer` en `127.0.0.1`.
  Mantén token aleatorio, cookie `HttpOnly; SameSite=Strict`, comprobación de
  `Host` local, `Origin` + `X-FAU: 1` en POST y CSP sin inline.
- Un solo trabajo a la vez (`active_job`); los eventos van por SSE
  (`JobChannel`). El auto-apagado solo ocurre tras desconectarse la última
  pestaña y nunca con un trabajo en curso.
- `web/static/app.js` sin framework ni build; el DOM se construye con
  `textContent`/`createElement` (nada de `innerHTML` con datos del backend).
  Tras cambiar el HTML/JS, ejecuta `node --check` y `tests/test_web.py`.

## 6. GUI Rust + iced (`gui/`)

- **Arquitectura**: `main.rs` (CLI `--url`, `--check`, `--help`), `api.rs`
  (modelos serde + cliente HTTP/SSE con `ureq` + arranque del backend),
  `app.rs` (estado, `Message`, `update`, suscripciones, vistas y diálogos),
  `icons.rs` (iconos SVG incrustados y teñido), `theme.rs` (paleta oscura,
  estilos y fuentes Inter).
- **Backend**: la GUI arranca `fedorautil web --no-browser --port 0 --no-shutdown`
  (o `python3 -m fedorautil …` desde la raíz del repo) si no se le pasa
  `--url`; el hijo se mata en `Drop for Backend`. Canjea `?token=` por la cookie
  `fau_session` con `GET /?token=…` sin seguir el redirect.
- **Renderer**: `wgpu` (principal) + `tiny-skia` (fallback por CPU). `tiny-skia`
  en iced 0.13 usa *damage tracking* y en Xvfb deja artefactos al cambiar de
  diálogo; no son un fallo de la lógica. Si tocas vistas, comprueba en CI y,
  cuando sea posible, en Fedora real.
- **Tema**: siempre oscuro (`theme::dark_theme()`), sin `auto-detect-theme`.
  La paleta vive en `theme.rs`; úsala en lugar de colores literales.
- **Tipografía**: Inter (Regular, Medium, SemiBold, Bold) incrustada desde
  `assets/fonts/` con `include_bytes!` (licencia OFL en
  `assets/fonts/Inter-LICENSE.txt`); `theme::body_font()`, `medium_font()`,
  `semibold_font()`, `bold_font()`. Los logs e identificadores usan
  `Font::MONOSPACE`. Registra las fuentes en `app::run` (`.font(...)` y
  `.default_font(...)`).
- **Iconos**: set SVG en `assets/icons/` (rejilla 24×24, `stroke="#FFFFFF"`,
  `stroke-width="1.8"`, `stroke-linecap/linejoin="round"`, sin `<text>`), que
  iced tiñe con `svg::Style { color }`. Sigue las HIG de Apple: metáforas
  simples, mismo lenguaje visual, siempre acompañados de etiqueta o título, y
  estados por color/fondo. Para añadir uno: crea el SVG, añade la variante a
  `icons::Icon`, su `include_str!` y súmalo a `ALL` en los tests de
  `icons.rs`; usa `icons::icon` / `icons::app_mark` (módulo `icons.rs`) y los
  helpers privados `icon_tile` / `badge_icon` de `app.rs`. La única pieza a
  color es la marca de la app.
- **Pruebas**: `cargo test --locked` (en CI). Cubre parseo de URL/SSE/JSON,
  búsqueda, plan sin pasos, etiquetas, tonos de mensaje, iconos y fuentes.
  No hay pruebas de UI interactiva en CI.
- **Cambios en la API**: si el backend añade campos, actualiza los structs de
  `api.rs` con `#[serde(default)]` y añade un test de deserialización.
- **Artefactos**: `ci.yml` publica `fedorautil-gui-linux-x86_64` y
  `fedorautil-gui-linux-aarch64`; ambos son binarios dinámicos contra glibc.

## 7. Seguridad y datos

- Rutas de usuario: `~/.local/state/fedorautil/` (`history.jsonl`,
  `logs/<job>.log`) y `~/.local/share/fedorautil/backups/<job>/`. Root:
  `/var/lib/fedorautil/` (permisos 0700).
- `undo` invierte los pasos ejecutados con éxito del último trabajo reversible
  (o del indicado). Las features `revertible=False` lo dicen con instrucciones.
- No añadas endpoints que ejecuten comandos arbitrarios ni parámetros que
  acaben en `sh -c`; todos los comandos se construyen como listas `argv`.
- En la web, el token va en la URL una sola vez y se cambia por cookie; no lo
  escribas en logs ni en el DOM (salvo la impresión única de la URL en consola).
- El helper valida `job_id` estricto (sin `.`/`..`), que el sistema sea Fedora
  tradicional con dnf, el `desktop` opcional del payload, los `requires` de
  apps/tweaks y que `user` coincida con `PKEXEC_UID`/`SUDO_UID` si existen.

## 8. Pruebas, CI y validación pendiente

`.github/workflows/ci.yml` ejecuta en cada push/PR:

1. `python`: tests unittest con Textual y `-W error::RuntimeWarning` + `node --check`.
2. `gui`: Rust estable, `cargo test --locked`, `cargo build --release --locked`
   (x86_64) y artefacto.
3. `gui-aarch64`: compilación cruzada `aarch64-unknown-linux-gnu` con
   `gcc-aarch64-linux-gnu` y artefacto.

**Pendiente de validar en Fedora real** (matriz de VMs Fedora KDE + Xfce,
versión actual y anterior): comandos reales (`dnf5`, `flatpak`, `rpm`,
`systemctl`, `kwriteconfig6/kreadconfig6`, `xfconf-query`, `dbus-send`,
`usermod`, `journalctl`), `pkexec` con agente polkit y `sudo` por SSH,
instalación/desinstalación de apps, efectos de cada tweak y el RPM
(`packaging/fedorautil.spec`, aún sin construir). La GUI con `wgpu` sobre Mesa
tampoco se ha probado en Fedora.

## 9. Flujo de trabajo recomendado

1. Lee este archivo y, si tocas la GUI, `gui/README.md` y `docs/linutil.md`.
2. Haz cambios pequeños y cohesivos; actualiza tests y documentación en el
   mismo cambio.
3. Verifica en local lo que no sea Rust (tests Python, `node --check`); para
   Rust, haz push y espera a que **los tres jobs de CI estén en verde**.
4. Actualiza capturas de `gui/screenshots/` solo si vienen del binario de CI y
   reflejan la UI actual.
5. Al cambiar la versión, hazlo en `pyproject.toml`, `fedorautil/__init__.py`,
   `gui/Cargo.toml`, `gui/Cargo.lock` y `packaging/fedorautil.spec` (Version y
   changelog); etiqueta `vX.Y.Z` (el workflow se dispara con tags).
6. Mensajes de commit en español, imperativos y concretos; no mezcles cambios
   de producto con refactors grandes no relacionados.
