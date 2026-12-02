"""`yamcps connectors install` and `uninstall` through pip, without running pip."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from typing import Any
from unittest.mock import patch

from yamcps.cli import main
from yamcps.plugin_manager import (
    PluginManagerError,
    install,
    plugin_requirement,
    uninstall,
)


class FakePip:
    """Record pip commands and the constraints file content."""

    def __init__(self, returncode: int = 0, error: OSError | None = None) -> None:
        self.returncode = returncode
        self.error = error
        self.commands: list[list[str]] = []
        self.constraints: list[str] = []

    def __call__(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if "--constraint" in command:
            path = command[command.index("--constraint") + 1]
            self.constraints.append(Path(path).read_text(encoding="utf-8"))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(command, self.returncode)


class RequirementTests(unittest.TestCase):
    def test_accepted_names(self) -> None:
        cases = {
            "arr": ("yamcps-arr", "yamcps-arr"),
            "yamcps-arr": ("yamcps-arr", "yamcps-arr"),
            "Yamcps_Arr": ("yamcps-arr", "yamcps-arr"),
            "my-api": ("yamcps-my-api", "yamcps-my-api"),
            "arr>=0.3": ("yamcps-arr", "yamcps-arr>=0.3"),
            "arr >=0.3, <0.4": ("yamcps-arr", "yamcps-arr>=0.3,<0.4"),
            "arr==1.0.*": ("yamcps-arr", "yamcps-arr==1.0.*"),
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(plugin_requirement(name), expected)

    def test_refused_names(self) -> None:
        for name in ("./evil", "-e .", "--index-url=x", "arr @ https://x", "arr; rm", "", "arr[x]"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(PluginManagerError, "invalid plugin name"):
                    plugin_requirement(name)
        with self.assertRaisesRegex(PluginManagerError, "yamcps itself"):
            plugin_requirement("yamcps")


class InstallTests(unittest.TestCase):
    def test_pins_running_yamcps_and_reports_loaded_connectors(self) -> None:
        pip = FakePip()
        with (
            patch("yamcps.plugin_manager.version", return_value="0.5.0"),
            patch("yamcps.plugin_manager.discover", return_value={"demo": object()}),
        ):
            loaded = install(["demo", "other>=1"], upgrade=True, runner=pip)
        self.assertEqual(loaded, ["demo"])
        command = pip.commands[0]
        self.assertEqual(command[:4], [sys.executable, "-m", "pip", "install"])
        self.assertEqual(command[4:7], ["--upgrade", "yamcps-demo", "yamcps-other>=1"])
        self.assertEqual(pip.constraints, ["yamcps==0.5.0\n"])
        self.assertFalse(Path(command[-1]).exists())

    def test_without_installed_yamcps_metadata(self) -> None:
        for missing in (PackageNotFoundError("yamcps"), None):
            with self.subTest(missing=missing):
                self.check_without_version(missing)

    def check_without_version(self, missing: Exception | None) -> None:
        pip = FakePip()
        found = {"side_effect": missing} if missing else {"return_value": None}
        with (
            patch("yamcps.plugin_manager.version", **found),
            patch("yamcps.plugin_manager.discover", return_value={}),
        ):
            self.assertEqual(install(["demo"], runner=pip), [])
        self.assertEqual(pip.commands[0][3:], ["install", "yamcps-demo"])

    def test_pip_failures(self) -> None:
        for pip, message in (
            (FakePip(returncode=1), "pip install failed .exit code 1.*uv pip"),
            (FakePip(error=FileNotFoundError("python")), "cannot run pip"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(PluginManagerError, message):
                    install(["demo"], runner=pip)


class UninstallTests(unittest.TestCase):
    def test_uninstalls_installed_plugins(self) -> None:
        pip = FakePip()
        self.assertEqual(uninstall(["demo"], assume_yes=True, runner=pip), ["yamcps-demo"])
        self.assertEqual(pip.commands[0][3:], ["uninstall", "--yes", "yamcps-demo"])
        uninstall(["yamcps-demo"], runner=pip)
        self.assertEqual(pip.commands[1][3:], ["uninstall", "yamcps-demo"])

    def test_refusals(self) -> None:
        pip = FakePip()
        with self.assertRaisesRegex(PluginManagerError, "not installed"):
            uninstall(["absent-plugin"], runner=pip)
        with self.assertRaisesRegex(PluginManagerError, "without version"):
            uninstall(["demo>=1"], runner=pip)
        self.assertEqual(pip.commands, [])


class PluginCommandTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> str:
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("sys.argv", ["yamcps", "--log-path", f"{directory}/y.log", *arguments]),
            patch.dict(os.environ, {"NO_COLOR": "1"}),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            main()
        return stderr.getvalue()

    def test_install_command(self) -> None:
        with patch("yamcps.cli.install_plugins", return_value=["demo"]) as run:
            errors = self.run_cli("connectors", "install", "demo", "missing", "--upgrade")
        run.assert_called_once_with(["demo", "missing"], upgrade=True)
        self.assertIn("Connector demo is installed", errors)
        self.assertIn("yamcps doctor --connector demo", errors)
        self.assertIn("expose no connector", errors)
        self.assertIn("Restart the server", errors)

    def test_uninstall_command(self) -> None:
        with patch("yamcps.cli.uninstall_plugins", return_value=["yamcps-demo"]) as run:
            errors = self.run_cli("connectors", "uninstall", "-y", "demo")
        run.assert_called_once_with(["demo"], assume_yes=True)
        self.assertIn("Uninstalled yamcps-demo", errors)

    def test_errors_exit_with_status_2(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.run_cli("connectors", "install", "./evil")
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
