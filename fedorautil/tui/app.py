"""Aplicación TUI de Fedorautil (Textual).

Sin argumentos, `fedorautil` abre esta TUI. Todo lo que hace la TUI pasa por el
mismo JobRunner que usan la CLI y la web: no hay lógica duplicada.
"""

from __future__ import annotations

from typing import Any

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widget import Widget
from textual.widgets import (
    Footer,
    Header,
    Input,
    OptionList,
    SelectionList,
    Static,
    TabbedContent,
    TabPane,
)
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from .. import __version__
from ..core.catalog import CATEGORY_LABELS
from ..core.errors import PrivilegeError
from ..core.models import (
    ACTION_APPLY,
    ACTION_CLEANUP,
    ACTION_INSTALL,
    ACTION_PRESET,
    ACTION_UNDO,
    ACTION_UPDATE,
    DESKTOP_LABELS,
    IMPACT_LABELS,
)
from ..core.privileges import helper_command, resolve_mode, sudo_preauth
from .screens import ConfirmScreen, JobScreen, MessageScreen, ResultScreen

RISK_LABELS = {"low": "bajo", "medium": "medio", "high": "alto"}

CSS = """
Screen {
    layout: vertical;
}
#banner {
    display: none;
    dock: top;
    height: auto;
    padding: 0 2;
    background: $warning;
    color: $text;
    text-style: bold;
}
#banner.visible {
    display: block;
}
#main-tabs {
    height: 1fr;
}
TabPane {
    padding: 0 1;
}
BrowserPane, SettingsPane {
    layout: vertical;
    height: 1fr;
}
.search {
    margin: 0 0 1 0;
}
.selection-list {
    height: 1fr;
    border: round $primary;
}
.details {
    height: auto;
    max-height: 9;
    border: round $secondary;
    padding: 0 1;
    margin-top: 1;
}
.section-title {
    text-style: bold;
    color: $accent;
    margin-top: 1;
}
#settings-info {
    height: auto;
    border: round $secondary;
    padding: 0 1;
    margin-bottom: 1;
}
.option-box {
    height: auto;
    max-height: 9;
    border: round $primary;
    margin-bottom: 1;
}
#history-info {
    height: auto;
    padding: 0 1;
    color: $text-muted;
}
#status-bar {
    height: 1;
    padding: 0 1;
    background: $panel;
    color: $text-muted;
}
ModalScreen {
    align: center middle;
}
#confirm-dialog, #job-dialog, #result-dialog, #message-dialog {
    background: $surface;
    border: round $primary;
    padding: 1 2;
}
#confirm-dialog {
    width: 85%;
    max-width: 120;
    height: auto;
    max-height: 35;
}
#confirm-scroll {
    height: auto;
    max-height: 24;
    margin: 1 0;
}
#job-dialog {
    width: 92%;
    max-width: 130;
    height: 90%;
}
#job-log {
    height: 1fr;
    border: round $secondary;
}
#result-dialog, #message-dialog {
    width: 80%;
    max-width: 110;
    height: auto;
    max-height: 28;
}
#result-scroll, #message-scroll {
    height: auto;
    max-height: 20;
    margin: 1 0;
}
.dialog-buttons {
    height: auto;
    align-horizontal: right;
}
.dialog-buttons Button {
    margin-left: 2;
}
"""


def _desktop_labels(desktops: Any) -> str:
    return " / ".join(DESKTOP_LABELS.get(d, str(d)) for d in desktops)


def _impact_text(impact: Any) -> str:
    return ", ".join(IMPACT_LABELS.get(i, str(i)).lower() for i in impact)


