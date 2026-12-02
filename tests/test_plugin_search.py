"""Plugin search on pip-configured package indexes, fully offline."""

import base64
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from typing import Any
from unittest.mock import patch

from yamcps.cli import main
from yamcps.plugin_search import (
    MAX_PAGE_BYTES,
    PYPI_SIMPLE_URL,
    IndexConfig,
    PackageIndex,
    PluginSearchError,
    PublishedPlugin,
    index_config,
    normalize,
    pip_settings,
    search,
    version_satisfies,
    yamcps_requirement,
)

JSON_TYPE = "application/vnd.pypi.simple.v1+json"
INTERNAL = "https://pypi.corp.example/simple/"

ARR_METADATA = """\
Metadata-Version: 2.4
Name: yamcps-arr
Version: 0.3.0
Summary: Unified Sonarr and Radarr connector
Keywords: yamcps,yamcps-api-1,media
Project-URL: Repository, https://git.example/yamcps-arr
Requires-Dist: yamcps>=0.5.0,<0.6
Requires-Dist: httpx<1,>=0.28
Requires-Dist: pytest; extra == 'dev'
"""


class Response(io.BytesIO):
    def __init__(self, body: bytes, content_type: str) -> None:
        super().__init__(body)
        self.headers = {"Content-Type": content_type}


class FakeIndex:
    """Serve canned answers by URL and record the requests."""

    def __init__(self, pages: dict[str, tuple[Any, str]]) -> None:
        self.pages = pages
        self.requests: list[Any] = []
        self.options: list[dict[str, Any]] = []

    def __call__(self, request: Any, **options: Any) -> Response:
        self.requests.append(request)
        self.options.append(options)
        if request.full_url not in self.pages:
            raise OSError(f"404 {request.full_url}")
        body, content_type = self.pages[request.full_url]
        if not isinstance(body, bytes):
            body = json.dumps(body).encode() if content_type == JSON_TYPE else body.encode()
        return Response(body, content_type)


def json_index(root: str = PYPI_SIMPLE_URL) -> dict[str, tuple[Any, str]]:
    wheel = f"{root}files/yamcps_arr-0.3.0-py3-none-any.whl"
    return {
        root: (
            {
                "meta": {"api-version": "1.1"},
                "projects": [
                    {"name": "requests"},
                    {"name": "yamcps"},
                    {"name": "Yamcps_Arr"},
                    {"name": "yamcps-bare"},
                ],
            },
            JSON_TYPE,
        ),
        f"{root}yamcps-arr/": (
            {
                "files": [
                    {"filename": "yamcps_arr-0.3.0.tar.gz", "url": "files/a.tar.gz"},
                    {
                        "filename": "yamcps_arr-0.2.0-py3-none-any.whl",
                        "url": "files/old.whl",
                        "core-metadata": True,
                    },
                    {
                        "filename": "yamcps_arr-0.4.0rc1-py3-none-any.whl",
                        "url": "files/rc.whl",
                        "core-metadata": True,
                    },
                    {
                        "filename": "yamcps_arr-0.9.0-py3-none-any.whl",
                        "url": "files/yanked.whl",
                        "yanked": "broken",
                    },
                    {
                        "filename": "yamcps_arr-0.3.0-py3-none-any.whl",
                        "url": wheel,
                        "core-metadata": {"sha256": "x"},
                    },
                ]
            },
            JSON_TYPE,
        ),
        f"{wheel}.metadata": (ARR_METADATA, "binary/octet-stream"),
        f"{root}yamcps-bare/": ({"files": []}, JSON_TYPE),
    }


def html_index() -> dict[str, tuple[Any, str]]:
    return {
        INTERNAL: (
            '<html><body><a href="yamcps-docs/">yamcps-docs</a>'
            '<a href="other/">other</a></body></html>',
            "text/html",
        ),
        f"{INTERNAL}yamcps-docs/": (
            '<a href="../../+f/d/yamcps_docs-1.0.0-py3-none-any.whl#sha256=1"'
            ' data-dist-info-metadata="sha256=2">yamcps_docs-1.0.0-py3-none-any.whl</a>'
            '<a href="../../+f/d/yamcps_docs-0.1.0-py3-none-any.whl"'
            ">yamcps_docs-0.1.0-py3-none-any.whl</a>",
            "text/html; charset=utf-8",
        ),
        "https://pypi.corp.example/+f/d/yamcps_docs-1.0.0-py3-none-any.whl#sha256=1.metadata": (
            "Name: yamcps-docs\nVersion: 1.0.0\nSummary: Documents\n"
            "Requires-Dist: yamcps (~=0.5)\n",
            "text/plain",
        ),
    }


