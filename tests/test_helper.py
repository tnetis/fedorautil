import contextlib
import io
import json
import os
import pwd
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fedorautil import helper
from fedorautil.core.catalog import load_catalog
from fedorautil.core.state import Backup
from fedorautil.core.tweak import get_tweaks
from fedorautil.tweaks import common
from tests.fakes import FakeContext, make_distro


EXISTING_USER = pwd.getpwuid(os.getuid()).pw_name


def payload(steps, *, user=EXISTING_USER, job_id="job-1", version=1):
    return {"version": version, "job_id": job_id, "user": user, "steps": steps}


class ValidatePayloadTests(unittest.TestCase):
    def test_valid(self):
        job_id, user, steps = helper.validate_payload(payload([{"op": "app.install", "id": "firefox"}]))
        self.assertEqual((job_id, user), ("job-1", EXISTING_USER))
        self.assertEqual(steps, [{"op": "app.install", "id": "firefox"}])

    def test_rejects_bad_shapes(self):
        bad = [
            None,
            [],
            payload([{"op": "app.install", "id": "firefox"}], version=2),
            payload([{"op": "shell.exec", "id": "rm"}]),
            payload([{"op": "app.install", "id": "../../etc"}]),
            payload([{"op": "app.install", "id": "Firefox"}]),
            payload([]),
            payload([{"op": "app.install", "id": "firefox"}], job_id="../x"),
            payload([{"op": "app.install", "id": "firefox"}], job_id="."),
            payload([{"op": "app.install", "id": "firefox"}], job_id=".."),
            payload([{"op": "app.install", "id": "firefox"}], job_id="-empieza-por-guion"),
            {**payload([{"op": "app.install", "id": "firefox"}]), "desktop": "gnome"},
            payload([{"op": "app.install", "id": "firefox"}], user="no-existe-jamas"),
            payload([{"op": "app.install", "id": "firefox"}] * (helper.MAX_STEPS + 1)),
        ]
        for item in bad:
            with self.assertRaises(ValueError):
                helper.validate_payload(item)


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fau-helper-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.distro = make_distro()
        self.tweaks = get_tweaks()
        self.catalog = load_catalog(known_tweak_ids=set(self.tweaks))
        self.ctx = FakeContext(self.distro, root=True, user="alice", home=self.tmp / "home")
        self.events = []

    def run_process(self, steps, **kwargs):
        rc = helper.process(
            payload(steps, **kwargs),
            ctx=self.ctx,
            distro=self.distro,
            tweaks=self.tweaks,
            catalog=self.catalog,
            emit=self.events.append,
        )
        return rc

    def types(self):
        return [e["type"] for e in self.events]

    def test_app_install_and_remove(self):
        self.ctx.set_rpms("flatpak")
        self.ctx.remotes.add("flathub")
        rc = self.run_process([{"op": "app.install", "id": "firefox"}, {"op": "app.remove", "id": "firefox"}])
        self.assertEqual(rc, 0)
        self.assertEqual(self.types(), ["step_started", "step_finished", "step_started", "step_finished", "done"])
        self.assertTrue(self.events[-1]["ok"])
        flatpak_writes = [c for c in self.ctx.calls if c[0] == "flatpak" and c[1] in ("install", "uninstall")]
        self.assertEqual(
            flatpak_writes,
            [
                ["flatpak", "install", "-y", "--system", "--noninteractive", "flathub", "org.mozilla.firefox"],
                ["flatpak", "uninstall", "-y", "--system", "--noninteractive", "org.mozilla.firefox"],
            ],
        )

    def test_app_install_rejects_missing_required_feature(self):
        rc = self.run_process([{"op": "app.install", "id": "firefox"}])
        self.assertEqual(rc, 1)
        self.assertIn("feature.flathub", self.events[-1]["error"])
        self.assertTrue(all(c[0] == "rpm" for c in self.ctx.calls), "no debe modificar nada")

    def test_app_install_accepts_feature_applied_in_same_batch(self):
        self.ctx.set_rpms("flatpak")
        rc = self.run_process([
            {"op": "tweak.apply", "id": "feature.flathub"},
            {"op": "app.install", "id": "firefox"},
        ])
        self.assertEqual(rc, 0)
        self.assertIn(
            ["flatpak", "install", "-y", "--system", "--noninteractive", "flathub", "org.mozilla.firefox"],
            self.ctx.calls,
        )

    def test_app_install_dnf_and_remove_dnf(self):
        rc = self.run_process([
            {"op": "app.install.dnf", "id": "firefox"},
            {"op": "app.remove.dnf", "id": "firefox"},
        ])
        self.assertEqual(rc, 0)
        self.assertTrue(self.events[-1]["ok"])
        self.assertIn(["dnf5", "install", "-y", "firefox"], self.ctx.calls)
        self.assertIn(["dnf5", "remove", "-y", "firefox"], self.ctx.calls)
        self.assertFalse(any(c[0] == "flatpak" for c in self.ctx.calls))

    def test_app_install_dnf_exige_requires_confiables(self):
        rc = self.run_process([{"op": "app.install.dnf", "id": "vlc"}])
        self.assertEqual(rc, 1)
        self.assertIn("feature.rpmfusion-free", self.events[-1]["error"])
        self.assertFalse(any(c[:2] == ["dnf5", "install"] for c in self.ctx.calls))

    def test_unsupported_system_is_rejected(self):
        distro = make_distro(is_atomic=True)
        ctx = FakeContext(distro, root=True, user=EXISTING_USER, home=self.tmp / "home")
        events = []
        rc = helper.process(
            payload([{"op": "tweak.apply", "id": "dnf.parallel"}]),
            ctx=ctx,
            distro=distro,
            tweaks=self.tweaks,
            catalog=self.catalog,
            emit=events.append,
        )
        self.assertEqual(rc, 2)
        self.assertFalse(events[-1]["ok"])
        self.assertIn("atómica", events[-1]["error"])
        self.assertEqual(ctx.calls, [])

    def test_root_tweak_apply_uses_backup(self):
        conf = self.tmp / "dnf.conf"
        conf.write_text("[main]\ngpgcheck=True\n", encoding="utf-8")
        backup = Backup(self.tmp / "data", "job-1")
        self.ctx.backup = backup
        with mock.patch.object(common, "DNF_CONF", str(conf)):
            rc = self.run_process([{"op": "tweak.apply", "id": "dnf.parallel"}])
        self.assertEqual(rc, 0)
        self.assertIn("max_parallel_downloads=10", conf.read_text(encoding="utf-8"))
        self.assertTrue((backup.files_dir / str(conf).lstrip("/")).exists())
        self.assertIn(str(conf), backup.manifest_path.read_text(encoding="utf-8"))

    def test_user_tweak_is_rejected_by_helper(self):
        rc = self.run_process([{"op": "tweak.apply", "id": "kde.baloo"}])
        self.assertEqual(rc, 1)
        finished = [e for e in self.events if e["type"] == "step_finished"][0]
        self.assertFalse(finished["ok"])
        self.assertIn("tweak de usuario", finished["error"])
        self.assertFalse(self.events[-1]["ok"])
        self.assertEqual(self.ctx.calls, [])

    def test_unknown_ids_fail_fast(self):
        for steps, needle in (
            ([{"op": "app.install", "id": "no-existe"}, {"op": "app.install", "id": "firefox"}], "desconocida"),
            ([{"op": "tweak.apply", "id": "no.existe"}], "desconocido"),
        ):
            self.events.clear()
            rc = self.run_process(steps)
            self.assertEqual(rc, 1)
            self.assertIn(needle, self.events[-1]["error"].lower())
            self.assertEqual(len([e for e in self.events if e["type"] == "step_started"]), 1)

    def test_non_revertible_tweak_revert_is_rejected(self):
        rc = self.run_process([{"op": "tweak.revert", "id": "feature.codecs"}])
        self.assertEqual(rc, 1)
        self.assertIn("ffmpeg", self.events[-1]["error"])
        self.assertEqual(self.ctx.calls, [])

    def test_update_ops(self):
        rc = self.run_process([{"op": "update.dnf", "id": "dnf"}, {"op": "update.flatpak", "id": "flatpak"}])
        self.assertEqual(rc, 0)
        self.assertEqual(self.ctx.calls[0], ["dnf5", "upgrade", "--refresh", "-y"])
        self.assertEqual(self.ctx.calls[1], ["flatpak", "update", "-y", "--noninteractive"])

    def test_cleanup_op(self):
        self.ctx.set_rpms("flatpak")
        rc = self.run_process([{"op": "maintenance.cleanup", "id": "cleanup"}])
        self.assertEqual(rc, 0)
        dnf_calls = [call for call in self.ctx.calls if call[0] == "dnf5"]
        self.assertEqual(dnf_calls, [["dnf5", "clean", "all"], ["dnf5", "autoremove", "-y"]])
        self.assertIn(["flatpak", "uninstall", "--unused", "-y"], self.ctx.calls)
        self.assertIn(["journalctl", "--vacuum-time=7d"], self.ctx.calls)

    def test_cleanup_skips_flatpak_when_missing(self):
        rc = self.run_process([{"op": "maintenance.cleanup", "id": "cleanup"}])
        self.assertEqual(rc, 0)
        self.assertFalse(any(call[0] == "flatpak" for call in self.ctx.calls))

    def test_invalid_payload_stops_early(self):
        rc = self.run_process([{"op": "rm -rf", "id": "x"}])
        self.assertEqual(rc, 2)
        self.assertEqual(self.types(), ["log", "done"])
        self.assertFalse(self.events[-1]["ok"])

    def test_filesystem_error_is_reported_as_failed_step(self):
        blocker = self.tmp / "soy-un-archivo"
        blocker.write_text("x", encoding="utf-8")
        with mock.patch.object(common, "DNF_CONF", str(blocker / "dnf.conf")):
            rc = self.run_process([{"op": "tweak.apply", "id": "dnf.parallel"}])
        self.assertEqual(rc, 1)
        self.assertFalse(self.events[-1]["ok"])
        finished = [e for e in self.events if e["type"] == "step_finished"][0]
        self.assertFalse(finished["ok"])
        self.assertTrue(finished["error"])


