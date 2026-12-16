from __future__ import annotations

import io
import json
import wave

import pytest

from beatneat.providers.audd_prepaid import build_recognition_request, parse_recognition_reply
from beatneat.providers.http import HttpRequest, HttpResponse
from beatneat.ui.setting_details.commercial_recognition import AUDD_PREPAID_INFORMATIONAL

_ENDPOINT = "https://api.audd.io/agent/recognize"


def wav(frame_count: int = 8000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(frame_count * 2))
    return output.getvalue()


def response(status: int, headers: dict[str, str], body: dict[str, object]) -> HttpResponse:
    return HttpResponse(status, headers, json.dumps(body).encode("utf-8"), final_url=_ENDPOINT)


def test_fake_http_observes_only_exact_auditioned_wav() -> None:
    clip = wav()

    def fake_http(request: HttpRequest) -> HttpResponse:
        assert request.method == "POST"
        assert request.url == _ENDPOINT
        assert "authorization" not in {name.lower() for name in request.headers}
        boundary = request.headers["Content-Type"].split("boundary=")[1].encode("ascii")
        assert request.body == b"".join(
            [
                b"--" + boundary + b"\r\n",
                b'Content-Disposition: form-data; name="file"; filename="excerpt.wav"\r\n',
                b"Content-Type: audio/wav\r\n\r\n",
                clip,
                b"\r\n--" + boundary + b"--\r\n",
            ]
        )
        return response(
            200,
            {"AudD-Credits-Charged": "1"},
            {"status": "success", "result": {"title": "Test song", "artist": "Test artist"}},
        )

    reply = parse_recognition_reply(fake_http(build_recognition_request(clip)))
    assert reply.state == "matched"
    assert reply.charged is True
    assert reply.match is not None
    assert reply.match.title == "Test song"
    assert reply.match.artist == "Test artist"


@pytest.mark.parametrize(
    "clip",
    [wav(80_001), wav() + b"extra data", b"not audio"],
    ids=["over-ten-seconds", "trailing-data", "invalid-header"],
)
def test_noncanonical_or_oversize_audition_is_refused(clip: bytes) -> None:
    with pytest.raises(ValueError):
        build_recognition_request(clip)


def test_one_credit_covers_a_no_match() -> None:
    reply = parse_recognition_reply(
        response(200, {"audd-credits-charged": "1"}, {"status": "success", "result": None})
    )
    assert reply.state == "no_match"
    assert reply.charged is True
    assert reply.match is None


def test_prepaid_refusal_is_not_a_payment_action() -> None:
    reply = parse_recognition_reply(
        response(
            402,
            {},
            {"audd": {"code": "no_prepaid_requests", "charged": False}, "checkout_url": "ignored"},
        )
    )
    assert reply.state == "insufficient_credit"
    assert reply.charged is False
    assert reply.match is None


@pytest.mark.parametrize(
    "headers", [{}, {"AudD-Credits-Charged": "0"}, {"AudD-Credits-Charged": "2"}]
)
def test_unverified_charging_never_produces_a_match(headers: dict[str, str]) -> None:
    reply = parse_recognition_reply(
        response(
            200,
            headers,
            {"status": "success", "result": {"title": "Test song", "artist": "Test artist"}},
        )
    )
    assert reply.state == "unavailable"
    assert reply.charged is None
    assert reply.match is None


def test_ambiguous_charge_on_conflicting_provider_signals() -> None:
    reply = parse_recognition_reply(
        response(
            402,
            {"AudD-Credits-Charged": "1"},
            {"audd": {"code": "credits_expired", "charged": False}},
        )
    )
    assert reply.state == "unavailable"
    assert reply.charged is None


@pytest.mark.parametrize(
    "body",
    [
        b'{"status":"error","status":"success","result":null}',
        b'{"status":"success","result":null,"result":null}',
        b'{"status":',
        b" " * (64 * 1024 + 1),
    ],
    ids=["duplicate-status", "duplicate-result", "malformed", "over-reply-limit"],
)
def test_unreadable_response_preserves_observed_charge_without_evidence(body: bytes) -> None:
    reply = parse_recognition_reply(
        HttpResponse(200, {"AudD-Credits-Charged": "1"}, body, final_url=_ENDPOINT)
    )
    assert reply.state == "unavailable"
    assert reply.charged is True
    assert reply.match is None


def test_success_requires_the_documented_charge_header() -> None:
    reply = parse_recognition_reply(
        response(200, {}, {"status": "success", "result": None, "audd": {"charged": True}})
    )
    assert reply.state == "unavailable"
    assert reply.charged is None


@pytest.mark.parametrize("code", [19, 300])
def test_charged_recognition_error_still_counts_as_a_charge(code: int) -> None:
    reply = parse_recognition_reply(
        response(
            200,
            {"AudD-Credits-Charged": "1"},
            {"status": "error", "error": {"error_code": code}},
        )
    )
    assert reply.state == "unavailable"
    assert reply.charged is True


