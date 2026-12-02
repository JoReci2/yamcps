"""Mandatory shared Bearer authentication for the HTTP transport."""

import hashlib
import hmac
import re
import secrets
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

import uvicorn
from mcp.server import MCPServer
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from yamcps.http_security import OriginMiddleware, normalize_origin, sdk_transport_security
from yamcps.onboarding import initialize_vault
from yamcps.secrets import SecretError
from yamcps.vault import Vault

_TOKEN_KEY = "YAMCPS_YAMCPS_SERVER_BEARER_TOKEN"
_TOKEN_COMMAND = "yamcps secrets set --connector yamcps-server --name bearer-token"
_CREATED_KEY = _TOKEN_KEY + "_CREATED_AT"
_BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*", re.ASCII)
ROTATE_COMMAND = "yamcps secrets rotate-token"
MIN_TOKEN_LENGTH = 32
MIN_TOKEN_DISTINCT = 10
DEFAULT_TOKEN_MAX_AGE_DAYS = 90


def is_weak_token(token: str) -> bool:
    """Tell whether a Bearer token is too short or too repetitive.

    Args:
        token: Raw credential; never logged.

    Returns:
        True when the token has fewer than ``MIN_TOKEN_LENGTH`` characters or
        fewer than ``MIN_TOKEN_DISTINCT`` distinct characters.
    """
    return len(token) < MIN_TOKEN_LENGTH or len(set(token)) < MIN_TOKEN_DISTINCT


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def token_created_at(values: Mapping[str, str]) -> datetime | None:
    """Return the creation date recorded for the current Bearer token.

    The date is stored in the vault next to a fingerprint of the token it
    belongs to, so a token replaced by ``secrets set`` or the editor is not
    mistaken for the previously rotated one.

    Args:
        values: Decrypted vault content.

    Returns:
        Timezone-aware creation date, or None when it is unknown or stale.
    """
    token = values.get(_TOKEN_KEY, "")
    stamp, _, fingerprint = values.get(_CREATED_KEY, "").partition(" ")
    if not token or not hmac.compare_digest(fingerprint, _fingerprint(token)):
        return None
    try:
        created = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return created if created.tzinfo is not None else None


def token_warnings(
    values: Mapping[str, str], *, max_age_days: int, now: datetime | None = None
) -> list[str]:
    """Describe weaknesses of the configured Bearer token without its value.

    Args:
        values: Decrypted vault content holding a token.
        max_age_days: Age threshold in days; 0 disables the age check.
        now: Reference time, defaulting to the current UTC time.

    Returns:
        Human-readable warnings, empty when the token is strong and recent.
    """
    token = values.get(_TOKEN_KEY, "")
    warnings = []
    if is_weak_token(token):
        warnings.append(
            f"HTTP Bearer token is weak (fewer than {MIN_TOKEN_LENGTH} characters or "
            f"{MIN_TOKEN_DISTINCT} distinct characters); run '{ROTATE_COMMAND}'"
        )
    if max_age_days > 0:
        created = token_created_at(values)
        if created is None:
            warnings.append(
                f"HTTP Bearer token creation date is unknown; run '{ROTATE_COMMAND}' "
                "to replace it and record its date"
            )
        else:
            age = ((now or datetime.now(UTC)) - created).days
            if age > max_age_days:
                warnings.append(
                    f"HTTP Bearer token is {age} days old (limit: {max_age_days}); "
                    f"run '{ROTATE_COMMAND}'"
                )
    return warnings


def rotate_bearer_token(vault: Vault, *, now: datetime | None = None) -> str:
    """Replace the HTTP Bearer token with a strong random one and date it.

    The vault is initialized when it does not exist yet. The new token and its
    creation date are written in a single encrypted transaction.

    Args:
        vault: Selected credential store.
        now: Creation time to record, defaulting to the current UTC time.

    Returns:
        The new token, to be shown once to the operator and never logged.

    Raises:
        SecretError: The vault cannot be initialized, read or updated.
    """
    token = secrets.token_urlsafe(32)
    while is_weak_token(token):  # pragma: no cover - astronomically unlikely
        token = secrets.token_urlsafe(32)
    created = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
    if not vault.path.exists() and not vault.key_file.exists():
        initialize_vault(vault)
    vault.update({_TOKEN_KEY: token, _CREATED_KEY: f"{created} {_fingerprint(token)}"})
    return token


def load_bearer_token(vault: Vault) -> str:
    """Read the server token exclusively from the encrypted vault.

    Args:
        vault: Selected credential store.

    Returns:
        Configured token; callers must never log it.

    Raises:
        SecretError: The token is missing, invalid, or the vault cannot be read.
    """
    values = vault.values() if vault.path.exists() or vault.key_file.exists() else {}
    token = values.get(_TOKEN_KEY, "")
    if not token:
        raise SecretError(
            f"Missing HTTP Bearer token; run '{ROTATE_COMMAND}' or '{_TOKEN_COMMAND}' in a terminal"
        )
    if _BEARER_TOKEN.fullmatch(token) is None:
        raise SecretError("Invalid HTTP Bearer token format; configure a new token in the vault")
    return token


class BearerMiddleware:
    """Require the same shared token on every HTTP request before MCP processing."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        """Store a digest of the expected credential.

        Args:
            app: Protected ASGI application.
            token: Nonempty RFC 6750 credential obtained from the vault.

        Raises:
            SecretError: The configured credential is malformed.
        """
        if _BEARER_TOKEN.fullmatch(token) is None:
            raise SecretError("Invalid HTTP Bearer token format")
        self.app = app
        self._digest = hashlib.sha256(token.encode("utf-8")).digest()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Authorize HTTP requests and forward ASGI lifecycle events.

        Args:
            scope: ASGI connection metadata.
            receive: Incoming event callable.
            send: Outgoing event callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = [value for name, value in scope["headers"] if name.lower() == b"authorization"]
        valid = False
        if len(headers) == 1:
            scheme, separator, credential = headers[0].partition(b" ")
            if separator and scheme.lower() == b"bearer" and credential:
                valid = hmac.compare_digest(hashlib.sha256(credential).digest(), self._digest)
        if not valid:
            response = JSONResponse(
                {"error": "invalid_token"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="yamcps"', "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def run_authenticated_http(
    server: MCPServer,
    *,
    host: str,
    port: int,
    token: str,
    allowed_origins: Iterable[str] = (),
) -> None:
    """Run the SDK HTTP application behind Origin checks and Bearer authentication.

    Requests carrying an Origin header outside the loopback origins and
    ``allowed_origins`` are rejected with HTTP 403 before authentication.

    Args:
        server: Composed MCP server.
        host: Listening IPv4 or IPv6 address.
        port: Listening TCP port.
        token: Shared token loaded from the encrypted vault.
        allowed_origins: Extra browser origins allowed besides loopback ones.

    Raises:
        ValueError: An allowed origin is malformed.
    """
    origins = sorted({normalize_origin(origin) for origin in allowed_origins})
    app = server.streamable_http_app(
        host=host, transport_security=sdk_transport_security(host, origins)
    )
    app.add_middleware(BearerMiddleware, token=token)
    app.add_middleware(OriginMiddleware, allowed_origins=origins)
    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)
