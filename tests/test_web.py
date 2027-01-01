import http.client
import json
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fedorautil.core.errors import PlanError
from fedorautil.core.models import OP_TWEAK_REVERT, OP_TWEAK_APPLY
from fedorautil.core.runner import JobRunner
from fedorautil.web.server import WebServer
from tests.fakes import FakeContext, make_distro
from tests.support import RunnerFixture

SSE_TIMEOUT = 10


class WebTestBase(RunnerFixture, unittest.TestCase):
    auto_shutdown = False
    shutdown_grace = 8.0

    def setUp(self):
        super().setUp()
        self.runner = self.make_runner(privilege="pkexec")
        self.server = WebServer(
            self.runner, port=0, auto_shutdown=self.auto_shutdown, shutdown_grace=self.shutdown_grace
        )
        self.server.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.port
        self.token = self.server.state.token
        self.cookie = f"fau_session={self.token}"

    def _stop_server(self):
        try:
            self.server.stop()
        except Exception:
            pass

    def request(self, method, path, body=None, *, headers=None, cookie=True, host=None):
        hdrs = dict(headers or {})
        if cookie:
            hdrs.setdefault("Cookie", self.cookie)
        if host:
            hdrs["Host"] = host
        data = None
        if body is not None:
            if isinstance(body, (bytes, str)):
                data = body.encode() if isinstance(body, str) else body
            else:
                data = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def api(self, method, path, body=None, *, headers=None):
        hdrs = dict(headers or {})
        if method != "GET":
            hdrs.setdefault("X-FAU", "1")
        status, resp_headers, raw = self.request(method, path, body=body, headers=hdrs)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            data = None
        return status, data

    def sse_events(self, path, *, max_time=SSE_TIMEOUT):
        """Lee un stream SSE hasta que el servidor cierre la conexión."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=max_time)
        conn.request("GET", path, headers={"Cookie": self.cookie})
        resp = conn.getresponse()
        events = []
        try:
            if resp.status != 200:
                return resp.status, events
            while True:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8").rstrip("\r\n")
                if text.startswith("data: "):
                    events.append(json.loads(text[len("data: "):]))
        finally:
            resp.close()
            conn.close()
        return resp.status, events


class AuthAndStaticTests(WebTestBase):
    def test_token_flow_sets_cookie_and_redirects(self):
        status, headers, _ = self.request("GET", "/", cookie=False)
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/?token=incorrecto", cookie=False)
        self.assertEqual(status, 403)
        status, headers, raw = self.request("GET", f"/?token={self.token}", cookie=False)
        self.assertEqual(status, 302)
        self.assertEqual(headers["location"], "/")
        cookie = headers["set-cookie"]
        self.assertIn(f"fau_session={self.token}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("Fedorautil", raw.decode("utf-8"))
        self.assertIn("app.js", raw.decode("utf-8"))
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertEqual(headers["x-frame-options"], "DENY")

    def test_static_assets_require_cookie(self):
        for path, ctype in (("/app.js", "javascript"), ("/style.css", "css")):
            status, headers, raw = self.request("GET", path, cookie=False)
            self.assertEqual(status, 403, path)
            status, headers, raw = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn(ctype, headers["content-type"])
            self.assertGreater(len(raw), 1000)
        status, _, _ = self.request("GET", "/no-existe")
        self.assertEqual(status, 404)

    def test_host_header_validation_blocks_dns_rebinding(self):
        status, _, _ = self.request("GET", "/api/state", host="evil.example")
        self.assertEqual(status, 403)
        status, _, _ = self.request("POST", "/api/plan", body={"action": "apply", "ids": []}, host="evil.example:80",
                                    headers={"X-FAU": "1"})
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/health", cookie=False, host=f"LOCALHOST:{self.port}")
        self.assertEqual(status, 200, "la comparación de Host debe ignorar mayúsculas")
        status, _ = self.api(
            "POST", "/api/plan", {"action": "apply", "ids": ["dnf.parallel"]},
            headers={"Origin": f"HTTP://LOCALHOST:{self.port}"},
        )
        self.assertEqual(status, 200, "la comparación de Origin debe ignorar mayúsculas")

    def test_api_requires_cookie_and_csrf_header(self):
        status, _, _ = self.request("GET", "/api/state", cookie=False)
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/plan", body={"action": "apply", "ids": ["dnf.parallel"]}, cookie=True)
        self.assertEqual(status, 403, "POST sin X-FAU debe rechazarse")
        status, _, _ = self.request(
            "POST", "/api/plan", body={"action": "apply", "ids": ["dnf.parallel"]},
            headers={"X-FAU": "1", "Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403, "Origin de otro sitio debe rechazarse")
        status, data = self.api("POST", "/api/plan", {"action": "apply", "ids": ["dnf.parallel"]},
                                headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 200)
        self.assertEqual([s["id"] for s in data["steps"]], ["dnf.parallel"])

    def test_health(self):
        status, _, raw = self.request("GET", "/health", cookie=False)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"ok": True})


class StateAndPlanApiTests(WebTestBase):
    def test_state_endpoint(self):
        status, state = self.api("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(state["distro"]["supported"])
        self.assertEqual(state["distro"]["desktop"], "kde")
        self.assertEqual(len(state["apps"]), len(self.catalog.apps))
        self.assertEqual(state["labels"]["categories"]["internet"], "Internet")
        self.assertEqual(state["cleanup"]["id"], "cleanup")
        self.assertIn("impact_labels", state)
        tweaks = {t["id"]: t for t in state["tweaks"]}
        self.assertTrue(tweaks["kde.baloo"]["available"])
        self.assertFalse(tweaks["xfce.dark-theme"]["available"])
        self.assertFalse(state["can_undo"])
        self.assertEqual(len(state["presets"]), 4)

    def test_plan_endpoint_ok_and_errors(self):
        status, plan = self.api("POST", "/api/plan", {"action": "install", "ids": ["firefox"]})
        self.assertEqual(status, 200)
        self.assertEqual([s["id"] for s in plan["steps"]], ["feature.flathub", "firefox"])
        self.assertTrue(plan["needs_root"])

        status, data = self.api("POST", "/api/plan", {"action": "apply", "ids": ["xfce.dark-theme"]})
        self.assertEqual(status, 400)
        self.assertEqual(data["kind"], "plan")
        self.assertIn("Xfce", data["error"])

        for body in (
            {"action": "hackear", "ids": []},
            {"action": "apply", "ids": "no-es-lista"},
            {"action": "apply", "ids": [1, 2]},
            ["no", "objeto"],
        ):
            status, data = self.api("POST", "/api/plan", body)
            self.assertEqual(status, 400, body)
            self.assertEqual(data["kind"], "bad_request")

        status, _, raw = self.request("POST", "/api/plan", body="{no json", headers={"X-FAU": "1"})
        self.assertEqual(status, 400)
        self.assertIn("JSON inválido", raw.decode("utf-8"))

    def test_plan_endpoint_dnf_confiable(self):
        status, plan = self.api("POST", "/api/plan", {
            "action": "install", "ids": ["firefox"], "source": "dnf",
        })
        self.assertEqual(status, 200)
        self.assertEqual(plan["source"], "dnf")
        self.assertEqual([s["op"] for s in plan["steps"]], ["app.install.dnf"])
        self.assertIn("dnf5 install -y firefox", plan["steps"][0]["detail"])
        status, data = self.api("POST", "/api/plan", {
            "action": "install", "ids": ["discord"], "source": "dnf",
        })
        self.assertEqual(status, 400)
        self.assertEqual(data["kind"], "plan")
        status, data = self.api("POST", "/api/plan", {
            "action": "install", "ids": ["firefox"], "source": "snap",
        })
        self.assertEqual(status, 400)
        self.assertEqual(data["kind"], "bad_request")

    def test_plan_endpoint_unsupported_system(self):
        distro = make_distro(supported=False, reason="Las ediciones atómicas no están soportadas.")
        runner = JobRunner(
            distro=distro, catalog=self.catalog, tweaks=self.tweaks, store=self.store, env={}, user="alice",
            privilege="pkexec", launcher=self.fake_launcher,
            probe_factory=lambda: FakeContext(distro, root=False, home=self.home),
        )
        server = WebServer(runner, port=0, auto_shutdown=False)
        server.start()
        self.addCleanup(server.stop)
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
        try:
            hdrs = {"Cookie": f"fau_session={server.state.token}", "X-FAU": "1", "Content-Type": "application/json"}
            conn.request("POST", "/api/plan", body=json.dumps({"action": "apply", "ids": ["dnf.parallel"]}), headers=hdrs)
            resp = conn.getresponse()
            data = json.loads(resp.read())
            self.assertEqual(resp.status, 409)
            self.assertEqual(data["kind"], "unsupported")
            self.assertIn("atómicas", data["error"])
        finally:
            conn.close()


class JobsApiTests(WebTestBase):
    def _run_job(self, action, ids):
        status, resp = self.api("POST", "/api/jobs", {"action": action, "ids": ids})
        self.assertEqual(status, 202, resp)
        job_id = resp["job_id"]
        self.assertEqual(resp["plan"]["action"], action)
        sse_status, events = self.sse_events(f"/api/jobs/{job_id}/events")
        self.assertEqual(sse_status, 200)
        self.assertTrue(events, "el stream SSE debe traer eventos")
        self.assertEqual(events[-1]["type"], "finished")
        return job_id, events

    def test_install_job_streams_events_and_updates_history(self):
        job_id, events = self._run_job("install", ["firefox"])
        record = events[-1]["record"]
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertTrue(events[-1]["ok"])
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "plan")
        self.assertEqual(types.count("step_started"), 2)
        self.assertEqual(types.count("step_finished"), 2)
        self.assertTrue(any(e["type"] == "log" and "fake" in e["message"] for e in events))
        self.assertEqual([(s["id"], s["ok"]) for s in record["steps"]], [("feature.flathub", True), ("firefox", True)])
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.launches[0]["frontend"], "web")
        self.assertEqual(
            self.launches[0]["payload"]["steps"],
            [{"op": OP_TWEAK_APPLY, "id": "feature.flathub"}, {"op": "app.install", "id": "firefox"}],
        )
        self.assertTrue(all(e.get("job_id") == job_id for e in events))
        log_file = record["log_file"]
        self.assertTrue(log_file and Path(log_file).read_text(encoding="utf-8").strip())

        status, state = self.api("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(state["can_undo"])
        self.assertEqual(state["history"][0]["job_id"], job_id)

    def test_install_dnf_job_streams_events(self):
        status, resp = self.api("POST", "/api/jobs", {
            "action": "install", "ids": ["firefox"], "source": "dnf",
        })
        self.assertEqual(status, 202, resp)
        self.assertEqual(resp["plan"]["source"], "dnf")
        sse_status, events = self.sse_events(f"/api/jobs/{resp['job_id']}/events")
        self.assertEqual(sse_status, 200)
        record = events[-1]["record"]
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "app.install.dnf", "id": "firefox"}])
        self.assertEqual(record["steps"][0]["op"], "app.install.dnf")

    def test_job_noop_when_nothing_to_do(self):
        probe = FakeContext(
            self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",),
            flatpak_apps={"org.mozilla.firefox": "flathub"},
        )
        self.runner = self.make_runner(probe=probe, privilege="pkexec")
        self.server.state.runner = self.runner
        status, data = self.api("POST", "/api/jobs", {"action": "install", "ids": ["firefox"]})
        self.assertEqual(status, 200)
        self.assertTrue(data["noop"])
        self.assertEqual(self.launches, [])
        status, data = self.api("POST", "/api/jobs", {"action": "install", "ids": ["no-existe"]})
        self.assertEqual(status, 400)
        self.assertEqual(data["kind"], "plan")

    def test_failed_job_still_finishes_and_releases_lock(self):
        self.fail_on = "firefox"
        job_id, events = self._run_job("install", ["firefox"])
        record = events[-1]["record"]
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_kind"], "step")
        self.assertIn("sin red", record["error"])
        self.assertFalse(events[-1]["ok"])
        self.assertEqual([(s["id"], s["ok"]) for s in record["steps"]], [("feature.flathub", True), ("firefox", False)])
        # El lock se libera: se puede planificar de nuevo y lanzar otro trabajo.
        self.assertIsNone(self.server.state.active_job)
        status, plan = self.api("POST", "/api/plan", {"action": "cleanup", "ids": []})
        self.assertEqual(status, 200)
        self.assertEqual(plan["steps"][0]["id"], "cleanup")

    def test_only_one_job_at_a_time(self):
        started = threading.Event()
        release = threading.Event()

        def slow_launcher(payload, *, frontend, interactive, env, forced, on_line):
            started.set()
            release.wait(5)
            return self.fake_launcher(payload, frontend=frontend, interactive=interactive, env=env,
                                      forced=forced, on_line=on_line)

        self.runner = self.make_runner(launcher=slow_launcher, privilege="pkexec")
        self.server.state.runner = self.runner
        status, resp = self.api("POST", "/api/jobs", {"action": "cleanup", "ids": []})
        self.assertEqual(status, 202)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(5), "el trabajo no llegó a arrancar")
        status, data = self.api("POST", "/api/jobs", {"action": "update", "ids": ["dnf"]})
        self.assertEqual(status, 409)
        self.assertEqual(data["kind"], "busy")
        release.set()
        sse_status, events = self.sse_events(f"/api/jobs/{resp['job_id']}/events")
        self.assertEqual(sse_status, 200)
        self.assertEqual(events[-1]["record"]["status"], "ok")
        self.assertEqual(len(self.launches), 1)

    def test_undo_job_via_api(self):
        probe = FakeContext(self.distro, root=False, home=self.home, rpms=("flatpak",), remotes=("flathub",))
        self.runner = self.make_runner(probe=probe, privilege="pkexec")
        self.server.state.runner = self.runner
        self.store.append_record({
            "job_id": "job1", "ts": "2026-01-01T00:00:00+00:00", "action": "apply", "ids": ["feature.flathub"],
            "status": "ok", "error": None, "error_kind": None,
            "steps": [{"op": OP_TWEAK_APPLY, "id": "feature.flathub", "ok": True}],
            "user": "alice", "frontend": "cli", "relogin": False, "reboot": False,
        })
        status, plan = self.api("POST", "/api/plan", {"action": "undo", "ids": []})
        self.assertEqual(status, 200)
        self.assertEqual(plan["ids"], ["job1"])
        self.assertEqual([s["op"] for s in plan["steps"]], [OP_TWEAK_REVERT])
        job_id, events = self._run_job("undo", [])
        record = events[-1]["record"]
        self.assertEqual(record["status"], "ok", record.get("error"))
        self.assertEqual(record["action"], "undo")
        self.assertEqual(
            self.launches[-1]["payload"]["steps"], [{"op": OP_TWEAK_REVERT, "id": "feature.flathub"}]
        )

    def test_job_events_unknown_id(self):
        status, _, _ = self.request("GET", "/api/jobs/no-existe/events")
        self.assertEqual(status, 404)

    def test_cleanup_and_update_through_api(self):
        job_id, events = self._run_job("cleanup", [])
        self.assertEqual(events[-1]["record"]["status"], "ok")
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "maintenance.cleanup", "id": "cleanup"}])
        plan_job, events2 = self._run_job("update", [])
        self.assertEqual(events2[-1]["record"]["status"], "ok")
        self.assertEqual(self.launches[-1]["payload"]["steps"], [{"op": "update.dnf", "id": "dnf"}])


class AutoShutdownTests(WebTestBase):
    auto_shutdown = True
    shutdown_grace = 0.3

    def test_server_shuts_down_after_presence_client_disconnects(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        with mock.patch("fedorautil.web.server.PRESENCE_PING", 0.05):
            conn.request("GET", "/api/events", headers={"Cookie": self.cookie})
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.readline().strip(), b": conectado")
            self.assertEqual(self.server.state.sse_clients, 1)
            time.sleep(0.2)
            self.assertTrue(self.server._thread.is_alive(), "con la pestaña abierta el servidor sigue vivo")
            resp.close()
            conn.close()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and self.server._thread.is_alive():
                time.sleep(0.05)
            self.assertFalse(self.server._thread.is_alive(), "el servidor debe apagarse tras cerrar la pestaña")
            self.assertTrue(self.server.state.stop_event.is_set())


if __name__ == "__main__":
    unittest.main()
