"""Historial de trabajos y copias de seguridad de archivos modificados."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Mapping

SYSTEM_DATA_DIR = Path("/var/lib/fedorautil")


def _copy_file(src: Path, dest: Path) -> None:
    """Copia un archivo de respaldo con permisos de solo propietario."""
    try:
        with src.open("rb") as source:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as target:
                shutil.copyfileobj(source, target)
        shutil.copystat(src, dest)
    finally:
        if dest.exists():
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass


def user_dirs(env: Mapping[str, str] | None = None) -> tuple[Path, Path]:
    """Devuelve (state_dir, data_dir) del usuario según XDG."""
    env = os.environ if env is None else env
    home = Path(env.get("HOME") or Path.home())
    state = Path(env.get("XDG_STATE_HOME") or home / ".local" / "state") / "fedorautil"
    data = Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / "fedorautil"
    return state, data


class Backup:
    """Copia de archivos antes de modificarlos, con manifiesto JSON."""

    def __init__(self, base_dir: Path, job_id: str):
        if not job_id or job_id in (".", "..") or "/" in job_id or "\\" in job_id:
            raise ValueError("job_id inválido para el backup")
        self.job_id = job_id
        self.dir = Path(base_dir) / "backups" / job_id
        self.files_dir = self.dir / "files"
        self.manifest_path = self.dir / "manifest.json"
        self.entries: dict[str, str] = {}
        if self.manifest_path.exists():
            try:
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                files = data.get("files", {}) if isinstance(data, dict) else {}
                if isinstance(files, dict):
                    self.entries = {str(k): str(v) for k, v in files.items() if isinstance(v, str)}
            except (OSError, ValueError):
                self.entries = {}

    def _ensure_dirs(self) -> None:
        # Las copias pueden contener configuración sensible: solo el propietario,
        # y antes de copiar nada (no después).
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.files_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for directory in (self.dir, self.files_dir):
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass

    def backup(self, path: Path) -> Path | None:
        """Copia path si existe y aún no estaba respaldado. Devuelve el destino."""
        path = Path(path)
        key = str(path)
        if key in self.entries:
            return self.files_dir / self.entries[key]
        if not path.exists() or not path.is_file():
            return None
        rel = key.lstrip("/")
        self._ensure_dirs()
        dest = self.files_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        current = dest.parent
        while current != self.files_dir and self.files_dir in current.parents:
            try:
                os.chmod(current, 0o700)
            except OSError:
                pass
            current = current.parent
        _copy_file(path, dest)
        self.entries[key] = rel
        self._save()
        return dest

    def _save(self) -> None:
        self._ensure_dirs()
        payload = {
            "job_id": self.job_id,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "files": self.entries,
        }
        self.manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(self.manifest_path, 0o600)
        except OSError:
            pass


class StateStore:
    """Historial JSONL; cada línea es un JobRecord."""

    def __init__(self, state_dir: Path, data_dir: Path):
        self.state_dir = Path(state_dir)
        self.data_dir = Path(data_dir)
        self.history_path = self.state_dir / "history.jsonl"
        self._lock = threading.Lock()

    def new_backup(self, job_id: str) -> Backup:
        return Backup(self.data_dir, job_id)

    def append_record(self, record: dict[str, Any]) -> None:
        with self._lock:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with self.history_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        """Registros más recientes primero."""
        with self._lock:
            if not self.history_path.exists():
                return []
            records: list[dict[str, Any]] = []
            try:
                for line in self.history_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(item, dict):
                        records.append(item)
            except OSError:
                return []
        records.reverse()
        if limit is not None and limit < 0:
            return []
        return records[:limit] if limit else records


def user_store(env: Mapping[str, str] | None = None) -> StateStore:
    state, data = user_dirs(env)
    return StateStore(state, data)


def system_store() -> StateStore:
    return StateStore(SYSTEM_DATA_DIR, SYSTEM_DATA_DIR)
