import json
import shutil
import tempfile
import unittest
from pathlib import Path

from fedorautil.core.catalog import load_catalog
from fedorautil.core.errors import PlanError, UnsupportedSystem
from fedorautil.core.models import (
    ACTION_APPLY,
    ACTION_CLEANUP,
    ACTION_PRESET,
    ACTION_REVERT,
    ACTION_UNDO,
    ACTION_UPDATE,
    OP_APP_INSTALL,
    OP_APP_INSTALL_DNF,
    OP_APP_REMOVE,
    OP_APP_REMOVE_DNF,
    OP_CLEANUP,
    OP_TWEAK_APPLY,
    OP_TWEAK_REVERT,
    OP_UPDATE_DNF,
    Plan,
)
from fedorautil.core.runner import JobRunner, can_undo
from fedorautil.core.state import StateStore
from fedorautil.core.tweak import TWEAK_REGISTRY, Tweak, TweakMeta, get_tweaks
from tests.fakes import FakeContext, make_distro
from tests.support import RunnerFixture


class _FlagTweak(Tweak):
    flag = ""

    def _path(self, ctx):
        return Path(ctx.home) / self.flag

    def detect(self, ctx):
        return self._path(ctx).exists()

    def apply(self, ctx):
        ctx.write_text(self._path(ctx), "on")

    def revert(self, ctx):
        ctx.remove_file(self._path(ctx))


def _flag_tweak(tid: str, requires=()):
    return type(
        "Flag_" + tid.replace(".", "_"),
        (_FlagTweak,),
        {
            "meta": TweakMeta(id=tid, title="Flag " + tid, summary="tweak de prueba", root=True, requires=requires),
            "flag": tid,
        },
    )


class RunnerTestBase(RunnerFixture, unittest.TestCase):
    pass


