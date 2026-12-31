"""Dobles de prueba: DistroInfo y Context simulados (sin tocar el sistema real)."""

from __future__ import annotations

import subprocess
from typing import Any, Iterable

from fedorautil.core.context import Context
from fedorautil.core.errors import CommandError
from fedorautil.core.models import DistroInfo

DEFAULT_TOOLS = (
    "dnf5",
    "dnf",
    "rpm",
    "flatpak",
    "systemctl",
    "journalctl",
    "pkexec",
    "sudo",
    "kwriteconfig6",
    "kreadconfig6",
    "xfconf-query",
    "balooctl6",
    "dbus-send",
    "id",
    "usermod",
)


def make_distro(
    *,
    desktop: str = "kde",
    version: str = "44",
    variant: str | None = None,
    supported: bool = True,
    dnf: str | None = "dnf5",
    has_flatpak: bool = True,
    has_pkexec: bool = True,
    has_sudo: bool = True,
    is_atomic: bool = False,
    is_fedora: bool = True,
    reason: str = "",
) -> DistroInfo:
    if variant is None:
        variant = {"kde": "KDE", "xfce": "Xfce"}.get(desktop, "")
    if not supported and not reason:
        reason = "Sistema no soportado (prueba)."
    return DistroInfo(
        os_id="fedora" if is_fedora else "other",
        os_name=f"Fedora Linux {version}" if is_fedora else "Otra distro",
        version_id=version,
        variant_id=variant,
        desktop=desktop,
        is_fedora=is_fedora,
        is_atomic=is_atomic,
        dnf=dnf,
        has_flatpak=has_flatpak,
        has_pkexec=has_pkexec,
        has_sudo=has_sudo,
        supported=supported,
        reason=reason,
    )


