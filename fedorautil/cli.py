"""Interfaz de línea de comandos de Fedorautil.

Sin argumentos abre la TUI. `fedorautil web` abre la interfaz web local.
El resto de subcomandos son operaciones no interactivas (con --dry-run, --yes
y --json) pensadas también para scripts.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from typing import Any, Sequence

from . import __version__
from .core.catalog import CATEGORY_LABELS
from .core.distro import detect_distro
from .core.errors import PlanError, UnsupportedSystem
from .core.models import (
    ACTION_APPLY,
    ACTION_CLEANUP,
    ACTION_INSTALL,
    ACTION_PRESET,
    ACTION_REMOVE,
    ACTION_REVERT,
    ACTION_UNDO,
    ACTION_UPDATE,
    DESKTOP_LABELS,
    OP_TWEAK_APPLY,
    OP_TWEAK_REVERT,
    Plan,
)
from .core.privileges import helper_command, resolve_mode
from .core.runner import JobRunner

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_UNSUPPORTED = 4

ACTION_TITLES = {
    ACTION_INSTALL: "Instalar aplicaciones",
    ACTION_REMOVE: "Desinstalar aplicaciones",
    ACTION_APPLY: "Aplicar tweaks y features",
    ACTION_REVERT: "Revertir tweaks y features",
    ACTION_UPDATE: "Actualizar el sistema",
    ACTION_PRESET: "Aplicar preset",
    ACTION_UNDO: "Deshacer un trabajo",
    ACTION_CLEANUP: "Limpieza del sistema",
}

RISK_LABELS = {"low": "bajo", "medium": "medio", "high": "alto"}


class _Colors:
    def __init__(self, enabled: bool):
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def bold(self, text: str) -> str:
        return self._wrap("1", text)

    def dim(self, text: str) -> str:
        return self._wrap("2", text)

    def red(self, text: str) -> str:
        return self._wrap("31", text)

    def green(self, text: str) -> str:
        return self._wrap("32", text)

    def yellow(self, text: str) -> str:
        return self._wrap("33", text)

    def cyan(self, text: str) -> str:
        return self._wrap("36", text)


C = _Colors(False)


def _setup_colors(no_color: bool) -> None:
    global C
    enabled = (
        not no_color
        and "NO_COLOR" not in os.environ
        and hasattr(sys.stdout, "isatty")
        and sys.stdout.isatty()
    )
    C = _Colors(enabled)


def _err(message: str) -> None:
    print(C.red("✗ ") + message, file=sys.stderr)


def _refuse_root() -> bool:
    if os.geteuid() == 0:
        _err(
            "Ejecuta fedorautil como tu usuario normal, no como root. "
            "Solo se pedirán privilegios para los pasos que los necesiten."
        )
        return True
    return False


class _EventPrinter:
    """Imprime los eventos del motor en la terminal (o los silencia en --json)."""

    def __init__(self, *, quiet: bool = False, show_logs: bool = True):
        self.quiet = quiet
        self.show_logs = show_logs

    def __call__(self, event: dict[str, Any]) -> None:
        if self.quiet:
            return
        kind = event.get("type")
        if kind == "step_started":
            print("\n" + C.bold("→ " + str(event.get("title", ""))))
        elif kind == "log":
            if self.show_logs:
                for line in str(event.get("message", "")).splitlines():
                    print("   " + line)
        elif kind == "step_finished":
            if event.get("ok"):
                print("   " + C.green("✓ listo"))
            else:
                print("   " + C.red("✗ " + str(event.get("error") or "error")))


def print_plan(plan: Plan, *, verbose: bool = False) -> None:
    title = ACTION_TITLES.get(plan.action, plan.action)
    pending = len(plan.pending)
    skipped = len(plan.steps) - pending
    header = f"Plan: {title} · {pending} paso(s)"
    if skipped:
        header += f", {skipped} omitido(s)"
    print(C.bold(header))
    for i, step in enumerate(plan.steps, 1):
        if step.skip:
            print(f"  {i}. {C.dim(step.title + ' — ' + step.skip_reason)}")
            continue
        flags: list[str] = []
        if step.root:
            flags.append("root")
        if step.risk != "low":
            flags.append(f"riesgo {RISK_LABELS.get(step.risk, step.risk)}")
        if step.relogin:
            flags.append("cerrar sesión")
        if step.reboot:
            flags.append("reiniciar")
        flag_text = C.dim(f" [{', '.join(flags)}]") if flags else ""
        print(f"  {i}. {step.title}{flag_text}")
        if step.detail and (step.op.startswith("app.") or step.op.startswith("update.")):
            print("     " + C.dim(step.detail))
        elif verbose and step.detail:
            print("     " + C.dim(step.detail))
    for note in plan.notes:
        print(C.dim("  · " + note))
    for warning in plan.warnings:
        print(C.yellow("  ⚠ " + warning))


def _confirm() -> bool | None:
    if not sys.stdin.isatty():
        _err("Entrada no interactiva: vuelve a ejecutar con --yes para confirmar.")
        return None
    try:
        answer = input(C.bold("¿Continuar? [s/N] "))
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("s", "si", "sí", "y", "yes")


def _finish_record(record: dict[str, Any], *, json_mode: bool) -> int:
    ok = record.get("status") == "ok"
    if json_mode:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        print()
        if ok:
            print(C.green(f"✓ Trabajo {record['job_id']} completado."))
            if record.get("relogin"):
                print(C.yellow("  Cierra sesión y vuelve a entrar para que los cambios de grupos surtan efecto."))
            if record.get("reboot"):
                print(C.yellow("  Reinicia el sistema para terminar."))
        else:
            _err(f"Trabajo {record['job_id']} fallido: {record.get('error')}")
    if ok:
        return EXIT_OK
    if record.get("error_kind") == "auth":
        if not json_mode:
            print(C.dim("  Puedes probar con FEDORAUTIL_PRIVILEGE=sudo fedorautil … si pkexec no está disponible."))
        return EXIT_AUTH
    return EXIT_FAIL


def _run_action(
    runner: JobRunner,
    action: str,
    ids: Sequence[str],
    args: argparse.Namespace,
    *,
    source: str | None = None,
) -> int:
    try:
        plan = runner.build_plan(action, ids, source=source)
    except UnsupportedSystem as exc:
        _err(str(exc))
        return EXIT_UNSUPPORTED
    except PlanError as exc:
        _err(str(exc))
        return EXIT_USAGE

    if args.dry_run:
        if args.json:
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
        else:
            print_plan(plan, verbose=args.verbose)
        return EXIT_OK

    if plan.is_empty:
        if args.json:
            print(json.dumps({"action": action, "status": "noop", "plan": plan.to_dict()}, ensure_ascii=False))
        else:
            print_plan(plan, verbose=args.verbose)
            print(C.dim("Nada que hacer: el sistema ya está en el estado deseado."))
        return EXIT_OK

    if not args.json:
        print_plan(plan, verbose=args.verbose)
    if not args.yes:
        answer = _confirm()
        if answer is None:
            return EXIT_USAGE
        if not answer:
            print("Cancelado.")
            return EXIT_FAIL

    printer = _EventPrinter(quiet=args.json)
    record = runner.execute(plan, emit=printer, frontend="cli", interactive=True)
    return _finish_record(record, json_mode=args.json)


# --------------------------------------------------------------------- comandos
def cmd_list(runner: JobRunner, args: argparse.Namespace) -> int:
    kind = args.kind
    if kind == "apps":
        if args.json:
            print(json.dumps([a.to_dict() for a in runner.catalog.sorted_apps()], ensure_ascii=False, indent=2))
            return EXIT_OK
        for app in runner.catalog.sorted_apps():
            req = f"  requiere: {', '.join(app.requires)}" if app.requires else ""
            print(
                f"{app.id:<18} {CATEGORY_LABELS.get(app.category, app.category):<11} "
                f"{app.source:<7} {app.name}{C.dim(req)}"
            )
        print(C.dim(f"\n{len(runner.catalog.apps)} aplicaciones. Detalle: fedorautil list apps --json"))
        return EXIT_OK
    if kind in ("tweaks", "features"):
        wanted = "features" if kind == "features" else "tweaks"
        items = [cls.meta for cls in runner.tweaks.values() if cls.meta.section == wanted]
        items.sort(key=lambda m: (m.category, m.title.lower()))
        if args.json:
            print(json.dumps([m.to_dict() for m in items], ensure_ascii=False, indent=2))
            return EXIT_OK
        for meta in items:
            desks = f" [{'/'.join(meta.desktops)}]" if meta.desktops else ""
            root = "root" if meta.root else "usuario"
            flags = [root, f"riesgo {RISK_LABELS.get(meta.risk, meta.risk)}"]
            if not meta.revertible:
                flags.append("no reversible")
            print(f"{meta.id:<29} {meta.title}{desks} {C.dim('(' + ', '.join(flags) + ')')}")
        print(C.dim(f"\n{len(items)} elementos. Detalle: fedorautil list {kind} --json"))
        return EXIT_OK
    if kind == "presets":
        presets = sorted(runner.catalog.presets.values(), key=lambda p: p.name.lower())
        if args.json:
            print(json.dumps([p.to_dict() for p in presets], ensure_ascii=False, indent=2))
            return EXIT_OK
        for preset in presets:
            print(f"{preset.id:<14} {preset.name}: {preset.summary}")
        return EXIT_OK
    return EXIT_USAGE


def cmd_search(runner: JobRunner, args: argparse.Namespace) -> int:
    query = " ".join(args.query).strip().lower()
    if not query:
        _err("Indica un texto a buscar.")
        return EXIT_USAGE

    def matches(*fields: str) -> bool:
        return any(query in field.lower() for field in fields)

    apps = [a for a in runner.catalog.sorted_apps() if matches(a.id, a.name, a.summary, a.package, a.category)]
    tweaks = [
        cls.meta
        for cls in runner.tweaks.values()
        if matches(cls.meta.id, cls.meta.title, cls.meta.summary, cls.meta.category)
    ]
    tweaks.sort(key=lambda m: (m.section, m.category, m.title.lower()))
    if args.json:
        print(
            json.dumps(
                {
                    "query": query,
                    "apps": [a.to_dict() for a in apps],
                    "tweaks": [m.to_dict() for m in tweaks],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK
    if apps:
        print(C.bold("Aplicaciones"))
        for app in apps:
            print(f"  {app.id:<18} {app.name} — {app.summary}")
    if tweaks:
        print(C.bold("Tweaks y features"))
        for meta in tweaks:
            print(f"  {meta.id:<29} {meta.title} — {meta.summary}")
    if not apps and not tweaks:
        print(f"Sin resultados para «{query}».")
    return EXIT_OK


def cmd_status(runner: JobRunner, args: argparse.Namespace) -> int:
    distro = runner.distro
    if args.json:
        print(json.dumps(distro.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(C.bold("Fedorautil · estado del sistema"))
        print(f"  Sistema:     {distro.os_name}")
        print(f"  Fedora:      {distro.version_id or '—'}  (edición: {distro.variant_id or '—'})")
        print(f"  Escritorio:  {distro.desktop_label}")
        print(f"  DNF:         {distro.dnf or 'no encontrado'}")
        print(f"  Flatpak:     {'sí' if distro.has_flatpak else 'no'}")
        print(f"  Atómica:     {'sí' if distro.is_atomic else 'no'}")
        if distro.supported:
            print(C.green("  Soporte:     sí"))
        else:
            print(C.yellow(f"  Soporte:     no — {distro.reason}"))
    return EXIT_OK if distro.supported else EXIT_UNSUPPORTED


def cmd_doctor(runner: JobRunner, args: argparse.Namespace) -> int:
    distro = runner.distro
    env = runner.env
    try:
        mode = resolve_mode("cli", env=env)
        mode_text = mode
    except Exception as exc:  # noqa: BLE001
        mode_text = f"no disponible ({exc})"
    helper = helper_command(env)
    checks: list[tuple[bool, str, str]] = [
        (distro.is_fedora, "Fedora", distro.os_name),
        (bool(distro.version_id), "Versión de Fedora", distro.version_id or "desconocida"),
        (distro.desktop in ("kde", "xfce"), "Escritorio KDE Plasma o Xfce", distro.desktop_label),
        (not distro.is_atomic, "Fedora tradicional (no atómica)", "atómica" if distro.is_atomic else "tradicional"),
        (distro.dnf is not None, "Gestor de paquetes", distro.dnf or "falta dnf/dnf5"),
        (shutil.which("pkexec", path=env.get("PATH")) is not None, "pkexec", "disponible" if shutil.which("pkexec", path=env.get("PATH")) else "no encontrado"),
        (shutil.which("sudo", path=env.get("PATH")) is not None, "sudo", "disponible" if shutil.which("sudo", path=env.get("PATH")) else "no encontrado"),
        (True, "Modo de privilegios para terminal", mode_text),
        (True, "Helper root", " ".join(helper)),
        (distro.has_flatpak, "Flatpak", "instalado" if distro.has_flatpak else "se instalará con el feature Flathub"),
    ]
    if args.json:
        print(
            json.dumps(
                {
                    "supported": distro.supported,
                    "reason": distro.reason,
                    "privilege_mode": mode_text,
                    "helper": helper,
                    "checks": [{"ok": ok, "name": name, "value": value} for ok, name, value in checks],
                    "distro": distro.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(C.bold("Diagnóstico de Fedorautil"))
        for ok, name, value in checks:
            mark = C.green("✓") if ok else C.yellow("•")
            print(f"  {mark} {name:<36} {value}")
        if distro.supported:
            print(C.green("\nTodo listo: este sistema es compatible con Fedorautil."))
        else:
            print(C.yellow(f"\nSistema no soportado: {distro.reason}"))
    return EXIT_OK if distro.supported else EXIT_UNSUPPORTED


def cmd_history(runner: JobRunner, args: argparse.Namespace) -> int:
    if args.limit < 0:
        _err("--limit debe ser un número mayor o igual que 0.")
        return EXIT_USAGE
    records = runner.store.history(args.limit)
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return EXIT_OK
    if not records:
        print("No hay trabajos en el historial.")
        return EXIT_OK
    for rec in records:
        mark = C.green("✓") if rec.get("status") == "ok" else C.red("✗")
        steps = ", ".join(f"{s.get('op')}:{s.get('id')}" for s in rec.get("steps", [])) or "—"
        print(
            f"{mark} {rec.get('job_id', '?'):<24} {rec.get('ts', '')}  {rec.get('action', ''):<8} "
            f"{rec.get('ids', [])}  {C.dim(steps)}"
        )
    return EXIT_OK


def cmd_preset(runner: JobRunner, args: argparse.Namespace) -> int:
    action = args.action
    if action == "list":
        return cmd_list(runner, argparse.Namespace(kind="presets", json=args.json))
    if not args.name:
        _err(f"Uso: fedorautil preset {action} NOMBRE")
        return EXIT_USAGE
    if action == "show":
        preset = runner.catalog.presets.get(args.name)
        if preset is None:
            _err(f"Preset desconocido: «{args.name}».")
            return EXIT_USAGE
        if args.json:
            print(json.dumps(preset.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"{C.bold(preset.name)} ({preset.id})")
            print(f"  {preset.summary}")
            print(f"  Apps:     {', '.join(preset.apps) or '—'}")
            print(f"  Features: {', '.join(preset.features) or '—'}")
            print(f"  Tweaks:   {', '.join(preset.tweaks) or '—'}")
            for desktop, items in preset.tweaks_by_desktop.items():
                print(f"  Tweaks {DESKTOP_LABELS.get(desktop, desktop)}: {', '.join(items) or '—'}")
        return EXIT_OK
    return _run_action(runner, ACTION_PRESET, [args.name], args)


def cmd_web(runner: JobRunner, args: argparse.Namespace) -> int:
    if not 0 <= args.port <= 65535:
        _err("El puerto debe estar entre 0 y 65535.")
        return EXIT_USAGE
    try:
        from .web.server import serve_web
    except ImportError as exc:  # pragma: no cover
        _err(f"No se pudo cargar la interfaz web: {exc}")
        return EXIT_FAIL
    return serve_web(
        port=args.port,
        open_browser=not args.no_browser,
        auto_shutdown=not args.no_shutdown,
        runner=runner,
    )


def cmd_tui(args: argparse.Namespace | None = None) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        _err("La TUI necesita una terminal interactiva. Prueba: fedorautil --help, fedorautil list, fedorautil web…")
        return EXIT_USAGE
    try:
        from .tui.app import run_tui
    except ImportError as exc:
        _err(
            "La TUI necesita Textual (paquete python3-textual en Fedora). "
            f"Instálalo con: sudo dnf install python3-textual  ({exc})"
        )
        return EXIT_FAIL
    return run_tui()


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fedorautil",
        description="Utilidad tipo WinUtil para Fedora con KDE Plasma o Xfce.",
        epilog="Sin argumentos abre la TUI. Ejemplos: fedorautil install firefox vlc · fedorautil apply dnf.parallel --dry-run · fedorautil web",
    )
    parser.add_argument("--version", action="version", version=f"fedorautil {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry-run", action="store_true", help="Muestra el plan sin ejecutar nada.")
    common.add_argument("-y", "--yes", action="store_true", help="No pedir confirmación.")
    common.add_argument("--json", action="store_true", help="Salida en JSON (sin logs).")
    common.add_argument("-v", "--verbose", action="store_true", help="Muestra más detalle.")
    common.add_argument("--no-color", action="store_true", help="Desactiva el color.")

    sub = parser.add_subparsers(dest="command")

    sub.add_parser("tui", parents=[common], help="Abre la TUI (igual que ejecutar fedorautil sin argumentos).")

    web = sub.add_parser("web", parents=[common], help="Abre la interfaz web local en el navegador.")
    web.add_argument("--port", type=int, default=0, help="Puerto local (0 = aleatorio).")
    web.add_argument("--no-browser", action="store_true", help="No abrir el navegador automáticamente.")
    web.add_argument("--no-shutdown", action="store_true", help="No cerrar el servidor al cerrar la pestaña.")

    lst = sub.add_parser("list", parents=[common], help="Lista apps, tweaks, features o presets del catálogo.")
    lst.add_argument("kind", choices=["apps", "tweaks", "features", "presets"])

    search = sub.add_parser("search", parents=[common], help="Busca apps y tweaks en el catálogo.")
    search.add_argument("query", nargs="+")

    sub.add_parser("status", parents=[common], help="Muestra el estado de Fedora, el escritorio y el soporte.")
    sub.add_parser("doctor", parents=[common], help="Comprueba los requisitos del sistema.")

    install = sub.add_parser("install", parents=[common], help="Instala aplicaciones del catálogo.")
    install.add_argument(
        "--source",
        choices=["auto", "dnf"],
        default="auto",
        help="Método: auto (origen del catálogo) o dnf (solo paquetes de Fedora/RPM Fusion).",
    )
    install.add_argument("ids", nargs="+", metavar="APP")

    remove = sub.add_parser("remove", parents=[common], help="Desinstala aplicaciones del catálogo.")
    remove.add_argument(
        "--source",
        choices=["auto", "dnf"],
        default="auto",
        help="Método con el que se instaló la app (auto o dnf).",
    )
    remove.add_argument("ids", nargs="+", metavar="APP")

    apply = sub.add_parser("apply", parents=[common], help="Aplica tweaks o features (incluye dependencias).")
    apply.add_argument("ids", nargs="+", metavar="TWEAK")

    revert = sub.add_parser("revert", parents=[common], help="Revierte tweaks o features.")
    revert.add_argument("ids", nargs="+", metavar="TWEAK")

    update = sub.add_parser("update", parents=[common], help="Actualiza paquetes DNF y/o Flatpak.")
    update.add_argument("components", nargs="*", metavar="dnf|flatpak", help="Componentes (por defecto: todos).")

    sub.add_parser(
        "cleanup",
        parents=[common],
        help="Limpieza: caché de DNF, paquetes huérfanos, runtimes Flatpak sin usar y diario antiguo.",
    )

    preset = sub.add_parser("preset", parents=[common], help="Lista, muestra o aplica presets.")
    preset.add_argument("action", choices=["list", "show", "apply"])
    preset.add_argument("name", nargs="?")

    history = sub.add_parser("history", parents=[common], help="Muestra el historial de trabajos.")
    history.add_argument("--limit", type=int, default=10, help="Número de trabajos a mostrar.")

    undo = sub.add_parser("undo", parents=[common], help="Deshace el último trabajo reversible o uno indicado.")
    undo.add_argument("job_id", nargs="?", help="ID del trabajo (por defecto, el último reversible).")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_colors(bool(getattr(args, "no_color", False)))

    command = getattr(args, "command", None)
    if command is None:
        if _refuse_root():
            return EXIT_USAGE
        return cmd_tui(args)

    if command == "tui":
        if _refuse_root():
            return EXIT_USAGE
        return cmd_tui(args)

    if command == "web":
        if _refuse_root():
            return EXIT_USAGE
    if command in ("install", "remove", "apply", "revert", "update", "undo", "cleanup"):
        if _refuse_root():
            return EXIT_USAGE

    # Construcción perezosa del runner: los subcomandos de solo lectura también
    # lo usan para cargar catálogo y detectar el sistema.
    runner = JobRunner()

    if command == "web":
        return cmd_web(runner, args)
    if command == "list":
        return cmd_list(runner, args)
    if command == "search":
        return cmd_search(runner, args)
    if command == "status":
        return cmd_status(runner, args)
    if command == "doctor":
        return cmd_doctor(runner, args)
    if command == "history":
        return cmd_history(runner, args)
    if command == "preset":
        return cmd_preset(runner, args)

    if command in ("install", "remove", "apply", "revert", "update", "undo", "cleanup"):
        if command == "cleanup":
            return _run_action(runner, ACTION_CLEANUP, [], args)
        if command == "install":
            return _run_action(runner, ACTION_INSTALL, args.ids, args, source=args.source)
        if command == "remove":
            return _run_action(runner, ACTION_REMOVE, args.ids, args, source=args.source)
        if command == "apply":
            return _run_action(runner, ACTION_APPLY, args.ids, args)
        if command == "revert":
            return _run_action(runner, ACTION_REVERT, args.ids, args)
        if command == "update":
            return _run_action(runner, ACTION_UPDATE, args.components, args)
        if command == "undo":
            return _run_action(runner, ACTION_UNDO, [args.job_id] if args.job_id else [], args)

    parser.print_help()
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