class VersionTests(unittest.TestCase):
    def test_ranges(self) -> None:
        cases = {
            ("0.5.0", ">=0.5.0,<0.6"): True,
            ("0.6.0", "<0.6,>=0.5.0"): False,
            ("0.5.0.dev1+gabc", ">=0.5,<0.6"): True,
            ("0.5.3", "~=0.5"): True,
            ("1.0", "~=0.5"): False,
            ("0.5.3", "~=0.5.1"): True,
            ("0.6.0", "~=0.5.1"): False,
            ("2", "~=2"): True,
            ("1.0", "==1.0.0"): True,
            ("1.0.1", "!=1.0.1"): False,
            ("1.2", ">1.1, <=1.2"): True,
            ("0.4", ""): True,
            ("unknown", ">=0.5"): None,
            ("0.5", "==0.5.*"): None,
        }
        for (version, requirement), expected in cases.items():
            with self.subTest(version=version, requirement=requirement):
                self.assertIs(version_satisfies(version, requirement), expected)
        self.assertIsNone(version_satisfies(None, ">=0.5"))

    def test_requirement_extraction(self) -> None:
        self.assertEqual(yamcps_requirement(["httpx", "yamcps[dev]<0.5,>=0.4.0"]), "<0.5,>=0.4.0")
        self.assertEqual(yamcps_requirement(["yamcps (>=0.3, <0.4)"]), ">=0.3,<0.4")
        self.assertEqual(yamcps_requirement(["yamcps"]), "")
        self.assertEqual(yamcps_requirement(['yamcps>=1; python_version >= "3.12"']), ">=1")
        self.assertIsNone(yamcps_requirement(["yamcps>=1; extra == 'dev'", "yamcps-x"]))

    def test_normalize(self) -> None:
        self.assertEqual(normalize("Yamcps_Arr.Plugin"), "yamcps-arr-plugin")


class IndexConfigTests(unittest.TestCase):
    def test_credentials_are_separated_and_hidden(self) -> None:
        config = index_config("https://user:tok%40en@pypi.corp.example:8443/simple")
        self.assertEqual(config.url, "https://pypi.corp.example:8443/simple/")
        self.assertEqual((config.username, config.password), ("user", "tok%40en"))
        self.assertNotIn("tok", repr(config))
        self.assertIn("Authorization", config.headers("https://pypi.corp.example:8443/simple/x/"))
        self.assertNotIn("Authorization", config.headers("https://files.example/x.whl"))

    def test_netrc_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            path = os.path.join(home, ".netrc")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write("machine pypi.corp.example login bot password secret\n")
            os.chmod(path, 0o600)
            with patch.dict(os.environ, {"HOME": home, "NETRC": path}):
                config = index_config(INTERNAL)
                anonymous = index_config("https://other.example/simple/")
        self.assertEqual((config.username, config.password), ("bot", "secret"))
        expected = base64.b64encode(b"bot:secret").decode()
        self.assertEqual(config.headers(INTERNAL)["Authorization"], f"Basic {expected}")
        self.assertEqual(anonymous.username, "")

    def test_rejects_plain_http(self) -> None:
        with self.assertRaisesRegex(PluginSearchError, "https URL: insecure.example"):
            index_config("http://insecure.example/simple")


