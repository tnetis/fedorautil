import contextlib
import io
import json
import sys
import unittest
from unittest import mock

from fedorautil import cli
from fedorautil.core.errors import PlanError
from fedorautil.core.runner import JobRunner
from tests.fakes import FakeContext, make_distro
from tests.support import RunnerFixture


class CliTestBase(RunnerFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.runner = self.make_runner(privilege="pkexec")

    def run_cli(self, argv, *, runner=None, euid=1000, stdin_text=""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("fedorautil.cli.JobRunner", lambda *a, **kw: (runner or self.runner)), \
             mock.patch("fedorautil.cli.os.geteuid", return_value=euid), \
             mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()


class BasicCliTests(CliTestBase):
    def test_no_args_without_tty_is_usage_error(self):
        rc, out, err = self.run_cli([])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("terminal interactiva", err)

    def test_refuses_running_as_root_for_actions(self):
        rc, out, err = self.run_cli(["install", "firefox", "--dry-run"], euid=0)
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("usuario normal", err)
        rc2, _, _ = self.run_cli(["list", "apps"], euid=0)
        self.assertEqual(rc2, 0, "los listados de solo lectura no necesitan negarse")

    def test_list_apps_and_json(self):
        rc, out, err = self.run_cli(["list", "apps"])
        self.assertEqual(rc, 0)
        self.assertIn("firefox", out)
        self.assertIn("46 aplicaciones", out)
        rc, out, _ = self.run_cli(["list", "apps", "--json"])
        data = json.loads(out)
        self.assertEqual(len(data), len(self.catalog.apps))
        self.assertIn("org.mozilla.firefox", {a["package"] for a in data})

    def test_list_tweaks_features_presets(self):
        rc, out, _ = self.run_cli(["list", "tweaks"])
        self.assertEqual(rc, 0)
        self.assertIn("kde.baloo", out)
        self.assertNotIn("feature.flathub", out)
        rc, out, _ = self.run_cli(["list", "features"])
        self.assertIn("feature.flathub", out)
        self.assertNotIn("kde.baloo", out)
        rc, out, _ = self.run_cli(["list", "presets"])
        self.assertIn("Recomendado", out)
        rc, out, _ = self.run_cli(["list", "presets", "--json"])
        self.assertEqual({p["id"] for p in json.loads(out)}, {"recomendado", "minimal", "gaming", "desarrollo"})

    def test_search(self):
        rc, out, _ = self.run_cli(["search", "torrent"])
        self.assertEqual(rc, 0)
        self.assertIn("qbittorrent", out)
        self.assertIn("transmission", out)
        rc, out, _ = self.run_cli(["search", "baloo", "--json"])
        data = json.loads(out)
        self.assertEqual([t["id"] for t in data["tweaks"]], ["kde.baloo"])
        rc, out, _ = self.run_cli(["search", "zzzz-no-existe"])
        self.assertIn("Sin resultados", out)

    def test_status_and_doctor(self):
        rc, out, _ = self.run_cli(["status"])
        self.assertEqual(rc, 0)
        self.assertIn("KDE Plasma", out)
        self.assertIn("sí", out)
        rc, out, _ = self.run_cli(["status", "--json"])
        self.assertTrue(json.loads(out)["supported"])
        rc, out, _ = self.run_cli(["doctor"])
        self.assertEqual(rc, 0)
        self.assertIn("Todo listo", out)
        rc, out, _ = self.run_cli(["doctor", "--json"])
        data = json.loads(out)
        self.assertTrue(data["supported"])
        self.assertTrue(all("ok" in c for c in data["checks"]))

    def test_doctor_unsupported_returns_4(self):
        distro = make_distro(supported=False, reason="Las ediciones atómicas no están soportadas.", is_atomic=True)
        runner = JobRunner(
            distro=distro, catalog=self.catalog, tweaks=self.tweaks, store=self.store, env={}, user="alice",
            privilege="pkexec", launcher=self.fake_launcher,
            probe_factory=lambda: FakeContext(distro, root=False, home=self.home),
        )
        rc, out, _ = self.run_cli(["doctor", "--json"], runner=runner)
        self.assertEqual(rc, cli.EXIT_UNSUPPORTED)
        self.assertFalse(json.loads(out)["supported"])
        rc, out, _ = self.run_cli(["status"], runner=runner)
        self.assertEqual(rc, cli.EXIT_UNSUPPORTED)
        self.assertIn("no", out.lower())


class ActionCliTests(CliTestBase):
    def test_install_dry_run_text_and_json(self):
        rc, out, err = self.run_cli(["install", "firefox", "--dry-run"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Instalar Firefox", out)
        self.assertIn("Instalar Flatpak y habilitar Flathub", out)
        self.assertIn("flatpak install -y --system --noninteractive flathub org.mozilla.firefox", out)
        self.assertIn("root", out)
        self.assertEqual(self.launches, [])
        rc, out, _ = self.run_cli(["install", "firefox", "--dry-run", "--json"])
        plan = json.loads(out)
        self.assertEqual([s["id"] for s in plan["steps"]], ["feature.flathub", "firefox"])
        self.assertTrue(plan["needs_root"])

    def test_install_dnf_confiable(self):
        rc, out, err = self.run_cli(["install", "firefox", "--source", "dnf", "--dry-run"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Instalar Firefox (DNF)", out)
        self.assertIn("dnf5 install -y firefox", out)
        self.assertNotIn("flatpak", out)
        rc, out, _ = self.run_cli(["install", "firefox", "--source", "dnf", "--dry-run", "--json"])
        plan = json.loads(out)
        self.assertEqual(plan["source"], "dnf")
        self.assertEqual(plan["steps"][0]["op"], "app.install.dnf")
        rc, _, err = self.run_cli(["install", "discord", "--source", "dnf", "--dry-run"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("DNF confiable", err)

    def test_install_without_yes_in_non_interactive_fails(self):
        rc, out, err = self.run_cli(["install", "firefox"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("--yes", err)
        self.assertEqual(self.launches, [])

    def test_install_yes_executes_and_prints_summary(self):
        rc, out, err = self.run_cli(["install", "firefox", "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertIn("→ Instalar Flatpak y habilitar Flathub", out)
        self.assertIn("✓ listo", out)
        self.assertIn("completado", out)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.launches[0]["frontend"], "cli")
        self.assertTrue(self.launches[0]["interactive"])
        self.assertEqual(self.store.history()[0]["status"], "ok")

    def test_install_json_output_is_pure_json(self):
        rc, out, err = self.run_cli(["install", "firefox", "--yes", "--json"])
        self.assertEqual(rc, 0, err)
        record = json.loads(out)
        self.assertEqual(record["status"], "ok")
        self.assertNotIn("fake tweak", out)
        self.assertEqual([s["id"] for s in record["steps"]], ["feature.flathub", "firefox"])

    def test_unsupported_action_returns_4(self):
        distro = make_distro(supported=False, reason="Las ediciones atómicas no están soportadas.")
        runner = JobRunner(
            distro=distro, catalog=self.catalog, tweaks=self.tweaks, store=self.store, env={}, user="alice",
            privilege="pkexec", launcher=self.fake_launcher,
            probe_factory=lambda: FakeContext(distro, root=False, home=self.home),
        )
        rc, out, err = self.run_cli(["install", "firefox", "--yes"], runner=runner)
        self.assertEqual(rc, cli.EXIT_UNSUPPORTED)
        self.assertIn("no están soportadas", err)
        self.assertEqual(self.launches, [])

    def test_plan_errors_return_2(self):
        rc, out, err = self.run_cli(["apply", "xfce.dark-theme", "--yes"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("Xfce", err)
        rc, out, err = self.run_cli(["revert", "feature.codecs", "--yes"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("no se puede revertir", err)
        rc, out, err = self.run_cli(["install", "no-existe", "--yes"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertEqual(self.launches, [])

    def test_failed_step_returns_1(self):
        self.fail_on = "firefox"
        rc, out, err = self.run_cli(["install", "firefox", "--yes"])
        self.assertEqual(rc, cli.EXIT_FAIL)
        self.assertIn("sin red", err)
        self.assertEqual(self.store.history()[0]["status"], "failed")

    def test_auth_cancelled_returns_3(self):
        self.launch_override = (126, "pkexec", [])
        rc, out, err = self.run_cli(["install", "firefox", "--yes"])
        self.assertEqual(rc, cli.EXIT_AUTH)
        self.assertIn("fallido", err.lower())
        self.assertEqual(self.store.history()[0]["error_kind"], "auth")

    def test_auth_cancelled_json(self):
        self.launch_override = (126, "pkexec", [])
        rc, out, err = self.run_cli(["install", "firefox", "--yes", "--json"])
        self.assertEqual(rc, cli.EXIT_AUTH)
        record = json.loads(out)
        self.assertEqual(record["error_kind"], "auth")
        self.assertIn("pkexec", record["error"])

    def test_noop_plan(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.mozilla.firefox": "flathub"},
        )
        self.runner = self.make_runner(probe=probe, privilege="pkexec")
        rc, out, _ = self.run_cli(["install", "firefox", "--yes"])
        self.assertEqual(rc, 0)
        self.assertIn("Nada que hacer", out)
        self.assertEqual(self.launches, [])
        rc, out, _ = self.run_cli(["install", "firefox", "--yes", "--json"])
        data = json.loads(out)
        self.assertEqual(data["status"], "noop")
        self.assertEqual(self.launches, [])

    def test_apply_tweak_user_and_dry_run(self):
        rc, out, _ = self.run_cli(["apply", "dnf.parallel", "journald.limit", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Descargas paralelas en DNF", out)
        self.assertIn("Limitar el tamaño del diario", out)

    def test_update_and_cleanup_dry_run(self):
        rc, out, _ = self.run_cli(["update", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Paquetes del sistema (DNF)", out)
        self.assertIn("omitido", out)  # Flatpak no está instalado en el probe
        rc, out, _ = self.run_cli(["cleanup", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Limpieza del sistema", out)
        self.assertIn("caché", out)

    def test_cleanup_executes(self):
        rc, out, _ = self.run_cli(["cleanup", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "maintenance.cleanup", "id": "cleanup"}])

    def test_presets_list_show_and_apply(self):
        rc, out, _ = self.run_cli(["preset", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("Recomendado", out)
        rc, out, _ = self.run_cli(["preset", "show", "gaming"])
        self.assertEqual(rc, 0)
        # Gaming solo aplica tweaks: no instala apps ni features.
        self.assertIn("Apps:     —", out)
        self.assertIn("Features: —", out)
        self.assertIn("kde.kwin-effects", out)
        self.assertIn("xfce.compositing", out)
        self.assertNotIn("Steam", out)
        rc, out, _ = self.run_cli(["preset", "apply", "gaming", "--dry-run", "--json"])
        plan = json.loads(out)
        self.assertEqual(
            [s["id"] for s in plan["steps"]],
            ["systemd.wait-online", "journald.limit", "kde.baloo", "kde.kwin-effects", "kde.splash"],
        )
        self.assertTrue(all(s["op"] == "tweak.apply" for s in plan["steps"]))
        rc, _, err = self.run_cli(["preset", "show", "no-existe"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        rc, out, _ = self.run_cli(["preset", "apply", "minimal", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Aplicar preset", out)
        rc, _, err = self.run_cli(["preset", "apply"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("Uso", err)

    def test_web_and_history_reject_invalid_arguments(self):
        rc, _, err = self.run_cli(["web", "--port=-1"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("puerto", err.lower())
        rc, _, err = self.run_cli(["web", "--port=70000"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        rc, _, err = self.run_cli(["history", "--limit=-1"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("--limit", err)

    def test_history_and_undo(self):
        rc, out, _ = self.run_cli(["history"])
        self.assertEqual(rc, 0)
        self.assertIn("No hay trabajos", out)
        rc, out, err = self.run_cli(["undo", "--yes"])
        self.assertEqual(rc, cli.EXIT_USAGE)
        self.assertIn("nada que deshacer", err.lower())

        self.run_cli(["cleanup", "--yes"])
        rc, out, _ = self.run_cli(["history"])
        self.assertIn("maintenance.cleanup", out)
        rc, out, _ = self.run_cli(["history", "--json"])
        self.assertEqual(len(json.loads(out)), 1)

    def test_undo_applies_reverse_steps(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",))
        self.runner = self.make_runner(probe=probe, privilege="pkexec")
        self.store.append_record({
            "job_id": "job1", "ts": "2026-01-01T00:00:00+00:00", "action": "apply", "ids": ["feature.flathub"],
            "status": "ok", "error": None, "error_kind": None,
            "steps": [{"op": "tweak.apply", "id": "feature.flathub", "ok": True}],
            "user": "alice", "frontend": "cli", "relogin": False, "reboot": False,
        })
        rc, out, err = self.run_cli(["undo", "--yes"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "tweak.revert", "id": "feature.flathub"}])
        self.assertIn("job1", out)


if __name__ == "__main__":
    unittest.main()
