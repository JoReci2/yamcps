"""Fake secrets, configuration, vault and in-memory server for plugin tests."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest.mock import patch

from mcp.server import MCPServer

from yamcps.configs import ConnectorConfigs, _key
from yamcps.onboarding import initialize_vault
from yamcps.secrets import ConnectorSecrets
from yamcps.server import create_server
from yamcps.vault import Vault

Values = Mapping[str, Mapping[str, str]]
"""Values grouped by connector identifier, then by kebab-case field name."""


def _normalize(values: Values | None) -> dict[str, str]:
    return {
        _key(connector, name): value
        for connector, fields in (values or {}).items()
        for name, value in fields.items()
    }


def secret_values(secrets: Values | None = None) -> dict[str, str]:
    """Build the raw credential mapping that yamcps injects into connectors.

    Args:
        secrets: Fake credentials such as ``{"github": {"api-token": "fake"}}``.

    Returns:
        Values keyed by ``YAMCPS_<CONNECTOR>_<NAME>``, as stored in the vault.

    Raises:
        ConfigError: A connector or field name is not lowercase kebab-case.
    """
    return _normalize(secrets)


def config_values(configs: Values | None = None) -> dict[str, str]:
    """Build the plaintext configuration mapping that yamcps resolves at startup.

    Args:
        configs: Fake settings such as ``{"github": {"base-url": "https://example.test"}}``.

    Returns:
        Values keyed by ``YAMCPS_<CONNECTOR>_<NAME>``, as stored in the JSON file.

    Raises:
        ConfigError: A connector or field name is not lowercase kebab-case.
    """
    return _normalize(configs)


def connector_secrets(connector_id: str, values: Mapping[str, str]) -> ConnectorSecrets:
    """Build the secret view passed to ``configure()``, for direct unit tests.

    Args:
        connector_id: Connector identifier.
        values: Fake credentials keyed by kebab-case field name.

    Returns:
        A view that never reads the process environment.
    """
    return ConnectorSecrets(connector_id, secret_values({connector_id: values}))


def connector_configs(connector_id: str, values: Mapping[str, str]) -> ConnectorConfigs:
    """Build the configuration view passed to ``configure_configs()``.

    Args:
        connector_id: Connector identifier.
        values: Fake settings keyed by kebab-case field name.

    Returns:
        A view that never reads the configuration file.
    """
    return ConnectorConfigs(connector_id, config_values({connector_id: values}))


def create_fake_vault(directory: Path, secrets: Values | None = None) -> Vault:
    """Create a real encrypted vault, with a fresh random key, in a test directory.

    Args:
        directory: Empty or new directory, typically a temporary one.
        secrets: Optional fake credentials grouped by connector identifier.

    Returns:
        The initialized vault, holding the given credentials.

    Raises:
        SecretError: The directory already holds a vault or is not writable.
    """
    vault = Vault(directory / "test.yamcps-vault", directory / "test.yamcps-key")
    initialize_vault(vault)
    values = secret_values(secrets)
    if values:
        vault.update(values)
    return vault


def create_test_server(
    names: str | Sequence[str],
    *,
    secrets: Values | None = None,
    configs: Values | None = None,
    vault: Vault | None = None,
    rag_dir: Path | None = None,
) -> MCPServer:
    """Compose an in-memory server without touching user files or the environment.

    Credentials come from ``secrets`` or ``vault`` (never from environment variables),
    configuration only from ``configs`` (never from ``~/.config/yamcps``). Startup is
    never interactive: missing values fail as they would without a terminal.

    Args:
        names: One connector identifier or several, as for ``--connector``.
        secrets: Fake credentials grouped by connector; exclusive with ``vault``.
        configs: Fake plaintext settings grouped by connector.
        vault: Vault created by ``create_fake_vault()``.
        rag_dir: Directory for RAG databases, used instead of ``YAMCPS_RAG_DIR``.

    Returns:
        A server to pass to ``connect()`` or ``mcp.Client``.

    Raises:
        ValueError: Both ``secrets`` and ``vault`` are given.
        ConnectorError: A connector fails to load, configure or register.
        ConfigError: Required settings are missing or invalid.
        SecretError: Required credentials are missing from the vault.
    """
    if vault is not None and secrets is not None:
        raise ValueError("Supply either secrets or vault, not both")
    selected = [names] if isinstance(names, str) else list(names)
    environment = {} if rag_dir is None else {"YAMCPS_RAG_DIR": str(rag_dir)}
    with patch.dict(os.environ, environment):
        return create_server(
            selected,
            secret_values=None if vault is not None else secret_values(secrets),
            vault=vault,
            config_values=config_values(configs),
        )
