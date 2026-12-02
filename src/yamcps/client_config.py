"""Ready-to-paste MCP client configuration for the running yamcps installation."""

import json
from collections.abc import Callable, Sequence
from ipaddress import ip_address
from pathlib import PurePath, PurePosixPath, PureWindowsPath
from typing import Any

FORMATS = ("mcpServers", "vscode")
TOKEN_PLACEHOLDER = "<token>"
TOKEN_INPUT_ID = "yamcps-bearer-token"


class ClientConfigError(ValueError):
    """The requested client configuration cannot be generated safely."""


def server_command(
    executable: str, *, windows: bool, exists: Callable[[str], bool]
) -> tuple[str, list[str]]:
    """Locate an absolute launcher for the yamcps installation of an interpreter.

    The console script installed next to the interpreter is preferred; otherwise
    the interpreter itself runs the package module.

    Args:
        executable: Absolute interpreter path, normally ``sys.executable``.
        windows: Interpret the path with Windows rules and the ``.exe`` script name.
        exists: Predicate telling whether a candidate file exists.

    Returns:
        Absolute command and the arguments that precede the yamcps subcommand.

    Raises:
        ClientConfigError: The interpreter path is unknown or relative.

    Examples:
        >>> server_command("/venv/bin/python", windows=False, exists=lambda _: True)
        ('/venv/bin/yamcps', [])
    """
    python: PurePath = PureWindowsPath(executable) if windows else PurePosixPath(executable)
    if not executable or not python.is_absolute():
        raise ClientConfigError("Cannot determine the absolute path of the Python interpreter")
    script = python.with_name("yamcps.exe" if windows else "yamcps")
    if exists(str(script)):
        return str(script), []
    return str(python), ["-m", "yamcps"]


def serve_arguments(
    *,
    connectors: Sequence[str] = (),
    config_file: str | None = None,
    vault: tuple[str, str] | None = None,
    transport: str = "stdio",
    ip: str = "127.0.0.1",
    port: int = 8000,
) -> list[str]:
    """Build the ``yamcps serve`` arguments matching the generated configuration.

    Args:
        connectors: Connector identifiers to load, in order; empty loads all.
        config_file: Absolute JSON configuration path, if not the default.
        vault: Absolute vault and key paths, if not the defaults.
        transport: ``stdio`` or ``http``.
        ip: HTTP listening address, ignored for stdio.
        port: HTTP listening port, ignored for stdio.

    Returns:
        Arguments starting with ``serve``; they never contain a secret.
    """
    args = ["serve"]
    for connector in connectors:
        args += ["--connector", connector]
    if config_file is not None:
        args += ["--config-file", config_file]
    if vault is not None:
        args += ["--vault", vault[0], "--key-file", vault[1]]
    if transport == "http":
        args += ["--transport", "http", "--ip", ip, "--port", str(port)]
    return args


def http_url(ip: str, port: int) -> str:
    """Return the Streamable HTTP endpoint a local client should reach.

    Args:
        ip: Listening IPv4 or IPv6 address.
        port: Listening TCP port.

    Returns:
        URL ending with ``/mcp``, with brackets around IPv6 addresses.

    Raises:
        ClientConfigError: The address is invalid or unspecified (``0.0.0.0``, ``::``).
    """
    try:
        address = ip_address(ip)
    except ValueError as exc:
        raise ClientConfigError("--ip must be a valid IPv4 or IPv6 address") from exc
    if address.is_unspecified:
        raise ClientConfigError(
            f"{address} listens on every interface; pass with --ip the address clients reach"
        )
    if not 1 <= port <= 65535:
        raise ClientConfigError("--port must be between 1 and 65535")
    host = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{host}:{port}/mcp"


def stdio_config(fmt: str, name: str, command: str, args: Sequence[str]) -> dict[str, Any]:
    """Describe a client-launched stdio server.

    Args:
        fmt: ``mcpServers`` (Claude Desktop, Cursor, ...) or ``vscode``.
        name: Server name shown by the client.
        command: Absolute executable path.
        args: Executable arguments.

    Returns:
        JSON-serializable client configuration.
    """
    if fmt == "vscode":
        return {"servers": {name: {"type": "stdio", "command": command, "args": list(args)}}}
    return {"mcpServers": {name: {"command": command, "args": list(args)}}}


def http_config(fmt: str, name: str, url: str) -> dict[str, Any]:
    """Describe a running Streamable HTTP server without embedding its token.

    VS Code prompts for the token through a password input. Other clients receive
    the ``<token>`` placeholder, which the user replaces in the client.

    Args:
        fmt: ``mcpServers`` or ``vscode``.
        name: Server name shown by the client.
        url: Endpoint returned by :func:`http_url`.

    Returns:
        JSON-serializable client configuration.
    """
    if fmt == "vscode":
        header = f"Bearer ${{input:{TOKEN_INPUT_ID}}}"
        prompt = {
            "type": "promptString",
            "id": TOKEN_INPUT_ID,
            "description": "yamcps HTTP Bearer token",
            "password": True,
        }
        server = {"type": "http", "url": url, "headers": {"Authorization": header}}
        return {"inputs": [prompt], "servers": {name: server}}
    header = f"Bearer {TOKEN_PLACEHOLDER}"
    return {
        "mcpServers": {name: {"type": "http", "url": url, "headers": {"Authorization": header}}}
    }


def render(config: dict[str, Any]) -> str:
    """Serialize a configuration as indented JSON ready to paste.

    Args:
        config: Value returned by :func:`stdio_config` or :func:`http_config`.

    Returns:
        JSON text; Windows backslashes are escaped as JSON requires.
    """
    return json.dumps(config, indent=2, ensure_ascii=False)
