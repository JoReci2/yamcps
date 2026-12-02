"""Generated MCP client configurations for Windows and Unix installations."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yamcps.cli import main
from yamcps.client_config import (
    ClientConfigError,
    http_config,
    http_url,
    render,
    serve_arguments,
    server_command,
    stdio_config,
)

WINDOWS_PYTHON = r"C:\Users\Jo Doe\proj\.venv\Scripts\python.exe"
WINDOWS_SCRIPT = r"C:\Users\Jo Doe\proj\.venv\Scripts\yamcps.exe"
UNIX_PYTHON = "/home/jo/proj/.venv/bin/python"


class ServerCommandTests(unittest.TestCase):
    def test_windows_script_next_to_interpreter(self):
        seen = []

        def exists(path):
            seen.append(path)
            return True

        self.assertEqual(
            server_command(WINDOWS_PYTHON, windows=True, exists=exists), (WINDOWS_SCRIPT, [])
        )
        self.assertEqual(seen, [WINDOWS_SCRIPT])

    def test_unix_script_next_to_interpreter(self):
        command = server_command(UNIX_PYTHON, windows=False, exists=lambda _: True)
        self.assertEqual(command, ("/home/jo/proj/.venv/bin/yamcps", []))

    def test_module_fallback_without_console_script(self):
        for executable, windows in ((WINDOWS_PYTHON, True), (UNIX_PYTHON, False)):
            with self.subTest(windows=windows):
                command = server_command(executable, windows=windows, exists=lambda _: False)
                self.assertEqual(command, (executable, ["-m", "yamcps"]))

    def test_relative_or_unknown_interpreter_is_rejected(self):
        for executable, windows in (("", False), ("python", False), (r"venv\python.exe", True)):
            with self.subTest(executable=executable), self.assertRaises(ClientConfigError):
                server_command(executable, windows=windows, exists=lambda _: True)


class ConfigTests(unittest.TestCase):
    def test_windows_stdio_json_round_trips_backslashes(self):
        args = serve_arguments(
            connectors=["github", "demo"],
            config_file=r"C:\cfg\config.json",
            vault=(r"C:\v\secrets.yamcps-vault", r"D:\k\master.yamcps-key"),
        )
        text = render(stdio_config("mcpServers", "yamcps", WINDOWS_SCRIPT, args))
        self.assertIn(r"C:\\Users\\Jo Doe", text)
        server = json.loads(text)["mcpServers"]["yamcps"]
        self.assertEqual(server["command"], WINDOWS_SCRIPT)
        self.assertEqual(
            server["args"],
            [
                "serve",
                "--connector",
                "github",
                "--connector",
                "demo",
                "--config-file",
                r"C:\cfg\config.json",
                "--vault",
                r"C:\v\secrets.yamcps-vault",
                "--key-file",
                r"D:\k\master.yamcps-key",
            ],
        )

    def test_unix_stdio_formats(self):
        mcp = json.loads(render(stdio_config("mcpServers", "x", "/bin/yamcps", ["serve"])))
        self.assertEqual(mcp, {"mcpServers": {"x": {"command": "/bin/yamcps", "args": ["serve"]}}})
        vscode = json.loads(render(stdio_config("vscode", "x", "/bin/yamcps", ["serve"])))
        self.assertEqual(
            vscode,
            {"servers": {"x": {"type": "stdio", "command": "/bin/yamcps", "args": ["serve"]}}},
        )

    def test_http_never_embeds_a_token(self):
        url = http_url("127.0.0.1", 8000)
        mcp = json.loads(render(http_config("mcpServers", "yamcps", url)))
        server = mcp["mcpServers"]["yamcps"]
        self.assertEqual(server["url"], "http://127.0.0.1:8000/mcp")
        self.assertEqual(server["headers"], {"Authorization": "Bearer <token>"})
        vscode = json.loads(render(http_config("vscode", "yamcps", url)))
        self.assertEqual(vscode["inputs"][0]["id"], "yamcps-bearer-token")
        self.assertTrue(vscode["inputs"][0]["password"])
        self.assertEqual(
            vscode["servers"]["yamcps"]["headers"]["Authorization"],
            "Bearer ${input:yamcps-bearer-token}",
        )

    def test_http_url_validation(self):
        self.assertEqual(http_url("::1", 9000), "http://[::1]:9000/mcp")
        for ip, port in (("0.0.0.0", 8000), ("::", 8000), ("localhost", 8000), ("::1", 0)):
            with self.subTest(ip=ip, port=port), self.assertRaises(ClientConfigError):
                http_url(ip, port)

    def test_http_serve_arguments(self):
        self.assertEqual(
            serve_arguments(transport="http", ip="::1", port=9000),
            ["serve", "--transport", "http", "--ip", "::1", "--port", "9000"],
        )


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        home = patch("pathlib.Path.home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)

    def run_cli(self, *options):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("sys.argv", ["yamcps", "client-config", *options]),
            patch("yamcps.cli._configure_logging"),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            main()
        return stdout.getvalue(), stderr.getvalue()

    def test_stdio_uses_absolute_current_installation(self):
        with patch("yamcps.cli.os.name", "posix"), patch("sys.executable", UNIX_PYTHON):
            with patch("yamcps.cli.os.path.isfile", return_value=True):
                out, err = self.run_cli("--connector", "demo", "--name", "local")
        config = json.loads(out)
        self.assertEqual(
            config,
            {
                "mcpServers": {
                    "local": {
                        "command": "/home/jo/proj/.venv/bin/yamcps",
                        "args": ["serve", "--connector", "demo"],
                    }
                }
            },
        )
        self.assertEqual(err, "")

    def test_relative_paths_become_absolute(self):
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            out, _ = self.run_cli(
                "--config-file", "cfg.json", "--vault", "v.yamcps-vault", "--key-file", "~/k"
            )
        args = json.loads(out)["mcpServers"]["yamcps"]["args"]
        self.assertTrue(os.path.isabs(json.loads(out)["mcpServers"]["yamcps"]["command"]))
        for flag in ("--config-file", "--vault", "--key-file"):
            self.assertTrue(os.path.isabs(args[args.index(flag) + 1]))
        self.assertEqual(args[args.index("--key-file") + 1], str(self.home / "k"))

    def test_windows_http_hint_quotes_paths_and_hides_token(self):
        with (
            patch("yamcps.cli.os.name", "nt"),
            patch("sys.executable", WINDOWS_PYTHON),
            patch("yamcps.cli.os.path.isfile", return_value=True),
            patch("yamcps.cli.load_bearer_token") as load_token,
        ):
            out, err = self.run_cli("--transport", "http", "--port", "8123")
        load_token.assert_not_called()
        server = json.loads(out)["mcpServers"]["yamcps"]
        self.assertEqual(server["url"], "http://127.0.0.1:8123/mcp")
        self.assertIn(f'"{WINDOWS_SCRIPT}" serve --transport http --ip 127.0.0.1', err)
        self.assertIn("secrets.yamcps-vault", err)
        self.assertIn("--connector yamcps-server --name bearer-token", err)
        self.assertIn("secrets rotate-token", err)
        self.assertIn("Replace <token>", err)

    def test_http_on_network_address_reminds_https(self):
        _, err = self.run_cli("--transport", "http", "--ip", "192.168.1.10")
        self.assertIn("--ip 192.168.1.10", err)
        self.assertIn("Warning: HTTP listens on 192.168.1.10", err)
        self.assertIn("HTTPS", err)
        _, err = self.run_cli("--transport", "http")
        self.assertNotIn("Warning", err)

    def test_vscode_http_with_custom_vault(self):
        out, err = self.run_cli(
            "--transport", "http", "--format", "vscode", "--vault", "a b", "--key-file", "k"
        )
        self.assertIn("inputs", json.loads(out))
        self.assertIn("--vault", err)
        self.assertIn("VS Code prompts", err)

    def test_errors_exit_without_output(self):
        for options in (("--vault", "only"), ("--transport", "http", "--ip", "0.0.0.0")):
            with self.subTest(options=options):
                with self.assertRaises(SystemExit) as raised:
                    self.run_cli(*options)
                self.assertEqual(raised.exception.code, 2)

    def test_unsupported_format_is_rejected(self):
        with self.assertRaises(SystemExit):
            self.run_cli("--format", "claude")


if __name__ == "__main__":
    unittest.main()
