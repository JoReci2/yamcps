"""Plugin index parsing, compatibility, offline fetching and `connectors search`."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from yamcps.cli import main
from yamcps.plugin_index import (
    DEFAULT_INDEX_URL,
    MAX_INDEX_BYTES,
    IndexedPlugin,
    InstallSource,
    PluginIndexError,
    bundled_index,
    fetch_index,
    parse_index,
    parse_install,
    parse_requirement,
    read_index,
    search,
    version_satisfies,
)


def entry(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": "my-api",
        "package": "yamcps-my-api",
        "description": "Example API connector",
        "repository": "https://example.invalid/yamcps-my-api",
        "yamcps": ">=0.5.0,<0.6",
        "api_version": 1,
        "keywords": ["example"],
    }
    values.update(overrides)
    return values


def document(*entries: dict[str, Any], form: Any = 1) -> str:
    return json.dumps({"format": form, "plugins": list(entries)})


class FakeResponse(io.BytesIO):
    pass


class RecordingOpener:
    def __init__(self, payload: bytes = b"", error: OSError | None = None) -> None:
        self.payload = payload
        self.error = error
        self.calls: list[tuple[Any, float]] = []

    def __call__(self, request: Any, *, timeout: float) -> FakeResponse:
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        return FakeResponse(self.payload)


class RequirementTests(unittest.TestCase):
    def test_ranges(self) -> None:
        cases = {
            ("0.5.0", ">=0.5.0,<0.6"): True,
            ("0.5.3", ">=0.5.0,<0.6"): True,
            ("0.6.0", ">=0.5.0,<0.6"): False,
            ("0.4.9", ">=0.5.0,<0.6"): False,
            ("0.5.0.dev1+gabc", ">=0.5,<0.6"): True,
            ("1.0", "==1.0.0"): True,
            ("1.0.1", "!=1.0.1"): False,
            ("1.2", ">1.1, <=1.2"): True,
            ("unknown", ">=0.5"): None,
        }
        for (version, requirement), expected in cases.items():
            with self.subTest(version=version, requirement=requirement):
                self.assertIs(version_satisfies(version, requirement), expected)

    def test_invalid_ranges(self) -> None:
        for requirement in ("", "0.5", "~=0.5", ">=0.5,", ">=a"):
            with self.subTest(requirement=requirement):
                with self.assertRaises(PluginIndexError):
                    parse_requirement(requirement)


class ParseTests(unittest.TestCase):
    def test_bundled_index_is_valid_and_sorted(self) -> None:
        plugins = parse_index(bundled_index())
        identifiers = [plugin.id for plugin in plugins]
        self.assertEqual(identifiers, sorted(identifiers))
        self.assertTrue({"arr", "docs", "extras"} <= set(identifiers))
        for plugin in plugins:
            with self.subTest(plugin=plugin.id):
                self.assertEqual(plugin.package, f"yamcps-{plugin.id}")
                self.assertTrue(plugin.repository.startswith("https://github.com/"))

    def test_unknown_keys_are_ignored(self) -> None:
        text = json.dumps({"format": 1, "updated": "x", "plugins": [entry(extra=True)]})
        self.assertEqual(parse_index(text)[0].keywords, ("example",))

    def test_keywords_are_optional(self) -> None:
        values = entry()
        del values["keywords"]
        self.assertEqual(parse_index(document(values))[0].keywords, ())

    def test_invalid_documents(self) -> None:
        cases = {
            "not json": "invalid JSON",
            "[]": "'plugins' list",
            json.dumps({"format": 1}): "'plugins' list",
            document(form="1"): "'format' must be",
            document(form=True): "'format' must be",
            document(form=2): "format 2 requires a newer yamcps",
            document("x"): "#1 must be an object",
            document({"id": "x"}): "missing package",
            document(entry(id="My_Api")): "id must be kebab-case",
            document(entry(package="my-api")): "yamcps-<name>",
            document(entry(repository="http://example.invalid")): "https URL",
            document(entry(description=" ")): "description must be a non-empty",
            document(entry(yamcps="latest")): "invalid version range",
            document(entry(api_version=True)): "api_version must be",
            document(entry(api_version=0)): "api_version must be",
            document(entry(keywords="x")): "keywords must be",
            document(entry(), entry()): "duplicate plugin id: my-api",
        }
        for text, message in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(PluginIndexError, message):
                    parse_index(text)


class InstallSourceTests(unittest.TestCase):
    def test_default_is_pypi(self) -> None:
        plugin = parse_index(document(entry()))[0]
        self.assertEqual(plugin.install, InstallSource())
        self.assertEqual(plugin.install_command(), "pip install yamcps-my-api")

    def test_internal_index(self) -> None:
        install = {"source": "index", "url": "https://pypi.corp.example/simple"}
        plugin = parse_index(document(entry(install=install)))[0]
        self.assertEqual(
            plugin.install_command(),
            "pip install --index-url https://pypi.corp.example/simple yamcps-my-api",
        )

    def test_git_repository_with_and_without_ref(self) -> None:
        url = "https://git.corp.example/team/yamcps-my-api.git"
        tagged = parse_install({"source": "git", "url": url, "ref": "v1.2.0"})
        self.assertEqual(
            tagged.command("yamcps-my-api"),
            f"pip install 'yamcps-my-api @ git+{url}@v1.2.0'",
        )
        self.assertEqual(
            parse_install({"source": "git", "url": url}).command("yamcps-my-api"),
            f"pip install 'yamcps-my-api @ git+{url}'",
        )

    def test_top_level_default_and_entry_override(self) -> None:
        text = json.dumps(
            {
                "format": 1,
                "install": {"source": "index", "url": "https://pypi.corp.example/simple"},
                "plugins": [entry(), entry(id="public", install={"source": "pypi"})],
            }
        )
        sources = {plugin.id: plugin.install.source for plugin in parse_index(text)}
        self.assertEqual(sources, {"my-api": "index", "public": "pypi"})

    def test_url_with_shell_characters_is_quoted(self) -> None:
        install = parse_install({"source": "index", "url": "https://corp.example/simple?a=1&b=2"})
        self.assertIn("'https://corp.example/simple?a=1&b=2'", install.command("yamcps-x"))

    def test_invalid_sources(self) -> None:
        cases = {
            "x": "install must be an object",
            json.dumps({"source": "conda"}): "source must be one of pypi, index, git",
            json.dumps({"source": "index"}): "url must be a non-empty string",
            json.dumps({"source": "index", "url": "http://corp.example"}): "https URL",
            json.dumps({"source": "git", "url": "https://"}): "https URL",
            json.dumps({"source": "git", "url": "https://user:token@corp.example/r.git"}): (
                "must not contain credentials"
            ),
            json.dumps({"source": "git", "url": "https://corp.example/r.git", "ref": "-x"}): (
                "ref must be"
            ),
            json.dumps({"source": "git", "url": "https://corp.example/r.git", "ref": 3}): (
                "ref must be"
            ),
        }
        for raw, message in cases.items():
            value = raw if raw == "x" else json.loads(raw)
            with self.subTest(message=message):
                with self.assertRaisesRegex(PluginIndexError, message):
                    parse_install(value)

    def test_invalid_entry_source_names_the_plugin(self) -> None:
        with self.assertRaisesRegex(PluginIndexError, "plugin #1: install: source"):
            parse_index(document(entry(install={"source": "ftp"})))


class SearchAndStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plugins = parse_index(
            document(
                entry(),
                entry(
                    id="media", package="yamcps-media", description="Sonarr and Radarr", keywords=[]
                ),
            )
        )

    def test_search_matches_every_word_case_insensitively(self) -> None:
        self.assertEqual([p.id for p in search(self.plugins, "SONARR radarr")], ["media"])
        self.assertEqual([p.id for p in search(self.plugins, "example")], ["my-api"])
        self.assertEqual([p.id for p in search(self.plugins, "yamcps-my")], ["my-api"])
        self.assertEqual(len(search(self.plugins)), 2)
        self.assertEqual(search(self.plugins, "sonarr example"), [])

    def test_status(self) -> None:
        plugin = search(self.plugins, "my-api")[0]
        self.assertEqual(plugin.status("0.5.1"), "compatible")
        self.assertEqual(plugin.status("0.5.1", {"my-api"}), "installed")
        self.assertEqual(plugin.status("0.6.0", {"my-api"}), "yamcps mismatch")
        self.assertEqual(plugin.status("unknown"), "unknown")
        future = IndexedPlugin(**{**plugin.__dict__, "api_version": 2})
        self.assertEqual(future.status("0.5.1"), "API 2 unsupported")


class FetchTests(unittest.TestCase):
    def test_fetch_uses_https_with_timeout(self) -> None:
        opener = RecordingOpener(document(entry()).encode())
        text = fetch_index(opener=opener, timeout=3)
        self.assertEqual(parse_index(text)[0].id, "my-api")
        request, timeout = opener.calls[0]
        self.assertEqual(request.full_url, DEFAULT_INDEX_URL)
        self.assertEqual(timeout, 3)

    def test_fetch_rejects_plain_http_without_calling_the_network(self) -> None:
        opener = RecordingOpener()
        with self.assertRaisesRegex(PluginIndexError, "must use https"):
            fetch_index("http://example.invalid/index.json", opener=opener)
        self.assertEqual(opener.calls, [])

    def test_fetch_errors(self) -> None:
        cases = {
            "cannot download": RecordingOpener(error=OSError("offline")),
            "exceeds": RecordingOpener(b" " * (MAX_INDEX_BYTES + 1)),
            "not UTF-8": RecordingOpener(b"\xff"),
        }
        for message, opener in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(PluginIndexError, message):
                    fetch_index(opener=opener)

    def test_read_index_sources(self) -> None:
        self.assertEqual(read_index(), bundled_index())
        opener = RecordingOpener(b"{}")
        self.assertEqual(read_index("https://example.invalid/i.json", opener=opener), "{}")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.json"
            path.write_text("[]", encoding="utf-8")
            self.assertEqual(read_index(str(path)), "[]")
            with self.assertRaisesRegex(PluginIndexError, "cannot read"):
                read_index(str(path.with_name("missing.json")))

    def test_bundled_and_local_reads_never_open_a_connection(self) -> None:
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            parse_index(read_index())


class SearchCommandTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> tuple[str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("sys.argv", ["yamcps", "--log-path", f"{directory}/y.log", *arguments]),
            patch.dict(os.environ, {"NO_COLOR": "1"}),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            main()
        return stdout.getvalue(), stderr.getvalue()

    def test_search_bundled_index_offline(self) -> None:
        with (
            patch("urllib.request.urlopen", side_effect=AssertionError("network")),
            patch("yamcps.cli.package_version", return_value="0.4.2"),
        ):
            output, _ = self.run_cli("connectors", "search", "sonarr")
        header, row = output.splitlines()
        self.assertEqual(
            header.split("\t")[:5], ["Connector", "Package", "yamcps", "API", "Status"]
        )
        self.assertEqual(
            row.split("\t")[:5], ["arr", "yamcps-arr", ">=0.4.0,<0.5", "1", "compatible"]
        )

    def test_search_without_match(self) -> None:
        output, errors = self.run_cli("connectors", "search", "no-such-plugin")
        self.assertEqual(output.splitlines(), [output.splitlines()[0]])
        self.assertIn("No plugin matches 'no-such-plugin'", errors)

    def test_search_local_index_marks_installed_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.json"
            path.write_text(document(entry(id="demo", package="yamcps-demo")), encoding="utf-8")
            with patch("yamcps.cli.package_version", return_value="0.5.0"):
                output, _ = self.run_cli("connectors", "search", "--index", str(path))
        self.assertIn("\tinstalled\t", output.splitlines()[1])
        self.assertTrue(output.splitlines()[1].endswith("\tpip install yamcps-demo"))

    def test_remote_search_uses_the_default_url(self) -> None:
        with patch("yamcps.cli.read_index", return_value=document(entry())) as read:
            output, _ = self.run_cli("connectors", "search", "--remote")
        read.assert_called_once_with(DEFAULT_INDEX_URL)
        self.assertIn("my-api", output)

    def test_invalid_index_exits_with_message(self) -> None:
        with patch("yamcps.cli.read_index", return_value="{"):
            with self.assertRaises(SystemExit) as raised:
                self.run_cli("connectors", "search")
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
