"""Network exposure guards for the HTTP transport: listen address and Origin checks."""

import logging
from collections.abc import Iterable
from ipaddress import IPv6Address, ip_address
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

ALLOW_REMOTE_FLAG = "--allow-remote"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_LOOPBACK_SCHEMES = ("http", "https")
_DEFAULT_PORTS = {"http": 80, "https": 443}
_HTTPS_HINT = (
    "the Bearer token travels in clear text over HTTP: put HTTPS in front of the server "
    "(reverse proxy or encrypted tunnel)"
)

logger = logging.getLogger(__name__)


class HttpSecurityError(ValueError):
    """The requested HTTP exposure is refused without an explicit opt-in."""


def is_all_interfaces(ip: str) -> bool:
    """Tell whether a listening address binds every network interface.

    Args:
        ip: Valid IPv4 or IPv6 address.

    Returns:
        True for ``0.0.0.0``, ``::`` and the IPv4-mapped ``::ffff:0.0.0.0``.

    Examples:
        >>> is_all_interfaces("::"), is_all_interfaces("127.0.0.1")
        (True, False)
    """
    address = ip_address(ip)
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_unspecified
    return address.is_unspecified


def check_listen_address(ip: str, *, allow_remote: bool) -> None:
    """Refuse to listen on every interface unless the operator opted in.

    Args:
        ip: Valid IPv4 or IPv6 listening address.
        allow_remote: Whether ``--allow-remote`` was given.

    Raises:
        HttpSecurityError: ``ip`` binds every interface and ``allow_remote`` is false.
    """
    if is_all_interfaces(ip) and not allow_remote:
        raise HttpSecurityError(
            f"--ip {ip} listens on every network interface; add {ALLOW_REMOTE_FLAG} to "
            f"confirm, or pass the address of a single interface. Remember that {_HTTPS_HINT}"
        )


def exposure_warning(ip: str) -> str | None:
    """Describe the risk of a listening address reachable from the network.

    Args:
        ip: Valid IPv4 or IPv6 listening address.

    Returns:
        A warning for non-loopback addresses, None for loopback ones.
    """
    if ip_address(ip).is_loopback:
        return None
    return f"HTTP listens on {ip}, reachable from the network; {_HTTPS_HINT}"


def normalize_origin(value: str) -> str:
    """Return the serialized form a browser sends for an origin.

    The scheme and host are lowercased and the default port of ``http`` and
    ``https`` is dropped. Paths, queries, fragments and credentials are refused.

    Args:
        value: Origin such as ``https://app.example.com`` or ``http://localhost:3000``.

    Returns:
        Normalized ``scheme://host[:port]``.

    Raises:
        ValueError: The value is not a ``scheme://host[:port]`` origin.

    Examples:
        >>> normalize_origin("HTTPS://App.Example.com:443/")
        'https://app.example.com'
    """
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"invalid origin {value!r}") from exc
    extras = (parts.path.strip("/"), parts.query, parts.fragment, "@" in parts.netloc)
    if not parts.scheme or not parts.hostname or any(extras) or "*" in value:
        raise ValueError(f"invalid origin {value!r}; expected scheme://host[:port]")
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    host = f"[{host}]" if ":" in host else host
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def _is_loopback_origin(origin: str) -> bool:
    parts = urlsplit(origin)
    host = parts.netloc.rpartition(":")[0] if parts.port is not None else parts.netloc
    return parts.scheme in _LOOPBACK_SCHEMES and host in LOOPBACK_HOSTS


def origin_allowed(origin: str, allowed_origins: Iterable[str]) -> bool:
    """Tell whether a received Origin header may reach the MCP endpoint.

    Loopback origins (``localhost``, ``127.0.0.1`` and ``[::1]`` over HTTP or
    HTTPS, any port) are always allowed; other origins must be listed.

    Args:
        origin: Raw Origin header value.
        allowed_origins: Normalized origins from ``--allowed-origin``.

    Returns:
        True when the origin is valid and allowed.
    """
    try:
        normalized = normalize_origin(origin)
    except ValueError:
        return False
    return _is_loopback_origin(normalized) or normalized in allowed_origins


def sdk_transport_security(
    host: str, allowed_origins: Iterable[str]
) -> TransportSecuritySettings | None:
    """Keep the SDK Host check on loopback and align its Origin list with yamcps.

    The SDK enables DNS rebinding protection only for its usual loopback
    addresses and with its own Origin list, which would reject the origins
    added with ``--allowed-origin``. On loopback addresses, the Host check is
    kept (extended to the listening address) and every origin accepted by
    :class:`OriginMiddleware` is accepted. Elsewhere the SDK default applies.

    Args:
        host: Listening IPv4 or IPv6 address.
        allowed_origins: Normalized extra origins.

    Returns:
        Settings for ``streamable_http_app``, or None to keep the SDK default.
    """
    address = ip_address(host)
    if not address.is_loopback:
        return None
    listening = f"[{address}]" if address.version == 6 else str(address)
    hosts = dict.fromkeys([*LOOPBACK_HOSTS, listening])
    origins = [
        f"{scheme}://{name}{suffix}"
        for scheme in _LOOPBACK_SCHEMES
        for name in LOOPBACK_HOSTS
        for suffix in ("", ":*")
    ]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[f"{name}:*" for name in hosts],
        allowed_origins=[*origins, *allowed_origins],
    )


class OriginMiddleware:
    """Reject browser requests from unexpected origins (DNS rebinding protection).

    Requests without an Origin header, such as those of desktop MCP clients,
    are forwarded unchanged. A request with an Origin header outside the
    loopback origins and ``allowed_origins`` receives HTTP 403, whatever the
    listening address.
    """

    def __init__(self, app: ASGIApp, allowed_origins: Iterable[str] = ()) -> None:
        """Store the normalized allowlist.

        Args:
            app: Protected ASGI application.
            allowed_origins: Extra origins; loopback origins are always allowed.

        Raises:
            ValueError: An allowed origin is malformed.
        """
        self.app = app
        self.allowed_origins = frozenset(normalize_origin(origin) for origin in allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Check the Origin header of HTTP requests and forward lifecycle events.

        Args:
            scope: ASGI connection metadata.
            receive: Incoming event callable.
            send: Outgoing event callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        origins = [value for name, value in scope["headers"] if name.lower() == b"origin"]
        if not origins:
            await self.app(scope, receive, send)
            return
        origin = origins[0].decode("latin-1")
        if len(origins) == 1 and origin_allowed(origin, self.allowed_origins):
            await self.app(scope, receive, send)
            return
        logger.warning(
            "Rejected HTTP request from origin %r; allow it with --allowed-origin", origin[:200]
        )
        response = JSONResponse(
            {"error": "invalid_origin"}, status_code=403, headers={"Cache-Control": "no-store"}
        )
        await response(scope, receive, send)
