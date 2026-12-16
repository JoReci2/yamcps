"""Argument parser of the yamcps command line, with complete English help."""

import argparse
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from ipaddress import ip_address
from pathlib import Path
from typing import Any

from yamcps.cli_extensions import cli_extensions, register_extension
from yamcps.client_config import FORMATS
from yamcps.http_auth import DEFAULT_TOKEN_MAX_AGE_DAYS
from yamcps.http_security import ALLOW_REMOTE_FLAG, normalize_origin

VAULT_PATH = "~/.local/share/yamcps/secrets.yamcps-vault"
KEY_PATH = "~/.config/yamcps/keys/master.yamcps-key"
CONFIG_PATH = "~/.config/yamcps/config.json"
LOG_PATH = "~/.config/yamcps/yamcps.log"
MODELS_PATH = "~/.local/share/yamcps/models"
DEFAULT_PORT = 8000
TRANSPORTS = ("stdio", "http")
_NO_DEFAULT: tuple[object, ...] = (None, False, [], argparse.SUPPRESS)

ROOT_EXAMPLES = """examples:
  yamcps connectors list
  yamcps secrets set --connector my-api
  yamcps configs set --connector my-api
  yamcps serve
  yamcps secrets rotate-token
  yamcps serve --transport http --port 8000
  yamcps client --format vscode
  yamcps doctor
  yamcps new-plugin my-api

Run 'yamcps COMMAND --help' for the options of each command."""


class HelpFormatter(argparse.ArgumentDefaultsHelpFormatter):
    """Show meaningful defaults and keep indented example blocks as written.

    Paragraphs are separated by blank lines. A paragraph containing a line
    indented by two spaces is printed verbatim; other paragraphs are wrapped.
    Defaults that carry no information (None, False, empty lists) are hidden.
    """

    def _get_help_string(self, action: argparse.Action) -> str | None:
        if action.default in _NO_DEFAULT or isinstance(action.default, bool):
            return action.help
        return super()._get_help_string(action)

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        blocks = []
        for block in text.split("\n\n"):
            if any(line.startswith("  ") for line in block.splitlines()):
                blocks.append("\n".join(indent + line for line in block.splitlines()))
            else:
                blocks.append(super()._fill_text(" ".join(block.split()), width, indent))
        return "\n\n".join(blocks)


def package_version() -> str:
    """Return the installed yamcps version.

    Returns:
        The distribution version, or ``unknown`` when yamcps is not installed.
    """
    try:
        # A broken or partial installation can expose metadata without a Version.
        return version("yamcps") or "unknown"
    except PackageNotFoundError:
        return "unknown"


