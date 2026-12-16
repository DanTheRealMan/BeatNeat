"""One approved self-signed certificate, pinned (0.8.63).

The fake JRiver server answers HTTPS with certificates the tests make. A pinned connection goes
ahead only with that exact, valid certificate, for the address's host name unless the owner
approved another name; a certificate that changes mid-session or expires is refused in plain
words before any request byte is sent.
"""

from __future__ import annotations

import ipaddress
import ssl
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.fake_mcws import FakeMCWS

from beatneat.application.media_server_settings import (
    TrustedCertificate,
    trusted_certificate_for,
)
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError
from beatneat.providers.media_server_jriver import QUERY_NAMES, JRiverClient
from beatneat.providers.server_endpoint import parse_server_endpoint
from beatneat.providers.tls_pin import (
    CertificateError,
    PinnedCertificateCheck,
    host_matches,
    inspect_server_certificate,
    read_certificate_facts,
    system_trusts,
)

x509 = pytest.importorskip("cryptography.x509")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

pytestmark = pytest.mark.allow_loopback


def _certificate(
    folder: Path,
    name: str,
    *,
    common_name: str = "JRiver Media Center",
    alternative: tuple[str, ...] = ("127.0.0.1",),
    not_before: datetime | None = None,
    not_after: datetime | None = None,
) -> tuple[ssl.SSLContext, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(UTC)
    names: list[x509.GeneralName] = []
    for value in alternative:
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(value)))
        except ValueError:
            names.append(x509.DNSName(value))
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before or now - timedelta(days=1))
        .not_valid_after(not_after or now + timedelta(days=365))
    )
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=False)
    certificate = builder.sign(key, hashes.SHA256())
    certificate_path = folder / f"{name}.pem"
    key_path = folder / f"{name}.key"
    certificate_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate_path, key_path)
    return context, certificate.public_bytes(serialization.Encoding.DER)


@pytest.fixture
def https(tmp_path: Path) -> Iterator[tuple[FakeMCWS, bytes, Path]]:
    context, der = _certificate(tmp_path, "first")
    fake = FakeMCWS()
    fake.tls = context
    fake.start()
    try:
        yield fake, der, tmp_path
    finally:
        fake.close()


def _pinned(fake: FakeMCWS, der: bytes, *, other_name: bool = False) -> MediaServerRequester:
    return MediaServerRequester(
        fake.url,
        query_names=QUERY_NAMES,
        pinned_sha256=read_certificate_facts(der).sha256,
        pinned_other_name=other_name,
    )


def test_the_certificate_facts_are_read_from_der(tmp_path: Path) -> None:
    _context, der = _certificate(tmp_path, "facts", alternative=("127.0.0.1", "jriver.local"))
    facts = read_certificate_facts(der)
    assert len(facts.sha256) == 64 and facts.fingerprint.count(":") == 31
    assert facts.subject == "CN=JRiver Media Center" and facts.self_signed
    assert facts.names == ("127.0.0.1", "jriver.local")
    assert facts.valid_at(datetime.now(UTC))
    with pytest.raises(CertificateError):
        read_certificate_facts(der[:40])
    with pytest.raises(CertificateError):
        read_certificate_facts(b"")


def test_host_names_match_exactly_or_by_one_wildcard_label() -> None:
    assert host_matches("127.0.0.1", ("127.0.0.1",))
    assert not host_matches("127.0.0.2", ("127.0.0.1",))
    assert host_matches("box.home.lan", ("*.home.lan",))
    assert not host_matches("a.box.home.lan", ("*.home.lan",))
    assert host_matches("JRIVER.local", ("jriver.local",))
    assert not host_matches("jriver.local", ())


def test_an_approved_certificate_lets_requests_through(
    https: tuple[FakeMCWS, bytes, Path],
) -> None:
    fake, der, _folder = https
    endpoint = parse_server_endpoint(fake.url, service="JRiver")
    assert inspect_server_certificate(endpoint) == der
    assert not system_trusts(endpoint)
    # Without the pin, the usual verification refuses the self-signed certificate.
    with pytest.raises(MediaServerRequestError):
        MediaServerRequester(fake.url).send("GET", "/MCWS/v1/Alive")
    client = JRiverClient(_pinned(fake, der), username="mp3cleaner", password="test-password")
    assert client.alive().version == (34, 0, 31)


