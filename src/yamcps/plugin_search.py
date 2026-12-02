"""Find published ``yamcps-*`` plugins on the package indexes configured for pip.

The indexes are those pip itself would install from: ``index-url`` and
``extra-index-url`` from pip's configuration files and ``PIP_*`` environment
variables, PyPI otherwise. The search reads their standard Simple repository API
(PEP 503, PEP 691), keeps the projects named ``yamcps-*`` and reads the core
metadata of their latest wheel (PEP 658): summary, keywords, repository and the
yamcps range from ``Requires-Dist``. Nothing is maintained by hand. The network is
only used when the search runs.
"""

import ast
import base64
import json
import netrc
import os
import re
import ssl
import subprocess  # nosec B404
import sys
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from email.parser import HeaderParser
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

from yamcps.connectors import SUPPORTED_PLUGIN_API_VERSIONS

PYPI_SIMPLE_URL = "https://pypi.org/simple/"
"""Index used when pip configures none."""

PLUGIN_PREFIX = "yamcps-"
API_KEYWORD_PREFIX = "yamcps-api-"
"""Keyword prefix declaring the contract version in metadata, such as ``yamcps-api-1``."""

MAX_LISTING_BYTES = 200_000_000
MAX_PAGE_BYTES = 5_000_000
MAX_PLUGINS = 100
TIMEOUT_SECONDS = 60.0

_JSON_TYPE = "application/vnd.pypi.simple.v1+json"
_ACCEPT = f"{_JSON_TYPE}, text/html;q=0.1"
_CLAUSE_PATTERN = re.compile(r"(~=|>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+)*)")
_RELEASE_PATTERN = re.compile(r"\d+(?:\.\d+)*")
_FINAL_VERSION = re.compile(r"\d+(?:\.\d+)*(?:\.post\d+)?")
_REQUIREMENT = re.compile(
    r"yamcps(?![-_.\w])\s*(?:\[[^\]]*\])?\s*\(?([^;)]*)\)?\s*(?:;(.*))?", re.IGNORECASE
)


class PluginSearchError(Exception):
    """The package index cannot be queried or answers in an unexpected format."""


Opener = Callable[..., Any]


def normalize(name: str) -> str:
    """Normalize a project name as PEP 503 does.

    Args:
        name: Project name, such as ``Yamcps_Arr``.

    Returns:
        Lowercase name with runs of ``-``, ``_`` and ``.`` replaced by ``-``.
    """
    return re.sub(r"[-_.]+", "-", name).lower()


def _release(text: str) -> tuple[int, ...] | None:
    match = _RELEASE_PATTERN.match(text.strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group().split("."))


