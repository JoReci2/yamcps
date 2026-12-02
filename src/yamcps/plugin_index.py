"""Search the index of yamcps connector plugins, bundled or fetched on request.

The index is a JSON file listing published ``yamcps-*`` plugins with their
repository, the yamcps versions they accept and the connector contract version
they implement. A copy ships with each yamcps release; the latest version is read
from the network only when the caller asks for it explicitly.
"""

import json
import re
import shlex
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from yamcps.connectors import SUPPORTED_PLUGIN_API_VERSIONS

INDEX_FORMAT = 1
"""Highest index format this release can read."""

DEFAULT_INDEX_URL = (
    "https://raw.githubusercontent.com/JoReci2/yamcps/main/src/yamcps/plugin-index.json"
)
"""Latest index on the main branch, read by ``yamcps connectors search --remote``."""

MAX_INDEX_BYTES = 1_000_000
FETCH_TIMEOUT_SECONDS = 10.0

_ID_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_PACKAGE_PATTERN = re.compile(r"yamcps-[a-z0-9]+(?:-[a-z0-9]+)*")
_CLAUSE_PATTERN = re.compile(r"(>=|<=|==|!=|>|<)(\d+(?:\.\d+)*)")
_RELEASE_PATTERN = re.compile(r"\d+(?:\.\d+)*")
_REF_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
_FIELDS = ("id", "package", "description", "repository", "yamcps", "api_version")


class PluginIndexError(Exception):
    """The plugin index cannot be read or does not follow its format."""


INSTALL_SOURCES = ("pypi", "index", "git")
"""Kinds of installation source an index entry can declare."""


@dataclass(frozen=True)
class InstallSource:
    """Where pip installs a plugin from.

    Attributes:
        source: ``pypi`` (public PyPI), ``index`` (internal package index, such as
            devpi, Artifactory or Nexus) or ``git`` (internal or public repository).
        url: HTTPS address of the package index (``index``) or repository (``git``);
            empty for ``pypi``.
        ref: Optional tag, branch or commit for ``git``.
    """

    source: str = "pypi"
    url: str = ""
    ref: str = ""

    def command(self, package: str) -> str:
        """Build the pip command that installs a package from this source.

        An internal index replaces PyPI (``--index-url``) so that a public package
        with the same name cannot be picked instead; it must also serve yamcps and
        the plugin's dependencies, typically as a PyPI proxy.

        Args:
            package: Distribution name, such as ``yamcps-arr``.

        Returns:
            A shell-quoted command line.
        """
        if self.source == "index":
            return f"pip install --index-url {shlex.quote(self.url)} {package}"
        if self.source == "git":
            suffix = f"@{self.ref}" if self.ref else ""
            return "pip install " + shlex.quote(f"{package} @ git+{self.url}{suffix}")
        return f"pip install {package}"


