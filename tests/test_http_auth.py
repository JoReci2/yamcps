"""Mandatory HTTP Bearer authentication and encrypted credential regressions."""

import contextlib
import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx2

from yamcps.cli import main
from yamcps.http_auth import BearerMiddleware, load_bearer_token, run_authenticated_http
from yamcps.onboarding import initialize_vault
from yamcps.secrets import SecretError
from yamcps.vault import Vault


class BearerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []

        async def app(scope, receive, send):
            self.calls.append(scope)
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 204, "headers": []})
                await send({"type": "http.response.body", "body": b""})

        self.app = BearerMiddleware(app, "test-bearer-token")
        self.client = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app), base_url="http://localhost"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_rejects_missing_invalid_and_duplicate_credentials_for_all_methods(self):
        for method in ("GET", "POST", "DELETE", "OPTIONS"):
            for headers in (
                [],
                [("Authorization", "Bearer wrong")],
                [("Authorization", "Basic test-bearer-token")],
                [("Authorization", "Bearer")],
                [("Authorization", "Bearer test-bearer-token ")],
                [("Authorization", "Bearer test-bearer-token"), ("Authorization", "Bearer wrong")],
            ):
                with self.subTest(method=method, headers=headers):
                    response = await self.client.request(method, "/mcp", headers=headers)
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.headers["www-authenticate"], 'Bearer realm="yamcps"')
                    self.assertNotIn("test-bearer-token", response.text)
        self.assertEqual(self.calls, [])

    async def test_authorizes_every_method_and_case_insensitive_scheme(self):
        for method in ("GET", "POST", "DELETE"):
            response = await self.client.request(
                method, "/mcp", headers={"Authorization": "bEaReR test-bearer-token"}
            )
            self.assertEqual(response.status_code, 204)
        self.assertEqual(len(self.calls), 3)

    async def test_query_token_does_not_authorize(self):
        response = await self.client.get("/mcp?access_token=test-bearer-token")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.calls, [])

    async def test_lifespan_forwarded(self):
        receive, send = Mock(), Mock()
        await self.app({"type": "lifespan"}, receive, send)
        self.assertEqual(self.calls, [{"type": "lifespan"}])


class BearerConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.vault = Vault(self.root / "vault", self.root / "key")

    def test_missing_token_does_not_initialize_vault(self):
        with self.assertRaisesRegex(SecretError, "secrets set --connector yamcps-server"):
            load_bearer_token(self.vault)
        self.assertFalse(self.vault.path.exists())

    def test_reads_only_encrypted_vault_and_validates_format(self):
        initialize_vault(self.vault)
        for token in ("token-._~+/123==", "bad token", "bad\ntoken", "é"):
            self.vault.set("yamcps-server", "bearer-token", token)
            if token.startswith("token-"):
                self.assertEqual(load_bearer_token(self.vault), token)
                self.assertNotIn(token.encode(), self.vault.path.read_bytes())
            else:
                with self.assertRaisesRegex(SecretError, "Invalid HTTP Bearer token"):
                    load_bearer_token(self.vault)
                with self.assertRaises(SecretError):
                    BearerMiddleware(Mock(), token)

    def test_empty_token_rejected_by_middleware(self):
        with self.assertRaises(SecretError):
            BearerMiddleware(Mock(), "")

    def test_corrupted_vault_fails_closed(self):
        initialize_vault(self.vault)
        self.vault.path.write_bytes(b"corrupt")
        with self.assertRaises(SecretError):
            load_bearer_token(self.vault)

    def test_existing_vault_without_token(self):
        initialize_vault(self.vault)
        with self.assertRaisesRegex(SecretError, "Missing HTTP Bearer token"):
            load_bearer_token(self.vault)

    def test_http_cli_stops_before_plugins_when_token_missing(self):
        root = logging.getLogger()
        handlers, level = root.handlers[:], root.level
        root.handlers = []
        self.addCleanup(root.setLevel, level)
        try:
            with (
                patch(
                    "sys.argv",
                    [
                        "yamcps",
                        "serve",
                        "--transport",
                        "http",
                        "--log-path",
                        str(self.root / "server.log"),
                    ],
                ),
                patch("yamcps.cli._select_vault", return_value=self.vault),
                patch("yamcps.cli.create_server") as create,
                contextlib.redirect_stderr(io.StringIO()) as stderr,
                self.assertRaises(SystemExit) as caught,
            ):
                main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("--name bearer-token", stderr.getvalue())
            create.assert_not_called()
        finally:
            for handler in root.handlers:
                handler.close()
            root.handlers = handlers

    def test_runner_uses_sdk_app_and_preserves_logging(self):
        server = Mock()
        with patch("yamcps.http_auth.uvicorn.run") as run:
            run_authenticated_http(server, host="::1", port=9000, token="test-token")
        server.streamable_http_app.assert_called_once_with(host="::1")
        server.streamable_http_app.return_value.add_middleware.assert_called_once_with(
            BearerMiddleware, token="test-token"
        )
        run.assert_called_once_with(
            server.streamable_http_app.return_value,
            host="::1",
            port=9000,
            log_config=None,
            access_log=False,
        )
