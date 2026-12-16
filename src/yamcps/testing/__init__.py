"""Test kit for yamcps plugin authors.

The helpers build an in-memory server with fake secrets, configuration and vault,
connect a real MCP client to it, and check the connector contract (entry point,
identifier, zero-argument factory, contract version, name prefixes, skills, no network at import).

Assertions raise ``AssertionError``, so they work with pytest as well as with
``unittest.TestCase`` and ``unittest.IsolatedAsyncioTestCase``. This module is never
imported by the server itself and has no dependency beyond yamcps.

Example:
    ```python
    import tempfile
    import unittest
    from pathlib import Path

    from yamcps.testing import assert_plugin_contract, connect, create_test_server


    class GitHubContractTests(unittest.IsolatedAsyncioTestCase):
        async def test_contract(self) -> None:
            await assert_plugin_contract("github", secrets={"token": "fake-token"})

        async def test_status(self) -> None:
            server = create_test_server("github", secrets={"github": {"token": "fake"}})
            async with connect(server) as client:
                self.assertEqual(await client.call_tool("github_status"), {"result": "ready"})
    ```
"""

from yamcps.testing._cli import CliResult, collect_doctor_checks, run_cli
from yamcps.testing._client import PluginClient, connect
from yamcps.testing._contracts import (
    assert_api_version,
    assert_entry_point,
    assert_no_network_on_import,
    assert_plugin_contract,
    assert_prefixed_names,
    assert_skills,
    name_prefix,
)
from yamcps.testing._fixtures import (
    config_values,
    connector_configs,
    connector_secrets,
    create_fake_vault,
    create_test_server,
    secret_values,
)

__all__ = [
    "CliResult",
    "PluginClient",
    "assert_api_version",
    "assert_entry_point",
    "assert_no_network_on_import",
    "assert_plugin_contract",
    "assert_prefixed_names",
    "assert_skills",
    "collect_doctor_checks",
    "config_values",
    "connect",
    "connector_configs",
    "connector_secrets",
    "create_fake_vault",
    "create_test_server",
    "name_prefix",
    "run_cli",
    "secret_values",
]