class BrowserPane(Widget):
    """Lista con búsqueda y panel de detalle para apps, features o tweaks."""

    def __init__(self, kind: str, **kwargs: Any):
        super().__init__(**kwargs)
        self.kind = kind
        self.install_source = "auto"
        self._items: list[dict[str, Any]] = []
        self._filtered: list[dict[str, Any]] = []
        self._query = ""

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Buscar… (pulsa / para enfocar, Esc para limpiar)", id=f"search-{self.kind}", classes="search")
        yield SelectionList(id=f"list-{self.kind}", classes="selection-list")
        yield Static("", id=f"details-{self.kind}", classes="details", markup=True)

    def on_mount(self) -> None:
        self._rebuild()

    # ------------------------------------------------------------------ datos
    def _list(self) -> SelectionList:
        return self.query_one(f"#list-{self.kind}", SelectionList)

    def _details(self) -> Static:
        return self.query_one(f"#details-{self.kind}", Static)

    def set_items(self, items: list[dict[str, Any]], *, clear_selection: bool = False) -> None:
        self._items = list(items)
        self._rebuild(clear_selection=clear_selection)

    def selected_values(self) -> list[str]:
        return list(self._list().selected)

    def clear_selection(self) -> None:
        self._list().deselect_all()

    def focus_list(self) -> None:
        self._list().focus()

    def focus_search(self) -> None:
        self.query_one(f"#search-{self.kind}", Input).focus()

    def clear_search(self) -> bool:
        search = self.query_one(f"#search-{self.kind}", Input)
        if search.value:
            search.value = ""
            self._query = ""
            self._rebuild()
            return True
        return False

    # ---------------------------------------------------------------- filtrado
    def _haystack(self, item: dict[str, Any]) -> str:
        parts = [
            str(item.get("id", "")),
            str(item.get("name", "")),
            str(item.get("title", "")),
            str(item.get("summary", "")),
            str(item.get("category", "")),
            str(item.get("package", "")),
            str(item.get("source", "")),
            str(item.get("dnf_package", "")),
            " ".join(item.get("requires", []) or []),
            " ".join(item.get("dnf_requires", []) or []),
        ]
        return " ".join(parts).lower()

    def _app_available(self, item: dict[str, Any]) -> bool:
        if not item.get("desktop_ok", True):
            return False
        if self.install_source == "dnf" and not item.get("dnf_ok"):
            return False
        return True

    def _option_label(self, item: dict[str, Any]) -> tuple[str, bool]:
        if self.kind == "apps":
            category = CATEGORY_LABELS.get(item["category"], item["category"])
            parts = [item["name"], category]
            available = self._app_available(item)
            installed = (
                item.get("installed_dnf")
                if self.install_source == "dnf"
                else item.get("installed")
            )
            if installed:
                parts.append("✓ instalado (DNF)" if self.install_source == "dnf" else "✓ instalado")
            if not available:
                if not item.get("desktop_ok", True):
                    parts.append("no disponible aquí")
                else:
                    parts.append("sin DNF confiable")
            return " · ".join(parts), available
        parts = [item["title"], item["category"]]
        if item.get("applied"):
            parts.append("✓ aplicado")
        if not item.get("available", True):
            parts.append("solo " + _desktop_labels(item.get("desktops", [])))
        return " · ".join(parts), bool(item.get("available", True))

    def _details_markup(self, item: dict[str, Any]) -> str:
        if self.kind == "apps":
            category = CATEGORY_LABELS.get(item["category"], item["category"])
            if not item.get("desktop_ok", True):
                status = "[red]no disponible en este escritorio[/red]"
            elif self.install_source == "dnf":
                if not item.get("dnf_ok"):
                    status = "[red]sin paquete DNF confiable[/red]"
                elif item.get("installed_dnf"):
                    status = "[green]instalado (DNF)[/green]"
                else:
                    status = "[yellow]no instalado (DNF)[/yellow]"
            elif item.get("installed"):
                status = "[green]instalado[/green]"
            else:
                status = "[yellow]no instalado[/yellow]"
            method = "DNF confiable" if self.install_source == "dnf" else "catálogo"
            source_label = "dnf" if self.install_source == "dnf" else item["source"]
            lines = [
                f"[bold]{escape(item['name'])}[/bold]  [dim]· {escape(category)} · {escape(source_label)} · {escape(item['id'])}[/dim]",
                escape(item["summary"]),
                f"Estado: {status}  ·  Método: {escape(method)}  ·  Riesgo: {RISK_LABELS.get(item.get('risk', 'low'), 'bajo')}"
                f"  ·  Toca: {escape(_impact_text(item.get('impact', ['packages'])))}",
            ]
            if item.get("dnf_package"):
                lines.append(f"[dim]DNF confiable: {escape(item['dnf_package'])}[/dim]")
            else:
                lines.append("[dim]Solo disponible en Flatpak[/dim]")
            reqs = item.get("dnf_requires", []) if self.install_source == "dnf" else item.get("requires", [])
            if reqs:
                lines.append(f"[dim]Requiere: {escape(', '.join(reqs))}[/dim]")
            if item.get("detect_error"):
                lines.append(f"[yellow]Aviso: {escape(item['detect_error'])}[/yellow]")
            return "\n".join(lines)

        applied = "[green]aplicado[/green]" if item.get("applied") else "[yellow]no aplicado[/yellow]"
        level = "root" if item.get("root") else "usuario"
        lines = [
            f"[bold]{escape(item['title'])}[/bold]  [dim]· {escape(item['category'])} · {escape(item['id'])}[/dim]",
            escape(item["summary"]),
            f"Estado: {applied}  ·  Nivel: {level}  ·  Riesgo: {RISK_LABELS.get(item.get('risk', 'low'), 'bajo')}"
            f"  ·  Toca: {escape(_impact_text(item.get('impact', [])))}",
        ]
        extra: list[str] = []
        if item.get("desktops"):
            extra.append(f"Escritorio: {_desktop_labels(item['desktops'])}")
        if item.get("requires"):
            extra.append(f"Requiere: {', '.join(item['requires'])}")
        if item.get("relogin"):
            extra.append("Cerrar sesión")
        if item.get("reboot"):
            extra.append("Reiniciar")
        if not item.get("revertible", True):
            extra.append("No reversible automáticamente")
        if extra:
            lines.append(f"[dim]{escape(' · '.join(extra))}[/dim]")
        if not item.get("revertible", True) and item.get("revert_hint"):
            lines.append(f"[dim]Para deshacer: {escape(item['revert_hint'])}[/dim]")
        if item.get("detect_error"):
            lines.append(f"[yellow]Aviso: {escape(item['detect_error'])}[/yellow]")
        return "\n".join(lines)

    def _rebuild(self, *, clear_selection: bool = False) -> None:
        sl = self._list()
        previous_selected = set() if clear_selection else set(sl.selected)
        old_index = sl.highlighted
        previous_highlight = (
            self._filtered[old_index]["id"] if old_index is not None and 0 <= old_index < len(self._filtered) else None
        )
        tokens = self._query.lower().split()
        if tokens:
            self._filtered = [item for item in self._items if all(tok in self._haystack(item) for tok in tokens)]
        else:
            self._filtered = list(self._items)

        options: list[Selection[str]] = []
        for item in self._filtered:
            label, available = self._option_label(item)
            options.append(
                Selection(label, item["id"], initial_state=item["id"] in previous_selected, disabled=not available)
            )
        sl.clear_options()
        if options:
            sl.add_options(options)
            new_index = 0
            if previous_highlight is not None:
                for i, item in enumerate(self._filtered):
                    if item["id"] == previous_highlight:
                        new_index = i
                        break
            try:
                sl.highlighted = new_index
            except Exception:
                pass
        self._update_details()

    def _update_details(self) -> None:
        sl = self._list()
        index = sl.highlighted
        if index is not None and 0 <= index < len(self._filtered):
            self._details().update(self._details_markup(self._filtered[index]))
        elif self._items and not self._filtered:
            self._details().update(f"[dim]Sin resultados para «{escape(self._query)}».[/dim]")
        elif not self._items:
            self._details().update("[dim]No hay elementos.[/dim]")
        else:
            self._details().update("")

    # ---------------------------------------------------------------- eventos
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == f"search-{self.kind}":
            self._query = event.value.strip()
            self._rebuild()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == f"search-{self.kind}":
            self._list().focus()

    def on_selection_list_selection_highlighted(self, event: SelectionList.SelectionHighlighted) -> None:
        value = event.selection.value
        for item in self._filtered:
            if item["id"] == value:
                self._details().update(self._details_markup(item))
                return

    def on_selection_list_selection_toggled(self, event: SelectionList.SelectionToggled) -> None:
        self.app.on_browser_selection_changed()


