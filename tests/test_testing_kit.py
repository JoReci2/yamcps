"""Failure reporting and fixtures of the yamcps.testing plugin test kit."""

import os
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from mcp.server import MCPServer
from mcp.server.mcpserver.prompts import Prompt
from mcp.server.mcpserver.resources import BinaryResource

from yamcps.configs import ConfigError
from yamcps.secrets import SecretError
from yamcps.testing import (
    assert_entry_point,
    assert_no_network_on_import,
    assert_prefixed_names,
    assert_skills,
    config_values,
    connect,
    connector_configs,
    connector_secrets,
    create_fake_vault,
    create_test_server,
    name_prefix,
    secret_values,
)


class FakeEntryPoint:
    def __init__(self, target: Any) -> None:
        self.target = target

    def load(self) -> Any:
        return self.target


class Valid:
    id = "valid"
    api_version = 1

    def register(self, server: MCPServer) -> None:
        pass


class NeedsArgument(Valid):
    def __init__(self, token: str) -> None:
        self.token = token


class WrongId(Valid):
    id = "other"


class AsyncConfigure(Valid):
    async def configure(self, secrets: object) -> None:
        pass


class HalfRag(Valid):
    def rag_config(self) -> object:
        return object()


class EntryPointTests(unittest.TestCase):
    def check(self, target: Any) -> Any:
        entries = {"valid": FakeEntryPoint(target)}
        with (
            patch("yamcps.connectors.discover", return_value=entries),
            patch("yamcps.testing._contracts.discover", return_value=entries),
        ):
            return assert_entry_point("valid")

    def test_valid(self) -> None:
        self.assertIsInstance(self.check(Valid), Valid)

    def test_errors(self) -> None:
        cases = {
            NeedsArgument: "must take no argument, requires token",
            WrongId: "must match entry point",
            AsyncConfigure: "configure must be synchronous",
            HalfRag: "declare rag_config and configure_rag together",
        }
        for target, message in cases.items():
            with self.subTest(target=target.__name__):
                with self.assertRaisesRegex(AssertionError, message):
                    self.check(target)

    def test_missing_entry_point(self) -> None:
        with self.assertRaisesRegex(AssertionError, "No 'yamcps.connectors' entry point.*demo"):
            assert_entry_point("absent")

    def test_builtin_factory_without_signature(self) -> None:
        with self.assertRaisesRegex(AssertionError, "has no attribute 'id'"):
            self.check(dict)


class NetworkProbeTests(unittest.TestCase):
    def install(self, source: str) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "probe_plugin.py").write_text(textwrap.dedent(source))
        info = root / "probe_plugin-0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: probe-plugin\nVersion: 0\n")
        (info / "entry_points.txt").write_text(
            "[yamcps.connectors]\nprobe = probe_plugin:Connector\n"
        )
        path = os.pathsep.join(filter(None, [str(root), os.environ.get("PYTHONPATH")]))
        self.enterContext(patch.dict(os.environ, {"PYTHONPATH": path}))

    def test_installed_demo_is_quiet(self) -> None:
        assert_no_network_on_import("demo")

    def test_network_at_import_is_reported_even_if_caught(self) -> None:
        self.install(
            """
            import socket
            try:
                socket.create_connection(("example.com", 443), timeout=1)
            except OSError:
                pass

            class Connector:
                id = "probe"

                def register(self, server):
                    pass
            """
        )
        with self.assertRaisesRegex(AssertionError, "uses the network.*create_connection"):
            assert_no_network_on_import("probe")

    def test_network_in_factory_is_reported(self) -> None:
        self.install(
            """
            import socket

            class Connector:
                id = "probe"

                def __init__(self):
                    socket.getaddrinfo("example.com", 443)
            """
        )
        with self.assertRaisesRegex(AssertionError, "uses the network.*getaddrinfo"):
            assert_no_network_on_import("probe")

    def test_import_failure_is_reported(self) -> None:
        self.install("raise ImportError('missing optional dependency')\n")
        with self.assertRaisesRegex(AssertionError, "cannot be loaded.*missing optional"):
            assert_no_network_on_import("probe")


class SkillTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "valid-guide"
        self.root.mkdir()
        (self.root / "SKILL.md").write_text("---\nname: valid-guide\ndescription: Guide\n---\n")

    def connector(self) -> Valid:
        connector = Valid()
        connector.skill_roots = lambda: [self.root]  # type: ignore[attr-defined]
        return connector

    def test_valid_and_absent(self) -> None:
        self.assertEqual(assert_skills(self.connector()), ["valid-guide"])
        self.assertEqual(assert_skills(Valid()), [])

    def test_symlink(self) -> None:
        (self.root / "link.md").symlink_to(self.root / "SKILL.md")
        with self.assertRaisesRegex(AssertionError, "symbolic links"):
            assert_skills(self.connector())

    def test_missing_root(self) -> None:
        connector = Valid()
        connector.skill_roots = lambda: [self.root / "missing"]  # type: ignore[attr-defined]
        with self.assertRaisesRegex(AssertionError, "'valid' skills"):
            assert_skills(connector)


async def _echo() -> str:
    return "ok"


async def _fail() -> str:
    raise RuntimeError("boom")


class ClientAndPrefixTests(unittest.IsolatedAsyncioTestCase):
    def server(self, tool: str, prompt: str | None = None) -> MCPServer:
        server = MCPServer(name="test")
        server.add_tool(_echo, tool)
        server.add_tool(_fail, "my_tool_fail")
        if prompt is not None:
            server.add_prompt(Prompt.from_function(_echo, name=prompt))
        server.add_resource(BinaryResource(uri="test://binary", data=b"\x00"))
        return server

    async def test_prefixes(self) -> None:
        await assert_prefixed_names(self.server("my_tool_echo", "my_tool_prompt"), "my-tool")
        with self.assertRaisesRegex(AssertionError, "'my_tool_'.*: echo, help"):
            await assert_prefixed_names(self.server("echo", "help"), "my-tool")

    async def test_client_helpers(self) -> None:
        async with connect(self.server("my_tool_echo", "my_tool_prompt")) as client:
            self.assertEqual(await client.prompt_names(), ["my_tool_prompt"])
            with self.assertRaisesRegex(
                AssertionError, "'my_tool_fail' failed: Error executing tool my_tool_fail$"
            ):
                await client.call_tool("my_tool_fail")
            with self.assertRaisesRegex(AssertionError, "not text"):
                await client.read_text("test://binary")


class FixtureTests(unittest.TestCase):
    def test_values(self) -> None:
        self.assertEqual(name_prefix("demo-secrets"), "demo_secrets_")
        self.assertEqual(
            secret_values({"my-api": {"api-token": "t"}}), {"YAMCPS_MY_API_API_TOKEN": "t"}
        )
        self.assertEqual(config_values(None), {})
        self.assertEqual(
            connector_secrets("my-api", {"token": "t"}).require("token").get_secret_value(), "t"
        )
        self.assertEqual(connector_configs("my-api", {"url": "u"}).require("url"), "u")
        with self.assertRaises(ConfigError):
            config_values({"Bad": {"x": "y"}})

    def test_server_isolated_from_environment(self) -> None:
        with patch.dict(os.environ, {"YAMCPS_DEMO_SECRETS_TOKEN": "from-env"}):
            with self.assertRaisesRegex(Exception, "demo-secrets"):
                create_test_server(["demo-secrets"])

    def test_vault(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            vault = create_fake_vault(Path(directory))
            self.assertEqual(vault.names(), [])
            with self.assertRaisesRegex(ValueError, "either secrets or vault"):
                create_test_server("demo", secrets={}, vault=vault)
            with self.assertRaises(SecretError):
                create_test_server("demo-secrets", vault=vault)
            with self.assertRaises(SecretError):
                create_fake_vault(Path(directory))


if __name__ == "__main__":
    unittest.main()
