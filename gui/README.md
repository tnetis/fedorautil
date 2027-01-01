# Fedorautil GUI — Rust + iced (modo oscuro)

Cliente de escritorio para Fedorautil escrito en **Rust + iced 0.13** con un
tema oscuro propio (`Fedorautil Dark`, siempre oscuro, sin depender del tema
del sistema). Habla con el backend local de Fedorautil (`fedorautil web`) por
HTTP y SSE: no duplica la lógica del motor, solo lo pinta y le pide planes.

## Qué hace

- **Instalar / Features / Tweaks**: búsqueda incremental, lista con estado
  (`instalado` / `aplicado`, `root`, riesgo, `solo Xfce`…), selección múltiple
  con un clic y selector **Catálogo / DNF confiable** (solo paquetes de Fedora
  oficial o RPM Fusion; las apps sin esa alternativa quedan deshabilitadas en
  modo DNF), panel de detalles (resumen, estado, método, riesgo, impacto,
  requisitos, flags de sesión/reinicio, reversibilidad).
- **Ajustes**: tarjeta del sistema, presets con botón *Aplicar preset*,
  mantenimiento (actualizar DNF/Flatpak, limpiar el sistema, deshacer último
  cambio) e historial reciente.
- **Confirmación**: antes de ejecutar se muestra el plan con pasos, metadatos
  inline de riesgo/impacto/root, avisos y notas; `Esc` cancela.
- **Ejecución en vivo**: diálogo de trabajo con el log por SSE (eventos
  `step_started`, `log`, `step_finished`, `finished`) y diálogo de resultado
  final con pasos OK/fallidos, avisos de reinicio/relogin y ruta del log.
