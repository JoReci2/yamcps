"""Top-level commands contributed by plugins through ``yamcps.cli`` entry points.

An extension is a function ``register(parser: argparse.ArgumentParser) -> None`` published
under the entry point group ``yamcps.cli``. The entry point name is the command name. yamcps
creates the subparser and passes it to ``register()``, which adds arguments or subcommands
and sets a handler with ``parser.set_defaults(handler=...)``. The handler receives the parsed
``argparse.Namespace`` and returns ``None`` or an exit status.

Only the extension matching the typed command is imported: other commands are listed in the
help from their distribution metadata, without importing the plugin.
"""

import argparse
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points

CLI_GROUP = "yamcps.cli"
"""Entry point group of the commands contributed by plugins."""

_NAME = re.compile(r"[a-z][a-z0-9-]*")

Handler = Callable[[argparse.Namespace], int | None]


class CommandError(Exception):
    """Expected failure of an extension command, printed without a traceback (exit status 2)."""


@dataclass(frozen=True)
class CliExtension:
    """One ``yamcps.cli`` entry point and the reason it is ignored, if any.

    Attributes:
        name: Command name, equal to the entry point name.
        entry: Entry point whose target is the ``register()`` function.
        problem: Why the command is not added, or None when it is usable.
    """

    name: str
    entry: EntryPoint
    problem: str | None = None

    @property
    def distribution(self) -> str:
        """Name of the distribution publishing the command, or ``unknown``."""
        dist = self.entry.dist
        return (dist.metadata["Name"] if dist is not None else None) or "unknown"

    @property
    def summary(self) -> str:
        """Help line taken from the distribution summary, without importing the plugin."""
        dist = self.entry.dist
        text = dist.metadata["Summary"] if dist is not None else None
        return text or f"Command provided by {self.distribution}"


def cli_extensions(
    reserved: Collection[str], entries: Iterable[EntryPoint] | None = None
) -> list[CliExtension]:
    """List the commands contributed by plugins, with the reason each one is ignored.

    A name must be kebab-case, must not shadow a built-in command and must be published
    by a single entry point; otherwise the command is ignored and ``yamcps doctor``
    reports it.

    Args:
        reserved: Built-in command names.
        entries: Entry points to inspect; defaults to the installed ``yamcps.cli`` group.

    Returns:
        Extensions sorted by name.
    """
    found = list(entry_points(group=CLI_GROUP) if entries is None else entries)
    names = [entry.name for entry in found]
    result = []
    for entry in sorted(found, key=lambda item: item.name):
        problem = None
        if not _NAME.fullmatch(entry.name):
            problem = "name must be a lowercase kebab-case command"
        elif entry.name in reserved:
            problem = "name shadows a built-in yamcps command"
        elif names.count(entry.name) > 1:
            problem = "name is published by several entry points"
        result.append(CliExtension(entry.name, entry, problem))
    return result


def register_extension(extension: CliExtension, parser: argparse.ArgumentParser) -> None:
    """Import an extension and let it fill its subparser.

    Args:
        extension: Usable extension selected on the command line.
        parser: Subparser created for the extension's command.

    Raises:
        CommandError: The extension cannot be imported or its ``register()`` fails.
    """
    where = f"command {extension.name!r} from {extension.distribution}"
    try:
        register = extension.entry.load()
        if not callable(register):
            raise TypeError("entry point target must be a register(parser) function")
        register(parser)
    except Exception as exc:
        raise CommandError(f"{where} cannot be loaded: {exc}") from exc
    if not callable(parser.get_default("handler")):
        raise CommandError(f"{where} sets no handler; call parser.set_defaults(handler=...)")


def run(args: argparse.Namespace) -> int:
    """Run the handler selected by an extension command.

    Args:
        args: Parsed arguments holding the ``handler`` set by the extension.

    Returns:
        The exit status: 0 when the handler returns None.

    Raises:
        CommandError: The handler reports an expected failure or returns an invalid status.
    """
    handler: Handler = args.handler
    status = handler(args)
    if status is None:
        return 0
    if not isinstance(status, int) or isinstance(status, bool):
        raise CommandError(f"command {args.command!r} returned an invalid exit status")
    return status
