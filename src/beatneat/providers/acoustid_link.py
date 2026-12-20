"""Bounded HTTPS requests for AcoustID's browser approval flow."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal, cast

from beatneat import __version__
from beatneat.providers.acoustid import ACOUSTID_QUOTA_ERROR_CODES
from beatneat.providers.acoustid_keys import acoustid_keys_match
from beatneat.providers.http import HttpRequest, ProviderHttpError, ProviderResponseError

if TYPE_CHECKING:
    from collections.abc import Callable

    from beatneat.providers.http import JsonHttpClient

LinkState = Literal["pending", "approved", "declined", "expired", "revoked", "unknown"]
_STATES = frozenset({"pending", "approved", "declined", "expired", "revoked", "unknown"})
_REQUEST_LINK = "https://api.acoustid.org/v2/user/request_link"
_LINK_STATUS = "https://api.acoustid.org/v2/user/link_status"
_APPROVAL_URL = "https://acoustid.org/link?code="
_CODE = re.compile(r"[A-Za-z0-9-]{1,32}")
_HEADER_KEY = re.compile(r"[!-~]{1,256}")
_REQUEST_DEADLINE_SECONDS = 12.0


def valid_approval_address(code: object, address: object) -> bool:
    """Only the official browser address for this exact short code is allowed."""
    return (
        isinstance(code, str)
        and _CODE.fullmatch(code) is not None
        and isinstance(address, str)
        and address == f"{_APPROVAL_URL}{code}"
    )


class AcoustIdLinkError(RuntimeError):
    """Sanitized link protocol or network failure."""


class AcoustIdLinkRateLimited(AcoustIdLinkError):
    """The provider's quota refused the request."""


class AcoustIdLinkUnavailable(AcoustIdLinkError):
    """The provider could not be reached within the request deadline."""


@dataclass(frozen=True, slots=True)
class AcoustIdLinkRequest:
    """The pending credential and the canonical browser approval details."""

    key: str = field(repr=False)
    url: str = field(repr=False)
    code: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AcoustIdLinkStatus:
    state: LinkState
    expires_at: datetime | None


def _expiry(value: object) -> datetime:
    if isinstance(value, str) and len(value) <= 40:
        try:
            expiry = datetime.fromisoformat(value)
            if expiry.tzinfo is not None:
                return expiry.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    raise AcoustIdLinkError("AcoustID returned an invalid approval link expiry.")


class AcoustIdLinkGateway:
    """Exchange application and pending credentials only with the two official API endpoints."""

    def __init__(self, http: JsonHttpClient) -> None:
        self._http = http

    def request_link(
        self, application_key: str, *, is_cancelled: Callable[[], bool]
    ) -> AcoustIdLinkRequest:
        result = self._request(_REQUEST_LINK, application_key, is_cancelled=is_cancelled)
        user = result.get("user")
        link = user.get("link") if isinstance(user, dict) else None
        key = user.get("apikey") if isinstance(user, dict) else None
        if not isinstance(key, str) or _HEADER_KEY.fullmatch(key) is None:
            raise AcoustIdLinkError("AcoustID returned an invalid user API key.")
        if not isinstance(link, dict):
            raise AcoustIdLinkError("AcoustID returned an invalid approval link.")
        code, url = link.get("code"), link.get("url")
        if (
            not isinstance(code, str)
            or not valid_approval_address(code, url)
            or acoustid_keys_match(key, application_key)
            or key.lower() in code.lower()
            or application_key.lower() in code.lower()
        ):
            raise AcoustIdLinkError("AcoustID returned an invalid approval link.")
        return AcoustIdLinkRequest(
            key, f"{_APPROVAL_URL}{code}", code, _expiry(link.get("expires"))
        )

    def link_status(
        self, application_key: str, pending_key: str, *, is_cancelled: Callable[[], bool]
    ) -> AcoustIdLinkStatus:
        result = self._request(
            _LINK_STATUS, application_key, pending_key=pending_key, is_cancelled=is_cancelled
        )
        key = result.get("key")
        state = key.get("state") if isinstance(key, dict) else None
        if not isinstance(key, dict) or not isinstance(state, str) or state not in _STATES:
            raise AcoustIdLinkError("AcoustID returned an invalid approval status.")
        expires = key.get("expires")
        # Only pending and approved responses can affect whether the credential can be stored.
        deadline = (
            _expiry(expires) if state in {"pending", "approved"} and expires is not None else None
        )
        return AcoustIdLinkStatus(cast("LinkState", state), deadline)

    def _request(
        self,
        url: str,
        application_key: str,
        *,
        pending_key: str | None = None,
        is_cancelled: Callable[[], bool],
    ) -> dict[str, object]:
        if _HEADER_KEY.fullmatch(application_key) is None:
            raise AcoustIdLinkError("The AcoustID application API key is invalid.")
        headers = {
            "Acoustid-App-Key": application_key,
            "Accept": "application/json",
            "User-Agent": f"BeatNeat/{__version__}",
        }
        if pending_key is not None:
            if _HEADER_KEY.fullmatch(pending_key) is None:
                raise AcoustIdLinkError("The pending AcoustID key is invalid.")
            headers["Acoustid-User-Key"] = pending_key

        # Include the wait for a shared quota slot in the request deadline.
        deadline = monotonic() + _REQUEST_DEADLINE_SECONDS

        def stopped() -> bool:
            return is_cancelled() or monotonic() >= deadline

        try:
            result = self._http.request_json(
                HttpRequest(
                    method="POST",
                    url=url,
                    headers=headers,
                    body=b"",
                    timeout=5.0,
                    maximum_response_bytes=4096,
                    is_cancelled=stopped,
                    deadline_seconds=_REQUEST_DEADLINE_SECONDS,
                )
            )
        except ProviderHttpError as error:
            if (
                error.rate_limited
                or error.provider_reason == "rate_limited"
                or error.provider_code in ACOUSTID_QUOTA_ERROR_CODES
            ):
                raise AcoustIdLinkRateLimited(
                    "AcoustID is rate limiting approval requests."
                ) from None
            if (
                error.failure_kind == "network"
                or (error.status is not None and 500 <= error.status < 600)
                or (
                    error.failure_kind == "cancelled"
                    and not is_cancelled()
                    and monotonic() >= deadline
                )
            ):
                raise AcoustIdLinkUnavailable("AcoustID could not be reached.") from None
            raise AcoustIdLinkError("The AcoustID approval request failed.") from None
        except ProviderResponseError:
            raise AcoustIdLinkError("AcoustID returned an invalid approval response.") from None
        if is_cancelled():
            raise AcoustIdLinkError("The AcoustID approval request was interrupted.")
        if monotonic() >= deadline:
            raise AcoustIdLinkUnavailable("The AcoustID approval request timed out.")
        if result.get("status") == "ok":
            return result
        error_body = result.get("error")
        code = error_body.get("code") if isinstance(error_body, dict) else None
        if type(code) is int and code in ACOUSTID_QUOTA_ERROR_CODES:
            raise AcoustIdLinkRateLimited("AcoustID is rate limiting approval requests.")
        raise AcoustIdLinkError("AcoustID declined the approval request.")
