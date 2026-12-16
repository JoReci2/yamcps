"""yamcps command line; stdout is reserved for stdio MCP traffic."""

import argparse
import logging
import os
import shlex
import sys
from collections.abc import Callable
from importlib.metadata import EntryPoint, distributions
from logging.handlers import RotatingFileHandler
from pathlib import Path

from yamcps.cli_extensions import CommandError
from yamcps.cli_extensions import run as run_extension
from yamcps.cli_parser import build_parser, package_version
from yamcps.client_config import (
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
from yamcps.connectors import ConnectorError, discover, entry_point_api_version, load
from yamcps.doctor import diagnose, exit_code
from yamcps.editor import EditorError, edit_configs, edit_secrets
from yamcps.http_auth import (
    load_bearer_token,
    rotate_bearer_token,
    run_authenticated_http,
    token_warnings,
)
from yamcps.http_security import (
    HttpSecurityError,
    check_listen_address,
    exposure_warning,
)
from yamcps.onboarding import (
    configure_secrets,
    default_vault,
    initialize_vault,
    requirements_for_configs,
)
from yamcps.plugin_manager import PluginManagerError
from yamcps.plugin_manager import install as install_plugins
from yamcps.plugin_manager import uninstall as uninstall_plugins
from yamcps.plugin_search import (
    PackageIndex,
    PluginSearchError,
    normalize,
    pip_settings,
    yamcps_requirement,
)
from yamcps.plugin_search import search as search_plugins
from yamcps.rag.download import ModelDownloadError, download_model
from yamcps.scaffold import ScaffoldError, create_plugin
from yamcps.secrets import SecretError, SecretSpec
from yamcps.server import create_server
from yamcps.terminal import console, listing
from yamcps.vault import Vault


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


def _search_plugins(args: argparse.Namespace) -> None:
    settings = pip_settings()
    indexes = [PackageIndex(config, cert=settings.cert) for config in settings.indexes]
    hosts = ", ".join(index.host for index in indexes)
    console(sys.stderr).print(f"Searching {hosts}...", style="dim")
    term = " ".join(args.terms)
    found = search_plugins(indexes, term)
    installed = {normalize(dist.metadata["Name"] or "") for dist in distributions()}
    current = package_version()
    listing(
        ["Package", "Version", "yamcps", "Status", "Description", "Index"],
        [
            [
                plugin.package,
                plugin.version or "-",
                _range_text(plugin.yamcps),
                plugin.status(current, installed),
                plugin.summary,
                plugin.index,
            ]
            for plugin in found
        ],
    )
    if not found:
        console(sys.stderr).print(f"No plugin matches {term!r}.", style="yellow")


def _install_plugins(args: argparse.Namespace) -> None:
    loaded = install_plugins(args.names, upgrade=args.upgrade)
    output = console(sys.stderr)
    for identifier in loaded:
        output.print(f"Connector {identifier} is installed.", style="green")
        output.print(f"  Check it: yamcps doctor --connector {identifier}")
    if len(loaded) < len(args.names):
        output.print(
            "Some packages expose no connector with the expected id; "
            "check them with yamcps connectors list.",
            style="yellow",
        )
    output.print("Restart the server to load new plugins.")


def _api_text(api_version: int | None) -> str:
    return "-" if api_version is None else str(api_version)


def _range_text(requirement: str | None) -> str:
    return "-" if requirement is None else requirement or "any"


def _connector_row(name: str, entry: EntryPoint) -> list[str]:
    requires = entry.dist.requires if entry.dist is not None else None
    return [
        name,
        entry.value,
        _api_text(entry_point_api_version(entry)),
        _range_text(yamcps_requirement(requires or [])),
    ]


def _connectors(args: argparse.Namespace) -> None:
    if args.action == "search":
        _search_plugins(args)
    elif args.action == "install":
        _install_plugins(args)
    elif args.action == "uninstall":
        removed = uninstall_plugins(args.names, assume_yes=args.yes)
        console(sys.stderr).print(
            f"Uninstalled {', '.join(removed)}. Restart the server.", style="green"
        )
    else:
        listing(
            ["Connector", "Entry point", "API", "yamcps"],
            [_connector_row(name, entry) for name, entry in sorted(discover().items())],
            plain_headers=False,
        )


def _new_plugin(args: argparse.Namespace) -> None:
    target = create_plugin(args.name, args.directory.expanduser())
    print(f"Created {target}")
    print("Next steps:")
    print(f"  cd {shlex.quote(str(target))}")
    print("  python3 -m venv .venv")
    print("  .venv/bin/python -m pip install -e '.[dev]'")
    print("  .venv/bin/python -m unittest discover -s tests -p 'test_*.py'")


def _download_model(args: argparse.Namespace) -> None:
    print(download_model(args.repo_id, revision=args.revision, destination=args.destination))


def _serve(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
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


_COMMANDS: dict[str, Callable[[argparse.Namespace], None]] = {
    "configs": _manage_configs,
    "models": _download_model,
    "client": _client_config,
    "doctor": _doctor,
    "connectors": _connectors,
    "secrets": _manage_secrets,
    "new-plugin": _new_plugin,
}

_EXPECTED_ERRORS = (
    ConnectorError,
    SecretError,
    ConfigError,
    ModelDownloadError,
    EditorError,
    ClientConfigError,
    HttpSecurityError,
    ScaffoldError,
    PluginSearchError,
    PluginManagerError,
    CommandError,
)


def _run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    command = _COMMANDS.get(args.command)
    if command is not None:
        command(args)
    elif args.command == "serve":
        _serve(args, parser)
    elif code := run_extension(args):
        raise SystemExit(code)


def main() -> None:
    """Parse CLI commands and start the server, manage the vault or run a plugin command."""
    try:
        parser = build_parser(sys.argv[1:])
    except CommandError as exc:
        print(f"yamcps: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    args = parser.parse_args()
    try:
        _configure_logging(args)
    except OSError:
        parser.exit(2, "yamcps: cannot open log file; check --log-path and permissions\n")
    try:
        _run(args, parser)
    except _EXPECTED_ERRORS as exc:
        parser.exit(2, f"yamcps: {exc}\n")