def listen_ip(value: str) -> str:
    """Validate an HTTP listening address.

    Args:
        value: IPv4 or IPv6 address typed by the user.

    Returns:
        The normalized address.

    Raises:
        argparse.ArgumentTypeError: The value is not an IP address.
    """
    try:
        return str(ip_address(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--ip must be a valid IPv4 or IPv6 address") from exc


def origin(value: str) -> str:
    """Validate a browser origin accepted by the HTTP server.

    Args:
        value: Origin such as ``https://app.example.com``.

    Returns:
        The normalized origin.

    Raises:
        argparse.ArgumentTypeError: The value is not an origin.
    """
    try:
        return normalize_origin(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--allowed-origin must be an origin such as https://app.example.com"
        ) from exc


def positive_bytes(value: str) -> int:
    """Validate a log rotation size.

    Args:
        value: Number of bytes typed by the user.

    Returns:
        The size in bytes.

    Raises:
        argparse.ArgumentTypeError: The value is not a positive integer.
    """
    try:
        size = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("rotation must be a positive number of bytes") from exc
    if size <= 0:
        raise argparse.ArgumentTypeError("rotation must be a positive number of bytes")
    return size


def max_age_days(value: str) -> int:
    """Validate the maximum age of the HTTP Bearer token.

    Args:
        value: Number of days typed by the user.

    Returns:
        The number of days, 0 disabling the check.

    Raises:
        argparse.ArgumentTypeError: The value is not a non-negative integer.
    """
    try:
        days = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--token-max-age must be a number of days") from exc
    if days < 0:
        raise argparse.ArgumentTypeError("--token-max-age must be 0 or more days")
    return days


def _commands(parser: argparse.ArgumentParser, dest: str, title: str) -> Any:
    return parser.add_subparsers(
        dest=dest,
        required=True,
        title=title,
        metavar=dest.upper(),
        help=f"Run one of the {title} below; add --help to any of them for details",
    )


def _help_option(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("-h", "--help", action="help", help="Show this help message and exit")
    return parser


def _add(commands: Any, name: str, help_text: str, description: str = "", **kwargs: Any) -> Any:
    parser = commands.add_parser(
        name,
        help=help_text,
        description=description or f"{help_text}.",
        formatter_class=HelpFormatter,
        add_help=False,
        **kwargs,
    )
    return _help_option(parser)


def log_options(parser: argparse.ArgumentParser) -> None:
    """Add the logging options shared by the root command and ``serve``.

    Args:
        parser: Parser receiving ``--log-level``, ``--log-rotation`` and ``--log-path``.
    """
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default=argparse.SUPPRESS,
        help="Set the engine and connector log level (default: INFO)",
    )
    parser.add_argument(
        "--log-rotation",
        type=positive_bytes,
        default=argparse.SUPPRESS,
        metavar="BYTES",
        help="Rotate the log file at this size and keep five backups (default: 1000000)",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="PATH",
        help=f"Write logs to this file (default: {LOG_PATH})",
    )


def _vault_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--vault",
        type=Path,
        metavar="PATH",
        help=f"Use this encrypted vault; requires --key-file (default: {VAULT_PATH})",
    )
    parser.add_argument(
        "--key-file",
        type=Path,
        metavar="PATH",
        help=f"Use this vault master key; requires --vault (default: {KEY_PATH})",
    )


def _config_file(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config-file",
        type=Path,
        metavar="PATH",
        help=f"Use this plaintext configuration JSON file (default: {CONFIG_PATH})",
    )


def _connector(parser: argparse.ArgumentParser, help_text: str, *, required: bool = False) -> None:
    parser.add_argument("--connector", required=required, metavar="ID", help=help_text)


def _connectors(parser: argparse.ArgumentParser, verb: str) -> None:
    parser.add_argument(
        "--connector",
        action="append",
        metavar="ID",
        help=f"{verb} only this connector (repeatable); defaults to all installed plugins",
    )


def _http_options(parser: argparse.ArgumentParser, ip_help: str, **ip_kwargs: Any) -> None:
    parser.add_argument(
        "--transport", choices=TRANSPORTS, default="stdio", help="Choose the MCP transport"
    )
    parser.add_argument("--ip", default="127.0.0.1", metavar="ADDRESS", help=ip_help, **ip_kwargs)
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, metavar="PORT", help="Set the HTTP port"
    )


def _plugin_names(parser: argparse.ArgumentParser, verb: str) -> None:
    parser.add_argument(
        "names",
        nargs="+",
        metavar="NAME",
        help=f"{verb} this plugin, as an id (arr) or a package name (yamcps-arr)",
    )