def _compare(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    width = max(len(left), len(right))
    padded_left = left + (0,) * (width - len(left))
    padded_right = right + (0,) * (width - len(right))
    return (padded_left > padded_right) - (padded_left < padded_right)


def _compatible_upper(release: tuple[int, ...]) -> tuple[int, ...]:
    prefix = release[:-1] if len(release) > 1 else release
    return (*prefix[:-1], prefix[-1] + 1)


def version_satisfies(version: str, requirement: str) -> bool | None:
    """Tell whether a yamcps version falls within a range from ``Requires-Dist``.

    Comma-separated comparisons of numeric releases are supported (``~=``, ``>=``,
    ``<=``, ``==``, ``!=``, ``>``, ``<``); pre-release and local labels of the
    installed version are ignored, so ``0.5.0.dev2+gabc`` counts as 0.5.0. An empty
    range accepts every version.

    Args:
        version: Installed version, such as ``0.5.0``.
        requirement: Range such as ``>=0.4.0,<0.5``.

    Returns:
        True or False, or None when the version is not numeric or the range uses
        an unsupported form (wildcards, arbitrary equality).
    """
    release = _release(version)
    clauses = [clause.strip() for clause in requirement.split(",") if clause.strip()]
    if release is None:
        return None
    for clause in clauses:
        match = _CLAUSE_PATTERN.fullmatch(clause)
        if match is None:
            return None
        operator, text = match.groups()
        bound = tuple(int(part) for part in text.split("."))
        order = _compare(release, bound)
        if operator == "~=":
            accepted = order >= 0 and _compare(release, _compatible_upper(bound)) < 0
        else:
            accepted = {
                ">=": order >= 0,
                "<=": order <= 0,
                "==": order == 0,
                "!=": order != 0,
                ">": order > 0,
                "<": order < 0,
            }[operator]
        if not accepted:
            return False
    return True


def yamcps_requirement(requires: Iterable[str]) -> str | None:
    """Extract the yamcps range from ``Requires-Dist`` lines.

    Lines restricted to an extra (``extra == "dev"``) are ignored.

    Args:
        requires: ``Requires-Dist`` values of the core metadata.

    Returns:
        The range without spaces (empty when unbounded), or None when yamcps is not
        a runtime dependency.
    """
    for line in requires:
        match = _REQUIREMENT.fullmatch(line.strip())
        if match is None:
            continue
        specifier, marker = match.groups()
        if marker and "extra" in marker:
            continue
        return ",".join(part.strip() for part in specifier.split(",") if part.strip())
    return None


@dataclass(frozen=True)
class IndexConfig:
    """Package index queried by the search.

    Attributes:
        url: Simple API root without credentials, such as ``https://pypi.org/simple/``.
        username: Optional user taken from the configured URL.
        password: Optional password or token taken from the configured URL.
    """

    url: str
    username: str = ""
    password: str = ""

    def __repr__(self) -> str:
        return f"IndexConfig(url={self.url!r})"

    def headers(self, url: str) -> dict[str, str]:
        """Return the request headers for a URL, with credentials only on the index host.

        Args:
            url: Address about to be requested.

        Returns:
            Headers including ``Authorization`` when credentials apply.
        """
        headers = {"Accept": _ACCEPT, "User-Agent": "yamcps"}
        if self.username and urlsplit(url).netloc == urlsplit(self.url).netloc:
            token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        return headers


def _netrc_credentials(host: str) -> tuple[str, str]:
    try:
        entry = netrc.netrc().authenticators(host)
    except (OSError, netrc.NetrcParseError):
        return "", ""
    if entry is None:
        return "", ""
    return entry[0] or "", entry[2] or ""


def index_config(url: str, *, use_netrc: bool = True) -> IndexConfig:
    """Parse a configured index URL.

    Credentials in the URL (``https://user:token@host/simple/``) or in ``~/.netrc``,
    as pip accepts them, are kept apart so they are only sent to the index host and
    never displayed.

    Args:
        url: Index URL as written in pip's configuration.
        use_netrc: Look up ``~/.netrc`` when the URL has no credentials.

    Returns:
        The index configuration.

    Raises:
        PluginSearchError: The URL is not HTTPS.
    """
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise PluginSearchError(f"index URL must be an https URL: {parts.hostname or url}")
    netloc = parts.hostname + (f":{parts.port}" if parts.port else "")
    path = parts.path if parts.path.endswith("/") else parts.path + "/"
    clean = urlunsplit(("https", netloc, path, "", ""))
    username, password = parts.username or "", parts.password or ""
    if not username and use_netrc:
        username, password = _netrc_credentials(parts.hostname)
    return IndexConfig(clean, username, password)


@dataclass(frozen=True)
class PipSettings:
    """Index settings read from pip's configuration.

    Attributes:
        indexes: ``index-url`` first, then each ``extra-index-url``.
        cert: CA bundle configured with ``cert``, if any.
    """

    indexes: list[IndexConfig] = field(default_factory=list)
    cert: str | None = None


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def _pip_config_values(runner: Runner) -> dict[str, str]:
    try:
        completed = runner(  # nosec B603
            [sys.executable, "-m", "pip", "config", "list"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if completed.returncode != 0:
        return {}
    values = {}
    for line in completed.stdout.splitlines():
        key, separator, raw = line.partition("=")
        if not separator:
            continue
        try:
            value = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            continue
        values[key.strip()] = str(value)
    return values


def _setting(values: Mapping[str, str], environ: Mapping[str, str], name: str) -> str:
    variable = "PIP_" + name.upper().replace("-", "_")
    for key in (f":env:.{name}", f"install.{name}", f"global.{name}"):
        if key in values:
            return values[key]
    return environ.get(variable, "")


def pip_settings(
    *, runner: Runner = subprocess.run, environ: Mapping[str, str] | None = None
) -> PipSettings:
    """Read the indexes pip is configured to install from.

    Runs ``python -m pip config list`` with the current interpreter, which merges
    configuration files and ``PIP_*`` variables. When pip is unavailable, only
    ``PIP_INDEX_URL``, ``PIP_EXTRA_INDEX_URL`` and ``PIP_CERT`` are read. Without any
    configured index, PyPI is used.

    Args:
        runner: ``subprocess.run``-compatible callable, replaced in tests.
        environ: Environment, ``os.environ`` by default.

    Returns:
        The configured indexes and CA bundle.

    Raises:
        PluginSearchError: A configured index URL is not HTTPS.
    """
    environment = os.environ if environ is None else environ
    values = _pip_config_values(runner)
    primary = _setting(values, environment, "index-url") or PYPI_SIMPLE_URL
    extras = _setting(values, environment, "extra-index-url").split()
    urls = list(dict.fromkeys([primary, *extras]))
    cert = _setting(values, environment, "cert") or None
    return PipSettings([index_config(url) for url in urls], cert)


@dataclass(frozen=True)
class PublishedPlugin:
    """A ``yamcps-*`` project found on the index.

    Attributes:
        package: Normalized distribution name, such as ``yamcps-arr``.
        index: Index host the plugin was found on, such as ``pypi.org``.
        version: Latest final version with a wheel, empty when none.
        summary: Metadata summary, empty when unavailable.
        yamcps: yamcps range from ``Requires-Dist``; None when unknown.
        api_version: Contract version from a ``yamcps-api-<n>`` keyword, if any.
        repository: Repository or home page URL, empty when none.
        keywords: Metadata keywords.
    """

    package: str
    index: str = ""
    version: str = ""
    summary: str = ""
    yamcps: str | None = None
    api_version: int | None = None
    repository: str = ""
    keywords: tuple[str, ...] = ()

    @property
    def connector_id(self) -> str:
        """Return the connector identifier implied by the naming convention.

        Returns:
            The package name without ``yamcps-``.
        """
        return self.package.removeprefix(PLUGIN_PREFIX)

    def matches(self, term: str) -> bool:
        """Match every word of a term against the name, summary and keywords.

        Args:
            term: Case-insensitive words; empty matches every plugin.

        Returns:
            Whether the plugin matches.
        """
        haystack = " ".join((self.package, self.summary, *self.keywords)).casefold()
        return all(word in haystack for word in term.casefold().split())

    def status(self, yamcps_version: str, installed: Iterable[str] = ()) -> str:
        """Summarise compatibility with the running yamcps.

        Args:
            yamcps_version: Installed yamcps version.
            installed: Normalized names of the installed distributions.

        Returns:
            ``installed``, ``compatible``, ``yamcps mismatch``,
            ``API <n> unsupported`` or ``unknown``.
        """
        if self.api_version is not None and self.api_version not in SUPPORTED_PLUGIN_API_VERSIONS:
            return f"API {self.api_version} unsupported"
        satisfied = None if self.yamcps is None else version_satisfies(yamcps_version, self.yamcps)
        if satisfied is False:
            return "yamcps mismatch"
        if self.package in installed:
            return "installed"
        return "compatible" if satisfied else "unknown"

    def install_command(self) -> str:
        """Build the pip command installing this plugin.

        pip resolves the package from the same configured indexes as the search.

        Returns:
            A shell-quoted command line.
        """
        return f"pip install {self.package}"


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[dict[str, str | None]] = []
        self._current: dict[str, str | None] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._current = {**dict(attrs), "text": ""}
            self.links.append(self._current)

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._current["text"] = (self._current["text"] or "") + data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._current = None


class PackageIndex:
    """Read-only client of a Simple repository API.

    Args:
        config: Index to query.
        opener: ``urlopen``-compatible callable, replaced in offline tests.
        timeout: Timeout of each request, in seconds.
        cert: CA bundle configured for pip, used instead of the system store.
    """

    def __init__(
        self,
        config: IndexConfig,
        *,
        opener: Opener = urllib.request.urlopen,
        timeout: float = TIMEOUT_SECONDS,
        cert: str | None = None,
    ) -> None:
        self.config = config
        self._opener = opener
        self._timeout = timeout
        self._options: dict[str, Any] = {}
        if cert:
            self._options["context"] = ssl.create_default_context(cafile=cert)

    @property
    def host(self) -> str:
        """Return the index host, without credentials.

        Returns:
            Host name and optional port.
        """
        return urlsplit(self.config.url).netloc

    def _get(self, url: str, limit: int) -> tuple[bytes, str]:
        if urlsplit(url).scheme != "https":
            raise PluginSearchError(f"refusing non-https URL from the index: {url}")
        # Only https URLs reach urllib (checked above), so Bandit B310 does not apply.
        request = urllib.request.Request(url, headers=self.config.headers(url))  # nosec B310
        try:
            with self._opener(request, timeout=self._timeout, **self._options) as response:
                data = response.read(limit + 1)
                content_type = str(response.headers.get("Content-Type", ""))
        except OSError as exc:
            raise PluginSearchError(f"cannot read {url}: {exc}") from exc
        if len(data) > limit:
            raise PluginSearchError(f"response from {url} exceeds {limit} bytes")
        return bytes(data), content_type

    def _page(self, url: str, limit: int) -> dict[str, Any]:
        data, content_type = self._get(url, limit)
        try:
            text = data.decode("utf-8")
            if content_type.split(";")[0].strip() == _JSON_TYPE:
                page = json.loads(text)
                if not isinstance(page, dict):
                    raise ValueError("expected a JSON object")
                return page
        except (UnicodeDecodeError, ValueError) as exc:
            raise PluginSearchError(f"invalid answer from {url}: {exc}") from exc
        parser = _LinkParser()
        parser.feed(text)
        return {"links": parser.links}

    def plugin_names(self) -> list[str]:
        """List the normalized ``yamcps-*`` project names of the index.

        Returns:
            Sorted names, at most ``MAX_PLUGINS``.
        """
        page = self._page(self.config.url, MAX_LISTING_BYTES)
        if "projects" in page:
            names = [str(project.get("name", "")) for project in page["projects"]]
        else:
            names = [str(link.get("text") or "") for link in page["links"]]
        found = sorted({normalize(name) for name in names if name.strip()})
        return [name for name in found if name.startswith(PLUGIN_PREFIX)][:MAX_PLUGINS]

    def _files(self, name: str) -> tuple[str, list[dict[str, Any]]]:
        url = urljoin(self.config.url, f"{name}/")
        page = self._page(url, MAX_PAGE_BYTES)
        if "files" in page:
            return url, [item for item in page["files"] if isinstance(item, dict)]
        files = []
        for link in page["links"]:
            metadata = link.get("data-core-metadata") or link.get("data-dist-info-metadata")
            files.append(
                {
                    "filename": link.get("text") or "",
                    "url": link.get("href") or "",
                    "core-metadata": metadata not in (None, "false"),
                    "yanked": "data-yanked" in link,
                }
            )
        return url, files

    def plugin(self, name: str) -> PublishedPlugin:
        """Read the latest final wheel metadata of a project.

        Args:
            name: Normalized project name.

        Returns:
            The plugin description; fields stay empty when the index offers no wheel
            or no separate metadata file.
        """
        page_url, files = self._files(name)
        wheel = _latest_wheel(name, files)
        if wheel is None:
            return PublishedPlugin(name, self.host)
        version, item = wheel
        if not (item.get("core-metadata") or item.get("dist-info-metadata")):
            return PublishedPlugin(name, self.host, version)
        data, _ = self._get(urljoin(page_url, str(item["url"])) + ".metadata", MAX_PAGE_BYTES)
        text = data.decode("utf-8", errors="replace")
        return _plugin_from_metadata(name, self.host, version, text)


def _latest_wheel(name: str, files: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    stem = name.replace("-", "_")
    best: tuple[tuple[int, ...], str, dict[str, Any]] | None = None
    for item in files:
        filename = str(item.get("filename", ""))
        if item.get("yanked") or not filename.endswith(".whl"):
            continue
        parts = filename[:-4].split("-")
        if len(parts) < 5 or normalize(parts[0]) != normalize(stem):
            continue
        version = parts[1]
        release = _release(version)
        if release is None or not _FINAL_VERSION.fullmatch(version):
            continue
        if best is None or _compare(release, best[0]) > 0:
            best = (release, version, item)
    return None if best is None else (best[1], best[2])


def _repository(urls: Iterable[str], home_page: str) -> str:
    preferred = ("repository", "source", "source code", "homepage", "home")
    labelled = {}
    for value in urls:
        label, _, url = value.partition(",")
        labelled[label.strip().casefold()] = url.strip()
    for label in preferred:
        if labelled.get(label):
            return labelled[label]
    return home_page


def _plugin_from_metadata(name: str, host: str, version: str, text: str) -> PublishedPlugin:
    message = HeaderParser().parsestr(text)
    keywords = tuple(
        word.strip() for word in re.split(r"[,\s]+", message.get("Keywords", "")) if word.strip()
    )
    api_versions = [
        int(word.removeprefix(API_KEYWORD_PREFIX))
        for word in keywords
        if word.startswith(API_KEYWORD_PREFIX) and word.removeprefix(API_KEYWORD_PREFIX).isdigit()
    ]
    return PublishedPlugin(
        package=name,
        index=host,
        version=message.get("Version", version),
        summary=message.get("Summary", "").strip(),
        yamcps=yamcps_requirement(message.get_all("Requires-Dist") or []),
        api_version=max(api_versions) if api_versions else None,
        repository=_repository(message.get_all("Project-URL") or [], message.get("Home-page", "")),
        keywords=keywords,
    )


def search(indexes: Iterable[PackageIndex], term: str = "") -> list[PublishedPlugin]:
    """Find the ``yamcps-*`` plugins matching every word of a term.

    A project present on several indexes is described from the first one, in pip's
    order (``index-url`` then ``extra-index-url``).

    Args:
        indexes: Package index clients.
        term: Case-insensitive words; empty returns every plugin.

    Returns:
        Matching plugins sorted by name.
    """
    found: dict[str, PublishedPlugin] = {}
    for index in indexes:
        for name in index.plugin_names():
            if name not in found:
                found[name] = index.plugin(name)
    return [found[name] for name in sorted(found) if found[name].matches(term)]
