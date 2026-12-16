"""Contract assertions shared by every yamcps plugin test suite."""

import inspect

# Bandit B404/B603: the only subprocess is the fixed probe below, run with the
# current interpreter, an argument list and no shell.
import subprocess  # nosec B404
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from yamcps.configs import ConfigError
from yamcps.connectors import (
    PLUGIN_API_VERSION,
    Connector,
    ConnectorError,
    check_api_version,
    discover,
    load,
    plugin_api_version,
)
from yamcps.secrets import SecretError
from yamcps.skills import SkillCatalog
from yamcps.testing._client import connect
from yamcps.testing._fixtures import create_test_server

_SYNC_HOOKS = (
    "register",
    "configure",
    "required_secrets",
    "required_secrets_for_configs",
    "required_configs",
    "configure_configs",
    "rag_config",
    "configure_rag",
    "skill_roots",
    "configure_peers",
    "doctor_checks",
)
_PAIRED_HOOKS = (("required_configs", "configure_configs"), ("rag_config", "configure_rag"))

# Executed in a fresh interpreter so that modules already imported by the test
# process cannot hide network calls made at import time.
_NETWORK_PROBE = """
import socket
import sys
from importlib.metadata import entry_points

attempts = []


def block(name):
    def blocked(*args, **kwargs):
        attempts.append(name)
        raise OSError("network access is blocked while loading a yamcps plugin")

    return blocked


for method in ("connect", "connect_ex", "sendto", "sendmsg"):
    setattr(socket.socket, method, block("socket." + method))
for function in ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
    setattr(socket, function, block("socket." + function))
name = sys.argv[1]
try:
    entry = next(e for e in entry_points(group="yamcps.connectors") if e.name == name)
    entry.load()()
except BaseException as exc:
    if not attempts:
        print(f"{type(exc).__name__}: {exc}")
        sys.exit(2)
if attempts:
    print(", ".join(sorted(set(attempts))))
    sys.exit(3)
"""


def name_prefix(connector_id: str) -> str:
    """Return the prefix required on a connector's tool and prompt names.

    Args:
        connector_id: Kebab-case identifier, such as ``demo-secrets``.

    Returns:
        The snake_case prefix, such as ``demo_secrets_``.
    """
    return connector_id.replace("-", "_") + "_"


def _assert_zero_argument_factory(name: str, factory: Callable[..., Any]) -> None:
    try:
        signature = inspect.signature(factory)
    except (TypeError, ValueError):
        return
    variadic = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    required = [
        parameter.name
        for parameter in signature.parameters.values()
        if parameter.default is inspect.Parameter.empty and parameter.kind not in variadic
    ]
    if required:
        raise AssertionError(
            f"Connector {name!r}: factory must take no argument, requires {', '.join(required)}"
        )


def _assert_hooks(connector: Connector) -> None:
    for hook in _SYNC_HOOKS:
        method = getattr(connector, hook, None)
        if method is None:
            continue
        if not callable(method) or inspect.iscoroutinefunction(method):
            raise AssertionError(f"Connector {connector.id!r}: {hook} must be synchronous")
    for first, second in _PAIRED_HOOKS:
        if hasattr(connector, first) != hasattr(connector, second):
            raise AssertionError(
                f"Connector {connector.id!r}: declare {first} and {second} together"
            )


def assert_api_version(connector: Connector) -> int:
    """Check that a connector declares a contract version this yamcps supports.

    The server still loads a connector without ``api_version`` (with a warning); the
    test kit requires the declaration so new plugins state their contract explicitly.

    Args:
        connector: Instance returned by the plugin factory.

    Returns:
        The declared contract version.

    Raises:
        AssertionError: ``api_version`` is missing, invalid or unsupported.
    """
    try:
        declared = plugin_api_version(connector)
        if declared is None:
            raise ValueError(f"declare api_version = {PLUGIN_API_VERSION} on the connector class")
        check_api_version(connector)
    except ValueError as exc:
        raise AssertionError(f"Connector {connector.id!r}: {exc}") from exc
    return declared