class FakeContext(Context):
    """Simula comandos y configuración del sistema para probar tweaks y el helper."""

    def __init__(
        self,
        distro: DistroInfo | None = None,
        *,
        root: bool = True,
        user: str = "alice",
        backup=None,
        log=None,
        env: dict[str, str] | None = None,
        home=None,
        rpms: Iterable[str] = (),
        flatpak_apps: dict[str, str] | None = None,
        remotes: Iterable[str] = (),
        groups: Iterable[str] = (),
        tools: Iterable[str] | None = None,
        systemd: dict[str, str] | None = None,
        kde: dict[tuple[str, str, str], str] | None = None,
        xfconf: dict[tuple[str, str], str] | None = None,
    ):
        self.logs: list[str] = []
        super().__init__(
            distro or make_distro(),
            root=root,
            user=user,
            backup=backup,
            log=log or self.logs.append,
            env=dict(env or {}),
            home=home,
        )
        self.calls: list[list[str]] = []
        self.rpms: set[str] = set(rpms)
        self.flatpak_apps: dict[str, str] = dict(flatpak_apps or {})
        self.remotes: set[str] = set(remotes)
        self.groups: dict[str, set[str]] = {user: set(groups)}
        self.tools: set[str] = set(DEFAULT_TOOLS if tools is None else tools)
        self.systemd: dict[str, str] = dict(systemd or {})
        self.kde: dict[tuple[str, str, str], str] = dict(kde or {})
        self.xfconf: dict[tuple[str, str], str] = dict(xfconf or {})
        self._rpm_cache = None

    # ------------------------------------------------------------------ utils
    def which(self, name: str) -> str | None:
        return f"/usr/bin/{name}" if name in self.tools else None

    def set_rpms(self, *names: str) -> None:
        self.rpms.update(names)
        self._rpm_cache = None

    def has_call(self, *prefix: str) -> bool:
        return any(call[: len(prefix)] == list(prefix) for call in self.calls)

    def calls_starting(self, *prefix: str) -> list[list[str]]:
        return [call for call in self.calls if call[: len(prefix)] == list(prefix)]

    @staticmethod
    def _opt(argv: list[str], flag: str) -> str | None:
        return argv[argv.index(flag) + 1] if flag in argv else None

    # ------------------------------------------------------------------- run
    def run(self, args, *, check=True, capture=False, input=None, env=None, log=True):  # noqa: A002
        argv = [str(a) for a in args]
        self.calls.append(argv)
        rc, out = self._handle(argv)
        completed = subprocess.CompletedProcess(argv, rc, out, "")
        if check and rc != 0:
            raise CommandError(f"fake: el comando falló ({rc}): {' '.join(argv)}\n{out.strip()}")
        return completed

    def _handle(self, argv: list[str]) -> tuple[int, str]:
        cmd = argv[0]
        if cmd in ("dnf5", "dnf"):
            return 0, ""
        if cmd == "rpm":
            if argv[1] == "-qa":
                return 0, "\n".join(sorted(self.rpms)) + ("\n" if self.rpms else "")
            return 1, "package not installed\n"
        if cmd == "flatpak":
            return self._flatpak(argv)
        if cmd == "systemctl":
            return self._systemctl(argv)
        if cmd in ("kwriteconfig6", "kwriteconfig5"):
            file = self._opt(argv, "--file")
            group = self._opt(argv, "--group")
            key = self._opt(argv, "--key")
            if argv[-1] == "--delete":
                self.kde.pop((file, group, key), None)
            else:
                self.kde[(file, group, key)] = argv[-1]
            return 0, ""
        if cmd in ("kreadconfig6", "kreadconfig5"):
            key = (self._opt(argv, "--file"), self._opt(argv, "--group"), self._opt(argv, "--key"))
            return 0, self.kde.get(key, "") + "\n"
        if cmd == "xfconf-query":
            return self._xfconf(argv)
        if cmd == "id" and len(argv) >= 3 and argv[1] == "-nG":
            return 0, " ".join(sorted(self.groups.get(argv[2], set()))) + "\n"
        if cmd == "usermod":
            groups = argv[argv.index("-aG") + 1].split(",")
            user = argv[-1]
            self.groups.setdefault(user, set()).update(groups)
            return 0, ""
        if cmd in ("balooctl6", "balooctl", "dbus-send", "journalctl", "update-desktop-database"):
            return 0, ""
        return 1, f"fake: comando no simulado: {' '.join(argv)}\n"

    def _flatpak(self, argv: list[str]) -> tuple[int, str]:
        sub = argv[1]
        if sub == "list":
            lines = [f"{app} {origin}" for app, origin in sorted(self.flatpak_apps.items())]
            return 0, "\n".join(lines) + ("\n" if lines else "")
        if sub == "remotes":
            return 0, "\n".join(sorted(self.remotes)) + ("\n" if self.remotes else "")
        if sub == "install":
            self.flatpak_apps[argv[-1]] = "flathub"
            return 0, ""
        if sub == "uninstall":
            # --unused no lleva app; si hay un id como último argumento, se quita.
            target = argv[-1]
            if not target.startswith("-") and target not in ("unused",):
                self.flatpak_apps.pop(target, None)
            return 0, ""
        if sub == "remote-add":
            name = argv[argv.index("--if-not-exists") + 1] if "--if-not-exists" in argv else argv[2]
            self.remotes.add(name)
            return 0, ""
        if sub == "remote-delete":
            name = argv[-1]
            if name not in self.remotes:
                return 1, f"error: No remote refs found for '{name}'\n"
            self.remotes.discard(name)
            return 0, ""
        if sub in ("update", "repair"):
            return 0, ""
        return 1, f"fake flatpak no simulado: {' '.join(argv)}\n"

    def _systemctl(self, argv: list[str]) -> tuple[int, str]:
        sub = argv[1]
        unit = argv[-1]
        if sub == "is-enabled":
            state = self.systemd.get(unit, "enabled")
            return (0 if state == "enabled" else 1), state + "\n"
        if sub in ("enable", "disable"):
            self.systemd[unit] = "enabled" if sub == "enable" else "disabled"
            return 0, ""
        if sub in ("is-active",):
            return 0, "active\n"
        return 0, ""

    def _xfconf(self, argv: list[str]) -> tuple[int, str]:
        channel = self._opt(argv, "-c")
        prop = self._opt(argv, "-p")
        value = self._opt(argv, "-s")
        create = "-n" in argv
        key = (channel, prop)
        if value is None:
            if key not in self.xfconf:
                return 1, "Property not found\n"
            return 0, self.xfconf[key] + "\n"
        if key not in self.xfconf and not create:
            return 1, "Property not found\n"
        self.xfconf[key] = value
        return 0, ""