def test_ten_second_boundary_is_accepted_within_the_multipart_size_limit() -> None:
    assert build_recognition_request(wav(80_000)).body is not None


def test_canonical_audio_over_the_shared_request_limit_is_rejected() -> None:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((2, 2, 48_000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes(48_000 * 4 * 10))

    with pytest.raises(ValueError, match="body exceeded the safe size limit"):
        build_recognition_request(output.getvalue())


def test_reply_from_an_unexpected_final_url_is_refused() -> None:
    with pytest.raises(ValueError):
        parse_recognition_reply(
            HttpResponse(200, {}, b"{}", final_url="https://example.invalid/recognize")
        )


def test_informational_discloses_reuse_retention_and_default() -> None:
    text = " ".join(AUDD_PREPAID_INFORMATIONAL.texts())
    assert "de-identified, aggregated" in text
    assert "retention period is unconfirmed" in text
    assert AUDD_PREPAID_INFORMATIONAL.default.startswith("Off")


def test_fixed_destination_uses_only_bearer_and_never_retries() -> None:
    from beatneat.providers.audd_prepaid import AudDPrepaidClient

    seen: list[HttpRequest] = []

    class Transport:
        def send(self, request: HttpRequest) -> HttpResponse:
            seen.append(request)
            return HttpResponse(307, {"Location": "https://other.example/"}, b"", _ENDPOINT)

    pending = AudDPrepaidClient(transport=Transport()).prepare(wav(), lambda: "agt_synthetic")
    assert not seen
    assert pending().state == "unavailable"
    with pytest.raises(ValueError, match="already used"):
        pending()
    assert len(seen) == 1
    assert seen[0].url == _ENDPOINT
    assert seen[0].headers["Authorization"] == "Bearer agt_synthetic"
    assert "agt_synthetic" not in seen[0].url
    assert b"agt_synthetic" not in (seen[0].body or b"")
    rendered = repr(seen[0])
    assert "agt_synthetic" not in rendered
    assert ", headers=" not in rendered and ", body=" not in rendered


def test_no_dispatch_without_a_bounded_credential() -> None:
    from beatneat.providers.audd_prepaid import AudDPrepaidClient

    class Transport:
        def send(self, _request: HttpRequest) -> HttpResponse:
            pytest.fail("invalid credentials must never reach the transport")

    for value in (None, "agt_abc\r\nX: bad", "agt_" + "x" * 300):
        with pytest.raises(ValueError, match="prepaid credential") as error:
            AudDPrepaidClient(transport=Transport()).prepare(wav(), lambda value=value: value)
        assert not value or value not in str(error.value)


def test_credential_echo_and_transport_error_do_not_become_evidence() -> None:
    from beatneat.providers.audd_prepaid import AudDPrepaidClient
    from beatneat.providers.http import ProviderHttpError

    class Echo:
        def send(self, _request: HttpRequest) -> HttpResponse:
            return response(
                200,
                {"AudD-Credits-Charged": "1"},
                {
                    "status": "success",
                    "result": {"title": "echo agt_synthetic", "artist": "Artist"},
                },
            )

    class TimedOut:
        def send(self, _request: HttpRequest) -> HttpResponse:
            raise ProviderHttpError("agt_synthetic", status=None, retryable=True)

    clip = wav()
    echo = AudDPrepaidClient(transport=Echo()).prepare(clip, lambda: "agt_synthetic")()
    assert echo.state == "unavailable" and echo.match is None and echo.charged is True
    timeout = AudDPrepaidClient(transport=TimedOut()).prepare(clip, lambda: "agt_synthetic")()
    assert timeout.state == "unavailable" and timeout.match is None and timeout.charged is None


def test_duplicate_wire_charge_headers_keep_the_charge_uncertain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from email.message import Message

    from beatneat.providers import http as http_module
    from beatneat.providers.audd_prepaid import AudDPrepaidClient
    from beatneat.providers.http import UrllibTransport

    class Reply(io.BytesIO):
        status = 402

        def __init__(self) -> None:
            super().__init__(b'{"audd": {"code": "no_prepaid_requests", "charged": false}}')
            self.headers = Message()
            self.headers["AudD-Credits-Charged"] = "1"
            self.headers["AudD-Credits-Charged"] = "0"

    class ProviderBoundary:
        def open(self, _request: object, timeout: float) -> Reply:
            assert 0 < timeout <= 10
            return Reply()

    monkeypatch.setattr(http_module, "build_opener", lambda *_handlers: ProviderBoundary())
    transport = UrllibTransport(address_resolver=lambda _host: ("93.184.216.34",))
    reply = AudDPrepaidClient(transport=transport).prepare(wav(), lambda: "agt_synthetic")()
    assert reply.state == "unavailable"
    assert reply.charged is None
