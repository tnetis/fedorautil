"""Features de sistema (root): repositorios, códecs y virtualización."""

from __future__ import annotations

from ..core.context import Context
from ..core.errors import TweakError
from ..core.tweak import Tweak, tweak

RPMFUSION_FREE_URL = "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-{version}.noarch.rpm"
RPMFUSION_NONFREE_URL = "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-{version}.noarch.rpm"
FLATHUB_URL = "https://dl.flathub.org/repo/flathub.flatpakrepo"


def _fedora_version(ctx: Context) -> str:
    version = ctx.distro.version_id
    if not version.isdigit():
        raise TweakError(
            f"No se pudo determinar la versión de Fedora (VERSION_ID={version!r}). "
            "Este feature requiere una versión numérica estable."
        )
    return version


@tweak(
    id="feature.rpmfusion-free",
    title="Habilitar RPM Fusion Free",
    summary=(
        "Instala el repositorio RPM Fusion Free, con software libre que Fedora no incluye "
        "(por ejemplo ffmpeg completo, códecs y controladores libres)."
    ),
    section="features",
    category="repositorios",
    root=True,
    risk="low",
    impact=("repos", "packages"),
)
class RpmFusionFree(Tweak):
    def detect(self, ctx: Context) -> bool:
        return ctx.rpm_installed("rpmfusion-free-release")

    def apply(self, ctx: Context) -> None:
        version = _fedora_version(ctx)
        ctx.run([ctx.dnf, "install", "-y", RPMFUSION_FREE_URL.format(version=version)])

    def revert(self, ctx: Context) -> None:
        ctx.run([ctx.dnf, "remove", "-y", "rpmfusion-free-release"])


@tweak(
    id="feature.rpmfusion-nonfree",
    title="Habilitar RPM Fusion Nonfree",
    summary=(
        "Instala el repositorio RPM Fusion Nonfree (Steam, controladores NVIDIA propietarios, "
        "firmware y otros paquetes no libres)."
    ),
    section="features",
    category="repositorios",
    root=True,
    risk="low",
    impact=("repos", "packages"),
)
class RpmFusionNonfree(Tweak):
    def detect(self, ctx: Context) -> bool:
        return ctx.rpm_installed("rpmfusion-nonfree-release")

    def apply(self, ctx: Context) -> None:
        version = _fedora_version(ctx)
        ctx.run([ctx.dnf, "install", "-y", RPMFUSION_NONFREE_URL.format(version=version)])

    def revert(self, ctx: Context) -> None:
        ctx.run([ctx.dnf, "remove", "-y", "rpmfusion-nonfree-release"])


@tweak(
    id="feature.dnf-plugins-core",
    title="Plugins de DNF (repositorios COPR)",
    summary=(
        "Instala los plugins de DNF (dnf5-plugins en dnf5 o dnf-plugins-core en dnf4), "
        "necesarios para habilitar repositorios COPR desde Fedorautil."
    ),
    section="features",
    category="repositorios",
    root=True,
    risk="low",
    impact=("packages",),
)
class DnfPlugins(Tweak):
    def _package(self, ctx: Context) -> str:
        return "dnf5-plugins" if ctx.distro.dnf == "dnf5" else "dnf-plugins-core"

    def detect(self, ctx: Context) -> bool:
        return ctx.rpm_installed(self._package(ctx))

    def apply(self, ctx: Context) -> None:
        ctx.run([ctx.dnf, "install", "-y", self._package(ctx)])

    def revert(self, ctx: Context) -> None:
        ctx.run([ctx.dnf, "remove", "-y", self._package(ctx)])


