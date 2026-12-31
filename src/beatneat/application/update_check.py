"""Read-only update discovery for attested GitHub release installers.

0.7.72: two release channels (setting ``update_check_releases``). ``final`` is 0.7.71's check:
GitHub's ``/releases/latest``, which names only the newest *final* release. ``prerelease`` (the
default) reads the newest releases (``/releases?per_page=20``) and reports the newest
non-draft one by version. Either way the security rule is unchanged: an installer is offered
only for an immutable, final, digest-bound, attested release with the exact asset name; a newer
pre-release is announced with its verified release page only (notify-only). Nothing is ever
downloaded or installed, and no library data is sent: the requests carry only the
application's version in the User-Agent.

0.7.72 part C: an anonymous check works for a public repository but shares GitHub's low
unauthenticated rate limit, and it sees no release of a private repository (or a private fork):
GitHub answers an anonymous client 404 there. An optional GitHub token (setting
``github_credential_ref``, a keyring reference like the Discogs token's; the token itself lives
in the Windows Credential Manager) raises the rate limit and lets a check see the releases the
token may read. It is resolved by :func:`resolve_github_token`, the one resolver
path of every check (the desktop's scheduled and explicit checks, the API server's scheduler,
``system.update_check`` and ``beatneat update-check``), and sent as ``Authorization: Bearer``
on the requests to ``api.github.com`` only (:func:`is_github_api_url`): never to another host,
never on a redirect (the transport refuses every redirect, and the client accepts a response
only from the URL it asked). A refused token (401/403), a rate limit and a token that cannot be
read are failures that name their cause (:class:`UpdateCheckError`); the token never appears
in a result, a failure text, the shared state or a log.

0.8.34 (part SC): any other failed GitHub request (no network, a GitHub outage, a redirect the
transport refuses because the repository moved or is not public yet, another HTTP error) is
``UpdateCheckError`` kind ``unavailable`` with a sentence that names it, not a bare
``ProviderHttpError``: the HTTP API answered such a check with HTTP 500 and MCP with an error
without words; every interface now reports the check as unavailable (HTTP 503
``update_check_unavailable``). A cancelled check still raises ``ProviderHttpError``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Final, Literal, Protocol
from urllib.parse import urlsplit

from beatneat import __version__
from beatneat.github_release import (
    DOWNLOAD_PREFIX,
    REPOSITORY,
    has_repository_attestation,
    matches_release_url,
)
from beatneat.github_release import RELEASE_PAGE_PREFIX as RELEASE_PAGE_PREFIX
from beatneat.github_release import REPOSITORY_ID as _REPOSITORY_ID
from beatneat.providers.credentials import (
    CredentialResolutionError,
    CredentialResolver,
    SecureCredentialResolver,
)
from beatneat.providers.http import (
    HttpRequest,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
    RetryPolicy,
)
from beatneat.providers.outgoing import open_transport

type UpdateReleaseChannel = Literal["prerelease", "final"]
# 0.7.72 part C: resolves the GitHub token at check time (None: an anonymous check).
type GitHubTokenSource = Callable[[], str | None]

RELEASE_CHANNELS: Final[tuple[UpdateReleaseChannel, ...]] = ("prerelease", "final")
_REPOSITORY_URL = f"https://api.github.com/repos/{REPOSITORY}"
_LATEST_RELEASE_URL = f"{_REPOSITORY_URL}/releases/latest"
# 0.7.72: the newest releases, pre-releases included (GitHub lists them newest first).
RELEASE_LIST_PAGE_SIZE: Final = 20
RELEASE_LIST_URL: Final = f"{_REPOSITORY_URL}/releases?per_page={RELEASE_LIST_PAGE_SIZE}"
_VERSION_PATTERN = re.compile(r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_USER_AGENT = f"BeatNeat/{__version__} update-check"
# Response bounds: one release document, the release list (20 releases with their notes; about
# 180 KB when measured) and an attestation document.
LATEST_RELEASE_MAXIMUM_BYTES: Final = 256_000
RELEASE_LIST_MAXIMUM_BYTES: Final = 1_500_000
_ATTESTATIONS_MAXIMUM_BYTES: Final = 512_000
_MAXIMUM_LISTED_RELEASES: Final = 100
INSTALLER_URL_PREFIX: Final = DOWNLOAD_PREFIX
# Statuses a completed check reports. ``prerelease_available`` (0.7.72) is notify-only.
UPDATE_STATUSES: Final = frozenset(
    {"current", "no_release", "update_available", "prerelease_available", "untrusted"}
)
# The statuses that name a newer version with a verified release page.
NEWER_RELEASE_STATUSES: Final = frozenset({"update_available", "prerelease_available"})
# 0.7.72 part C: the only host a GitHub token is ever sent to, the reference the desktop's
# Store Token fills in, and where the token is stored and replaced.
GITHUB_API_HOST: Final = "api.github.com"
GITHUB_CREDENTIAL_REFERENCE: Final = "keyring:beatneat/github"
GITHUB_TOKEN_SETTING_PATH: Final = "Settings > Updates and diagnostics > Updates > GitHub token"
# GitHub's token formats (classic 40-hex, ghp_/gho_/ghu_/ghs_/ghr_, github_pat_) use only these
# characters; anything else is refused before it could reach a header.
_GITHUB_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_]{20,255}$")
# The causes of a check that could not complete, named for the user (UpdateCheckError): the
# GitHub token or GitHub's rate limit (0.7.72 part C), or GitHub unavailable (0.8.34).
UPDATE_CHECK_ERROR_KINDS: Final = frozenset(
    {
        "token_refused",
        "rate_limited",
        "credential_unavailable",
        "credential_missing",
        "token_invalid",
        "unavailable",
    }
)
# The HTTP status a transport answers each with: GitHub refused the token or the rate (502);
# the token cannot be read on this computer, or GitHub cannot be reached (503).
_GATEWAY_KINDS: Final = frozenset({"token_refused", "rate_limited"})


class UpdateCheckError(RuntimeError):
    """A check that could not complete for a cause it names (0.7.72, part C).

    ``kind`` is one of :data:`UPDATE_CHECK_ERROR_KINDS`; the message is a fixed, user-facing
    sentence that names the cause and never contains the token, a header or a response body.
    """

    def __init__(self, kind: str, message: str) -> None:
        if kind not in UPDATE_CHECK_ERROR_KINDS:
            raise ValueError(f"Unknown update check failure: {kind}")
        super().__init__(message)
        self.kind = kind

    @property
    def http_status(self) -> int:
        """502 for GitHub's refusal (the token, the rate limit), 503 otherwise (0.8.34)."""

        return 502 if self.kind in _GATEWAY_KINDS else 503

    def document(self) -> dict[str, str]:
        """What the HTTP API and MCP report (0.8.34): ``update_check_<kind>`` and the sentence."""

        return {"error": f"update_check_{self.kind}", "message": str(self)}


