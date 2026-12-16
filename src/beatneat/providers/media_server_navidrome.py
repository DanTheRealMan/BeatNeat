"""Bounded Navidrome scans. Only a later status read can prove completion."""

from __future__ import annotations

import hashlib
import json
import ntpath
import re
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from beatneat import APP_NAME
from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_http import MediaServerRequester, MediaServerRequestError

_DISCOVERY = "/rest/getOpenSubsonicExtensions"
_PLAYER_OWNER = "/rest/tokenInfo"
_USER = "/rest/getUser"
_STATUS = "/rest/getScanStatus"
_START = "/rest/startScan"
_FIRST_PLAYER_KEY_VERSION = (0, 65, 0)
# The first with selective scans, for a password stored by 0.8.65 or earlier.
_FIRST_VERSION = (0, 59, 0)
_RELEASE_VERSION = re.compile(
    r"v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?: \([0-9a-f]{7,40}\))?",
    re.IGNORECASE,
)
_KEY_FORMAT = re.compile(r"nds_[A-Za-z0-9]{22}")
_SCAN_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
_SCAN_TYPES = frozenset({"quick", "full", "quick-selective", "full-selective"})
_PLAYER_KEY_EXTENSIONS = frozenset({"formPost", "apiKeyAuthentication"})
_PASSWORD_EXTENSIONS = frozenset({"formPost"})
_OPERATION_SECONDS = 12.0
_SOCKET_SECONDS = 4.0
_HTTP_REASONS = {
    401: "rejected",
    403: "forbidden",
    408: "slow",
    429: "rate_limited",
    504: "slow",
}
_ERROR_MESSAGES = {
    "invalid_configuration": "Set a Navidrome username and a valid player API key.",
    "unsupported": "Player keys require Navidrome 0.65.0 or newer.",
    "wrong_user": "This Navidrome API key belongs to a different user. Check the username.",
    "forbidden": "Navidrome requires an administrator account for folder scans.",
    "password_rejected": "Navidrome rejected the stored password.",  # nosec B105 - error text
    "rejected": "Navidrome rejected the API key. Check the player key before retrying.",
    "rate_limited": "Navidrome is limiting connection attempts. Wait before trying again.",
    "malformed": "Navidrome returned an invalid response.",
    "unreachable": "Could not reach Navidrome. Check its address and that it is running.",
    "slow": "Navidrome did not respond in time.",
    "cancelled": "The Navidrome request was cancelled.",
    "tls": "The Navidrome HTTPS certificate could not be verified.",
    "redirected": "Navidrome redirected the request. Use the final address in Settings.",
    "address": "An address without HTTPS works for this computer and your home network only.",
    "too_large": "The Navidrome response exceeded the size limit.",
    "failed": "Navidrome refused the request.",
}


@dataclass(frozen=True, slots=True)
class NavidromeScanTarget:
    library_id: int
    folder: str

    def __post_init__(self) -> None:
        if type(self.library_id) is not int or self.library_id <= 0:
            raise ValueError("A Navidrome target needs a positive library ID.")
        # An empty folder selects the explicitly named library root. Go's target parser
        # trims trailing whitespace from the entire parameter, so refuse that ambiguity.
        if self.folder and (
            self.folder != self.folder.rstrip()
            or ntpath.splitdrive(self.folder)[0]
            or "\\" in self.folder
            or any(part in {"", ".", ".."} for part in self.folder.split("/"))
            or any(ord(character) < 32 or ord(character) == 127 for character in self.folder)
        ):
            raise ValueError("A Navidrome target needs an exact library-relative folder.")


@dataclass(frozen=True, slots=True)
class NavidromeScanResult:
    """Observed scanner state. A previously running scan may cover a different scope."""

    state: Literal["running", "idle", "failed"]
    requested: bool
    scan_type: str | None = None
    last_scan: str | None = None


@dataclass(frozen=True, slots=True)
class _ScanSnapshot:
    scanning: bool
    error: str | None = field(repr=False)
    last_scan: str | None
    scan_type: str | None

    @property
    def state(self) -> Literal["running", "idle", "failed"]:
        if self.scanning:
            return "running"
        return "failed" if self.error else "idle"


