# Revisión de Linutil (Chris Titus Tech) aplicada a Fedorautil

Revisión hecha el 31 de diciembre de 2026 sobre la rama `main` de
<https://github.com/ChrisTitusTech/linutil> (~5.4k estrellas en esa fecha).
Linutil es una TUI en Rust con un catálogo de scripts shell por categorías
(Applications Setup, Gaming, Security, System Setup, Utilities). Su spec
(`SPEC.md`) define el modelo: metadatos por entrada (`tab_data.toml`), flags de
impacto (`task_list`), precondiciones (`command_exists`, variables de entorno,
archivos), búsqueda, multi-selección en cola, confirmación, log guardable y
temas.

No se ha copiado código de Linutil ni de WinUtil: solo se han tomado ideas de
diseño y se han reescrito para el modelo declarativo de Fedorautil (catálogo
TOML + tweaks Python con `detect/apply/revert`).

## Ideas de Linutil adoptadas ya en Fedorautil

| Idea de Linutil | Dónde está en Fedorautil |
|---|---|
| Flags de impacto por tarea (`task_list`: paquetes, archivos, servicios, kernel…) | Metadato `impact` en cada tweak y en cada paso del plan; se muestra en la TUI, en la web y en el diálogo de confirmación (`Paquetes`, `Repositorios`, `Archivos`, `Servicios`, `Usuario y grupos`, `Config. del escritorio`, `Caché`). |
| Búsqueda con `/`, multi-selección y cola de tareas | TUI (Textual) y web: búsqueda incremental, marcar varios elementos y aplicar en un solo trabajo con una única petición de root. Los presets actúan como colas predefinidas. |
| Confirmación antes de ejecutar | `ConfirmScreen` en la TUI y diálogo de confirmación en la web con pasos, riesgos, impacto, avisos y notas; `--dry-run` en la CLI. |
| Filtrado según el sistema (`preconditions`) | Filtro por escritorio (KDE/Xfce) en tweaks y apps, detección de Fedora tradicional frente a atómica y bloqueo de acciones en sistemas no soportados. |
| Guardar el log de la tarea | Cada trabajo escribe `~/.local/state/fedorautil/logs/<job_id>.log` con la misma salida que se ve en la interfaz; el historial JSONL lo enlaza. |
| Temas en la TUI (`t`) | `t` cicla los temas integrados de Textual; también funciona en la TUI de Fedora. |
| Limpieza del sistema (`system-cleanup.sh`) | Acción `cleanup` (`fedorautil cleanup`): `dnf clean all`, `dnf autoremove -y`, `flatpak uninstall --unused -y` y `journalctl --vacuum-time=7d`. Disponible en TUI (Ajustes), web (Ajustes), CLI y API. |
| Actualización del sistema (`system-update.sh`) | Acción `update`: `dnf upgrade --refresh -y` y `flatpak update -y --noninteractive`, por componente o todo. |
| RPM Fusion + códecs (`rpm-fusion-setup.sh`, `multimedia-codecs.sh`) | Features `feature.rpmfusion-free`, `feature.rpmfusion-nonfree` y `feature.codecs`. Fedorautil va un paso más allá: `codecs` hace el swap `ffmpeg-free → ffmpeg` e instala `gstreamer1-plugins-bad-freeworld` y `gstreamer1-plugins-ugly`, y declara sus dependencias para que el plan las aplique en orden. |
| Virtualización (`fedora/virtualization.sh`) | Feature `feature.virtualization` (@virtualization, libvirtd, grupos libvirt/kvm, aviso de cerrar sesión). |
| Configuración de DNF (`configure-dnf.sh`) | Tweaks `dnf.parallel` y `dnf.weak-deps` editando `/etc/dnf/dnf.conf` por clave, conservando comentarios y con backup. |

## Buenas candidatas para las siguientes fases

