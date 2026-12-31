"""Tweaks comunes a KDE Plasma y Xfce en Fedora."""

from __future__ import annotations

from ..core.context import Context
from ..core.tweak import Tweak, tweak

DNF_CONF = "/etc/dnf/dnf.conf"
JOURNALD_DROPIN = "/etc/systemd/journald.conf.d/90-fedorautil-limits.conf"
JOURNALD_CONTENT = "[Journal]\nSystemMaxUse=200M\nRuntimeMaxUse=100M\n"
WAIT_ONLINE_UNIT = "NetworkManager-wait-online.service"


@tweak(
    id="dnf.parallel",
    title="Descargas paralelas en DNF",
    summary=(
        "Permite que DNF descargue hasta 10 paquetes a la vez (max_parallel_downloads=10). "
        "Acelera instalaciones y actualizaciones con buena conexión."
    ),
    category="rendimiento",
    root=True,
    risk="low",
    impact=("files",),
)
class DnfParallel(Tweak):
    VALUE = "10"
    DEFAULT = "3"

    def detect(self, ctx: Context) -> bool:
        return (ctx.ini_value(DNF_CONF, "main", "max_parallel_downloads") or "").strip() == self.VALUE

    def apply(self, ctx: Context) -> None:
        ctx.set_ini(DNF_CONF, "main", "max_parallel_downloads", self.VALUE)

    def revert(self, ctx: Context) -> None:
        ctx.set_ini(DNF_CONF, "main", "max_parallel_downloads", self.DEFAULT)


@tweak(
    id="dnf.weak-deps",
    title="No instalar dependencias débiles",
    summary=(
        "Instala solo lo necesario (install_weak_deps=False) y omite paquetes recomendados. "
        "Ahorra espacio y descargas, pero algunas apps pueden quedarse sin funciones opcionales."
    ),
    category="rendimiento",
    root=True,
    risk="medium",
    impact=("files",),
)
class DnfWeakDeps(Tweak):
    def detect(self, ctx: Context) -> bool:
        value = (ctx.ini_value(DNF_CONF, "main", "install_weak_deps") or "").strip().lower()
        return value == "false"

    def apply(self, ctx: Context) -> None:
        ctx.set_ini(DNF_CONF, "main", "install_weak_deps", "False")

    def revert(self, ctx: Context) -> None:
        ctx.set_ini(DNF_CONF, "main", "install_weak_deps", "True")


@tweak(
    id="systemd.wait-online",
    title="No esperar a la red al arrancar",
    summary=(
        "Desactiva NetworkManager-wait-online.service para no bloquear el inicio sesión "
        "esperando a que la red esté conectada. Acelera el arranque."
    ),
    category="rendimiento",
    root=True,
    risk="low",
    impact=("services",),
)
class SystemdWaitOnline(Tweak):
    def _state(self, ctx: Context) -> str:
        res = ctx.query(["systemctl", "is-enabled", WAIT_ONLINE_UNIT])
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return lines[0] if lines else ""

    def detect(self, ctx: Context) -> bool:
        return self._state(ctx) in {"disabled", "masked"}

    def apply(self, ctx: Context) -> None:
        ctx.run(["systemctl", "disable", WAIT_ONLINE_UNIT])

    def revert(self, ctx: Context) -> None:
        ctx.run(["systemctl", "enable", WAIT_ONLINE_UNIT])


@tweak(
    id="journald.limit",
    title="Limitar el tamaño del diario de systemd",
    summary=(
        "Crea un drop-in en /etc/systemd/journald.conf.d para que los registros del sistema "
        "no crezcan sin control (200 MB persistente y 100 MB en memoria)."
    ),
    category="rendimiento",
    root=True,
    risk="low",
    impact=("files", "services"),
)
class JournaldLimit(Tweak):
    def detect(self, ctx: Context) -> bool:
        text = ctx.read_text(JOURNALD_DROPIN) or ""
        return "SystemMaxUse=200M" in text and "RuntimeMaxUse=100M" in text

    def apply(self, ctx: Context) -> None:
        ctx.write_text(JOURNALD_DROPIN, JOURNALD_CONTENT)
        ctx.run(["systemctl", "restart", "systemd-journald"])

    def revert(self, ctx: Context) -> None:
        if ctx.remove_file(JOURNALD_DROPIN):
            ctx.run(["systemctl", "restart", "systemd-journald"])
