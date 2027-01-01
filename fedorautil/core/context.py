"""Contexto de ejecución que reciben los tweaks.

Un Context encapsula el entorno (distro, usuario, privilegios), ejecuta
comandos con salida en streaming, y realiza modificaciones de archivos con
respaldo automático. Los tweaks solo hablan con este objeto, lo que permite
probarlos con un contexto falso sin tocar el sistema real.
"""

from __future__ import annotations

import os
import pwd
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .errors import CommandError, TweakError
from .inifile import ini_get, ini_set
from .models import DistroInfo
from .state import Backup


def _current_user() -> str:
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except (KeyError, AttributeError):
        return os.environ.get("USER") or "root"


class Context:
    def __init__(
        self,
        distro: DistroInfo,
        *,
        root: bool = False,
        user: str | None = None,
        backup: Backup | None = None,
        log: Callable[[str], None] | None = None,
        env: Mapping[str, str] | None = None,
        home: str | os.PathLike[str] | None = None,
        dry_run: bool = False,
    ):
        self.distro = distro
        self.root = root
        self.user = user or _current_user()
        self.backup = backup
        self._log = log or (lambda _message: None)
        self.env = dict(os.environ if env is None else env)
        self.home = Path(home) if home is not None else Path(self.env.get("HOME") or Path.home())
        self.dry_run = dry_run
        self._rpm_cache: set[str] | None = None
        self._flatpak_origins: dict[str, str] | None = None
        self._flatpak_remotes: set[str] | None = None
        self._groups_cache: dict[str, set[str]] = {}

    # ------------------------------------------------------------------ básicos
    def log(self, message: str) -> None:
        for line in str(message).splitlines() or [""]:
            self._log(line)

    def which(self, name: str) -> str | None:
        return shutil.which(name, path=self.env.get("PATH"))

    @property
    def dnf(self) -> str:
        if not self.distro.dnf:
            raise TweakError("No se encontró dnf ni dnf5 en el sistema.")
        return self.distro.dnf

    # ---------------------------------------------------------------- comandos
    def run(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        check: bool = True,
        capture: bool = False,
        input: str | None = None,
        env: Mapping[str, str] | None = None,
        log: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        argv = [os.fspath(a) for a in args]
        if log:
            self.log("$ " + " ".join(shlex.quote(a) for a in argv))
        if self.dry_run:
            return subprocess.CompletedProcess(argv, 0, "", "")

        run_env = dict(self.env)
        if capture and not (env and "LC_ALL" in env):
            run_env["LC_ALL"] = "C"
        if env:
            run_env.update(env)

        try:
            if capture:
                completed = subprocess.run(
                    argv,
                    input=input,
                    text=True,
                    errors="replace",
                    capture_output=True,
                    env=run_env,
                    check=False,
                )
                if check and completed.returncode != 0:
                    detail = (completed.stderr or completed.stdout or "").strip()
                    raise self._command_error(argv, completed.returncode, detail)
                return completed

            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                env=run_env,
            )
            if input is not None and proc.stdin is not None:
                proc.stdin.write(input)
                proc.stdin.close()
            lines: list[str] = []
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\r\n")
                lines.append(line)
                if line.strip():
                    self.log(line)
            returncode = proc.wait()
            completed = subprocess.CompletedProcess(argv, returncode, "\n".join(lines), "")
            if check and returncode != 0:
                tail = "\n".join(lines[-5:]).strip()
                raise self._command_error(argv, returncode, tail)
            return completed
        except FileNotFoundError as exc:
            message = f"No se encontró el comando «{argv[0]}»."
            if not check:
                self.log(message)
                return subprocess.CompletedProcess(argv, 127, "", message)
            raise CommandError(message) from exc
        except PermissionError as exc:
            message = f"Sin permisos para ejecutar «{argv[0]}»: {exc}"
            if not check:
                self.log(message)
                return subprocess.CompletedProcess(argv, 126, "", message)
            raise CommandError(message) from exc

    def query(
        self,
        args: Sequence[str | os.PathLike[str]],
        *,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Ejecuta para leer la salida, sin ruido en el log ni en la UI."""
        return self.run(args, check=check, capture=True, log=False, env=env)

    @staticmethod
    def _command_error(argv: list[str], returncode: int, detail: str) -> CommandError:
        command = " ".join(shlex.quote(a) for a in argv)
        message = f"El comando falló (código {returncode}): {command}"
        if detail:
            tail = "\n".join(detail.splitlines()[-6:])
            message += f"\n{tail}"
        return CommandError(message)

    # ------------------------------------------------------------- archivos
    def path_exists(self, path: str | os.PathLike[str]) -> bool:
        return Path(path).exists()

    def read_text(self, path: str | os.PathLike[str], default: str | None = None) -> str | None:
        try:
            return Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return default

    def _backup(self, path: Path) -> None:
        if self.backup is not None and not self.dry_run:
            self.backup.backup(path)

    def write_text(
        self,
        path: str | os.PathLike[str],
        content: str,
        *,
        mode: int | None = None,
    ) -> None:
        path = Path(path)
        self._backup(path)
        if self.dry_run:
            return
        # Si el destino es un symlink, escribir en su objetivo sin reemplazar el enlace.
        target = path.resolve(strict=False) if path.is_symlink() else path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            st = target.stat()
        except OSError:
            st = None
        target_mode = mode if mode is not None else ((st.st_mode & 0o7777) if st is not None else 0o644)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, target_mode)
            if st is not None:
                try:
                    os.chown(tmp, st.st_uid, st.st_gid)
                except (AttributeError, PermissionError, OSError):
                    pass
                # Conserva xattrs/etiqueta SELinux cuando el sistema lo permita.
                try:
                    for attr in os.listxattr(target, follow_symlinks=False):
                        try:
                            os.setxattr(
                                tmp, attr, os.getxattr(target, attr, follow_symlinks=False), follow_symlinks=False
                            )
                        except OSError:
                            pass
                except OSError:
                    pass
            os.replace(tmp, target)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    def remove_file(self, path: str | os.PathLike[str]) -> bool:
        path = Path(path)
        if not path.exists():
            return False
        self._backup(path)
        if not self.dry_run:
            path.unlink()
        return True

    def edit_text(self, path: str | os.PathLike[str], transform: Callable[[str], str]) -> bool:
        path = Path(path)
        old = self.read_text(path, "") or ""
        new = transform(old)
        if new == old:
            return False
        self.write_text(path, new)
        return True

    def set_ini(self, path: str | os.PathLike[str], section: str, key: str, value: str) -> bool:
        return self.edit_text(path, lambda text: ini_set(text, section, key, value))

    def ini_value(self, path: str | os.PathLike[str], section: str, key: str) -> str | None:
        return ini_get(self.read_text(path, "") or "", section, key)

    # ------------------------------------------------------------- paquetes
    def rpm_installed(self, name: str) -> bool:
        if self._rpm_cache is None:
            names: set[str] = set()
            try:
                res = self.query(["rpm", "-qa", "--qf", "%{NAME}\n"])
                if res.returncode == 0:
                    names = {line.strip() for line in res.stdout.splitlines() if line.strip()}
            except CommandError:
                names = set()
            self._rpm_cache = names
        return name in self._rpm_cache

    def flatpak_app_origins(self) -> dict[str, str]:
        if self._flatpak_origins is None:
            origins: dict[str, str] = {}
            try:
                res = self.query(["flatpak", "list", "--app", "--columns=application,origin"])
                if res.returncode == 0:
                    for line in res.stdout.splitlines():
                        parts = line.split()
                        if len(parts) >= 2:
                            origins[parts[0]] = parts[1]
                        elif len(parts) == 1:
                            origins[parts[0]] = ""
            except CommandError:
                origins = {}
            self._flatpak_origins = origins
        return self._flatpak_origins

    def flatpak_installed(self, ref: str) -> bool:
        return ref in self.flatpak_app_origins()

    def flatpak_remotes(self) -> set[str]:
        if self._flatpak_remotes is None:
            remotes: set[str] = set()
            try:
                res = self.query(["flatpak", "remotes", "--columns=name"])
                if res.returncode == 0:
                    remotes = {line.strip() for line in res.stdout.splitlines() if line.strip()}
            except CommandError:
                remotes = set()
            self._flatpak_remotes = remotes
        return self._flatpak_remotes

    def user_groups(self, user: str | None = None) -> set[str]:
        user = user or self.user
        if user not in self._groups_cache:
            groups: set[str] = set()
            try:
                res = self.query(["id", "-nG", user])
                if res.returncode == 0:
                    groups = set(res.stdout.split())
            except CommandError:
                groups = set()
            self._groups_cache[user] = groups
        return self._groups_cache[user]

    def user_in_groups(self, groups: Sequence[str], user: str | None = None) -> bool:
        return set(groups).issubset(self.user_groups(user))
