"""yamcps command line; stdout is reserved for stdio MCP traffic."""

import argparse
import logging
import os
import shlex
import sys
from ipaddress import ip_address
from logging.handlers import RotatingFileHandler
from pathlib import Path

from yamcps.client_config import (
    FORMATS,
    TOKEN_INPUT_ID,
    TOKEN_PLACEHOLDER,
    ClientConfigError,
    http_config,
    http_url,
    render,
    serve_arguments,
    server_command,
    stdio_config,
)
from yamcps.configs import (
    ConfigError,
    ConfigStore,
    ConnectorConfigs,
    _key,
    config_requirements,
    configure_configs,
    prepare_configs,
)
from yamcps.connectors import ConnectorError, discover, load
from yamcps.doctor import diagnose, exit_code
from yamcps.editor import EditorError, edit_configs, edit_secrets
from yamcps.http_auth import (
    DEFAULT_TOKEN_MAX_AGE_DAYS,
    load_bearer_token,
    rotate_bearer_token,
    run_authenticated_http,
    token_warnings,
)
from yamcps.http_security import (
    ALLOW_REMOTE_FLAG,
    HttpSecurityError,
    check_listen_address,
    exposure_warning,
    normalize_origin,
)
from yamcps.onboarding import (
    configure_secrets,
    default_vault,
    initialize_vault,
    requirements_for_configs,
)
from yamcps.rag.download import ModelDownloadError, download_model
from yamcps.secrets import SecretError, SecretSpec
from yamcps.server import create_server
from yamcps.terminal import console, listing
from yamcps.vault import Vault