def is_github_token(value: str) -> bool:
    """Whether ``value`` has a GitHub token's form (the desktop checks before storing it)."""

    return _GITHUB_TOKEN_PATTERN.fullmatch(value.strip()) is not None


def is_github_api_url(url: str) -> bool:
    """Whether ``url`` is an HTTPS URL of exactly ``api.github.com`` (no user, no port)."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.netloc == GITHUB_API_HOST


def resolve_github_token(
    reference: str | None, resolver: CredentialResolver | None = None
) -> str | None:
    """The GitHub token behind ``reference`` (setting ``github_credential_ref``); None without one.

    The one resolver path of every update check. ``resolver`` defaults to the operating
    system's credential store (``SecureCredentialResolver``: Windows Credential Manager through
    ``keyring``). A reference that cannot be honoured raises :class:`UpdateCheckError` naming the
    cause (the store is unavailable, no token is stored, the value is not a GitHub token): a
    configured token is never silently replaced by an anonymous check.
    """

    if reference is None or not reference.strip():
        return None
    active = resolver if resolver is not None else SecureCredentialResolver()
    try:
        value = active.resolve(reference.strip())
    except CredentialResolutionError as error:
        raise UpdateCheckError(
            "credential_unavailable",
            "The GitHub token could not be read: the Windows credential store is unavailable. "
            "The check is tried again later.",
        ) from error
    if value is None or not value.strip():
        raise UpdateCheckError(
            "credential_missing",
            "No GitHub token is stored for the configured reference: store the token again, or "
            f"remove the reference ({GITHUB_TOKEN_SETTING_PATH}).",
        )
    token = value.strip()
    if _GITHUB_TOKEN_PATTERN.fullmatch(token) is None:
        raise UpdateCheckError(
            "token_invalid",
            "The stored GitHub token is not a GitHub token (20-255 letters, digits and "
            f"underscores); store it again ({GITHUB_TOKEN_SETTING_PATH}).",
        )
    return token


def github_token_source(
    reference: str | None, resolver: CredentialResolver | None = None
) -> GitHubTokenSource | None:
    """What a checker resolves at check time (None: no reference, an anonymous check)."""

    if reference is None or not reference.strip():
        return None
    return partial(resolve_github_token, reference, resolver)


class JsonRequester(Protocol):
    def request_json(self, request: HttpRequest) -> dict[str, object]: ...

    def request_json_array(self, request: HttpRequest) -> list[object]: ...


@dataclass(frozen=True, slots=True)
class UpdateCheckResult:
    status: str
    current_version: str
    latest_version: str | None = None
    release_url: str | None = None
    installer_url: str | None = None
    installer_sha256: str | None = None
    attested: bool = False
    summary: str = ""
    # 0.7.72: whether the newest release is a GitHub pre-release, and the channel checked.
    prerelease: bool = False
    channel: str = "final"
    # 0.7.72 part C: whether the check sent the GitHub token (never the token itself).
    authenticated: bool = False


class ReleaseUpdateChecker:
    """Offer only immutable releases with a GitHub digest and repository attestation.

    ``releases`` is the channel (setting ``update_check_releases``): ``prerelease`` reports the
    newest non-draft release by version, a pre-release as notify-only; ``final`` is 0.7.71's
    ``/releases/latest`` check. ``github_token`` (0.7.72 part C, :func:`github_token_source`)
    is resolved when :meth:`check` runs; its token goes only to ``api.github.com``.
    """

    def __init__(
        self,
        requester: JsonRequester | None = None,
        *,
        releases: UpdateReleaseChannel = "prerelease",
        github_token: GitHubTokenSource | None = None,
    ) -> None:
        if releases not in RELEASE_CHANNELS:
            raise ValueError("The update check's release channel is prerelease or final.")
        self.releases: UpdateReleaseChannel = releases
        self._github_token = github_token
        # No redirect policy: the transport refuses every redirect (so a token is never sent
        # on), and the client accepts an answer only from the exact URL it asked.
        self._requester = requester or JsonHttpClient(
            transport=open_transport(
                "updates", None, maximum_body_bytes=RELEASE_LIST_MAXIMUM_BYTES
            ),
            rate_limiter=RateLimiter(requests_per_second=1.0),
            retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.25),
        )

    @property
    def authenticated(self) -> bool:
        """Whether a GitHub token is configured for this checker (it is resolved at check)."""

        return self._github_token is not None

    def check(
        self,
        *,
        current_version: str = __version__,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> UpdateCheckResult:
        current = _parse_version(current_version)
        # Resolved here, on the checking thread; a token that cannot be read is a failure that
        # names its cause (UpdateCheckError), never an anonymous check in its place.
        token = None if self._github_token is None else self._github_token()
        authenticated = token is not None
        try:
            if self.releases == "prerelease":
                result = self._check_release_list(current, current_version, is_cancelled, token)
            else:
                result = self._check_latest(current, current_version, is_cancelled, token)
        except ProviderHttpError as error:
            refusal = _refusal(error, authenticated=authenticated)
            if refusal is None:
                if error.failure_kind == "cancelled":
                    raise
                # 0.8.34 (part SC): unavailable, never a bare provider error (an HTTP 500).
                refusal = _unavailable(error)
            raise refusal from error
        return replace(result, authenticated=authenticated)

    def _check_latest(
        self,
        current: tuple[int, int, int],
        current_version: str,
        is_cancelled: Callable[[], bool] | None,
        token: str | None,
    ) -> UpdateCheckResult:
        try:
            release = self._requester.request_json(
                _request(_LATEST_RELEASE_URL, LATEST_RELEASE_MAXIMUM_BYTES, is_cancelled, token)
            )
        except ProviderHttpError as error:
            if error.status == 404:
                return _no_release(
                    current_version, "final", not_visible=True, authenticated=token is not None
                )
            raise
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            raise ValueError("The release response did not contain a valid version tag.")
        latest = _parse_version(tag)
        latest_text = _version_text(latest)
        if latest <= current:
            return UpdateCheckResult(
                status="current",
                current_version=current_version,
                latest_version=latest_text,
                summary="This installation is current.",
                channel="final",
            )
        release_url = release.get("html_url")
        if (
            release.get("draft") is not False
            or release.get("prerelease") is not False
            or release.get("immutable") is not True
            or not matches_release_url(release_url, RELEASE_PAGE_PREFIX + tag)
        ):
            return _untrusted(
                current_version, latest_text, "Release is not immutable and final.", "final"
            )
        return self._verified_installer(release, tag, latest_text, current_version, "final", token)

    def _check_release_list(
        self,
        current: tuple[int, int, int],
        current_version: str,
        is_cancelled: Callable[[], bool] | None,
        token: str | None,
    ) -> UpdateCheckResult:
        try:
            listed = self._requester.request_json_array(
                _request(RELEASE_LIST_URL, RELEASE_LIST_MAXIMUM_BYTES, is_cancelled, token)
            )
        except ProviderHttpError as error:
            if error.status == 404:
                return _no_release(
                    current_version,
                    "prerelease",
                    not_visible=True,
                    authenticated=token is not None,
                )
            raise
        if len(listed) > _MAXIMUM_LISTED_RELEASES:
            raise ProviderResponseError("The release list is longer than requested.")
        newest: tuple[tuple[int, int, int], str, dict[str, object]] | None = None
        for item in listed:
            # Strict: a draft, a release without boolean flags or a tag that is not a stable
            # x.y.z version is never a candidate (never parsed loosely).
            if not isinstance(item, dict) or item.get("draft") is not False:
                continue
            tag = item.get("tag_name")
            if not isinstance(tag, str) or not isinstance(item.get("prerelease"), bool):
                continue
            try:
                version = _parse_version(tag)
            except ValueError:
                continue
            if newest is None or version > newest[0]:
                newest = (version, tag, item)
        if newest is None:
            return _no_release(current_version, "prerelease", authenticated=token is not None)
        latest, tag, release = newest
        latest_text = _version_text(latest)
        is_prerelease = release.get("prerelease") is True
        if latest <= current:
            return UpdateCheckResult(
                status="current",
                current_version=current_version,
                latest_version=latest_text,
                summary=(
                    "This installation is current (the newest release, pre-releases included, "
                    f"is v{latest_text})."
                ),
                prerelease=is_prerelease,
                channel="prerelease",
            )
        release_url = RELEASE_PAGE_PREFIX + tag
        if not matches_release_url(release.get("html_url"), release_url):
            return _untrusted(
                current_version,
                latest_text,
                "The release page link is not the project's verified release page.",
                "prerelease",
                prerelease=is_prerelease,
            )
        if is_prerelease:
            return UpdateCheckResult(
                status="prerelease_available",
                current_version=current_version,
                latest_version=latest_text,
                release_url=release_url,
                summary=(
                    f"A newer pre-release v{latest_text} is available. Pre-releases are "
                    "announced only: open the release page to read it; no installer is offered "
                    "(an installer is offered only for an immutable, final, digest-bound, "
                    "attested release)."
                ),
                prerelease=True,
                channel="prerelease",
            )
        if release.get("immutable") is not True:
            return _untrusted(
                current_version, latest_text, "Release is not immutable and final.", "prerelease"
            )
        return self._verified_installer(
            release, tag, latest_text, current_version, "prerelease", token
        )

    def _verified_installer(
        self,
        release: dict[str, object],
        tag: str,
        latest_text: str,
        current_version: str,
        channel: UpdateReleaseChannel,
        token: str | None,
    ) -> UpdateCheckResult:
        """The installer of a final, immutable release: exact asset, digest, attestation."""

        asset_name = f"beatneat-{latest_text}-setup.exe"
        asset = _find_asset(release.get("assets"), asset_name)
        if asset is None:
            return _untrusted(
                current_version, latest_text, "No matching Windows installer exists.", channel
            )
        digest = asset.get("digest")
        # Keep the canonical form that the scheduled check revalidates on every state read.
        installer_url = f"{INSTALLER_URL_PREFIX}{tag}/{asset_name}"
        if (
            asset.get("state") != "uploaded"
            or not isinstance(digest, str)
            or _SHA256_PATTERN.fullmatch(digest) is None
            or not matches_release_url(asset.get("browser_download_url"), installer_url)
        ):
            return _untrusted(
                current_version, latest_text, "Installer integrity metadata is invalid.", channel
            )
        attestations_url = "https://api.github.com/users/DanTheRealMan/attestations/" + digest
        # The token goes with it only because this is api.github.com too (_request decides).
        attestation_document = self._requester.request_json(
            _request(attestations_url, _ATTESTATIONS_MAXIMUM_BYTES, None, token)
        )
        attestations = attestation_document.get("attestations")
        if not has_repository_attestation(attestations, _REPOSITORY_ID):
            return _untrusted(
                current_version,
                latest_text,
                "Installer has no matching repository build attestation.",
                channel,
            )
        return UpdateCheckResult(
            status="update_available",
            current_version=current_version,
            latest_version=latest_text,
            release_url=RELEASE_PAGE_PREFIX + tag,
            installer_url=installer_url,
            installer_sha256=digest.removeprefix("sha256:"),
            attested=True,
            summary="An immutable, digest-bound, attested Windows release is available.",
            channel=channel,
        )


def parse_release_version(value: str) -> tuple[int, int, int]:
    """A stable ``x.y.z`` (or ``vx.y.z``) version; anything else raises ``ValueError``."""

    return _parse_version(value)


def _request(
    url: str,
    maximum_bytes: int,
    is_cancelled: Callable[[], bool] | None,
    token: str | None = None,
) -> HttpRequest:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": _USER_AGENT,
        "X-GitHub-Api-Version": "2026-03-10",
    }
    # 0.7.72 part C: the GitHub token, to api.github.com only (an exact HTTPS host match).
    if token is not None and is_github_api_url(url):
        headers["Authorization"] = f"Bearer {token}"
    return HttpRequest(
        method="GET",
        url=url,
        headers=headers,
        body=None,
        timeout=10.0,
        maximum_response_bytes=maximum_bytes,
        is_cancelled=is_cancelled,
    )


def _parse_version(value: str) -> tuple[int, int, int]:
    match = _VERSION_PATTERN.fullmatch(value)
    if match is None:
        raise ValueError("Release version must use stable semantic x.y.z form.")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def _version_text(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def _find_asset(value: object, name: str) -> dict[str, object] | None:
    if not isinstance(value, list) or len(value) > 100:
        return None
    matches = [item for item in value if isinstance(item, dict) and item.get("name") == name]
    return matches[0] if len(matches) == 1 else None


def _no_release(
    current: str,
    channel: UpdateReleaseChannel,
    *,
    not_visible: bool = False,
    authenticated: bool = False,
) -> UpdateCheckResult:
    # 0.7.72: GitHub answers 404 for a repository it does not show to the client (a private
    # repository to an anonymous client, or to a token without access to it) as well as for
    # one without releases. Part C: the summary says which applies and what to do.
    if not_visible and not authenticated:
        summary = NOT_VISIBLE_ANONYMOUS_SUMMARY
    elif not_visible:
        summary = NOT_VISIBLE_AUTHENTICATED_SUMMARY
    elif authenticated:
        summary = "No published release is available yet (checked with the GitHub token)."
    else:
        summary = "No published release is available yet."
    return UpdateCheckResult(
        status="no_release",
        current_version=current,
        summary=summary,
        channel=channel,
    )


# 0.7.72 part C: the two 404 answers (a check with or without the GitHub token).
NOT_VISIBLE_ANONYMOUS_SUMMARY: Final = (
    "No release is visible on GitHub: the repository may be private (or no release is published "
    f"yet); add a GitHub token to check it ({GITHUB_TOKEN_SETTING_PATH}: a fine-grained, "
    "read-only token for DanTheRealMan/beatneat)."
)
NOT_VISIBLE_AUTHENTICATED_SUMMARY: Final = (
    "GitHub answered not found although the GitHub token was sent: the token does not grant "
    "access to DanTheRealMan/beatneat (repository access, Contents: read-only), or no "
    f"release is published yet; check the token ({GITHUB_TOKEN_SETTING_PATH})."
)


def _refusal(error: ProviderHttpError, *, authenticated: bool) -> UpdateCheckError | None:
    """The cause a user can act on of a failed GitHub request, or None (0.7.72, part C).

    A rate limit (HTTP 429, or a 403 GitHub marks as one) is told apart from a refused token
    (HTTP 401/403 while the token was sent); for every other failure :meth:`check` reports the
    check as unavailable (0.8.34, :func:`_unavailable`).
    """

    if error.rate_limited or error.status == 429:
        return UpdateCheckError(
            "rate_limited",
            f"GitHub's API rate limit was reached (HTTP {error.status}); the check is tried "
            "again later" + ("." if authenticated else " (a GitHub token raises the limit)."),
        )
    if authenticated and error.status in {401, 403}:
        return UpdateCheckError(
            "token_refused",
            f"The GitHub token was refused (HTTP {error.status}): it is invalid, expired or "
            "revoked, or lacks read access to DanTheRealMan/beatneat's releases (Contents: "
            f"read-only); replace it ({GITHUB_TOKEN_SETTING_PATH}).",
        )
    return None


def _unavailable(error: ProviderHttpError) -> UpdateCheckError:
    """0.8.34 (part SC): a failed GitHub request that is not a refusal, as ``unavailable`` with
    a sentence naming what failed (never a URL, header or response body)."""

    status = error.status
    if error.failure_kind == "circuit_breaker":
        cause = "GitHub's API is paused after repeated failures"
    elif status is None:
        cause = (
            "GitHub could not be reached (no network connection, GitHub did not answer, or the "
            "request was refused before it was sent)"
        )
    elif 300 <= status < 400:
        cause = (
            f"GitHub answered with a redirect (HTTP {status}), which update checks never "
            "follow: the repository moved or is not public yet"
        )
    elif status >= 500:
        cause = f"GitHub answered HTTP {status}: GitHub is unavailable for now"
    else:
        cause = (
            f"GitHub answered HTTP {status}: the repository cannot be read (it may not be "
            "public yet)"
        )
    return UpdateCheckError("unavailable", f"{cause}; the check is tried again later.")


def _untrusted(
    current: str,
    latest: str,
    summary: str,
    channel: UpdateReleaseChannel,
    *,
    prerelease: bool = False,
) -> UpdateCheckResult:
    return UpdateCheckResult(
        status="untrusted",
        current_version=current,
        latest_version=latest,
        summary=summary,
        prerelease=prerelease,
        channel=channel,
    )
