import stat
import tempfile
import unittest
from pathlib import Path

from fedorautil.core import inifile
from fedorautil.core.catalog import load_catalog, validate_catalog
from fedorautil.core.context import Context
from fedorautil.core.distro import detect_distro, desktop_compatible
from fedorautil.core.errors import CatalogError, CommandError
from fedorautil.core.state import Backup, StateStore, user_dirs
from fedorautil.core.tweak import get_tweaks
from tests.fakes import make_distro


class IniFileTests(unittest.TestCase):
    BASE = "# comentario\n[main]\ngpgcheck=True\n# otra clave\nclean_requirements_on_remove=True\n\n[extra]\nfoo=bar\n"

    def test_get(self):
        self.assertEqual(inifile.ini_get(self.BASE, "main", "gpgcheck"), "True")
        self.assertEqual(inifile.ini_get(self.BASE, "extra", "foo"), "bar")
        self.assertIsNone(inifile.ini_get(self.BASE, "main", "nope"))
        self.assertEqual(inifile.ini_get(self.BASE, "nope", "x", "def"), "def")

    def test_set_existing_preserves_rest(self):
        out = inifile.ini_set(self.BASE, "main", "gpgcheck", "False")
        self.assertIn("gpgcheck=False", out)
        self.assertIn("# comentario", out)
        self.assertIn("# otra clave", out)
        self.assertIn("clean_requirements_on_remove=True", out)
        self.assertIn("[extra]\nfoo=bar", out)

    def test_set_inserts_inside_section(self):
        out = inifile.ini_set(self.BASE, "main", "max_parallel_downloads", "10")
        main_block = out.split("[extra]")[0]
        self.assertIn("max_parallel_downloads=10", main_block)
        self.assertEqual(inifile.ini_get(out, "main", "max_parallel_downloads"), "10")

    def test_set_creates_section(self):
        out = inifile.ini_set("[a]\nx=1\n", "main", "k", "v")
        self.assertEqual(inifile.ini_get(out, "main", "k"), "v")
        out2 = inifile.ini_set("", "main", "k", "v")
        self.assertEqual(out2, "[main]\nk=v\n")

    def test_remove(self):
        out = inifile.ini_remove(self.BASE, "main", "gpgcheck")
        self.assertIsNone(inifile.ini_get(out, "main", "gpgcheck"))
        self.assertEqual(inifile.ini_get(out, "extra", "foo"), "bar")
        self.assertIn("# otra clave", out)


def _os_release(tmp: Path, text: str) -> Path:
    path = tmp / "os-release"
    path.write_text(text, encoding="utf-8")
    return path


