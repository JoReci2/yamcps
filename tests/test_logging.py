"""CLI verbosity and shared connector logging regressions."""

import contextlib
import io
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mcp import Client, StdioServerParameters

from yamcps.cli import main
from yamcps.connectors import ConnectorError
from yamcps.server import create_server


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        home = patch("pathlib.Path.home", return_value=Path(self.directory.name))
        home.start()
        self.addCleanup(home.stop)
        self.root = logging.getLogger()
        self.handlers = self.root.handlers[:]
        self.level = self.root.level
        self.engine_level = logging.getLogger("yamcps").level
        # Keep the test runner's handlers open when the CLI replaces them.
        self.root.handlers = []

    def tearDown(self):
        for handler in self.root.handlers:
            handler.close()
        self.root.handlers = self.handlers
        self.root.setLevel(self.level)
        logging.getLogger("yamcps").setLevel(self.engine_level)

    def run_cli(self, debug, transport="stdio", options=()):
        stderr, stdout = io.StringIO(), io.StringIO()

        server = Mock()

        def compose(*args, **kwargs):
            logging.getLogger("yamcps.server").debug("engine detail")
            logger = logging.getLogger("yamcps.connectors.external")
            logger.debug("connector detail")
            logger.info("connector event")
            logging.getLogger("httpx").debug("third party payload")
            return server

        argv = ["yamcps", "serve", "--transport", transport]
        argv.extend(options)
        if debug:
            argv.append("--debug")
        with (
            patch("sys.argv", argv),
            patch("yamcps.cli.create_server", side_effect=compose),
            patch("yamcps.cli._select_vault"),
            patch("yamcps.cli.load_bearer_token", return_value="test-token"),
            patch("yamcps.cli.token_warnings", return_value=[]),
            patch("yamcps.cli.run_authenticated_http") as run_http,
            contextlib.redirect_stderr(stderr),
            contextlib.redirect_stdout(stdout),
        ):
            main()
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("INFO yamcps.connectors.external: connector event", stderr.getvalue())
        self.assertNotIn("third party payload", stderr.getvalue())
        if transport == "http":
            host = options[options.index("--ip") + 1] if "--ip" in options else "127.0.0.1"
            run_http.assert_called_once_with(
                server, host=host, port=8000, token="test-token", allowed_origins=[]
            )
            server.run.assert_not_called()
        else:
            server.run.assert_called_once_with(transport="stdio")
            run_http.assert_not_called()
        return stderr.getvalue()

    def test_debug_both_transports_and_reset(self):
        for transport in ("stdio", "http"):
            debug = self.run_cli(True, transport)
            self.assertIn("DEBUG yamcps.server: engine detail", debug)
            self.assertIn("DEBUG yamcps.connectors.external: connector detail", debug)
            normal = self.run_cli(False, transport)
            self.assertNotIn("engine detail", normal)
            self.assertNotIn("connector detail", normal)

    def test_http_listen_ip(self):
        for address in ("192.0.2.1", "::1"):
            with self.subTest(address=address):
                self.run_cli(False, "http", options=("--ip", address))
        for address in ("0.0.0.0", "::"):
            with self.subTest(address=address):
                self.run_cli(False, "http", options=("--ip", address, "--allow-remote"))

    def test_stdio_accepts_ip_without_changing_transport(self):
        self.run_cli(False, options=("--ip", "192.0.2.1"))

    def test_invalid_ip_rejected_before_loading_plugins(self):
        for address in ("localhost", "256.1.1.1", "http://127.0.0.1", ""):
            with (
                self.subTest(address=address),
                patch("yamcps.cli.create_server") as create,
                self.assertRaises(SystemExit) as caught,
            ):
                self.run_cli(False, "http", options=("--ip", address))
            self.assertEqual(caught.exception.code, 2)
            create.assert_not_called()

    def test_default_file_and_rotation(self):
        self.run_cli(False)
        path = Path(self.directory.name) / ".config/yamcps/yamcps.log"
        self.assertIn("connector event", path.read_text(encoding="utf-8"))
        handler = self.root.handlers[1]
        self.assertEqual(handler.maxBytes, 1_000_000)
        self.assertEqual(handler.backupCount, 5)

    def test_custom_path_level_and_rotation(self):
        path = Path(self.directory.name) / "nested/custom.log"
        self.run_cli(
            False,
            options=(
                "--log-path",
                str(path),
                "--log-level",
                "debug",
                "--log-rotation",
                "300",
            ),
        )
        logger = logging.getLogger("yamcps.connectors.external")
        for _ in range(20):
            logger.debug("rotation event " * 4)
        self.assertIn("DEBUG", path.read_text(encoding="utf-8"))
        self.assertTrue(path.with_suffix(".log.1").exists())
        self.assertTrue(path.with_suffix(".log.5").exists())
        self.assertFalse(path.with_suffix(".log.6").exists())

    def test_explicit_level_overrides_debug(self):
        path = Path(self.directory.name) / "level.log"
        server = Mock()
        with (
            patch(
                "sys.argv",
                ["yamcps", "--log-path", str(path), "--log-level", "ERROR", "serve", "--debug"],
            ),
            patch("yamcps.cli.create_server", return_value=server),
            patch("yamcps.cli._select_vault"),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            main()
        self.assertEqual(logging.getLogger("yamcps").level, logging.ERROR)
        self.assertEqual(path.read_text(encoding="utf-8"), "")

    def test_invalid_rotation_and_level(self):
        for options in (("--log-rotation", "0"), ("--log-rotation", "bad"), ("--log-level", "bad")):
            with self.subTest(options=options), self.assertRaises(SystemExit) as caught:
                self.run_cli(False, options=options)
            self.assertEqual(caught.exception.code, 2)

    def test_unwritable_file_stops_before_server_creation(self):
        path = Path(self.directory.name)
        with (
            patch("sys.argv", ["yamcps", "serve", "--log-path", str(path)]),
            patch("yamcps.cli.create_server") as create,
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            self.assertRaises(SystemExit) as caught,
        ):
            main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("cannot open log file", stderr.getvalue())
        create.assert_not_called()

    def test_startup_logs_do_not_include_config_or_secret_values(self):
        with self.assertLogs("yamcps", level="DEBUG") as captured:
            create_server(
                ["demo"],
                config_values={"demo.endpoint": "private-config-marker"},
                secret_values={"demo.token": "private-secret-marker"},
            )
        output = "\n".join(captured.output)
        for stage in (
            "Loading connector demo",
            "Configuring connector demo",
            "Registering handlers",
        ):
            self.assertIn(stage, output)
        self.assertNotIn("private-config-marker", output)
        self.assertNotIn("private-secret-marker", output)

    def test_failed_hook_identifies_stage_without_logging_exception_payload(self):
        plugin = Mock(id="broken", spec=["id", "register", "configure"])
        plugin.configure.side_effect = RuntimeError("private-exception-marker")
        with (
            patch("yamcps.server.load", return_value=[plugin]),
            self.assertLogs("yamcps", level="DEBUG") as captured,
            self.assertRaisesRegex(ConnectorError, "configuration failed"),
        ):
            create_server(config_values={}, secret_values={})
        output = "\n".join(captured.output)
        self.assertIn("Configuring connector broken", output)
        self.assertNotIn("private-exception-marker", output)


class ConnectorLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_plugin_log_reaches_engine_during_tool_call(self):
        server = create_server(["demo"], config_values={})
        with self.assertLogs("yamcps", level="DEBUG") as captured:
            async with Client(server) as client:
                result = await client.call_tool("demo_echo", {"message": "private-tool-marker"})
        self.assertEqual(result.structured_content, {"result": "private-tool-marker"})
        output = "\n".join(captured.output)
        self.assertIn("yamcps.connectors.demo:Handling demo_echo", output)
        self.assertNotIn("private-tool-marker", output)

    async def test_debug_stdio_preserves_protocol(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        target = StdioServerParameters(
            command=sys.executable,
            env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
            args=[
                "-m",
                "yamcps",
                "serve",
                "--connector",
                "demo",
                "--debug",
                "--log-path",
                str(Path(directory.name) / "stdio.log"),
            ],
        )
        async with Client(target) as client:
            result = await client.call_tool("demo_echo", {"message": "stdio payload"})
        self.assertEqual(result.structured_content, {"result": "stdio payload"})
