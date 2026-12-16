"""Yet Another Model Context Protocole Server public connector and optional capability contracts."""

from yamcps.cli_extensions import CommandError
from yamcps.configs import ConfigError, ConfigSpec, ConfigStore, ConnectorConfigs
from yamcps.connectors import (
    PLUGIN_API_VERSION,
    SUPPORTED_PLUGIN_API_VERSIONS,
    ConditionalSecretRequirements,
    ConfigProvider,
    Connector,
    DiagnosticProvider,
    PeerConsumer,
    RagProvider,
    SecretConsumer,
    SecretRequirements,
    SkillProvider,
)
from yamcps.diagnostics import Check, Status
from yamcps.rag import RagConfig, RagContext
from yamcps.secrets import BasicAuth, ConnectorSecrets, SecretError, SecretSpec, TokenAuth

__all__ = [
    "Check",
    "CommandError",
    "Connector",
    "DiagnosticProvider",
    "PeerConsumer",
    "Status",
    "PLUGIN_API_VERSION",
    "SUPPORTED_PLUGIN_API_VERSIONS",
    "ConditionalSecretRequirements",
    "ConfigProvider",
    "ConfigSpec",
    "ConnectorConfigs",
    "ConfigStore",
    "ConfigError",
    "RagProvider",
    "RagConfig",
    "RagContext",
    "SecretConsumer",
    "SecretRequirements",
    "SecretSpec",
    "SkillProvider",
    "ConnectorSecrets",
    "SecretError",
    "TokenAuth",
    "BasicAuth",
]
