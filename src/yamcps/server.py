"""Compose selected connectors before starting either transport."""

import inspect
import logging
from collections.abc import Mapping, Sequence
from importlib.metadata import version

from mcp.server import MCPServer

from yamcps.configs import ConfigError, ConfigStore, ConnectorConfigs, prepare_configs
from yamcps.connectors import Connector, ConnectorError, configure_peers, load
from yamcps.onboarding import prepare_secrets, requirements_for_configs
from yamcps.rag import RagConfig, RagContext
from yamcps.registry import StrictServer
from yamcps.secrets import ConnectorSecrets, SecretError, SecretSpec
from yamcps.skills import SkillCatalog
from yamcps.vault import Vault

logger = logging.getLogger(__name__)


def _prepare_rag(connector: Connector) -> None:
    declare = getattr(connector, "rag_config", None)
    configure = getattr(connector, "configure_rag", None)
    if declare is None and configure is None:
        return
    try:
        if not callable(declare) or not callable(configure):
            raise TypeError("Both RAG hooks are required")
        if inspect.iscoroutinefunction(declare) or inspect.iscoroutinefunction(configure):
            raise TypeError("RAG hooks must be synchronous")
        config = declare()
        if not isinstance(config, RagConfig):
            raise TypeError("rag_config must return RagConfig")
        configure(RagContext(connector.id, config))
    except Exception:
        raise ConnectorError(
            f"Connector {connector.id!r} RAG configuration failed; "
            "provide synchronous rag_config() -> RagConfig and configure_rag(context) hooks"
        ) from None


def _prepare_config_consumer(connector: Connector, values: Mapping[str, str]) -> None:
    declare = getattr(connector, "required_configs", None)
    consume = getattr(connector, "configure_configs", None)
    if declare is None and consume is None:
        return
    try:
        if not callable(declare) or not callable(consume) or inspect.iscoroutinefunction(consume):
            raise TypeError
        consume(ConnectorConfigs(connector.id, values))
    except Exception:
        raise ConnectorError(f"Connector {connector.id!r} plaintext configuration failed") from None


def _check_sources(
    secret_values: Mapping[str, str] | None,
    vault: Vault | None,
    config_store: ConfigStore | None,
    config_values: Mapping[str, str] | None,
) -> None:
    if vault is not None and secret_values is not None:
        raise SecretError("Supply either vault or secret_values, not both")
    if config_store is not None and config_values is not None:
        raise ConfigError("Supply either config_store or config_values, not both")


def _declared_secrets(
    connectors: list[Connector], configs: Mapping[str, str]
) -> list[tuple[str, Sequence[SecretSpec]]]:
    logger.debug("Resolving connector secret requirements")
    return [
        (connector.id, requirements_for_configs(connector, ConnectorConfigs(connector.id, configs)))
        for connector in connectors
    ]


def _configure_secrets(connector: Connector, secret_values: Mapping[str, str] | None) -> None:
    configure = getattr(connector, "configure", None)
    if configure is None:
        return
    try:
        if not callable(configure) or inspect.iscoroutinefunction(configure):
            raise TypeError("configure must be synchronous")
        configure(ConnectorSecrets(connector.id, secret_values))
    except SecretError as exc:
        message = ConnectorSecrets(connector.id, secret_values).redact(str(exc))
        raise ConnectorError(f"Connector {connector.id!r} configuration: {message}") from None
    except Exception:
        raise ConnectorError(f"Connector {connector.id!r} configuration failed") from None


def _index_skills(
    connector: Connector, catalog: SkillCatalog, secret_values: Mapping[str, str] | None
) -> None:
    try:
        logger.debug("Indexing skills for %s", connector.id)
        roots = getattr(connector, "skill_roots", None)
        if roots is not None:
            catalog.add_roots(connector.id, roots())
    except Exception as exc:
        message = ConnectorSecrets(connector.id, secret_values).redact(str(exc))
        raise ConnectorError(f"Connector {connector.id!r} skills: {message}") from None


def _prepare_connector(
    connector: Connector,
    configs: Mapping[str, str],
    secret_values: Mapping[str, str] | None,
    catalog: SkillCatalog,
) -> None:
    logger.debug("Configuring connector %s", connector.id)
    _configure_secrets(connector, secret_values)
    logger.debug("Preparing plaintext configuration for %s", connector.id)
    _prepare_config_consumer(connector, configs)
    logger.debug("Preparing lazy RAG context for %s", connector.id)
    _prepare_rag(connector)
    _index_skills(connector, catalog, secret_values)


def _register(
    connector: Connector, server: MCPServer, secret_values: Mapping[str, str] | None
) -> None:
    try:
        logger.debug("Registering handlers for %s", connector.id)
        connector.register(server)
        logger.debug("Registered handlers for %s", connector.id)
    except Exception as exc:
        message = ConnectorSecrets(connector.id, secret_values).redact(str(exc))
        raise ConnectorError(f"Connector {connector.id!r} registration: {message}") from None


def create_server(
    names: list[str] | None = None,
    *,
    secret_values: Mapping[str, str] | None = None,
    vault: Vault | None = None,
    interactive: bool = False,
    config_store: ConfigStore | None = None,
    config_values: Mapping[str, str] | None = None,
) -> MCPServer:
    """Compose a server with optional connector-scoped secrets.

    Args:
        names: Selected connector identifiers; None loads all installed plugins.
        secret_values: Explicit values; None uses environment when no vault is given.
        vault: Optional store to resolve declared secret requirements from.
        interactive: Allow terminal prompts for missing secrets/configuration.
        config_store: Plaintext store; defaults to the local JSON configuration.
        config_values: Explicit plaintext values replacing file/environment sources.

    Returns:
        A configured MCP server, ready to run.

    Raises:
        ConnectorError: Connector configuration or registration fails.
        ConfigError: Plaintext settings are invalid or required fields are missing.
    """
    _check_sources(secret_values, vault, config_store, config_values)
    catalog = SkillCatalog()
    connectors = load(names)
    logger.debug("Resolving connector configuration")
    configs = prepare_configs(
        connectors, config_store or ConfigStore(), interactive=interactive, explicit=config_values
    )
    declared = _declared_secrets(connectors, configs)
    if vault is not None:
        secret_values = prepare_secrets(
            connectors, vault, interactive=interactive, declared=declared
        )
    for connector in connectors:
        _prepare_connector(connector, configs, secret_values, catalog)
    configure_peers(
        connectors,
        redact=lambda connector, message: ConnectorSecrets(connector.id, secret_values).redact(
            message
        ),
    )
    server = StrictServer(name="yamcps", version=version("yamcps"), extensions=[catalog])
    for connector in connectors:
        _register(connector, server, secret_values)
    catalog.register_resources(server)
    logger.info("Server ready with %d connectors", len(connectors))
    return server
