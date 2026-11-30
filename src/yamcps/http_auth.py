"""Mandatory shared Bearer authentication for the HTTP transport."""

import hashlib
import hmac
import re

import uvicorn
from mcp.server import MCPServer
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from yamcps.secrets import SecretError
from yamcps.vault import Vault

_TOKEN_KEY = "YAMCPS_YAMCPS_SERVER_BEARER_TOKEN"
_TOKEN_COMMAND = "yamcps secrets set --connector yamcps-server --name bearer-token"
_BEARER_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*", re.ASCII)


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
        raise SecretError(f"Missing HTTP Bearer token; run '{_TOKEN_COMMAND}' in a terminal")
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


def run_authenticated_http(server: MCPServer, *, host: str, port: int, token: str) -> None:
    """Run the SDK HTTP application behind Bearer authentication.

    Args:
        server: Composed MCP server.
        host: Listening IPv4 or IPv6 address.
        port: Listening TCP port.
        token: Shared token loaded from the encrypted vault.
    """
    app = server.streamable_http_app(host=host)
    app.add_middleware(BearerMiddleware, token=token)
    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)