def _connectors_parser(commands: Any) -> None:
    connectors = _add(
        commands,
        "connectors",
        "List, search, install and uninstall connector plugins",
        "Inspect installed connectors, and find, install and remove yamcps-* plugins on "
        "the package indexes configured for pip (index-url and extra-index-url from "
        "pip's configuration files and PIP_* variables, PyPI otherwise). Restart the "
        "server after installing or uninstalling.",
        epilog=(
            "examples:\n  yamcps connectors list\n  yamcps connectors search media\n"
            "  yamcps connectors install arr\n"
            "  yamcps connectors install 'arr>=0.3' --upgrade\n"
            "  yamcps connectors uninstall arr"
        ),
    )
    actions = _commands(connectors, "action", "actions")
    _add(actions, "list", "List installed connectors and their entry points")
    search = _add(
        actions,
        "search",
        "Search the package indexes configured for pip for yamcps plugins",
        "List the yamcps-* projects of the indexes pip installs from, read the metadata "
        "of their latest wheel and show whether each plugin is compatible with this "
        "yamcps. Requires network access to these indexes; credentials are read as pip "
        "reads them and never displayed.",
    )
    search.add_argument(
        "terms",
        nargs="*",
        default=[],
        metavar="TERM",
        help="Match plugins containing every TERM; omit to list them all",
    )
    install = _add(
        actions,
        "install",
        "Install plugins with pip, keeping this yamcps version",
        "Run pip install for each plugin with the interpreter running yamcps. yamcps is "
        "pinned to its current version, so a plugin requiring another version fails "
        "instead of replacing the server. A NAME may carry a version range, such as "
        "arr>=0.3.",
    )
    _plugin_names(install, "Install")
    install.add_argument(
        "--upgrade", action="store_true", help="Upgrade plugins that are already installed"
    )
    uninstall = _add(
        actions,
        "uninstall",
        "Uninstall plugins with pip",
        "Run pip uninstall for each installed plugin. Secrets and settings of the "
        "connector are kept in the vault and configuration file.",
    )
    _plugin_names(uninstall, "Uninstall")
    uninstall.add_argument(
        "-y", "--yes", action="store_true", help="Uninstall without asking for confirmation"
    )


def _secrets_parser(commands: Any) -> None:
    secrets = _add(
        commands,
        "secrets",
        "Manage connector secrets in the encrypted vault",
        "Manage connector secrets and the HTTP Bearer token in the AES-256-GCM vault. "
        "Values are typed in masked prompts and never printed.",
        epilog=(
            "examples:\n  yamcps secrets init\n  yamcps secrets set --connector my-api\n"
            "  yamcps secrets list\n  yamcps secrets rotate-token"
        ),
    )
    actions = _commands(secrets, "action", "actions")
    _vault_options(_add(actions, "init", "Create an empty vault and its random master key"))
    command = _add(
        actions,
        "set",
        "Prompt for the secrets of a connector and store them",
        "Prompt for the secrets declared by a connector, masked, and store them in the "
        "vault. Secrets that depend on configuration use the resolved configuration.",
    )
    _connector(command, "Store secrets for this connector", required=True)
    command.add_argument(
        "--name", metavar="NAME", help="Prompt only for this secret; defaults to all declared"
    )
    _config_file(command)
    _vault_options(command)
    command = _add(actions, "delete", "Delete one secret from the vault")
    _connector(command, "Delete a secret of this connector", required=True)
    command.add_argument("--name", required=True, metavar="NAME", help="Delete this secret")
    _vault_options(command)
    _vault_options(_add(actions, "list", "List stored secret names; values stay hidden"))
    command = _add(actions, "edit", "Edit secrets in an interactive terminal form")
    _connector(command, "Edit only the secrets of this connector")
    _vault_options(command)
    _vault_options(
        _add(
            actions,
            "rotate-token",
            "Generate a new random HTTP Bearer token and print it once",
            "Replace the HTTP Bearer token with a strong random value, store it in the "
            "encrypted vault with its creation date and print it once on stdout. The token "
            "is never logged. Restart the HTTP server and update clients afterwards.",
        )
    )


