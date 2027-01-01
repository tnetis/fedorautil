"""Planificador y ejecutor de trabajos.

build_plan() es puro respecto al sistema (solo lee estado); execute() aplica el
plan: los pasos de usuario se ejecutan en este proceso y los pasos root se
agrupan y se envían al helper en una sola autenticación.
"""

from __future__ import annotations

import json
import os
import pwd
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping

from .. import __version__
from . import updates
from .catalog import App, Catalog, load_catalog, validate_catalog
from .context import Context
from .distro import desktop_compatible, detect_distro
from .errors import (
    AuthCancelled,
    FedorautilError,
    PlanError,
    PrivilegeError,
    StepFailed,
    UnsupportedSystem,
)
from .models import (
    ACTION_APPLY,
    ACTION_CLEANUP,
    ACTION_INSTALL,
    ACTION_PRESET,
    ACTION_REMOVE,
    ACTION_REVERT,
    ACTION_UNDO,
    ACTION_UPDATE,
    ALL_ACTIONS,
    APP_METHOD_AUTO,
    APP_METHOD_DNF,
    APP_METHODS,
    DESKTOP_LABELS,
    IMPACT_LABELS,
    OP_APP_INSTALL,
    OP_APP_INSTALL_DNF,
    OP_APP_REMOVE,
    OP_APP_REMOVE_DNF,
    OP_TWEAK_APPLY,
    OP_TWEAK_REVERT,
    OP_UPDATE_DNF,
    OP_UPDATE_FLATPAK,
    DistroInfo,
    Plan,
    Step,
    new_job_id,
)
from .packages import (
    app_dnf_package,
    app_install_commands,
    app_installed,
    app_remove_commands,
    app_requires_for,
    command_preview,
    install_app,
    remove_app,
)
from .privileges import launch_helper
from .state import StateStore, user_store
from .tweak import Tweak, get_tweaks

Emit = Callable[[dict[str, Any]], None]

INVERSE_OP = {
    OP_TWEAK_APPLY: OP_TWEAK_REVERT,
    OP_TWEAK_REVERT: OP_TWEAK_APPLY,
    OP_APP_INSTALL: OP_APP_REMOVE,
    OP_APP_REMOVE: OP_APP_INSTALL,
    OP_APP_INSTALL_DNF: OP_APP_REMOVE_DNF,
    OP_APP_REMOVE_DNF: OP_APP_INSTALL_DNF,
}

RISK_LABELS = {"low": "bajo", "medium": "medio", "high": "alto"}


def _current_user() -> str:
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except (KeyError, AttributeError):
        return os.environ.get("USER") or "user"


