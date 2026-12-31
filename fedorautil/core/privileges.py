"""Puente de privilegios: ejecuta el helper root vía pkexec o sudo.

El backend (TUI/CLI/web) siempre corre como usuario normal. Solo los pasos que
necesitan root se empaquetan en un payload JSON y se envían al helper instalado
en /usr/libexec/fedorautil-helper, que únicamente acepta IDs del catálogo.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from .errors import PrivilegeError

INSTALLED_HELPER = Path("/usr/libexec/fedorautil-helper")


def helper_command(env: Mapping[str, str] | None = None) -> list[str]:
    """Comando base del helper (sin prefijo de privilegios)."""
    env = os.environ if env is None else env
    override = env.get("FEDORAUTIL_HELPER")
    if override:
        return shlex.split(override)
    if INSTALLED_HELPER.exists():
        return [str(INSTALLED_HELPER)]
    # Ejecución desde el código fuente: python -m fedorautil.helper con el
    # directorio que contiene el paquete en PYTHONPATH (sudo/pkexec lo limpian).
    package_parent = str(Path(__file__).resolve().parents[2])
    return ["env", f"PYTHONPATH={package_parent}", sys.executable, "-m", "fedorautil.helper"]


def resolve_mode(
    frontend: str,
    *,
    env: Mapping[str, str] | None = None,
    which=None,
    forced: str | None = None,
) -> str:
    """Elige pkexec (escritorio) o sudo (terminal/SSH)."""
    env = os.environ if env is None else env
    if which is None:
        env_path = env.get("PATH")
        which = lambda name: shutil.which(name, path=env_path)  # noqa: E731
    mode = forced or env.get("FEDORAUTIL_PRIVILEGE") or "auto"
    if mode not in ("auto", "pkexec", "sudo"):
        raise PrivilegeError(f"Modo de privilegios inválido: {mode!r} (usa auto, pkexec o sudo).")
    if mode != "auto":
        return mode
    if frontend == "web":
        if which("pkexec"):
            return "pkexec"
        if which("sudo"):
            return "sudo"
        raise PrivilegeError("No se encontró pkexec ni sudo para obtener privilegios de root.")
    has_display = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
    over_ssh = bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY"))
    if which("pkexec") and has_display and not over_ssh:
        return "pkexec"
    if which("sudo"):
        return "sudo"
    if which("pkexec"):
        return "pkexec"
    raise PrivilegeError("No se encontró pkexec ni sudo para obtener privilegios de root.")


def helper_argv(
    frontend: str,
    *,
    interactive: bool = True,
    env: Mapping[str, str] | None = None,
    which=None,
    forced: str | None = None,
) -> tuple[list[str], str]:
    """Devuelve (argv completo, modo) listo para Popen."""
    env = os.environ if env is None else env
    if which is None:
        env_path = env.get("PATH")
        which = lambda name: shutil.which(name, path=env_path)  # noqa: E731
    mode = resolve_mode(frontend, env=env, which=which, forced=forced)
    base = helper_command(env)
    if mode == "pkexec":
        if not which("pkexec"):
            raise PrivilegeError(
                "pkexec no está disponible. Instala polkit o usa FEDORAUTIL_PRIVILEGE=sudo."
            )
        return ["pkexec", *base], mode
    if not which("sudo"):
        raise PrivilegeError("sudo no está disponible y no se puede usar pkexec en este entorno.")
    sudo = ["sudo", "--"] if interactive else ["sudo", "-n", "--"]
    return [*sudo, *base], mode


def launch_helper(
    payload: dict[str, Any],
    *,
    frontend: str,
    interactive: bool = True,
    env: Mapping[str, str] | None = None,
    which=None,
    forced: str | None = None,
    on_line=None,
) -> tuple[int, str]:
    """Ejecuta el helper con el payload por stdin y entrega su salida línea a línea."""
    env = os.environ if env is None else env
    argv, mode = helper_argv(frontend, interactive=interactive, env=env, which=which, forced=forced)
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            env=dict(env),
        )
    except FileNotFoundError as exc:
        raise PrivilegeError(f"No se encontró «{argv[0]}» para ejecutar el helper.") from exc
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(json.dumps(payload, ensure_ascii=False))
        proc.stdin.close()
    except BrokenPipeError:
        pass
    try:
        for raw in proc.stdout:
            if on_line is not None:
                on_line(raw.rstrip("\r\n"))
    finally:
        proc.stdout.close()
    return proc.wait(), mode


def sudo_preauth(env: Mapping[str, str] | None = None) -> int:
    """Pide la contraseña de sudo de forma interactiva (para suspender la TUI antes)."""
    return subprocess.call(["sudo", "-v"], env=dict(os.environ if env is None else env))
