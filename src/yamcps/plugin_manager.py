"""Install and uninstall ``yamcps-*`` plugins with the pip of the running interpreter.

pip installs from the indexes it is configured with, as ``yamcps connectors search``
reads them. yamcps itself is pinned to the running version during an install, so
that a plugin requiring another yamcps fails instead of replacing the server.
"""

import os
import re
import subprocess  # nosec B404
import sys
import tempfile
from collections.abc import Callable, Iterable, Sequence
from importlib.metadata import PackageNotFoundError, version

from yamcps.connectors import discover
from yamcps.plugin_search import PLUGIN_PREFIX, normalize

_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_SPECIFIER = re.compile(r"(?:(?:~=|==|!=|<=|>=|<|>)\s*[A-Za-z0-9.*+!_-]+\s*,?\s*)+")


class PluginManagerError(Exception):
    """A plugin name is invalid or pip cannot install or uninstall it."""


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


def plugin_requirement(name: str) -> tuple[str, str]:
    """Turn ``arr``, ``yamcps-arr`` or ``arr>=0.3`` into a pip requirement.

    Only package names with an optional version range are accepted: paths, URLs
    and pip options are refused, so the command cannot install arbitrary code.

    Args:
        name: Connector identifier or package name, with an optional range.

    Returns:
        The normalized package name, such as ``yamcps-arr``, and the requirement
        passed to pip, such as ``yamcps-arr>=0.3``.

    Raises:
        PluginManagerError: The name is not a plugin package name.
    """
    text = name.strip()
    match = _NAME.match(text)
    specifier = text[match.end() :].strip() if match else ""
    if match is None or (specifier and not _SPECIFIER.fullmatch(specifier)):
        raise PluginManagerError(f"invalid plugin name: {name!r}")
    package = normalize(match.group())
    if package == "yamcps":
        raise PluginManagerError("yamcps itself is not a plugin; upgrade it with pip")
    if not package.startswith(PLUGIN_PREFIX):
        package = PLUGIN_PREFIX + package
    return package, package + specifier.replace(" ", "")


def _running_version() -> str | None:
    try:
        return version("yamcps") or None
    except PackageNotFoundError:
        return None


def _pip(arguments: Sequence[str], runner: Runner) -> None:
    command = [sys.executable, "-m", "pip", *arguments]
    try:
        completed = runner(command, check=False)  # nosec B603
    except OSError as exc:
        raise PluginManagerError(f"cannot run pip: {exc}") from exc
    if completed.returncode != 0:
        raise PluginManagerError(
            f"pip {arguments[0]} failed (exit code {completed.returncode}); "
            "see pip's output above. Without pip in this environment (uv), use "
            "'uv pip install' or 'uv pip uninstall' instead"
        )


def install(
    names: Iterable[str], *, upgrade: bool = False, runner: Runner = subprocess.run
) -> list[str]:
    """Install plugins, keeping the running yamcps version.

    Args:
        names: Connector identifiers or package names, with optional ranges.
        upgrade: Upgrade plugins that are already installed.
        runner: ``subprocess.run``-compatible callable, replaced in tests.

    Returns:
        The installed connector identifiers found among the entry points.

    Raises:
        PluginManagerError: A name is invalid or pip fails, for example because a
            plugin requires another version of yamcps.
    """
    requirements = [plugin_requirement(name) for name in names]
    arguments = ["install", *(["--upgrade"] if upgrade else [])]
    arguments += [requirement for _, requirement in requirements]
    current = _running_version()
    if current is None:
        _pip(arguments, runner)
    else:
        descriptor, path = tempfile.mkstemp(prefix="yamcps-constraints-", suffix=".txt")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as constraints:
                constraints.write(f"yamcps=={current}\n")
            _pip([*arguments, "--constraint", path], runner)
        finally:
            os.unlink(path)
    available = discover()
    identifiers = [package.removeprefix(PLUGIN_PREFIX) for package, _ in requirements]
    return [identifier for identifier in identifiers if identifier in available]


def uninstall(
    names: Iterable[str], *, assume_yes: bool = False, runner: Runner = subprocess.run
) -> list[str]:
    """Uninstall installed plugins.

    Args:
        names: Connector identifiers or package names, without version ranges.
        assume_yes: Skip pip's confirmation prompt.
        runner: ``subprocess.run``-compatible callable, replaced in tests.

    Returns:
        The uninstalled package names.

    Raises:
        PluginManagerError: A name is invalid, has a version range, is not
            installed, or pip fails.
    """
    packages = []
    for name in names:
        package, requirement = plugin_requirement(name)
        if requirement != package:
            raise PluginManagerError(f"uninstall takes a name without version: {name!r}")
        try:
            version(package)
        except PackageNotFoundError as exc:
            raise PluginManagerError(f"plugin {package} is not installed") from exc
        packages.append(package)
    _pip(["uninstall", *(["--yes"] if assume_yes else []), *packages], runner)
    return packages
