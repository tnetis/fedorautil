"""Tweaks para Xfce (usuario, sin root). Usan xfconf-query."""

from __future__ import annotations

from ..core.context import Context
from ..core.tweak import Tweak, tweak


def xfconf_get(ctx: Context, channel: str, prop: str) -> str | None:
    res = ctx.query(["xfconf-query", "-c", channel, "-p", prop])
    if res.returncode != 0:
        return None
    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    return lines[0] if lines else None


def xfconf_set(ctx: Context, channel: str, prop: str, value: object, type_: str = "string") -> None:
    if isinstance(value, bool):
        text = "true" if value else "false"
    else:
        text = str(value)
    res = ctx.run(["xfconf-query", "-c", channel, "-p", prop, "-s", text], check=False, capture=True)
    if res.returncode != 0:
        # La propiedad no existe todavía: crearla con su tipo.
        ctx.run(["xfconf-query", "-c", channel, "-p", prop, "-n", "-t", type_, "-s", text])


@tweak(
    id="xfce.compositing",
    title="Desactivar el compositor de Xfce",
    summary=(
        "Apaga el compositor de xfwm4 (sombras y transparencias). Libera recursos gráficos y "
        "puede reducir el tearing en equipos modestos o con drivers antiguos."
    ),
    category="rendimiento",
    desktops=("xfce",),
    root=False,
    risk="low",
    impact=("desktop",),
)
class XfceCompositing(Tweak):
    CHANNEL = "xfwm4"
    PROP = "/general/use_compositing"

    def detect(self, ctx: Context) -> bool:
        return xfconf_get(ctx, self.CHANNEL, self.PROP) == "false"

    def apply(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, False, "bool")

    def revert(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, True, "bool")


@tweak(
    id="xfce.screensaver-lock",
    title="No bloquear la pantalla al suspender",
    summary=(
        "Desactiva el bloqueo automático de xfce4-screensaver. Útil en equipos de escritorio "
        "en casa; no lo uses en portátiles que saques de casa."
    ),
    category="privacidad",
    desktops=("xfce",),
    root=False,
    risk="medium",
    impact=("desktop",),
)
class XfceScreensaverLock(Tweak):
    CHANNEL = "xfce4-screensaver"
    PROP = "/lock/enabled"

    def detect(self, ctx: Context) -> bool:
        return xfconf_get(ctx, self.CHANNEL, self.PROP) == "false"

    def apply(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, False, "bool")

    def revert(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, True, "bool")


@tweak(
    id="xfce.dark-theme",
    title="Tema oscuro para aplicaciones GTK",
    summary=(
        "Pone el tema Adwaita-dark en las aplicaciones GTK de Xfce (xsettings /Net/ThemeName). "
        "Se aplica al instante en las apps nuevas y en la mayoría de las abiertas."
    ),
    category="apariencia",
    desktops=("xfce",),
    root=False,
    risk="low",
    impact=("desktop",),
)
class XfceDarkTheme(Tweak):
    CHANNEL = "xsettings"
    PROP = "/Net/ThemeName"
    DARK = "Adwaita-dark"
    DEFAULT = "Adwaita"

    def detect(self, ctx: Context) -> bool:
        return xfconf_get(ctx, self.CHANNEL, self.PROP) == self.DARK

    def apply(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, self.DARK, "string")

    def revert(self, ctx: Context) -> None:
        xfconf_set(ctx, self.CHANNEL, self.PROP, self.DEFAULT, "string")
