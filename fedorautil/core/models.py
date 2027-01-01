"""Modelos de datos compartidos entre el núcleo y los frontends."""

from __future__ import annotations

import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Any


# Operaciones atómicas que sabe ejecutar el motor y el helper root.
OP_APP_INSTALL = "app.install"
OP_APP_REMOVE = "app.remove"
OP_APP_INSTALL_DNF = "app.install.dnf"
OP_APP_REMOVE_DNF = "app.remove.dnf"
OP_TWEAK_APPLY = "tweak.apply"
OP_TWEAK_REVERT = "tweak.revert"
OP_UPDATE_DNF = "update.dnf"
OP_UPDATE_FLATPAK = "update.flatpak"
OP_CLEANUP = "maintenance.cleanup"

ALL_OPS = {
    OP_APP_INSTALL,
    OP_APP_REMOVE,
    OP_APP_INSTALL_DNF,
    OP_APP_REMOVE_DNF,
    OP_TWEAK_APPLY,
    OP_TWEAK_REVERT,
    OP_UPDATE_DNF,
    OP_UPDATE_FLATPAK,
    OP_CLEANUP,
}

APP_METHOD_AUTO = "auto"
APP_METHOD_DNF = "dnf"
APP_METHODS = (APP_METHOD_AUTO, APP_METHOD_DNF)

# Acciones de alto nivel que entienden la CLI, la web y la TUI.
ACTION_INSTALL = "install"
ACTION_REMOVE = "remove"
ACTION_APPLY = "apply"
ACTION_REVERT = "revert"
ACTION_UPDATE = "update"
ACTION_PRESET = "preset"
ACTION_UNDO = "undo"
ACTION_CLEANUP = "cleanup"

ALL_ACTIONS = {
    ACTION_INSTALL,
    ACTION_REMOVE,
    ACTION_APPLY,
    ACTION_REVERT,
    ACTION_UPDATE,
    ACTION_PRESET,
    ACTION_UNDO,
    ACTION_CLEANUP,
}

DESKTOP_LABELS = {"kde": "KDE Plasma", "xfce": "Xfce", "unknown": "Desconocido"}

# Inspirado en las "task flags" de linutil: qué toca realmente cada acción.
IMPACT_LABELS = {
    "packages": "Paquetes",
    "repos": "Repositorios",
    "files": "Archivos",
    "services": "Servicios",
    "user": "Usuario y grupos",
    "desktop": "Config. del escritorio",
    "cache": "Caché",
}


@dataclass(frozen=True)
class DistroInfo:
    os_id: str
    os_name: str
    version_id: str
    variant_id: str
    desktop: str  # "kde" | "xfce" | "unknown"
    is_fedora: bool
    is_atomic: bool
    dnf: str | None  # "dnf5" | "dnf" | None
    has_flatpak: bool
    has_pkexec: bool
    has_sudo: bool
    supported: bool
    reason: str = ""

    @property
    def desktop_label(self) -> str:
        return DESKTOP_LABELS.get(self.desktop, self.desktop)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["desktop_label"] = self.desktop_label
        return data


@dataclass
class Step:
    op: str
    id: str
    title: str
    detail: str = ""
    root: bool = False
    skip: bool = False
    skip_reason: str = ""
    risk: str = "low"
    category: str = ""
    relogin: bool = False
    reboot: bool = False
    requires: tuple[str, ...] = ()
    impact: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["requires"] = list(self.requires)
        data["impact"] = list(self.impact)
        return data


@dataclass
class Plan:
    action: str
    ids: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    source: str = APP_METHOD_AUTO

    @property
    def pending(self) -> list[Step]:
        return [s for s in self.steps if not s.skip]

    @property
    def needs_root(self) -> bool:
        return any(s.root for s in self.pending)

    @property
    def relogin(self) -> bool:
        return any(s.relogin for s in self.pending)

    @property
    def reboot(self) -> bool:
        return any(s.reboot for s in self.pending)

    @property
    def is_empty(self) -> bool:
        return not self.pending

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "ids": list(self.ids),
            "steps": [s.to_dict() for s in self.steps],
            "warnings": list(self.warnings),
            "notes": list(self.notes),
            "source": self.source,
            "pending_count": len(self.pending),
            "needs_root": self.needs_root,
            "relogin": self.relogin,
            "reboot": self.reboot,
        }


def new_job_id() -> str:
    """Identificador corto, ordenable por fecha y difícil de adivinar."""
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
