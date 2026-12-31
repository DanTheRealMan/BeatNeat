"""Resolve an existing Settings credential and test it without writes or retries.

A test follows the network rule of the feature that uses the key (``network_block``), so it is
never refused while that feature may go online and never sent while that feature may not:

* the identification and recognition services (AcoustID, Discogs, Fanart.tv, TheAudioDB,
  Last.fm, Brave Image Search and AudD) follow Network privacy;
* Jellyfin, Emby, Navidrome and Lidarr follow their own Enabled switch;
* the AI providers' keys follow the Assistant's switch, or an AI evidence feature that uses the
  provider;
* Plex (Test & Discover) and GitHub (Check for updates) run whenever Safe Mode is off, which the
  desktop checks before it starts a test.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from datetime import UTC
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.error import URLError

from beatneat.application.assistant_setup import ASSISTANT_KEY_REFERENCES
from beatneat.application.media_server_settings import trusted_certificate_for
from beatneat.application.provider_runtime import _shared_rate_limiter, acoustid_rate
from beatneat.config import UserSettings
from beatneat.domain.assistant import endpoint_problem
from beatneat.domain.credential_test import (
    CredentialProvider,
    CredentialTestResult,
    CredentialTestStatus,
)
from beatneat.providers.acoustid_keys import (
    acoustid_key_test_problem,
    acoustid_keys_match,
    acoustid_stored_keys_match,
    resolve_application_key,
)
from beatneat.providers.audd_prepaid import AUDD_PREPAID_KEY_REFERENCE, valid_prepaid_credential
from beatneat.providers.credential_probe import (
    acoustid_refusal_code,
    build_probe,
    read_probe,
)
from beatneat.providers.credentials import (
    ACOUSTID_USER_KEY_REFERENCE,
    CredentialResolutionError,
    CredentialResolver,
    SecureCredentialResolver,
    keyring_target,
)
from beatneat.providers.http import (
    HttpTransport,
    LocalMirrorOrigin,
    ProviderDeadlineError,
    ProviderHttpError,
)
from beatneat.providers.media_server_http import (
    MediaServerRequester,
    MediaServerRequestError,
    media_server_credential_reference,
    navidrome_password_reference,
)
from beatneat.providers.media_server_navidrome import NavidromeClient
from beatneat.providers.outgoing import SERVICES, open_transport
from beatneat.providers.server_endpoint import parse_server_endpoint

# Use the same limiter names and rates as the regular provider clients where they share a quota.
_RATE_LIMIT_KEYS = {
    "acoustid_user": "acoustid",
    "fanarttv": "Fanart.tv",
    "theaudiodb": "TheAudioDB",
    "lastfm": "Last.fm",
    "brave": "Brave Search",
}
# The services Network privacy governs (online identification and recognition lookups).
_NETWORK_PRIVACY_PROVIDERS: frozenset[CredentialProvider] = frozenset(
    {"acoustid", "acoustid_user", "discogs", "fanarttv", "theaudiodb", "lastfm", "brave", "audd"}
)
# The lookup each of those keys is for, and with it the switch of its own.
_LOOKUP_OF_KEY: dict[CredentialProvider, str] = {
    "acoustid": "acoustid",
    "acoustid_user": "acoustid",
    "discogs": "discogs_search",
    "fanarttv": "fanarttv",
    "theaudiodb": "theaudiodb",
    "lastfm": "lastfm",
    "brave": "brave",
    "audd": "audd",
}
_MEDIA_SERVERS: dict[CredentialProvider, str] = {
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "navidrome": "Navidrome",
    "lidarr": "Lidarr",
}
_AI_PROVIDERS: frozenset[CredentialProvider] = frozenset(
    {"claude", "openai_compatible", "openai", "xai", "gemini"}
)
NETWORK_PRIVACY_OFF = (
    "Network privacy is off, so nothing was sent. Turn on Allow online identification "
    "requests under Network privacy in Settings and save, then test the key."
)
ASSISTANT_OFF = (
    "The Assistant is off and no AI evidence uses this provider, so nothing was sent. Turn on "
    "Offer the Assistant in Settings and save, then test the key."
)
SAFE_MODE_OFF = "Safe Mode sends nothing over the network. Restart normally to test the key."
_COOLDOWN_LOCK = Lock()
_RETRY_AT: dict[str, float] = {}

_MESSAGES: dict[CredentialTestStatus, str] = {
    "ok": "OK: the key works.",
    "reachable": "The endpoint answered. Its model list may allow access without a key.",
    "network_disabled": NETWORK_PRIVACY_OFF,
    "missing_credential": "No key is set in the system credential store.",
    "invalid_configuration": "Check the configured address, username or key format in Settings.",
    "store_unavailable": "The system credential store is unavailable.",
    "rejected": "The service rejected the key.",
    "expired": "The key or its approval link has expired.",
    "pending": "AcoustID is waiting for the key to be approved.",
    "forbidden": "The service denied permission for this request.",
    "rate_limited": "The service has rate-limited requests. Try again later.",
    "unreachable": "Could not reach the service.",
    "timeout": "The test timed out.",
    "unexpected_response": "The service returned an unexpected response.",
    "cancelled": "Test cancelled.",
}


_NAVIDROME_KEY_SETUP = "Store a Navidrome player key from Players & API keys in Navidrome."
_NAVIDROME_REFUSALS: dict[str, tuple[CredentialTestStatus, str]] = {
    "invalid_configuration": ("invalid_configuration", _NAVIDROME_KEY_SETUP),
    "unsupported": (
        "invalid_configuration",
        "Use Navidrome 0.65.0 or later with player keys and form requests available.",
    ),
    "password_rejected": (
        "rejected",
        "Navidrome rejected the stored password. Store a player key instead.",
    ),
    "wrong_user": (
        "rejected",
        "The player key belongs to a different account. Check the saved username and key.",
    ),
    "rejected": (
        "rejected",
        "Navidrome rejected the player key. Check whether it was revoked.",
    ),
    "forbidden": (
        "forbidden",
        "The player key must belong to a Navidrome administrator to scan folders.",
    ),
    "rate_limited": ("rate_limited", "Navidrome is limiting requests. Try again later."),
    "unreachable": ("unreachable", "Could not reach Navidrome at the saved address."),
    "slow": ("timeout", "Navidrome took too long to answer."),
    "cancelled": ("cancelled", "Navidrome check cancelled."),
    "tls": (
        "unreachable",
        "Navidrome's certificate isn't trusted on this computer. Choose Show certificate… to "
        "look at it.",
    ),
    "certificate_changed": (
        "unreachable",
        "Navidrome's certificate changed. Choose Show certificate… to look at the new one.",
    ),
    "certificate_expired": ("unreachable", "Navidrome's certificate has expired."),
    "redirected": (
        "unexpected_response",
        "Navidrome redirected the check. Use its final address in Settings.",
    ),
    "address": (
        "invalid_configuration",
        "An address without HTTPS works for this computer and your home network only.",
    ),
}


def navidrome_sign_in_message(reason: str) -> str | None:
    """Only messages from Check connection's allowlist, never a server reply."""
    if reason in {
        "invalid_configuration",
        "wrong_user",
        "forbidden",
        "rejected",
        "password_rejected",
        "unsupported",
    }:
        return _NAVIDROME_REFUSALS[reason][1]
    return None