def test_a_certificate_changed_mid_session_is_refused_before_anything_is_sent(
    https: tuple[FakeMCWS, bytes, Path],
) -> None:
    fake, der, folder = https
    requester = _pinned(fake, der)
    client = JRiverClient(requester, username="mp3cleaner", password="test-password")
    client.login()
    before = len(fake.requests)
    fake.tls, _new = _certificate(folder, "second")
    with pytest.raises(MediaServerRequestError) as refused:
        client.entry(1)
    assert refused.value.reason == "certificate_changed"
    assert "certificate changed since you trusted it" in str(refused.value)
    assert len(fake.requests) == before  # not one request reached the server
    # It stays refused until the new certificate is approved.
    with pytest.raises(MediaServerRequestError, match="changed since you trusted it"):
        client.alive()


def test_an_expired_certificate_is_refused(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    context, der = _certificate(
        tmp_path,
        "expired",
        not_before=now - timedelta(days=400),
        not_after=now - timedelta(days=1),
    )
    fake = FakeMCWS()
    fake.tls = context
    fake.start()
    try:
        with pytest.raises(MediaServerRequestError) as refused:
            _pinned(fake, der).send("GET", "/MCWS/v1/Alive")
        assert refused.value.reason == "certificate_expired"
        assert "expired" in str(refused.value)
        assert fake.requests == []
    finally:
        fake.close()


def test_the_host_name_is_checked_unless_another_name_was_approved(tmp_path: Path) -> None:
    context, der = _certificate(
        tmp_path, "other", common_name="mediaserver", alternative=("mediaserver.example",)
    )
    fake = FakeMCWS()
    fake.tls = context
    fake.start()
    try:
        with pytest.raises(MediaServerRequestError) as refused:
            _pinned(fake, der).send("GET", "/MCWS/v1/Alive")
        assert refused.value.reason == "certificate_host_name"
        response = _pinned(fake, der, other_name=True).send("GET", "/MCWS/v1/Alive")
        assert response.status == 200
    finally:
        fake.close()


def test_the_check_records_why_it_refused(tmp_path: Path) -> None:
    _context, der = _certificate(tmp_path, "check")
    facts = read_certificate_facts(der)
    later = PinnedCertificateCheck(
        sha256=facts.sha256,
        host="127.0.0.1",
        other_name=False,
        clock=lambda: facts.not_after + timedelta(seconds=1),
    )
    with pytest.raises(OSError):
        later(der)
    assert later.last_failure == "expired"
    wrong = PinnedCertificateCheck(sha256="0" * 64, host="127.0.0.1", other_name=False)
    with pytest.raises(OSError):
        wrong(der)
    assert wrong.last_failure == "changed"
    good = PinnedCertificateCheck(sha256=facts.sha256, host="127.0.0.1", other_name=False)
    good(der)
    assert good.last_failure is None and good.last_certificate == facts


def test_a_trusted_certificate_belongs_to_one_https_address() -> None:
    now = datetime.now(UTC)
    trusted = TrustedCertificate(
        server="jriver",
        url="https://192.168.1.20:52200/",
        sha256="AB" * 32,
        names=("192.168.1.20",),
        not_before=(now - timedelta(days=1)).isoformat(),
        not_after=(now + timedelta(days=1)).isoformat(),
        approved_at=now.isoformat(),
    )
    assert trusted.sha256 == "ab" * 32 and trusted.url == "https://192.168.1.20:52200"
    assert trusted_certificate_for([trusted], "jriver", "https://192.168.1.20:52200") == trusted
    assert trusted_certificate_for([trusted], "kodi", "https://192.168.1.20:52200") is None
    assert trusted_certificate_for([trusted], "jriver", "http://192.168.1.20:52199") is None
    with pytest.raises(ValueError):
        TrustedCertificate(
            server="jriver",
            url="http://192.168.1.20:52199",
            sha256="ab" * 32,
            not_before=now.isoformat(),
            not_after=now.isoformat(),
            approved_at=now.isoformat(),
        )
    with pytest.raises(ValueError):
        MediaServerRequester("http://127.0.0.1:52199", pinned_sha256="ab" * 32)
