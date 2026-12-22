from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
from typing import ClassVar

import pytest

from beatneat.audio.essentia_signal import ModelAsset
from beatneat.installer import mood_models
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    ProviderHttpError,
    ProviderResponseSizeError,
    UrllibTransport,
)


def test_clap_download_permits_only_the_pinned_upstream_redirect_origins() -> None:
    cold = "https://huggingface.co/laion/clap-htsat-unfused/resolve/"
    assert mood_models.CLAP_REDIRECTS.permits(
        cold + mood_models.MODEL_REVISION + "/model.safetensors"
    )
    assert mood_models.CLAP_REDIRECTS.permits(mood_models.CLAP_CDN + "?Policy=test")
    assert not mood_models.CLAP_REDIRECTS.permits(mood_models.CLAP_CDN + "#fragment")
    assert not mood_models.CLAP_REDIRECTS.permits(cold + "latest/model.safetensors")
    assert not mood_models.CLAP_REDIRECTS.permits(mood_models.CLAP_CDN.replace(".hf.co", ".test"))
    assert not mood_models.CLAP_REDIRECTS.permits(
        cold + mood_models.MODEL_REVISION + "/model.safetensors?x=1"
    )


def test_clap_download_checks_all_addresses_in_a_large_cdn_dns_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    addresses = tuple(f"93.184.216.{index}" for index in range(1, 14))
    request = HttpRequest("HEAD", mood_models.CLAP_CDN, {}, None, 5.0)

    class Response(BytesIO):
        status = 200
        headers: ClassVar[dict[str, str]] = {}

    clap = UrllibTransport(
        redirect_policy=mood_models.CLAP_REDIRECTS, address_resolver=lambda _host: addresses
    )

    def accept_public_answer(wire_request, *, timeout):
        assert wire_request.pinned_addresses == addresses
        return Response()

    monkeypatch.setattr(clap._opener, "open", accept_public_answer)
    assert clap.send(request).status == 200

    def fail_if_opened(*_args, **_kwargs):
        pytest.fail("An unsafe or oversized DNS answer reached the connection opener.")

    mixed = UrllibTransport(
        redirect_policy=mood_models.CLAP_REDIRECTS,
        address_resolver=lambda _host: (*addresses, "127.0.0.1"),
    )
    monkeypatch.setattr(mixed._opener, "open", fail_if_opened)
    with pytest.raises(ProviderHttpError, match="exclusively to the public network"):
        mixed.send(request)

    oversized = UrllibTransport(
        redirect_policy=mood_models.CLAP_REDIRECTS,
        address_resolver=lambda _host: tuple(f"93.184.216.{index}" for index in range(1, 34)),
    )
    monkeypatch.setattr(oversized._opener, "open", fail_if_opened)
    with pytest.raises(ProviderHttpError, match="too many addresses"):
        oversized.send(request)

    normal = UrllibTransport(address_resolver=lambda _host: addresses)
    monkeypatch.setattr(normal._opener, "open", fail_if_opened)
    with pytest.raises(ProviderHttpError, match="too many addresses"):
        normal.send(request)


def test_download_writes_only_verified_assets_and_removes_failed_staging(
    tmp_path: Path, monkeypatch
) -> None:
    content = b"official weights"
    asset = ModelAsset(
        "model.onnx",
        len(content),
        hashlib.sha256(content).hexdigest(),
        "https://asset.example/test",
    )
    received: list[HttpRequest] = []

    class Download:
        def download(self, request, sink, *, check_response):
            received.append(request)
            check_response(200, {})
            sink(b"invalid")
            return HttpResponse(status=200, headers={}, body=b"")

    monkeypatch.setattr(mood_models, "UrllibTransport", lambda **_: Download())
    monkeypatch.setattr(mood_models, "ESSENTIA_ASSETS", (asset,))
    monkeypatch.setattr(mood_models, "CLAP_ASSETS", ())
    destination = tmp_path / "setup-mood"
    with pytest.raises(ValueError, match="pinned size and SHA-256"):
        mood_models.install_models(destination)
    assert [request.maximum_response_bytes for request in received] == [asset.size]
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []

    class GoodDownload:
        def download(self, request, sink, *, check_response):
            check_response(200, {})
            sink(content[:7])
            sink(content[7:])
            return HttpResponse(status=200, headers={}, body=b"")

    monkeypatch.setattr(mood_models, "UrllibTransport", lambda **_: GoodDownload())
    mood_models.install_models(destination)
    assert (destination / "essentia" / asset.name).read_bytes() == content


