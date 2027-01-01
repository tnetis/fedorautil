import asyncio
import functools
import inspect
import unittest
from contextlib import asynccontextmanager

from fedorautil.core.models import OP_CLEANUP, OP_TWEAK_APPLY, OP_TWEAK_REVERT
from fedorautil.core.runner import JobRunner
from tests.fakes import FakeContext, make_distro
from tests.support import RunnerFixture

try:  # Textual es opcional fuera del RPM (python3-textual en Fedora)
    import textual  # noqa: F401

    HAS_TEXTUAL = True
except Exception:  # pragma: no cover
    HAS_TEXTUAL = False

if HAS_TEXTUAL:
    from textual.screen import ModalScreen
    from textual.widgets import Input, OptionList, SelectionList, Static, TabbedContent

    from fedorautil.tui.app import FedorautilApp, SettingsPane
    from fedorautil.tui.screens import ConfirmScreen, MessageScreen, ResultScreen


def _async_to_sync(fn):
    @functools.wraps(fn)
    def wrapper(self):
        return asyncio.run(fn(self))

    return wrapper


@unittest.skipUnless(HAS_TEXTUAL, "Textual no está instalado (python3-textual)")
class TuiTests(RunnerFixture, unittest.TestCase):
    # Cada test async corre en su propio asyncio.run(): con IsolatedAsyncioTestCase
    # (modo debug) la TUI tarda ~10x más en asentar cada paso. El envolvimiento
    # se aplica después de definir la clase (ver más abajo): __init_subclass__
    # solo se ejecuta en subclases, no en la propia clase.
    def test_no_quedan_tests_async_sin_envolver(self):
        pendientes = [
            name
            for name, value in TuiTests.__dict__.items()
            if name.startswith("test") and inspect.iscoroutinefunction(value)
        ]
        self.assertEqual(pendientes, [], "hay tests async sin _async_to_sync")

    async def wait_until(self, pilot, cond, *, tries: int = 120, delay: float = 0.05) -> bool:
        for _ in range(tries):
            if cond():
                return True
            await pilot.pause(delay)
        return cond()

    @asynccontextmanager
    async def open_app(self, runner):
        app = FedorautilApp(runner)
        async with app.run_test(size=(110, 34)) as pilot:
            loaded = await self.wait_until(pilot, lambda: app.state is not None)
            self.assertTrue(loaded, "el estado inicial no se cargó en la TUI")
            # Esperar a que terminen de repoblarse las listas y se asiente el foco.
            settled = await self.wait_until(
                pilot, lambda: app.focused is not None and str(getattr(app.focused, "id", "")).startswith(("list-", "preset-"))
            )
            self.assertTrue(settled, "la TUI no asentó el foco en la lista inicial")
            yield app, pilot

    async def mark(self, app, pilot, kind: str, query: str):
        """Filtra el panel `kind` y marca el primer resultado con Espacio."""
        search = app.query_one(f"#search-{kind}", Input)
        search.focus()
        search.value = query
        await pilot.pause(0.15)
        sl = app.query_one(f"#list-{kind}", SelectionList)
        self.assertEqual(sl.option_count, 1, f"«{query}» debería dejar un solo resultado en {kind}")
        sl.focus()
        await pilot.press("space")
        await pilot.pause(0.05)
        return sl

    async def press_until(self, pilot, key: str, cond, *, tries: int = 120) -> bool:
        await pilot.press(key)
        return await self.wait_until(pilot, cond, tries=tries)

    def screen_ready(self, app, cls, selector: str) -> bool:
        return isinstance(app.screen, cls) and len(app.screen.query(selector)) > 0

    # ------------------------------------------------------------------ tests
    async def test_browse_filter_details_selection_and_escape(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            sl = app.query_one("#list-apps", SelectionList)
            self.assertEqual(sl.option_count, len(self.catalog.apps))
            self.assertIn("Chromium", str(app.query_one("#details-apps", Static).render()))

            search = app.query_one("#search-apps", Input)
            search.focus()
            search.value = "firefox"
            await pilot.pause(0.15)
            self.assertEqual(sl.option_count, 1)
            self.assertIn("Navegador web de Mozilla", str(app.query_one("#details-apps", Static).render()))

            sl.focus()
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertEqual(list(sl.selected), ["firefox"])
            self.assertIn("1 marcado(s)", str(app.query_one("#status-bar", Static).render()))

            # Escape limpia la búsqueda sin cambiar de pestaña
            await pilot.press("escape")
            await pilot.pause(0.15)
            self.assertEqual(search.value, "")
            self.assertEqual(sl.option_count, len(self.catalog.apps))
            self.assertEqual(list(sl.selected), ["firefox"])

    async def test_tabs_by_number_and_desktop_filtering(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            tabs = app.query_one("#main-tabs", TabbedContent)
            await pilot.press("2")
            await pilot.pause(0.25)
            self.assertEqual(tabs.active, "tab-features")
            self.assertEqual(
                app.query_one("#list-features", SelectionList).option_count,
                sum(1 for t in self.tweaks.values() if t.meta.section == "features"),
            )

            await pilot.press("3")
            await pilot.pause(0.25)
            self.assertEqual(tabs.active, "tab-tweaks")

            # En KDE, un tweak exclusivo de Xfce aparece deshabilitado y no se puede marcar.
            search = app.query_one("#search-tweaks", Input)
            search.value = "Tema oscuro"
            await pilot.pause(0.15)
            tl = app.query_one("#list-tweaks", SelectionList)
            self.assertEqual(tl.option_count, 1)
            tl.focus()
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertEqual(list(tl.selected), [])
            details = str(app.query_one("#details-tweaks", Static).render())
            self.assertIn("Escritorio: Xfce", details)

            await pilot.press("4")
            await pilot.pause(0.25)
            self.assertEqual(tabs.active, "tab-settings")
            settings_text = str(app.query_one("#settings-info", Static).render())
            self.assertIn("KDE Plasma", settings_text)
            self.assertIn("Soporte", settings_text)

    async def test_install_flow_confirm_and_result(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            await self.mark(app, pilot, "apps", "firefox")
            self.assertTrue(await self.press_until(pilot, "a", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("Instalar Firefox", body)
            self.assertIn("Instalar Flatpak y habilitar Flathub", body)
            self.assertIn("una sola vez", body)

            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            record = app.screen.record
            self.assertEqual(record["status"], "ok", record.get("error"))
            self.assertEqual([(s["id"], s["ok"]) for s in record["steps"]],
                             [("feature.flathub", True), ("firefox", True)])
            self.assertEqual(len(self.launches), 1)
            self.assertEqual(
                self.launches[0]["payload"]["steps"],
                [{"op": OP_TWEAK_APPLY, "id": "feature.flathub"}, {"op": "app.install", "id": "firefox"}],
            )
            result_text = str(app.screen.query_one("#result-body", Static).render())
            self.assertIn("Completado con éxito", result_text)
            self.assertIn("Instalar Firefox", result_text)

            # Cerrar el resultado vuelve a la pantalla principal y recarga el estado
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: len(app.screen_stack) == 1))
            self.assertFalse(app._busy)
            self.assertTrue(await self.wait_until(pilot, lambda: app.state is not None and not app._busy))

    async def test_cancel_confirm_does_nothing(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            await self.mark(app, pilot, "apps", "firefox")
            self.assertTrue(await self.press_until(pilot, "a", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            await pilot.press("n")
            self.assertTrue(await self.wait_until(pilot, lambda: len(app.screen_stack) == 1))
            self.assertFalse(app._busy)
            self.assertEqual(self.launches, [])
            self.assertTrue(app.state["distro"]["supported"])

    async def test_plan_error_shows_message(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            app.request_plan("apply", ["xfce.dark-theme"])
            self.assertTrue(await self.wait_until(pilot, lambda: self.screen_ready(app, MessageScreen, "#message-body")))
            message = str(app.screen.query_one("#message-body", Static).render())
            self.assertIn("solo está disponible en Xfce", message)
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: len(app.screen_stack) == 1))
            self.assertFalse(app._busy)

    async def test_empty_plan_shows_nothing_to_do(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.mozilla.firefox": "flathub"},
        )
        runner = self.make_runner(probe=probe, privilege="pkexec")
        async with self.open_app(runner) as (app, pilot):
            app.request_plan("install", ["firefox"])
            self.assertTrue(await self.wait_until(pilot, lambda: self.screen_ready(app, MessageScreen, "#message-body")))
            title = str(app.screen.query_one("#message-title", Static).render())
            message = str(app.screen.query_one("#message-body", Static).render())
            self.assertIn("Nada que hacer", title)
            self.assertIn("Ya está instalado", message)
            self.assertEqual(self.launches, [])
            await pilot.press("escape")
            self.assertTrue(await self.wait_until(pilot, lambda: len(app.screen_stack) == 1))

    async def test_preset_with_user_and_root_steps(self):
        # El preset gaming ya no instala apps: solo tweaks (root + usuario).
        runner = self.make_runner(privilege="pkexec")
        runner._run_user_step = lambda step, ctx: self.user_step_calls.append(step.id)
        async with self.open_app(runner) as (app, pilot):
            app.on_settings_selected("preset:gaming")
            self.assertTrue(await self.wait_until(pilot, lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("Preset «Gaming»", body)
            self.assertIn("Desactivar el indexador Baloo", body)
            self.assertIn("Desactivar desenfoque y transparencia (KWin)", body)
            self.assertIn("Quitar la pantalla de bienvenida de Plasma", body)
            self.assertNotIn("Steam", body)
            self.assertNotIn("Instalar Firefox", body)
            self.assertIn("5 paso(s) a ejecutar", body)

            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            record = app.screen.record
            self.assertEqual(record["status"], "ok", record.get("error"))
            self.assertEqual(record["ids"], ["gaming"])
            # Los pasos root van en un solo lote; los tweaks de KDE son de usuario.
            self.assertEqual(len(self.launches), 1)
            self.assertEqual(
                self.launches[0]["payload"]["steps"],
                [
                    {"op": "tweak.apply", "id": "systemd.wait-online"},
                    {"op": "tweak.apply", "id": "journald.limit"},
                ],
            )
            self.assertEqual(
                self.user_step_calls, ["kde.baloo", "kde.kwin-effects", "kde.splash"]
            )
            self.assertEqual(
                [s["id"] for s in record["steps"]],
                ["systemd.wait-online", "journald.limit", "kde.baloo", "kde.kwin-effects", "kde.splash"],
            )
            self.assertTrue(all(s["op"] == "tweak.apply" for s in record["steps"]))
            self.assertEqual(self.launches[0]["payload"]["steps"][0]["op"], "tweak.apply")

    async def test_install_method_dnf_toggle(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            self.assertEqual(app.install_source, "auto")
            await pilot.press("m")
            await pilot.pause(0.15)
            self.assertEqual(app.install_source, "dnf")
            search = app.query_one("#search-apps", Input)
            search.focus()
            search.value = "Firefox"
            await pilot.pause(0.15)
            sl = app.query_one("#list-apps", SelectionList)
            self.assertEqual(sl.option_count, 1)
            sl.focus()
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertEqual(list(sl.selected), ["firefox"])
            self.assertTrue(await self.press_until(pilot, "a", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("Instalar Firefox (DNF)", body)
            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            self.assertEqual(app.screen.record["status"], "ok")
            self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "app.install.dnf", "id": "firefox"}])
            self.assertEqual([s["id"] for s in app.screen.record["steps"]], ["firefox"])

    async def test_xfce_user_tweak_runs_without_root(self):
        runner = self.make_runner(desktop="xfce", privilege="pkexec")
        runner._run_user_step = lambda step, ctx: self.user_step_calls.append(step.id)
        async with self.open_app(runner) as (app, pilot):
            await self.mark(app, pilot, "tweaks", "Tema oscuro")
            self.assertTrue(await self.press_until(pilot, "a", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("no hace falta contraseña", body)
            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            self.assertEqual(app.screen.record["status"], "ok")
            self.assertEqual(self.user_step_calls, ["xfce.dark-theme"])
            self.assertEqual(self.launches, [])
            self.assertEqual(
                [s["id"] for s in app.screen.record["steps"]], ["xfce.dark-theme"]
            )

    async def test_settings_maintenance_cleanup(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            await pilot.press("4")
            await pilot.pause(0.25)
            self.assertEqual(app.query_one("#main-tabs", TabbedContent).active, "tab-settings")
            self.assertEqual(app.query_one("#preset-list", OptionList).option_count, 4)
            maint = app.query_one("#maint-list", OptionList)
            idx = next(
                i for i in range(maint.option_count) if maint.get_option_at_index(i).id == "maint:cleanup"
            )
            maint.highlighted = idx
            maint.focus()
            await pilot.pause(0.05)
            self.assertTrue(await self.press_until(pilot, "enter", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("Limpieza del sistema", body)
            self.assertIn("caché", body)
            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            self.assertEqual(app.screen.record["status"], "ok")
            self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": OP_CLEANUP, "id": "cleanup"}])
            self.assertFalse(app.screen.record["steps"][0]["ok"] is False)

    async def test_undo_last_job(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
        )
        self.store.append_record({
            "job_id": "job1", "ts": "2026-01-01T00:00:00+00:00", "action": "apply", "ids": ["feature.flathub"],
            "status": "ok", "error": None, "error_kind": None,
            "steps": [{"op": OP_TWEAK_APPLY, "id": "feature.flathub", "ok": True}],
            "user": "alice", "frontend": "test", "relogin": False, "reboot": False,
        })
        async with self.open_app(self.make_runner(probe=probe, privilege="pkexec")) as (app, pilot):
            self.assertTrue(app.state["can_undo"])
            self.assertTrue(await self.press_until(pilot, "u", lambda: self.screen_ready(app, ConfirmScreen, "#confirm-body")))
            body = str(app.screen.query_one("#confirm-body", Static).render())
            self.assertIn("Revertir: Instalar Flatpak y habilitar Flathub", body)
            self.assertIn("job1", body)
            self.assertTrue(await self.press_until(pilot, "y", lambda: self.screen_ready(app, ResultScreen, "#result-body")))
            record = app.screen.record
            self.assertEqual(record["status"], "ok", record.get("error"))
            self.assertEqual(record["action"], "undo")
            self.assertEqual(record["ids"], ["job1"])
            self.assertEqual(
                self.launches[-1]["payload"]["steps"], [{"op": OP_TWEAK_REVERT, "id": "feature.flathub"}]
            )

    async def test_no_undo_available_shows_notification(self):
        async with self.open_app(self.make_runner(privilege="pkexec")) as (app, pilot):
            await pilot.press("u")
            await pilot.pause(0.1)
            self.assertEqual(len(app.screen_stack), 1)
            self.assertEqual(self.launches, [])

    async def test_unsupported_system_shows_banner_and_blocks_actions(self):
        distro = make_distro(supported=False, reason="Las ediciones atómicas no están soportadas.")
        runner = JobRunner(
            distro=distro, catalog=self.catalog, tweaks=self.tweaks, store=self.store, env={}, user="alice",
            privilege="pkexec", launcher=self.fake_launcher,
            probe_factory=lambda: FakeContext(distro, root=False, home=self.home),
        )
        async with self.open_app(runner) as (app, pilot):
            banner = app.query_one("#banner", Static)
            self.assertIn("visible", banner.classes)
            self.assertIn("no soportado", str(banner.render()).lower())
            self.assertIn("no soportado", str(app.query_one("#status-bar", Static).render()).lower())
            app.request_plan("apply", ["dnf.parallel"])
            self.assertTrue(await self.wait_until(pilot, lambda: self.screen_ready(app, MessageScreen, "#message-body")))
            message = str(app.screen.query_one("#message-body", Static).render()).lower()
            self.assertIn("no están soportadas", message)
            self.assertEqual(self.launches, [])


if HAS_TEXTUAL:
    for _name, _value in list(TuiTests.__dict__.items()):
        if _name.startswith("test") and inspect.iscoroutinefunction(_value):
            setattr(TuiTests, _name, _async_to_sync(_value))


if __name__ == "__main__":
    unittest.main()
