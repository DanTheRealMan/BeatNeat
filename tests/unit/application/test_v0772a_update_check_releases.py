"""v0.7.72 (part A): the update check's release channels.

Every release of this project since v0.2.0 is published as a GitHub pre-release (v0.7.64 to
v0.7.71 checked: ``prerelease: true``, ``immutable: false``, no assets), so
``/releases/latest`` answers v0.2.0 and 0.7.71's check always said "This installation is
current." The default channel (``prerelease``) reads the release list and reports the newest
non-draft release by version; a pre-release is notify-only (its verified release page, never
an installer). The fakes below answer like GitHub: the list (``request_json_array``) and
``/releases/latest`` (``request_json``, v0.2.0), so the tests fail on 0.7.71's checker.
"""

from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from beatneat.application.update_check import (
    RELEASE_LIST_MAXIMUM_BYTES,
    RELEASE_LIST_URL,
    JsonRequester,
    ReleaseUpdateChecker,
    UpdateCheckError,
)
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
)

_TAG_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"
_DOWNLOAD = "https://github.com/DanTheRealMan/beatneat/releases/download/"


def _listed(
    version: str,
    *,
    prerelease: bool = True,
    draft: bool = False,
    immutable: bool = False,
    installer: bool = False,
    html_url: str | None = None,
) -> dict[str, object]:
    tag = f"v{version}"
    name = f"beatneat-{version}-setup.exe"
    return {
        "tag_name": tag,
        "html_url": html_url if html_url is not None else _TAG_PAGE + tag,
        "draft": draft,
        "prerelease": prerelease,
        "immutable": immutable,
        "assets": (
            [
                {
                    "name": name,
                    "state": "uploaded",
                    "digest": "sha256:" + "b" * 64,
                    "browser_download_url": f"{_DOWNLOAD}{tag}/{name}",
                }
            ]
            if installer
            else []
        ),
    }


# What /releases/latest answered then (the only final release).
_LATEST_FINAL = _listed("0.2.0", prerelease=False)


class GitHubFake:
    """Answers the release list and /releases/latest; records every request."""

    def __init__(
        self,
        listed: list[object],
        *,
        attestations: list[dict[str, object]] | None = None,
    ) -> None:
        self.listed = listed
        self.attestations = attestations if attestations is not None else []
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        if "/attestations/" in request.url:
            return {"attestations": self.attestations}
        return dict(_LATEST_FINAL)

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self.requests.append(request)
        return list(self.listed)


def _check(fake: GitHubFake, *, current: str = "0.7.71", **kwargs: object) -> object:
    checker = ReleaseUpdateChecker(cast(JsonRequester, fake), **kwargs)  # type: ignore[arg-type]
    return checker.check(current_version=current)


def test_the_default_channel_reports_a_newer_prerelease_notify_only() -> None:
    fake = GitHubFake([_listed("0.7.72"), _listed("0.7.71"), _listed("0.7.70")])

    result = ReleaseUpdateChecker(cast(JsonRequester, fake)).check(current_version="0.7.71")

    assert result.status == "prerelease_available"
    assert result.latest_version == "0.7.72"
    assert result.prerelease is True
    assert result.channel == "prerelease"
    assert result.release_url == _TAG_PAGE + "v0.7.72"
    # Notify-only: never an installer, a digest or an attestation for a pre-release.
    assert result.installer_url is None
    assert result.installer_sha256 is None
    assert result.attested is False
    assert "pre-release v0.7.72" in result.summary
    assert "no installer is offered" in result.summary
    # One request: the release list, bounded; no attestation lookup.
    assert [request.url for request in fake.requests] == [RELEASE_LIST_URL]
    assert RELEASE_LIST_URL.endswith("/releases?per_page=20")
    assert fake.requests[0].maximum_response_bytes == RELEASE_LIST_MAXIMUM_BYTES
    assert fake.requests[0].method == "GET" and fake.requests[0].body is None


def test_the_newest_release_by_version_wins_whatever_the_list_order() -> None:
    fake = GitHubFake([_listed("0.7.70"), _listed("0.7.80"), _listed("0.7.9"), _listed("0.7.72")])

    result = _check(fake)

    assert getattr(result, "latest_version", None) == "0.7.80"


