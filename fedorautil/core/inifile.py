"""Edición mínima de archivos INI preservando el resto del contenido.

Se usa para /etc/dnf/dnf.conf y archivos similares donde no queremos que un
parser reescriba comentarios, orden de claves ni líneas desconocidas.
"""

from __future__ import annotations

import re

_SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")


def _find_section(lines: list[str], section: str) -> tuple[int | None, int | None]:
    start: int | None = None
    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line)
        if not m:
            continue
        if start is not None:
            return start, i
        if m.group("name").strip() == section:
            start = i
    if start is not None:
        return start, len(lines)
    return None, None


def _key_re(key: str) -> re.Pattern[str]:
    return re.compile(r"^\s*" + re.escape(key) + r"\s*=")


def ini_get(text: str, section: str, key: str, default: str | None = None) -> str | None:
    lines = text.splitlines()
    start, end = _find_section(lines, section)
    if start is None or end is None:
        return default
    pattern = _key_re(key)
    for line in lines[start + 1 : end]:
        if pattern.match(line):
            return line.split("=", 1)[1].strip()
    return default


def ini_set(text: str, section: str, key: str, value: str) -> str:
    lines = text.splitlines()
    start, end = _find_section(lines, section)
    if start is None or end is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.append(f"{key}={value}")
        return "\n".join(lines) + "\n"

    pattern = _key_re(key)
    for i in range(start + 1, end):
        if pattern.match(lines[i]):
            lines[i] = f"{key}={value}"
            return "\n".join(lines) + "\n"

    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, f"{key}={value}")
    return "\n".join(lines) + "\n"


def ini_remove(text: str, section: str, key: str) -> str:
    lines = text.splitlines()
    start, end = _find_section(lines, section)
    if start is None or end is None:
        return text
    pattern = _key_re(key)
    kept = [line for i, line in enumerate(lines) if not (start < i < end and pattern.match(line))]
    result = "\n".join(kept)
    return result + "\n" if text.endswith("\n") else result
