"""One-pass installation diagnostics; never prints secret values or uses the network."""

import importlib.util
import inspect
import json
import os
import platform
import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from importlib.metadata import EntryPoint, PackageNotFoundError, entry_points, version
from pathlib import Path
from typing import Any

from yamcps.cli_extensions import cli_extensions
from yamcps.configs import ConfigError, ConfigStore, ConnectorConfigs, _key, config_requirements
from yamcps.connectors import Connector, ConnectorError, configure_peers, load
from yamcps.diagnostics import Check, Status
from yamcps.http_auth import (
    _BEARER_TOKEN,
    _TOKEN_KEY,
    DEFAULT_TOKEN_MAX_AGE_DAYS,
    MIN_TOKEN_LENGTH,
    ROTATE_COMMAND,
    is_weak_token,
    token_warnings,
)
from yamcps.onboarding import requirements_for_configs
from yamcps.rag import RagConfig
from yamcps.secrets import ConnectorSecrets, SecretError
from yamcps.vault import Vault

MIN_PYTHON = (3, 12)
BUILTIN_COMMANDS = frozenset(
    {"serve", "connectors", "secrets", "configs", "models", "client", "doctor", "new-plugin"}
)
"""Top-level commands of yamcps itself, which plugin commands cannot shadow."""


def _ok(subject: str, detail: str) -> Check:
    return Check(Status.OK, subject, detail)


def _warning(subject: str, detail: str, fix: str = "") -> Check:
    return Check(Status.WARNING, subject, detail, fix)


def _error(subject: str, detail: str, fix: str = "") -> Check:
    return Check(Status.ERROR, subject, detail, fix)


def check_python(info: Sequence[int] | None = None) -> list[Check]:
    """Check the interpreter version and the installed yamcps distribution.

    Args:
        info: Interpreter version tuple; defaults to the running interpreter.

    Returns:
        Python and yamcps checks.
    """
    current = tuple(info if info is not None else sys.version_info[:3])
    text = ".".join(str(part) for part in current)
    minimum = ".".join(str(part) for part in MIN_PYTHON)
    checks = [
        _ok("python", f"{text} ({platform.python_implementation()}, {sys.executable})")
        if current[:2] >= MIN_PYTHON
        else _error("python", f"{text} is not supported", f"Use Python {minimum} or newer")
    ]
    try:
        checks.append(_ok("yamcps", version("yamcps")))
    except PackageNotFoundError:
        checks.append(
            _warning(
                "yamcps", "running from sources without installed metadata", "pip install -e ."
            )
        )
    return checks


def _load_plugin(
    name: str,
    value: str | None,
    loader: Callable[[list[str]], list[Connector]],
    loaded: list[Connector],
) -> Check:
    subject = f"plugin {name}"
    if value is None:
        return _error(subject, "not installed", f"pip install yamcps-{name}")
    try:
        loaded.extend(loader([name]))
    except ConnectorError as exc:
        return _error(subject, str(exc), "Check the plugin and its dependencies")
    return _ok(subject, f"loaded from {value}")


def check_plugins(
    entries: Iterable[EntryPoint],
    selected: Sequence[str] | None,
    loader: Callable[[list[str]], list[Connector]] = load,
) -> tuple[list[Check], list[Connector]]:
    """Discover entry points and load each selected plugin independently.

    Args:
        entries: Entry points of the yamcps.connectors group.
        selected: Explicit --connector selection, or None for every plugin.
        loader: Loader used for one connector at a time.

    Returns:
        Plugin checks and the connectors that loaded successfully.
    """
    entries = list(entries)
    counts = Counter(entry.name for entry in entries)
    checks = [
        _error(
            f"plugin {name}",
            f"{count} distributions declare this connector identifier",
            "Uninstall the duplicate distribution",
        )
        for name, count in sorted(counts.items())
        if count > 1
    ]
    if not entries:
        checks.append(
            _error("plugins", "no connector installed", "pip install yamcps-<name> in this venv")
        )
        return checks, []
    names = list(dict.fromkeys(selected)) if selected else sorted(counts)
    values = {entry.name: entry.value for entry in entries}
    connectors: list[Connector] = []
    for name in names:
        if counts[name] <= 1:
            checks.append(_load_plugin(name, values.get(name), loader, connectors))
    return checks, connectors


def _resolve_configs(
    connector: Connector, stored: Mapping[str, str], environ: Mapping[str, str]
) -> tuple[list[Check], dict[str, str]]:
    checks = []
    values: dict[str, str] = {}
    command = f"yamcps configs set --connector {connector.id}"
    try:
        specs = config_requirements(connector)
    except ConfigError as exc:
        return [_error(f"{connector.id} configs", str(exc), "Fix the plugin declaration")], values
    for spec in specs:
        key = _key(connector.id, spec.name)
        subject = f"{connector.id}/{spec.name}"
        value = stored.get(key, environ.get(key, spec.default))
        if value is None or (value == "" and spec.default is None):
            checks.append(
                _error(
                    f"config {subject}", "required, not configured", f"{command} --name {spec.name}"
                )
            )
            continue
        values[key] = value
        source = "config file" if key in stored else "environment" if key in environ else "default"
        checks.append(_ok(f"config {subject}", f"set ({source})"))
    return checks, values