| Script de Linutil | Qué aportaría | Cómo encajaría en Fedorautil |
|---|---|---|
| `fedora/fedora-upgrade.sh` | Actualizar a la siguiente versión de Fedora con `dnf system-upgrade` (en dnf5 es parte del núcleo; en dnf4 requiere `dnf-plugin-system-upgrade`) y tareas post-upgrade (`autoremove`, `distro-sync`). | Nueva acción `upgrade`: `fedorautil upgrade [--release N]`, con descarga (`system-upgrade download --releasever=N -y`) y paso separado de reinicio (`system-upgrade reboot`). En TUI/web, confirmación reforzada (no reversible, exige sistema actualizado). El helper ya soporta añadir ops nuevas. |
| `fedora/nvidia-proprietary-driver-setup.sh`, `gpu-driver.sh` | Instalar `akmod-nvidia` + `xorg-x11-drv-nvidia-cuda` y comprobar que el módulo compila (`modinfo -F version nvidia`). | Feature `feature.nvidia` con precondición de hardware (GPU NVIDIA vía `lspci -nn`), `requires` de RPM Fusion Nonfree, `reboot=True`, `revertible=False` y aviso de Secure Boot. Para AMD/Intel no hace falta: Fedora ya usa Mesa. Requiere añadir precondiciones de hardware al modelo de tweaks. |
| `fedora/rpm-fusion-setup.sh` (parte restante) | Habilita `fedora-cisco-openh264`, instala `rpmfusion-*-appstream-data` y ofrece los repos *tainted*. | Ampliar `feature.rpmfusion-*` con `config-manager setopt`/`--set-enabled` según dnf5/dnf4 (pendiente de probar en VMs Fedora) y añadir un feature separado `feature.rpmfusion-tainted` de riesgo medio. |
| `fedora/fedora-btrfs-assistant.sh` | Btrfs Assistant + snapper para instantáneas y rollback (Fedora usa btrfs por defecto). | Feature `feature.btrfs-snapshots` (instala `btrfs-assistant`/`snapper`,habilita `snapper-timeline.timer`…). Buen complemento al `undo` actual, que solo revierte tweaks, no paquetes del sistema. |
| `security/firewalld-baselines.sh` | Reglas base de firewalld y límite de intentos SSH. | No abrir HTTP/HTTPS por defecto (principio de mínimo privilegio). Sí un tweak `security.ssh-rate-limit` con regla `recent`/`nft` reversible; y exponer `firewall-cmd --list-all` en diagnósticos. |
| `security/lynis-audit.sh`, `security/rkhunter-scan.sh` | Auditoría bajo demanda (instala, ejecuta, guarda log y ofrece desinstalar). | Acciones de solo lectura en una futura pestaña/CLI `audit`: `fedorautil audit lynis|rkhunter`. Encajan con el log por trabajo; no deben ser tweaks persistentes. |
| `utils/auto-login.sh` | Autologin en LightDM (Xfce) y SDDM (KDE). | Tweak de riesgo alto con parámetro `usuario` (habría que añadir parámetros a los tweaks y a la UI). Probablemente mejor como opción avanzada y con aviso claro. |
| `utils/timeshift.sh` | Instantáneas con Timeshift. | Timeshift no está en los repos de Fedora; se descarta a favor de Btrfs Assistant/snapper. |
| `utils/numlock.sh` | Activar NumLock al arrancar con un servicio systemd. | Tweak `systemd.numlock` pequeño y reversible; baja prioridad, útil sobre todo en escritorio. |
| `utils/ssh.sh` | Asistente para `~/.ssh/config`, claves y copia de clave a hosts. | Es un flujo interactivo, no un tweak declarativo. Fuera de alcance salvo como utilidad aparte. |
| `utils/locale-setup.sh` | Configurar locale/teclado. | En Fedora se hace con `localectl`; posible tweak de idioma si se añaden parámetros. Baja prioridad. |
| `applications-setup/setup-flatpak.sh` | Instalar Flatpak y Flathub. | Ya cubierto por `feature.flathub` (Fedora no necesita el backend extra de Discover/GNOME Software que sí pide Linutil en Debian/Ubuntu). |
| `utils/ollama.sh`, `utils/ramalama.sh` | Herramientas locales de IA. | Podrían entrar como apps con instalador propio, fuera del modelo dnf/Flatpak/COPR actual. No prioritario. |

## Descartado (y por qué)

- **`fstrim-setup.sh`**: en Fedora `fstrim.timer` ya viene habilitado por defecto; un tweak aparecería casi siempre como «ya aplicado». No aporta salvo en instalaciones raras.
- **`zram-setup.sh`**: `zram-generator-defaults` ya está activo en Fedora (incluidos los spins); reescribir `/etc/systemd/zram-generator.conf` o bajar `vm.swappiness` a ciegas puede empeorar el comportamiento con zram.
- **`pipewire-setup.sh`**: PipeWire + WirePlumber son el estándar en Fedora KDE/Xfce desde hace años.
- **`remove-snaps.sh`**: específico de Ubuntu, no aplica.
- **`desktop-environments.sh` / `desktop-environments-uninstall.sh`**: instalar/desinstalar escritorios completos no encaja con una herramienta para KDE/Xfce ya instalados.
- **`utils/create-bootable-usb.sh`**: descartado por decisión del proyecto.
- **`utils/monitor-control/*`, `wifi-control.sh`, `bluetooth-control.sh`, `service-control.sh`, `user-account-manager/*`**: gestión interactiva de hardware, servicios y cuentas. Son operaciones puntuales (no idempotentes ni con estado “aplicado/no aplicado” claro) y ya tienen su sitio en la configuración del sistema. No se van a convertir en scripts propios.
- **`global-theme.sh`, `kitty-setup.sh`, `alacritty-setup.sh`, `zsh-setup.sh`, `rofi-setup.sh`**: configuraciones de gustos personales (dotfiles); demasiado opinadas para el catálogo base. Podrían vivir como presets opcionales en el futuro.
- **`arch/*`, `debian/*`, `ubuntu/*`, `alpine/*`**: específicos de otras distros; Fedorautil solo soporta Fedora tradicional.

## Notas de robustez tomadas de `configure-dnf.sh`

Linutil edita `dnf.conf` con `awk`, rechaza archivos que no sean regulares y
usa escritura atómica con `chcon --reference` para conservar el contexto
SELinux. Fedorautil hoy escribe en el sitio (mismo inodo, conserva permisos y
etiqueta) con backup previo del archivo original. Como endurecimiento futuro:
rechazar rutas que no sean archivos regulares y resolver enlaces simbólicos de
forma explícita.
