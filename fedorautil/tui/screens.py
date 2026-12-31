"""Pantallas modales de la TUI: confirmación, ejecución, resultado y mensajes."""

from __future__ import annotations

from typing import Any

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, RichLog, Static

from ..core.models import (
    ACTION_APPLY,
    ACTION_CLEANUP,
    ACTION_INSTALL,
    ACTION_PRESET,
    ACTION_REMOVE,
    ACTION_REVERT,
    ACTION_UNDO,
    ACTION_UPDATE,
    IMPACT_LABELS,
    Plan,
)

ACTION_LABELS = {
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


def plan_markup(plan: Plan) -> str:
    """Resumen del plan para el diálogo de confirmación (Rich markup)."""
    pending = len(plan.pending)
    lines: list[str] = [
        f"[bold]{escape(ACTION_LABELS.get(plan.action, plan.action))}[/bold]"
        f"  [dim]· {pending} paso(s) a ejecutar, {len(plan.steps) - pending} omitido(s)[/dim]"
    ]
    for i, step in enumerate(plan.steps, 1):
        if step.skip:
            lines.append(f"[dim]{i}. {escape(step.title)} — {escape(step.skip_reason)}[/dim]")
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
        if step.impact:
            flags.append("toca: " + ", ".join(IMPACT_LABELS.get(x, x).lower() for x in step.impact))
        lines.append(f"[bold]{i}. {escape(step.title)}[/bold] [dim]({escape(', '.join(flags))})[/dim]")
        if step.detail:
            lines.append(f"   [dim]{escape(step.detail)}[/dim]")
    if plan.notes:
        lines.append("")
        for note in plan.notes:
            lines.append(f"[dim]· {escape(note)}[/dim]")
    if plan.warnings:
        lines.append("")
        for warning in plan.warnings:
            lines.append(f"[yellow]⚠ {escape(warning)}[/yellow]")
    if plan.pending:
        lines.append("")
        if plan.needs_root:
            lines.append("[cyan]Se pedirá autenticación de administrador una sola vez para los pasos root.[/cyan]")
        else:
            lines.append("[cyan]Todos los pasos se ejecutan con tu usuario; no hace falta contraseña.[/cyan]")
        if plan.relogin:
            lines.append("[yellow]· Al terminar tendrás que cerrar sesión y volver a entrar.[/yellow]")
        if plan.reboot:
            lines.append("[yellow]· Al terminar tendrás que reiniciar el sistema.[/yellow]")
    return "\n".join(lines)


class ConfirmScreen(ModalScreen[bool]):
    """Diálogo de confirmación con el plan detallado. Devuelve True para aplicar."""

    BINDINGS = [
        Binding("y", "accept", "Aplicar", show=False),
        Binding("n", "cancel", "Cancelar", show=False),
        Binding("escape", "cancel", "Cancelar", show=False),
    ]

    def __init__(self, plan: Plan):
        super().__init__()
        self.plan = plan

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Static("[bold]Confirmar plan[/bold]", id="confirm-title")
            with VerticalScroll(id="confirm-scroll"):
                yield Static(plan_markup(self.plan), id="confirm-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancelar (n)", id="cancel")
                yield Button("Aplicar (y)", id="accept", variant="primary")

    def on_mount(self) -> None:
        # El foco se coloca cuando los hijos ya están montados. Por defecto en
        # Cancelar: Enter no aplica nada por accidente.
        self.call_after_refresh(self._focus_cancel)

    def _focus_cancel(self) -> None:
        try:
            self.query_one("#cancel", Button).focus()
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "accept")

    def action_accept(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class JobScreen(ModalScreen[dict[str, Any]]):
    """Ejecuta el plan en un hilo y muestra la salida en vivo. Devuelve el JobRecord."""

    BINDINGS = [
        Binding("q", "noop", show=False),
        Binding("a", "noop", show=False),
        Binding("u", "noop", show=False),
        Binding("t", "noop", show=False),
        Binding("r", "noop", show=False),
        Binding("1", "noop", show=False),
        Binding("2", "noop", show=False),
        Binding("3", "noop", show=False),
        Binding("4", "noop", show=False),
    ]

    def __init__(self, runner, plan: Plan, *, interactive: bool = True):
        super().__init__()
        self.runner = runner
        self.plan = plan
        self.interactive = interactive
        self._total = len(plan.pending)
        self._started = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="job-dialog"):
            yield Static(
                f"[bold]{escape(ACTION_LABELS.get(self.plan.action, self.plan.action))}[/bold]"
                f"  [dim]· {self._total} paso(s)[/dim]",
                id="job-title",
            )
            yield Static("[cyan]Ejecutando…[/cyan]", id="job-status")
            yield RichLog(id="job-log", markup=False, highlight=False, wrap=True, max_lines=5000)

    def on_mount(self) -> None:
        self.call_after_refresh(self._start)

    def _start(self) -> None:
        try:
            self.query_one("#job-log", RichLog).focus()
        except Exception:
            pass
        self.run_worker(self._work, thread=True, group="job", exclusive=True)

    def _work(self) -> None:
        try:
            record = self.runner.execute(
                self.plan,
                emit=lambda event: self.app.call_from_thread(self._on_event, event),
                frontend="tui",
                interactive=self.interactive,
            )
        except Exception as exc:  # execute() no debería lanzar; red de seguridad
            record = {
                "job_id": "?",
                "action": self.plan.action,
                "ids": list(self.plan.ids),
                "status": "failed",
                "error": str(exc) or exc.__class__.__name__,
                "error_kind": "error",
                "steps": [],
                "log_file": None,
                "relogin": False,
                "reboot": False,
            }
        try:
            self.app.call_from_thread(self._finish, record)
        except Exception:
            pass

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        log = self.query_one("#job-log", RichLog)
        status = self.query_one("#job-status", Static)
        if kind == "step_started":
            self._started += 1
            status.update(
                f"[cyan]Paso {self._started}/{self._total}:[/cyan] {escape(str(event.get('title', '')))}"
            )
            log.write(Text(f"→ {event.get('title', '')}", style="bold"))
        elif kind == "log":
            for line in str(event.get("message", "")).splitlines():
                log.write(line)
        elif kind == "step_finished":
            if event.get("ok"):
                log.write(Text("  ✓ listo", style="green"))
            else:
                log.write(Text(f"  ✗ {event.get('error') or 'error'}", style="bold red"))
            log.write("")
        elif kind == "finished":
            ok = bool(event.get("ok"))
            status.update("[green]Terminado.[/green]" if ok else "[red]Terminado con errores.[/red]")

    def _finish(self, record: dict[str, Any]) -> None:
        self.dismiss(record)

    def action_noop(self) -> None:
        """Bloquea atajos globales mientras hay un trabajo en curso."""