- **Modo oscuro**: paleta fija (#0f141b de fondo, paneles #171e28/#1c2431,
  acento iris #a78bfa, OK #5fd08f, aviso #f0c04f, error #ff8178).

## Capturas

Tomadas del binario release compilado en GitHub Actions (artefacto aarch64)
ejecutado bajo Xvfb con el backend Fedorautil simulado.

![Vista principal](screenshots/main.png)

| Tweaks | Ajustes |
|---|---|
| ![Tweaks](screenshots/tweaks.png) | ![Ajustes](screenshots/settings.png) |

| Confirmar plan | Ejecutando |
|---|---|
| ![Confirmar plan](screenshots/confirm.png) | ![Ejecutando](screenshots/job.png) |

![Resultado](screenshots/result.png)

## Teclado

- `/` o `Ctrl+F`: enfocar la búsqueda.
- `↑` / `↓`: mover el foco de la lista (el detalle se actualiza).
- `Enter`: marcar/desmarcar el elemento enfocado o confirmar/cerrar diálogos.
- `Ctrl+Enter`: aplicar la selección actual.
- `Ctrl+M`: alternar Catálogo / DNF confiable en Instalar.
- `Ctrl+1`…`Ctrl+4`: cambiar de pestaña; `Ctrl+Z`: deshacer; `Esc`: salir de la búsqueda o cerrar diálogo.

## Iconos y estilo visual

Set propio de 28 iconos SVG monocromos en `gui/assets/icons/`, incrustados en
el binario con `include_str!` y teñidos en tiempo de ejecución con el color del
texto o el color semántico (acierto, aviso, error, acento). El diseño sigue las
[Human Interface Guidelines de Apple sobre iconos](https://developer.apple.com/design/human-interface-guidelines/icons):

![Set de iconos de Fedorautil](assets/icons/preview.png)

- **Un solo lenguaje visual**: rejilla común de 24×24, trazo de 1.8 px con
  extremos y uniones redondeados, mismo nivel de detalle y perspectiva en los
  27 iconos de interfaz.
- **Metáforas sencillas y reconocibles**, sin texto dentro del icono:
  descargar (Instalar), cubo (Features), deslizadores (Tweaks), engranaje
  (Ajustes), lupa (buscar), escudo/candado (root), triángulo (riesgo),
  monitor (escritorio), etc.
- **Siempre con etiqueta**: los iconos acompañan a texto en botones, pestañas,
  filas, metadatos inline y campos de detalle; los estados nunca dependen solo
  del icono o del color (cada estado lleva icono + palabra, sin píldoras).
- **Tamaño óptico según el soporte**: 11–16 px en metadatos y botones, 16–18 px
  en pestañas y listas, 20–40 px en cabeceras de diálogo y 36–40 px para la marca.
- **Estados por color y superficie**, sin duplicar iconos: pestaña activa con
  acento, selección con `check-circle`, disponibles en gris y no disponibles
  atenuados; la única pieza a color es la marca de la app (cuadrado redondeado
  con degradado y la «F»).
- Las acciones del plan muestran un icono por tipo de paso (instalar, aplicar,
  revertir, actualizar DNF/Flatpak, limpiar) en una ficha de color suave; los
  avisos de root, sesión y reinicio usan candado, salida y encendido.

## Tipografía: Inter

La interfaz usa **Inter** (Regular, Medium, SemiBold y Bold), incrustada en el
binario desde `assets/fonts/` con `include_bytes!` y licencia SIL Open Font
License 1.1 (`assets/fonts/Inter-LICENSE.txt`). Se registra en `app::run` con
`.font(...)` y `.default_font(theme::body_font())`:

- texto normal → `theme::body_font()` (Inter Regular);
- etiquetas de botones → `theme::medium_font()` (Inter Medium);
- títulos y pestañas → `theme::bold_font()` (Inter Bold);
- logs, comandos e identificadores → monoespaciada del sistema
  (`Font::MONOSPACE`).

Así la GUI se ve igual en cualquier Fedora aunque no estén instaladas las
fuentes del sistema (solo necesita alguna fuente monoespaciada para los logs).

## Cómo funciona

```text
fedorautil-gui
   │  (si no se pasa --url) arranca: fedorautil web --no-browser --port 0 --no-shutdown
   │                                  (o python3 -m fedorautil … desde el checkout)
   ▼
POST/GET 127.0.0.1:PUERTO  ── cookie fau_session + cabecera X-FAU ──►  motor Fedorautil (Python)
   │  GET  /api/state                 estado + catálogo + detecciones
   │  POST /api/plan                  plan sin ejecutar
   │  POST /api/jobs                  inicia trabajo (un solo trabajo a la vez)
   └─ GET  /api/jobs/<id>/events SSE  log en vivo (streaming)
```

- El backend se queda en Python: catálogo TOML, planes, helper root,
  backups, `undo`, etc. La GUI solo consume su API local (igual que la web).
- El proceso hijo del backend se mata al cerrar la GUI (`Drop` de `Backend`).
- Al conectar, se canjea el `?token=…` de la URL por la cookie `fau_session`
  (`GET /?token=…` sin seguir el redirect) y se usa en todas las peticiones.

## Compilar y ejecutar

La compilación y los tests se hacen en **GitHub Actions**
(`.github/workflows/ci.yml`, job `gui`): en cada push se ejecuta `cargo test
--locked` y `cargo build --release --locked` en `ubuntu-latest` y se sube el
binario como artefacto **`fedorautil-gui-linux-x86_64`** (pestaña *Actions* →
última ejecución → *Artifacts*). No hace falta compilar en local.

Requisitos si quieres compilarlo tú: Rust estable (el `Cargo.lock` actual pide
1.88+), el repositorio de Fedorautil (Python) para el backend y una fuente
monoespaciada del sistema para los logs (Inter va incrustada en el binario).

```bash
# Desde la raíz del repositorio:
cargo run --release --manifest-path gui/Cargo.toml
# o directamente el binario:
cargo build --release --manifest-path gui/Cargo.toml
./gui/target/release/fedorautil-gui
```

El renderer principal es **wgpu** (con `tiny-skia` como fallback por CPU): en
Fedora con Mesa usa la GPU y evita los artefactos de *damage tracking* que el
renderer `tiny-skia` de iced 0.13 mostraba en Xvfb al cambiar de diálogo.

Opciones:

```bash
fedorautil-gui --url 'http://127.0.0.1:8765/?token=…'   # usar un `fedorautil web --no-browser --no-shutdown` ya abierto
fedorautil-gui --check [--url …]                        # prueba de humo sin ventana: conecta, lee estado y calcula un plan
FEDORAUTIL_BACKEND='python3 -m fedorautil' fedorautil-gui  # comando alternativo para el backend
```

> En este entorno de desarrollo (Alpine sin pantalla) la GUI se probó con
> Xvfb + tiny-skia (render por CPU) y un backend simulado: se verificaron la
> carga de estado, selección, plan, confirmación, ejecución con log SSE,
> resultado, pestañas y pellets. **Falta probarla en un Fedora real con KDE
> Plasma/Xfce** y empaquetarla como RPM.

## Pruebas

```bash
cd gui
cargo test          # 19 pruebas: URL/token, SSE, JSON de estado/plan, búsqueda, etiquetas, tema oscuro, iconos y fuentes Inter
```

La prueba de integración sin ventana contra el backend real simulado:

```bash
python3 /tmp/serve_fake.py &                       # backend Fedorautil (ver tests/support.py)
fedorautil-gui --check --url "$(cat /tmp/backend_url.txt)"
# Fedorautil 0.1.0 · Fedora Linux 44 · KDE Plasma (soporte: sí)
# apps: 46 · features: 6 · tweaks: 10 · presets: 4 · puede deshacer: false
# plan «install firefox»: 2 paso(s) pendiente(s) · feature.flathub → firefox
```

## Estructura

```text
gui/
├── Cargo.toml, Cargo.lock
├── src/
│   ├── main.rs    # CLI (--url, --check, --help), arranque de iced
│   ├── api.rs     # modelos JSON, cliente HTTP/SSE (ureq), spawn del backend, tests
│   ├── app.rs     # estado, mensajes, update, suscripciones, vistas y diálogos
│   ├── icons.rs   # iconos SVG incrustados, tintado y tests del set
│   └── theme.rs   # paleta oscura, fuentes Inter y estilos de widgets
├── assets/icons/  # 28 SVG (27 iconos + app-mark, rejilla 24×24, trazo 1.8) + preview.png
├── assets/fonts/  # Inter Regular/Medium/SemiBold/Bold + licencia OFL
└── screenshots/   # capturas del binario de CI con el set de iconos
```

## Pendiente / ideas

- Validar en Fedora KDE/Xfce reales (y con escalado HiDPI / Wayland).
- **Renderer:** el `Cargo.toml` activa `wgpu` + `tiny-skia` (fallback). Las
  capturas se tomaron en Xvfb (sin GPU); con `wgpu` sobre Mesa en Fedora real
  está pendiente de confirmar el resultado.
- Empaquetar en RPM/COPR (el crate usa ~200 dependencias; Fedora exige
  vendorizarlas con `rust2rpm` o usar COPR; alternativa: empaquetar el binario
  compilado).
- Persistencia del último backend y lista virtualizada si el catálogo crece mucho.
- Reemplazar el backend Python por un núcleo Rust si se quiere un binario único
  (ver la conversación de diseño: el contrato JSON ya está aislado en `api.rs`).