def assert_entry_point(name: str) -> Connector:
    """Check the entry point, factory, identifier and hook signatures of a plugin.

    Args:
        name: Entry point name in the ``yamcps.connectors`` group.

    Returns:
        A fresh connector instance created by the factory.

    Raises:
        AssertionError: The plugin is not installed, its factory requires arguments,
            its ``id`` is invalid or differs from the entry point, its
            ``api_version`` is missing or unsupported, or a hook is asynchronous or
            unpaired.
    """
    available = discover()
    if name not in available:
        installed = ", ".join(sorted(available)) or "none"
        raise AssertionError(
            f"No 'yamcps.connectors' entry point named {name!r} (installed: {installed}); "
            "install the plugin, for example with pip install -e ."
        )
    _assert_zero_argument_factory(name, available[name].load())
    try:
        (connector,) = load([name])
    except ConnectorError as exc:
        raise AssertionError(str(exc)) from exc
    assert_api_version(connector)
    _assert_hooks(connector)
    return connector


def assert_no_network_on_import(name: str, *, timeout: float = 60.0) -> None:
    """Check that importing a plugin and calling its factory open no connection.

    The entry point is loaded in a fresh interpreter where socket connections and
    DNS lookups are blocked and recorded.

    Args:
        name: Entry point name in the ``yamcps.connectors`` group.
        timeout: Maximum duration of the probe, in seconds.

    Raises:
        AssertionError: A network call was attempted, or the import failed.
    """
    probe = subprocess.run(  # nosec B603
        [sys.executable, "-c", _NETWORK_PROBE, name],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    detail = probe.stdout.strip() or probe.stderr.strip()
    if probe.returncode == 3:
        raise AssertionError(f"Connector {name!r} uses the network while loading: {detail}")
    if probe.returncode != 0:
        raise AssertionError(f"Connector {name!r} cannot be loaded: {detail}")


def assert_skills(connector: Connector) -> list[str]:
    """Index a connector's skills as the server does at startup.

    Args:
        connector: Instance returned by ``assert_entry_point()``.

    Returns:
        The skill names, empty when the connector has no ``skill_roots()``.

    Raises:
        AssertionError: A skill contains a symbolic link, lacks valid frontmatter,
            or is not named after its directory with the connector prefix.
    """
    roots: Callable[[], Any] | None = getattr(connector, "skill_roots", None)
    if roots is None:
        return []
    catalog = SkillCatalog()
    try:
        catalog.add_roots(connector.id, [Path(root) for root in roots()])
    except (OSError, ValueError) as exc:
        raise AssertionError(f"Connector {connector.id!r} skills: {exc}") from exc
    return [str(skill["frontmatter"]["name"]) for skill in catalog.skills.values()]


async def assert_prefixed_names(server: MCPServer, connector_id: str) -> None:
    """Check that every tool and prompt of a single-connector server is prefixed.

    Args:
        server: Server built with only this connector selected.
        connector_id: Connector identifier, such as ``demo-secrets``.

    Raises:
        AssertionError: A tool or prompt name lacks the ``<id>_`` prefix.
    """
    prefix = name_prefix(connector_id)
    async with connect(server) as client:
        names = [*await client.tool_names(), *await client.prompt_names()]
    unprefixed = [name for name in names if not name.startswith(prefix)]
    if unprefixed:
        raise AssertionError(
            f"Connector {connector_id!r}: names must start with {prefix!r}: "
            + ", ".join(unprefixed)
        )


async def assert_plugin_contract(
    name: str,
    *,
    secrets: Mapping[str, str] | None = None,
    configs: Mapping[str, str] | None = None,
    rag_dir: Path | None = None,
    check_import: bool = True,
) -> Connector:
    """Run every contract check on one installed plugin.

    Checks the entry point, factory and contract version, the absence of network calls while loading,
    the skills, a non-interactive startup with fake values, and name prefixes.

    Args:
        name: Entry point name, equal to the connector identifier.
        secrets: Fake credentials keyed by kebab-case field name.
        configs: Fake plaintext settings keyed by kebab-case field name.
        rag_dir: Directory for RAG databases; pass a temporary one for RAG plugins.
        check_import: Set to False to skip the subprocess network probe.

    Returns:
        The connector instance checked by ``assert_entry_point()``.

    Raises:
        AssertionError: Any contract check fails.
    """
    connector = assert_entry_point(name)
    if check_import:
        assert_no_network_on_import(name)
    assert_skills(connector)
    try:
        server = create_test_server(
            name,
            secrets={name: secrets or {}},
            configs={name: configs or {}},
            rag_dir=rag_dir,
        )
    except (ConnectorError, ConfigError, SecretError) as exc:
        raise AssertionError(f"Connector {name!r} cannot start: {exc}") from exc
    await assert_prefixed_names(server, name)
    return connector
