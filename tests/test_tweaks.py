import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fedorautil.core.errors import TweakError
from fedorautil.core.tweak import Tweak, get_tweaks, tweak
from fedorautil.tweaks import common
from fedorautil.tweaks.features import (
    FLATHUB_URL,
    Codecs,
    DnfPlugins,
    Flathub,
    RpmFusionFree,
    RpmFusionNonfree,
    Virtualization,
)
from fedorautil.tweaks.kde import KdeBaloo, KdeKwinEffects, KdeSplash
from fedorautil.tweaks.xfce import XfceCompositing, XfceDarkTheme, XfceScreensaverLock
from tests.fakes import FakeContext, make_distro


class TweakMetadataTests(unittest.TestCase):
    def test_rejects_duplicate_id(self):
        with self.assertRaises(ValueError):
            @tweak(id="dnf.parallel", title="Duplicado", summary="x")
            class _Dup(Tweak):
                pass

    def test_rejects_invalid_feature_metadata(self):
        with self.assertRaises(ValueError):
            @tweak(id="feature.prueba", section="features", root=False, title="x", summary="x")
            class _NoRoot(Tweak):
                pass
        with self.assertRaises(ValueError):
            @tweak(id="prueba.feature", section="features", root=True, title="x", summary="x")
            class _BadPrefix(Tweak):
                pass


class CommonTweaksTests(unittest.TestCase):
    def test_dnf_parallel_roundtrip_preserves_conf(self):
        with tempfile.TemporaryDirectory() as td:
            conf = Path(td) / "dnf.conf"
            conf.write_text("[main]\ngpgcheck=True\n# nota\ninstallonly_limit=3\n", encoding="utf-8")
            with mock.patch.object(common, "DNF_CONF", str(conf)):
                tweak = common.DnfParallel()
                ctx = FakeContext()
                self.assertFalse(tweak.detect(ctx))
                tweak.apply(ctx)
                self.assertTrue(tweak.detect(ctx))
                text = conf.read_text(encoding="utf-8")
                self.assertIn("max_parallel_downloads=10", text)
                self.assertIn("# nota", text)
                self.assertIn("gpgcheck=True", text)
                tweak.revert(ctx)
                self.assertFalse(tweak.detect(ctx))
                self.assertIn("max_parallel_downloads=3", conf.read_text(encoding="utf-8"))

    def test_dnf_weak_deps(self):
        with tempfile.TemporaryDirectory() as td:
            conf = Path(td) / "dnf.conf"
            conf.write_text("[main]\ngpgcheck=True\n", encoding="utf-8")
            with mock.patch.object(common, "DNF_CONF", str(conf)):
                tweak = common.DnfWeakDeps()
                ctx = FakeContext()
                self.assertFalse(tweak.detect(ctx))
                tweak.apply(ctx)
                self.assertTrue(tweak.detect(ctx))
                self.assertIn("install_weak_deps=False", conf.read_text(encoding="utf-8"))
                tweak.revert(ctx)
                self.assertFalse(tweak.detect(ctx))

    def test_systemd_wait_online(self):
        tweak = common.SystemdWaitOnline()
        ctx = FakeContext()
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertTrue(tweak.detect(ctx))
        self.assertIn(["systemctl", "disable", "NetworkManager-wait-online.service"], ctx.calls)
        tweak.revert(ctx)
        self.assertFalse(tweak.detect(ctx))
        self.assertIn(["systemctl", "enable", "NetworkManager-wait-online.service"], ctx.calls)

    def test_journald_limit_with_backup(self):
        with tempfile.TemporaryDirectory() as td:
            dropin = Path(td) / "90-fedorautil-limits.conf"
            with mock.patch.object(common, "JOURNALD_DROPIN", str(dropin)):
                tweak = common.JournaldLimit()
                ctx = FakeContext()
                self.assertFalse(tweak.detect(ctx))
                tweak.apply(ctx)
                self.assertTrue(tweak.detect(ctx))
                self.assertIn("SystemMaxUse=200M", dropin.read_text(encoding="utf-8"))
                self.assertEqual(len(ctx.calls_starting("systemctl", "restart", "systemd-journald")), 1)
                tweak.revert(ctx)
                self.assertFalse(dropin.exists())
                self.assertFalse(tweak.detect(ctx))
                self.assertEqual(len(ctx.calls_starting("systemctl", "restart", "systemd-journald")), 2)