class ResultScreen(ModalScreen[None]):
    """Resumen final de un trabajo."""

    BINDINGS = [
        Binding("escape", "close", "Cerrar", show=False),
        Binding("q", "close", "Cerrar", show=False),
        Binding("enter", "close", "Cerrar", show=False),
    ]

    def __init__(self, record: dict[str, Any]):
        super().__init__()
        self.record = record

    def _markup(self) -> str:
        rec = self.record
        ok = rec.get("status") == "ok"
        lines: list[str] = []
        lines.append(
            f"[bold]{escape(ACTION_LABELS.get(rec.get('action', ''), str(rec.get('action', ''))))}[/bold]"
            f"  [dim]· trabajo {escape(str(rec.get('job_id', '?')))}[/dim]"
        )
        if ok:
            lines.append("[green]✓ Completado con éxito.[/green]")
        else:
            lines.append(f"[red]✗ Fallido:[/red] {escape(str(rec.get('error') or 'error desconocido'))}")
        lines.append("")
        for step in rec.get("steps", []):
            mark = "[green]✓[/green]" if step.get("ok") else "[red]✗[/red]"
            title = escape(str(step.get("title") or step.get("id") or ""))
            if step.get("ok"):
                lines.append(f"  {mark} {title}")
            else:
                lines.append(f"  {mark} {title} [red]— {escape(str(step.get('error') or ''))}[/red]")
        if ok:
            if rec.get("relogin"):
                lines.append("\n[yellow]Cierra sesión y vuelve a entrar para aplicar los cambios de grupos.[/yellow]")
            if rec.get("reboot"):
                lines.append("\n[yellow]Reinicia el sistema para terminar.[/yellow]")
        log_file = rec.get("log_file")
        if log_file:
            lines.append(f"\n[dim]Log completo: {escape(str(log_file))}[/dim]")
        return "\n".join(lines)

    def compose(self) -> ComposeResult:
        with Vertical(id="result-dialog"):
            yield Static("[bold]Resultado[/bold]", id="result-title")
            with VerticalScroll(id="result-scroll"):
                yield Static(self._markup(), id="result-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cerrar (Enter)", id="close", variant="primary")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_close)

    def _focus_close(self) -> None:
        try:
            self.query_one("#close", Button).focus()
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class MessageScreen(ModalScreen[None]):
    """Mensaje informativo o de error con un solo botón."""

    BINDINGS = [
        Binding("escape", "close", "Cerrar", show=False),
        Binding("q", "close", "Cerrar", show=False),
        Binding("enter", "close", "Cerrar", show=False),
    ]

    def __init__(self, title: str, message: str):
        super().__init__()
        self._title = title
        self._message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="message-dialog"):
            yield Static(f"[bold]{escape(self._title)}[/bold]", id="message-title")
            with VerticalScroll(id="message-scroll"):
                yield Static(escape(self._message), id="message-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cerrar (Enter)", id="close", variant="primary")

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_close)

    def _focus_close(self) -> None:
        try:
            self.query_one("#close", Button).focus()
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)