@tweak(
    id="feature.flathub",
    title="Instalar Flatpak y habilitar Flathub",
    summary=(
        "Instala Flatpak si falta y añade el repositorio Flathub, la fuente principal de "
        "aplicaciones de escritorio en Fedora KDE y Xfce."
    ),
    section="features",
    category="repositorios",
    root=True,
    risk="low",
    impact=("packages", "repos"),
)
class Flathub(Tweak):
    def detect(self, ctx: Context) -> bool:
        return ctx.rpm_installed("flatpak") and "flathub" in ctx.flatpak_remotes()

    def apply(self, ctx: Context) -> None:
        if not ctx.rpm_installed("flatpak"):
            ctx.run([ctx.dnf, "install", "-y", "flatpak"])
        ctx.run(["flatpak", "remote-add", "--if-not-exists", "flathub", FLATHUB_URL])

    def revert(self, ctx: Context) -> None:
        from_flathub = [app for app, origin in ctx.flatpak_app_origins().items() if origin == "flathub"]
        if from_flathub:
            raise TweakError(
                "Hay aplicaciones instaladas desde Flathub ("
                + ", ".join(sorted(from_flathub)[:5])
                + ("…" if len(from_flathub) > 5 else "")
                + "). Desinstálalas antes de quitar el repositorio."
            )
        if "flathub" in ctx.flatpak_remotes():
            ctx.run(["flatpak", "remote-delete", "flathub"])


@tweak(
    id="feature.codecs",
    title="Códecs multimedia completos",
    summary=(
        "Sustituye ffmpeg-free por el ffmpeg completo de RPM Fusion e instala los plugins "
        "GStreamer bad-freeworld y ugly. Habilita la reproducción de MP4/H.264, HEVC, "
        "AAC y otros formatos habituales."
    ),
    section="features",
    category="multimedia",
    root=True,
    risk="low",
    impact=("packages",),
    requires=("feature.rpmfusion-free", "feature.rpmfusion-nonfree"),
    revertible=False,
    revert_hint=(
        "Puedes volver atrás manualmente con «dnf swap ffmpeg ffmpeg-free --allowerasing» "
        "y quitando gstreamer1-plugins-bad-freeworld y gstreamer1-plugins-ugly."
    ),
)
class Codecs(Tweak):
    GST_PACKAGES = ("gstreamer1-plugins-bad-freeworld", "gstreamer1-plugins-ugly")

    def detect(self, ctx: Context) -> bool:
        return (
            ctx.rpm_installed("ffmpeg")
            and all(ctx.rpm_installed(pkg) for pkg in self.GST_PACKAGES)
        )

    def apply(self, ctx: Context) -> None:
        dnf = ctx.dnf
        if ctx.rpm_installed("ffmpeg-free"):
            ctx.run([dnf, "swap", "-y", "ffmpeg-free", "ffmpeg", "--allowerasing"])
        elif not ctx.rpm_installed("ffmpeg"):
            ctx.run([dnf, "install", "-y", "--allowerasing", "ffmpeg"])
        ctx.run([dnf, "install", "-y", "--allowerasing", *self.GST_PACKAGES])


@tweak(
    id="feature.virtualization",
    title="Virtualización con libvirt/QEMU",
    summary=(
        "Instala el grupo @virtualization (libvirt, QEMU, virt-manager), habilita libvirtd "
        "y añade tu usuario a los grupos libvirt y kvm. Requiere cerrar sesión para entrar "
        "en los grupos nuevos."
    ),
    section="features",
    category="virtualizacion",
    root=True,
    risk="medium",
    impact=("packages", "services", "user"),
    relogin=True,
    revertible=False,
    revert_hint=(
        "Puedes deshacerlo manualmente con «dnf remove @virtualization» y quitando tu usuario "
        "de los grupos libvirt y kvm con gpasswd."
    ),
)
class Virtualization(Tweak):
    GROUPS = ("libvirt", "kvm")

    def detect(self, ctx: Context) -> bool:
        packages_ok = ctx.rpm_installed("libvirt-client") and ctx.rpm_installed("virt-manager")
        return packages_ok and ctx.user_in_groups(self.GROUPS, ctx.user)

    def apply(self, ctx: Context) -> None:
        ctx.run([ctx.dnf, "install", "-y", "@virtualization"])
        ctx.run(["systemctl", "enable", "--now", "libvirtd.service"])
        ctx.run(["usermod", "-aG", ",".join(self.GROUPS), ctx.user])