def _secret_checks(
    connector: Connector, configs: Mapping[str, str], vault_values: Mapping[str, str]
) -> list[Check]:
    try:
        specs = requirements_for_configs(connector, ConnectorConfigs(connector.id, configs))
    except ConnectorError as exc:
        return [_error(f"{connector.id} secrets", str(exc), "Fix configs, then rerun doctor")]
    view = ConnectorSecrets(connector.id, vault_values)
    command = f"yamcps secrets set --connector {connector.id}"
    return [
        _ok(f"secret {connector.id}/{spec.name}", "set (value hidden)")
        if view.get(spec.name) is not None
        else _error(
            f"secret {connector.id}/{spec.name}",
            "required, missing",
            f"{command} --name {spec.name}",
        )
        for spec in specs
    ]


def check_settings(
    connectors: Sequence[Connector],
    store: ConfigStore,
    vault_values: Mapping[str, str] | None,
    environ: Mapping[str, str] | None = None,
) -> list[Check]:
    """Report required configurations and secrets without displaying any value.

    Args:
        connectors: Successfully loaded connectors.
        store: Plaintext configuration file.
        vault_values: Decrypted vault content, or None when the vault is unreadable.
        environ: Fallback environment for configurations; defaults to os.environ.

    Returns:
        One check per declared configuration field and active secret.
    """
    try:
        stored = store.values()
    except ConfigError as exc:
        return [_error("config file", f"{exc}: {store.path}", "Fix or move the JSON file")]
    checks = []
    for connector in connectors:
        config_checks, configs = _resolve_configs(
            connector, stored, os.environ if environ is None else environ
        )
        checks.extend(config_checks)
        if vault_values is not None:
            checks.extend(_secret_checks(connector, configs, vault_values))
    return checks


def read_vault(vault: Vault) -> tuple[list[Check], dict[str, str] | None]:
    """Decrypt the vault once, without reporting any value.

    Args:
        vault: Selected vault and key.

    Returns:
        Vault checks and its values, or None when it cannot be read.
    """
    if not vault.path.exists() and not vault.key_file.exists():
        return [_warning("vault", f"not initialized: {vault.path}", "yamcps secrets init")], {}
    try:
        values = vault.values()
    except SecretError as exc:
        fix = "Check --vault/--key-file and file permissions"
        return [_error("vault", f"{exc}: {vault.path}", fix)], None
    return [_ok("vault", f"{len(values)} secret(s) in {vault.path}")], values


def check_bearer_token(vault_values: Mapping[str, str] | None) -> list[Check]:
    """Check presence, format, strength and age of the HTTP Bearer token.

    Args:
        vault_values: Decrypted vault content, or None when the vault is unreadable.

    Returns:
        A single check; missing tokens only matter for the HTTP transport.
    """
    if vault_values is None:
        return []
    token = vault_values.get(_TOKEN_KEY, "")
    if not token:
        return [_warning("http token", "missing; required for --transport http", ROTATE_COMMAND)]
    if _BEARER_TOKEN.fullmatch(token) is None:
        return [_error("http token", "invalid format", ROTATE_COMMAND)]
    if is_weak_token(token):
        return [
            _warning(
                "http token",
                f"weak; use at least {MIN_TOKEN_LENGTH} random characters",
                ROTATE_COMMAND,
            )
        ]
    if problems := token_warnings(vault_values, max_age_days=DEFAULT_TOKEN_MAX_AGE_DAYS):
        detail = problems[0].removeprefix("HTTP Bearer token ").removeprefix("is ")
        detail = detail.split(";")[0]
        return [_warning("http token", detail, ROTATE_COMMAND)]
    return [_ok("http token", "set (value hidden)")]


