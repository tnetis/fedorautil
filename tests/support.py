"""Fixture compartido por las pruebas del motor (runner) y de la TUI."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from fedorautil.core.catalog import load_catalog
from fedorautil.core.models import Plan
from fedorautil.core.runner import JobRunner
from fedorautil.core.state import StateStore
from fedorautil.core.tweak import get_tweaks
from tests.fakes import FakeContext, make_distro


class RunnerFixture:
    """Sistema Fedora simulado: catálogo real, StateStore temporal y launcher falso."""

    desktop = "kde"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fau-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.store = StateStore(self.tmp / "state", self.tmp / "data")
        self.tweaks = get_tweaks()
        self.catalog = load_catalog(known_tweak_ids=set(self.tweaks))
        self.distro = make_distro(desktop=self.desktop)
        self.probe = FakeContext(self.distro, root=False, home=self.home)
        self.events = []
        self.launches = []
        self.fail_on = None
        self.launch_override = None
        self.user_step_calls = []

    def fake_launcher(self, payload, *, frontend, interactive, env, forced, on_line):
        self.launches.append({"payload": payload, "frontend": frontend, "interactive": interactive})
        if self.launch_override is not None:
            rc, mode, lines = self.launch_override
            for line in lines:
                on_line(line)
            return rc, mode
        steps = payload["steps"]
        ok_all = True
        for i, step in enumerate(steps):
            on_line(json.dumps({"type": "step_started", "index": i, "op": step["op"], "id": step["id"]}))
            on_line(json.dumps({"type": "log", "message": f"fake {step['op']} {step['id']}"}))
            if self.fail_on == step["id"]:
                ok_all = False
                on_line(json.dumps({"type": "step_finished", "index": i, "ok": False, "error": "sin red"}))
                break
            on_line(json.dumps({"type": "step_finished", "index": i, "ok": True, "error": None}))
        if ok_all:
            on_line(json.dumps({"type": "done", "ok": True, "error": None}))
            return 0, "pkexec"
        on_line(json.dumps({"type": "done", "ok": False, "error": "sin red"}))
        return 1, "pkexec"

    def make_runner(self, *, tweaks=None, desktop=None, probe=None, launcher=None, privilege=None):
        distro = self.distro if desktop is None else make_distro(desktop=desktop)
        if desktop is not None and probe is None:
            probe = FakeContext(distro, root=False, home=self.home)
        return JobRunner(
            distro=distro,
            catalog=self.catalog,
            tweaks=tweaks or self.tweaks,
            store=self.store,
            env={},
            user="alice",
            privilege=privilege,
            launcher=launcher or self.fake_launcher,
            probe_factory=(lambda: (probe or self.probe)),
        )

    @staticmethod
    def ids(plan: Plan, *, pending_only: bool = True):
        return [s.id for s in (plan.pending if pending_only else plan.steps)]

    def execute(self, runner, plan, **kwargs):
        return runner.execute(plan, emit=self.events.append, frontend="test", **kwargs)
