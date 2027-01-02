"""Bounded, same-origin HTTP requests to configured media servers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from ssl import SSLError
from typing import Final, Literal
from urllib.error import URLError
from urllib.parse import urlencode

from beatneat.providers.http import (
    MAXIMUM_PROVIDER_URL_LENGTH,
    HttpRequest,
    HttpResponse,
    HttpTransport,
    ProviderDeadlineError,
    ProviderHttpError,
    ProviderResponseError,
)
from beatneat.providers.outgoing import open_transport
from beatneat.providers.server_endpoint import is_safe_server_path, parse_server_endpoint
from beatneat.providers.tls_pin import PinFailure, PinnedCertificateCheck, pinned_tls_context

MediaServerKind = Literal["jellyfin", "emby", "navidrome", "lidarr", "jriver", "kodi"]
_MAX_BYTES = 1_000_000
_ALLOWED_HEADERS = frozenset({"accept", "authorization", "x-api-key", "x-emby-token"})
# The servers before 0.8.63 send at most ``f=json``.
DEFAULT_QUERY_NAMES = frozenset({"f"})
_MAX_QUERY_VALUE = 32_767
# 0.8.64 (bus 0124): the control characters a query value named in ``send``'s ``multi_line``
# may hold besides printable text (line breaks; every other control character is refused).
MULTI_LINE_CONTROLS: Final = frozenset("\r\n")
_MAX_TIMEOUT_SECONDS = 60.0
_MAX_DEADLINE_SECONDS = 600.0
# 0.8.63: plain words for a refused certificate (the connection's Test shows the new one).
_PIN_MESSAGES: dict[PinFailure, str] = {
    "changed": (
        "The server's certificate changed since you trusted it. Use Test in Settings to review "
        "the new certificate before anything is sent."
    ),
    "expired": "The certificate you trusted for this server has expired. Use Test in Settings.",
    "not_yet_valid": "The server's certificate is not valid yet. Check the clock on both ends.",
    "host_name": (
        "The server's certificate was issued for another name. Use Test in Settings to review it."
    ),
    "unreadable": "The server's certificate could not be read. Use Test in Settings.",
}


class MediaServerRequestError(RuntimeError):
    """A safe message and optional HTTP status without remote response details.

    ``reason`` (0.8.63) names a refusal the caller acts on: ``too_large`` (the answer passed the
    size limit, so a JRiver read is split), ``unreachable`` (nothing answered: the program is
    closed or the network dropped), ``slow`` (the answer took too long), or why a trusted
    certificate was refused (``certificate_changed``, ``certificate_expired`` ...)."""

    def __init__(self, message: str, *, status: int | None = None, reason: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason


def media_server_credential_reference(server: MediaServerKind, url: str) -> str:
    """Bind the credential entry to its service and normalized configured URL."""

    endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
    address_key = hashlib.sha256(endpoint.base_url.encode("ascii")).hexdigest()
    if server == "navidrome":
        # A password stored by an earlier release is never sent as a player key.
        return f"keyring:beatneat/media-navidrome-api-key-{address_key}"
    return f"keyring:beatneat/media-{server}-{address_key}"


def navidrome_password_reference(url: str) -> str:
    """Where 0.8.65 and earlier keep the account's password, until a player key is stored."""

    endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
    address_key = hashlib.sha256(endpoint.base_url.encode("ascii")).hexdigest()
    return f"keyring:beatneat/media-navidrome-{address_key}"