_NAVIDROME_SCAN_MESSAGES = {
    "idle": "The scanner is idle.",
    "running": "A scan is running. Wait for it to finish before requesting another scan.",
    "failed": "The last scan failed. Check the scanner in Navidrome.",
}


def test_stored_credential(
    settings: UserSettings,
    provider: CredentialProvider,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    resolver: CredentialResolver | None = None,
    transport: HttpTransport | None = None,
) -> CredentialTestResult:
    """Test the stored credential only when the feature that uses it may go online.

    0.9.10: a lookup's key can be tested while its own switch is off (the person pressed Test);
    the message then says that it is off."""

    beside = ""

    def result(
        status: CredentialTestStatus,
        detail: str | None = None,
        *,
        message: str | None = None,
        certificate_problem: bool = False,
    ) -> CredentialTestResult:
        if detail:
            message = f"OK: the key works (account {detail})."
        return CredentialTestResult(
            provider=provider,
            status=status,
            message=(message or _MESSAGES[status]) + beside,
            certificate_problem=certificate_problem,
        )

    blocked = network_block(settings, provider)
    if blocked is not None:
        return result("network_disabled", message=blocked)
    deadline = time.monotonic() + 9.0

    def cancelled() -> bool:
        return is_cancelled is not None and is_cancelled()

    def finished() -> bool:
        return cancelled() or time.monotonic() >= deadline

    if cancelled():
        return result("cancelled")

    if provider == "navidrome":
        connection = settings.media_server_navidrome
        if not connection.url:
            return result("invalid_configuration", message="Enter the Navidrome address.")
        if not connection.username.strip():
            return result("invalid_configuration", message="Enter the Navidrome username.")

    try:
        reference, origin, base = _target(settings, provider)
    except ValueError:
        return result("invalid_configuration")

    store = resolver if resolver is not None else SecureCredentialResolver()

    def resolve(ref: str | None) -> str | None:
        return store.resolve(ref) if ref and keyring_target(ref) is not None else None

    application_ref = settings.acoustid_credential_ref
    if provider in ("acoustid", "acoustid_user") and application_ref:
        target = keyring_target(application_ref)
        if target is None or target == keyring_target(ACOUSTID_USER_KEY_REFERENCE):
            return result("invalid_configuration")

    password = False
    try:
        secret = (
            resolve_application_key(store, application_ref)
            if provider == "acoustid"
            else resolve(reference)
        )
        if provider == "navidrome" and not secret:
            # 0.8.65 and earlier stored the account's password. It works until a key is stored.
            secret = resolve(navidrome_password_reference(base))
            password = bool(secret)
        app_key = (
            resolve_application_key(store, application_ref) if provider == "acoustid_user" else None
        )
    except CredentialResolutionError:
        return result("store_unavailable")
    if not secret:
        return result(
            "missing_credential",
            message=_NAVIDROME_KEY_SETUP if provider == "navidrome" else None,
        )
    if provider == "acoustid_user" and not app_key:
        return result(
            "missing_credential",
            message="Set an AcoustID application key before testing the user key.",
        )
    if provider == "audd" and not valid_prepaid_credential(secret):
        return result("invalid_configuration")

    limiter_key = _RATE_LIMIT_KEYS.get(provider, provider)
    rate = (
        acoustid_rate(settings)
        if limiter_key == "acoustid"
        else min(settings.provider_requests_per_second, 2.0 if provider == "brave" else 1.0)
    )
    limiter = _shared_rate_limiter(limiter_key, rate)
    try:
        with _COOLDOWN_LOCK:
            if _RETRY_AT.get(limiter_key, 0.0) > time.monotonic():
                return result("rate_limited")
        request = (
            None
            if provider == "navidrome"
            else build_probe(provider, secret, origin, base, app_key, is_cancelled=finished)
        )
        limiter.acquire(is_cancelled=finished)
        if finished():
            return result("cancelled" if cancelled() else "timeout")
        with _COOLDOWN_LOCK:
            if _RETRY_AT.get(limiter_key, 0.0) > time.monotonic():
                return result("rate_limited")
        if request is None:
            status, message, certificate_problem = _check_navidrome_connection(
                settings,
                base,
                secret,
                password=password,
                transport=transport,
                deadline=deadline,
                is_cancelled=finished,
            )
            if status == "rate_limited":
                with _COOLDOWN_LOCK:
                    _RETRY_AT[limiter_key] = max(
                        _RETRY_AT.get(limiter_key, 0.0), time.monotonic() + _retry_delay({})
                    )
            if finished():
                return result("cancelled" if cancelled() else "timeout")
            return result(status, message=message, certificate_problem=certificate_problem)

        sender = (
            transport if transport is not None else open_transport("key_test", None, mirror=origin)
        )
        if provider in _LOOKUP_OF_KEY and (off := SERVICES[_LOOKUP_OF_KEY[provider]].off(settings)):
            beside = f" {off} Only this test was sent."
        response = sender.send(request)
        if response.final_url is not None and response.final_url != request.url:
            return result("unexpected_response")
        status, detail = read_probe(provider, response, secret)
        headers = {name.casefold(): value for name, value in response.headers.items()}
        if status == "rate_limited" or (response.status == 503 and "retry-after" in headers):
            delay = _retry_delay(headers)
            with _COOLDOWN_LOCK:
                _RETRY_AT[limiter_key] = max(
                    _RETRY_AT.get(limiter_key, 0.0), time.monotonic() + delay
                )
        if finished():
            return result("cancelled" if cancelled() else "timeout")
        if status == "rejected" and provider in ("acoustid", "acoustid_user"):
            # 0.8.61: say which AcoustID key was refused and why (error 4 names the usual
            # mix-up, error 6 the API key page), and whether the two stored keys are the same
            # key (compared hashed, in constant time; neither key is ever shown).
            same_keys = (
                acoustid_keys_match(app_key, secret)
                if provider == "acoustid_user"
                else acoustid_stored_keys_match(store, reference)
            )
            return result(
                status,
                message=acoustid_key_test_problem(
                    "user" if provider == "acoustid_user" else "application",
                    acoustid_refusal_code(provider, response),
                    same_keys=same_keys,
                ),
            )
        return result(status, detail)
    except ProviderHttpError as error:
        if error.failure_kind == "cancelled" or finished():
            return result("cancelled" if cancelled() else "timeout")
        cause = error.__cause__
        if (
            isinstance(cause, TimeoutError)
            or (isinstance(cause, URLError) and isinstance(cause.reason, TimeoutError))
            or isinstance(error, ProviderDeadlineError)
        ):
            return result("timeout")
        return result("unreachable")
    except TimeoutError:
        return result("cancelled" if cancelled() else "timeout")
    except OSError:
        return result("cancelled" if cancelled() else "unreachable")
    except ValueError:
        return result("invalid_configuration")


