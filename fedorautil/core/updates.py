"""Actualizaciones del sistema y de Flatpak."""

from __future__ import annotations

from .context import Context
from .models import OP_CLEANUP, OP_UPDATE_DNF, OP_UPDATE_FLATPAK, DistroInfo

UPDATE_DNF = "dnf"
UPDATE_FLATPAK = "flatpak"

# Mantenimiento (inspirado en system-cleanup.sh de linutil, adaptado a Fedora).
CLEANUP_INFO: dict[str, str] = {
    "id": "cleanup",
    "op": OP_CLEANUP,
    "title": "Limpieza del sistema",
    "summary": (
        "Elimina la caché de DNF, los paquetes huérfanos, los runtimes Flatpak sin usar y las "
        "entradas del diario con más de 7 días. No toca tu configuración ni tus archivos personales."
    ),
    "detail": "dnf clean all · dnf autoremove -y · flatpak uninstall --unused -y · journalctl --vacuum-time=7d",
}

UPDATE_COMPONENTS: list[dict[str, str]] = [
    {
        "id": UPDATE_DNF,
        "op": OP_UPDATE_DNF,
        "title": "Paquetes del sistema (DNF)",
        "summary": "Actualiza todos los paquetes RPM instalados y el sistema base con dnf upgrade --refresh.",
        "detail": "dnf upgrade --refresh -y",
    },
    {
        "id": UPDATE_FLATPAK,
        "op": OP_UPDATE_FLATPAK,
        "title": "Aplicaciones Flatpak",
        "summary": "Actualiza las aplicaciones y runtimes Flatpak instalados.",
        "detail": "flatpak update -y --noninteractive",
    },
]

UPDATE_BY_ID = {c["id"]: c for c in UPDATE_COMPONENTS}


def list_components() -> list[dict[str, str]]:
    return [dict(c) for c in UPDATE_COMPONENTS]


def skip_reason(ctx: Context, component: str) -> str | None:
    """Motivo por el que una actualización no aplica en este sistema, o None."""
    if component == UPDATE_FLATPAK and not ctx.rpm_installed("flatpak"):
        return "Flatpak no está instalado."
    if component == UPDATE_DNF and not ctx.distro.dnf:
        return "No se encontró dnf ni dnf5."
    return None


def run_update(ctx: Context, component: str) -> None:
    if component == UPDATE_DNF:
        ctx.run([ctx.dnf, "upgrade", "--refresh", "-y"])
    elif component == UPDATE_FLATPAK:
        ctx.run(["flatpak", "update", "-y", "--noninteractive"])
    else:
        raise ValueError(f"Componente de actualización desconocido: {component!r}")


def run_cleanup(ctx: Context) -> None:
    ctx.run([ctx.dnf, "clean", "all"])
    ctx.run([ctx.dnf, "autoremove", "-y"])
    if ctx.rpm_installed("flatpak"):
        ctx.run(["flatpak", "uninstall", "--unused", "-y"])
    ctx.run(["journalctl", "--vacuum-time=7d"], check=False)
