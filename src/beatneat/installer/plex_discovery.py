"""An explicit local Plex discovery query for setup, with no authentication or HTTP calls."""

from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

from beatneat.installer.environment import InstallerEnvironment

_ADDRESS = ("239.0.0.250", 32414)
_REQUEST = b"M-SEARCH * HTTP/1.0\r\n\r\n"
_LOCAL_NETWORKS = tuple(
    IPv4Network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")
)
_MAX_RESPONSE = 2048
_MAX_REPLIES = 32
_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class DiscoveredPlex:
    name: str
    address: str


def _parse_response(payload: bytes, sender: str) -> DiscoveredPlex | None:
    if len(payload) > _MAX_RESPONSE:
        return None
    try:
        host = IPv4Address(sender)
    except ValueError:
        return None
    if not any(host in network for network in _LOCAL_NETWORKS):
        return None
    first, _, rest = payload.decode("utf-8", errors="replace").partition("\n")
    if first.strip() not in {"HTTP/1.0 200 OK", "HTTP/1.1 200 OK"}:
        return None
    values: dict[str, str] = {}
    for line in rest.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            values[key.casefold()] = value.strip()
    if values.get("content-type", "").split(";")[0].casefold() != "plex/media-server":
        return None
    port = values.get("port", "")
    if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65_535:
        return None
    name = "".join(character for character in values.get("name", "") if character.isprintable())
    return DiscoveredPlex(name[:100] or "Plex Media Server", f"http://{host}:{int(port)}")


def _socket() -> socket.socket:
    return socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def discover_plex(env: InstallerEnvironment) -> tuple[DiscoveredPlex, ...]:
    if env.sandbox is not None or env.offline:
        return ()
    found: dict[str, DiscoveredPlex] = {}
    try:
        with _socket() as channel:
            channel.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            deadline = time.monotonic() + _SECONDS
            channel.sendto(_REQUEST, _ADDRESS)
            for _ in range(_MAX_REPLIES):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                channel.settimeout(remaining)
                payload, sender = channel.recvfrom(_MAX_RESPONSE + 1)
                candidate = _parse_response(payload, str(sender[0]))
                if candidate is not None:
                    found[candidate.address] = candidate
    except OSError:
        pass  # The network may be unavailable, or no server answered the discovery window.
    return tuple(found.values())
