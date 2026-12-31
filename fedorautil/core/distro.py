"""Detección de la distribución, edición y entorno de escritorio."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Callable, Mapping

from .models import DistroInfo

SUPPORTED_DESKTOPS = ("kde", "xfce")
ATOMIC_VARIANTS = {"silverblue", "kinoite", "sericea", "onyx", "bazzite", "bluefin", "aurora"}
ATOMIC_MARKERS = ("/run/ostree-booted", "/run/ostree")
FEDORA_SPINS = {"xfce", "kde", "plasma"}


def read_os_release(path: str | os.PathLike[str] = "/etc/os-release") -> dict[str, str]:
    """Lee /etc/os-release en un diccionario (tolera comillas y líneas vacías)."""
    data: dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        data[key.strip()] = value
    return data


def _detect_desktop(env: Mapping[str, str], variant_id: str) -> str:
    current = env.get("XDG_CURRENT_DESKTOP", "") or env.get("DESKTOP_SESSION", "")
    tokens = {t.strip().lower() for t in current.replace(":", ";").split(";") if t.strip()}
    if tokens & {"kde", "plasma"}:
        return "kde"
    if "xfce" in tokens:
        return "xfce"
    variant = variant_id.lower()
    if variant in {"kde", "plasma"} or "kde" in variant:
        return "kde"
    if "xfce" in variant:
        return "xfce"
    return "unknown"


def detect_distro(
    *,
    os_release_path: str | os.PathLike[str] = "/etc/os-release",
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    path_exists: Callable[[str], bool] = os.path.exists,
) -> DistroInfo:
    """Detecta Fedora, edición/DE, atomicidad y herramientas disponibles."""
    env = dict(os.environ if env is None else env)
    osr = read_os_release(os_release_path)

    os_id = osr.get("ID", "").lower()
    os_name = osr.get("PRETTY_NAME") or osr.get("NAME") or "Desconocido"
    version_id = osr.get("VERSION_ID", "").strip()
    variant_id = osr.get("VARIANT_ID", "").strip()
    is_fedora = os_id == "fedora"
    desktop = _detect_desktop(env, variant_id)

    atomic = any(path_exists(marker) for marker in ATOMIC_MARKERS) or variant_id.lower() in ATOMIC_VARIANTS
    if not atomic:
        atomic = which("rpm-ostree") is not None or which("bootc") is not None

    dnf = "dnf5" if which("dnf5") else ("dnf" if which("dnf") else None)
    has_flatpak = which("flatpak") is not None
    has_pkexec = which("pkexec") is not None
    has_sudo = which("sudo") is not None

    reasons: list[str] = []
    if not is_fedora:
        reasons.append("Distribución no soportada: se esperaba Fedora.")
    elif atomic:
        reasons.append(
            "Las ediciones atómicas (Silverblue/Kinoite/Bazzite) no están soportadas en esta versión."
        )
    elif desktop not in SUPPORTED_DESKTOPS:
        reasons.append("Entorno de escritorio no soportado: se requiere KDE Plasma o Xfce.")
    if is_fedora and dnf is None:
        reasons.append("No se encontró el comando dnf ni dnf5.")

    supported = not reasons
    return DistroInfo(
        os_id=os_id,
        os_name=os_name,
        version_id=version_id,
        variant_id=variant_id,
        desktop=desktop,
        is_fedora=is_fedora,
        is_atomic=atomic,
        dnf=dnf,
        has_flatpak=has_flatpak,
        has_pkexec=has_pkexec,
        has_sudo=has_sudo,
        supported=supported,
        reason=" ".join(reasons),
    )


def desktop_compatible(desktops: tuple[str, ...], desktop: str) -> bool:
    """¿El tweak/app aplica al escritorio detectado? Sin restricción = todos."""
    if not desktops:
        return True
    return desktop in desktops