class PlanningTests(RunnerTestBase):
    def test_install_firefox_pulls_flathub_first(self):
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"])
        self.assertEqual(self.ids(plan), ["feature.flathub", "firefox"])
        self.assertEqual([s.op for s in plan.steps], [OP_TWEAK_APPLY, OP_APP_INSTALL])
        self.assertTrue(all(s.root for s in plan.steps))
        self.assertTrue(plan.needs_root)
        self.assertIn("flatpak", plan.steps[1].detail)
        self.assertEqual(plan.steps[0].impact, ("packages", "repos"))

    def test_install_dnf_usa_paquete_confiable(self):
        plan = self.make_runner().build_plan("install", ["firefox"], source="dnf")
        self.assertEqual(plan.source, "dnf")
        self.assertEqual(self.ids(plan), ["firefox"])
        self.assertEqual(plan.steps[0].op, OP_APP_INSTALL_DNF)
        self.assertEqual(plan.steps[0].title, "Instalar Firefox (DNF)")
        self.assertIn("dnf5 install -y firefox", plan.steps[0].detail)
        self.assertNotIn("flatpak", plan.steps[0].detail)

    def test_install_dnf_vlc_pide_rpmfusion_free(self):
        plan = self.make_runner().build_plan("install", ["vlc"], source="dnf")
        self.assertEqual(self.ids(plan), ["feature.rpmfusion-free", "vlc"])
        self.assertEqual([s.op for s in plan.steps], [OP_TWEAK_APPLY, OP_APP_INSTALL_DNF])
        self.assertEqual(plan.steps[1].requires, ("feature.rpmfusion-free",))
        self.assertIn("dnf5 install -y vlc", plan.steps[1].detail)

    def test_install_dnf_rechaza_app_sin_paquete_confiable(self):
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("install", ["discord"], source="dnf")
        self.assertIn("no tiene paquete DNF confiable", str(cm.exception))

    def test_metodo_desconocido_o_fuera_de_instalar(self):
        with self.assertRaises(PlanError):
            self.make_runner().build_plan("install", ["firefox"], source="snap")
        with self.assertRaises(PlanError):
            self.make_runner().build_plan("cleanup", [], source="dnf")

    def test_install_steam_pulls_nonfree(self):
        plan = self.make_runner().build_plan("install", ["steam"])
        self.assertEqual(self.ids(plan), ["feature.rpmfusion-nonfree", "steam"])

    def test_install_skips_when_already_installed(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.mozilla.firefox": "flathub"},
        )
        plan = self.make_runner(probe=probe).build_plan("install", ["firefox"])
        self.assertTrue(plan.is_empty)
        self.assertEqual([s.skip_reason for s in plan.steps], ["Ya está aplicado", "Ya está instalado"])

    def test_install_tweak_id_message_and_unknown(self):
        runner = self.make_runner()
        with self.assertRaises(PlanError) as cm:
            runner.build_plan("install", ["kde.baloo"])
        self.assertIn("es un tweak", str(cm.exception))
        with self.assertRaises(PlanError):
            runner.build_plan("install", ["no-existe"])
        with self.assertRaises(PlanError):
            runner.build_plan("install", [])

    def test_remove_only_installed(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
                            flatpak_apps={"org.mozilla.firefox": "flathub"})
        plan = self.make_runner(probe=probe).build_plan("remove", ["firefox", "vlc"])
        self.assertEqual(self.ids(plan), ["firefox"])
        self.assertEqual(plan.steps[0].op, OP_APP_REMOVE)
        # Las apps se desinstalan en orden inverso al pedido.
        self.assertEqual(self.ids(plan, pending_only=False), ["vlc", "firefox"])
        self.assertTrue(plan.steps[0].skip)
        self.assertEqual(plan.steps[0].skip_reason, "No está instalado")

    def test_desktop_filtering(self):
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("apply", ["xfce.dark-theme"])
        self.assertIn("Xfce", str(cm.exception))
        xfce_runner = self.make_runner(desktop="xfce")
        with self.assertRaises(PlanError) as cm2:
            xfce_runner.build_plan("apply", ["kde.baloo"])
        self.assertIn("KDE Plasma", str(cm2.exception))

    def test_apply_xfce_tweak_is_user_level(self):
        plan = self.make_runner(desktop="xfce").build_plan("apply", ["xfce.dark-theme"])
        self.assertEqual(self.ids(plan), ["xfce.dark-theme"])
        step = plan.steps[0]
        self.assertFalse(step.root)
        self.assertFalse(plan.needs_root)
        self.assertIn("desktop", step.impact)

    def test_apply_skip_when_already_applied(self):
        probe = FakeContext(self.distro, root=False, home=self.home, xfconf={
            ("xsettings", "/Net/ThemeName"): "Adwaita-dark",
        })
        plan = self.make_runner(desktop="xfce", probe=probe).build_plan("apply", ["xfce.dark-theme"])
        self.assertTrue(plan.is_empty)
        self.assertEqual(plan.steps[0].skip_reason, "Ya está aplicado")

    def test_apply_codecs_expands_requires(self):
        plan = self.make_runner().build_plan("apply", ["feature.codecs"])
        self.assertEqual(
            self.ids(plan),
            ["feature.rpmfusion-free", "feature.rpmfusion-nonfree", "feature.codecs"],
        )
        self.assertTrue(plan.needs_root)

    def test_apply_already_applied_requires_are_skipped(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("rpmfusion-free-release",))
        plan = self.make_runner(probe=probe).build_plan("apply", ["feature.codecs"])
        self.assertEqual(self.ids(plan), ["feature.rpmfusion-nonfree", "feature.codecs"])
        self.assertEqual(len(plan.steps), 3)
        self.assertTrue(plan.steps[0].skip)
        self.assertEqual(plan.steps[0].skip_reason, "Ya está aplicado")

    def test_revert_non_revertible_with_hint(self):
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("revert", ["feature.codecs"])
        self.assertIn("no se puede revertir", str(cm.exception))
        self.assertIn("ffmpeg", str(cm.exception))

    def test_revert_blocked_by_installed_app(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
                            flatpak_apps={"org.mozilla.firefox": "flathub"})
        with self.assertRaises(PlanError) as cm:
            self.make_runner(probe=probe).build_plan("revert", ["feature.flathub"])
        self.assertIn("Firefox", str(cm.exception))

    def test_revert_flathub_allowed_when_no_apps(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",))
        plan = self.make_runner(probe=probe).build_plan("revert", ["feature.flathub"])
        self.assertEqual(self.ids(plan), ["feature.flathub"])
        self.assertEqual(plan.steps[0].op, OP_TWEAK_REVERT)
        self.assertEqual(plan.steps[0].title, "Revertir: Instalar Flatpak y habilitar Flathub")

    def test_revert_blocked_by_applied_tweak(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home,
            rpms=("rpmfusion-free-release", "rpmfusion-nonfree-release", "ffmpeg",
                  "gstreamer1-plugins-bad-freeworld", "gstreamer1-plugins-ugly"),
        )
        with self.assertRaises(PlanError) as cm:
            self.make_runner(probe=probe).build_plan("revert", ["feature.rpmfusion-free"])
        self.assertIn("Códecs multimedia completos", str(cm.exception))

    def test_revert_not_applied_is_skipped(self):
        plan = self.make_runner().build_plan("revert", ["dnf.parallel"])
        self.assertTrue(plan.is_empty)
        self.assertEqual(plan.steps[0].skip_reason, "No está aplicado")

    def test_dependency_order_with_flag_tweaks(self):
        tweaks = dict(get_tweaks())
        tweaks["test.b"] = _flag_tweak("test.b")
        tweaks["test.a"] = _flag_tweak("test.a", requires=("test.b",))
        probe = FakeContext(self.distro, root=False, home=self.home, xfconf={})
        (self.home / "test.a").write_text("on")
        (self.home / "test.b").write_text("on")
        runner = self.make_runner(tweaks=tweaks, probe=probe)
        plan = runner.build_plan("apply", ["test.a"])
        self.assertEqual(plan.steps[0].skip, True)
        plan = runner.build_plan("apply", ["test.b"])
        self.assertEqual(self.ids(plan, pending_only=True), [])
        with self.assertRaises(PlanError) as cm:
            runner.build_plan("revert", ["test.b"])
        self.assertIn("Flag test.a", str(cm.exception))
        plan = runner.build_plan("revert", ["test.b", "test.a"])
        self.assertEqual(self.ids(plan), ["test.a", "test.b"])

    def test_preset_plan_kde(self):
        plan = self.make_runner().build_plan("preset", ["recomendado"])
        ids = self.ids(plan)
        for required in ("feature.flathub", "feature.rpmfusion-free", "feature.rpmfusion-nonfree",
                         "feature.codecs", "dnf.parallel", "systemd.wait-online", "journald.limit",
                         "kde.baloo", "kde.splash", "firefox", "vlc"):
            self.assertIn(required, ids)
        self.assertFalse(any(i.startswith("xfce.") for i in ids))
        self.assertLess(ids.index("feature.rpmfusion-free"), ids.index("feature.codecs"))
        self.assertLess(ids.index("feature.codecs"), ids.index("firefox"))
        self.assertEqual(ids[-2:], ["firefox", "vlc"])

    def test_preset_plan_xfce(self):
        plan = self.make_runner(desktop="xfce").build_plan("preset", ["recomendado"])
        ids = self.ids(plan)
        self.assertIn("xfce.dark-theme", ids)
        self.assertFalse(any(i.startswith("kde.") for i in ids))

    def test_preset_gaming_solo_tweaks_en_kde(self):
        plan = self.make_runner().build_plan("preset", ["gaming"])
        self.assertEqual(
            self.ids(plan),
            ["systemd.wait-online", "journald.limit", "kde.baloo", "kde.kwin-effects", "kde.splash"],
        )
        self.assertTrue(all(step.op == OP_TWEAK_APPLY for step in plan.steps))
        self.assertEqual(plan.ids, ["gaming"])
        self.assertEqual(self.make_runner().catalog.presets["gaming"].apps, ())
        self.assertEqual(self.make_runner().catalog.presets["gaming"].features, ())

    def test_preset_gaming_solo_tweaks_en_xfce(self):
        plan = self.make_runner(desktop="xfce").build_plan("preset", ["gaming"])
        self.assertEqual(self.ids(plan), ["systemd.wait-online", "journald.limit", "xfce.compositing"])
        self.assertTrue(all(step.op == OP_TWEAK_APPLY for step in plan.steps))
        self.assertFalse(any(step.id.startswith("kde.") for step in plan.steps))

    def test_update_plan_skips_flatpak_if_not_installed(self):
        plan = self.make_runner().build_plan("update", [])
        self.assertEqual(self.ids(plan), ["dnf"])
        self.assertEqual(self.ids(plan, pending_only=False), ["dnf", "flatpak"])
        self.assertEqual(plan.steps[1].skip_reason, "Flatpak no está instalado.")
        plan2 = self.make_runner().build_plan("update", ["flatpak"])
        self.assertTrue(plan2.is_empty)
        with self.assertRaises(PlanError):
            self.make_runner().build_plan("update", ["snap"])

    def test_cleanup_plan(self):
        plan = self.make_runner().build_plan("cleanup", [])
        self.assertEqual(plan.action, ACTION_CLEANUP)
        self.assertEqual(self.ids(plan), ["cleanup"])
        self.assertEqual(plan.steps[0].op, OP_CLEANUP)
        self.assertTrue(plan.steps[0].root)

    def test_unsupported_system_rejects_plans(self):
        runner = JobRunner(
            distro=make_distro(supported=False), catalog=self.catalog, tweaks=self.tweaks,
            store=self.store, env={}, user="alice", launcher=self.fake_launcher,
            probe_factory=lambda: self.probe,
        )
        with self.assertRaises(UnsupportedSystem):
            runner.build_plan("apply", ["dnf.parallel"])


class ExecutionTests(RunnerTestBase):
    def test_execute_batches_all_root_steps_in_one_launch(self):
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertEqual(len(self.launches), 1)
        payload = self.launches[0]["payload"]
        self.assertEqual(payload["user"], "alice")
        self.assertEqual(
            payload["steps"],
            [{"op": OP_TWEAK_APPLY, "id": "feature.flathub"}, {"op": OP_APP_INSTALL, "id": "firefox"}],
        )
        self.assertEqual([s["id"] for s in record["steps"]], ["feature.flathub", "firefox"])
        self.assertTrue(all(s["ok"] for s in record["steps"]))
        types = [e["type"] for e in self.events]
        self.assertEqual(types[0], "plan")
        self.assertEqual(types[-1], "finished")
        self.assertEqual(types.count("step_started"), 2)
        self.assertEqual(types.count("step_finished"), 2)
        self.assertTrue(all(e.get("job_id") == record["job_id"] for e in self.events))
        log_file = Path(record["log_file"])
        self.assertTrue(log_file.exists())
        text = log_file.read_text(encoding="utf-8")
        self.assertIn("fake tweak.apply feature.flathub", text)
        self.assertIn("estado: ok", text)
        history = self.store.history()
        self.assertEqual(history[0]["job_id"], record["job_id"])
        self.assertTrue(can_undo(history[0]))

    def test_mixed_user_and_root_steps_keep_order(self):
        runner = self.make_runner(desktop="xfce")
        runner._run_user_step = lambda step, ctx: self.user_step_calls.append(step.id)
        plan = runner.build_plan("preset", ["minimal"])
        self.assertEqual(self.ids(plan), ["feature.flathub", "dnf.parallel", "xfce.dark-theme", "firefox"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertEqual(self.user_step_calls, ["xfce.dark-theme"])
        self.assertEqual(len(self.launches), 2)
        self.assertEqual([s["id"] for s in self.launches[0]["payload"]["steps"]], ["feature.flathub", "dnf.parallel"])
        self.assertEqual([s["id"] for s in self.launches[1]["payload"]["steps"]], ["firefox"])
        self.assertEqual([s["id"] for s in record["steps"]],
                         ["feature.flathub", "dnf.parallel", "xfce.dark-theme", "firefox"])
        started = [e["title"] for e in self.events if e["type"] == "step_started"]
        self.assertEqual(started[2], "Tema oscuro para aplicaciones GTK")

    def test_root_failure_stops_and_records_failed_step(self):
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"])
        self.fail_on = "firefox"
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "step")
        self.assertIn("Instalar Firefox", record["error"])
        self.assertIn("sin red", record["error"])
        self.assertEqual([(s["id"], s["ok"]) for s in record["steps"]], [("feature.flathub", True), ("firefox", False)])
        finished = [e for e in self.events if e["type"] == "finished"][0]
        self.assertFalse(finished["ok"])

    def test_auth_cancelled(self):
        self.launch_override = (126, "pkexec", [])
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "auth")
        self.assertEqual(record["steps"], [])
        self.assertIn("pkexec", record["error"])

    def test_privilege_launcher_error_is_recorded(self):
        def broken_launcher(*args, **kwargs):
            raise RuntimeError("no hay agente")

        runner = self.make_runner(launcher=broken_launcher)
        plan = runner.build_plan("install", ["firefox"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "privilege")
        self.assertIn("no hay agente", record["error"])

    def test_user_step_failure_recorded(self):
        runner = self.make_runner(desktop="xfce")
        def boom(step, ctx):
            raise RuntimeError("fallo usuario")
        runner._run_user_step = boom
        plan = runner.build_plan("apply", ["xfce.dark-theme"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "step")
        self.assertIn("Tema oscuro", record["error"])
        self.assertIn("fallo usuario", record["error"])
        self.assertEqual(record["steps"][0]["ok"], False)
        self.assertEqual(len(self.launches), 0)

    def test_update_and_cleanup_execute(self):
        runner = self.make_runner()
        plan = runner.build_plan("update", [])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "ok")
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": OP_UPDATE_DNF, "id": "dnf"}])
        self.assertFalse(can_undo(record))

        plan2 = runner.build_plan("cleanup", [])
        record2 = self.execute(runner, plan2)
        self.assertEqual(record2["status"], "ok")
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": OP_CLEANUP, "id": "cleanup"}])
        self.assertFalse(can_undo(record2))

    def test_execute_sends_frontend_and_interactive(self):
        runner = self.make_runner()
        plan = runner.build_plan("apply", ["dnf.parallel"])
        runner.execute(plan, emit=self.events.append, frontend="tui", interactive=False)
        self.assertEqual(self.launches[0]["frontend"], "tui")
        self.assertFalse(self.launches[0]["interactive"])

    def test_execute_dnf_manda_op_dnf(self):
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"], source="dnf")
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": OP_APP_INSTALL_DNF, "id": "firefox"}])
        self.assertEqual(record["steps"][0]["op"], OP_APP_INSTALL_DNF)

    def test_root_batch_exige_todos_los_step_finished(self):
        self.launch_override = (0, "pkexec", [json.dumps({"type": "done", "ok": True, "error": None})])
        runner = self.make_runner()
        plan = runner.build_plan("install", ["firefox"])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "privilege")
        self.assertIn("no confirmó todos los pasos", record["error"])

    def test_execute_no_lanza_si_emit_falla(self):
        runner = self.make_runner()
        plan = runner.build_plan("apply", ["dnf.parallel"])

        def broken(_event):
            raise RuntimeError("pipe roto")

        record = runner.execute(plan, emit=broken, frontend="test")
        self.assertEqual(record["status"], "failed")
        self.assertIn("pipe roto", record["error"])


class UndoTests(RunnerTestBase):
    def _record(self, job_id, steps, status="ok", action="preset"):
        return {"job_id": job_id, "ts": "2026-01-01T00:00:00+00:00", "action": action, "ids": [], "status": status,
                "error": None, "error_kind": None, "steps": steps, "user": "alice", "frontend": "test",
                "relogin": False, "reboot": False}

    def test_undo_without_history(self):
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("undo", [])
        self.assertIn("nada que deshacer", str(cm.exception).lower())

    def test_undo_reverses_installed_apps_and_applied_tweaks(self):
        self.probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.mozilla.firefox": "flathub"},
        )
        self.store.append_record(self._record("job1", [
            {"op": OP_TWEAK_APPLY, "id": "feature.flathub", "ok": True},
            {"op": OP_APP_INSTALL, "id": "firefox", "ok": True},
        ]))
        runner = self.make_runner()
        plan = runner.build_plan("undo", [])
        self.assertEqual(plan.action, ACTION_UNDO)
        self.assertEqual(plan.ids, ["job1"])
        self.assertEqual(self.ids(plan), ["firefox", "feature.flathub"])
        self.assertEqual([s.op for s in plan.steps], [OP_APP_REMOVE, OP_TWEAK_REVERT])
        record = self.execute(runner, plan)
        self.assertEqual(record["status"], "ok", record.get("error"))
        payload = self.launches[-1]["payload"]
        self.assertEqual(payload["steps"], [
            {"op": OP_APP_REMOVE, "id": "firefox"},
            {"op": OP_TWEAK_REVERT, "id": "feature.flathub"},
        ])
        # El historial ahora tiene el undo como último trabajo reversible -> deshacer = rehacer
        self.probe = FakeContext(self.distro, root=False, home=self.home, rpms=(), remotes=())
        plan2 = runner.build_plan("undo", [])
        self.assertEqual(plan2.ids, [record["job_id"]])
        self.assertEqual(self.ids(plan2), ["feature.flathub", "firefox"])
        self.assertEqual([s.op for s in plan2.steps], [OP_TWEAK_APPLY, OP_APP_INSTALL])

    def test_undo_blocked_when_app_still_installed(self):
        self.probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.videolan.VLC": "flathub"},
        )
        self.store.append_record(self._record("job1", [{"op": OP_TWEAK_APPLY, "id": "feature.flathub", "ok": True}]))
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("undo", [])
        self.assertIn("VLC", str(cm.exception))

    def test_undo_skips_update_records_and_failed_records(self):
        self.store.append_record(self._record("old", [
            {"op": OP_APP_INSTALL, "id": "firefox", "ok": True},
        ]))
        self.store.append_record(self._record("failed", [
            {"op": OP_APP_INSTALL, "id": "firefox", "ok": True},
        ], status="failed"))
        self.store.append_record(self._record("upd", [{"op": OP_UPDATE_DNF, "id": "dnf", "ok": True}], action="update"))
        plan = self.make_runner().build_plan("undo", [])
        self.assertEqual(plan.ids, ["old"])
        self.assertEqual(self.ids(plan), [])  # firefox no está instalado en el probe -> se omite
        with self.assertRaises(PlanError):
            self.make_runner().build_plan("undo", ["upd"])

    def test_undo_specific_job_id_unknown(self):
        with self.assertRaises(PlanError) as cm:
            self.make_runner().build_plan("undo", ["nope"])
        self.assertIn("No se encontró", str(cm.exception))

    def test_undo_app_instalada_con_dnf_la_desinstala_por_dnf(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("firefox",))
        self.store.append_record(self._record("dnf1", [
            {"op": OP_APP_INSTALL_DNF, "id": "firefox", "ok": True},
        ]))
        plan = self.make_runner(probe=probe).build_plan("undo", [])
        self.assertEqual(self.ids(plan), ["firefox"])
        step = plan.steps[0]
        self.assertEqual(step.op, OP_APP_REMOVE_DNF)
        self.assertEqual(step.title, "Desinstalar Firefox (DNF)")
        self.assertIn("dnf5 remove -y firefox", step.detail)