def _check_navidrome_connection(
    settings: UserSettings,
    address: str,
    secret: str,
    *,
    password: bool,
    transport: HttpTransport | None,
    deadline: float,
    is_cancelled: Callable[[], bool],
) -> tuple[CredentialTestStatus, str, bool]:
    trusted = trusted_certificate_for(
        settings.media_server_trusted_certificates, "navidrome", address
    )
    try:
        client = NavidromeClient(
            MediaServerRequester(
                address,
                transport=transport,
                pinned_sha256=None if trusted is None else trusted.sha256,
                pinned_other_name=trusted is not None and trusted.other_name,
            ),
            username=settings.media_server_navidrome.username,
            **({"password": secret} if password else {"api_key": secret}),
        )
        state = client.check_connection(is_cancelled=is_cancelled, deadline=deadline).state
    except MediaServerRequestError as error:
        reason = error.reason
        if password and reason == "rejected":
            reason = "password_rejected"
        certificate = reason == "tls" or reason.startswith("certificate_")
        status, message = _NAVIDROME_REFUSALS.get(
            reason,
            _NAVIDROME_REFUSALS["tls"]
            if certificate
            else ("unexpected_response", "Navidrome returned an unexpected response."),
        )
        return status, message, certificate

    scanner = _NAVIDROME_SCAN_MESSAGES[state]
    if password:
        return (
            "ok",
            f"The stored password works. {scanner} A player key from Players & API keys in "
            "Navidrome is safer: you can revoke it there.",
            False,
        )
    return "ok", f"The player key works for the saved administrator account. {scanner}", False


