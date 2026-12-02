"""One-pass installation diagnostics (yamcps doctor)."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from importlib.metadata import EntryPoint, PackageNotFoundError
from pathlib import Path
from unittest.mock import patch

from yamcps.cli import main
from yamcps.configs import ConfigSpec, ConfigStore
from yamcps.connectors import ConnectorError
from yamcps.doctor import (
    Check,
    Status,
    check_bearer_token,
    check_plugins,
    check_python,
    check_rag,
    check_settings,
    diagnose,
    exit_code,
    read_vault,
)
from yamcps.http_auth import _fingerprint
from yamcps.rag import RagConfig
from yamcps.secrets import SecretSpec
from yamcps.vault import Vault

TOKEN_KEY = "YAMCPS_YAMCPS_SERVER_BEARER_TOKEN"
STRONG_TOKEN = "Zx8-kQ2_vB7nM4pL9wR3tY6uI1oA5sD0fG"
SECRET_VALUE = "s3cr3t-value-never-printed"


def dated(token, days=0):
    created = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    return {TOKEN_KEY: token, TOKEN_KEY + "_CREATED_AT": f"{created} {_fingerprint(token)}"}


def entry(name, value=None):
    return EntryPoint(name, value or f"yamcps_{name}:Connector", "yamcps.connectors")


class Plain:
    def __init__(self, identifier="plain"):
        self.id = identifier

    def register(self, server):
        pass


class WithSettings(Plain):
    def __init__(self, conditional=False):
        super().__init__("api")
        if conditional:
            self.required_secrets_for_configs = self._active

    def required_configs(self):
        return [
            ConfigSpec("url", "API URL"),
            ConfigSpec("region", "Region", default="eu"),
            ConfigSpec("mode", "Mode"),
        ]

    def configure_configs(self, configs):
        pass

    def required_secrets(self):
        return [SecretSpec("token"), SecretSpec("password")]

    def _active(self, configs):
        if configs.get("mode") is None:
            raise ValueError("mode is required")
        return [SecretSpec("token")]


class WithRag(Plain):
    def __init__(self, config):
        super().__init__("docs")
        self._config = config

    def rag_config(self):
        return self._config

    def configure_rag(self, context):
        pass


def statuses(checks):
    return [(check.subject, check.status) for check in checks]


class PythonTests(unittest.TestCase):
    def test_supported_and_unsupported_versions(self):
        self.assertEqual(check_python((3, 12, 1))[0].status, Status.OK)
        old = check_python((3, 11, 9))[0]
        self.assertEqual(old.status, Status.ERROR)
        self.assertIn("3.12", old.fix)

    def test_yamcps_version_and_missing_metadata(self):
        self.assertEqual(check_python()[1].status, Status.OK)
        with patch("yamcps.doctor.version", side_effect=PackageNotFoundError):
            self.assertEqual(check_python()[1].status, Status.WARNING)


class PluginTests(unittest.TestCase):
    def test_no_plugin_installed(self):
        checks, connectors = check_plugins([], None)
        self.assertEqual(statuses(checks), [("plugins", Status.ERROR)])
        self.assertEqual(connectors, [])

    def test_loads_each_plugin_independently(self):
        def loader(names):
            if names == ["broken"]:
                raise ConnectorError("Connector 'broken': boom")
            return [Plain(names[0])]

        checks, connectors = check_plugins([entry("ok"), entry("broken")], None, loader)
        self.assertEqual(
            statuses(checks), [("plugin broken", Status.ERROR), ("plugin ok", Status.OK)]
        )
        self.assertEqual([c.id for c in connectors], ["ok"])
        self.assertIn("boom", checks[0].detail)

    def test_duplicates_and_unknown_selection(self):
        entries = [entry("dup", "a:A"), entry("dup", "b:B"), entry("ok")]
        checks, connectors = check_plugins(
            entries, ["dup", "missing", "ok", "ok"], lambda names: [Plain(names[0])]
        )
        self.assertEqual(
            statuses(checks),
            [
                ("plugin dup", Status.ERROR),
                ("plugin missing", Status.ERROR),
                ("plugin ok", Status.OK),
            ],
        )
        self.assertEqual(checks[1].fix, "pip install yamcps-missing")
        self.assertEqual([c.id for c in connectors], ["ok"])


class SettingsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = ConfigStore(Path(directory.name) / "config.json")

    def test_configs_sources_and_missing_secrets(self):
        self.store.set("api", "url", "https://example.test")
        checks = check_settings(
            [WithSettings()],
            self.store,
            {"YAMCPS_API_TOKEN": SECRET_VALUE},
            environ={"YAMCPS_API_MODE": ""},
        )
        self.assertEqual(
            statuses(checks),
            [
                ("config api/url", Status.OK),
                ("config api/region", Status.OK),
                ("config api/mode", Status.ERROR),
                ("secret api/token", Status.OK),
                ("secret api/password", Status.ERROR),
            ],
        )
        details = [check.detail for check in checks]
        self.assertEqual(details[:2], ["set (config file)", "set (default)"])
        self.assertEqual(checks[2].fix, "yamcps configs set --connector api --name mode")
        self.assertEqual(checks[4].fix, "yamcps secrets set --connector api --name password")
        self.assertNotIn(SECRET_VALUE, repr(checks))
        self.assertNotIn("example.test", repr(checks))

    def test_environment_and_conditional_secrets(self):
        checks = check_settings(
            [WithSettings(conditional=True)],
            self.store,
            {},
            environ={"YAMCPS_API_URL": "u", "YAMCPS_API_MODE": "m"},
        )
        self.assertEqual(checks[0].detail, "set (environment)")
        self.assertEqual(statuses(checks)[-1], ("secret api/token", Status.ERROR))
        self.assertEqual(len(checks), 4)

    def test_conditional_hook_failure_is_reported(self):
        checks = check_settings([WithSettings(conditional=True)], self.store, {}, environ={})
        self.assertEqual(statuses(checks)[-1], ("api secrets", Status.ERROR))

    def test_unreadable_vault_skips_secret_checks(self):
        checks = check_settings([WithSettings()], self.store, None, environ={})
        self.assertFalse(any(check.subject.startswith("secret") for check in checks))

    def test_invalid_file_and_declaration(self):
        self.store.path.write_text("[]", encoding="utf-8")
        self.assertEqual(
            statuses(check_settings([Plain()], self.store, {})), [("config file", Status.ERROR)]
        )
        self.store.path.unlink()
        broken = Plain("bad")
        broken.required_configs = lambda: ["not a spec"]
        self.assertEqual(
            statuses(check_settings([broken], self.store, {})), [("bad configs", Status.ERROR)]
        )


class VaultAndTokenTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.vault = Vault(root / "secrets.vault", root / "master.key")

    def test_missing_unreadable_and_ready_vault(self):
        checks, values = read_vault(self.vault)
        self.assertEqual((checks[0].status, values), (Status.WARNING, {}))
        self.vault.initialize()
        self.vault.update({"YAMCPS_API_TOKEN": SECRET_VALUE})
        checks, values = read_vault(self.vault)
        self.assertEqual(checks[0].status, Status.OK)
        self.assertEqual(values, {"YAMCPS_API_TOKEN": SECRET_VALUE})
        self.assertNotIn(SECRET_VALUE, repr(checks))
        self.vault.key_file.write_bytes(b"x" * 32)
        checks, values = read_vault(self.vault)
        self.assertEqual((checks[0].status, values), (Status.ERROR, None))

    def test_bearer_token_states(self):
        cases = [
            ({}, Status.WARNING),
            ({TOKEN_KEY: "bad token"}, Status.ERROR),
            ({TOKEN_KEY: "short"}, Status.WARNING),
            ({TOKEN_KEY: "a" * 40}, Status.WARNING),
            ({TOKEN_KEY: STRONG_TOKEN}, Status.WARNING),
            (dated(STRONG_TOKEN, 365), Status.WARNING),
            (dated(STRONG_TOKEN), Status.OK),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                checks = check_bearer_token(values)
                self.assertEqual(checks[0].status, expected)
                if expected is Status.WARNING and values:
                    self.assertEqual(checks[0].fix, "yamcps secrets rotate-token")
                for value in values.values():
                    self.assertNotIn(value, repr(checks))
        self.assertEqual(check_bearer_token(None), [])
        undated, old = (
            check_bearer_token(values)[0].detail
            for values in ({TOKEN_KEY: STRONG_TOKEN}, dated(STRONG_TOKEN, 365))
        )
        self.assertEqual(undated, "creation date is unknown")
        self.assertEqual(old, "365 days old (limit: 90)")


class RagTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.model = Path(directory.name) / "model"

    def rag(self, config, installed=True):
        return check_rag([Plain(), WithRag(config)], installed=installed)

    def test_backends_without_models(self):
        factory = self.rag(RagConfig(index_factory=lambda path: None))
        self.assertEqual(statuses(factory), [("rag docs", Status.OK)])
        self.assertIn("plugin-owned", factory[0].detail)
        self.assertIn("lexical", self.rag(RagConfig())[0].detail)

    def test_model_states(self):
        config = RagConfig(model_path=self.model)
        self.assertIn("rag]", self.rag(config, installed=False)[0].fix)
        self.assertIn("not found", self.rag(config)[0].detail)
        self.model.mkdir()
        self.assertIn("modules.json missing", self.rag(config)[0].detail)
        (self.model / "modules.json").write_text("{}", encoding="utf-8")
        self.assertIn("not a Sentence", self.rag(config)[0].detail)
        modules = [{"path": "", "type": "sentence_transformers.models.Transformer"}]
        (self.model / "modules.json").write_text(json.dumps(modules), encoding="utf-8")
        missing = self.rag(config)[0]
        self.assertIn("weights missing", missing.detail)
        self.assertIn("yamcps models download", missing.fix)
        (self.model / "model.safetensors").write_bytes(b"0")
        self.assertEqual(statuses(self.rag(config)), [("rag docs", Status.OK)])

    def test_detects_installation_and_invalid_hooks(self):
        with patch("importlib.util.find_spec", return_value=None):
            checks = check_rag([WithRag(RagConfig(model_path=self.model))])
        self.assertIn("not installed", checks[0].detail)
        half = Plain("half")
        half.rag_config = RagConfig
        wrong = WithRag("not a config")
        asynchronous = WithRag(RagConfig())

        async def configure_rag(context):
            pass

        asynchronous.configure_rag = configure_rag
        checks = check_rag([half, wrong, asynchronous], installed=True)
        self.assertEqual([check.status for check in checks], [Status.ERROR] * 3)


class ExitCodeTests(unittest.TestCase):
    def test_only_errors_fail(self):
        self.assertEqual(exit_code([Check(Status.OK, "a", ""), Check(Status.WARNING, "b", "")]), 0)
        self.assertEqual(exit_code([Check(Status.ERROR, "c", "")]), 1)


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.vault = Vault(self.root / "secrets.vault", self.root / "master.key")
        self.vault.initialize()
        self.vault.update(
            {
                **dated(STRONG_TOKEN),
                "YAMCPS_DEMO_SECRETS_TOKEN": SECRET_VALUE,
                "YAMCPS_DEMO_SECRETS_USERNAME": "user-" + SECRET_VALUE,
            }
        )

    def run_cli(self, *options):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = 0
        with (
            patch(
                "sys.argv",
                [
                    "yamcps",
                    "doctor",
                    "--vault",
                    str(self.vault.path),
                    "--key-file",
                    str(self.vault.key_file),
                    "--config-file",
                    str(self.root / "config.json"),
                    *options,
                ],
            ),
            patch("yamcps.cli._configure_logging"),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                main()
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_healthy_selection_exits_zero(self):
        code, stdout, stderr = self.run_cli("--connector", "demo", "--connector", "demo-rag")
        self.assertEqual(code, 0, stdout)
        self.assertIn("OK\tplugin demo-rag", stdout)
        self.assertIn("OK\thttp token", stdout)
        self.assertIn("0 error(s), 0 warning(s)", stderr)

    def test_errors_exit_one_without_secret_values(self):
        code, stdout, stderr = self.run_cli("--connector", "demo-secrets")
        self.assertEqual(code, 1)
        self.assertIn("ERROR\tsecret demo-secrets/password", stdout)
        self.assertIn("1 error(s)", stderr)
        for value in (SECRET_VALUE, STRONG_TOKEN):
            self.assertNotIn(value, stdout + stderr)

    def test_full_pass_uses_installed_entry_points(self):
        checks = diagnose(None, vault=self.vault, store=ConfigStore(self.root / "config.json"))
        subjects = [check.subject for check in checks]
        for subject in ("python", "plugin demo", "vault", "http token", "rag demo-rag"):
            self.assertIn(subject, subjects)

    def test_mismatched_vault_options_are_usage_errors(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["yamcps", "doctor", "--vault", str(self.vault.path)]),
            patch("yamcps.cli._configure_logging"),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as raised,
        ):
            main()
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(stdout.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
