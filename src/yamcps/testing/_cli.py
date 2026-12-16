"""Run the yamcps command line in-process, for plugin commands and doctor checks."""

import io
import sys
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from unittest.mock import patch

from yamcps.connectors import Connector
from yamcps.diagnostics import Check
from yamcps.doctor import check_plugin_diagnostics


@dataclass(frozen=True)
class CliResult:
    """Outcome of one in-process ``yamcps`` invocation.

    Attributes:
        code: Exit status, 0 on success.
        stdout: Captured standard output.
        stderr: Captured standard error.
    """

    code: int
    stdout: str
    stderr: str


def run_cli(argv: Sequence[str]) -> CliResult:
    """Run ``yamcps`` with the given arguments, without writing the user's log file.

    Plugin commands (``yamcps.cli`` entry points) are found as in a real invocation, so
    the plugin must be installed.

    Args:
        argv: Arguments after ``yamcps``, such as ``["rag", "status"]``.

    Returns:
        Exit status and captured output.

    Example:
        ```python
        result = run_cli(["my-api", "ping"])
        assert result.code == 0, result.stderr
        ```
    """
    from yamcps.cli import main

    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    with (
        patch.object(sys, "argv", ["yamcps", *argv]),
        patch("yamcps.cli._configure_logging"),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        try:
            main()
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1 if exc.code else 0
            if isinstance(exc.code, str):
                print(exc.code, file=sys.stderr)
    return CliResult(code, stdout.getvalue(), stderr.getvalue())


def collect_doctor_checks(*connectors: Connector) -> list[Check]:
    """Run ``configure_peers()`` then ``doctor_checks()`` as ``yamcps doctor`` does.

    Args:
        connectors: Connector instances, in load order; pass peers after the tested one.

    Returns:
        Checks with subjects prefixed by the connector id; a failing hook yields an
        ``error`` check instead of raising.
    """
    return check_plugin_diagnostics(list(connectors))