def network_block(settings: UserSettings, provider: CredentialProvider) -> str | None:
    """Why the feature that uses this key may not go online now, in plain words (None: it may).

    Checked before the credential store is opened. Safe Mode is the desktop's session state, so
    the desktop refuses a test in Safe Mode itself (``SAFE_MODE_OFF``)."""

    if provider in _NETWORK_PRIVACY_PROVIDERS:
        return None if settings.online_lookup_enabled else NETWORK_PRIVACY_OFF
    if provider in _MEDIA_SERVERS:
        label = _MEDIA_SERVERS[provider]
        if getattr(settings, f"media_server_{provider}").enabled:
            return None
        return (
            f"{label} is off, so nothing was sent. Turn on Enabled beside {label} under Media "
            "servers in Settings and save, then test the key."
        )
    if provider in _AI_PROVIDERS:
        used = {settings.ai_research_report_provider, settings.ai_cover_reading_provider}
        return None if settings.assistant_enabled or provider in used else ASSISTANT_OFF
    # Plex's Test & Discover and GitHub's Check for updates have no switch but Safe Mode.
    return None


def _target(
    settings: UserSettings, provider: CredentialProvider
) -> tuple[str | None, LocalMirrorOrigin | None, str]:
    """Use Settings destinations and credential references, never caller-supplied URLs or keys."""
    if provider == "plex":
        endpoint = parse_server_endpoint(settings.plex_server_url, service="Plex")
        return settings.plex_credential_ref, endpoint, endpoint.base_url
    if provider == "openai_compatible":
        base = settings.assistant_endpoint_url
        if not base or endpoint_problem(base) is not None:
            raise ValueError("Invalid OpenAI-compatible endpoint.")
        return ASSISTANT_KEY_REFERENCES[provider], LocalMirrorOrigin.from_url(base), base
    if provider in ("jellyfin", "emby", "navidrome", "lidarr"):
        address = {
            "jellyfin": settings.media_server_jellyfin.url,
            "emby": settings.media_server_emby.url,
            "navidrome": settings.media_server_navidrome.url,
            "lidarr": settings.media_server_lidarr.url,
        }[provider]
        endpoint = parse_server_endpoint(address, service="Media server", allow_base_path=True)
        reference = media_server_credential_reference(provider, address)
        return reference, endpoint, endpoint.base_url
    configured_reference = {
        "acoustid": settings.acoustid_credential_ref,
        "acoustid_user": ACOUSTID_USER_KEY_REFERENCE,
        "discogs": settings.discogs_credential_ref,
        "fanarttv": settings.fanarttv_credential_ref,
        "theaudiodb": settings.theaudiodb_credential_ref,
        "lastfm": settings.lastfm_credential_ref,
        "brave": settings.brave_search_credential_ref,
        "github": settings.github_credential_ref,
        "audd": AUDD_PREPAID_KEY_REFERENCE,
        **ASSISTANT_KEY_REFERENCES,
    }[provider]
    return configured_reference, None, ""


def _retry_delay(headers: dict[str, str]) -> float:
    """Read delta seconds or the HTTP date, bounded to avoid indefinite denial."""
    supplied = headers.get("retry-after")
    if supplied is not None:
        try:
            seconds = float(supplied)
        except ValueError:
            try:
                parsed = parsedate_to_datetime(supplied)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                seconds = parsed.timestamp() - time.time()
            except (ValueError, OverflowError):
                seconds = 60.0
        if math.isfinite(seconds):
            return max(0.0, min(seconds, 86400.0))
    if headers.get("x-ratelimit-remaining") == "0":
        try:
            reset = float(headers.get("x-ratelimit-reset", ""))
        except ValueError:
            pass
        else:
            if math.isfinite(reset):
                return max(0.0, min(reset - time.time(), 86400.0))
    return 60.0