class DistroTests(unittest.TestCase):
    KDE_44 = 'NAME="Fedora Linux"\nVARIANT_ID=KDE\nVERSION_ID=44\nPRETTY_NAME="Fedora Linux 44 (KDE Plasma)"\nID=fedora\n'
    XFCE_43 = 'NAME="Fedora Linux"\nVARIANT_ID=Xfce\nVERSION_ID=43\nPRETTY_NAME="Fedora Linux 43 (Xfce)"\nID=fedora\n'

    def _detect(self, tmp, text, *, env=None, which=("dnf5", "rpm"), exists=()):
        path = _os_release(tmp, text)
        return detect_distro(
            os_release_path=path,
            env=env or {},
            which=lambda name: f"/usr/bin/{name}" if name in which else None,
            path_exists=lambda p: p in exists,
        )

    def test_fedora_kde_supported(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), self.KDE_44, which=("dnf5", "pkexec", "sudo", "flatpak"))
            self.assertTrue(d.supported)
            self.assertEqual((d.desktop, d.version_id, d.dnf), ("kde", "44", "dnf5"))
            self.assertTrue(d.has_pkexec and d.has_sudo and d.has_flatpak)

    def test_xfce_and_env_overrides_variant(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), self.XFCE_43, env={"XDG_CURRENT_DESKTOP": "KDE"})
            self.assertEqual(d.desktop, "kde")
            self.assertEqual(d.desktop_label, "KDE Plasma")
            d2 = self._detect(Path(td), self.XFCE_43, env={"XDG_CURRENT_DESKTOP": "XFCE"})
            self.assertEqual(d2.desktop, "xfce")

    def test_gnome_not_supported(self):
        text = 'ID=fedora\nVERSION_ID=44\nVARIANT_ID=Workstation\nPRETTY_NAME="Fedora Workstation 44"\n'
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), text, env={"XDG_CURRENT_DESKTOP": "GNOME"})
            self.assertFalse(d.supported)
            self.assertIn("KDE Plasma o Xfce", d.reason)

    def test_atomic_not_supported(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), self.KDE_44, exists=("/run/ostree-booted",))
            self.assertTrue(d.is_atomic)
            self.assertFalse(d.supported)
            self.assertIn("atómica", d.reason)

    def test_kinoite_variant_detected_as_atomic(self):
        text = self.KDE_44.replace("VARIANT_ID=KDE", "VARIANT_ID=Kinoite")
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), text)
            self.assertTrue(d.is_atomic)
            self.assertFalse(d.supported)

    def test_non_fedora(self):
        text = 'ID=alpine\nVERSION_ID=3.22\nPRETTY_NAME="Alpine Linux"\n'
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), text, which=("dnf5",))
            self.assertFalse(d.is_fedora)
            self.assertFalse(d.supported)
            self.assertIn("se esperaba Fedora", d.reason)

    def test_missing_dnf(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._detect(Path(td), self.KDE_44, which=("rpm",))
            self.assertFalse(d.supported)
            self.assertIn("dnf", d.reason)

    def test_missing_os_release(self):
        d = detect_distro(os_release_path="/nonexistent/os-release", env={}, which=lambda n: None, path_exists=lambda p: False)
        self.assertFalse(d.supported)

    def test_desktop_compatible(self):
        self.assertTrue(desktop_compatible((), "kde"))
        self.assertTrue(desktop_compatible(("kde",), "kde"))
        self.assertFalse(desktop_compatible(("kde",), "xfce"))


class CatalogTests(unittest.TestCase):
    def test_real_catalog_loads_and_validates(self):
        tweaks = get_tweaks()
        cat = load_catalog(known_tweak_ids=set(tweaks))
        self.assertGreaterEqual(len(cat.apps), 40)
        self.assertEqual(set(cat.presets), {"recomendado", "minimal", "gaming", "desarrollo"})
        for app in cat.apps.values():
            if app.source == "flatpak":
                self.assertIn("feature.flathub", app.requires, app.id)
        self.assertIn("feature.rpmfusion-nonfree", cat.apps["steam"].requires)
        self.assertIn("feature.rpmfusion-free", tweaks["feature.codecs"].meta.requires)
        self.assertEqual(cat.apps["firefox"].source, "flatpak")
        self.assertEqual(cat.apps["firefox"].dnf_package, "firefox")
        self.assertEqual(cat.apps["discord"].dnf_package, "")
        self.assertEqual(cat.apps["vlc"].dnf_package, "vlc")
        self.assertEqual(cat.apps["vlc"].dnf_requires, ("feature.rpmfusion-free",))
        # El preset gaming solo aplica tweaks: no instala apps ni features.
        gaming = cat.presets["gaming"]
        self.assertEqual(gaming.apps, ())
        self.assertEqual(gaming.features, ())
        self.assertIn("kde.kwin-effects", gaming.tweak_ids_for("kde"))
        self.assertIn("xfce.compositing", gaming.tweak_ids_for("xfce"))
        self.assertFalse(any(aid in gaming.tweak_ids_for("kde") for aid in ("steam", "lutris")))

    def _catalog_dir(self, tmp: Path, apps_toml: str, presets_toml: str | None = None) -> Path:
        (tmp / "apps").mkdir(parents=True, exist_ok=True)
        (tmp / "apps" / "x.toml").write_text(apps_toml, encoding="utf-8")
        if presets_toml is not None:
            (tmp / "presets").mkdir(parents=True, exist_ok=True)
            (tmp / "presets" / "p.toml").write_text(presets_toml, encoding="utf-8")
        return tmp

    APP = '[[apps]]\nid = "demo"\nname = "Demo"\nsummary = "x"\ncategory = "utilities"\nsource = "dnf"\npackage = "demo"\n'

    def test_duplicate_app_id(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._catalog_dir(Path(td), self.APP + self.APP)
            with self.assertRaises(CatalogError):
                load_catalog(d)

    def test_invalid_source(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._catalog_dir(Path(td), self.APP.replace('"dnf"', '"snap"'))
            with self.assertRaises(CatalogError):
                load_catalog(d)

    def test_missing_required_field(self):
        with tempfile.TemporaryDirectory() as td:
            d = self._catalog_dir(Path(td), self.APP.replace('package = "demo"\n', ""))
            with self.assertRaises(CatalogError):
                load_catalog(d)

    def test_validation_detects_unknown_requires_and_preset_refs(self):
        with tempfile.TemporaryDirectory() as td:
            app = self.APP.replace('package = "demo"', 'package = "demo"\nrequires = ["feature.missing"]')
            d = self._catalog_dir(Path(td), app)
            cat = load_catalog(d)
            with self.assertRaises(CatalogError):
                validate_catalog(cat, set(get_tweaks()))

        with tempfile.TemporaryDirectory() as td:
            preset = 'id = "p"\nname = "P"\nsummary = "s"\napps = ["nope"]\n'
            d = self._catalog_dir(Path(td), self.APP, preset)
            cat = load_catalog(d)
            with self.assertRaises(CatalogError):
                validate_catalog(cat, set(get_tweaks()))

    def test_preset_features_must_be_features(self):
        with tempfile.TemporaryDirectory() as td:
            preset = 'id = "p"\nname = "P"\nsummary = "s"\nfeatures = ["dnf.parallel"]\n'
            d = self._catalog_dir(Path(td), self.APP, preset)
            cat = load_catalog(d)
            with self.assertRaises(CatalogError):
                validate_catalog(cat, set(get_tweaks()))

    def test_dnf_alternatives_only_trusted_and_on_flatpak(self):
        with tempfile.TemporaryDirectory() as td:
            app = self.APP.replace('package = "demo"', 'package = "demo"\ndnf_package = "demo"')
            with self.assertRaises(CatalogError):
                load_catalog(self._catalog_dir(Path(td), app))
        flat = (
            '[[apps]]\nid = "demo"\nname = "Demo"\nsummary = "x"\ncategory = "utilities"\n'
            'source = "flatpak"\npackage = "org.demo.Demo"\ndnf_package = "demo"\n'
            'dnf_requires = ["feature.copr-insegura"]\n'
        )
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(CatalogError):
                load_catalog(self._catalog_dir(Path(td), flat))
        trusted = flat.replace("feature.copr-insegura", "feature.rpmfusion-free")
        with tempfile.TemporaryDirectory() as td:
            cat = load_catalog(self._catalog_dir(Path(td), trusted), known_tweak_ids=set(get_tweaks()))
            self.assertEqual(cat.apps["demo"].dnf_requires, ("feature.rpmfusion-free",))


class StateTests(unittest.TestCase):
    def test_user_dirs_respects_xdg(self):
        state, data = user_dirs({"HOME": "/home/ana"})
        self.assertEqual(state, Path("/home/ana/.local/state/fedorautil"))
        self.assertEqual(data, Path("/home/ana/.local/share/fedorautil"))
        state2, data2 = user_dirs({"HOME": "/home/ana", "XDG_STATE_HOME": "/s", "XDG_DATA_HOME": "/d"})
        self.assertEqual((state2, data2), (Path("/s/fedorautil"), Path("/d/fedorautil")))

    def test_backup_copies_once_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            origin = tmp / "etc" / "demo.conf"
            origin.parent.mkdir(parents=True)
            origin.write_text("v1", encoding="utf-8")
            backup = Backup(tmp / "data", "job1")
            dest = backup.backup(origin)
            self.assertIsNotNone(dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "v1")
            self.assertEqual(stat.S_IMODE(backup.dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(backup.files_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(dest.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(backup.manifest_path.stat().st_mode), 0o600)
            origin.write_text("v2", encoding="utf-8")
            dest2 = backup.backup(origin)
            self.assertEqual(dest2, dest)
            self.assertEqual(dest.read_text(encoding="utf-8"), "v1", "no debe sobrescribir el respaldo")
            manifest = backup.manifest_path.read_text(encoding="utf-8")
            self.assertIn(str(origin), manifest)
            self.assertIsNone(backup.backup(tmp / "no-existe"))
            corrupt = tmp / "data" / "backups" / "corrupto"
            corrupt.mkdir(parents=True)
            (corrupt / "manifest.json").write_text("[]", encoding="utf-8")
            self.assertEqual(Backup(tmp / "data", "corrupto").entries, {})

    def test_backup_rejects_unsafe_job_ids(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for job_id in ("", ".", "..", "a/b"):
                with self.assertRaises(ValueError):
                    Backup(tmp / "data", job_id)

    def test_history_newest_first_and_tolerates_corrupt_lines(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            store = StateStore(tmp / "state", tmp / "data")
            self.assertEqual(store.history(), [])
            store.append_record({"job_id": "a", "status": "ok"})
            with store.history_path.open("a", encoding="utf-8") as fh:
                fh.write("{no es json\n\"texto\"\n123\n\n")
            store.append_record({"job_id": "b", "status": "failed"})
            self.assertEqual([r["job_id"] for r in store.history()], ["b", "a"])
            self.assertEqual([r["job_id"] for r in store.history(limit=1)], ["b"])
            self.assertEqual(store.history(limit=-1), [])


class ContextTests(unittest.TestCase):
    def test_capture_tolera_salida_no_utf8(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = Context(make_distro(), env={"PATH": "/usr/bin:/bin", "HOME": td}, home=td)
            res = ctx.query(["/bin/sh", "-c", "printf '\\377\\376ok'"])
            self.assertEqual(res.returncode, 0)
            self.assertIn("ok", res.stdout)

    def test_check_false_devuelve_error_si_falta_el_comando(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = Context(make_distro(), env={"PATH": "/usr/bin:/bin", "HOME": td}, home=td)
            with self.assertRaises(CommandError):
                ctx.run(["comando-que-no-existe-fau"])
            res = ctx.run(["comando-que-no-existe-fau"], check=False)
            self.assertEqual(res.returncode, 127)
            self.assertIn("No se encontró", res.stderr)

    def test_write_text_es_atomico_y_conserva_modo_y_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            target = tmp / "conf.ini"
            target.write_text("viejo\n", encoding="utf-8")
            target.chmod(0o640)
            link = tmp / "link.ini"
            link.symlink_to(target)
            ctx = Context(make_distro(), env={"HOME": td}, home=td)
            ctx.write_text(link, "nuevo\n")
            self.assertTrue(link.is_symlink(), "no debe reemplazar el enlace simbólico")
            self.assertEqual(target.read_text(encoding="utf-8"), "nuevo\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
            self.assertEqual([p.name for p in tmp.iterdir() if p.name.endswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