class KdeTweaksTests(unittest.TestCase):
    def test_metadata_only_for_kde(self):
        for cls in (KdeBaloo, KdeKwinEffects, KdeSplash):
            self.assertEqual(cls.meta.desktops, ("kde",))
            self.assertFalse(cls.meta.root)
            self.assertIn("desktop", cls.meta.impact)

    def test_baloo(self):
        tweak = KdeBaloo()
        ctx = FakeContext()
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertEqual(ctx.kde[("baloofilerc", "Basic Settings", "Indexing-Enabled")], "false")
        self.assertTrue(tweak.detect(ctx))
        self.assertTrue(ctx.has_call("/usr/bin/balooctl6", "disable"))
        tweak.revert(ctx)
        self.assertFalse(tweak.detect(ctx))
        self.assertTrue(ctx.has_call("/usr/bin/balooctl6", "enable"))

    def test_kwin_effects_reloads_kwin(self):
        tweak = KdeKwinEffects()
        ctx = FakeContext()
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertEqual(ctx.kde[("kwinrc", "Plugins", "blurEnabled")], "false")
        self.assertEqual(ctx.kde[("kwinrc", "Plugins", "kwin4_effect_translucencyEnabled")], "false")
        self.assertTrue(tweak.detect(ctx))
        self.assertEqual(len(ctx.calls_starting("dbus-send")), 1)
        self.assertIn("org.kde.KWin.reconfigure", ctx.calls_starting("dbus-send")[0])
        tweak.revert(ctx)
        self.assertFalse(tweak.detect(ctx))
        self.assertEqual(len(ctx.calls_starting("dbus-send")), 2)

    def test_splash(self):
        tweak = KdeSplash()
        ctx = FakeContext()
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertEqual(ctx.kde[("ksplashrc", "KSplash", "Engine")], "none")
        self.assertTrue(tweak.detect(ctx))
        tweak.revert(ctx)
        self.assertEqual(ctx.kde[("ksplashrc", "KSplash", "Engine")], "KSplashQML")
        self.assertFalse(tweak.detect(ctx))

    def test_missing_kde_tools_message(self):
        ctx = FakeContext(tools=())
        with self.assertRaises(TweakError):
            KdeBaloo().detect(ctx)


class XfceTweaksTests(unittest.TestCase):
    def test_compositing_creates_missing_property(self):
        tweak = XfceCompositing()
        ctx = FakeContext()
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertEqual(ctx.xfconf[("xfwm4", "/general/use_compositing")], "false")
        self.assertTrue(tweak.detect(ctx))
        set_calls = [c for c in ctx.calls if c[0] == "xfconf-query" and "-s" in c]
        self.assertIn("-n", set_calls[1], "debe reintentar con -n si la propiedad no existe")
        tweak.revert(ctx)
        self.assertEqual(ctx.xfconf[("xfwm4", "/general/use_compositing")], "true")
        self.assertFalse(tweak.detect(ctx))

    def test_screensaver_lock(self):
        tweak = XfceScreensaverLock()
        ctx = FakeContext(xfconf={("xfce4-screensaver", "/lock/enabled"): "true"})
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertTrue(tweak.detect(ctx))
        tweak.revert(ctx)
        self.assertEqual(ctx.xfconf[("xfce4-screensaver", "/lock/enabled")], "true")

    def test_dark_theme(self):
        tweak = XfceDarkTheme()
        ctx = FakeContext(xfconf={("xsettings", "/Net/ThemeName"): "Adwaita"})
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertEqual(ctx.xfconf[("xsettings", "/Net/ThemeName")], "Adwaita-dark")
        self.assertTrue(tweak.detect(ctx))
        tweak.revert(ctx)
        self.assertEqual(ctx.xfconf[("xsettings", "/Net/ThemeName")], "Adwaita")