def test_drafts_malformed_tags_and_flags_are_never_candidates() -> None:
    draft = _listed("0.9.0", draft=True)
    candidate = _listed("1.0.0")
    candidate["tag_name"] = "v1.0.0-rc1"
    named = _listed("2.0.0")
    named["tag_name"] = "latest"
    loose_flag = _listed("3.0.0")
    loose_flag["prerelease"] = "yes"
    missing_draft = _listed("4.0.0")
    del missing_draft["draft"]
    no_tag = _listed("5.0.0")
    del no_tag["tag_name"]
    fake = GitHubFake(
        [draft, candidate, named, loose_flag, missing_draft, no_tag, "v6.0.0", _listed("0.7.72")]
    )

    result = _check(fake)

    assert getattr(result, "status", None) == "prerelease_available"
    assert getattr(result, "latest_version", None) == "0.7.72"


def test_the_installation_is_current_when_nothing_newer_is_listed() -> None:
    fake = GitHubFake([_listed("0.7.71"), _listed("0.7.70"), _listed("0.2.0", prerelease=False)])

    result = _check(fake)

    assert getattr(result, "status", None) == "current"
    assert getattr(result, "latest_version", None) == "0.7.71"
    assert getattr(result, "release_url", "x") is None
    assert "v0.7.71" in str(getattr(result, "summary", ""))


def test_mixed_case_repository_in_a_prerelease_only_links_to_the_release_page() -> None:
    page = (
        _TAG_PAGE.replace("DanTheRealMan/beatneat", "DanTheRealMan".lower() + "/BeatNeat")
        + "v0.7.72"
    )
    fake = GitHubFake([_listed("0.7.72", html_url=page)])
    result = ReleaseUpdateChecker(fake).check(current_version="0.7.71")
    assert result.status == "prerelease_available" and result.installer_url is None
    assert result.release_url == _TAG_PAGE + "v0.7.72"
    assert len(fake.requests) == 1


@pytest.mark.parametrize("repository", ["DanTheRealMan/beatneat", "DanTheRealMan/BeatNeat"])
def test_a_newer_final_release_gets_the_full_installer_verification(repository: str) -> None:
    final = _listed("0.7.72", prerelease=False, immutable=True, installer=True)
    final["html_url"] = str(final["html_url"]).replace("DanTheRealMan/beatneat", repository)
    asset = cast(list[dict[str, str]], final["assets"])[0]
    asset["browser_download_url"] = asset["browser_download_url"].replace(
        "DanTheRealMan/beatneat", repository
    )
    fake = GitHubFake([final], attestations=[{"repository_id": 1_498_719_732}])

    result = ReleaseUpdateChecker(cast(JsonRequester, fake)).check(current_version="0.7.71")

    assert result.status == "update_available"
    assert result.attested is True
    assert result.installer_sha256 == "b" * 64
    assert result.installer_url == f"{_DOWNLOAD}v0.7.72/beatneat-0.7.72-setup.exe"
    assert result.prerelease is False
    assert len(fake.requests) == 2
    assert "/attestations/sha256:" in fake.requests[1].url


@pytest.mark.parametrize(
    ("release", "attestations", "summary"),
    [
        (
            _listed("0.7.72", prerelease=False, immutable=False, installer=True),
            [{"repository_id": 1_498_719_732}],
            "Release is not immutable and final.",
        ),
        (
            _listed("0.7.72", prerelease=False, immutable=True, installer=False),
            [{"repository_id": 1_498_719_732}],
            "No matching Windows installer exists.",
        ),
        (
            _listed("0.7.72", prerelease=False, immutable=True, installer=True),
            [{"repository_id": 1}],
            "Installer has no matching repository build attestation.",
        ),
    ],
)
def test_an_unverifiable_final_release_offers_no_installer(
    release: dict[str, object], attestations: list[dict[str, object]], summary: str
) -> None:
    fake = GitHubFake([release], attestations=attestations)

    result = ReleaseUpdateChecker(cast(JsonRequester, fake)).check(current_version="0.7.71")

    assert result.status == "untrusted"
    assert result.summary == summary
    assert result.installer_url is None and result.release_url is None


def test_a_release_page_that_is_not_the_projects_is_untrusted_and_not_linked() -> None:
    forged = _listed("0.7.72", html_url="https://example.invalid/mp3-cleaner/v0.7.72")
    tampered = _listed("0.7.73", html_url=_TAG_PAGE + "v0.7.74")

    for release in (forged, tampered):
        result = ReleaseUpdateChecker(cast(JsonRequester, GitHubFake([release]))).check(
            current_version="0.7.71"
        )
        assert result.status == "untrusted"
        assert result.release_url is None
        assert result.installer_url is None


class MissingList:
    def request_json(self, request: HttpRequest) -> dict[str, object]:
        raise AssertionError("the pre-release channel never reads /releases/latest")

    def request_json_array(self, request: HttpRequest) -> list[object]:
        raise ProviderHttpError("Not found.", status=404, retryable=False)


