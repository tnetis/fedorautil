"""Tweaks para KDE Plasma (usuario, sin root). Usan kwriteconfig/kreadconfig."""

from __future__ import annotations

from ..core.context import Context
from ..core.errors import TweakError
from ..core.tweak import Tweak, tweak


def _kde_bin(ctx: Context, base: str) -> str:
    for version in ("6", "5"):
        name = f"{base}{version}"
        if ctx.which(name):
            return name
    raise TweakError(f"No se encontró {base}6 ni {base}5. ¿Está instalado KDE Frameworks?")


def kde_read(ctx: Context, file: str, group: str, key: str) -> str:
    res = ctx.query([_kde_bin(ctx, "kreadconfig"), "--file", file, "--group", group, "--key", key])
    return res.stdout.strip()


def kde_write(ctx: Context, file: str, group: str, key: str, value: str) -> None:
    ctx.run([_kde_bin(ctx, "kwriteconfig"), "--file", file, "--group", group, "--key", key, str(value)])


def kwin_reconfigure(ctx: Context) -> None:
    """Pide a KWin que relea su configuración sin reiniciar la sesión."""
    ctx.run(
        [
            "dbus-send",
            "--session",
            "--type=method_call",
            "--dest=org.kde.KWin",
            "/KWin",
            "org.kde.KWin.reconfigure",
        ],
        check=False,
    )


@tweak(
    id="kde.baloo",
    title="Desactivar el indexador Baloo",
    summary=(
        "Desactiva el indexado de archivos de KDE (Baloo). Reduce el uso de CPU, disco y memoria "
        "a cambio de que la búsqueda de archivos en Dolphin sea más lenta."
    ),
    category="rendimiento",
    desktops=("kde",),
    root=False,
    risk="low",
    impact=("desktop",),
)
class KdeBaloo(Tweak):
    def detect(self, ctx: Context) -> bool:
        return kde_read(ctx, "baloofilerc", "Basic Settings", "Indexing-Enabled").lower() == "false"

    def apply(self, ctx: Context) -> None:
        kde_write(ctx, "baloofilerc", "Basic Settings", "Indexing-Enabled", "false")
        ctl = ctx.which("balooctl6") or ctx.which("balooctl")
        if ctl:
            ctx.run([ctl, "disable"], check=False)

    def revert(self, ctx: Context) -> None:
        kde_write(ctx, "baloofilerc", "Basic Settings", "Indexing-Enabled", "true")
        ctl = ctx.which("balooctl6") or ctx.which("balooctl")
        if ctl:
            ctx.run([ctl, "enable"], check=False)


@tweak(
    id="kde.kwin-effects",
    title="Desactivar desenfoque y transparencia (KWin)",
    summary=(
        "Apaga los efectos de blur y translucidez del compositor KWin. Mejora el rendimiento "
        "gráfico y la legibilidad en equipos modestos o con GPU integrada."
    ),
    category="rendimiento",
    desktops=("kde",),
    root=False,
    risk="low",
    impact=("desktop",),
)
class KdeKwinEffects(Tweak):
    EFFECTS = ("blurEnabled", "kwin4_effect_translucencyEnabled")

    def detect(self, ctx: Context) -> bool:
        return all(kde_read(ctx, "kwinrc", "Plugins", key).lower() == "false" for key in self.EFFECTS)

    def apply(self, ctx: Context) -> None:
        for key in self.EFFECTS:
            kde_write(ctx, "kwinrc", "Plugins", key, "false")
        kwin_reconfigure(ctx)

    def revert(self, ctx: Context) -> None:
        for key in self.EFFECTS:
            kde_write(ctx, "kwinrc", "Plugins", key, "true")
        kwin_reconfigure(ctx)


@tweak(
    id="kde.splash",
    title="Quitar la pantalla de bienvenida de Plasma",
    summary=(
        "Desactiva la animación de arranque de Plasma (KSplash). El escritorio aparece antes "
        "y se ahorra trabajo gráfico al iniciar sesión."
    ),
    category="rendimiento",
    desktops=("kde",),
    root=False,
    risk="low",
    impact=("desktop",),
)
class KdeSplash(Tweak):
    def detect(self, ctx: Context) -> bool:
        return kde_read(ctx, "ksplashrc", "KSplash", "Engine").lower() == "none"

    def apply(self, ctx: Context) -> None:
        kde_write(ctx, "ksplashrc", "KSplash", "Engine", "none")

    def revert(self, ctx: Context) -> None:
        kde_write(ctx, "ksplashrc", "KSplash", "Engine", "KSplashQML")