class MainGuardTests(unittest.TestCase):
    def test_main_refuses_non_root(self):
        out = io.StringIO()
        with mock.patch.object(helper.os, "geteuid", return_value=1000), \
             mock.patch.object(helper.sys, "stdin", io.StringIO("{}")), \
             contextlib.redirect_stdout(out):
            rc = helper.main([])
        self.assertEqual(rc, 1)
        msg = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(msg["type"], "done")
        self.assertFalse(msg["ok"])
        self.assertIn("root", msg["error"])

    def test_main_reports_invalid_json_after_root_check(self):
        out = io.StringIO()
        with mock.patch.object(helper.os, "geteuid", return_value=0), \
             mock.patch.object(helper.sys, "stdin", io.StringIO("{no json")), \
             contextlib.redirect_stdout(out):
            rc = helper.main([])
        self.assertEqual(rc, 2)
        self.assertIn("inválida", out.getvalue())

    def test_main_rejects_caller_mismatch(self):
        out = io.StringIO()
        data = json.dumps(payload([{"op": "tweak.apply", "id": "dnf.parallel"}]))
        with mock.patch.object(helper.os, "geteuid", return_value=0), \
             mock.patch.object(helper, "_caller_ok", return_value=False), \
             mock.patch.object(helper.sys, "stdin", io.StringIO(data)), \
             contextlib.redirect_stdout(out):
            rc = helper.main([])
        self.assertEqual(rc, 2)
        msg = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertFalse(msg["ok"])
        self.assertIn("no coincide", msg["error"])


if __name__ == "__main__":
    unittest.main()
