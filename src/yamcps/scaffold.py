"""Generate the skeleton of a standalone yamcps connector plugin."""

import re
import shutil
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from string import Template

from yamcps.connectors import PLUGIN_API_VERSION

# Version range written in generated plugins: the oldest release shipping
# ``yamcps.testing`` up to the next minor release. Raise both bounds after each
# minor release, as CONTRIBUTING.md asks plugin authors to do.
YAMCPS_REQUIREMENT = "yamcps>=0.5.0,<0.6"

# Skill names are limited to 64 characters and the generated skill is "<id>-use".
MAX_ID_LENGTH = 60
_ID_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_DISTRIBUTION_PREFIX = "yamcps-"

# Generated path (formatted with the plugin names) -> template resource.
_FILES = (
    ("pyproject.toml", "pyproject.toml.tmpl"),
    ("README.md", "README.md.tmpl"),
    (".gitignore", "gitignore.tmpl"),
    ("src/{module}/__init__.py", "connector.py.tmpl"),
    ("src/{module}/skills/{id}-use/SKILL.md", "SKILL.md.tmpl"),
    ("tests/test_{prefix}.py", "test_connector.py.tmpl"),
)


class ScaffoldError(Exception):
    """The plugin name is invalid or the target directory cannot be created."""


@dataclass(frozen=True)
class PluginNames:
    """Names derived from a connector identifier, following the plugin convention.

    Attributes:
        id: Kebab-case connector identifier and entry point name, such as ``my-api``.
        distribution: Distribution and directory name, such as ``yamcps-my-api``.
        module: Python package name, such as ``yamcps_my_api``.
        prefix: Prefix of tool and prompt names without its final underscore,
            such as ``my_api``.
        class_name: Connector class name, such as ``MyApiConnector``.
    """

    id: str
    distribution: str
    module: str
    prefix: str
    class_name: str

    def values(self) -> dict[str, str]:
        """Return the substitutions applied to paths and templates.

        Returns:
            Placeholder names mapped to their values.
        """
        return {
            "id": self.id,
            "distribution": self.distribution,
            "module": self.module,
            "prefix": self.prefix,
            "class_name": self.class_name,
            "requirement": YAMCPS_REQUIREMENT,
            "api_version": str(PLUGIN_API_VERSION),
        }


def plugin_names(connector_id: str) -> PluginNames:
    """Validate a connector identifier and derive the names of its plugin.

    Args:
        connector_id: Kebab-case identifier such as ``my-api``, without the
            ``yamcps-`` distribution prefix.

    Returns:
        The distribution, module, prefix and class names of the plugin.

    Raises:
        ScaffoldError: The identifier is not lowercase kebab-case starting with a
            letter, is too long, or starts with ``yamcps-``.

    Example:
        >>> plugin_names("my-api").class_name
        'MyApiConnector'
    """
    if connector_id.startswith(_DISTRIBUTION_PREFIX):
        raise ScaffoldError(
            f"pass the connector id without the {_DISTRIBUTION_PREFIX!r} prefix, "
            f"for example {connector_id.removeprefix(_DISTRIBUTION_PREFIX)!r}"
        )
    if not _ID_PATTERN.fullmatch(connector_id):
        raise ScaffoldError(
            f"invalid connector id {connector_id!r}: use lowercase letters, digits and "
            "single hyphens, starting with a letter, such as 'my-api'"
        )
    if len(connector_id) > MAX_ID_LENGTH:
        raise ScaffoldError(f"connector id must have at most {MAX_ID_LENGTH} characters")
    prefix = connector_id.replace("-", "_")
    return PluginNames(
        id=connector_id,
        distribution=_DISTRIBUTION_PREFIX + connector_id,
        module=f"yamcps_{prefix}",
        prefix=prefix,
        class_name="".join(part.capitalize() for part in connector_id.split("-")) + "Connector",
    )


def render_files(names: PluginNames) -> dict[str, str]:
    """Render every file of a new plugin project.

    Args:
        names: Names returned by ``plugin_names()``.

    Returns:
        File contents keyed by POSIX path relative to the project directory.
    """
    templates = files("yamcps").joinpath("templates", "new_plugin")
    values = names.values()
    return {
        path.format(**values): Template(
            templates.joinpath(resource).read_text(encoding="utf-8")
        ).substitute(values)
        for path, resource in _FILES
    }


def create_plugin(connector_id: str, parent: Path) -> Path:
    """Create a standalone plugin project ``yamcps-<id>`` in a directory.

    The project contains a Hatchling ``pyproject.toml`` with its entry point, a
    package with a minimal connector, a bundled ``SKILL.md``, tests based on
    ``yamcps.testing`` and a README. Existing files are never overwritten.

    Args:
        connector_id: Kebab-case connector identifier, such as ``my-api``.
        parent: Directory receiving the new project; created when missing.

    Returns:
        The path of the new project directory.

    Raises:
        ScaffoldError: The identifier is invalid, the project directory already
            exists, or a file cannot be written.
    """
    names = plugin_names(connector_id)
    target = parent / names.distribution
    contents = render_files(names)
    _make_project_directory(parent, target)
    try:
        for relative, text in contents.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    except OSError as exc:
        shutil.rmtree(target, ignore_errors=True)
        raise ScaffoldError(f"cannot write {target}: {exc.strerror or exc}") from exc
    return target


def _make_project_directory(parent: Path, target: Path) -> None:
    exists = ScaffoldError(f"{target} already exists; choose another name or --directory")
    if target.exists() or target.is_symlink():
        raise exists
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ScaffoldError(f"cannot create {parent}: {exc.strerror or exc}") from exc
    try:
        target.mkdir()
    except FileExistsError as exc:
        raise exists from exc
    except OSError as exc:
        raise ScaffoldError(f"cannot create {target}: {exc.strerror or exc}") from exc
