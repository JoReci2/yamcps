"""Loading connectors that declare compatible, incompatible or no contract version."""

import unittest
from importlib.metadata import PackageNotFoundError
from typing import Any
from unittest.mock import Mock, patch

from yamcps import PLUGIN_API_VERSION, SUPPORTED_PLUGIN_API_VERSIONS
from yamcps.connectors import (
    ConnectorError,
    check_api_version,
    entry_point_api_version,
    keyword_api_version,
    load,
    plugin_api_version,
    split_keywords,
)
from yamcps.testing import assert_api_version


class FakeEntryPoint:
    def __init__(self, target: Any) -> None:
        self.target = target

    def load(self) -> Any:
        return self.target


def connector(version: object = None, *, declare: bool = True) -> Any:
    namespace: dict[str, Any] = {"id": "probe", "register": lambda self, server: None}
    if declare:
        namespace["api_version"] = version
    return type("Probe", (), namespace)


def load_probe(target: Any) -> Any:
    with patch("yamcps.connectors.discover", return_value={"probe": FakeEntryPoint(target)}):
        return load(["probe"])[0]


class ApiVersionLoadingTests(unittest.TestCase):
    def test_current_version_is_supported(self) -> None:
        self.assertEqual(PLUGIN_API_VERSION, 1)
        self.assertIn(PLUGIN_API_VERSION, SUPPORTED_PLUGIN_API_VERSIONS)

    def test_compatible_version_loads_silently(self) -> None:
        with self.assertNoLogs("yamcps.connectors", level="WARNING"):
            loaded = load_probe(connector(1))
        self.assertEqual(loaded.api_version, 1)

    def test_missing_version_loads_with_warning(self) -> None:
        with self.assertLogs("yamcps.connectors", level="WARNING") as logs:
            load_probe(connector(declare=False))
        self.assertIn("'probe' does not declare api_version; assuming 1", logs.output[0])
        self.assertIn("api_version = 1", logs.output[0])

    def test_newer_version_asks_to_upgrade_yamcps(self) -> None:
        with patch("yamcps.connectors.version", return_value="0.5.0"):
            with self.assertRaisesRegex(
                ConnectorError,
                r"'probe': plugin API version 2 is not supported by yamcps 0\.5\.0 "
                r"\(supported: 1\); upgrade yamcps",
            ):
                load_probe(connector(2))

    def test_older_version_asks_to_upgrade_plugin(self) -> None:
        target = connector(1)
        with patch("yamcps.connectors.SUPPORTED_PLUGIN_API_VERSIONS", (2, 3)):
            with self.assertRaisesRegex(ConnectorError, "supported: 2, 3.*upgrade the plugin"):
                load_probe(target)

    def test_future_window_accepts_both_versions(self) -> None:
        with patch("yamcps.connectors.SUPPORTED_PLUGIN_API_VERSIONS", (1, 2)):
            self.assertEqual(check_api_version(connector(2)()), 2)
            self.assertEqual(check_api_version(connector(1)()), 1)

    def test_invalid_declarations(self) -> None:
        for value in ("1", 1.0, True, 0, -1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ConnectorError, "api_version must be a positive"):
                    load_probe(connector(value))

    def test_unknown_yamcps_version(self) -> None:
        with patch("yamcps.connectors.version", side_effect=PackageNotFoundError("yamcps")):
            with self.assertRaisesRegex(ValueError, "yamcps unknown"):
                check_api_version(connector(9)())

    def test_yamcps_without_version_metadata(self) -> None:
        with patch("yamcps.connectors.version", return_value=None):
            with self.assertRaisesRegex(ValueError, "yamcps unknown"):
                check_api_version(connector(9)())

    def test_plugin_api_version_reads_declaration(self) -> None:
        self.assertIsNone(plugin_api_version(connector(declare=False)()))
        self.assertEqual(plugin_api_version(connector(1)()), 1)


class KeywordApiVersionTests(unittest.TestCase):
    def test_keywords(self) -> None:
        self.assertEqual(
            split_keywords("yamcps, yamcps-api-1 media"), ["yamcps", "yamcps-api-1", "media"]
        )
        self.assertEqual(split_keywords(None), [])
        self.assertEqual(keyword_api_version(["yamcps-api-1", "yamcps-api-2"]), 2)
        self.assertIsNone(keyword_api_version(["yamcps", "yamcps-api-x"]))

    def test_entry_point_metadata_without_import(self) -> None:
        entry = Mock()
        entry.dist.metadata = {"Keywords": "yamcps,yamcps-api-1"}
        self.assertEqual(entry_point_api_version(entry), 1)
        entry.load.assert_not_called()
        self.assertIsNone(entry_point_api_version(Mock(dist=None)))
        entry.dist.metadata = {}
        self.assertIsNone(entry_point_api_version(entry))

    def test_demo_plugins_publish_the_keyword(self) -> None:
        from yamcps.connectors import discover

        for name in ("demo", "demo-rag", "demo-secrets"):
            with self.subTest(name=name):
                self.assertEqual(entry_point_api_version(discover()[name]), PLUGIN_API_VERSION)


class ApiVersionTestKitTests(unittest.TestCase):
    def test_declared_version_passes(self) -> None:
        self.assertEqual(assert_api_version(connector(1)()), 1)

    def test_missing_version_fails_in_test_kit(self) -> None:
        with self.assertRaisesRegex(AssertionError, "'probe': declare api_version = 1"):
            assert_api_version(connector(declare=False)())

    def test_unsupported_version_fails_in_test_kit(self) -> None:
        with self.assertRaisesRegex(AssertionError, "plugin API version 7 is not supported"):
            assert_api_version(connector(7)())

    def test_demo_plugins_declare_the_current_version(self) -> None:
        from yamcps_demo import DemoConnector
        from yamcps_demo_rag import DemoRagConnector
        from yamcps_demo_secrets import DemoSecretsConnector

        for target in (DemoConnector, DemoRagConnector, DemoSecretsConnector):
            with self.subTest(target=target.__name__):
                self.assertEqual(target.api_version, PLUGIN_API_VERSION)


if __name__ == "__main__":
    unittest.main()
