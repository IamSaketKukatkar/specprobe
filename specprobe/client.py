"""The HTTP client: small, sequential, and deliberately hard to point at the wrong host.

Safety rules enforced here (they are the reason this is not just ``urllib``):

* The target must be a loopback address unless its host name was explicitly
  allowed. A fuzzer sends hundreds of strange and destructive requests; it
  must never hit a machine by accident.
* Plain ``http`` to a non-loopback host needs a second explicit opt-in.
* Redirects are never followed, so a server cannot bounce the tester elsewhere.
* No credentials are ever added: no cookie jar, no ``.netrc``, no proxy
  settings from the environment, and URLs with ``user:password@`` are refused.
  Only headers the user passed in are sent.
* Every request has a timeout, every response body has a size cap, and the
  request rate is capped.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from . import __version__
from .cases import Request

__all__ = [
    "SafetyError",
    "TransportError",
    "Response",
    "Client",
    "check_target",
    "is_loopback_host",
]

USER_AGENT = f"specprobe/{__version__}"
DEFAULT_MAX_BODY = 2 * 1024 * 1024


class SafetyError(Exception):
    """The target is not allowed. The message is one plain line."""


class TransportError(Exception):
    """No HTTP response came back (timeout, refused, reset, unsendable)."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind  # "timeout", "connection" or "unsendable"


@dataclass
class Response:
    status: int
    headers: list[tuple[str, str]]
    body: bytes
    elapsed_ms: float
    truncated: bool = False

    def header(self, name: str) -> str | None:
        name = name.lower()
        for key, value in self.headers:
            if key.lower() == name:
                return value
        return None

    @property
    def content_type(self) -> str:
        """Media type in lower case without parameters ("" when missing)."""
        return (self.header("content-type") or "").split(";")[0].strip().lower()

    def json(self) -> tuple[bool, Any]:
        """(True, value) when the body is JSON, else (False, None)."""
        try:
            return True, json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return False, None

    def excerpt(self, limit: int = 600) -> str:
        text = self.body[: limit * 4].decode("utf-8", errors="replace")
        return text if len(text) <= limit else text[:limit] + "..."


def is_loopback_host(host: str) -> bool:
    """True when ``host`` can only mean this machine."""
    bare = host.strip("[]")
    try:
        return ipaddress.ip_address(bare).is_loopback
    except ValueError:
        pass
    if bare.lower() != "localhost" and not bare.lower().endswith(".localhost"):
        return False
    try:
        infos = socket.getaddrinfo(bare, None)
    except OSError:
        return False
    addresses = {info[4][0].split("%")[0] for info in infos}
    return bool(addresses) and all(ipaddress.ip_address(a).is_loopback for a in addresses)


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    base_path: str

    @property
    def origin(self) -> str:
        default = 443 if self.scheme == "https" else 80
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.scheme}://{host}" + ("" if self.port == default else f":{self.port}")


def check_target(
    base_url: str, allow_hosts: tuple[str, ...] | list[str] = (), allow_plain_http: bool = False
) -> Target:
    """Parse and vet the base URL, or raise :class:`SafetyError`."""
    try:
        parts = urlsplit(base_url)
        port = parts.port
    except ValueError:
        raise SafetyError(f"{base_url!r} is not a valid URL") from None
    if parts.scheme not in ("http", "https"):
        raise SafetyError(f"{base_url!r} must start with http:// or https://")
    if not parts.hostname:
        raise SafetyError(f"{base_url!r} has no host")
    if parts.username is not None or parts.password is not None:
        raise SafetyError("credentials inside the URL are refused; pass them with --header-env")
    if parts.query or parts.fragment:
        raise SafetyError("the base URL must not contain '?' or '#'")
    host = parts.hostname
    allowed = {h.lower() for h in allow_hosts}
    if not is_loopback_host(host):
        if host.lower() not in allowed:
            raise SafetyError(
                f"{host} is not a loopback address; specprobe only tests 127.0.0.1 / localhost "
                f"unless you name the host with --allow-host {host}"
            )
        if parts.scheme != "https" and not allow_plain_http:
            raise SafetyError(
                f"plain http to {host} is refused; use https or add --allow-plain-http"
            )
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return Target(parts.scheme, host, port, parts.path.rstrip("/"))


class Client:
    """Sends one request at a time over a kept-alive connection."""

    def __init__(
        self,
        base_url: str,
        *,
        allow_hosts: tuple[str, ...] | list[str] = (),
        allow_plain_http: bool = False,
        timeout: float = 10.0,
        rate: float = 100.0,
        max_body: int = DEFAULT_MAX_BODY,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.target = check_target(base_url, allow_hosts, allow_plain_http)
        self.timeout = timeout
        self.interval = 1.0 / rate if rate > 0 else 0.0
        self.max_body = max_body
        self.extra_headers = dict(headers or {})
        self.requests_sent = 0
        self._conn: http.client.HTTPConnection | None = None
        self._next_slot = 0.0

    def url_for(self, request: Request) -> str:
        return self.target.origin + self.target.base_path + request.target

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
            self._conn = None

    def _connect(self) -> http.client.HTTPConnection:
        target = self.target
        if target.scheme == "https":
            context = ssl.create_default_context()
            return http.client.HTTPSConnection(
                target.host, target.port, timeout=self.timeout, context=context
            )
        return http.client.HTTPConnection(target.host, target.port, timeout=self.timeout)

    def _wait_for_slot(self) -> None:
        if self.interval <= 0:
            return
        now = time.monotonic()
        if now < self._next_slot:
            time.sleep(self._next_slot - now)
            now = time.monotonic()
        self._next_slot = max(now, self._next_slot) + self.interval

    def send(self, request: Request) -> Response:
        """Send ``request`` and return the response, or raise :class:`TransportError`."""
        self._wait_for_slot()
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json, */*;q=0.5"}
        headers.update(self.extra_headers)
        headers.update(request.headers)
        path = self.target.base_path + request.target
        self.requests_sent += 1
        for attempt in (0, 1):
            reused = self._conn is not None
            if self._conn is None:
                self._conn = self._connect()
            conn = self._conn
            started = time.perf_counter()
            try:
                conn.request(request.method, path, body=request.body, headers=headers)
                raw = conn.getresponse()
                body = raw.read(self.max_body + 1)
                elapsed = (time.perf_counter() - started) * 1000.0
                truncated = len(body) > self.max_body
                if truncated or raw.will_close:
                    self.close()
                return Response(
                    raw.status, raw.getheaders(), body[: self.max_body], elapsed, truncated
                )
            except TimeoutError:
                self.close()
                raise TransportError(
                    "timeout", f"no response within {self.timeout:g} seconds"
                ) from None
            except (ValueError, http.client.InvalidURL, UnicodeError) as exc:
                self.close()
                raise TransportError("unsendable", f"request cannot be sent: {exc}") from None
            except (http.client.HTTPException, OSError) as exc:
                self.close()
                # A kept-alive connection the server already closed: retry once on a new one.
                if reused and attempt == 0:
                    continue
                reason = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
                raise TransportError("connection", f"connection failed: {reason}") from None
        raise TransportError("connection", "connection failed")  # pragma: no cover
