"""Request and reply codec for the AudD prepaid recognition pilot."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from struct import Struct
from threading import Lock
from typing import Final, Literal
from uuid import uuid4

from beatneat.providers.credentials import CredentialResolutionError
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    HttpTransport,
    ProviderHttpError,
)
from beatneat.providers.outgoing import Consent, NotSentError, open_transport

_ENDPOINT: Final = "https://api.audd.io/agent/recognize"
AUDD_PREPAID_KEY_REFERENCE: Final = "keyring:beatneat/audd-prepaid"
_PCM_HEADER: Final = Struct("<4sI4s4sIHHIIHH4sI")
_MAX_EXCERPT_SECONDS: Final = 10
_MAX_REPLY_BYTES: Final = 64 * 1024
_EXHAUSTED_CODES: Final = ("no_prepaid_requests", "credits_expired")


@dataclass(frozen=True, slots=True)
class AudDMatch:
    title: str
    artist: str


@dataclass(frozen=True, slots=True)
class AudDPrepaidReply:
    state: Literal["matched", "no_match", "insufficient_credit", "unavailable"]
    charged: bool | None
    match: AudDMatch | None = None


def _require_canonical_clip(clip: bytes) -> None:
    if len(clip) < _PCM_HEADER.size:
        raise ValueError("AudD needs the exact PCM WAV audition bytes.")
    (
        riff,
        riff_size,
        wave,
        fmt,
        fmt_size,
        encoding,
        channels,
        rate,
        bytes_per_second,
        frame_width,
        bits,
        data,
        data_size,
    ) = _PCM_HEADER.unpack_from(clip)
    if (
        (riff, wave, fmt, data) != (b"RIFF", b"WAVE", b"fmt ", b"data")
        or riff_size != len(clip) - 8
        or fmt_size != 16
        or encoding != 1
        or not channels
        or not rate
        or bits not in (8, 16, 24, 32)
        or frame_width != channels * (bits // 8)
        or bytes_per_second != rate * frame_width
        or data_size != len(clip) - _PCM_HEADER.size
        or not data_size
        or data_size % frame_width
    ):
        raise ValueError("AudD needs the exact PCM WAV audition bytes.")
    if data_size > _MAX_EXCERPT_SECONDS * bytes_per_second:
        raise ValueError("The AudD excerpt must be at most 10 seconds.")


def build_recognition_request(clip: bytes) -> HttpRequest:
    """Describe an unauthenticated request with the exact local audition payload."""

    _require_canonical_clip(clip)
    boundary = uuid4().hex
    marker = boundary.encode("ascii")
    if marker in clip:
        raise ValueError("The excerpt collides with the multipart boundary.")
    body = b"".join(
        [
            b"--" + marker + b"\r\n",
            b'Content-Disposition: form-data; name="file"; filename="excerpt.wav"\r\n',
            b"Content-Type: audio/wav\r\n\r\n",
            clip,
            b"\r\n--" + marker + b"--\r\n",
        ]
    )
    return HttpRequest(
        method="POST",
        url=_ENDPOINT,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
        body=body,
        timeout=10,
        maximum_response_bytes=_MAX_REPLY_BYTES,
        deadline_seconds=15,
        unique_response_headers=frozenset({"audd-credits-charged"}),
    )


def _charge_signal(headers: dict[str, str], provider: object) -> bool | None:
    values = [value for name, value in headers.items() if name.lower() == "audd-credits-charged"]
    if values and (len(values) != 1 or values[0] not in ("0", "1")):
        return None
    reported = values[0] == "1" if values else None
    body_charge = provider.get("charged") if isinstance(provider, dict) else None
    if isinstance(body_charge, bool):
        return body_charge if reported is None or reported == body_charge else None
    return reported


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    keys = dict(pairs)
    if len(keys) != len(pairs):
        raise ValueError("AudD sent duplicate response fields.")
    return keys


def _usable_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 0 < len(text) <= 512 and text.isprintable() else None


def parse_recognition_reply(reply: HttpResponse) -> AudDPrepaidReply:
    """Read recognition evidence only with a consistent, single-credit result."""

    if reply.final_url != _ENDPOINT:
        raise ValueError("The AudD reply came from an unexpected endpoint.")
    if len(reply.body) > _MAX_REPLY_BYTES:
        return AudDPrepaidReply("unavailable", _charge_signal(reply.headers, None))
    try:
        document: object = json.loads(reply.body, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        return AudDPrepaidReply("unavailable", _charge_signal(reply.headers, None))
    if not isinstance(document, dict):
        return AudDPrepaidReply("unavailable", _charge_signal(reply.headers, None))

    provider: object = document.get("audd")
    charged = _charge_signal(reply.headers, provider)
    if (
        reply.status == 402
        and charged is False
        and isinstance(provider, dict)
        and provider.get("code") in _EXHAUSTED_CODES
    ):
        return AudDPrepaidReply("insufficient_credit", False)
    if reply.status != 200 or document.get("status") != "success":
        return AudDPrepaidReply("unavailable", charged)
    if charged is not True or _charge_signal(reply.headers, None) is not True:
        return AudDPrepaidReply("unavailable", None)
    if "result" not in document:
        return AudDPrepaidReply("unavailable", True)
    result: object = document["result"]
    if result is None:
        return AudDPrepaidReply("no_match", True)
    if isinstance(result, dict):
        title = _usable_text(result.get("title"))
        artist = _usable_text(result.get("artist"))
        if title is not None and artist is not None:
            return AudDPrepaidReply("matched", True, AudDMatch(title, artist))
    return AudDPrepaidReply("unavailable", True)


class AudDPrepaidClient:
    """Prepare one fixed-destination submission without purchase, redirect or retry paths."""

    def __init__(
        self, *, transport: HttpTransport | None = None, consent: Consent | None = None
    ) -> None:
        self._transport = transport if transport is not None else open_transport("audd", consent)

    def prepare(
        self, clip: bytes, resolve_credential: Callable[[], str | None]
    ) -> Callable[[], AudDPrepaidReply]:
        request = build_recognition_request(clip)
        try:
            credential = resolve_credential()
        except CredentialResolutionError:
            raise ValueError("AudD's prepaid credential is unavailable.") from None
        if not isinstance(credential, str) or not valid_prepaid_credential(credential):
            raise ValueError("Set an AudD prepaid credential in the operating-system store.")
        authorized = replace(
            request, headers={**request.headers, "Authorization": f"Bearer {credential}"}
        )
        lock = Lock()
        pending: tuple[HttpRequest, str] | None = (authorized, credential)

        def send_once() -> AudDPrepaidReply:
            nonlocal pending
            with lock:
                if pending is None:
                    raise ValueError("This AudD request was already used.")
                prepared, bearer = pending
                pending = None
            return self._send(prepared, bearer)

        return send_once

    def _send(self, request: HttpRequest, credential: str) -> AudDPrepaidReply:
        try:
            reply = parse_recognition_reply(self._transport.send(request))
        except NotSentError:
            return AudDPrepaidReply("unavailable", False)
        except (ProviderHttpError, OSError, ValueError):
            return AudDPrepaidReply("unavailable", None)
        if reply.match is not None and (
            credential in reply.match.title or credential in reply.match.artist
        ):
            return AudDPrepaidReply("unavailable", reply.charged)
        return reply


def valid_prepaid_credential(credential: str) -> bool:
    """Accept a bounded bearer token without spaces or header control characters."""

    return re.fullmatch(r"agt_[A-Za-z0-9_-]{1,250}", credential) is not None
