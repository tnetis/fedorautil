"""Carga y validación del catálogo de aplicaciones y presets (TOML)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import CatalogError

DEFAULT_CATALOG_DIR = Path(__file__).resolve().parent.parent / "catalog"

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
DNF_PACKAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,99}$")
APP_SOURCES = ("dnf", "flatpak", "copr")
# DNF alternativo solo desde Fedora oficial (sin repo extra) o RPM Fusion.
TRUSTED_DNF_REQUIRES = {"feature.rpmfusion-free", "feature.rpmfusion-nonfree"}
APP_CATEGORIES = ("internet", "multimedia", "graphics", "office", "development", "gaming", "system", "utilities")
CATEGORY_LABELS = {
    "internet": "Internet",
    "multimedia": "Multimedia",
    "graphics": "Gráficos",
    "office": "Oficina",
    "development": "Desarrollo",
    "gaming": "Gaming",
    "system": "Sistema",
    "utilities": "Utilidades",
}
CATEGORY_ORDER = {name: i for i, name in enumerate(APP_CATEGORIES)}


@dataclass(frozen=True)
class App:
    id: str
    name: str
    summary: str
    category: str
    source: str
    package: str
    requires: tuple[str, ...] = ()
    desktops: tuple[str, ...] = ()
    copr: str = ""
    risk: str = "low"
    dnf_package: str = ""
    dnf_requires: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["requires"] = list(self.requires)
        data["desktops"] = list(self.desktops)
        data["dnf_requires"] = list(self.dnf_requires)
        return data


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    summary: str
    apps: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    tweaks: tuple[str, ...] = ()
    tweaks_by_desktop: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def tweak_ids_for(self, desktop: str) -> list[str]:
        """Features + tweaks generales + tweaks del escritorio detectado."""
        result: list[str] = []
        for tid in (*self.features, *self.tweaks, *self.tweaks_by_desktop.get(desktop, ())):
            if tid not in result:
                result.append(tid)
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "apps": list(self.apps),
            "features": list(self.features),
            "tweaks": list(self.tweaks),
            "tweaks_by_desktop": {k: list(v) for k, v in self.tweaks_by_desktop.items()},
        }


@dataclass
class Catalog:
    apps: dict[str, App] = field(default_factory=dict)
    presets: dict[str, Preset] = field(default_factory=dict)

    def sorted_apps(self) -> list[App]:
        return sorted(self.apps.values(), key=lambda a: (CATEGORY_ORDER.get(a.category, 99), a.name.lower()))


def _expect_str(entry: dict[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{where}: falta el campo de texto «{key}».")
    return value.strip()


def _str_tuple(entry: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise CatalogError(f"{where}: «{key}» debe ser una lista de textos.")
    return tuple(value)


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise CatalogError(f"{path.name}: TOML inválido: {exc}") from exc
    if not isinstance(data, dict):
        raise CatalogError(f"{path.name}: estructura inválida.")
    return data


def _parse_app(entry: Any, where: str) -> App:
    if not isinstance(entry, dict):
        raise CatalogError(f"{where}: cada app debe ser una tabla.")
    app_id = _expect_str(entry, "id", where)
    if not ID_RE.match(app_id):
        raise CatalogError(f"{where}: id inválido {app_id!r}.")
    where = f"{where} ({app_id})"
    source = _expect_str(entry, "source", where)
    if source not in APP_SOURCES:
        raise CatalogError(f"{where}: source inválido {source!r}; usa {', '.join(APP_SOURCES)}.")
    category = _expect_str(entry, "category", where)
    if category not in CATEGORY_LABELS:
        raise CatalogError(f"{where}: categoría inválida {category!r}.")
    desktops = _str_tuple(entry, "desktops", where)
    for desktop in desktops:
        if desktop not in ("kde", "xfce"):
            raise CatalogError(f"{where}: escritorio inválido {desktop!r}.")
    requires = list(_str_tuple(entry, "requires", where))
    copr = str(entry.get("copr", "")).strip()
    dnf_package = str(entry.get("dnf_package", "")).strip()
    dnf_requires = list(_str_tuple(entry, "dnf_requires", where))
    if dnf_package:
        if source != "flatpak":
            raise CatalogError(f"{where}: «dnf_package» solo se permite en apps de origen flatpak.")
        if not DNF_PACKAGE_RE.fullmatch(dnf_package):
            raise CatalogError(f"{where}: dnf_package inválido {dnf_package!r}.")
    elif dnf_requires:
        raise CatalogError(f"{where}: «dnf_requires» requiere declarar «dnf_package».")
    for req in dnf_requires:
        if req not in TRUSTED_DNF_REQUIRES:
            raise CatalogError(
                f"{where}: «{req}» no es una fuente DNF confiable (solo Fedora oficial y RPM Fusion)."
            )
    if source == "flatpak" and "feature.flathub" not in requires:
        requires.append("feature.flathub")
    if source == "copr":
        if not copr:
            raise CatalogError(f"{where}: source=copr requiere el campo «copr» (owner/proyecto).")
        if "feature.dnf-plugins-core" not in requires:
            requires.append("feature.dnf-plugins-core")
    risk = str(entry.get("risk", "low"))
    if risk not in ("low", "medium", "high"):
        raise CatalogError(f"{where}: riesgo inválido {risk!r}.")
    return App(
        id=app_id,
        name=_expect_str(entry, "name", where),
        summary=_expect_str(entry, "summary", where),
        category=category,
        source=source,
        package=_expect_str(entry, "package", where),
        requires=tuple(requires),
        desktops=desktops,
        copr=copr,
        risk=risk,
        dnf_package=dnf_package,
        dnf_requires=tuple(dnf_requires),
    )


def _parse_preset(entry: dict[str, Any], where: str) -> Preset:
    preset_id = _expect_str(entry, "id", where)
    if not ID_RE.match(preset_id):
        raise CatalogError(f"{where}: id inválido {preset_id!r}.")
    where = f"{where} ({preset_id})"
    by_desktop_raw = entry.get("tweaks_by_desktop", {})
    if not isinstance(by_desktop_raw, dict):
        raise CatalogError(f"{where}: «tweaks_by_desktop» debe ser una tabla.")
    by_desktop: dict[str, tuple[str, ...]] = {}
    for desktop, values in by_desktop_raw.items():
        if desktop not in ("kde", "xfce"):
            raise CatalogError(f"{where}: escritorio inválido {desktop!r} en tweaks_by_desktop.")
        if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
            raise CatalogError(f"{where}: tweaks_by_desktop.{desktop} debe ser una lista de textos.")
        by_desktop[desktop] = tuple(values)
    return Preset(
        id=preset_id,
        name=_expect_str(entry, "name", where),
        summary=_expect_str(entry, "summary", where),
        apps=_str_tuple(entry, "apps", where),
        features=_str_tuple(entry, "features", where),
        tweaks=_str_tuple(entry, "tweaks", where),
        tweaks_by_desktop=by_desktop,
    )


def load_catalog(catalog_dir: Path | str | None = None, *, known_tweak_ids: Iterable[str] | None = None) -> Catalog:
    """Carga apps/*.toml y presets/*.toml y valida referencias cruzadas."""
    base = Path(catalog_dir) if catalog_dir is not None else DEFAULT_CATALOG_DIR
    if not base.is_dir():
        raise CatalogError(f"No existe el directorio del catálogo: {base}")

    catalog = Catalog()
    apps_dir = base / "apps"
    if apps_dir.is_dir():
        for path in sorted(apps_dir.glob("*.toml")):
            data = _load_toml(path)
            entries = data.get("apps", [])
            if not isinstance(entries, list):
                raise CatalogError(f"{path.name}: «apps» debe ser una lista de tablas [[apps]].")
            for i, entry in enumerate(entries):
                app = _parse_app(entry, f"{path.name}[{i}]")
                if app.id in catalog.apps:
                    raise CatalogError(f"ID de app duplicado: {app.id}")
                catalog.apps[app.id] = app

    presets_dir = base / "presets"
    if presets_dir.is_dir():
        for path in sorted(presets_dir.glob("*.toml")):
            data = _load_toml(path)
            preset = _parse_preset(data, path.name)
            if preset.id in catalog.presets:
                raise CatalogError(f"ID de preset duplicado: {preset.id}")
            catalog.presets[preset.id] = preset

    if known_tweak_ids is not None:
        validate_catalog(catalog, set(known_tweak_ids))
    return catalog


def validate_catalog(catalog: Catalog, tweak_ids: set[str]) -> None:
    """Valida que todas las referencias (requires, features, tweaks) existan."""
    for app in catalog.apps.values():
        for req in (*app.requires, *app.dnf_requires):
            if req not in tweak_ids:
                raise CatalogError(f"App «{app.id}» requiere el tweak inexistente «{req}».")
    app_ids = set(catalog.apps)
    for preset in catalog.presets.values():
        for app_id in preset.apps:
            if app_id not in app_ids:
                raise CatalogError(f"Preset «{preset.id}» referencia la app inexistente «{app_id}».")
        all_tweaks = {*preset.features, *preset.tweaks}
        for values in preset.tweaks_by_desktop.values():
            all_tweaks.update(values)
        for tid in all_tweaks:
            if tid not in tweak_ids:
                raise CatalogError(f"Preset «{preset.id}» referencia el tweak inexistente «{tid}».")
        for feature in preset.features:
            if not feature.startswith("feature."):
                raise CatalogError(f"Preset «{preset.id}»: «{feature}» está en features pero no es un feature.")
    # Los requires de los tweaks también deben existir.
    from .tweak import get_tweaks

    tweaks = get_tweaks()
    for tid in tweak_ids:
        cls = tweaks.get(tid)
        if cls is not None:
            for req in cls.meta.requires:
                if req not in tweak_ids:
                    raise CatalogError(f"Tweak «{tid}» requiere el tweak inexistente «{req}».")
    for app in catalog.apps.values():
        for req in (*app.requires, *app.dnf_requires):
            if req in tweak_ids and tweaks.get(req) is not None and tweaks[req].meta.section != "features":
                raise CatalogError(f"App «{app.id}» requiere «{req}», que no es un feature.")