def _clean_ids(ids: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    for raw in ids or []:
        value = str(raw).strip().lower()
        if value and value not in result:
            result.append(value)
    return result


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else exc.__class__.__name__


def undoable_steps(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Pasos de un registro que se pueden invertir."""
    return [
        s
        for s in record.get("steps", [])
        if isinstance(s, dict) and s.get("ok") and s.get("op") in INVERSE_OP
    ]


def can_undo(record: Mapping[str, Any]) -> bool:
    return record.get("status") == "ok" and bool(undoable_steps(record))


class JobRunner:
    def __init__(
        self,
        *,
        distro: DistroInfo | None = None,
        catalog: Catalog | None = None,
        tweaks: Mapping[str, type[Tweak]] | None = None,
        env: Mapping[str, str] | None = None,
        store: StateStore | None = None,
        privilege: str | None = None,
        user: str | None = None,
        launcher: Callable[..., tuple[int, str]] | None = None,
        probe_factory: Callable[[], Context] | None = None,
    ):
        self.env = dict(os.environ if env is None else env)
        self.distro = distro or detect_distro(env=self.env)
        self.probe_factory = probe_factory
        self.tweaks: dict[str, type[Tweak]] = dict(tweaks) if tweaks is not None else get_tweaks()
        self.catalog = catalog if catalog is not None else load_catalog(known_tweak_ids=set(self.tweaks))
        validate_catalog(self.catalog, set(self.tweaks))
        self.store = store if store is not None else user_store(self.env)
        self.privilege = privilege
        self.launcher = launcher or launch_helper
        self.user = user or _current_user()

    # ------------------------------------------------------------------ probe
    def _probe(self) -> Context:
        if self.probe_factory is not None:
            return self.probe_factory()
        return Context(self.distro, root=False, user=self.user, env=self.env, home=self.env.get("HOME"))

    def _safe_detect(self, ctx: Context, tid: str) -> tuple[bool, str | None]:
        cls = self.tweaks.get(tid)
        if cls is None:
            return False, f"Tweak desconocido: «{tid}»."
        try:
            return bool(cls().detect(ctx)), None
        except Exception as exc:  # la detección nunca debe tumbar la UI
            return False, f"No se pudo detectar «{cls.meta.title}»: {_first_line(exc)}"

    def _safe_installed(self, ctx: Context, app: App, method: str = APP_METHOD_AUTO) -> tuple[bool, str | None]:
        try:
            return bool(app_installed(ctx, app, method)), None
        except Exception as exc:
            return False, f"No se pudo comprobar «{app.name}»: {_first_line(exc)}"

    # ------------------------------------------------------------- planificado
    def _expand_apply(self, requested: Iterable[str]) -> list[str]:
        """Orden topológico: los requires siempre antes que quien los pide."""
        ordered: list[str] = []
        visiting: set[str] = set()
        done: set[str] = set()

        def visit(tid: str, chain: tuple[str, ...] = ()) -> None:
            if tid in done:
                return
            cls = self.tweaks.get(tid)
            if cls is None:
                if chain:
                    raise PlanError(f"«{chain[-1]}» requiere el tweak inexistente «{tid}».")
                raise PlanError(f"Tweak desconocido: «{tid}».")
            if tid in visiting:
                raise PlanError("Dependencia circular entre tweaks: " + " → ".join((*chain, tid)))
            visiting.add(tid)
            for req in cls.meta.requires:
                visit(req, (*chain, tid))
            visiting.discard(tid)
            done.add(tid)
            ordered.append(tid)

        for tid in requested:
            visit(tid)
        return ordered

    @staticmethod
    def _desktop_error(title: str, desktops: tuple[str, ...]) -> PlanError:
        labels = " o ".join(DESKTOP_LABELS.get(d, d) for d in desktops)
        return PlanError(f"«{title}» solo está disponible en {labels}.")

    def _apply_step(self, tid: str, meta, ctx: Context, plan: Plan) -> Step:
        applied, err = self._safe_detect(ctx, tid)
        if err:
            plan.warnings.append(err)
        step = Step(
            op=OP_TWEAK_APPLY,
            id=tid,
            title=meta.title,
            detail=meta.summary,
            root=meta.root,
            risk=meta.risk,
            category=meta.category,
            requires=meta.requires,
            relogin=meta.relogin,
            reboot=meta.reboot,
            impact=meta.impact,
            skip=applied,
            skip_reason="Ya está aplicado" if applied else "",
        )
        if not applied and meta.risk in ("medium", "high"):
            plan.warnings.append(
                f"«{meta.title}» tiene riesgo {RISK_LABELS[meta.risk]}; revisa su descripción antes de aplicarlo."
            )
        return step

    def _apply_sequence(self, requested: Iterable[str], ctx: Context, plan: Plan) -> None:
        for tid in self._expand_apply(requested):
            meta = self.tweaks[tid].meta
            if not meta.applies_to(self.distro.desktop):
                raise self._desktop_error(meta.title, meta.desktops)
            plan.steps.append(self._apply_step(tid, meta, ctx, plan))

    def _app_steps(
        self, app_ids: Iterable[str], op: str, ctx: Context, plan: Plan, method: str = APP_METHOD_AUTO
    ) -> None:
        is_install = op in (OP_APP_INSTALL, OP_APP_INSTALL_DNF)
        for app_id in app_ids:
            app = self.catalog.apps[app_id]
            if method == APP_METHOD_DNF and not app_dnf_package(app):
                raise PlanError(f"«{app.name}» no tiene paquete DNF confiable; instálala con Flatpak.")
            if not desktop_compatible(app.desktops, self.distro.desktop):
                raise self._desktop_error(app.name, app.desktops)
            installed, err = self._safe_installed(ctx, app, method)
            if err:
                plan.warnings.append(err)
            if is_install:
                try:
                    detail = command_preview(app_install_commands(self.distro, app, method))
                except ValueError as exc:
                    raise PlanError(str(exc)) from exc
                title = f"Instalar {app.name}" + (" (DNF)" if method == APP_METHOD_DNF else "")
                skip, reason = installed, "Ya está instalado"
            else:
                try:
                    detail = command_preview(app_remove_commands(self.distro, app, method))
                except ValueError as exc:
                    raise PlanError(str(exc)) from exc
                title = f"Desinstalar {app.name}" + (" (DNF)" if method == APP_METHOD_DNF else "")
                skip, reason = (not installed), "No está instalado"
            plan.steps.append(
                Step(
                    op=op,
                    id=app.id,
                    title=title,
                    detail=detail,
                    root=True,
                    risk=app.risk,
                    category=app.category,
                    requires=app_requires_for(app, method),
                    impact=("packages",),
                    skip=skip,
                    skip_reason=reason if skip else "",
                )
            )
            if not skip and app.risk in ("medium", "high"):
                plan.warnings.append(
                    f"«{app.name}» tiene riesgo {RISK_LABELS[app.risk]}; revisa su descripción antes de continuar."
                )

    def _check_revert_blockers(
        self, revert_set: set[str], ctx: Context, *, removing_apps: set[str] | frozenset[str] = frozenset()
    ) -> None:
        if not revert_set:
            return
        for other_id, cls in self.tweaks.items():
            if other_id in revert_set or not cls.meta.requires:
                continue
            if not (set(cls.meta.requires) & revert_set):
                continue
            applied, _err = self._safe_detect(ctx, other_id)
            if applied:
                raise PlanError(
                    f"No se puede revertir: «{cls.meta.title}» sigue aplicado y necesita "
                    f"{self._ids_text(sorted(set(cls.meta.requires) & revert_set))}. "
                    f"Revierte primero «{cls.meta.title}»."
                )
        for app in self.catalog.apps.values():
            if app.id in removing_apps:
                continue
            for method, reqs in (
                (APP_METHOD_AUTO, app.requires),
                (APP_METHOD_DNF, app_requires_for(app, APP_METHOD_DNF)),
            ):
                if method == APP_METHOD_DNF and not app_dnf_package(app):
                    continue
                needs = set(reqs) & revert_set
                if not needs:
                    continue
                installed, _err = self._safe_installed(ctx, app, method)
                if installed:
                    raise PlanError(
                        f"No se puede revertir: la aplicación «{app.name}» está instalada y necesita "
                        f"{self._ids_text(sorted(needs))}. Desinstálala primero."
                    )

    @staticmethod
    def _ids_text(ids: Iterable[str]) -> str:
        return ", ".join(f"«{i}»" for i in ids)

    def _require_tweak(self, tid: str) -> type[Tweak]:
        cls = self.tweaks.get(tid)
        if cls is None:
            raise PlanError(f"Tweak desconocido: «{tid}».")
        return cls

    def _require_app(self, app_id: str) -> App:
        app = self.catalog.apps.get(app_id)
        if app is None:
            if app_id in self.tweaks:
                raise PlanError(f"«{app_id}» es un tweak, no una aplicación. Usa «apply» o «revert».")
            raise PlanError(f"Aplicación desconocida: «{app_id}».")
        return app

    def _revert_sequence(self, requested: list[str], ctx: Context, plan: Plan) -> None:
        for tid in requested:
            self._require_tweak(tid)
        ordered = list(reversed(self._expand_apply(requested)))
        for tid in ordered:
            meta = self.tweaks[tid].meta
            if not meta.revertible:
                hint = f" {meta.revert_hint}" if meta.revert_hint else ""
                raise PlanError(f"«{meta.title}» no se puede revertir automáticamente.{hint}")
        applied = {tid: self._safe_detect(ctx, tid)[0] for tid in ordered}
        self._check_revert_blockers({tid for tid in ordered if applied[tid]}, ctx)
        for tid in ordered:
            meta = self.tweaks[tid].meta
            step = Step(
                op=OP_TWEAK_REVERT,
                id=tid,
                title=f"Revertir: {meta.title}",
                detail=meta.summary,
                root=meta.root,
                risk=meta.risk,
                category=meta.category,
                requires=meta.requires,
                relogin=meta.relogin,
                reboot=meta.reboot,
                impact=meta.impact,
                skip=not applied[tid],
                skip_reason="No está aplicado" if not applied[tid] else "",
            )
            plan.steps.append(step)

    def _plan_install(self, ids: list[str], ctx: Context, method: str = APP_METHOD_AUTO) -> Plan:
        if not ids:
            raise PlanError("Indica al menos una aplicación para instalar.")
        for app_id in ids:
            self._require_app(app_id)
        plan = Plan(action=ACTION_INSTALL, ids=ids, source=method)
        requires: list[str] = []
        for app_id in ids:
            app = self.catalog.apps[app_id]
            if method == APP_METHOD_DNF and not app_dnf_package(app):
                raise PlanError(f"«{app.name}» no tiene paquete DNF confiable; instálala con Flatpak.")
            if not desktop_compatible(app.desktops, self.distro.desktop):
                raise self._desktop_error(app.name, app.desktops)
            for req in app_requires_for(app, method):
                if req not in requires:
                    requires.append(req)
        if requires:
            self._apply_sequence(requires, ctx, plan)
        op = OP_APP_INSTALL_DNF if method == APP_METHOD_DNF else OP_APP_INSTALL
        self._app_steps(ids, op, ctx, plan, method)
        return plan

    def _plan_remove(self, ids: list[str], ctx: Context, method: str = APP_METHOD_AUTO) -> Plan:
        if not ids:
            raise PlanError("Indica al menos una aplicación para desinstalar.")
        for app_id in ids:
            self._require_app(app_id)
        plan = Plan(action=ACTION_REMOVE, ids=ids, source=method)
        op = OP_APP_REMOVE_DNF if method == APP_METHOD_DNF else OP_APP_REMOVE
        self._app_steps(list(reversed(ids)), op, ctx, plan, method)
        return plan

    def _plan_apply(self, ids: list[str], ctx: Context) -> Plan:
        if not ids:
            raise PlanError("Indica al menos un tweak o feature para aplicar.")
        plan = Plan(action=ACTION_APPLY, ids=ids)
        self._apply_sequence(ids, ctx, plan)
        return plan

    def _plan_revert(self, ids: list[str], ctx: Context) -> Plan:
        if not ids:
            raise PlanError("Indica al menos un tweak o feature para revertir.")
        plan = Plan(action=ACTION_REVERT, ids=ids)
        self._revert_sequence(ids, ctx, plan)
        return plan

    def _plan_update(self, ids: list[str], ctx: Context) -> Plan:
        components = ids or [c["id"] for c in updates.UPDATE_COMPONENTS]
        unknown = [c for c in components if c not in updates.UPDATE_BY_ID]
        if unknown:
            raise PlanError(
                "Componente de actualización desconocido: "
                + ", ".join(unknown)
                + f". Usa: {', '.join(updates.UPDATE_BY_ID)}."
            )
        plan = Plan(action=ACTION_UPDATE, ids=components)
        for comp in components:
            info = updates.UPDATE_BY_ID[comp]
            reason = updates.skip_reason(ctx, comp)
            plan.steps.append(
                Step(
                    op=info["op"],
                    id=comp,
                    title=info["title"],
                    detail=info["summary"],
                    root=True,
                    category="actualizaciones",
                    impact=("packages",),
                    skip=reason is not None,
                    skip_reason=reason or "",
                )
            )
        if plan.pending:
            plan.notes.append("Después de actualizar puede ser necesario reiniciar el sistema.")
        return plan

    def _plan_cleanup(self, ids: list[str], ctx: Context) -> Plan:
        info = updates.CLEANUP_INFO
        plan = Plan(action=ACTION_CLEANUP, ids=[])
        plan.notes.append("Solo elimina caché, paquetes huérfanos, runtimes sin usar y diario antiguo.")
        plan.steps.append(
            Step(
                op=info["op"],
                id=info["id"],
                title=info["title"],
                detail=info["summary"],
                root=True,
                category="mantenimiento",
                impact=("packages", "cache"),
            )
        )
        return plan

    def _plan_preset(self, ids: list[str], ctx: Context) -> Plan:
        if len(ids) != 1:
            raise PlanError("Indica el nombre de un preset.")
        preset = self.catalog.presets.get(ids[0])
        if preset is None:
            raise PlanError(
                f"Preset desconocido: «{ids[0]}». Disponibles: {', '.join(sorted(self.catalog.presets))}."
            )
        plan = Plan(action=ACTION_PRESET, ids=[preset.id])
        plan.notes.append(f"Preset «{preset.name}»: {preset.summary}")
        tweak_ids = preset.tweak_ids_for(self.distro.desktop)
        for app_id in preset.apps:
            self._require_app(app_id)
        for tid in tweak_ids:
            self._require_tweak(tid)
        for app_id in preset.apps:
            app = self.catalog.apps[app_id]
            if not desktop_compatible(app.desktops, self.distro.desktop):
                raise self._desktop_error(app.name, app.desktops)
            for req in app.requires:
                if req not in tweak_ids:
                    tweak_ids.append(req)
        self._apply_sequence(tweak_ids, ctx, plan)
        self._app_steps(preset.apps, OP_APP_INSTALL, ctx, plan, APP_METHOD_AUTO)
        return plan

    def _plan_undo(self, ids: list[str], ctx: Context) -> Plan:
        if len(ids) > 1:
            raise PlanError("Uso: undo [job_id]")
        job_id = ids[0] if ids else None
        records = self.store.history(limit=0)

        record: dict[str, Any] | None = None
        if job_id:
            record = next((r for r in records if r.get("job_id") == job_id), None)
            if record is None:
                raise PlanError(f"No se encontró el trabajo «{job_id}» en el historial.")
            if record.get("status") != "ok":
                raise PlanError("Solo se pueden deshacer trabajos completados con éxito.")
            if not undoable_steps(record):
                raise PlanError("Ese trabajo no tiene pasos que se puedan deshacer.")
        else:
            record = next((r for r in records if can_undo(r)), None)
            if record is None:
                raise PlanError("No hay nada que deshacer en el historial.")

        plan = Plan(action=ACTION_UNDO, ids=[record["job_id"]])
        plan.notes.append(f"Deshaciendo el trabajo {record['job_id']} (acción: {record.get('action')}).")
        reversed_ops = [(INVERSE_OP[s["op"]], s["id"]) for s in reversed(undoable_steps(record))]

        # 1) validar los tweaks que se van a revertir
        revert_ids = [ident for op, ident in reversed_ops if op == OP_TWEAK_REVERT]
        for tid in revert_ids:
            meta = self._require_tweak(tid).meta
            if not meta.revertible:
                hint = f" {meta.revert_hint}" if meta.revert_hint else ""
                raise PlanError(f"«{meta.title}» no se puede revertir automáticamente.{hint}")
        applied = {tid: self._safe_detect(ctx, tid)[0] for tid in revert_ids}
        removing_apps = {
            ident for op, ident in reversed_ops if op in (OP_APP_REMOVE, OP_APP_REMOVE_DNF)
        }
        self._check_revert_blockers({tid for tid in revert_ids if applied[tid]}, ctx, removing_apps=removing_apps)

        # 2) si hay que reinstalar apps, asegurar sus features requeridas
        needed_requires: list[str] = []
        for op, ident in reversed_ops:
            if op not in (OP_APP_INSTALL, OP_APP_INSTALL_DNF):
                continue
            app = self._require_app(ident)
            method = APP_METHOD_DNF if op == OP_APP_INSTALL_DNF else APP_METHOD_AUTO
            for req in app_requires_for(app, method):
                if req not in needed_requires:
                    needed_requires.append(req)
        prepended_ids: set[str] = set()
        if needed_requires:
            for tid in self._expand_apply(needed_requires):
                cls = self.tweaks[tid]
                if not cls.meta.applies_to(self.distro.desktop):
                    raise self._desktop_error(cls.meta.title, cls.meta.desktops)
                plan.steps.append(self._apply_step(tid, cls.meta, ctx, plan))
                prepended_ids.add(tid)

        # 3) pasos inversos en orden inverso al original
        for op, ident in reversed_ops:
            if op in (OP_TWEAK_REVERT, OP_TWEAK_APPLY):
                if op == OP_TWEAK_APPLY and ident in prepended_ids:
                    continue  # ya se añadió como requisito para reinstalar una app
                meta = self._require_tweak(ident).meta
                is_applied, err = self._safe_detect(ctx, ident)
                if err:
                    plan.warnings.append(err)
                if op == OP_TWEAK_REVERT:
                    skip, reason, title = (not is_applied), "No está aplicado", f"Revertir: {meta.title}"
                else:
                    if not meta.applies_to(self.distro.desktop):
                        raise self._desktop_error(meta.title, meta.desktops)
                    skip, reason, title = is_applied, "Ya está aplicado", meta.title
                plan.steps.append(
                    Step(
                        op=op,
                        id=ident,
                        title=title,
                        detail=meta.summary,
                        root=meta.root,
                        risk=meta.risk,
                        category=meta.category,
                        requires=meta.requires,
                        relogin=meta.relogin,
                        reboot=meta.reboot,
                        impact=meta.impact,
                        skip=skip,
                        skip_reason=reason if skip else "",
                    )
                )
            else:
                if op not in (OP_APP_REMOVE, OP_APP_REMOVE_DNF, OP_APP_INSTALL, OP_APP_INSTALL_DNF):
                    raise PlanError(f"Operación de aplicación desconocida en el historial: «{op}».")
                app = self._require_app(ident)
                method = (
                    APP_METHOD_DNF
                    if op in (OP_APP_REMOVE_DNF, OP_APP_INSTALL_DNF)
                    else APP_METHOD_AUTO
                )
                suffix = " (DNF)" if method == APP_METHOD_DNF else ""
                installed, err = self._safe_installed(ctx, app, method)
                if err:
                    plan.warnings.append(err)
                try:
                    if op in (OP_APP_REMOVE, OP_APP_REMOVE_DNF):
                        cmds = app_remove_commands(self.distro, app, method)
                        skip, reason, title = (not installed), "No está instalado", f"Desinstalar {app.name}{suffix}"
                    else:
                        cmds = app_install_commands(self.distro, app, method)
                        skip, reason, title = installed, "Ya está instalado", f"Instalar {app.name}{suffix}"
                except ValueError as exc:
                    raise PlanError(str(exc)) from exc
                plan.steps.append(
                    Step(
                        op=op,
                        id=app.id,
                        title=title,
                        detail=command_preview(cmds),
                        root=True,
                        risk=app.risk,
                        category=app.category,
                        requires=app_requires_for(app, method),
                        impact=("packages",),
                        skip=skip,
                        skip_reason=reason if skip else "",
                    )
                )
        return plan

    def build_plan(
        self, action: str, ids: Iterable[str] | None = None, *, source: str | None = None
    ) -> Plan:
        """Calcula el plan sin modificar el sistema. Lanza PlanError/UnsupportedSystem."""
        if not self.distro.supported:
            raise UnsupportedSystem(self.distro.reason or "Sistema no soportado.")
        if action not in ALL_ACTIONS:
            raise PlanError(f"Acción desconocida: «{action}».")
        method = (source or APP_METHOD_AUTO).strip().lower()
        if method not in APP_METHODS:
            raise PlanError(f"Método de instalación desconocido: «{source}». Usa: auto o dnf.")
        if method != APP_METHOD_AUTO and action not in (ACTION_INSTALL, ACTION_REMOVE):
            raise PlanError("El método DNF solo se puede usar al instalar o desinstalar aplicaciones.")
        clean = _clean_ids(ids)
        ctx = self._probe()
        if action == ACTION_INSTALL:
            return self._plan_install(clean, ctx, method)
        if action == ACTION_REMOVE:
            return self._plan_remove(clean, ctx, method)
        handlers = {
            ACTION_APPLY: self._plan_apply,
            ACTION_REVERT: self._plan_revert,
            ACTION_UPDATE: self._plan_update,
            ACTION_PRESET: self._plan_preset,
            ACTION_UNDO: self._plan_undo,
            ACTION_CLEANUP: self._plan_cleanup,
        }
        return handlers[action](clean, ctx)

    # ------------------------------------------------------------- ejecución
    def execute(
        self,
        plan: Plan,
        *,
        emit: Emit,
        frontend: str = "cli",
        job_id: str | None = None,
        interactive: bool = True,
    ) -> dict[str, Any]:
        """Ejecuta un plan. Nunca lanza: devuelve el JobRecord (status ok/failed)."""
        job_id = job_id or new_job_id()
        log_lines: list[str] = []

        def send(event: dict[str, Any]) -> None:
            event.setdefault("job_id", job_id)
            kind = event.get("type")
            if kind == "step_started":
                log_lines.append(f"→ {event.get('title', '')}")
            elif kind == "log":
                log_lines.append(f"    {event.get('message', '')}")
            elif kind == "step_finished":
                if event.get("ok"):
                    log_lines.append("    ✓ listo")
                else:
                    log_lines.append(f"    ✗ {event.get('error') or 'error'}")
            emit(event)

        record_steps: list[dict[str, Any]] = []
        status = "ok"
        error: str | None = None
        error_kind: str | None = None

        def user_log(message: str) -> None:
            send({"type": "log", "message": message})

        user_ctx = Context(
            self.distro,
            root=False,
            user=self.user,
            backup=self.store.new_backup(job_id),
            log=user_log,
            env=self.env,
            home=self.env.get("HOME"),
        )

        root_batch: list[Step] = []

        def flush_root() -> None:
            nonlocal root_batch
            if not root_batch:
                return
            batch, root_batch = root_batch, []
            results, failure = self._run_root_batch(
                batch, send, job_id, interactive=interactive, frontend=frontend
            )
            record_steps.extend(results)
            if failure is not None:
                raise failure

        try:
            send({"type": "plan", "plan": plan.to_dict()})
            for step in plan.pending:
                if step.root:
                    root_batch.append(step)
                    continue
                if root_batch:
                    flush_root()
                send(
                    {
                        "type": "step_started",
                        "op": step.op,
                        "id": step.id,
                        "title": step.title,
                        "root": step.root,
                        "risk": step.risk,
                    }
                )
                step_ok = True
                step_error: str | None = None
                try:
                    self._run_user_step(step, user_ctx)
                except Exception as exc:  # errores de tweaks o comandos
                    step_ok = False
                    step_error = str(exc) or exc.__class__.__name__
                send(
                    {
                        "type": "step_finished",
                        "op": step.op,
                        "id": step.id,
                        "title": step.title,
                        "ok": step_ok,
                        "error": step_error,
                    }
                )
                record_steps.append(
                    {"op": step.op, "id": step.id, "title": step.title, "ok": step_ok, "error": step_error}
                )
                if not step_ok:
                    raise StepFailed(f"«{step.title}»: {step_error}", op=step.op, id=step.id)
            if root_batch:
                flush_root()
        except AuthCancelled as exc:
            status, error, error_kind = "failed", str(exc), "auth"
        except StepFailed as exc:
            status, error, error_kind = "failed", str(exc), "step"
        except PrivilegeError as exc:
            status, error, error_kind = "failed", str(exc), "privilege"
        except Exception as exc:  # cualquier fallo inesperado queda registrado
            status, error, error_kind = "failed", str(exc) or exc.__class__.__name__, "error"

        # Log completo del trabajo (mismo formato que la consola) para depurar.
        log_file: str | None = None
        try:
            logs_dir = self.store.state_dir / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_path = logs_dir / f"{job_id}.log"
            header = [
                f"Fedorautil · trabajo {job_id}",
                f"fecha: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
                f"acción: {plan.action} · ids: {', '.join(plan.ids) or '—'}",
                f"estado: {status}",
                "",
            ]
            log_path.write_text("\n".join(header + log_lines) + "\n", encoding="utf-8")
            log_file = str(log_path)
        except OSError:
            log_file = None

        record: dict[str, Any] = {
            "job_id": job_id,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action": plan.action,
            "ids": list(plan.ids),
            "status": status,
            "error": error,
            "error_kind": error_kind,
            "steps": record_steps,
            "user": self.user,
            "frontend": frontend,
            "relogin": plan.relogin,
            "reboot": plan.reboot,
            "log_file": log_file,
        }
        try:
            self.store.append_record(record)
        except OSError:
            pass
        try:
            send({"type": "finished", "ok": status == "ok", "record": record})
        except Exception:
            pass
        return record

    def _run_user_step(self, step: Step, ctx: Context) -> None:
        cls = self.tweaks.get(step.id)
        if cls is None:
            raise FedorautilError(f"Tweak desconocido: «{step.id}».")
        tweak = cls()
        if step.op == OP_TWEAK_APPLY:
            tweak.apply(ctx)
        elif step.op == OP_TWEAK_REVERT:
            tweak.revert(ctx)
        else:
            raise FedorautilError(f"El paso «{step.op}» requiere root y no puede ejecutarse como usuario.")

    def _run_root_batch(
        self,
        steps: list[Step],
        send: Emit,
        job_id: str,
        *,
        interactive: bool,
        frontend: str = "cli",
    ) -> tuple[list[dict[str, Any]], FedorautilError | None]:
        """Ejecuta pasos root en el helper. Devuelve (resultados, fallo o None)."""
        payload = {
            "version": 1,
            "job_id": job_id,
            "user": self.user,
            "steps": [{"op": s.op, "id": s.id} for s in steps],
        }
        if self.distro.desktop in ("kde", "xfce"):
            payload["desktop"] = self.distro.desktop
        results: list[dict[str, Any]] = [
            {"op": s.op, "id": s.id, "title": s.title, "ok": False, "error": None} for s in steps
        ]
        finished: set[int] = set()
        done_msg: dict[str, Any] | None = None
        raw_tail: deque[str] = deque(maxlen=8)

        def on_line(line: str) -> None:
            nonlocal done_msg
            text = line.strip()
            if not text:
                return
            try:
                msg = json.loads(text)
            except ValueError:
                raw_tail.append(text)
                send({"type": "log", "message": text})
                return
            if not isinstance(msg, dict):
                raw_tail.append(text)
                return
            kind = msg.get("type")
            if kind == "log":
                send({"type": "log", "message": str(msg.get("message", ""))})
            elif kind == "step_started":
                i = msg.get("index")
                if isinstance(i, int) and 0 <= i < len(steps):
                    s = steps[i]
                    send(
                        {
                            "type": "step_started",
                            "op": s.op,
                            "id": s.id,
                            "title": s.title,
                            "root": True,
                            "risk": s.risk,
                        }
                    )
            elif kind == "step_finished":
                i = msg.get("index")
                if isinstance(i, int) and 0 <= i < len(steps):
                    ok = bool(msg.get("ok"))
                    err = msg.get("error")
                    results[i]["ok"] = ok
                    results[i]["error"] = err
                    finished.add(i)
                    send(
                        {
                            "type": "step_finished",
                            "op": steps[i].op,
                            "id": steps[i].id,
                            "title": steps[i].title,
                            "ok": ok,
                            "error": err,
                        }
                    )
            elif kind == "done":
                done_msg = msg

        returncode = 0
        mode = "?"
        try:
            returncode, mode = self.launcher(
                payload,
                frontend=frontend,
                interactive=interactive,
                env=self.env,
                forced=self.privilege,
                on_line=on_line,
            )
        except PrivilegeError as exc:
            return [results[i] for i in sorted(finished)], exc
        except Exception as exc:
            return [results[i] for i in sorted(finished)], PrivilegeError(
                f"No se pudo lanzar el helper root: {exc}"
            )

        recorded = [results[i] for i in sorted(finished)]

        if done_msg is None:
            tail = " | ".join(list(raw_tail)[-3:])
            detail = f" {tail}" if tail else ""
            if mode == "pkexec" and returncode in (126, 127):
                return recorded, AuthCancelled(
                    "Autenticación cancelada o agente polkit no disponible (pkexec)." + detail
                )
            if mode == "sudo":
                return recorded, AuthCancelled(
                    "Autenticación con sudo cancelada, fallida o caducada." + detail
                )
            return recorded, PrivilegeError(
                f"El helper root terminó de forma inesperada (código {returncode}).{detail}"
            )
        if not done_msg.get("ok"):
            failed = next((r for r in recorded if not r["ok"]), None)
            if failed is not None:
                return recorded, StepFailed(
                    f"«{failed['title']}»: {failed['error']}", op=failed["op"], id=failed["id"]
                )
            return recorded, PrivilegeError(
                str(done_msg.get("error") or "El helper root informó de un fallo.")
            )
        if len(finished) != len(steps):
            faltan = [steps[i].title for i in range(len(steps)) if i not in finished]
            return recorded, PrivilegeError(
                "El helper root no confirmó todos los pasos: " + ", ".join(f"«{title}»" for title in faltan)
            )
        return recorded, None

    # ------------------------------------------------------------------ estado
    def build_state(self, *, history_limit: int = 10) -> dict[str, Any]:
        """Instantánea para la UI: catálogo + estado detectado + historial."""
        ctx = self._probe()
        supported = self.distro.supported

        apps: list[dict[str, Any]] = []
        for app in self.catalog.sorted_apps():
            data = app.to_dict()
            installed, err = self._safe_installed(ctx, app) if supported else (False, None)
            dnf_pkg = app_dnf_package(app)
            installed_dnf, err_dnf = (
                self._safe_installed(ctx, app, APP_METHOD_DNF) if (supported and dnf_pkg) else (False, None)
            )
            data["installed"] = installed
            data["installed_dnf"] = installed_dnf
            data["dnf_package"] = dnf_pkg
            data["dnf_ok"] = bool(dnf_pkg)
            data["desktop_ok"] = desktop_compatible(app.desktops, self.distro.desktop)
            data["impact"] = ["packages"]
            detect_err = err or err_dnf
            if detect_err:
                data["detect_error"] = detect_err
            apps.append(data)

        tweaks: list[dict[str, Any]] = []
        for tid, cls in sorted(self.tweaks.items(), key=lambda item: (item[1].meta.category, item[1].meta.title.lower())):
            meta = cls.meta
            available = meta.applies_to(self.distro.desktop)
            applied, err = self._safe_detect(ctx, tid) if (supported and available) else (False, None)
            data = meta.to_dict()
            data["applied"] = applied
            data["available"] = available
            if err:
                data["detect_error"] = err
            tweaks.append(data)

        presets = []
        for preset in sorted(self.catalog.presets.values(), key=lambda p: p.name.lower()):
            data = preset.to_dict()
            data["tweak_ids"] = preset.tweak_ids_for(self.distro.desktop)
            presets.append(data)

        history = self.store.history(history_limit)
        return {
            "version": __version__,
            "distro": self.distro.to_dict(),
            "apps": apps,
            "tweaks": tweaks,
            "presets": presets,
            "updates": updates.list_components(),
            "cleanup": dict(updates.CLEANUP_INFO),
            "impact_labels": IMPACT_LABELS,
            "history": history,
            "can_undo": any(can_undo(r) for r in self.store.history(limit=0)),
        }

    def state_light(self) -> dict[str, Any]:
        """Sin detecciones: catálogo y distro (para listados rápidos)."""
        return {
            "version": __version__,
            "distro": self.distro.to_dict(),
            "apps": [a.to_dict() for a in self.catalog.sorted_apps()],
            "tweaks": [cls.meta.to_dict() for cls in self.tweaks.values()],
            "presets": [p.to_dict() for p in self.catalog.presets.values()],
            "updates": updates.list_components(),
            "cleanup": dict(updates.CLEANUP_INFO),
            "history": self.store.history(10),
        }