def _model_problem(path: Path) -> str | None:
    if not path.is_dir():
        return "not found"
    try:
        modules = json.loads((path / "modules.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "modules.json missing or invalid"
    if not isinstance(modules, list) or not modules:
        return "modules.json is not a Sentence Transformers pipeline"
    weights = (*path.rglob("*.safetensors"), *path.rglob("*.bin"))
    return None if weights else "model weights missing"


def _rag_config(connector: Any) -> RagConfig | None:
    declare = getattr(connector, "rag_config", None)
    configure = getattr(connector, "configure_rag", None)
    if declare is None and configure is None:
        return None
    if not callable(declare) or not callable(configure):
        raise TypeError
    if inspect.iscoroutinefunction(declare) or inspect.iscoroutinefunction(configure):
        raise TypeError
    config = declare()
    if not isinstance(config, RagConfig):
        raise TypeError
    return config


def _rag_check(connector: Connector, config: RagConfig, installed: bool) -> Check:
    subject = f"rag {connector.id}"
    if config.index_factory is not None:
        return _ok(subject, "plugin-owned backend; its models are not checked")
    if config.model_path is None:
        return _ok(subject, "lexical search, no model required")
    path = config.model_path.expanduser().absolute()
    if not installed:
        return _error(subject, "sentence-transformers not installed", "pip install 'yamcps[rag]'")
    problem = _model_problem(path)
    if problem is not None:
        fix = f"yamcps models download <organization/model> --destination {path}"
        return _error(subject, f"model {path}: {problem}", fix)
    return _ok(subject, f"model ready: {path}")


def check_rag(connectors: Sequence[Connector], *, installed: bool | None = None) -> list[Check]:
    """Check declared RAG models locally, without loading or downloading them.

    Args:
        connectors: Successfully loaded connectors.
        installed: Whether sentence-transformers is importable; detected when None.

    Returns:
        One check per connector declaring RAG hooks.
    """
    if installed is None:
        installed = importlib.util.find_spec("sentence_transformers") is not None
    checks = []
    for connector in connectors:
        try:
            config = _rag_config(connector)
        except Exception:
            checks.append(
                _error(
                    f"rag {connector.id}",
                    "invalid rag_config()/configure_rag() hooks",
                    "Provide synchronous hooks returning RagConfig",
                )
            )
            continue
        if config is not None:
            checks.append(_rag_check(connector, config, installed))
    return checks


def _plugin_checks(connector: Connector) -> list[Check]:
    hook = getattr(connector, "doctor_checks", None)
    if hook is None:
        return []
    subject = f"{connector.id}/doctor"
    if not callable(hook) or inspect.iscoroutinefunction(hook):
        return [_error(subject, "doctor_checks must be a synchronous callable")]
    try:
        results = list(hook())
    except Exception as exc:
        return [_error(subject, f"doctor_checks() failed: {type(exc).__name__}: {exc}")]
    if not all(isinstance(result, Check) for result in results):
        return [_error(subject, "doctor_checks() must return yamcps.Check instances")]
    return [
        Check(result.status, f"{connector.id}/{result.subject}", result.detail, result.fix)
        for result in results
    ]


def check_plugin_diagnostics(connectors: Sequence[Connector]) -> list[Check]:
    """Collect plugin-specific checks from the optional ``doctor_checks()`` hooks.

    ``configure_peers()`` hooks run first, without secrets or settings, so that a plugin
    can inspect the other loaded connectors. A failing plugin never hides the others.

    Args:
        connectors: Successfully loaded connectors.

    Returns:
        Plugin checks, each subject prefixed with its connector id.
    """
    try:
        configure_peers(connectors)
    except ConnectorError as exc:
        return [_error("plugins peers", str(exc))]
    checks: list[Check] = []
    for connector in connectors:
        checks.extend(_plugin_checks(connector))
    return checks


def check_cli_extensions(
    reserved: Collection[str], entries: Iterable[EntryPoint] | None = None
) -> list[Check]:
    """Report plugin commands that the CLI ignores, without importing them.

    Args:
        reserved: Built-in command names.
        entries: ``yamcps.cli`` entry points; defaults to the installed ones.

    Returns:
        One check per plugin command.
    """
    return [
        _error(
            f"command {extension.name}",
            f"{extension.distribution}: {extension.problem}",
            "Rename the yamcps.cli entry point or uninstall one of the plugins",
        )
        if extension.problem
        else _ok(f"command {extension.name}", f"provided by {extension.distribution}")
        for extension in cli_extensions(reserved, entries)
    ]


def diagnose(selected: Sequence[str] | None, *, vault: Vault, store: ConfigStore) -> list[Check]:
    """Run every check in one pass.

    Args:
        selected: Explicit --connector selection, or None for every plugin.
        vault: Selected vault and key.
        store: Selected plaintext configuration file.

    Returns:
        Ordered checks: environment, plugins, vault, settings, HTTP token, RAG,
        plugin checks and CLI extensions.
    """
    checks = check_python()
    plugin_checks, connectors = check_plugins(entry_points(group="yamcps.connectors"), selected)
    vault_checks, values = read_vault(vault)
    return [
        *checks,
        *plugin_checks,
        *vault_checks,
        *check_settings(connectors, store, values),
        *check_bearer_token(values),
        *check_rag(connectors),
        *check_plugin_diagnostics(connectors),
        *check_cli_extensions(BUILTIN_COMMANDS),
    ]


def exit_code(checks: Iterable[Check]) -> int:
    """Map checks to a process status usable in scripts.

    Args:
        checks: Diagnostic results.

    Returns:
        1 when any check failed, otherwise 0 (warnings do not fail).
    """
    return 1 if any(check.status is Status.ERROR for check in checks) else 0