def test_no_release_on_404_or_an_empty_list() -> None:
    missing = ReleaseUpdateChecker(cast(JsonRequester, MissingList())).check()
    empty = ReleaseUpdateChecker(cast(JsonRequester, GitHubFake([]))).check()

    assert missing.status == empty.status == "no_release"
    assert missing.channel == empty.channel == "prerelease"
    # GitHub answers 404 to an anonymous client for a private repository too;
    # part C names the cause and the GitHub token.
    assert "the repository may be private" in missing.summary
    assert "add a GitHub token" in missing.summary
    assert empty.summary == "No published release is available yet."


def test_a_list_longer_than_requested_is_malformed() -> None:
    fake = GitHubFake([_listed(f"0.7.{index}") for index in range(101)])

    with pytest.raises(ProviderResponseError, match="longer than requested"):
        _check(fake)


def test_other_failures_are_reported_as_unavailable() -> None:
    # 0.8.34 (part SC): a named UpdateCheckError, no longer the bare provider error (HTTP 500).
    class Unavailable(MissingList):
        def request_json_array(self, request: HttpRequest) -> list[object]:
            raise ProviderHttpError("Unavailable.", status=503, retryable=True)

    with pytest.raises(UpdateCheckError) as raised:
        ReleaseUpdateChecker(cast(JsonRequester, Unavailable())).check()
    assert raised.value.kind == "unavailable"
    assert isinstance(raised.value.__cause__, ProviderHttpError)


def test_the_final_channel_is_0771s_check_and_never_reads_the_list() -> None:
    class LatestOnly:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def request_json(self, request: HttpRequest) -> dict[str, object]:
            self.urls.append(request.url)
            return dict(_LATEST_FINAL)

        def request_json_array(self, request: HttpRequest) -> list[object]:
            raise AssertionError("the final channel reads /releases/latest only")

    fake = LatestOnly()
    result = ReleaseUpdateChecker(cast(JsonRequester, fake), releases="final").check()

    assert result.status == "current"
    assert result.channel == "final"
    assert fake.urls == ["https://api.github.com/repos/DanTheRealMan/beatneat/releases/latest"]


def test_the_channel_is_validated() -> None:
    with pytest.raises(ValueError, match="prerelease or final"):
        ReleaseUpdateChecker(cast(JsonRequester, GitHubFake([])), releases="beta")  # type: ignore[arg-type]


def test_the_cancellation_reaches_the_request() -> None:
    fake = GitHubFake([_listed("0.7.72")])

    def cancelled() -> bool:
        return False

    ReleaseUpdateChecker(cast(JsonRequester, fake)).check(is_cancelled=cancelled)

    assert fake.requests[0].is_cancelled is cancelled


# --- the JSON client's array answers (GitHub's release list is an array) --------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Transport:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status
        self.requests: list[HttpRequest] = []

    def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        return HttpResponse(self.status, {}, self.body, final_url=request.url)


def _client(transport: _Transport) -> JsonHttpClient:
    clock = _Clock()
    return JsonHttpClient(
        transport=transport,
        rate_limiter=RateLimiter(requests_per_second=100, clock=clock),
        clock=clock,
    )


def _array_request() -> HttpRequest:
    return HttpRequest(
        method="GET",
        url=RELEASE_LIST_URL,
        headers={},
        body=None,
        timeout=5,
        maximum_response_bytes=RELEASE_LIST_MAXIMUM_BYTES,
    )


def test_the_json_client_returns_an_array_and_refuses_anything_else() -> None:
    assert _client(_Transport(b'[{"tag_name":"v0.7.72"}]')).request_json_array(
        _array_request()
    ) == [{"tag_name": "v0.7.72"}]
    with pytest.raises(ProviderResponseError, match="must be an array"):
        _client(_Transport(b'{"tag_name":"v0.7.72"}')).request_json_array(_array_request())
    with pytest.raises(ProviderResponseError, match="invalid JSON"):
        _client(_Transport(b"[not json")).request_json_array(_array_request())
    # An object request still refuses an array.
    with pytest.raises(ProviderResponseError, match="must be an object"):
        _client(_Transport(b"[]")).request_json(_array_request())
    with pytest.raises(ProviderHttpError):
        _client(_Transport(b"", status=404)).request_json_array(_array_request())
    with pytest.raises(ValueError, match="HTTPS"):
        _client(_Transport(b"[]")).request_json_array(
            replace(_array_request(), url="http://api.github.com/repos")
        )
