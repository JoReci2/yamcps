"""Diagnostic results shared by ``yamcps doctor`` and plugin ``doctor_checks()`` hooks."""

from dataclasses import dataclass
from enum import StrEnum


class Status(StrEnum):
    """Outcome of one check, ordered from harmless to blocking."""

    OK = "ok"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class Check:
    """One diagnostic line; messages never contain secret values.

    Attributes:
        status: Outcome of the check.
        subject: What was checked, such as python or demo/secret token.
        detail: Human-readable result.
        fix: Command or action that resolves a warning or an error.

    Example:
        ```python
        from yamcps import Check, Status

        Check(Status.WARNING, "cache", "cache directory missing", "mkdir ~/.cache/my-api")
        ```
    """

    status: Status
    subject: str
    detail: str
    fix: str = ""