class PipSettingsTests(unittest.TestCase):
    def runner(self, stdout: str, returncode: int = 0) -> Any:
        def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
            self.assertEqual(command[1:], ["-m", "pip", "config", "list"])
            return subprocess.CompletedProcess(command, returncode, stdout, "")

        return run

    def test_reads_pip_configuration_with_precedence(self) -> None:
        output = "\n".join(
            [
                "global.index-url='https://global.example/simple'",
                "install.index-url='https://install.example/simple'",
                "global.extra-index-url='\\nhttps://a.example/simple\\nhttps://b.example/simple'",
                ":env:.cert='/etc/ssl/corp.pem'",
                "global.timeout='60'",
                "broken line",
                "global.bad=not-a-literal",
            ]
        )
        settings = pip_settings(runner=self.runner(output), environ={})
        self.assertEqual(
            [index.url for index in settings.indexes],
            [
                "https://install.example/simple/",
                "https://a.example/simple/",
                "https://b.example/simple/",
            ],
        )
        self.assertEqual(settings.cert, "/etc/ssl/corp.pem")

    def test_environment_overrides_files(self) -> None:
        output = (
            "global.index-url='https://file.example/simple'\n"
            ":env:.index-url='https://env.example/simple'"
        )
        settings = pip_settings(runner=self.runner(output), environ={})
        self.assertEqual(settings.indexes[0].url, "https://env.example/simple/")

    def test_defaults_to_pypi(self) -> None:
        settings = pip_settings(runner=self.runner(""), environ={})
        self.assertEqual([index.url for index in settings.indexes], [PYPI_SIMPLE_URL])
        self.assertIsNone(settings.cert)

    def test_without_pip_reads_environment(self) -> None:
        def missing(*_: Any, **__: Any) -> Any:
            raise FileNotFoundError("python")

        environ = {
            "PIP_INDEX_URL": INTERNAL,
            "PIP_EXTRA_INDEX_URL": f"{PYPI_SIMPLE_URL} {INTERNAL}",
        }
        for runner in (missing, self.runner("", returncode=1)):
            with self.subTest(runner=runner):
                settings = pip_settings(runner=runner, environ=environ)
                self.assertEqual(
                    [index.url for index in settings.indexes], [INTERNAL, PYPI_SIMPLE_URL]
                )


class SearchTests(unittest.TestCase):
    def test_json_index(self) -> None:
        opener = FakeIndex(json_index())
        index = PackageIndex(index_config(PYPI_SIMPLE_URL), opener=opener)
        arr, bare = search([index])
        self.assertEqual(arr.package, "yamcps-arr")
        self.assertEqual(arr.version, "0.3.0")
        self.assertEqual(arr.yamcps, ">=0.5.0,<0.6")
        self.assertEqual(arr.api_version, 1)
        self.assertEqual(arr.repository, "https://git.example/yamcps-arr")
        self.assertEqual(arr.index, "pypi.org")
        self.assertEqual(arr.connector_id, "arr")
        self.assertEqual(bare, PublishedPlugin("yamcps-bare", "pypi.org"))
        self.assertEqual(opener.requests[0].get_header("Accept").split(",")[0], JSON_TYPE)
        self.assertEqual([p.package for p in search([index], "SONARR radarr")], ["yamcps-arr"])
        self.assertEqual(search([index], "nothing"), [])

    def test_html_index_with_relative_links_and_credentials(self) -> None:
        opener = FakeIndex(html_index())
        index = PackageIndex(
            index_config("https://bot:secret@pypi.corp.example/simple"), opener=opener
        )
        (docs,) = search([index])
        self.assertEqual((docs.version, docs.yamcps, docs.summary), ("1.0.0", "~=0.5", "Documents"))
        self.assertIsNone(docs.api_version)
        self.assertEqual(docs.index, "pypi.corp.example")
        self.assertTrue(all(r.get_header("Authorization") for r in opener.requests))

    def test_first_index_wins_for_duplicates(self) -> None:
        first = PackageIndex(index_config(PYPI_SIMPLE_URL), opener=FakeIndex(json_index()))
        pages = json_index(INTERNAL)
        second = PackageIndex(index_config(INTERNAL), opener=FakeIndex(pages))
        self.assertEqual({p.index for p in search([first, second])}, {"pypi.org"})

    def test_wheel_without_metadata_file(self) -> None:
        pages = json_index()
        pages[f"{PYPI_SIMPLE_URL}yamcps-arr/"] = (
            {"files": [{"filename": "yamcps_arr-1.0-py3-none-any.whl", "url": "x.whl"}]},
            JSON_TYPE,
        )
        index = PackageIndex(index_config(PYPI_SIMPLE_URL), opener=FakeIndex(pages))
        self.assertEqual(
            index.plugin("yamcps-arr"), PublishedPlugin("yamcps-arr", "pypi.org", "1.0")
        )

    def test_custom_ca_bundle_is_passed_to_urlopen(self) -> None:
        opener = FakeIndex(json_index())
        with patch("ssl.create_default_context") as create:
            index = PackageIndex(index_config(PYPI_SIMPLE_URL), opener=opener, cert="/ca.pem")
            index.plugin_names()
        create.assert_called_once_with(cafile="/ca.pem")
        self.assertIs(opener.options[0]["context"], create.return_value)

    def test_errors(self) -> None:
        config = index_config(PYPI_SIMPLE_URL)
        cases = {
            "cannot read": FakeIndex({}),
            "invalid answer": FakeIndex({PYPI_SIMPLE_URL: (b"\xff", JSON_TYPE)}),
            "expected a JSON object": FakeIndex({PYPI_SIMPLE_URL: ([], JSON_TYPE)}),
        }
        for message, opener in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(PluginSearchError, message):
                    PackageIndex(config, opener=opener).plugin_names()
        pages = json_index()
        pages[f"{PYPI_SIMPLE_URL}yamcps-arr/"] = (b" " * (MAX_PAGE_BYTES + 1), "text/html")
        with self.assertRaisesRegex(PluginSearchError, "exceeds"):
            PackageIndex(config, opener=FakeIndex(pages)).plugin("yamcps-arr")
        pages = json_index()
        pages[f"{PYPI_SIMPLE_URL}yamcps-arr/"] = (
            {
                "files": [
                    {
                        "filename": "yamcps_arr-1.0-py3-none-any.whl",
                        "url": "http://plain.example/x.whl",
                        "core-metadata": True,
                    }
                ]
            },
            JSON_TYPE,
        )
        with self.assertRaisesRegex(PluginSearchError, "non-https"):
            PackageIndex(config, opener=FakeIndex(pages)).plugin("yamcps-arr")

    def test_status(self) -> None:
        plugin = PublishedPlugin("yamcps-arr", yamcps=">=0.5,<0.6", api_version=1)
        self.assertEqual(plugin.status("0.5.1"), "compatible")
        self.assertEqual(plugin.status("0.5.1", {"yamcps-arr"}), "installed")
        self.assertEqual(plugin.status("0.6.0", {"yamcps-arr"}), "yamcps mismatch")
        self.assertEqual(plugin.status("unknown"), "unknown")
        self.assertEqual(PublishedPlugin("yamcps-x").status("0.5.0"), "unknown")
        future = PublishedPlugin("yamcps-x", yamcps=">=0.5", api_version=2)
        self.assertEqual(future.status("0.5.1"), "API 2 unsupported")