class FeatureTweaksTests(unittest.TestCase):
    def test_rpmfusion_free_and_nonfree(self):
        for cls, kind in ((RpmFusionFree, "free"), (RpmFusionNonfree, "nonfree")):
            tweak = cls()
            ctx = FakeContext(distro=make_distro(version="44"))
            self.assertFalse(tweak.detect(ctx))
            tweak.apply(ctx)
            expected = f"https://mirrors.rpmfusion.org/{kind}/fedora/rpmfusion-{kind}-release-44.noarch.rpm"
            installs = ctx.calls_starting("dnf5", "install", "-y")
            self.assertEqual(installs, [["dnf5", "install", "-y", expected]])
            ctx2 = FakeContext(rpms=(f"rpmfusion-{kind}-release",))
            self.assertTrue(tweak.detect(ctx2))
            tweak.revert(ctx)
            self.assertTrue(ctx.has_call("dnf5", "remove", "-y", f"rpmfusion-{kind}-release"))

    def test_rpmfusion_requires_numeric_version(self):
        tweak = RpmFusionFree()
        ctx = FakeContext(distro=make_distro(version="rawhide"))
        with self.assertRaises(TweakError):
            tweak.apply(ctx)

    def test_dnf_plugins_package_depends_on_dnf_version(self):
        for dnf, package in (("dnf5", "dnf5-plugins"), ("dnf", "dnf-plugins-core")):
            tweak = DnfPlugins()
            ctx = FakeContext(distro=make_distro(dnf=dnf))
            tweak.apply(ctx)
            self.assertIn([dnf, "install", "-y", package], ctx.calls)
            self.assertFalse(tweak.detect(ctx))
            ctx2 = FakeContext(distro=make_distro(dnf=dnf), rpms=(package,))
            self.assertTrue(tweak.detect(ctx2))

    def test_flathub_installs_flatpak_adds_remote_and_reverts_safely(self):
        tweak = Flathub()
        ctx = FakeContext(rpms=())
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertIn(["dnf5", "install", "-y", "flatpak"], ctx.calls)
        self.assertIn(["flatpak", "remote-add", "--if-not-exists", "flathub", FLATHUB_URL], ctx.calls)
        self.assertIn("flathub", ctx.remotes)
        ok = FakeContext(rpms=("flatpak",), remotes=("flathub",))
        self.assertTrue(tweak.detect(ok))
        tweak.revert(ok)
        self.assertNotIn("flathub", ok.remotes)
        self.assertTrue(ok.has_call("flatpak", "remote-delete", "flathub"))

        ctx2 = FakeContext(rpms=("flatpak",), remotes=("flathub",), flatpak_apps={"org.x.App": "flathub"})
        with self.assertRaises(TweakError) as cm:
            tweak.revert(ctx2)
        self.assertIn("org.x.App", str(cm.exception))
        self.assertNotIn("flathub", [c[-1] for c in ctx2.calls if c[:2] == ["flatpak", "remote-delete"]])

    def test_codecs_swaps_or_installs_and_cannot_revert(self):
        tweak = Codecs()
        self.assertFalse(tweak.meta.revertible)
        self.assertEqual(set(tweak.meta.requires), {"feature.rpmfusion-free", "feature.rpmfusion-nonfree"})
        with self.assertRaises(TweakError):
            tweak.revert(FakeContext())

        ctx = FakeContext(rpms=("ffmpeg-free",))
        tweak.apply(ctx)
        self.assertIn(["dnf5", "swap", "-y", "ffmpeg-free", "ffmpeg", "--allowerasing"], ctx.calls)
        self.assertIn(
            ["dnf5", "install", "-y", "--allowerasing", "gstreamer1-plugins-bad-freeworld", "gstreamer1-plugins-ugly"],
            ctx.calls,
        )
        self.assertFalse(tweak.detect(ctx))
        ready = FakeContext(rpms=("ffmpeg", "gstreamer1-plugins-bad-freeworld", "gstreamer1-plugins-ugly"))
        self.assertTrue(tweak.detect(ready))

        ctx2 = FakeContext(rpms=())
        tweak.apply(ctx2)
        self.assertIn(["dnf5", "install", "-y", "--allowerasing", "ffmpeg"], ctx2.calls)
        self.assertFalse(any("swap" in call for call in ctx2.calls))

    def test_virtualization(self):
        tweak = Virtualization()
        ctx = FakeContext(rpms=(), groups=())
        self.assertFalse(tweak.detect(ctx))
        tweak.apply(ctx)
        self.assertIn(["dnf5", "install", "-y", "@virtualization"], ctx.calls)
        self.assertIn(["systemctl", "enable", "--now", "libvirtd.service"], ctx.calls)
        self.assertIn(["usermod", "-aG", "libvirt,kvm", "alice"], ctx.calls)
        self.assertFalse(tweak.detect(ctx), "aún faltan los paquetes en la simulación")
        ctx.set_rpms("libvirt-client", "virt-manager")
        self.assertTrue(tweak.detect(ctx))
        self.assertTrue(tweak.meta.relogin)
        self.assertFalse(tweak.meta.revertible)

    def test_registry_has_all_expected_ids(self):
        ids = set(get_tweaks())
        self.assertTrue(
            {
                "dnf.parallel",
                "journald.limit",
                "kde.baloo",
                "xfce.dark-theme",
                "feature.flathub",
                "feature.codecs",
            }.issubset(ids)
        )


if __name__ == "__main__":
    unittest.main()
