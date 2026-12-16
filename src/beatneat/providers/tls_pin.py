"""Pin one approved self-signed certificate for a media server connection (0.8.63, answer C5).

JRiver's HTTPS uses a self-signed certificate unless the owner imports another, and Kodi's needs
one the owner supplies. A self-signed certificate fails the usual verification, so the owner may
approve one exact certificate, once, from the connection's Test:

* :func:`inspect_server_certificate` completes a TLS handshake, without sending any request or
  credential, and reads the certificate's facts (:class:`CertificateFacts`: SHA-256 fingerprint,
  subject, issuer, names and validity) with a small DER reader, so no extra package is needed.
* An approved certificate is pinned by its fingerprint (``TrustedCertificate`` in
  ``application/media_server_settings``). :class:`PinnedCertificateCheck` runs after every
  handshake and before any request byte is sent: a different certificate, one outside its
  validity, or a host name it was not issued for (unless the owner approved that) ends the
  connection. The check records why, so the caller can say so in plain words.

No certificate authority is ever trusted this way, and the pin never widens the address rules:
plain HTTP stays limited to private addresses, and every HTTPS address is still classified and
dialled by the transport's own rules.
"""

from __future__ import annotations

import hashlib
import ipaddress
import socket
import ssl
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

from beatneat.providers.server_endpoint import ServerEndpoint

type PinFailure = Literal["changed", "expired", "not_yet_valid", "host_name", "unreadable"]

_OID_NAMES: Final = {
    b"\x55\x04\x03": "CN",
    b"\x55\x04\x06": "C",
    b"\x55\x04\x07": "L",
    b"\x55\x04\x08": "ST",
    b"\x55\x04\x0a": "O",
    b"\x55\x04\x0b": "OU",
}
_SUBJECT_ALT_NAME: Final = b"\x55\x1d\x11"
_MAX_CERTIFICATE_BYTES: Final = 65_536
_MAX_TEXT: Final = 256
_MAX_NAMES: Final = 32


class CertificateError(ValueError):
    """The certificate could not be read."""


@dataclass(frozen=True, slots=True)
class CertificateFacts:
    """What the approval dialog shows, and what the pin is checked against."""

    sha256: str
    subject: str
    issuer: str
    names: tuple[str, ...]
    not_before: datetime
    not_after: datetime

    @property
    def self_signed(self) -> bool:
        return self.subject == self.issuer

    @property
    def fingerprint(self) -> str:
        """The SHA-256 fingerprint in the usual pairs: ``AB:CD:...``."""

        upper = self.sha256.upper()
        return ":".join(upper[index : index + 2] for index in range(0, len(upper), 2))

    def valid_at(self, moment: datetime) -> bool:
        return self.not_before <= moment <= self.not_after

    def document(self, host: str, now: datetime) -> dict[str, object]:
        return {
            "sha256": self.sha256,
            "fingerprint": self.fingerprint,
            "subject": self.subject,
            "issuer": self.issuer,
            "self_signed": self.self_signed,
            "names": list(self.names),
            "not_before": self.not_before.isoformat(),
            "not_after": self.not_after.isoformat(),
            "expired": now > self.not_after,
            "not_yet_valid": now < self.not_before,
            "host_name_matches": host_matches(host, self.names),
        }


def _element(data: bytes, offset: int) -> tuple[int, int, int]:
    """One DER element at ``offset``: its tag, where its content starts and where it ends."""

    if offset + 2 > len(data):
        raise CertificateError("The certificate is truncated.")
    tag = data[offset]
    if tag & 0x1F == 0x1F:
        raise CertificateError("The certificate uses an unsupported tag.")
    length = data[offset + 1]
    start = offset + 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or start + count > len(data):
            raise CertificateError("The certificate has an invalid length.")
        length = int.from_bytes(data[start : start + count], "big")
        start += count
    end = start + length
    if end > len(data):
        raise CertificateError("The certificate is truncated.")
    return tag, start, end


def _children(data: bytes, start: int, end: int) -> list[tuple[int, int, int]]:
    items: list[tuple[int, int, int]] = []
    offset = start
    while offset < end:
        item = _element(data, offset)
        if item[2] > end:
            raise CertificateError("The certificate nests an element past its parent.")
        items.append(item)
        offset = item[2]
        if len(items) > 4096:
            raise CertificateError("The certificate has too many elements.")
    return items


