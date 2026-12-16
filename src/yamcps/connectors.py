"""Discover installed plugins without importing unselected connectors."""

import inspect
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from importlib.metadata import EntryPoint, PackageNotFoundError, entry_points, version
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from mcp.server import MCPServer

from yamcps.configs import ConfigSpec, ConnectorConfigs
from yamcps.diagnostics import Check
from yamcps.rag import RagConfig, RagContext
from yamcps.secrets import ConnectorSecrets, SecretSpec

logger = logging.getLogger(__name__)

PLUGIN_API_VERSION = 1
"""Version of the connector contract implemented by this yamcps release."""

SUPPORTED_PLUGIN_API_VERSIONS: tuple[int, ...] = (1,)
"""Contract versions this yamcps release can load, oldest first."""


class Connector(Protocol):
    """Minimal connector contract.

    Plugins should also declare ``api_version = 1`` (see ``PLUGIN_API_VERSION``); a
    missing declaration is accepted as version 1 with a warning.
    """

    id: str

    def register(self, server: MCPServer) -> None: ...


class SecretConsumer(Protocol):
    """Optional connector capability for receiving scoped API credentials."""

    def configure(self, secrets: ConnectorSecrets) -> None:
        """Validate and retain credentials before registering MCP handlers.

        Args:
            secrets: Credential view scoped to this connector.
        """
        ...


class SecretRequirements(Protocol):
    """Optional declaration used by interactive secret configuration."""

    def required_secrets(self) -> Iterable[SecretSpec]:
        """Describe the credentials required by this connector.

        Returns:
            Required fields in the order they should be prompted.
        """
        ...


class ConditionalSecretRequirements(Protocol):
    """Optional configuration-dependent subset of the complete secret catalogue."""

    def required_secrets_for_configs(self, configs: ConnectorConfigs) -> Iterable[SecretSpec]:
        """Select credentials before configuration injection.

        Args:
            configs: Resolved connector settings.

        Returns:
            Unique secrets named in required_secrets(), in prompt order.
        """
        ...


class SkillProvider(Protocol):
    def skill_roots(self) -> Iterable[Path]: ...


class RagProvider(Protocol):
    """Optional paired hooks for receiving core-managed retrieval."""

    def rag_config(self) -> RagConfig:
        """Declare retrieval options without loading models or reading sources.

        Returns:
            Configuration for the connector's index and optional local embeddings.
        """
        ...

    def configure_rag(self, rag: RagContext) -> None:
        """Receive a lazy retrieval context before skills and handlers are registered.

        Args:
            rag: Context scoped by the connector's identifier.
        """
        ...


class PeerConsumer(Protocol):
    """Optional hook giving a connector a read-only view of the other loaded connectors."""

    def configure_peers(self, peers: Mapping[str, "Connector"]) -> None:
        """Discover capabilities of the other connectors before handlers are registered.

        Called once by the server after every connector received its secrets, settings
        and skills, and before any ``register()``. Use duck typing (``getattr``) to find
        an optional capability; never mutate a peer or call its ``register()``.

        Args:
            peers: Read-only mapping of the other loaded connectors, keyed by identifier,
                in load order; this connector is not included.
        """
        ...


class DiagnosticProvider(Protocol):
    """Optional hook adding plugin-specific checks to ``yamcps doctor``."""

    def doctor_checks(self) -> Iterable[Check]:
        """Check local prerequisites without network calls or secret values.

        Called by ``yamcps doctor`` after ``configure_peers()``, without secrets or
        settings injected. The engine prefixes each subject with the connector id.

        Returns:
            Diagnostic lines, such as a missing local model with the command fixing it.
        """
        ...


class ConfigProvider(Protocol):
    """Optional declaration and injection of plaintext plugin settings."""

    def required_configs(self) -> Iterable[ConfigSpec]:
        """Return nonsecret fields; defaults make fields optional.

        Returns:
            Field descriptions with optional plaintext default values.
        """
        ...

    def configure_configs(self, configs: ConnectorConfigs) -> None:
        """Receive resolved settings before RAG/skills/handler registration.

        Args:
            configs: Connector-scoped plaintext values.
        """
        ...


class ConnectorError(ValueError):
    """A plugin cannot safely be loaded."""


def _yamcps_version() -> str:
    try:
        return version("yamcps") or "unknown"
    except PackageNotFoundError:
        return "unknown"


def _supported_text() -> str:
    return ", ".join(str(number) for number in SUPPORTED_PLUGIN_API_VERSIONS)


def plugin_api_version(connector: object) -> int | None:
    """Read the contract version declared by a connector.

    Args:
        connector: Instance returned by a plugin factory.

    Returns:
        The declared ``api_version``, or None when the connector declares none.

    Raises:
        ValueError: The declaration is not a positive integer.
    """
    declared = getattr(connector, "api_version", None)
    if declared is None:
        return None
    if isinstance(declared, bool) or not isinstance(declared, int) or declared < 1:
        raise ValueError(f"api_version must be a positive integer, not {declared!r}")
    return declared