class SettingsPane(Widget):
    """Ajustes: presets, mantenimiento, historial y diagnóstico."""

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        yield Static("", id="settings-info", markup=True)
        yield Static("Presets", classes="section-title")
        yield OptionList(id="preset-list", classes="option-box")
        yield Static("Mantenimiento y actualizaciones", classes="section-title")
        yield OptionList(id="maint-list", classes="option-box")
        yield Static("", id="history-info", markup=True)

    def update_state(self, state: dict[str, Any], runner) -> None:
        distro = state["distro"]
        try:
            mode = resolve_mode("tui", env=runner.env, forced=runner.privilege)
        except PrivilegeError as exc:
            mode = f"no disponible ({exc})"
        helper = " ".join(helper_command(runner.env))
        supported = (
            "[green]sí[/green]" if distro["supported"] else f"[yellow]no — {escape(distro['reason'])}[/yellow]"
        )
        info = "\n".join(
            [
                f"[bold]Fedorautil {escape(state['version'])}[/bold]  [dim]· TUI[/dim]",
                f"Sistema: {escape(distro['os_name'])}  ·  Escritorio: {escape(distro['desktop_label'])}",
                f"DNF: {escape(distro['dnf'] or 'no encontrado')}  ·  Flatpak: {'sí' if distro['has_flatpak'] else 'no'}"
                f"  ·  Atómica: {'sí' if distro['is_atomic'] else 'no'}",
                f"Soporte: {supported}",
                f"[dim]Root vía: {escape(mode)}  ·  Helper: {escape(helper)}[/dim]",
            ]
        )
        self.query_one("#settings-info", Static).update(info)

        presets = self.query_one("#preset-list", OptionList)
        presets.clear_options()
        presets.add_options(
            [Option(f"{p['name']} — {p['summary']}", id=f"preset:{p['id']}") for p in state.get("presets", [])]
        )
        try:
            presets.highlighted = 0
        except Exception:
            pass

        maint = self.query_one("#maint-list", OptionList)
        maint.clear_options()
        maint.add_options(
            [
                Option("Actualizar paquetes del sistema (DNF)", id="maint:update:dnf"),
                Option("Actualizar aplicaciones Flatpak", id="maint:update:flatpak"),
                Option("Actualizar todo (DNF + Flatpak)", id="maint:update:all"),
                Option("Limpiar el sistema (caché, huérfanos, runtimes, diario)", id="maint:cleanup"),
                Option("Deshacer el último cambio", id="maint:undo"),
            ]
        )
        try:
            maint.highlighted = 0
        except Exception:
            pass

        history = state.get("history", [])
        if history:
            lines = ["[bold]Historial reciente[/bold]"]
            for rec in history[:4]:
                mark = "[green]✓[/green]" if rec.get("status") == "ok" else "[red]✗[/red]"
                ids = ", ".join(str(i) for i in rec.get("ids", [])) or "—"
                lines.append(f"  {mark} [dim]{escape(str(rec.get('ts', '')))}[/dim] {escape(str(rec.get('action', '')))} {escape(ids)}")
            if state.get("can_undo"):
                lines.append("[dim]Pulsa u o elige «Deshacer» para revertir el último trabajo.[/dim]")
        else:
            lines = ["[dim]Sin trabajos en el historial todavía.[/dim]"]
        self.query_one("#history-info", Static).update("\n".join(lines))

    def activate_highlighted(self) -> None:
        focused = self.app.focused
        target: OptionList | None = None
        if isinstance(focused, OptionList) and focused.id in ("preset-list", "maint-list"):
            target = focused
        else:
            target = self.query_one("#preset-list", OptionList)
        index = target.highlighted
        if index is None:
            return
        try:
            option = target.get_option_at_index(index)
        except Exception:
            return
        if option.id:
            self.app.on_settings_selected(option.id)  # type: ignore[attr-defined]

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id:
            self.app.on_settings_selected(event.option.id)  # type: ignore[attr-defined]

    def focus_default(self) -> None:
        self.query_one("#preset-list", OptionList).focus()