def test_pinned_transport_streams_success_within_exact_limit(monkeypatch) -> None:
    class Response(BytesIO):
        status = 200
        headers: ClassVar[dict[str, str]] = {}

    transport = UrllibTransport(address_resolver=lambda _host: ("93.184.216.34",))
    request = HttpRequest(
        "GET",
        "https://example.test/model.onnx",
        {},
        None,
        10.0,
        maximum_response_bytes=7,
        deadline_seconds=15.0,
    )
    result = BytesIO()
    monkeypatch.setattr(transport._opener, "open", lambda *args, **kwargs: Response(b"weights"))
    assert transport.download(request, result.write).body == b""
    assert result.getvalue() == b"weights"

    oversized = BytesIO()
    monkeypatch.setattr(
        transport._opener, "open", lambda *args, **kwargs: Response(b"unbounded bytes")
    )
    with pytest.raises(ProviderResponseSizeError, match="download exceeded"):
        transport.download(request, oversized.write)
    assert oversized.getvalue() == b""
    with pytest.raises(ProviderResponseSizeError, match="response exceeded"):
        transport.send(request)


def test_mood_setup_can_resume_after_interruption(tmp_path: Path, monkeypatch) -> None:
    content = b"official weights"
    asset = ModelAsset(
        "model.onnx",
        len(content),
        hashlib.sha256(content).hexdigest(),
        "https://asset.example/test",
    )
    destination = tmp_path / "models"
    downloads = tmp_path / "downloads"
    progress: list[tuple[int, int, int, float]] = []
    requests: list[HttpRequest] = []

    class Transfer:
        def download(self, request, sink, *, check_response):
            requests.append(request)
            if len(requests) == 1:
                check_response(200, {"etag": '"asset"'})
                sink(content[:5])
                raise ProviderHttpError(
                    "Interrupted", status=None, retryable=False, failure_kind="cancelled"
                )
            headers = {
                "etag": '"asset"',
                "content-range": f"bytes 5-{len(content) - 1}/{len(content)}",
            }
            check_response(206, headers)
            sink(content[5:])
            return HttpResponse(status=206, headers=headers, body=b"")

    monkeypatch.setattr(mood_models, "UrllibTransport", lambda **_: Transfer())
    monkeypatch.setattr(mood_models, "ESSENTIA_ASSETS", (asset,))
    monkeypatch.setattr(mood_models, "CLAP_ASSETS", ())
    with pytest.raises(ProviderHttpError, match="Interrupted"):
        mood_models.install_models(destination, download_root=downloads)
    assert not destination.exists()
    assert next(downloads.rglob("*.part")).read_bytes() == content[:5]

    mood_models.install_models(
        destination, download_root=downloads, progress=lambda *sample: progress.append(sample)
    )
    assert requests[-1].headers["Range"] == "bytes=5-"
    assert progress[0][:3] == (5, len(content), 0)
    assert progress[-1][0] == len(content)
    assert (destination / "essentia" / asset.name).read_bytes() == content
    assert not list(downloads.rglob("*.part"))


def test_publishing_models_does_not_replace_an_occupied_directory(tmp_path: Path) -> None:
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "model").write_bytes(b"fixture")
    target = tmp_path / "occupied"
    target.mkdir()

    with pytest.raises(FileExistsError):
        mood_models.publish_directory(staged, target)

    assert list(target.iterdir()) == []
    assert (staged / "model").read_bytes() == b"fixture"
