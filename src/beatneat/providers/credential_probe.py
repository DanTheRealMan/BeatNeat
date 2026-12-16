"""One bounded, authenticated, read-only request to a configured credential's service."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from urllib.parse import quote, urlencode

from beatneat.domain.ai_models import GEMINI_BASE, OPENAI_BASE, XAI_BASE
from beatneat.domain.credential_test import CredentialProvider, CredentialTestStatus
from beatneat.providers.acoustid import (
    ACOUSTID_KEY_ERROR_CODES,
    ACOUSTID_QUOTA_ERROR_CODES,
    ACOUSTID_SERVICE_ERROR_CODES,
)
from beatneat.providers.assistant_clients import ANTHROPIC_VERSION
from beatneat.providers.http import HttpRequest, HttpResponse, LocalMirrorOrigin

_ARTIST_ID = "6d7b7cd4-254b-4c25-83f6-dd20f98ceacd"


def build_probe(
    provider: CredentialProvider,
    secret: str,
    origin: LocalMirrorOrigin | None,
    base: str,
    app_key: str | None,
    *,
    is_cancelled: Callable[[], bool],
) -> HttpRequest:
    """Build a fixed lookup, account check or model list, with no user library data."""
    headers = {
        "Accept": "application/json",
        "Cache-Control": "no-cache",
        "User-Agent": "BeatNeat",
    }
    match provider:
        case "acoustid":
            url = "https://api.acoustid.org/v2/submission_status?id=123456789"
            headers["Acoustid-App-Key"] = secret
        case "acoustid_user":
            url = "https://api.acoustid.org/v2/user/link_status"
            headers["Acoustid-App-Key"] = app_key or ""
            headers["Acoustid-User-Key"] = secret
        case "discogs":
            url = "https://api.discogs.com/oauth/identity"
            headers["Authorization"] = f"Discogs token={secret}"
        case "fanarttv":
            url = "https://webservice.fanart.tv/v3.2/music/f4a31f0a-51dd-4fa7-986d-3095c40c5ed9"
            headers["api-key"] = secret
        case "theaudiodb":
            # This version accepts both free and premium keys. Reject path separators and dots.
            if re.fullmatch(r"[A-Za-z0-9_-]+", secret) is None:
                raise ValueError("Invalid credential format.")
            key = quote(secret, safe="")
            url = f"https://www.theaudiodb.com/api/v1/json/{key}/artist-mb.php?i={_ARTIST_ID}"
        case "lastfm":
            url = "https://ws.audioscrobbler.com/2.0/?" + urlencode(
                {"method": "chart.getTopTags", "api_key": secret, "limit": 1, "format": "json"}
            )
        case "brave":
            url = "https://api.search.brave.com/res/v1/images/search?q=music&count=1"
            headers["X-Subscription-Token"] = secret
        case "github":
            url = "https://api.github.com/user"
            headers["Authorization"] = f"Bearer {secret}"
            headers["Accept"] = "application/vnd.github+json"
        case "audd":
            url = "https://dashboard-api.audd.io/agent/balance"
            headers["Authorization"] = f"Bearer {secret}"
        case "plex":
            url = f"{base}/library/sections"
            headers["X-Plex-Token"] = secret
        case "jellyfin":
            url = f"{base}/System/Info"
            headers["Authorization"] = f'MediaBrowser Token="{quote(secret, safe="")}"'
        case "emby":
            url = f"{base}/System/Info"
            headers["X-Emby-Token"] = secret
        case "navidrome":
            # Connection checks use the same discovery and API-key protocol as scoped scans.
            raise ValueError("Use the shared Navidrome connection check.")
        case "lidarr":
            url = f"{base}/api/v1/system/status"
            headers["X-Api-Key"] = secret
        case "claude":
            url = "https://api.anthropic.com/v1/models?limit=1"
            headers.update({"x-api-key": secret, "anthropic-version": ANTHROPIC_VERSION})
        case "gemini":
            url = f"{GEMINI_BASE}/models?pageSize=1"
            headers["x-goog-api-key"] = secret
        case "openai" | "openai_compatible" | "xai":
            endpoint = (
                OPENAI_BASE if provider == "openai" else XAI_BASE if provider == "xai" else base
            )
            url = f"{endpoint}/models"
            headers["Authorization"] = f"Bearer {secret}"
    if origin is not None and not origin.matches(url):
        raise ValueError("Invalid credential test destination.")
    if any(not value.isascii() or not value.isprintable() for value in headers.values()):
        raise ValueError("Invalid credential format.")
    return HttpRequest(
        "GET",
        url,
        headers,
        body=None,
        timeout=4.0,
        maximum_response_bytes=1_000_000,
        is_cancelled=is_cancelled,
        deadline_seconds=7.0,
    )


def read_probe(
    provider: CredentialProvider,
    response: HttpResponse,
    secret: str,
) -> tuple[CredentialTestStatus, str | None]:
    """Recognize documented results and ignore every raw error message.

    0.8.61: an AcoustID refusal's own code (4, 6, 17) is read by ``acoustid_refusal_code`` from
    the same answer, so the key Test can say which key AcoustID refused and why."""
    headers = {name.casefold(): value for name, value in response.headers.items()}
    if response.status == 429 or (
        response.status == 403
        and ("retry-after" in headers or headers.get("x-ratelimit-remaining") == "0")
    ):
        return "rate_limited", None
    if response.status == 401 or (provider == "theaudiodb" and response.status == 404):
        return "rejected", None
    if response.status == 403:
        return "forbidden", None
    if response.status in {408, 504}:
        return "timeout", None
    if response.status >= 500:
        return "unreachable", None
    if response.status != 200:
        return "unexpected_response", None
    try:
        payload = json.loads(response.body)
    except (ValueError, RecursionError):
        return "unexpected_response", None
    if not isinstance(payload, dict):
        return "unexpected_response", None

    match provider:
        case "acoustid" | "acoustid_user":
            if payload.get("status") == "error":
                error = payload.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                if type(code) is int:
                    if code in ACOUSTID_KEY_ERROR_CODES:
                        return "rejected", None
                    if code in ACOUSTID_QUOTA_ERROR_CODES:
                        return "rate_limited", None
                    if code in ACOUSTID_SERVICE_ERROR_CODES:
                        return "unreachable", None
            if payload.get("status") == "ok":
                if provider == "acoustid" and isinstance(payload.get("submissions"), list):
                    return "ok", None
                credential = payload.get("key")
                state = credential.get("state") if isinstance(credential, dict) else None
                if state == "approved":
                    return "ok", None
                if state in ("pending", "expired"):
                    return state, None
                if state in ("unknown", "revoked", "declined"):
                    return "rejected", None
        case "discogs" | "github":
            name = payload.get("username" if provider == "discogs" else "login")
            if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,38}", name):
                # A hostile endpoint could echo the secret in a normally harmless field.
                if secret.casefold() in name.casefold() or name.casefold() in secret.casefold():
                    return "ok", None
                return "ok", name
        case "fanarttv":
            if payload.get("status") == "error":
                return "rejected", None
            if isinstance(payload.get("name"), str):
                return "ok", None
        case "theaudiodb":
            if isinstance(payload.get("artists"), list):
                return "ok", None
        case "lastfm":
            code = payload.get("error")
            if code in (9, 10, 26):
                return "rejected", None
            if code == 4:
                return "forbidden", None
            if code == 29:
                return "rate_limited", None
            if isinstance(payload.get("tags"), dict):
                return "ok", None
        case "brave":
            if payload.get("type") == "images" and isinstance(payload.get("results"), list):
                return "ok", None
        case "audd":
            # The authenticated balance route reports failures as non-200 problem documents.
            if payload and not any(field in payload for field in ("error", "detail", "type")):
                return "ok", None
        case "plex":
            if isinstance(payload.get("MediaContainer"), dict):
                return "ok", None
        case "jellyfin" | "emby":
            if isinstance(payload.get("Version"), str) and isinstance(payload.get("Id"), str):
                return "ok", None
        case "lidarr":
            if isinstance(payload.get("version"), str):
                return "ok", None
        case "claude" | "openai" | "xai":
            if isinstance(payload.get("data"), list):
                return "ok", None
        case "openai_compatible":
            # This is a user-configured endpoint and the model list may allow anonymous access.
            if isinstance(payload.get("data"), list):
                return "reachable", None
        case "gemini":
            if isinstance(payload.get("models"), list):
                return "ok", None
    return "unexpected_response", None


def acoustid_refusal_code(provider: CredentialProvider, response: HttpResponse) -> int | None:
    """AcoustID's error code for a refused key (0.8.61): 4 (invalid API key, the application
    API key), 6 (invalid user API key) or 17 (unknown application), from the answer
    ``read_probe`` read as rejected. None for another provider, another answer, or a refusal
    without a code (a revoked or unknown user key). Only the number leaves this function."""

    if provider not in ("acoustid", "acoustid_user") or response.status != 200:
        return None
    try:
        payload = json.loads(response.body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("status") != "error":
        return None
    error = payload.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return code if type(code) is int and code in ACOUSTID_KEY_ERROR_CODES else None