def _configs_parser(commands: Any) -> None:
    configs = _add(
        commands,
        "configs",
        "Manage non-secret connector settings",
        "Manage the non-secret settings of connectors, stored as plaintext JSON. "
        "Secrets always go to the encrypted vault.",
        epilog=(
            "examples:\n  yamcps configs set --connector my-api\n"
            "  yamcps configs set --connector my-api --name timeout --value 30\n"
            "  yamcps configs list"
        ),
    )
    actions = _commands(configs, "action", "actions")
    command = _add(actions, "set", "Prompt for the settings of a connector or set one value")
    _connector(command, "Configure this connector", required=True)
    command.add_argument(
        "--name", metavar="NAME", help="Configure only this setting; defaults to all declared"
    )
    command.add_argument(
        "--value", metavar="VALUE", help="Store this value without prompting; requires --name"
    )
    _config_file(command)
    command = _add(actions, "delete", "Delete one stored setting")
    _connector(command, "Delete a setting of this connector", required=True)
    command.add_argument("--name", required=True, metavar="NAME", help="Delete this setting")
    _config_file(command)
    command = _add(actions, "list", "List declared settings, defaults and stored values")
    _connector(command, "List only the settings of this connector")
    _config_file(command)
    command = _add(actions, "edit", "Edit settings in an interactive terminal form")
    _connector(command, "Edit only the settings of this connector")
    _config_file(command)


def _models_parser(commands: Any) -> None:
    models = _add(
        commands,
        "models",
        "Manage local models for semantic search",
        epilog="examples:\n  yamcps models download sentence-transformers/all-MiniLM-L6-v2",
    )
    actions = _commands(models, "action", "actions")
    download = _add(
        actions,
        "download",
        "Download a model for local semantic search",
        "Download a pinned Hugging Face Sentence Transformers snapshot and print its "
        "local directory. Requires the 'rag' extra.",
    )
    download.add_argument(
        "repo_id", metavar="REPO_ID", help="Download this model, such as organization/model"
    )
    download.add_argument(
        "--revision", default="main", metavar="REVISION", help="Download this branch, tag or commit"
    )
    download.add_argument(
        "--destination",
        type=Path,
        metavar="PATH",
        help=(
            "Save the model in this new directory "
            f"(default: $YAMCPS_MODELS_DIR or {MODELS_PATH}, then REPO/COMMIT)"
        ),
    )


def _client_config_parser(commands: Any) -> None:
    client = _add(
        commands,
        "client",
        "Print the MCP client configuration for this installation",
        "Print a ready-to-paste MCP client configuration on stdout, using the absolute "
        "path of this installation. The HTTP Bearer token is never printed.",
        epilog=(
            "examples:\n  yamcps client\n"
            "  yamcps client --format vscode --connector my-api\n"
            "  yamcps client --transport http --port 8000"
        ),
    )
    _http_options(client, "Set the HTTP address clients reach")
    client.add_argument(
        "--format",
        choices=FORMATS,
        default="mcpServers",
        help="Choose mcpServers (Claude Desktop, Cursor, ...) or vscode (.vscode/mcp.json)",
    )
    _connectors(client, "Load")
    client.add_argument(
        "--name", default="yamcps", metavar="NAME", help="Set the server name in the client"
    )
    _config_file(client)
    _vault_options(client)


def _doctor_parser(commands: Any) -> None:
    doctor = _add(
        commands,
        "doctor",
        "Diagnose the installation, plugins, configuration, secrets and RAG models",
        "Check the installation in one pass and print a report with a fix for each "
        "problem. Secret values are never printed and no network call is made. "
        "Exit status: 0 when no check fails (warnings allowed), 1 on errors, "
        "2 on invalid usage.",
        epilog="examples:\n  yamcps doctor\n  yamcps doctor --connector my-api",
    )
    _connectors(doctor, "Check")
    _config_file(doctor)
    _vault_options(doctor)


def _new_plugin_parser(commands: Any) -> None:
    new_plugin = _add(
        commands,
        "new-plugin",
        "Generate the skeleton of a standalone connector plugin",
        "Create the project yamcps-NAME with a Hatchling pyproject.toml and its entry "
        "point, the package yamcps_NAME with a minimal connector, a bundled SKILL.md, "
        "tests based on yamcps.testing and a README. An existing directory is never "
        "overwritten.",
        epilog=(
            "examples:\n  yamcps new-plugin my-api\n"
            "  yamcps new-plugin my-api --directory ~/projects"
        ),
    )
    new_plugin.add_argument(
        "name",
        metavar="NAME",
        help="Use this kebab-case connector id, such as my-api, without the yamcps- prefix",
    )
    new_plugin.add_argument(
        "--directory",
        type=Path,
        default=Path("."),
        metavar="PATH",
        help="Create the project in this directory",
    )