def _listen_ip(value: str) -> str:
    try:
        return str(ip_address(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--ip must be a valid IPv4 or IPv6 address") from exc


def _origin(value: str) -> str:
    try:
        return normalize_origin(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--allowed-origin must be an origin such as https://app.example.com"
        ) from exc


def _positive_bytes(value: str) -> int:
    try:
        size = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("rotation must be a positive number of bytes") from exc
    if size <= 0:
        raise argparse.ArgumentTypeError("rotation must be a positive number of bytes")
    return size


def _max_age_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--token-max-age must be a number of days") from exc
    if days < 0:
        raise argparse.ArgumentTypeError("--token-max-age must be 0 or more days")
    return days


def _log_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default=argparse.SUPPRESS,
        help="Engine and connector log level (default: INFO)",
    )
    parser.add_argument(
        "--log-rotation",
        type=_positive_bytes,
        default=argparse.SUPPRESS,
        help="Maximum log size in bytes (default: 1000000); keep five backups",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=argparse.SUPPRESS,
        help="Log file (default: ~/.config/yamcps/yamcps.log)",
    )


def _configure_logging(args: argparse.Namespace) -> None:
    path = getattr(args, "log_path", Path.home() / ".config" / "yamcps" / "yamcps.log")
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        path, maxBytes=getattr(args, "log_rotation", 1_000_000), backupCount=5, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO,
        handlers=[logging.StreamHandler(sys.stderr), file_handler],
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    level = getattr(args, "log_level", "DEBUG" if getattr(args, "debug", False) else "INFO")
    logging.getLogger("yamcps").setLevel(level)


def _vault_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--key-file", type=Path)


def _select_vault(args: argparse.Namespace) -> Vault:
    if bool(args.vault) != bool(args.key_file):
        raise SecretError("--vault and --key-file must be supplied together")
    return Vault(args.vault, args.key_file) if args.vault else default_vault()


def _absolute(path: Path) -> str:
    return str(path.expanduser().absolute())


def _command_line(words: list[str], *, windows: bool) -> str:
    if not windows:
        return shlex.join(words)
    return " ".join(f'"{word}"' if not word or " " in word else word for word in words)


def _client_config(args: argparse.Namespace) -> None:
    if bool(args.vault) != bool(args.key_file):
        raise SecretError("--vault and --key-file must be supplied together")
    windows = os.name == "nt"
    command, prefix = server_command(sys.executable, windows=windows, exists=os.path.isfile)
    vault = (_absolute(args.vault), _absolute(args.key_file)) if args.vault else None
    serve = serve_arguments(
        connectors=args.connector or (),
        config_file=_absolute(args.config_file) if args.config_file else None,
        vault=vault,
        transport=args.transport,
        ip=args.ip,
        port=args.port,
    )
    if args.transport == "stdio":
        print(render(stdio_config(args.format, args.name, command, prefix + serve)))
        return
    print(render(http_config(args.format, args.name, http_url(args.ip, args.port))))
    location = vault[0] if vault else str(default_vault().path)
    vault_args = ["--vault", vault[0], "--key-file", vault[1]] if vault else []
    secret = [*prefix, "secrets", "set", "--connector", "yamcps-server", "--name", "bearer-token"]
    rotate = [*prefix, "secrets", "rotate-token"]
    usage = (
        f"VS Code prompts for it through the {TOKEN_INPUT_ID!r} input."
        if args.format == "vscode"
        else f"Replace {TOKEN_PLACEHOLDER} in the Authorization header with it."
    )
    print(
        "Start the server in a terminal and keep it open:\n"
        f"  {_command_line([command, *prefix, *serve], windows=windows)}\n"
        f"The Bearer token is stored encrypted in {location} and is never printed here. "
        "Generate a random one (shown once) with:\n"
        f"  {_command_line([command, *rotate, *vault_args], windows=windows)}\n"
        "or type your own with:\n"
        f"  {_command_line([command, *secret, *vault_args], windows=windows)}\n{usage}",
        file=sys.stderr,
    )
    if warning := exposure_warning(args.ip):
        print(f"Warning: {warning}.", file=sys.stderr)


def _doctor(args: argparse.Namespace) -> None:
    checks = diagnose(
        args.connector, vault=_select_vault(args), store=ConfigStore(args.config_file)
    )
    listing(
        ["Status", "Check", "Detail", "Fix"],
        [[check.status.upper(), check.subject, check.detail, check.fix] for check in checks],
    )
    errors = sum(check.status == "error" for check in checks)
    warnings = sum(check.status == "warning" for check in checks)
    print(f"{errors} error(s), {warnings} warning(s)", file=sys.stderr)
    if code := exit_code(checks):
        raise SystemExit(code)


def _rotate_token(vault: Vault) -> None:
    token = rotate_bearer_token(vault)
    print(token, flush=True)
    print(
        f"New HTTP Bearer token stored in {vault.path}. It is shown only once: copy it into "
        "your MCP clients now, then restart any running 'yamcps serve --transport http'. "
        "The previous token no longer works after the restart.",
        file=sys.stderr,
    )


def _http_token(vault: Vault, max_age_days: int) -> str:
    token = load_bearer_token(vault)
    for message in token_warnings(vault.values(), max_age_days=max_age_days):
        logging.getLogger(__name__).warning(message)
    return token


def _check_exposure(args: argparse.Namespace) -> None:
    if args.transport != "http":
        return
    check_listen_address(args.ip, allow_remote=args.allow_remote)
    if warning := exposure_warning(args.ip):
        logging.getLogger(__name__).warning(warning)


def _set_secret(args: argparse.Namespace, vault: Vault) -> None:
    if args.name and args.connector not in discover():
        specs = [SecretSpec(args.name)]
    else:
        connector = load([args.connector])[0]
        conditional = getattr(connector, "required_secrets_for_configs", None) is not None
        if args.name and not conditional:
            specs = [SecretSpec(args.name)]
        else:
            configs = (
                prepare_configs(
                    [connector], ConfigStore(args.config_file), interactive=sys.stdin.isatty()
                )
                if conditional
                else {}
            )
            specs = requirements_for_configs(connector, ConnectorConfigs(connector.id, configs))
            if args.name:
                specs = [spec for spec in specs if spec.name == args.name]
                if not specs:
                    raise SecretError(
                        f"Secret {args.name!r} is inactive or undeclared for the "
                        "resolved configuration"
                    )
    configure_secrets(args.connector, specs, vault)


def _manage_secrets(args: argparse.Namespace) -> None:
    vault = _select_vault(args)
    if args.action == "rotate-token":
        _rotate_token(vault)
    elif args.action == "edit":
        connector = load([args.connector])[0] if args.connector else None
        changed = edit_secrets(vault, connector)
        console(sys.stderr).print("Saved." if changed else "No changes saved.", style="green")
    elif args.action == "init":
        initialize_vault(vault)
    elif args.action == "list":
        listing(["Secret (values hidden)"], [[name] for name in vault.names()], plain_headers=False)
    elif args.action == "delete":
        vault.delete(args.connector, args.name)
    else:
        _set_secret(args, vault)


def _list_configs(args: argparse.Namespace, store: ConfigStore) -> None:
    values = store.values()
    names = [args.connector] if args.connector else sorted(discover())
    rows = []
    declared = set()
    for connector in load(names):
        for spec in config_requirements(connector):
            key = _key(connector.id, spec.name)
            declared.add(key)
            rows.append(
                [
                    key,
                    spec.description,
                    repr(spec.default) if spec.default is not None else "required",
                    repr(values[key]) if key in values else "not configured",
                ]
            )
    if not args.connector:
        rows.extend(
            [key, "undeclared / plugin not installed", "—", repr(value)]
            for key, value in sorted(values.items())
            if key not in declared
        )
    listing(["Name", "Description", "Default", "Stored value"], rows)


def _manage_configs(args: argparse.Namespace) -> None:
    store = ConfigStore(args.config_file)
    if args.action == "edit":
        connector = load([args.connector])[0] if args.connector else None
        changed = edit_configs(store, connector)
        console(sys.stderr).print("Saved." if changed else "No changes saved.", style="green")
    elif args.action == "list":
        _list_configs(args, store)
    elif args.action == "delete":
        store.delete(args.connector, args.name)
    elif args.value is not None:
        if args.name is None:
            raise ConfigError("--value requires --name")
        store.set(args.connector, args.name, args.value)
    else:
        configure_configs(load([args.connector])[0], store, name=args.name)


def main() -> None:
    """Parse CLI commands and start the server or manage an encrypted vault."""
    parser = argparse.ArgumentParser(prog="yamcps")
    _log_options(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    connectors = commands.add_parser("connectors").add_subparsers(dest="action", required=True)
    connectors.add_parser("list")
    secrets = commands.add_parser("secrets").add_subparsers(dest="action", required=True)
    rotate = secrets.add_parser(
        "rotate-token",
        help="Generate a new random HTTP Bearer token and print it once",
        description=(
            "Replace the HTTP Bearer token with a strong random value, store it in the "
            "encrypted vault with its creation date and print it once on stdout. The token "
            "is never logged. Restart the HTTP server and update clients afterwards."
        ),
    )
    _vault_options(rotate)
    for action in ("init", "set", "delete", "list", "edit"):
        subcommand = secrets.add_parser(action)
        _vault_options(subcommand)
        if action == "set":
            subcommand.add_argument("--config-file", type=Path)
        if action == "edit":
            subcommand.add_argument("--connector")
        if action in ("set", "delete"):
            subcommand.add_argument("--connector", required=True)
            subcommand.add_argument("--name", required=action == "delete")
    configs = commands.add_parser("configs").add_subparsers(dest="action", required=True)
    for action in ("set", "delete", "list", "edit"):
        subcommand = configs.add_parser(action)
        subcommand.add_argument("--config-file", type=Path)
        if action in ("list", "edit"):
            subcommand.add_argument("--connector")
        if action in ("set", "delete"):
            subcommand.add_argument("--connector", required=True)
            subcommand.add_argument("--name", required=action == "delete")
        if action == "set":
            subcommand.add_argument("--value")
    models = commands.add_parser("models").add_subparsers(dest="action", required=True)
    download = models.add_parser("download", help="Download a model for local semantic search")
    download.add_argument("repo_id")
    download.add_argument("--revision", default="main")
    download.add_argument("--destination", type=Path)
    client = commands.add_parser(
        "client-config",
        help="Print the MCP client configuration for this installation",
        description=(
            "Print a ready-to-paste MCP client configuration on stdout, using the absolute "
            "path of this installation. The HTTP Bearer token is never printed."
        ),
    )
    client.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    client.add_argument(
        "--format",
        choices=FORMATS,
        default="mcpServers",
        help="mcpServers (Claude Desktop, Cursor, ...) or vscode (.vscode/mcp.json)",
    )
    client.add_argument(
        "--connector",
        action="append",
        help="Load only this connector (repeatable); defaults to all installed plugins",
    )
    client.add_argument("--name", default="yamcps", help="Server name in the client")
    client.add_argument("--ip", default="127.0.0.1", help="HTTP address clients reach")
    client.add_argument("--port", type=int, default=8000, help="HTTP port")
    client.add_argument("--config-file", type=Path)
    _vault_options(client)
    doctor = commands.add_parser(
        "doctor",
        help="Diagnose the installation, plugins, configuration, secrets and RAG models",
        description=(
            "Check the installation in one pass and print a report with a fix for each "
            "problem. Secret values are never printed and no network call is made. "
            "Exit status: 0 when no check fails (warnings allowed), 1 on errors, "
            "2 on invalid usage."
        ),
    )
    doctor.add_argument(
        "--connector",
        action="append",
        help="Check only this connector (repeatable); defaults to all installed plugins",
    )
    doctor.add_argument("--config-file", type=Path, help="Plaintext configuration JSON file")
    _vault_options(doctor)
    serve = commands.add_parser(
        "serve",
        epilog=(
            "HTTP requires a Bearer token in the encrypted vault. Generate one with: "
            "yamcps secrets rotate-token. HTTP requests with an Origin header other than "
            "localhost, 127.0.0.1 or [::1] are rejected (403) unless allowed with "
            "--allowed-origin."
        ),
    )
    serve.add_argument(
        "--connector",
        action="append",
        help="Load only this connector (repeatable); defaults to all installed plugins",
    )
    serve.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--ip",
        type=_listen_ip,
        default="127.0.0.1",
        help=(
            "HTTP listening IPv4 or IPv6 address (default: 127.0.0.1); "
            f"0.0.0.0 and :: require {ALLOW_REMOTE_FLAG}"
        ),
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
        type=_origin,
        default=[],
        metavar="ORIGIN",
        help=(
            "Also accept HTTP requests whose Origin header is ORIGIN, such as "
            "https://app.example.com (repeatable); loopback origins are always accepted"
        ),
    )
    serve.add_argument(
        "--debug", action="store_true", help="Enable detailed engine and connector logs"
    )
    serve.add_argument(
        "--token-max-age",
        type=_max_age_days,
        default=DEFAULT_TOKEN_MAX_AGE_DAYS,
        metavar="DAYS",
        help=(
            "Warn at HTTP startup when the Bearer token is older than DAYS "
            f"(default: {DEFAULT_TOKEN_MAX_AGE_DAYS}; 0 disables the age check)"
        ),
    )
    _log_options(serve)
    _vault_options(serve)
    serve.add_argument("--config-file", type=Path)
    args = parser.parse_args()
    try:
        _configure_logging(args)
    except OSError:
        parser.exit(2, "yamcps: cannot open log file; check --log-path and permissions\n")
    try:
        if args.command == "configs":
            _manage_configs(args)
            return
        if args.command == "models":
            print(
                download_model(args.repo_id, revision=args.revision, destination=args.destination)
            )
            return
        if args.command == "client-config":
            _client_config(args)
            return
        if args.command == "doctor":
            _doctor(args)
            return
        if args.command == "connectors":
            listing(
                ["Connector", "Entry point"],
                [[name, entry.value] for name, entry in sorted(discover().items())],
                plain_headers=False,
            )
            return
        if args.command == "secrets":
            _manage_secrets(args)
            return
        if not 1 <= args.port <= 65535:
            parser.error("--port must be between 1 and 65535")
        _check_exposure(args)
        vault = _select_vault(args)
        token = _http_token(vault, args.token_max_age) if args.transport == "http" else ""
        server = create_server(
            args.connector,
            vault=vault,
            interactive=sys.stdin.isatty(),
            config_store=ConfigStore(args.config_file),
        )
        logging.getLogger(__name__).info("Starting %s transport", args.transport)
        if args.transport == "stdio":
            server.run(transport="stdio")
        else:
            run_authenticated_http(
                server,
                host=args.ip,
                port=args.port,
                token=token,
                allowed_origins=args.allowed_origin,
            )
    except (
        ConnectorError,
        SecretError,
        ConfigError,
        ModelDownloadError,
        EditorError,
        ClientConfigError,
        HttpSecurityError,
    ) as exc:
        parser.exit(2, f"yamcps: {exc}\n")