class StateTests(RunnerTestBase):
    def test_build_state_kde(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak", "git"), remotes=("flathub",),
                            flatpak_apps={"org.mozilla.firefox": "flathub"})
        state = self.make_runner(probe=probe).build_state()
        self.assertEqual(state["distro"]["desktop"], "kde")
        apps = {a["id"]: a for a in state["apps"]}
        self.assertTrue(apps["firefox"]["installed"])
        self.assertEqual(apps["firefox"]["dnf_package"], "firefox")
        self.assertTrue(apps["firefox"]["dnf_ok"])
        self.assertFalse(apps["firefox"]["installed_dnf"])
        self.assertTrue(apps["git"]["installed"])
        self.assertTrue(apps["git"]["dnf_ok"])
        self.assertFalse(apps["discord"]["dnf_ok"])
        self.assertFalse(apps["vlc"]["installed"])
        self.assertEqual(apps["firefox"]["impact"], ["packages"])
        tweaks = {t["id"]: t for t in state["tweaks"]}
        self.assertTrue(tweaks["kde.baloo"]["available"])
        self.assertFalse(tweaks["xfce.dark-theme"]["available"])
        self.assertTrue(tweaks["feature.flathub"]["applied"])
        self.assertFalse(tweaks["dnf.parallel"]["applied"])
        presets = {p["id"]: p for p in state["presets"]}
        self.assertIn("kde.baloo", presets["recomendado"]["tweak_ids"])
        self.assertNotIn("xfce.dark-theme", presets["recomendado"]["tweak_ids"])
        self.assertEqual(state["cleanup"]["id"], "cleanup")
        self.assertIn("packages", state["impact_labels"])
        self.assertFalse(state["can_undo"])
        self.assertEqual(state["history"], [])

    def test_build_state_can_undo_busca_en_todo_el_historial(self):
        old = {
            "job_id": "old", "status": "ok", "steps": [
                {"op": OP_APP_INSTALL, "id": "firefox", "ok": True},
            ],
        }
        self.store.append_record(old)
        for i in range(60):
            self.store.append_record({
                "job_id": f"upd-{i}", "status": "ok", "steps": [
                    {"op": OP_UPDATE_DNF, "id": "dnf", "ok": True},
                ],
            })
        state = self.make_runner().build_state()
        self.assertEqual(len(state["history"]), 10)
        self.assertNotIn("old", [h["job_id"] for h in state["history"]])
        self.assertTrue(state["can_undo"])

    def test_build_state_xfce_unsupported_skips_detection(self):
        distro = make_distro(desktop="xfce", supported=False)
        probe = FakeContext(distro, root=False, home=self.home)
        runner = JobRunner(distro=distro, catalog=self.catalog, tweaks=self.tweaks, store=self.store,
                           env={}, user="alice", launcher=self.fake_launcher, probe_factory=lambda: probe)
        state = runner.build_state()
        self.assertFalse(state["distro"]["supported"])
        self.assertTrue(all(t["applied"] is False for t in state["tweaks"]))
        self.assertTrue(all(a["installed"] is False for a in state["apps"]))
        self.assertTrue(any(t["available"] for t in state["tweaks"] if t["id"] == "xfce.dark-theme"))


if __name__ == "__main__":
    unittest.main()
