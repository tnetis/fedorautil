"""Instalación y desinstalación de aplicaciones (datos del catálogo)."""

from __future__ import annotations

import shlex

from .catalog import App
from .context import Context
from .models import DistroInfo

FLATHUB_REMOTE = "flathub"


def app_installed(ctx: Context, app: App) -> bool:
    if app.source in ("dnf", "copr"):
        return ctx.rpm_installed(app.package)
    if app.source == "flatpak":
        return ctx.flatpak_installed(app.package)
    return False


def app_install_commands(distro: DistroInfo, app: App) -> list[list[str]]:
    if app.source in ("dnf", "copr"):
        if not distro.dnf:
            raise ValueError("No se encontró dnf ni dnf5.")
        commands: list[list[str]] = []
        if app.source == "copr":
            commands.append([distro.dnf, "copr", "enable", "-y", app.copr])
        commands.append([distro.dnf, "install", "-y", app.package])
        return commands
    if app.source == "flatpak":
        return [
            [
                "flatpak",
                "install",
                "-y",
                "--system",
                "--noninteractive",
                FLATHUB_REMOTE,
                app.package,
            ]
        ]
    raise ValueError(f"Origen de app desconocido: {app.source!r}")


def app_remove_commands(distro: DistroInfo, app: App) -> list[list[str]]:
    if app.source in ("dnf", "copr"):
        if not distro.dnf:
            raise ValueError("No se encontró dnf ni dnf5.")
        return [[distro.dnf, "remove", "-y", app.package]]
    if app.source == "flatpak":
        return [["flatpak", "uninstall", "-y", "--system", "--noninteractive", app.package]]
    raise ValueError(f"Origen de app desconocido: {app.source!r}")


def install_app(ctx: Context, app: App) -> None:
    for argv in app_install_commands(ctx.distro, app):
        ctx.run(argv)


def remove_app(ctx: Context, app: App) -> None:
    for argv in app_remove_commands(ctx.distro, app):
        ctx.run(argv)


def command_preview(commands: list[list[str]]) -> str:
    return " && ".join(" ".join(shlex.quote(part) for part in argv) for argv in commands)
