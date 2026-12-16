"""Validate one explicitly configured media server origin."""

from __future__ import annotations

import re
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Literal
from urllib.parse import urlsplit

from beatneat.providers.http import LocalMirrorOrigin

Address = IPv4Address | IPv6Address
_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _private_network_address(address: Address) -> bool:
    return address.is_loopback or (
        address.is_private
        and not (
            address.is_unspecified
            or address.is_multicast
            or address.is_link_local
            or address.is_reserved
        )
    )


@dataclass(frozen=True, slots=True)
class ServerEndpoint(LocalMirrorOrigin):
    """One origin with an optional fixed reverse-proxy path."""

    base_path: str = ""

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default_port = 443 if self.scheme == "https" else 80
        authority = host if self.port == default_port else f"{host}:{self.port}"
        return f"{self.scheme}://{authority}{self.base_path}"

    def permits_addresses(self, addresses: tuple[Address, ...]) -> bool:
        if self.scheme == "http":
            return bool(addresses) and all(
                _private_network_address(address) for address in addresses
            )
        return bool(addresses) and all(
            _private_network_address(address) or (address.is_global and not address.is_multicast)
            for address in addresses
        )


def parse_server_endpoint(
    value: str, *, service: str, allow_base_path: bool = False
) -> ServerEndpoint:
    """Check the configured URL without reporting its contents or resolving DNS."""

    clean = value.strip()
    invalid = f"{service} URL must be an HTTP or HTTPS server address."
    if len(clean) > 512 or any(ord(char) < 33 or ord(char) > 126 for char in clean):
        raise ValueError(invalid)
    if "?" in clean or "#" in clean:
        raise ValueError(f"{service} URL must not include a query or fragment.")
    if "\\" in clean or "%" in clean:
        raise ValueError(invalid)
    try:
        parsed = urlsplit(clean)
        port = parsed.port
    except ValueError:
        raise ValueError(invalid) from None
    host = parsed.hostname
    if (
        parsed.scheme not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or port == 0
    ):
        raise ValueError(invalid)
    try:
        address = ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError(invalid) from None
    else:
        if parsed.scheme == "http" and not _private_network_address(address):
            raise ValueError(
                f"Unencrypted {service} connections are limited to private network hosts."
            )
        host = str(address)

    path = parsed.path.removesuffix("/")
    if path and (not allow_base_path or not is_safe_server_path(path)):
        raise ValueError(
            f"{service} URL must not include a path."
            if not allow_base_path
            else f"{service} URL has an invalid base path."
        )
    scheme: Literal["https", "http"] = "https" if parsed.scheme == "https" else "http"
    return ServerEndpoint(scheme, host, port or (443 if scheme == "https" else 80), path)


def is_safe_server_path(path: str) -> bool:
    return path.startswith("/") and all(
        _SEGMENT.fullmatch(part) and part not in {".", ".."} for part in path[1:].split("/")
    )


def resolves_to_private_network(endpoint: ServerEndpoint) -> bool:
    """Check all answers when validating a named, unencrypted Plex server."""

    try:
        return _private_network_address(ip_address(endpoint.host))
    except ValueError:
        pass
    try:
        answers = socket.getaddrinfo(endpoint.host, endpoint.port, type=socket.SOCK_STREAM)
        addresses = tuple(ip_address(item[4][0]) for item in answers)
    except (OSError, ValueError):
        return False
    return bool(addresses) and all(_private_network_address(address) for address in addresses)
