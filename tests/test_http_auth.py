"""Mandatory HTTP Bearer authentication and encrypted credential regressions."""

import contextlib
import io
import logging
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, call, patch

import httpx2

from yamcps.cli import main
from yamcps.http_auth import (
    BearerMiddleware,
    _fingerprint,
    is_weak_token,
    load_bearer_token,
    rotate_bearer_token,
    run_authenticated_http,
    token_created_at,
    token_warnings,
)
from yamcps.http_security import OriginMiddleware, sdk_transport_security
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
        server.streamable_http_app.assert_called_once_with(
            host="::1", transport_security=sdk_transport_security("::1", [])
        )
        self.assertEqual(
            server.streamable_http_app.return_value.add_middleware.call_args_list,
            [
                call(BearerMiddleware, token="test-token"),
                call(OriginMiddleware, allowed_origins=[]),
            ],
        )
        run.assert_called_once_with(
            server.streamable_http_app.return_value,
            host="::1",
            port=9000,
            log_config=None,
            access_log=False,
        )


TOKEN_KEY = "YAMCPS_YAMCPS_SERVER_BEARER_TOKEN"
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def dated_values(token, stamp):
    return {TOKEN_KEY: token, TOKEN_KEY + "_CREATED_AT": f"{stamp} {_fingerprint(token)}"}


class RotationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.vault = Vault(self.root / "nested" / "vault", self.root / "nested" / "key")

    def test_rotation_initializes_vault_and_records_date(self):
        token = rotate_bearer_token(self.vault, now=NOW)
        self.assertFalse(is_weak_token(token))
        self.assertEqual(load_bearer_token(self.vault), token)
        values = self.vault.values()
        self.assertEqual(token_created_at(values), NOW)
        self.assertNotIn(token.encode(), self.vault.path.read_bytes())
        self.assertEqual(token_warnings(values, max_age_days=90, now=NOW), [])

    def test_rotation_replaces_previous_token_and_keeps_other_secrets(self):
        initialize_vault(self.vault)
        self.vault.set("demo", "token", "unrelated")
        first = rotate_bearer_token(self.vault, now=NOW - timedelta(days=200))
        second = rotate_bearer_token(self.vault, now=NOW)
        self.assertNotEqual(first, second)
        values = self.vault.values()
        self.assertEqual(values["YAMCPS_DEMO_TOKEN"], "unrelated")
        self.assertEqual(values[TOKEN_KEY], second)
        self.assertEqual(token_created_at(values), NOW)

    def test_date_of_manually_replaced_token_is_unknown(self):
        rotate_bearer_token(self.vault, now=NOW)
        self.vault.set("yamcps-server", "bearer-token", "M4nually-set-token-with-enough-chars")
        values = self.vault.values()
        self.assertIsNone(token_created_at(values))
        warnings = token_warnings(values, max_age_days=90, now=NOW)
        self.assertEqual(len(warnings), 1)
        self.assertIn("creation date is unknown", warnings[0])
        self.assertEqual(token_warnings(values, max_age_days=0, now=NOW), [])

    def test_invalid_or_naive_dates_are_unknown(self):
        for stamp in ("not-a-date", "2026-01-01T00:00:00"):
            with self.subTest(stamp=stamp):
                self.assertIsNone(token_created_at(dated_values("x" * 40, stamp)))
        self.assertIsNone(token_created_at({}))

    def test_short_and_old_token_warnings_hide_value(self):
        rotate_bearer_token(self.vault, now=NOW - timedelta(days=120))
        values = self.vault.values()
        warnings = token_warnings(values, max_age_days=90, now=NOW)
        self.assertEqual(len(warnings), 1)
        self.assertIn("120 days old (limit: 90)", warnings[0])
        self.assertNotIn(values[TOKEN_KEY], warnings[0])
        self.assertEqual(token_warnings(values, max_age_days=180, now=NOW), [])
        warnings = token_warnings({TOKEN_KEY: "short-token"}, max_age_days=0, now=NOW)
        self.assertEqual(len(warnings), 1)
        self.assertIn("weak", warnings[0])
        self.assertIn("yamcps secrets rotate-token", warnings[0])
        self.assertNotIn("short-token", warnings[0])
        self.assertTrue(is_weak_token("a" * 40))


class RotationCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.vault = Vault(self.root / "vault", self.root / "key")
        self.log = self.root / "yamcps.log"
        root = logging.getLogger()
        handlers, level = root.handlers[:], root.level
        self.addCleanup(setattr, root, "handlers", handlers)
        self.addCleanup(root.setLevel, level)

    def run_cli(self, *argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = 0
        with (
            patch("sys.argv", ["yamcps", "--log-path", str(self.log), *argv]),
            contextlib.redirect_stdout(stdout),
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
        return code, stdout.getvalue(), stderr.getvalue()

    def vault_args(self):
        return ["--vault", str(self.vault.path), "--key-file", str(self.vault.key_file)]

    def test_rotate_token_prints_token_once_and_never_logs_it(self):
        code, stdout, stderr = self.run_cli("secrets", "rotate-token", *self.vault_args())
        self.assertEqual(code, 0)
        token = stdout.strip()
        self.assertEqual(stdout, token + "\n")
        self.assertEqual(load_bearer_token(self.vault), token)
        self.assertIn("shown only once", stderr)
        self.assertNotIn(token, stderr)
        self.assertNotIn(token, self.log.read_text(encoding="utf-8"))
        self.assertIsNotNone(token_created_at(self.vault.values()))

    def test_rotate_token_rejects_partial_vault_options(self):
        code, stdout, stderr = self.run_cli(
            "secrets", "rotate-token", "--vault", str(self.vault.path)
        )
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("--key-file", stderr)
        self.assertFalse(self.vault.path.exists())

    def serve_http(self, *options):
        with (
            patch("yamcps.cli.create_server"),
            patch("yamcps.cli.run_authenticated_http") as run,
        ):
            result = self.run_cli("serve", "--transport", "http", *self.vault_args(), *options)
        return result, run

    def test_serve_warns_on_weak_and_undated_token(self):
        initialize_vault(self.vault)
        self.vault.set("yamcps-server", "bearer-token", "weak-token")
        (code, _, stderr), run = self.serve_http()
        self.assertEqual(code, 0)
        run.assert_called_once()
        self.assertIn("WARNING yamcps.cli: HTTP Bearer token is weak", stderr)
        self.assertIn("creation date is unknown", stderr)
        self.assertNotIn("weak-token", stderr)
        self.assertNotIn("weak-token", self.log.read_text(encoding="utf-8"))

    def test_serve_warns_on_old_token_with_configurable_threshold(self):
        rotate_bearer_token(self.vault, now=datetime.now(UTC) - timedelta(days=40))
        (_, _, stderr), _ = self.serve_http("--token-max-age", "30")
        self.assertIn("days old (limit: 30)", stderr)
        (_, _, stderr), _ = self.serve_http()
        self.assertNotIn("WARNING", stderr)
        (_, _, stderr), _ = self.serve_http("--token-max-age", "0")
        self.assertNotIn("WARNING", stderr)

    def test_invalid_token_max_age_is_usage_error(self):
        for value in ("-1", "soon"):
            with self.subTest(value=value):
                (code, _, stderr), run = self.serve_http("--token-max-age", value)
                self.assertEqual(code, 2)
                self.assertIn("--token-max-age", stderr)
                run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