class MediaServerRequester:
    """Requests to one configured server address.

    ``query_names`` (0.8.63) is the server's own URL-parameter allow-list: JRiver's Media
    Network takes its arguments as URL parameters, so its client names the ones it may send.
    ``pinned_sha256`` pins one approved self-signed certificate of an HTTPS address
    (``providers/tls_pin``); ``pinned_other_name`` records that the owner approved it for
    another host name."""

    def __init__(
        self,
        url: str,
        *,
        transport: HttpTransport | None = None,
        query_names: frozenset[str] = DEFAULT_QUERY_NAMES,
        pinned_sha256: str | None = None,
        pinned_other_name: bool = False,
    ) -> None:
        self._endpoint = parse_server_endpoint(url, service="Media server", allow_base_path=True)
        self._query_names = query_names
        self._pin: PinnedCertificateCheck | None = None
        if pinned_sha256 is not None:
            if self._endpoint.scheme != "https":
                raise ValueError("A trusted certificate belongs to an HTTPS address.")
            self._pin = PinnedCertificateCheck(
                sha256=pinned_sha256, host=self._endpoint.host, other_name=pinned_other_name
            )
        if transport is not None:
            self._transport = transport
        elif self._pin is not None:
            self._transport = open_transport(
                "media_server",
                None,
                mirror=self._endpoint,
                maximum_body_bytes=_MAX_BYTES,
                tls_context=pinned_tls_context(),
                peer_certificate_check=self._pin,
            )
        else:
            self._transport = open_transport(
                "media_server", None, mirror=self._endpoint, maximum_body_bytes=_MAX_BYTES
            )

    @property
    def base_url(self) -> str:
        return self._endpoint.base_url

    @property
    def host(self) -> str:
        return self._endpoint.host

    def for_playlists(self) -> MediaServerRequester:
        """Use the same endpoint, transport and TLS checks for the playlist API only."""
        from copy import copy

        requester = copy(self)
        requester._query_names = frozenset(
            {
                "Recursive",
                "IncludeItemTypes",
                "Fields",
                "StartIndex",
                "Limit",
                "UserId",
                "Name",
                "MediaType",
                "IsPublic",
                "Ids",
                "EntryIds",
            }
        )
        return requester

    def _wire_query(
        self,
        query: Mapping[str, str] | Sequence[tuple[str, str]] | None,
        multi_line: frozenset[str] = frozenset(),
    ) -> list[tuple[str, str]]:
        if not query:
            return []
        pairs = list(query.items()) if isinstance(query, Mapping) else list(query)
        if self._query_names == DEFAULT_QUERY_NAMES:
            if dict(pairs) != {"f": "json"} or len(pairs) != 1:
                raise MediaServerRequestError(
                    "The media server request has unsupported URL parameters."
                )
            return pairs
        for name, value in pairs:
            if (
                name not in self._query_names
                or not isinstance(value, str)
                or len(value) > _MAX_QUERY_VALUE
                or not _query_text(value, multi_line=name in multi_line)
            ):
                raise MediaServerRequestError(
                    "The media server request has unsupported URL parameters."
                )
        return pairs

    def send(
        self,
        method: Literal["GET", "POST", "DELETE"],
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        query: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
        document: object = None,
        form: Sequence[tuple[str, str]] | None = None,
        accept_statuses: frozenset[int] = frozenset(),
        timeout: float = 5.0,
        deadline: float = 12.0,
        multi_line: frozenset[str] = frozenset(),
        maximum_url_length: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> HttpResponse:
        """One request. ``multi_line`` and ``maximum_url_length`` (0.8.64, bus 0124) are
        asked for per call: the query names whose values may hold line breaks
        (``MULTI_LINE_CONTROLS``), and a longer URL limit than the provider-wide
        ``MAXIMUM_PROVIDER_URL_LENGTH`` (the transport allows it to this server only). A URL
        past the limit in force is refused before anything is sent (``too_long``)."""

        # Only playlist entries can be removed through this requester, never library items.
        import re

        remove = (
            method == "DELETE"
            and re.fullmatch(r"/Playlists/[A-Za-z0-9_-]{1,64}/Items", path)
            and isinstance(query, Mapping)
            and set(query) == {"EntryIds"}
            and re.fullmatch(r"[A-Za-z0-9_-]{1,64}(,[A-Za-z0-9_-]{1,64}){0,19}", query["EntryIds"])
            and document is None
            and form is None
        )
        if (method not in {"GET", "POST"} and not remove) or not is_safe_server_path(path):
            raise MediaServerRequestError("The media server request path or method is invalid.")
        if maximum_url_length is not None and maximum_url_length < 1:
            raise MediaServerRequestError("The media server request has an invalid URL limit.")
        pairs = self._wire_query(query, multi_line)
        if not (0 < timeout <= _MAX_TIMEOUT_SECONDS and timeout <= deadline):
            raise MediaServerRequestError("The media server request has an invalid time limit.")
        if deadline > _MAX_DEADLINE_SECONDS:
            raise MediaServerRequestError("The media server request has an invalid time limit.")
        wire_headers = {"Accept": "application/json"}
        for key, value in (headers or {}).items():
            if (
                key.casefold() not in _ALLOWED_HEADERS
                or not value.isascii()
                or not value.isprintable()
            ):
                raise MediaServerRequestError("A media server request header is invalid.")
            wire_headers[key] = value
        if (form is not None and document is not None) or (
            method == "GET" and (form is not None or document is not None)
        ):
            raise MediaServerRequestError("The media server request body is invalid.")

        body = None
        if form is not None:
            body = urlencode(form).encode("ascii")
            wire_headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif document is not None:
            body = json.dumps(document, allow_nan=False).encode("ascii")
            wire_headers["Content-Type"] = "application/json"
        if body is not None and len(body) > _MAX_BYTES:
            raise MediaServerRequestError("The media server request exceeds its size limit.")

        url = self._endpoint.base_url + path
        if pairs:
            url += "?" + urlencode(pairs)
        if len(url) > (maximum_url_length or MAXIMUM_PROVIDER_URL_LENGTH):
            raise MediaServerRequestError(
                "The media server request is too long to send.", reason="too_long"
            )
        try:
            response = self._transport.send(
                HttpRequest(
                    method,
                    url,
                    wire_headers,
                    body,
                    timeout,
                    _MAX_BYTES,
                    is_cancelled=is_cancelled,
                    deadline_seconds=deadline,
                    maximum_url_length=maximum_url_length,
                )
            )
        except ProviderResponseError:
            raise MediaServerRequestError(
                "The media server's answer passed the size limit.", reason="too_large"
            ) from None
        except ProviderHttpError as error:
            self._raise_pin_failure()
            raise MediaServerRequestError(
                "The request to the configured media server failed.",
                status=error.status,
                reason=_provider_failure_reason(error),
            ) from None
        except (OSError, ValueError) as error:
            self._raise_pin_failure()
            raise MediaServerRequestError(
                "The request to the configured media server failed.",
                reason=_connection_failure_reason(error),
            ) from None
        if 300 <= response.status < 400 or (
            response.final_url is not None and response.final_url != url
        ):
            raise MediaServerRequestError(
                "The configured media server redirected the request.",
                status=response.status,
                reason="redirected",
            )
        if response.status not in range(200, 300) and response.status not in accept_statuses:
            raise MediaServerRequestError(
                "The configured media server refused the request.", status=response.status
            )
        return response

    def _raise_pin_failure(self) -> None:
        if self._pin is None:
            return
        failure = self._pin.last_failure
        if failure is not None:
            raise MediaServerRequestError(
                _PIN_MESSAGES[failure], reason=f"certificate_{failure}"
            ) from None


def _provider_failure_reason(error: ProviderHttpError) -> str:
    if error.status is not None and 300 <= error.status < 400:
        return "redirected"
    if error.failure_kind == "cancelled":
        return "cancelled"
    if error.failure_kind == "policy":
        return "address"
    if error.status is None and error.failure_kind == "network":
        if isinstance(error, ProviderDeadlineError):
            return "slow"
        return _connection_failure_reason(error.__cause__)
    return "failed"


def _connection_failure_reason(error: BaseException | None) -> str:
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(cause, SSLError):
        return "tls"
    if isinstance(cause, TimeoutError):
        return "slow"
    return "unreachable"


def _query_text(value: str, *, multi_line: bool) -> bool:
    """Printable text, or (``multi_line``) printable text with line breaks."""

    if value.isprintable():
        return True
    return multi_line and all(
        character.isprintable() or character in MULTI_LINE_CONTROLS for character in value
    )