def check_api_version(connector: object) -> int:
    """Check that yamcps can load the contract version declared by a connector.

    A connector without ``api_version`` is treated as version 1 and logged as a
    warning, so plugins written before the declaration existed keep loading.

    Args:
        connector: Instance returned by a plugin factory.

    Returns:
        The effective contract version.

    Raises:
        ValueError: The declaration is invalid or outside the supported versions.
    """
    declared = plugin_api_version(connector)
    if declared is None:
        logger.warning(
            "Connector %r does not declare api_version; assuming %d. "
            "Add 'api_version = %d' to the connector class",
            getattr(connector, "id", "?"),
            SUPPORTED_PLUGIN_API_VERSIONS[0],
            SUPPORTED_PLUGIN_API_VERSIONS[0],
        )
        return SUPPORTED_PLUGIN_API_VERSIONS[0]
    if declared in SUPPORTED_PLUGIN_API_VERSIONS:
        return declared
    remedy = (
        "upgrade yamcps"
        if declared > SUPPORTED_PLUGIN_API_VERSIONS[-1]
        else "upgrade the plugin or install an older yamcps"
    )
    raise ValueError(
        f"plugin API version {declared} is not supported by yamcps {_yamcps_version()} "
        f"(supported: {_supported_text()}); {remedy}"
    )


API_KEYWORD_PREFIX = "yamcps-api-"
"""Package keyword declaring the contract version, such as ``yamcps-api-1``."""


def keyword_api_version(keywords: Iterable[str]) -> int | None:
    """Read the contract version from package keywords.

    Args:
        keywords: Keywords of the package metadata.

    Returns:
        The highest ``yamcps-api-<n>`` version, or None when no keyword declares one.
    """
    versions = [
        int(word.removeprefix(API_KEYWORD_PREFIX))
        for word in keywords
        if word.startswith(API_KEYWORD_PREFIX) and word.removeprefix(API_KEYWORD_PREFIX).isdigit()
    ]
    return max(versions) if versions else None


def split_keywords(text: str | None) -> list[str]:
    """Split a ``Keywords`` metadata field on commas and whitespace.

    Args:
        text: Raw field value, possibly None.

    Returns:
        Non-empty keywords.
    """
    return [word for word in re.split(r"[,\s]+", text or "") if word]


def entry_point_api_version(entry: EntryPoint) -> int | None:
    """Read the contract version a plugin package declares, without importing it.

    Args:
        entry: Entry point from ``discover()``.

    Returns:
        The version from the ``yamcps-api-<n>`` keyword of the distribution, or None.
    """
    distribution = entry.dist
    if distribution is None:
        return None
    return keyword_api_version(split_keywords(distribution.metadata.get("Keywords")))


def _validate(connector: Connector, name: str, seen: set[str]) -> None:
    identifier = connector.id
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", identifier):
        raise ValueError("id must be a lowercase kebab-case identifier")
    if identifier != name:
        raise ValueError(f"id {identifier!r} must match entry point {name!r}")
    if identifier in seen:
        raise ValueError(f"duplicate connector id: {identifier}")
    register = getattr(connector, "register", None)
    if not callable(register) or inspect.iscoroutinefunction(register):
        raise ValueError("register must be a synchronous callable")
    check_api_version(connector)


def discover() -> dict[str, EntryPoint]:
    plugins: dict[str, EntryPoint] = {}
    for entry in entry_points(group="yamcps.connectors"):
        if entry.name in plugins:
            raise ConnectorError(f"Duplicate connector entry point: {entry.name}")
        plugins[entry.name] = entry
    logger.debug("Discovered %d connector entry points", len(plugins))
    return plugins


def load(names: list[str] | None = None) -> list[Connector]:
    """Load selected connectors, or every installed connector when omitted.

    Args:
        names: Explicit selection; None selects all entry points in name order.

    Returns:
        Validated connector instances.

    Raises:
        ConnectorError: Discovery/loading fails or automatic selection is empty.
    """
    available = discover()
    if names is None:
        names = sorted(available)
        if not names:
            raise ConnectorError("No connectors installed; install an yamcps plugin first")
    logger.debug("Selected %d connectors", len(names))
    selected: list[Connector] = []
    seen: set[str] = set()
    for name in names:
        try:
            logger.debug("Loading connector %s", name)
            entry = available[name]
            connector = entry.load()()
            _validate(connector, name, seen)
            seen.add(name)
            selected.append(connector)
            logger.debug("Loaded connector %s", name)
        except Exception as exc:
            raise ConnectorError(f"Connector {name!r}: {exc}") from exc
    return selected


def _unchanged(connector: Connector, message: str) -> str:
    return message


def configure_peers(
    connectors: Sequence[Connector],
    *,
    redact: Callable[[Connector, str], str] = _unchanged,
) -> None:
    """Call each optional ``configure_peers()`` hook with the other loaded connectors.

    Args:
        connectors: Loaded connectors, in load order.
        redact: Removes secret values from an error message raised by a connector.

    Raises:
        ConnectorError: A hook is asynchronous or raises an exception.
    """
    for connector in connectors:
        hook = getattr(connector, "configure_peers", None)
        if hook is None:
            continue
        peers = MappingProxyType({c.id: c for c in connectors if c is not connector})
        try:
            if not callable(hook) or inspect.iscoroutinefunction(hook):
                raise TypeError("configure_peers must be a synchronous callable")
            logger.debug("Introducing %d peers to %s", len(peers), connector.id)
            hook(peers)
        except Exception as exc:
            message = redact(connector, str(exc))
            raise ConnectorError(f"Connector {connector.id!r} peers: {message}") from None
