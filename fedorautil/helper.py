"""Helper root de Fedorautil.

Se ejecuta únicamente a través de pkexec/sudo desde el backend. Lee un payload
JSON por stdin con pasos limitados a IDs del catálogo instalado en /usr y emite
eventos JSONL por stdout. No acepta comandos libres: cualquier ID desconocido
se rechaza. También se puede invocar como `python -m fedorautil.helper`.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import sys
from typing import Any, Callable

from .core import updates
from .core.catalog import Catalog, load_catalog
from .core.context import Context
from .core.distro import detect_distro
from .core.errors import FedorautilError, TweakError
from .core.models import (
    ALL_OPS,
    OP_APP_INSTALL,
    OP_APP_REMOVE,
    OP_CLEANUP,
    OP_TWEAK_APPLY,
    OP_TWEAK_REVERT,
    OP_UPDATE_DNF,
    OP_UPDATE_FLATPAK,
)
from .core.packages import install_app, remove_app
from .core.state import system_store
from .core.tweak import Tweak, get_tweaks

SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
MAX_STEPS = 200
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

Emit = Callable[[dict[str, Any]], None]


def validate_payload(payload: Any) -> tuple[str, str, list[dict[str, str]]]:
    """Valida forma y tipos del payload. Devuelve (job_id, user, steps)."""
    if not isinstance(payload, dict):
        raise ValueError("el payload debe ser un objeto JSON")
    if payload.get("version") != 1:
        raise ValueError("versión de payload no soportada")
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        raise ValueError("job_id inválido")
    user = payload.get("user")
    if not isinstance(user, str) or not user or ":" in user or "/" in user:
        raise ValueError("usuario inválido")
    try:
        pwd.getpwnam(user)
    except KeyError as exc:
        raise ValueError(f"el usuario «{user}» no existe") from exc
    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps or len(raw_steps) > MAX_STEPS:
        raise ValueError("lista de pasos inválida")
    steps: list[dict[str, str]] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            raise ValueError("paso inválido")
        op = item.get("op")
        ident = item.get("id")
        if op not in ALL_OPS:
            raise ValueError(f"operación no permitida: {op!r}")
        if not isinstance(ident, str) or not ID_RE.match(ident):
            raise ValueError(f"id inválido: {ident!r}")
        steps.append({"op": op, "id": ident})
    return job_id, user, steps


def _run_step(
    step: dict[str, str],
    *,
    ctx: Context,
    distro,
    tweaks: dict[str, type[Tweak]],
    catalog: Catalog,
) -> None:
    op, ident = step["op"], step["id"]
    if op == OP_APP_INSTALL:
        app = catalog.apps.get(ident)
        if app is None:
            raise TweakError(f"Aplicación desconocida en el catálogo: «{ident}».")
        install_app(ctx, app)
        return
    if op == OP_APP_REMOVE:
        app = catalog.apps.get(ident)
        if app is None:
            raise TweakError(f"Aplicación desconocida en el catálogo: «{ident}».")
        remove_app(ctx, app)
        return
    if op in (OP_TWEAK_APPLY, OP_TWEAK_REVERT):
        cls = tweaks.get(ident)
        if cls is None:
            raise TweakError(f"Tweak desconocido en el catálogo: «{ident}».")
        meta = cls.meta
        if not meta.root:
            raise TweakError(f"«{ident}» es un tweak de usuario y no puede ejecutarse como root.")
        tweak = cls()
        if op == OP_TWEAK_REVERT:
            if not meta.revertible:
                hint = f" {meta.revert_hint}" if meta.revert_hint else ""
                raise TweakError(f"«{meta.title}» no se puede revertir automáticamente.{hint}")
            tweak.revert(ctx)
        else:
            tweak.apply(ctx)
        return
    if op == OP_UPDATE_DNF:
        updates.run_update(ctx, updates.UPDATE_DNF)
        return
    if op == OP_UPDATE_FLATPAK:
        updates.run_update(ctx, updates.UPDATE_FLATPAK)
        return
    if op == OP_CLEANUP:
        updates.run_cleanup(ctx)
        return
    raise TweakError(f"Operación no soportada por el helper: «{op}».")


def process(
    payload: Any,
    *,
    ctx: Context,
    distro,
    tweaks: dict[str, type[Tweak]],
    catalog: Catalog,
    emit: Emit,
) -> int:
    """Ejecuta los pasos del payload y emite eventos. Devuelve el código de salida."""
    try:
        _job_id, _user, steps = validate_payload(payload)
    except ValueError as exc:
        message = f"Petición inválida para el helper: {exc}"
        emit({"type": "log", "message": message})
        emit({"type": "done", "ok": False, "error": message})
        return 2

    for index, step in enumerate(steps):
        emit({"type": "step_started", "index": index, "op": step["op"], "id": step["id"]})
        try:
            _run_step(step, ctx=ctx, distro=distro, tweaks=tweaks, catalog=catalog)
        except Exception as exc:  # se informa al backend y se detiene el lote
            message = str(exc) or exc.__class__.__name__
            emit({"type": "step_finished", "index": index, "ok": False, "error": message})
            emit({"type": "done", "ok": False, "error": message})
            return 1
        emit({"type": "step_finished", "index": index, "ok": True, "error": None})
    emit({"type": "done", "ok": True, "error": None})
    return 0


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    if os.geteuid() != 0:
        _emit(
            {
                "type": "done",
                "ok": False,
                "error": "El helper debe ejecutarse como root (invócalo con fedorautil, no directamente).",
            }
        )
        return 1

    os.environ["PATH"] = SAFE_PATH
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
        job_id, user, _steps = validate_payload(payload)
    except (ValueError, json.JSONDecodeError) as exc:
        message = f"Petición inválida para el helper: {exc}"
        _emit({"type": "log", "message": message})
        _emit({"type": "done", "ok": False, "error": message})
        return 2

    try:
        distro = detect_distro(env=os.environ)
        tweaks = get_tweaks()
        catalog = load_catalog(known_tweak_ids=set(tweaks))
        store = system_store()
        store.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(store.data_dir, 0o700)
        except OSError:
            pass
        ctx = Context(
            distro,
            root=True,
            user=user,
            backup=store.new_backup(job_id),
            log=lambda message: _emit({"type": "log", "message": message}),
            env=os.environ,
        )
    except (FedorautilError, OSError) as exc:
        message = f"No se pudo inicializar el helper: {exc}"
        _emit({"type": "done", "ok": False, "error": message})
        return 1

    return process(payload, ctx=ctx, distro=distro, tweaks=tweaks, catalog=catalog, emit=_emit)


if __name__ == "__main__":
    sys.exit(main())
