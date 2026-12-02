"""The demonstration plugins checked and exercised with the public test kit."""

import tempfile
import unittest
from pathlib import Path

from yamcps.testing import (
    assert_plugin_contract,
    connect,
    create_fake_vault,
    create_test_server,
)

DEMO_SECRETS = {
    "token": "fake-token-123",
    "username": "fake-user",
    "password": "fake-password",
}


class DemoContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    async def test_demo(self) -> None:
        connector = await assert_plugin_contract("demo")
        self.assertEqual(connector.id, "demo")
        async with connect(create_test_server("demo")) as client:
            self.assertEqual(await client.tool_names(), ["demo_echo"])
            self.assertEqual(
                await client.call_tool("demo_echo", {"message": "hi"}), {"result": "hi"}
            )
            (skill,) = await client.list_skills()
            self.assertEqual(skill["frontmatter"]["name"], "demo-echo")
            self.assertEqual(await client.get_skill(skill["uri"]), skill)
            self.assertIn("demo_echo", await client.read_text(skill["uri"]))

    async def test_demo_secrets(self) -> None:
        await assert_plugin_contract("demo-secrets", secrets=DEMO_SECRETS)
        vault = create_fake_vault(self.root, {"demo-secrets": DEMO_SECRETS})
        async with connect(create_test_server("demo-secrets", vault=vault)) as client:
            result = await client.call_tool("demo_secrets_status")
        self.assertEqual(
            result, {"configured": True, "token_auth": "Bearer", "basic_auth": "Basic"}
        )
        for value in DEMO_SECRETS.values():
            self.assertNotIn(value, repr(result))

    async def test_demo_secrets_requires_credentials(self) -> None:
        with self.assertRaisesRegex(AssertionError, "demo-secrets.*cannot start"):
            await assert_plugin_contract("demo-secrets", check_import=False)

    async def test_demo_rag(self) -> None:
        rag_dir = self.root / "rag"
        await assert_plugin_contract("demo-rag", rag_dir=rag_dir)
        self.assertFalse(rag_dir.exists())
        async with connect(create_test_server("demo-rag", rag_dir=rag_dir)) as client:
            await client.call_tool("demo_rag_ingest")
            result = await client.call_tool("demo_rag_search", {"query": "horaires"})
        self.assertIn("horaires-bibliotheque", repr(result))
        self.assertTrue((rag_dir / "demo-rag.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
