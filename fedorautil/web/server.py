"""Servidor HTTP local para la interfaz web de Fedorautil.

Solo escucha en 127.0.0.1, con puerto y token aleatorios. La autenticación es
una cookie HttpOnly + SameSite=Strict que se obtiene una vez desde la URL con
?token=... y se borra de la barra de direcciones con un redirect. Los POST
exigen la cabecera X-FAU y el Host debe ser localhost/127.0.0.1 (anti DNS
rebinding). El servidor se cierra solo al cerrarse la pestaña (si no se pasa
--no-shutdown).
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..core.catalog import CATEGORY_LABELS
from ..core.errors import PlanError, UnsupportedSystem
from ..core.models import ALL_ACTIONS, APP_METHODS, DESKTOP_LABELS, new_job_id
from ..core.runner import JobRunner

STATIC_DIR = Path(__file__).resolve().parent / "static"
PRESENCE_PING = 2.0
MAX_BODY = 64 * 1024
COOKIE_NAME = "fau_session"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class JobChannel:
    """Buffer de eventos de un trabajo con condición para SSE."""

    def __init__(self, job_id: str):
        self.job_id = job_id
        self.events: list[dict[str, Any]] = []
        self.closed = False
        self.cond = threading.Condition()

    def publish(self, event: dict[str, Any]) -> None:
        with self.cond:
            self.events.append(event)
            if event.get("type") == "finished":
                self.closed = True
            self.cond.notify_all()

    def wait_events(self, index: int, timeout: float) -> tuple[list[dict[str, Any]], bool]:
        with self.cond:
            if len(self.events) <= index and not self.closed:
                self.cond.wait(timeout)
            return self.events[index:], self.closed


class AppState:
    """Estado compartido entre los hilos del servidor."""

    def __init__(
        self,
        runner: JobRunner,
        *,
        auto_shutdown: bool = True,
        shutdown_grace: float = 8.0,
        token: str | None = None,
    ):
        self.runner = runner
        self.token = token or secrets.token_urlsafe(32)
        self.auto_shutdown = auto_shutdown
        self.shutdown_grace = shutdown_grace
        self.lock = threading.Lock()
        self.jobs: dict[str, JobChannel] = {}
        self.active_job: str | None = None
        self.httpd: _HTTPServer | None = None
        self.stop_event = threading.Event()
        self.sse_clients = 0
        self.had_client = False
        self._shutdown_timer: threading.Timer | None = None

    # ------------------------------------------------------------- jobs
    def open_job(self, plan, *, job_id: str | None = None) -> tuple[str, JobChannel] | None:
        with self.lock:
            if self.active_job is not None:
                return None
            job_id = job_id or new_job_id()
            channel = JobChannel(job_id)
            self.jobs[job_id] = channel
            self.active_job = job_id
            # Conservar solo los últimos 20 canales.
            if len(self.jobs) > 20:
                for old in list(self.jobs)[:-20]:
                    if old != self.active_job:
                        self.jobs.pop(old, None)
        thread = threading.Thread(
            target=self._run_job, args=(plan, job_id, channel), name=f"fau-job-{job_id}", daemon=True
        )
        thread.start()
        return job_id, channel

    def _run_job(self, plan, job_id: str, channel: JobChannel) -> None:
        try:
            self.runner.execute(plan, emit=channel.publish, frontend="web", job_id=job_id)
        except Exception as exc:  # execute() no debería lanzar; red de seguridad
            channel.publish(
                {
                    "type": "finished",
                    "job_id": job_id,
                    "ok": False,
                    "record": {
                        "job_id": job_id,
                        "ts": "",
                        "action": plan.action,
                        "ids": list(plan.ids),
                        "status": "failed",
                        "error": str(exc) or exc.__class__.__name__,
                        "error_kind": "error",
                        "steps": [],
                        "log_file": None,
                        "relogin": False,
                        "reboot": False,
                    },
                }
            )
        finally:
            with self.lock:
                if self.active_job == job_id:
                    self.active_job = None
            # Si la pestaña se cerró mientras el trabajo seguía, apagar solo ahora.
            self._schedule_shutdown_if_idle()

    # ------------------------------------------------------- presencia/SSE
    def sse_opened(self) -> None:
        with self.lock:
            self.sse_clients += 1
            self.had_client = True
            if self._shutdown_timer is not None:
                self._shutdown_timer.cancel()
                self._shutdown_timer = None

    def sse_closed(self) -> None:
        with self.lock:
            self.sse_clients = max(0, self.sse_clients - 1)
        self._schedule_shutdown_if_idle()

    def _schedule_shutdown_if_idle(self) -> None:
        with self.lock:
            if not self.auto_shutdown or not self.had_client:
                return
            if self.sse_clients > 0 or self.active_job is not None:
                return
            if self._shutdown_timer is not None and self._shutdown_timer.is_alive():
                return
            timer = threading.Timer(self.shutdown_grace, self._maybe_shutdown)
            timer.daemon = True
            self._shutdown_timer = timer
            timer.start()

    def _maybe_shutdown(self) -> None:
        with self.lock:
            self._shutdown_timer = None
            # Nunca cerrar el servidor con un trabajo en curso (dnf a medias).
            if self.sse_clients > 0 or not self.auto_shutdown or self.active_job is not None:
                return
        self.stop_event.set()
        if self.httpd is not None:
            threading.Thread(target=self.httpd.shutdown, daemon=True).start()


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, *, app_state: AppState):
        self.app_state = app_state
        super().__init__(address, handler)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Fedorautil"
    sys_version = ""

    # ----------------------------------------------------------- utilidades
    @property
    def state(self) -> AppState:
        return self.server.app_state  # type: ignore[attr-defined]

    @property
    def port(self) -> int:
        return self.server.server_address[1]  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # silencio: la consola del usuario queda limpia

    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "").strip().lower()
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}")

    def _cookie_ok(self) -> bool:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return False
        morsel = cookie.get(COOKIE_NAME)
        return bool(morsel) and hmac.compare_digest(morsel.value, self.state.token)

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        origin = origin.strip().lower()
        return origin in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")

    def _send_json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, message: str, kind: str = "error") -> None:
        self._send_json(status, {"error": message, "kind": kind})

    def _read_json(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Content-Length inválido") from None
        if length < 0 or length > MAX_BODY:
            raise ValueError("cuerpo demasiado grande")
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("JSON inválido") from exc

    def _serve_static(self, path: str) -> None:
        entry = STATIC_FILES.get(path)
        if entry is None:
            self._error(404, "No encontrado.", "not_found")
            return
        filename, content_type = entry
        try:
            data = (STATIC_DIR / filename).read_bytes()
        except OSError:
            self._error(500, "Falta un archivo estático de la interfaz.", "server")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._error(403, "Host no permitido.", "host")
            return
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/health":
            self._send_json(200, {"ok": True})
            return

        if path == "/" and "token" in parse_qs(parsed.query):
            supplied = parse_qs(parsed.query).get("token", [""])[0]
            if not hmac.compare_digest(supplied, self.state.token):
                self._error(403, "Token inválido o caducado. Vuelve a ejecutar «fedorautil web».", "auth")
                return
            self.send_response(302)
            self.send_header(
                "Set-Cookie", f"{COOKIE_NAME}={self.state.token}; HttpOnly; SameSite=Strict; Path=/"
            )
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        if not self._cookie_ok():
            if path.startswith("/api/"):
                self._error(401, "Sesión no autenticada. Abre la URL que imprimió «fedorautil web».", "auth")
            else:
                self._error(403, "Abre la URL completa que imprimió «fedorautil web» (incluye ?token=…).", "auth")
            return

        if path in STATIC_FILES:
            self._serve_static(path)
        elif path == "/api/state":
            self._api_state()
        elif path == "/api/events":
            self._api_presence()
        elif path.startswith("/api/jobs/") and path.endswith("/events"):
            job_id = path[len("/api/jobs/") : -len("/events")]
            self._api_job_events(job_id)
        else:
            self._error(404, "No encontrado.", "not_found")

    # ----------------------------------------------------------------- POST
    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            self._error(403, "Host no permitido.", "host")
            return
        if not self._cookie_ok():
            self._error(401, "Sesión no autenticada.", "auth")
            return
        if self.headers.get("X-FAU") != "1" or not self._origin_ok():
            self._error(403, "Petición no permitida.", "csrf")
            return
        path = urlsplit(self.path).path
        try:
            body = self._read_json()
        except ValueError as exc:
            self._error(400, str(exc), "bad_request")
            return
        if not isinstance(body, dict):
            self._error(400, "El cuerpo debe ser un objeto JSON.", "bad_request")
            return
        if path == "/api/plan":
            self._api_plan(body)
        elif path == "/api/jobs":
            self._api_jobs(body)
        else:
            self._error(404, "No encontrado.", "not_found")

    # ------------------------------------------------------------ endpoints
    def _api_state(self) -> None:
        try:
            state = self.state.runner.build_state()
        except Exception as exc:  # noqa: BLE001
            self._error(500, f"No se pudo leer el estado: {exc}", "server")
            return
        state["labels"] = {"categories": CATEGORY_LABELS, "desktops": DESKTOP_LABELS}
        self._send_json(200, state)

    def _parse_request(self, body: dict[str, Any]) -> tuple[str, list[str], str]:
        action = body.get("action")
        ids = body.get("ids", [])
        source = body.get("source", "auto")
        if not isinstance(action, str) or action not in ALL_ACTIONS:
            raise ValueError(f"Acción no válida: {action!r}")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("«ids» debe ser una lista de textos.")
        if source is None:
            source = "auto"
        if not isinstance(source, str) or source not in APP_METHODS:
            raise ValueError("«source» debe ser «auto» o «dnf».")
        return action, ids, source

    def _api_plan(self, body: dict[str, Any]) -> None:
        try:
            action, ids, source = self._parse_request(body)
            plan = self.state.runner.build_plan(action, ids, source=source)
        except ValueError as exc:
            self._error(400, str(exc), "bad_request")
            return
        except UnsupportedSystem as exc:
            self._error(409, str(exc), "unsupported")
            return
        except PlanError as exc:
            self._error(400, str(exc), "plan")
            return
        self._send_json(200, plan.to_dict())

    def _api_jobs(self, body: dict[str, Any]) -> None:
        try:
            action, ids, source = self._parse_request(body)
            plan = self.state.runner.build_plan(action, ids, source=source)
        except ValueError as exc:
            self._error(400, str(exc), "bad_request")
            return
        except UnsupportedSystem as exc:
            self._error(409, str(exc), "unsupported")
            return
        except PlanError as exc:
            self._error(400, str(exc), "plan")
            return
        if plan.is_empty:
            self._send_json(200, {"noop": True, "plan": plan.to_dict()})
            return
        opened = self.state.open_job(plan)
        if opened is None:
            self._error(409, "Ya hay un trabajo en curso. Espera a que termine.", "busy")
            return
        job_id, _channel = opened
        self._send_json(202, {"job_id": job_id, "plan": plan.to_dict()})

    def _api_presence(self) -> None:
        """Stream SSE vacío que mantiene viva la página y permite auto-apagado."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.state.sse_opened()
        try:
            self.wfile.write(b": conectado\n\n")
            self.wfile.flush()
            while not self.state.stop_event.wait(PRESENCE_PING):
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.state.sse_closed()

    def _api_job_events(self, job_id: str) -> None:
        channel = self.state.jobs.get(job_id)
        if channel is None:
            self._error(404, "Trabajo no encontrado.", "not_found")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        index = 0
        try:
            while True:
                events, closed = channel.wait_events(index, timeout=1.0)
                for event in events:
                    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    index += 1
                if events:
                    self.wfile.flush()
                elif not closed:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                if closed and index >= len(channel.events):
                    break
                if self.state.stop_event.is_set():
                    break
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class WebServer:
    """Servidor web local. Uso en tests: start()/stop(); en CLI: serve_forever()."""

    def __init__(
        self,
        runner: JobRunner,
        *,
        port: int = 0,
        auto_shutdown: bool = True,
        shutdown_grace: float = 8.0,
    ):
        self.state = AppState(runner, auto_shutdown=auto_shutdown, shutdown_grace=shutdown_grace)
        self.httpd = _HTTPServer(("127.0.0.1", port), _Handler, app_state=self.state)
        self.state.httpd = self.httpd
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def url(self) -> str:
        return f"{self.origin}/?token={self.state.token}"

    def start(self) -> str:
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, name="fau-web", daemon=True
        )
        self._thread.start()
        return self.url

    def serve_forever(self) -> None:
        self.httpd.serve_forever(poll_interval=0.2)

    def stop(self) -> None:
        self.state.stop_event.set()
        with self.state.lock:
            timer = self.state._shutdown_timer
            self.state._shutdown_timer = None
        if timer is not None:
            timer.cancel()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=3)


def serve_web(
    *,
    port: int = 0,
    open_browser: bool = True,
    auto_shutdown: bool = True,
    runner: JobRunner | None = None,
) -> int:
    """Arranca el servidor web y bloquea hasta Ctrl+C o hasta cerrar la pestaña."""
    runner = runner or JobRunner()
    server = WebServer(runner, port=port, auto_shutdown=auto_shutdown)
    url = server.start()
    # flush=True es importante: si la GUI arranca el backend con stdout por
    # tubería, Python usaría buffering por bloques y la URL no llegaría nunca.
    print("Fedorautil web está listo.", flush=True)
    print(f"Abre esta URL en tu navegador:\n\n  {url}\n", flush=True)
    if auto_shutdown:
        print("El servidor se cerrará solo unos segundos después de cerrar la pestaña.", flush=True)
    print("Pulsa Ctrl+C para detenerlo ahora.", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDeteniendo Fedorautil web…")
    finally:
        server.stop()
    return 0