def _text(tag: int, value: bytes) -> str:
    if tag == 0x1E:
        text = value.decode("utf-16-be", errors="replace")
    elif tag in {0x0C, 0x13, 0x16, 0x1A}:
        text = value.decode("utf-8", errors="replace")
    else:
        text = value.decode("latin-1")
    clean = "".join(character for character in text if character.isprintable())
    return clean[:_MAX_TEXT]


def _name(data: bytes, start: int, end: int) -> str:
    parts: list[str] = []
    for _set_tag, set_start, set_end in _children(data, start, end):
        for _seq_tag, seq_start, seq_end in _children(data, set_start, set_end):
            pair = _children(data, seq_start, seq_end)
            if len(pair) != 2 or pair[0][0] != 0x06:
                continue
            label = _OID_NAMES.get(data[pair[0][1] : pair[0][2]])
            if label is not None:
                tag, value_start, value_end = pair[1]
                parts.append(f"{label}={_text(tag, data[value_start:value_end])}")
    return ", ".join(parts)[:512]


def _time(tag: int, value: bytes) -> datetime:
    text = value.decode("ascii", errors="replace")
    try:
        if tag == 0x17:  # UTCTime: two-digit years 50-99 are 19xx (RFC 5280).
            moment = datetime.strptime(text, "%y%m%d%H%M%SZ")
            if moment.year >= 2050:
                moment = moment.replace(year=moment.year - 100)
        elif tag == 0x18:
            moment = datetime.strptime(text, "%Y%m%d%H%M%SZ")
        else:
            raise CertificateError("The certificate has an invalid validity time.")
    except ValueError:
        raise CertificateError("The certificate has an invalid validity time.") from None
    return moment.replace(tzinfo=UTC)


def _alternative_names(data: bytes, start: int, end: int) -> list[str]:
    names: list[str] = []
    for tag, value_start, value_end in _children(data, start, end):
        value = data[value_start:value_end]
        if tag == 0x82:
            names.append(_text(0x16, value).casefold())
        elif tag == 0x87 and len(value) in {4, 16}:
            names.append(str(ipaddress.ip_address(value)))
    return names


def read_certificate_facts(der: bytes) -> CertificateFacts:
    """Read the facts of one DER certificate (see the module)."""

    if not der or len(der) > _MAX_CERTIFICATE_BYTES:
        raise CertificateError("The certificate is missing or too large.")
    tag, start, end = _element(der, 0)
    if tag != 0x30 or end != len(der):
        raise CertificateError("The certificate is not one DER sequence.")
    certificate = _children(der, start, end)
    if not certificate or certificate[0][0] != 0x30:
        raise CertificateError("The certificate has no signed part.")
    fields = _children(der, certificate[0][1], certificate[0][2])
    if fields and fields[0][0] == 0xA0:
        fields = fields[1:]  # the explicit version
    if len(fields) < 6:
        raise CertificateError("The certificate's signed part is incomplete.")
    _serial, _algorithm, issuer, validity, subject = fields[:5]
    times = _children(der, validity[1], validity[2])
    if len(times) != 2:
        raise CertificateError("The certificate has an invalid validity.")
    not_before = _time(times[0][0], der[times[0][1] : times[0][2]])
    not_after = _time(times[1][0], der[times[1][1] : times[1][2]])
    subject_text = _name(der, subject[1], subject[2])
    names: list[str] = []
    for extensions_tag, extensions_start, extensions_end in fields[6:]:
        if extensions_tag != 0xA3:
            continue
        for _list_tag, list_start, list_end in _children(der, extensions_start, extensions_end):
            for _ext_tag, ext_start, ext_end in _children(der, list_start, list_end):
                parts = _children(der, ext_start, ext_end)
                if len(parts) < 2 or parts[0][0] != 0x06:
                    continue
                if der[parts[0][1] : parts[0][2]] != _SUBJECT_ALT_NAME:
                    continue
                octets = parts[-1]
                if octets[0] != 0x04:
                    continue
                inner_tag, inner_start, inner_end = _element(der, octets[1])
                if inner_tag == 0x30:
                    names.extend(_alternative_names(der, inner_start, inner_end))
    if not names:
        common = [
            part.removeprefix("CN=").casefold()
            for part in subject_text.split(", ")
            if part.startswith("CN=")
        ]
        names.extend(common)
    unique = tuple(dict.fromkeys(name for name in names if name))[:_MAX_NAMES]
    return CertificateFacts(
        sha256=hashlib.sha256(der).hexdigest(),
        subject=subject_text,
        issuer=_name(der, issuer[1], issuer[2]),
        names=unique,
        not_before=not_before,
        not_after=not_after,
    )


