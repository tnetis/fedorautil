"""Contrato común de los tweaks y registro global."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar, TypeVar

from .context import Context
from .errors import TweakError
from .models import IMPACT_LABELS

SECTIONS = ("tweaks", "features")
RISKS = ("low", "medium", "high")
DESKTOPS = ("kde", "xfce")
TWEAK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


@dataclass(frozen=True)
class TweakMeta:
    id: str
    title: str
    summary: str
    section: str = "tweaks"  # tweaks | features
    category: str = "sistema"
    desktops: tuple[str, ...] = ()
    root: bool = True
    risk: str = "low"
    requires: tuple[str, ...] = ()
    relogin: bool = False
    reboot: bool = False
    revertible: bool = True
    revert_hint: str = ""
    impact: tuple[str, ...] = ()

    def applies_to(self, desktop: str) -> bool:
        return not self.desktops or desktop in self.desktops

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["desktops"] = list(self.desktops)
        data["requires"] = list(self.requires)
        data["impact"] = list(self.impact)
        return data


T = TypeVar("T", bound=type)


def tweak(**kwargs: Any):
    """Decorador que valida metadatos y registra la clase en TWEAK_REGISTRY."""
    meta = TweakMeta(**kwargs)
    if not TWEAK_ID_RE.fullmatch(meta.id):
        raise ValueError(f"id de tweak inválido: {meta.id!r}")
    if meta.id in TWEAK_REGISTRY:
        raise ValueError(f"ID de tweak duplicado: {meta.id}")
    if meta.section not in SECTIONS:
        raise ValueError(f"{meta.id}: sección inválida {meta.section!r}")
    if meta.section == "features":
        if not meta.root:
            raise ValueError(f"{meta.id}: un feature debe declarar root=True")
        if not meta.id.startswith("feature."):
            raise ValueError(f"{meta.id}: un feature debe empezar por «feature.»")
    if meta.risk not in RISKS:
        raise ValueError(f"{meta.id}: riesgo inválido {meta.risk!r}")
    for desktop in meta.desktops:
        if desktop not in DESKTOPS:
            raise ValueError(f"{meta.id}: escritorio inválido {desktop!r}")
    for item in meta.impact:
        if item not in IMPACT_LABELS:
            raise ValueError(f"{meta.id}: impacto inválido {item!r}")

    def decorator(cls: T):
        if meta.id in TWEAK_REGISTRY:
            raise ValueError(f"ID de tweak duplicado: {meta.id}")
        cls.meta = meta
        TWEAK_REGISTRY[meta.id] = cls
        return cls

    return decorator


class Tweak:
    """Un tweak es una capacidad reversible con detección de estado real.

    Las subclases definen detect() (¿ya está aplicado?), apply() y revert().
    """

    meta: ClassVar[TweakMeta]

    def detect(self, ctx: Context) -> bool:  # pragma: no cover - contrato
        raise NotImplementedError

    def apply(self, ctx: Context) -> None:  # pragma: no cover - contrato
        raise NotImplementedError

    def revert(self, ctx: Context) -> None:
        hint = f" {self.meta.revert_hint}" if self.meta.revert_hint else ""
        raise TweakError(f"«{self.meta.title}» no se puede revertir automáticamente.{hint}")


TWEAK_REGISTRY: dict[str, type[Tweak]] = {}


def get_tweaks() -> dict[str, type[Tweak]]:
    """Importa los packs y devuelve el registro completo."""
    from .. import tweaks as _packs  # noqa: F401  (registra al importar)

    return dict(TWEAK_REGISTRY)