class SearchCommandTests(unittest.TestCase):
    def run_cli(
        self, *arguments: str, pages: dict[str, tuple[Any, str]], version: Any = "0.5.0"
    ) -> tuple[str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        settings = pip_settings(
            runner=lambda *_, **__: subprocess.CompletedProcess([], 1), environ={}
        )
        real = PackageIndex.__init__

        def offline(self: PackageIndex, config: IndexConfig, **options: Any) -> None:
            real(self, config, **{**options, "opener": FakeIndex(pages)})

        with (
            tempfile.TemporaryDirectory() as directory,
            patch("sys.argv", ["yamcps", "--log-path", f"{directory}/y.log", *arguments]),
            patch.dict(os.environ, {"NO_COLOR": "1"}),
            patch("yamcps.cli.pip_settings", return_value=settings),
            patch.object(PackageIndex, "__init__", offline),
            patch("yamcps.cli_parser.version", return_value=version),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            main()
        return stdout.getvalue(), stderr.getvalue()

    def test_lists_plugins_with_status(self) -> None:
        output, errors = self.run_cli("connectors", "search", "sonarr", pages=json_index())
        header, row = output.splitlines()
        self.assertEqual(
            header.split("\t"),
            ["Package", "Version", "yamcps", "Status", "Description", "Index"],
        )
        self.assertEqual(
            row.split("\t"),
            [
                "yamcps-arr",
                "0.3.0",
                ">=0.5.0,<0.6",
                "compatible",
                "Unified Sonarr and Radarr connector",
                "pypi.org",
            ],
        )
        self.assertIn("Searching pypi.org", errors)

    def test_unknown_fields_and_no_match(self) -> None:
        output, _ = self.run_cli("connectors", "search", "bare", pages=json_index())
        self.assertEqual(
            output.splitlines()[1].split("\t")[:4], ["yamcps-bare", "-", "-", "unknown"]
        )
        _, errors = self.run_cli("connectors", "search", "nothing", pages=json_index())
        self.assertIn("No plugin matches 'nothing'", errors)

    def test_installed_yamcps_without_version_metadata(self) -> None:
        output, _ = self.run_cli("connectors", "search", "sonarr", pages=json_index(), version=None)
        self.assertIn("\tunknown\t", output.splitlines()[1])

    def test_unreachable_index_exits_with_message(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.run_cli("connectors", "search", pages={})
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