def host_matches(host: str, names: tuple[str, ...]) -> bool:
    """Whether a certificate issued for ``names`` covers ``host`` (one left wildcard label)."""

    clean = host.strip("[]").casefold()
    try:
        address = ipaddress.ip_address(clean)
    except ValueError:
        address = None
    for name in names:
        if address is not None:
            try:
                if ipaddress.ip_address(name) == address:
                    return True
            except ValueError:
                continue
            continue
        if name == clean:
            return True
        if name.startswith("*.") and "." in clean:
            label, _dot, rest = clean.partition(".")
            if label and rest == name[2:] and "*" not in rest:
                return True
    return False


def pinned_tls_context() -> ssl.SSLContext:
    """A TLS 1.2+ context for a pinned connection: no certificate authority is consulted, so
    the caller must check the exact certificate (:class:`PinnedCertificateCheck`) after every
    handshake and before sending anything."""

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    # The exact certificate is pinned by fingerprint after the handshake instead.
    context.verify_mode = ssl.CERT_NONE
    return context


class CertificatePinError(OSError):
    """A pinned connection's certificate is not the approved one, or is not valid now."""

    def __init__(self, reason: PinFailure) -> None:
        super().__init__(f"The server certificate check failed ({reason}).")
        self.reason: PinFailure = reason


class PinnedCertificateCheck:
    """Compare each handshake's certificate with the approved one (see the module).

    ``last_failure`` keeps why the latest connection was refused, for a plain message."""

    def __init__(
        self,
        *,
        sha256: str,
        host: str,
        other_name: bool,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sha256 = sha256.casefold()
        self._host = host
        self._other_name = other_name
        self._clock = clock
        self._lock = threading.Lock()
        self._failure: PinFailure | None = None
        self._facts: CertificateFacts | None = None

    @property
    def last_failure(self) -> PinFailure | None:
        with self._lock:
            return self._failure

    @property
    def last_certificate(self) -> CertificateFacts | None:
        with self._lock:
            return self._facts

    def __call__(self, der: bytes) -> None:
        failure: PinFailure | None = None
        facts: CertificateFacts | None = None
        try:
            facts = read_certificate_facts(der)
        except CertificateError:
            failure = "unreadable"
        if facts is not None:
            now = self._clock()
            if facts.sha256 != self._sha256:
                failure = "changed"
            elif now > facts.not_after:
                failure = "expired"
            elif now < facts.not_before:
                failure = "not_yet_valid"
            elif not self._other_name and not host_matches(self._host, facts.names):
                failure = "host_name"
        with self._lock:
            self._failure = failure
            self._facts = facts
        if failure is not None:
            raise CertificatePinError(failure)


def inspect_server_certificate(endpoint: ServerEndpoint, *, timeout: float = 5.0) -> bytes:
    """The certificate an HTTPS address presents, by handshake only (no request is sent).

    The address must pass the endpoint's own address rules, as every request's does."""

    if endpoint.scheme != "https":
        raise ValueError("Only an HTTPS address presents a certificate.")
    addresses = _permitted_addresses(endpoint)
    context = pinned_tls_context()
    last: OSError | None = None
    for address in addresses:
        try:
            with (
                socket.create_connection((str(address), endpoint.port), timeout) as raw,
                context.wrap_socket(raw, server_hostname=endpoint.host) as secure,
            ):
                der = secure.getpeercert(binary_form=True)
        except OSError as error:
            last = error
            continue
        if not der:
            raise ConnectionError("The server presented no certificate.")
        return der
    raise ConnectionError("The server did not complete a secure connection.") from last


def system_trusts(endpoint: ServerEndpoint, *, timeout: float = 5.0) -> bool:
    """Whether the system's certificate store and the host name verify this address."""

    from beatneat.providers.http import default_tls_context

    try:
        address = _permitted_addresses(endpoint)[0]
        with (
            socket.create_connection((str(address), endpoint.port), timeout) as raw,
            default_tls_context().wrap_socket(raw, server_hostname=endpoint.host),
        ):
            return True
    except (OSError, IndexError):
        return False


def _permitted_addresses(
    endpoint: ServerEndpoint,
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    try:
        answers = socket.getaddrinfo(endpoint.host, endpoint.port, type=socket.SOCK_STREAM)
    except OSError:
        raise ConnectionError("The server's address could not be found.") from None
    addresses = tuple(dict.fromkeys(ipaddress.ip_address(item[4][0]) for item in answers))
    if not endpoint.permits_addresses(addresses):
        raise ConnectionError("The server's address is not allowed for this connection.")
    return addresses
