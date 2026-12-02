"""HTTP exposure guards: listening address opt-in and Origin validation."""

import contextlib
import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx2

from yamcps.cli import main
from yamcps.http_auth import rotate_bearer_token
from yamcps.http_security import (
    HttpSecurityError,
    OriginMiddleware,
    check_listen_address,
    exposure_warning,
    is_all_interfaces,
    normalize_origin,
    origin_allowed,
    sdk_transport_security,
)
from yamcps.vault import Vault


class ListenAddressTests(unittest.TestCase):
    def test_detects_every_interface_addresses(self):
        for ip in ("0.0.0.0", "::", "::ffff:0.0.0.0"):
            with self.subTest(ip=ip):
                self.assertTrue(is_all_interfaces(ip))
        for ip in ("127.0.0.1", "::1", "192.168.1.10", "::ffff:192.168.1.10"):
            with self.subTest(ip=ip):
                self.assertFalse(is_all_interfaces(ip))

    def test_every_interface_requires_opt_in(self):
        for ip in ("0.0.0.0", "::"):
            with self.subTest(ip=ip):
                with self.assertRaisesRegex(HttpSecurityError, "--allow-remote.*HTTPS"):
                    check_listen_address(ip, allow_remote=False)
                check_listen_address(ip, allow_remote=True)
        for ip in ("127.0.0.1", "::1", "192.168.1.10"):
            with self.subTest(ip=ip):
                check_listen_address(ip, allow_remote=False)

    def test_warns_only_off_loopback(self):
        self.assertIsNone(exposure_warning("127.0.0.1"))
        self.assertIsNone(exposure_warning("::1"))
        self.assertIn("HTTPS", exposure_warning("0.0.0.0") or "")
        self.assertIn("192.168.1.10", exposure_warning("192.168.1.10") or "")


class OriginRulesTests(unittest.TestCase):
    def test_normalizes_origins(self):
        cases = {
            "https://app.example.com": "https://app.example.com",
            "HTTPS://App.Example.com:443/": "https://app.example.com",
            "http://example.com:80": "http://example.com",
            "http://example.com:8443": "http://example.com:8443",
            "http://[::1]:3000": "http://[::1]:3000",
            "vscode-file://vscode-app": "vscode-file://vscode-app",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(normalize_origin(value), expected)

    def test_rejects_malformed_origins(self):
        for value in (
            "",
            "null",
            "example.com",
            "https://",
            "https://example.com/path",
            "https://example.com?q=1",
            "https://example.com#f",
            "https://user@example.com",
            "https://*.example.com",
            "https://example.com:99999",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_origin(value)

    def test_loopback_origins_always_allowed(self):
        for origin in (
            "http://localhost",
            "http://localhost:6274",
            "https://127.0.0.1:8443",
            "http://[::1]:3000",
        ):
            with self.subTest(origin=origin):
                self.assertTrue(origin_allowed(origin, frozenset()))
        for origin in (
            "http://evil.example",
            "http://localhost.evil.example",
            "http://127.0.0.1.nip.io:8000",
            "file://localhost",
            "null",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(origin_allowed(origin, frozenset()))

    def test_listed_origins_allowed(self):
        allowed = frozenset({"https://app.example.com"})
        self.assertTrue(origin_allowed("https://app.example.com", allowed))
        self.assertFalse(origin_allowed("https://app.example.com:8443", allowed))
        self.assertFalse(origin_allowed("http://app.example.com", allowed))

    def test_sdk_settings_follow_listening_address(self):
        self.assertIsNone(sdk_transport_security("0.0.0.0", []))
        self.assertIsNone(sdk_transport_security("192.168.1.10", ["https://a.example"]))
        settings = sdk_transport_security("127.0.0.2", ["https://a.example"])
        assert settings is not None
        self.assertTrue(settings.enable_dns_rebinding_protection)
        self.assertIn("127.0.0.2:*", settings.allowed_hosts)
        self.assertIn("localhost:*", settings.allowed_hosts)
        self.assertIn("https://a.example", settings.allowed_origins)
        self.assertIn("http://localhost", settings.allowed_origins)
        settings = sdk_transport_security("::1", [])
        assert settings is not None
        self.assertEqual(settings.allowed_hosts, ["127.0.0.1:*", "localhost:*", "[::1]:*"])


class OriginMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []

        async def app(scope, receive, send):
            self.calls.append(scope["type"])
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 204, "headers": []})
                await send({"type": "http.response.body", "body": b""})

        self.app = OriginMiddleware(app, ["HTTPS://App.Example.com"])
        self.client = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app), base_url="http://127.0.0.1:8000"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_missing_origin_is_forwarded(self):
        for method in ("GET", "POST", "DELETE"):
            with self.subTest(method=method):
                response = await self.client.request(method, "/mcp")
                self.assertEqual(response.status_code, 204)

    async def test_allowed_origins_are_forwarded(self):
        for origin in ("http://localhost:6274", "http://127.0.0.1", "https://app.example.com"):
            with self.subTest(origin=origin):
                response = await self.client.post("/mcp", headers={"Origin": origin})
                self.assertEqual(response.status_code, 204)

    async def test_refused_origins_receive_403(self):
        for headers in (
            [("Origin", "http://evil.example:8000")],
            [("Origin", "null")],
            [("Origin", "http://localhost"), ("Origin", "http://evil.example")],
        ):
            with self.subTest(headers=headers):
                with self.assertLogs("yamcps.http_security", logging.WARNING):
                    response = await self.client.post("/mcp", headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"error": "invalid_origin"})
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.calls, [])

    async def test_lifespan_forwarded(self):
        async def receive():
            return {"type": "lifespan.startup"}

        async def send(message):
            pass

        await self.app({"type": "lifespan"}, receive, send)
        self.assertEqual(self.calls, ["lifespan"])

    def test_malformed_allowlist_rejected(self):
        with self.assertRaises(ValueError):
            OriginMiddleware(lambda *_: None, ["not an origin"])


class ServeExposureCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.vault = Vault(self.root / "vault", self.root / "key")
        rotate_bearer_token(self.vault)
        root = logging.getLogger()
        handlers, level = root.handlers[:], root.level
        self.addCleanup(setattr, root, "handlers", handlers)
        self.addCleanup(root.setLevel, level)

    def serve(self, *options):
        argv = [
            "yamcps",
            "--log-path",
            str(self.root / "yamcps.log"),
            "serve",
            "--vault",
            str(self.vault.path),
            "--key-file",
            str(self.vault.key_file),
            *options,
        ]
        stderr = io.StringIO()
        code = 0
        with (
            patch("sys.argv", argv),
            patch("yamcps.cli.create_server") as create,
            patch("yamcps.cli.run_authenticated_http") as run,
            contextlib.redirect_stderr(stderr),
        ):
            try:
                main()
            except SystemExit as exc:
                code = exc.code
            finally:
                for handler in logging.getLogger().handlers:
                    handler.close()
                logging.getLogger().handlers = []
        return code, stderr.getvalue(), create, run

    def test_every_interface_refused_without_flag_before_plugins(self):
        for ip in ("0.0.0.0", "::"):
            with self.subTest(ip=ip):
                code, stderr, create, run = self.serve("--transport", "http", "--ip", ip)
                self.assertEqual(code, 2)
                self.assertIn("--allow-remote", stderr)
                self.assertIn("HTTPS", stderr)
                create.assert_not_called()
                run.assert_not_called()

    def test_every_interface_allowed_with_flag_and_warns(self):
        code, stderr, _, run = self.serve(
            "--transport", "http", "--ip", "0.0.0.0", "--allow-remote"
        )
        self.assertEqual(code, 0)
        self.assertIn("WARNING yamcps.cli: HTTP listens on 0.0.0.0", stderr)
        self.assertEqual(run.call_args.kwargs["host"], "0.0.0.0")

    def test_loopback_default_unchanged(self):
        code, stderr, _, run = self.serve("--transport", "http")
        self.assertEqual(code, 0)
        self.assertNotIn("WARNING", stderr)
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")
        self.assertEqual(run.call_args.kwargs["allowed_origins"], [])

    def test_stdio_ignores_listening_address(self):
        code, _, _, run = self.serve("--ip", "0.0.0.0")
        self.assertEqual(code, 0)
        run.assert_not_called()

    def test_allowed_origins_are_normalized_and_passed(self):
        code, _, _, run = self.serve(
            "--transport",
            "http",
            "--allowed-origin",
            "HTTPS://App.Example.com:443",
            "--allowed-origin",
            "http://intranet:8080",
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            run.call_args.kwargs["allowed_origins"],
            ["https://app.example.com", "http://intranet:8080"],
        )

    def test_invalid_allowed_origin_is_usage_error(self):
        code, stderr, create, _ = self.serve("--transport", "http", "--allowed-origin", "*")
        self.assertEqual(code, 2)
        self.assertIn("--allowed-origin", stderr)
        create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