@dataclass(frozen=True, slots=True)
class _RequestBudget:
    deadline: float
    is_cancelled: Callable[[], bool] | None

    @classmethod
    def start(
        cls,
        deadline: float | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> _RequestBudget:
        local_deadline = time.monotonic() + _OPERATION_SECONDS
        return cls(
            local_deadline if deadline is None else min(local_deadline, deadline), is_cancelled
        )

    def remaining(self) -> float:
        if self.is_cancelled is not None and self.is_cancelled():
            raise _refusal("cancelled")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _refusal("slow")
        return remaining


def valid_navidrome_api_key(value: str) -> bool:
    """Accept only the player API key format issued by Navidrome."""

    return _KEY_FORMAT.fullmatch(value) is not None


class NavidromeClient:
    """One connection: a player key, or the password an earlier release stored (as a salted
    proof, never the password itself). Plain HTTP only within a private network, as everywhere."""

    def __init__(
        self,
        requester: MediaServerRequester,
        *,
        username: str,
        api_key: str = "",
        password: str = "",
    ) -> None:
        if (
            not username.strip()
            or not username.isprintable()
            or not (valid_navidrome_api_key(api_key) if api_key else password)
        ):
            raise _refusal("invalid_configuration")
        self._requester = requester
        self._username = username
        self._api_key = api_key
        self._password = password
        self._first_version = _FIRST_PLAYER_KEY_VERSION if api_key else _FIRST_VERSION
        self._verified = False
        self._can_start = False

    def check_connection(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        deadline: float | None = None,
    ) -> NavidromeScanResult:
        """Verify the key and scan permission, then read status without requesting a scan."""

        self._verified = False
        return self.read_status(is_cancelled=is_cancelled, deadline=deadline)

    def read_status(
        self,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        deadline: float | None = None,
    ) -> NavidromeScanResult:
        """One client per attempt. Check the account on its first status read."""
        self._can_start = False
        budget = _RequestBudget.start(deadline, is_cancelled)
        if not self._verified:
            self._verify_account(budget)
            self._verified = True
        snapshot = self._snapshot(_STATUS, budget)
        self._can_start = not snapshot.scanning
        return NavidromeScanResult(
            snapshot.state,
            requested=False,
            scan_type=snapshot.scan_type,
            last_scan=snapshot.last_scan,
        )

    def request_scan(
        self,
        *,
        restored: Sequence[NavidromeScanTarget] = (),
        is_cancelled: Callable[[], bool] | None = None,
        deadline: float | None = None,
    ) -> None:
        """A quick scan of everything, or a full reread of just the restored folders."""
        if not self._can_start:
            raise ValueError("Read the idle Navidrome status before asking for a scan.")
        self._can_start = False
        form = [("fullScan", "true" if restored else "false")]
        form.extend(
            ("target", f"{target.library_id}:{target.folder}") for target in dict.fromkeys(restored)
        )
        # A successful start can still describe the previous scan. Discard it.
        self._snapshot(_START, _RequestBudget.start(deadline, is_cancelled), form)

    def _verify_account(self, budget: _RequestBudget) -> None:
        extensions = self._exchange(_DISCOVERY, budget).get("openSubsonicExtensions")
        if not isinstance(extensions, list) or not all(
            any(_is_extension_v1(item, name) for item in extensions)
            for name in (_PLAYER_KEY_EXTENSIONS if self._api_key else _PASSWORD_EXTENSIONS)
        ):
            raise MediaServerRequestError(
                "Navidrome did not confirm API-key authentication and form requests.",
                reason="unsupported",
            )

        if self._api_key:
            token = self._exchange(_PLAYER_OWNER, budget).get("tokenInfo")
            owner = token.get("username") if isinstance(token, dict) else None
            if not isinstance(owner, str) or not owner:
                raise _refusal("malformed")
            if owner != self._username:
                raise _refusal("wrong_user")
        user = self._exchange(_USER, budget, [("username", self._username)]).get("user")
        if not isinstance(user, dict) or user.get("username") != self._username:
            raise _refusal("malformed")
        role = user.get("adminRole", False)
        if type(role) is not bool:
            raise _refusal("malformed")
        if not role:
            raise _refusal("forbidden")

    def _exchange(
        self,
        endpoint: str,
        budget: _RequestBudget,
        parameters: Sequence[tuple[str, str]] = (),
    ) -> dict[str, object]:
        remaining = budget.remaining()
        discovery = endpoint == _DISCOVERY
        try:
            response = self._requester.send(
                "GET" if discovery else "POST",
                endpoint,
                query={"f": "json"} if discovery else None,
                form=None if discovery else [*self._sign_in(), *parameters],
                timeout=min(_SOCKET_SECONDS, remaining),
                deadline=remaining,
                is_cancelled=budget.is_cancelled,
            )
        except MediaServerRequestError as error:
            reason = error.reason
            if error.status is not None and reason != "redirected":
                fallback = "unreachable" if error.status >= 500 else reason
                reason = _HTTP_REASONS.get(error.status, fallback)
            if reason == "rejected" and not self._api_key:
                reason = "password_rejected"
            raise _refusal(reason, status=error.status) from None
        budget.remaining()
        try:
            return _response_payload(response, self._first_version)
        except MediaServerRequestError as error:
            if error.reason == "rejected" and not self._api_key:
                raise _refusal("password_rejected", status=error.status) from None
            raise

    def _sign_in(self) -> list[tuple[str, str]]:
        form = [("v", "1.16.1"), ("c", APP_NAME), ("f", "json")]
        if self._api_key:
            return [*form, ("apiKey", self._api_key)]
        salt = secrets.token_hex(16)
        proof = hashlib.md5((self._password + salt).encode("utf-8"), usedforsecurity=False)
        return [*form, ("u", self._username), ("t", proof.hexdigest()), ("s", salt)]

    def _snapshot(
        self,
        endpoint: str,
        budget: _RequestBudget,
        parameters: Sequence[tuple[str, str]] = (),
    ) -> _ScanSnapshot:
        status = self._exchange(endpoint, budget, parameters).get("scanStatus")
        if not isinstance(status, dict) or type(status.get("scanning")) is not bool:
            raise _refusal("malformed")
        error, last_scan, scan_type = (
            status.get("error"),
            status.get("lastScan"),
            status.get("scanType"),
        )
        if not all(
            value is None or isinstance(value, str) for value in (error, last_scan, scan_type)
        ):
            raise _refusal("malformed")
        if last_scan:
            if _SCAN_TIMESTAMP.fullmatch(last_scan) is None:
                raise _refusal("malformed")
            try:
                datetime.fromisoformat(last_scan)
            except ValueError:
                raise _refusal("malformed") from None
        return _ScanSnapshot(
            status["scanning"],
            error,
            last_scan or None,
            scan_type if scan_type in _SCAN_TYPES else None,
        )


def _refusal(reason: str, *, status: int | None = None) -> MediaServerRequestError:
    safe_reason = reason if reason in _ERROR_MESSAGES else "failed"
    return MediaServerRequestError(_ERROR_MESSAGES[safe_reason], status=status, reason=safe_reason)


def _response_payload(
    response: HttpResponse, first_version: tuple[int, int, int]
) -> dict[str, object]:
    # Navidrome can refuse a request with HTTP 200 and XML despite f=json.
    # Never parse that document or expose its content.
    if response.body.lstrip().startswith(b"<"):
        raise _refusal("failed")
    try:
        data = json.loads(response.body)
    except (ValueError, RecursionError):
        raise _refusal("malformed") from None
    envelope = data.get("subsonic-response") if isinstance(data, dict) else None
    if not isinstance(envelope, dict):
        raise _refusal("malformed")
    if envelope.get("status") == "failed":
        error = envelope.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        if code in (40, 44):
            raise _refusal("rejected")
        if code == 50:
            raise _refusal("forbidden")
        raise _refusal("failed")
    if envelope.get("status") != "ok":
        raise _refusal("malformed")
    version = envelope.get("serverVersion")
    release = _RELEASE_VERSION.fullmatch(version) if isinstance(version, str) else None
    if (
        envelope.get("type") != "navidrome"
        or release is None
        or tuple(map(int, release.groups())) < first_version
    ):
        raise _refusal("unsupported")
    return envelope


def _is_extension_v1(extension: object, name: str) -> bool:
    if not isinstance(extension, dict) or extension.get("name") != name:
        return False
    versions = extension.get("versions")
    return isinstance(versions, list) and any(
        type(version) is int and version == 1 for version in versions
    )
