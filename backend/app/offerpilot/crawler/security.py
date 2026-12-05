"""Normalize public URLs and pin every connection to an already checked IP."""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


class InvalidURLError(Exception):
    """Malformed URL or unsupported scheme/credentials."""


class BlockedURLError(Exception):
    """At least one target address is outside the public network."""


class PageTooLargeError(Exception):
    """Response exceeded the configured byte bound."""


class NoContentError(Exception):
    """No sufficiently useful deterministic extraction exists."""


class UpstreamError(Exception):
    """Sanitized upstream failure."""

    def __init__(self):
        super().__init__("Web page fetch failed")


Resolver = Callable[[str], Awaitable[Sequence[str]]]
_RESERVED = tuple(
    ipaddress.ip_network(value)
    for value in (
        "0.0.0.0/8",
        "100.64.0.0/10",
        "169.254.0.0/16",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
        "64:ff9b::/96",
        "64:ff9b:1::/48",
        "100::/64",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "fec0::/10",
    )
)


@dataclass(frozen=True)
class ValidatedURL:
    url: str
    host: str
    addresses: tuple[str, ...]


def normalize_url(raw: str) -> str:
    raw = raw.strip()
    if not raw or len(raw) > 4096 or "\\" in raw or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise InvalidURLError()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            raise ValueError
        if "%" in parsed.hostname or parsed.port == 0:
            raise ValueError
        # HTTPX supplies IDNA and percent encoding before resolution and dialing.
        url = httpx.URL(raw)
        if not url.host or not url.is_absolute_url:
            raise ValueError
        return str(url.copy_with(fragment=None))
    except (ValueError, httpx.InvalidURL):
        raise InvalidURLError() from None


def _public_address(raw: str) -> str:
    try:
        address = ipaddress.ip_address(raw)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
    except ValueError:
        raise BlockedURLError() from None
    if not address.is_global or address.is_reserved or address.is_multicast or any(address in prefix for prefix in _RESERVED):
        raise BlockedURLError()
    return str(address)


async def resolve_addresses(host: str) -> Sequence[str]:
    try:
        answers = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        return tuple(dict.fromkeys(answer[4][0] for answer in answers))
    except OSError:
        raise UpstreamError() from None


async def validate_public_url(url: str, *, resolver: Resolver = resolve_addresses) -> ValidatedURL:
    normalized = normalize_url(url)
    host = httpx.URL(normalized).host
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            addresses = await resolver(host)
        except (BlockedURLError, TimeoutError):
            raise
        except Exception:
            raise UpstreamError() from None
    else:
        addresses = (str(literal),)
    if not addresses:
        raise UpstreamError()
    # A mixed public/private answer fails closed, including IPv4-mapped IPv6.
    checked = tuple(dict.fromkeys(_public_address(address) for address in addresses))
    return ValidatedURL(normalized, host, checked)