def _serve_parser(commands: Any) -> None:
    serve = _add(
        commands,
        "serve",
        "Start the MCP server over stdio or HTTP",
        "Start the MCP server with the stored settings and secrets. Missing secrets are "
        "prompted for in a terminal. Logs go to stderr and the log file, never to stdout.",
        epilog=(
            "HTTP requires a Bearer token in the encrypted vault. Generate one with: "
            "yamcps secrets rotate-token. HTTP requests with an Origin header other than "
            "localhost, 127.0.0.1 or [::1] are rejected (403) unless allowed with "
            "--allowed-origin.\n\n"
            "examples:\n  yamcps serve\n  yamcps serve --connector my-api --debug\n"
            "  yamcps serve --transport http --port 8000"
        ),
    )
    _connectors(serve, "Load")
    _http_options(
        serve,
        f"Listen on this IPv4 or IPv6 address over HTTP; 0.0.0.0 and :: require "
        f"{ALLOW_REMOTE_FLAG}",
        type=listen_ip,
    )
    serve.add_argument(
        ALLOW_REMOTE_FLAG,
        action="store_true",
        help=(
            "Allow --ip 0.0.0.0 or :: to listen on every network interface; "
            "put HTTPS (reverse proxy or encrypted tunnel) in front of the server"
        ),
    )
    serve.add_argument(
        "--allowed-origin",
        action="append",
        type=origin,
        default=[],
        metavar="ORIGIN",
        help=(
            "Also accept HTTP requests whose Origin header is ORIGIN, such as "
            "https://app.example.com (repeatable); loopback origins are always accepted"
        ),
    )
    serve.add_argument(
        "--token-max-age",
        type=max_age_days,
        default=DEFAULT_TOKEN_MAX_AGE_DAYS,
        metavar="DAYS",
        help=(
            "Warn at HTTP startup when the Bearer token is older than DAYS "
            "(default: %(default)s; 0 disables the age check)"
        ),
    )
    serve.add_argument(
        "--debug",
        action="store_true",
        help="Enable detailed engine and connector logs, unless --log-level is set",
    )
    log_options(serve)
    _config_file(serve)
    _vault_options(serve)


def _extensions_parser(commands: Any, argv: Sequence[str]) -> None:
    builtins = set(commands.choices)
    extensions = [e for e in cli_extensions(builtins) if e.problem is None]
    names = builtins | {extension.name for extension in extensions}
    typed = next((word for word in argv if word in names), None)
    for extension in extensions:
        parser = _add(commands, extension.name, extension.summary)
        if extension.name == typed:
            register_extension(extension, parser)


def build_parser(argv: Sequence[str] = ()) -> argparse.ArgumentParser:
    """Build the complete yamcps argument parser.

    Commands contributed by plugins (``yamcps.cli`` entry points) are listed without
    importing them; only the one named in ``argv`` is imported and filled.

    Args:
        argv: Command-line words, used only to select the plugin command to import.

    Returns:
        The root parser with every command, action and option documented.

    Raises:
        CommandError: The plugin command named in ``argv`` cannot be loaded.
    """
    parser = argparse.ArgumentParser(
        prog="yamcps",
        description=(
            "Serve installed connector plugins to MCP clients over stdio or HTTP, "
            "and manage their settings, encrypted secrets and local models."
        ),
        epilog=ROOT_EXAMPLES,
        formatter_class=HelpFormatter,
        add_help=False,
    )
    _help_option(parser)
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {package_version()}",
        help="Show the yamcps version and exit",
    )
    log_options(parser)
    commands = _commands(parser, "command", "commands")
    for add_command in (
        _serve_parser,
        _connectors_parser,
        _secrets_parser,
        _configs_parser,
        _models_parser,
        _client_config_parser,
        _doctor_parser,
        _new_plugin_parser,
    ):
        add_command(commands)
    _extensions_parser(commands, argv)
    return parser
