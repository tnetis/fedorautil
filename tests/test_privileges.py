import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fedorautil.core import privileges
from fedorautil.core.errors import PrivilegeError


def which_from(*names):
    return lambda name: f"/usr/bin/{name}" if name in names else None


class ResolveModeTests(unittest.TestCase):
    def test_web_prefers_pkexec_with_display_and_sudo_without_it(self):
        self.assertEqual(privileges.resolve_mode("web", env={}, which=which_from("pkexec")), "pkexec")
        self.assertEqual(
            privileges.resolve_mode("web", env={"DISPLAY": ":0"}, which=which_from("pkexec", "sudo")),
            "pkexec",
        )
        self.assertEqual(
            privileges.resolve_mode("web", env={}, which=which_from("pkexec", "sudo")), "sudo"
        )
        self.assertEqual(
            privileges.resolve_mode(
                "web", env={"DISPLAY": "localhost:10.0", "SSH_CONNECTION": "1 2 3 4"},
                which=which_from("pkexec", "sudo"),
            ),
            "sudo",
        )

    def test_terminal_prefers_sudo_without_display(self):
        self.assertEqual(
            privileges.resolve_mode("cli", env={}, which=which_from("pkexec", "sudo")), "sudo"
        )

    def test_terminal_desktop_uses_pkexec(self):
        env = {"DISPLAY": ":0"}
        self.assertEqual(
            privileges.resolve_mode("tui", env=env, which=which_from("pkexec", "sudo")), "pkexec"
        )

    def test_terminal_over_ssh_prefers_sudo_even_with_display(self):
        env = {"DISPLAY": "localhost:10.0", "SSH_CONNECTION": "1 2 3 4"}
        self.assertEqual(
            privileges.resolve_mode("tui", env=env, which=which_from("pkexec", "sudo")), "sudo"
        )

    def test_wayland_display_counts(self):
        env = {"WAYLAND_DISPLAY": "wayland-0"}
        self.assertEqual(
            privileges.resolve_mode("cli", env=env, which=which_from("pkexec", "sudo")), "pkexec"
        )

    def test_forced_and_env_override(self):
        self.assertEqual(privileges.resolve_mode("cli", env={"FEDORAUTIL_PRIVILEGE": "sudo"}), "sudo")
        self.assertEqual(
            privileges.resolve_mode("web", env={}, which=which_from("sudo"), forced="sudo"), "sudo"
        )
        with self.assertRaises(PrivilegeError):
            privileges.resolve_mode("cli", env={"FEDORAUTIL_PRIVILEGE": "doas"})

    def test_no_tools_raises(self):
        with self.assertRaises(PrivilegeError):
            privileges.resolve_mode("cli", env={}, which=which_from())

    def test_sudo_fallback_when_only_sudo(self):
        self.assertEqual(privileges.resolve_mode("web", env={}, which=which_from("sudo")), "sudo")


class HelperCommandTests(unittest.TestCase):
    def test_override(self):
        cmd = privileges.helper_command({"FEDORAUTIL_HELPER": "/opt/bin/mi-helper --debug"})
        self.assertEqual(cmd, ["/opt/bin/mi-helper", "--debug"])

    def test_installed_helper(self):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "fedorautil-helper"
            fake.write_text("#!/bin/sh\n", encoding="utf-8")
            with mock.patch.object(privileges, "INSTALLED_HELPER", fake):
                self.assertEqual(privileges.helper_command({}), [str(fake)])

    def test_source_tree_fallback_uses_pythonpath(self):
        with mock.patch.object(privileges, "INSTALLED_HELPER", Path("/nonexistent-helper")):
            cmd = privileges.helper_command({})
        self.assertEqual(cmd[0], "env")
        self.assertTrue(cmd[1].startswith("PYTHONPATH="))
        root = Path(cmd[1].split("=", 1)[1])
        self.assertTrue((root / "fedorautil" / "helper.py").exists())
        self.assertEqual(cmd[2:], [sys.executable, "-P", "-m", "fedorautil.helper"])


class HelperArgvTests(unittest.TestCase):
    def test_pkexec(self):
        argv, mode = privileges.helper_argv(
            "web", env={"FEDORAUTIL_HELPER": "/usr/libexec/fedorautil-helper"},
            which=which_from("pkexec"),
        )
        self.assertEqual((argv, mode), (["pkexec", "/usr/libexec/fedorautil-helper"], "pkexec"))

    def test_sudo_interactive_and_noninteractive(self):
        env = {"FEDORAUTIL_HELPER": "/usr/libexec/fedorautil-helper"}
        argv, mode = privileges.helper_argv("cli", env=env, which=which_from("sudo"), forced="sudo")
        self.assertEqual((argv, mode), (["sudo", "--", "/usr/libexec/fedorautil-helper"], "sudo"))
        argv2, _ = privileges.helper_argv(
            "tui", env=env, which=which_from("sudo"), forced="sudo", interactive=False
        )
        self.assertEqual(argv2, ["sudo", "-n", "--", "/usr/libexec/fedorautil-helper"])

    def test_missing_binary(self):
        with self.assertRaises(PrivilegeError):
            privileges.helper_argv("web", env={}, which=which_from())


@unittest.skipIf(os.name != "posix", "requiere /bin/sh")
class LaunchHelperTests(unittest.TestCase):
    def _script(self, path: Path, content: str) -> Path:
        path.write_text(content, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return path

    def test_launch_helper_with_fake_sudo_and_helper(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            self._script(
                bindir / "sudo",
                '#!/bin/sh\nwhile [ "$#" -gt 0 ]; do case "$1" in -n|--) shift ;; *) break ;; esac; done\nexec "$@"\n',
            )
            fake_helper = self._script(
                tmp / "fake-helper.sh",
                '#!/bin/sh\npayload=$(cat)\n'
                'printf \'{"type":"log","message":"helper-ok"}\\n\'\n'
                'printf \'{"type":"done","ok":true,"error":null}\\n\'\n',
            )
            env = dict(os.environ)
            env["PATH"] = f"{bindir}:{env.get('PATH', '/usr/bin:/bin')}"
            env["FEDORAUTIL_HELPER"] = str(fake_helper)
            env.pop("FEDORAUTIL_PRIVILEGE", None)
            lines = []
            rc, mode = privileges.launch_helper(
                {"version": 1, "job_id": "j", "user": "alice", "steps": []},
                frontend="cli",
                env=env,
                forced="sudo",
                on_line=lines.append,
            )
            self.assertEqual((rc, mode), (0, "sudo"))
            self.assertEqual(lines, ['{"type":"log","message":"helper-ok"}', '{"type":"done","ok":true,"error":null}'])

            # El payload debe llegar por stdin al helper.
            echo_helper = self._script(
                tmp / "echo-helper.sh",
                '#!/bin/sh\ncat\n',
            )
            env["FEDORAUTIL_HELPER"] = str(echo_helper)
            lines2 = []
            rc2, _ = privileges.launch_helper(
                {"version": 1, "job_id": "j2", "user": "alice", "steps": [{"op": "update.dnf", "id": "dnf"}]},
                frontend="cli",
                env=env,
                forced="sudo",
                on_line=lines2.append,
            )
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads("".join(lines2))["job_id"], "j2")


if __name__ == "__main__":
    unittest.main()