TAB_KINDS = {
    "tab-apps": "apps",
    "tab-features": "features",
    "tab-tweaks": "tweaks",
    "tab-settings": "settings",
}


class FedorautilApp(App):
    TITLE = "Fedorautil"
    SUB_TITLE = "Fedora · KDE Plasma / Xfce"
    CSS = CSS
    # El foco lo gestionamos nosotros (lista al cambiar de pestaña); si dejamos
    # el auto-foco de Textual, al activar una pestaña cae en el Input de búsqueda
    # y los atajos numéricos se escribirían dentro de él.
    AUTO_FOCUS = None
    BINDINGS = [
        Binding("a", "apply_selected", "Aplicar"),
        Binding("/", "focus_search", "Buscar"),
        Binding("u", "undo", "Deshacer"),
        Binding("m", "toggle_install_method", "Método DNF"),
        Binding("t", "cycle_theme", "Tema"),
        Binding("q", "quit", "Salir"),
        Binding("1", "show_tab('tab-apps')", "Instalar", show=False),
        Binding("2", "show_tab('tab-features')", "Features", show=False),
        Binding("3", "show_tab('tab-tweaks')", "Tweaks", show=False),
        Binding("4", "show_tab('tab-settings')", "Ajustes", show=False),
        Binding("escape", "escape_key", show=False),
    ]

    def __init__(self, runner, **kwargs: Any):
        super().__init__(**kwargs)
        self.runner = runner
        self.state: dict[str, Any] | None = None
        self._busy = False
        self._pending_plan = None
        self._pending_tab_focus: str | None = None
        self.install_source = "auto"

    # ------------------------------------------------------------- composición
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="banner", markup=True)
        with TabbedContent(id="main-tabs", initial="tab-apps"):
            with TabPane("Instalar", id="tab-apps"):
                yield BrowserPane("apps", id="pane-apps")
            with TabPane("Features", id="tab-features"):
                yield BrowserPane("features", id="pane-features")
            with TabPane("Tweaks", id="tab-tweaks"):
                yield BrowserPane("tweaks", id="pane-tweaks")
            with TabPane("Ajustes", id="tab-settings"):
                yield SettingsPane(id="pane-settings")
        yield Static("", id="status-bar", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        # El foco inicial lo pone on_tabbed_content_tab_activated al activarse
        # la primera pestaña (igual que al cambiar de pestaña).
        self._start_state_load()

    # ------------------------------------------------------------ carga estado
    def _start_state_load(self) -> None:
        self._set_status("Detectando estado del sistema…")
        runner = self.runner

        def work() -> None:
            try:
                state = runner.build_state()
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(self._state_failed, str(exc) or exc.__class__.__name__)
                return
            self.call_from_thread(self._state_loaded, state)

        self.run_worker(work, thread=True, group="state", exclusive=True)

    def _state_failed(self, message: str) -> None:
        self._busy = False
        self._set_status(f"Error al detectar el estado: {message}")
        self.notify(f"No se pudo detectar el estado: {message}", severity="error", timeout=8)

    def _state_loaded(self, state: dict[str, Any]) -> None:
        self.state = state
        distro = state["distro"]
        apps = state["apps"]
        features = [t for t in state["tweaks"] if t["section"] == "features"]
        tweaks = [t for t in state["tweaks"] if t["section"] == "tweaks"]
        apps_pane = self.query_one("#pane-apps", BrowserPane)
        apps_pane.install_source = self.install_source
        apps_pane.set_items(apps, clear_selection=True)
        self.query_one("#pane-features", BrowserPane).set_items(features, clear_selection=True)
        self.query_one("#pane-tweaks", BrowserPane).set_items(tweaks, clear_selection=True)
        self.query_one("#pane-settings", SettingsPane).update_state(state, self.runner)

        banner = self.query_one("#banner", Static)
        if distro["supported"]:
            banner.remove_class("visible")
            banner.update("")
            self.sub_title = f"{distro['os_name']} · {distro['desktop_label']}"
        else:
            banner.update(f"⚠ Sistema no soportado — {escape(distro['reason'])} Las acciones están deshabilitadas.")
            banner.add_class("visible")
            self.sub_title = "Sistema no soportado"
        self.update_status()
        # Repoblar las listas puede hacer que Textual mueva el foco; lo devolvemos
        # a la lista de la pestaña activa cuando el refresco termina.
        self.call_after_refresh(self._focus_active_tab)

    def _focus_active_tab(self) -> None:
        if self._busy or self._modal_open():
            return
        try:
            active = self.query_one("#main-tabs", TabbedContent).active
        except Exception:
            return
        self._focus_tab(active)

    # ------------------------------------------------------------------ estado
    def _set_status(self, text: str) -> None:
        try:
            self.query_one("#status-bar", Static).update(text)
        except Exception:
            pass

    def update_status(self) -> None:
        if self._busy:
            return
        state = self.state
        if state is None:
            self._set_status("Detectando estado del sistema…")
            return
        if not state["distro"]["supported"]:
            self._set_status(f"Sistema no soportado: {state['distro']['reason']}")
            return
        base = "Espacio: marcar · a: aplicar · /: buscar · u: deshacer · m: DNF · 1-4: pestañas · t: tema · q: salir"
        kind = self._active_kind()
        if kind in ("apps", "features", "tweaks"):
            count = len(self.query_one(f"#pane-{kind}", BrowserPane).selected_values())
            if kind == "apps":
                method = "DNF confiable" if self.install_source == "dnf" else "catálogo"
                self._set_status(f"Método: {method} · {count} marcado(s) · {base}")
            else:
                self._set_status(f"{count} marcado(s) · {base}")
        else:
            self._set_status(base)

    def on_browser_selection_changed(self) -> None:
        self.update_status()

    # ---------------------------------------------------------------- acciones
    def _modal_open(self) -> bool:
        return len(self.screen_stack) > 1

    def _active_kind(self) -> str:
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            active = tabs.active
        except Exception:
            return "apps"
        return TAB_KINDS.get(active, "apps")

    def action_escape_key(self) -> None:
        if self._modal_open():
            return
        kind = self._active_kind()
        if kind in ("apps", "features", "tweaks"):
            pane = self.query_one(f"#pane-{kind}", BrowserPane)
            if not pane.clear_search():
                pane.focus_list()

    def action_focus_search(self) -> None:
        if self._modal_open() or self._busy:
            return
        kind = self._active_kind()
        if kind in ("apps", "features", "tweaks"):
            self.query_one(f"#pane-{kind}", BrowserPane).focus_search()

    def _focus_tab(self, tab_id: str) -> None:
        try:
            if tab_id == "tab-settings":
                self.query_one("#pane-settings", SettingsPane).focus_default()
            else:
                kind = TAB_KINDS.get(tab_id, "apps")
                self.query_one(f"#pane-{kind}", BrowserPane).focus_list()
        except Exception:
            pass

    def action_show_tab(self, tab_id: str) -> None:
        if self._modal_open() or self._busy:
            return
        tabs = self.query_one("#main-tabs", TabbedContent)
        if tabs.active == tab_id:
            self._focus_tab(tab_id)
            return
        # Sin foco en la pestaña anterior: si el widget enfocado queda oculto,
        # Textual reenfoca el primer widget de la pestaña vieja y TabbedContent
        # revierte la pestaña activa (su _on_tab_pane_focused). Por eso soltamos
        # el foco antes de cambiar y lo ponemos en la pestaña nueva después.
        self._pending_tab_focus = tab_id
        self.set_focus(None)
        tabs.active = tab_id
        self.call_after_refresh(lambda: self._apply_tab_focus(tab_id))

    def _apply_tab_focus(self, tab_id: str) -> None:
        if self._modal_open() or self._busy:
            return
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            if tabs.active != tab_id:
                tabs.active = tab_id
            if self._pending_tab_focus == tab_id:
                self._pending_tab_focus = None
            self._focus_tab(tab_id)
            self.update_status()
        except Exception:
            pass

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Se dispara al activar pestañas (también con clic o flechas en las tabs).
        if self._busy or self._modal_open():
            return
        try:
            pane_id = event.pane.id if event.pane is not None else None
        except Exception:
            pane_id = None
        target = self._pending_tab_focus or pane_id
        if target:
            self.call_after_refresh(lambda: self._apply_tab_focus(target))

    def action_cycle_theme(self) -> None:
        if self._modal_open() or self._busy:
            return
        try:
            themes = list(self.available_themes)  # type: ignore[attr-defined]
            current = self.theme  # type: ignore[attr-defined]
            index = themes.index(current) if current in themes else -1
            self.theme = themes[(index + 1) % len(themes)]  # type: ignore[attr-defined]
            self.notify(f"Tema: {self.theme}")  # type: ignore[attr-defined]
        except Exception:
            self.notify("Esta versión de Textual no permite cambiar de tema.", severity="warning")

    def action_apply_selected(self) -> None:
        if self._modal_open() or self._busy:
            return
        kind = self._active_kind()
        if kind == "settings":
            self.query_one("#pane-settings", SettingsPane).activate_highlighted()
            return
        pane = self.query_one(f"#pane-{kind}", BrowserPane)
        values = pane.selected_values()
        if not values:
            self.notify("No has marcado nada. Usa Espacio para marcar elementos.", severity="warning")
            return
        action = ACTION_INSTALL if kind == "apps" else ACTION_APPLY
        self.request_plan(action, values, source=self.install_source if kind == "apps" else "auto")

    def action_toggle_install_method(self) -> None:
        if self._modal_open() or self._busy:
            return
        if self._active_kind() != "apps":
            return
        self.install_source = "dnf" if self.install_source == "auto" else "auto"
        pane = self.query_one("#pane-apps", BrowserPane)
        pane.clear_selection()
        pane.install_source = self.install_source
        pane._rebuild()
        self.update_status()
        label = "DNF confiable (Fedora/RPM Fusion)" if self.install_source == "dnf" else "catálogo (Flatpak/DNF)"
        self.notify(f"Método de instalación: {label}")

    def action_undo(self) -> None:
        if self._modal_open() or self._busy:
            return
        if not self.state or not self.state.get("can_undo"):
            self.notify("No hay nada que deshacer en el historial.", severity="warning")
            return
        self.request_plan(ACTION_UNDO, [])

    def on_settings_selected(self, option_id: str) -> None:
        if self._busy or self._modal_open():
            return
        if option_id.startswith("preset:"):
            self.request_plan(ACTION_PRESET, [option_id.split(":", 1)[1]])
        elif option_id == "maint:update:dnf":
            self.request_plan(ACTION_UPDATE, ["dnf"])
        elif option_id == "maint:update:flatpak":
            self.request_plan(ACTION_UPDATE, ["flatpak"])
        elif option_id == "maint:update:all":
            self.request_plan(ACTION_UPDATE, [])
        elif option_id == "maint:cleanup":
            self.request_plan(ACTION_CLEANUP, [])
        elif option_id == "maint:undo":
            self.action_undo()

    # ------------------------------------------------------------- planificación
    def request_plan(self, action: str, ids: list[str], *, source: str = "auto") -> None:
        if self._busy or self._modal_open():
            return
        if not self.runner.distro.supported:
            self.push_screen(MessageScreen("Sistema no soportado", self.runner.distro.reason or "Sistema no soportado."))
            return
        self._busy = True
        self._set_status("Calculando plan…")
        runner = self.runner

        def work() -> None:
            try:
                plan = runner.build_plan(action, ids, source=source)
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(self._plan_failed, str(exc) or exc.__class__.__name__)
                return
            self.call_from_thread(self._plan_ready, plan)

        self.run_worker(work, thread=True, group="plan", exclusive=True)

    def _plan_failed(self, message: str) -> None:
        self._busy = False
        self.update_status()
        self.push_screen(MessageScreen("No se puede continuar", message))

    def _plan_ready(self, plan) -> None:
        if plan.is_empty:
            self._busy = False
            self.update_status()
            if plan.steps:
                detail = "\n".join(f"· {s.title}: {s.skip_reason or 'omitido'}" for s in plan.steps)
            else:
                detail = "No hay nada que hacer."
            self.push_screen(MessageScreen("Nada que hacer", detail))
            return
        self._pending_plan = plan
        self.push_screen(ConfirmScreen(plan), self._on_confirm_result)

    def _on_confirm_result(self, confirmed: bool | None) -> None:
        plan = self._pending_plan
        self._pending_plan = None
        if not confirmed or plan is None:
            self._busy = False
            self.update_status()
            return
        self._start_job(plan)

    def _start_job(self, plan) -> None:
        interactive = True
        if plan.needs_root:
            try:
                mode = resolve_mode("tui", env=self.runner.env, forced=self.runner.privilege)
            except PrivilegeError as exc:
                self._busy = False
                self.update_status()
                self.push_screen(MessageScreen("No se puede obtener root", str(exc)))
                return
            if mode == "sudo":
                # Sin agente polkit (p. ej. por SSH): pedimos la contraseña en la
                # terminal suspendiendo la TUI y luego usamos `sudo -n` para el lote.
                with self.suspend():
                    rc = sudo_preauth(self.runner.env)
                if rc != 0:
                    self._busy = False
                    self.update_status()
                    self.push_screen(
                        MessageScreen(
                            "Autenticación cancelada",
                            "No se obtuvo la contraseña de sudo. No se ejecutó ningún cambio.",
                        )
                    )
                    return
                interactive = False
        self.push_screen(JobScreen(self.runner, plan, interactive=interactive), self._on_job_done)

    def _on_job_done(self, record: dict[str, Any] | None) -> None:
        self._busy = False
        if record is None:
            self.update_status()
            return
        for kind in ("apps", "features", "tweaks"):
            self.query_one(f"#pane-{kind}", BrowserPane).clear_selection()
        self._start_state_load()
        self.push_screen(ResultScreen(record))


def run_tui(runner=None, *, privilege: str | None = None) -> int:
    """Punto de entrada de la TUI. Devuelve el código de salida del proceso."""
    if runner is None:
        from ..core.runner import JobRunner

        runner = JobRunner(privilege=privilege)
    app = FedorautilApp(runner)
    result = app.run()
    return 0 if result is None else int(result)


__all__ = ["FedorautilApp", "BrowserPane", "SettingsPane", "run_tui"]