def _https_url(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PluginIndexError(f"{where}: url must be a non-empty string")
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise PluginIndexError(f"{where}: url must be an https URL")
    if parts.username is not None or parts.password is not None:
        raise PluginIndexError(
            f"{where}: url must not contain credentials; configure them in pip instead"
        )
    return value.strip()


def parse_install(value: Any, where: str = "install") -> InstallSource:
    """Validate an ``install`` object of the index.

    Args:
        value: Mapping such as ``{"source": "index", "url": "https://..."}``.
        where: Location used in error messages.

    Returns:
        The installation source.

    Raises:
        PluginIndexError: Unknown source, missing or non-HTTPS URL, URL with
            credentials, or invalid ``ref``.
    """
    if not isinstance(value, dict):
        raise PluginIndexError(f"{where} must be an object")
    source = value.get("source", "pypi")
    if source not in INSTALL_SOURCES:
        raise PluginIndexError(f"{where}: source must be one of {', '.join(INSTALL_SOURCES)}")
    if source == "pypi":
        return InstallSource()
    url = _https_url(value.get("url"), where)
    ref = value.get("ref", "")
    if source == "index" or ref == "":
        return InstallSource(source, url)
    if not isinstance(ref, str) or not _REF_PATTERN.fullmatch(ref):
        raise PluginIndexError(f"{where}: ref must be a tag, branch or commit name")
    return InstallSource(source, url, ref)


Opener = Callable[..., BinaryIO]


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


_OPERATORS: dict[str, Callable[[int], bool]] = {
    ">=": lambda order: order >= 0,
    "<=": lambda order: order <= 0,
    "==": lambda order: order == 0,
    "!=": lambda order: order != 0,
    ">": lambda order: order > 0,
    "<": lambda order: order < 0,
}


def parse_requirement(requirement: str) -> list[tuple[str, tuple[int, ...]]]:
    """Parse a version range such as ``>=0.5.0,<0.6``.

    Only comma-separated comparisons of numeric releases are accepted, which keeps
    the index readable without the ``packaging`` library.

    Args:
        requirement: Comma-separated clauses using ``>=``, ``<=``, ``==``, ``!=``,
            ``>`` or ``<``.

    Returns:
        Operator and release pairs.

    Raises:
        PluginIndexError: A clause is empty or malformed.
    """
    clauses = []
    for clause in requirement.split(","):
        match = _CLAUSE_PATTERN.fullmatch(clause.strip())
        if match is None:
            raise PluginIndexError(f"invalid version range {requirement!r}")
        operator, release = match.groups()
        clauses.append((operator, tuple(int(part) for part in release.split("."))))
    return clauses


def version_satisfies(version: str, requirement: str) -> bool | None:
    """Tell whether a yamcps version falls within a range.

    Pre-release and local labels are ignored: ``0.5.0.dev2+gabc`` counts as 0.5.0.

    Args:
        version: Installed version, such as ``0.5.0``.
        requirement: Range accepted by ``parse_requirement()``.

    Returns:
        True or False, or None when the version is not numeric (``unknown``).

    Raises:
        PluginIndexError: The range is malformed.
    """
    clauses = parse_requirement(requirement)
    release = _release(version)
    if release is None:
        return None
    return all(_OPERATORS[operator](_compare(release, bound)) for operator, bound in clauses)


@dataclass(frozen=True)
class IndexedPlugin:
    """One plugin listed in the index.

    Attributes:
        id: Connector identifier and entry point name, such as ``arr``.
        package: Distribution name, such as ``yamcps-arr``.
        description: One-line summary.
        repository: HTTPS URL of the source repository.
        yamcps: yamcps versions accepted by the latest plugin release.
        api_version: Connector contract version implemented by the plugin.
        keywords: Extra search terms.
        install: Installation source, PyPI unless the index says otherwise.
    """

    id: str
    package: str
    description: str
    repository: str
    yamcps: str
    api_version: int
    keywords: tuple[str, ...] = ()
    install: InstallSource = InstallSource()

    def install_command(self) -> str:
        """Return the pip command that installs this plugin.

        Returns:
            A shell-quoted command line.
        """
        return self.install.command(self.package)

    def matches(self, term: str) -> bool:
        """Match a case-insensitive term against names, description and keywords.

        Args:
            term: Search text; an empty term matches every plugin.

        Returns:
            Whether the plugin matches.
        """
        needle = term.strip().casefold()
        haystack = (self.id, self.package, self.description, *self.keywords)
        return all(word in " ".join(haystack).casefold() for word in needle.split())

    def status(self, yamcps_version: str, installed: Iterable[str] = ()) -> str:
        """Summarise compatibility with the running yamcps.

        Args:
            yamcps_version: Installed yamcps version.
            installed: Identifiers of the connectors already installed.

        Returns:
            ``installed``, ``compatible``, ``unknown`` (version not numeric),
            ``yamcps mismatch`` (outside the ``yamcps`` range) or
            ``API <n> unsupported``.
        """
        if self.api_version not in SUPPORTED_PLUGIN_API_VERSIONS:
            return f"API {self.api_version} unsupported"
        satisfied = version_satisfies(yamcps_version, self.yamcps)
        if satisfied is False:
            return "yamcps mismatch"
        if self.id in installed:
            return "installed"
        return "compatible" if satisfied else "unknown"


def _text(entry: dict[str, Any], key: str, position: int) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PluginIndexError(f"plugin #{position}: {key} must be a non-empty string")
    return value.strip()


def _plugin(entry: Any, position: int, default: InstallSource) -> IndexedPlugin:
    if not isinstance(entry, dict):
        raise PluginIndexError(f"plugin #{position} must be an object")
    missing = [key for key in _FIELDS if key not in entry]
    if missing:
        raise PluginIndexError(f"plugin #{position}: missing {', '.join(missing)}")
    identifier = _text(entry, "id", position)
    package = _text(entry, "package", position)
    repository = _text(entry, "repository", position)
    if not _ID_PATTERN.fullmatch(identifier):
        raise PluginIndexError(f"plugin #{position}: id must be kebab-case")
    if not _PACKAGE_PATTERN.fullmatch(package):
        raise PluginIndexError(f"plugin #{position}: package must be named yamcps-<name>")
    if urlsplit(repository).scheme != "https":
        raise PluginIndexError(f"plugin #{position}: repository must be an https URL")
    requirement = _text(entry, "yamcps", position)
    parse_requirement(requirement)
    api_version = entry["api_version"]
    if isinstance(api_version, bool) or not isinstance(api_version, int) or api_version < 1:
        raise PluginIndexError(f"plugin #{position}: api_version must be a positive integer")
    keywords = entry.get("keywords", [])
    if not isinstance(keywords, list) or not all(isinstance(word, str) for word in keywords):
        raise PluginIndexError(f"plugin #{position}: keywords must be a list of strings")
    install = (
        parse_install(entry["install"], f"plugin #{position}: install")
        if "install" in entry
        else default
    )
    return IndexedPlugin(
        install=install,
        id=identifier,
        package=package,
        description=_text(entry, "description", position),
        repository=repository,
        yamcps=requirement,
        api_version=api_version,
        keywords=tuple(keywords),
    )


def parse_index(text: str) -> list[IndexedPlugin]:
    """Validate an index document.

    Unknown keys are ignored so that newer indexes stay readable. A top-level
    ``install`` object sets the default source of every plugin, which an entry's
    own ``install`` overrides; without either, plugins come from PyPI.

    Args:
        text: JSON document with ``format`` and ``plugins`` keys.

    Returns:
        Plugins sorted by identifier.

    Raises:
        PluginIndexError: The document is not valid JSON, uses a newer format, or
            contains an invalid or duplicate entry.
    """
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PluginIndexError(f"invalid JSON: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(document.get("plugins"), list):
        raise PluginIndexError("expected an object with a 'plugins' list")
    form = document.get("format")
    if isinstance(form, bool) or not isinstance(form, int) or form < 1:
        raise PluginIndexError("'format' must be a positive integer")
    if form > INDEX_FORMAT:
        raise PluginIndexError(f"index format {form} requires a newer yamcps; upgrade yamcps")
    default = parse_install(document["install"]) if "install" in document else InstallSource()
    plugins = [
        _plugin(entry, position, default) for position, entry in enumerate(document["plugins"], 1)
    ]
    identifiers = [plugin.id for plugin in plugins]
    duplicates = sorted({name for name in identifiers if identifiers.count(name) > 1})
    if duplicates:
        raise PluginIndexError(f"duplicate plugin id: {', '.join(duplicates)}")
    return sorted(plugins, key=lambda plugin: plugin.id)


def bundled_index() -> str:
    """Return the index shipped with this yamcps release.

    Returns:
        The JSON document.
    """
    return files("yamcps").joinpath("plugin-index.json").read_text(encoding="utf-8")


def fetch_index(
    url: str = DEFAULT_INDEX_URL,
    *,
    opener: Opener = urllib.request.urlopen,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> str:
    """Download an index over HTTPS. Only called on explicit request.

    Args:
        url: HTTPS address of the JSON document.
        opener: ``urlopen``-compatible callable, replaced in offline tests.
        timeout: Network timeout in seconds.

    Returns:
        The JSON document.

    Raises:
        PluginIndexError: The URL is not HTTPS, the download fails or the document
            exceeds ``MAX_INDEX_BYTES``.
    """
    if urlsplit(url).scheme != "https":
        raise PluginIndexError(f"index URL must use https: {url}")
    # The scheme is checked above: only https URLs reach urllib (Bandit B310).
    request = urllib.request.Request(url, headers={"User-Agent": "yamcps"})  # nosec B310
    try:
        with opener(request, timeout=timeout) as response:
            data = response.read(MAX_INDEX_BYTES + 1)
    except OSError as exc:
        raise PluginIndexError(f"cannot download {url}: {exc}") from exc
    if len(data) > MAX_INDEX_BYTES:
        raise PluginIndexError(f"index at {url} exceeds {MAX_INDEX_BYTES} bytes")
    try:
        return bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PluginIndexError(f"index at {url} is not UTF-8") from exc


def read_index(source: str | None = None, *, opener: Opener = urllib.request.urlopen) -> str:
    """Read an index from the bundled copy, a local file or an HTTPS URL.

    Args:
        source: None for the bundled copy, an ``https://`` URL, or a file path.
        opener: ``urlopen``-compatible callable used for URLs.

    Returns:
        The JSON document.

    Raises:
        PluginIndexError: The source cannot be read.
    """
    if source is None:
        return bundled_index()
    if "://" in source:
        return fetch_index(source, opener=opener)
    try:
        return Path(source).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PluginIndexError(f"cannot read {source}: {exc}") from exc


def search(plugins: Sequence[IndexedPlugin], term: str = "") -> list[IndexedPlugin]:
    """Select the plugins matching every word of a term.

    Args:
        plugins: Parsed index.
        term: Case-insensitive words; empty selects every plugin.

    Returns:
        Matching plugins, in index order.
    """
    return [plugin for plugin in plugins if plugin.matches(term)]
