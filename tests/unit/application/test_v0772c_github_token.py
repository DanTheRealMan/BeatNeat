"""v0.7.72 (part C): the update check's optional GitHub token.

For a private repository (or a private fork) GitHub answers an anonymous ``/releases`` and
``/releases/latest`` with 404 and no release is visible; for a public one an anonymous check
works but shares GitHub's low unauthenticated rate limit. The token is optional, fine-grained,
read-only and stored in the Windows Credential Manager like the Discogs token: the setting
``github_credential_ref`` holds only its keyring reference. Every check resolves it through
``resolve_github_token`` and sends ``Authorization: Bearer`` to ``api.github.com`` only, never on
a redirect. Every credential store here is a fake (an in-memory ``keyring`` module or a fake
resolver); no request leaves the process.
"""

from __future__ import annotations

import email.message
import io
import json
import logging
import sys
import types
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.request import Request
from urllib.response import addinfourl

import pytest

from beatneat.application import update_check as update_check_module
from beatneat.application.settings_profile import (
    V0838CXA_MACHINE_LOCAL_FIELDS,
    V0838CXB_MACHINE_LOCAL_FIELDS,
    V0839_MACHINE_LOCAL_FIELDS,
    V0844CV_MACHINE_LOCAL_FIELDS,
    V0848MS_MACHINE_LOCAL_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.application.update_check import (
    GITHUB_CREDENTIAL_REFERENCE,
    NOT_VISIBLE_ANONYMOUS_SUMMARY,
    NOT_VISIBLE_AUTHENTICATED_SUMMARY,
    RELEASE_LIST_URL,
    JsonRequester,
    ReleaseUpdateChecker,
    UpdateCheckError,
    UpdateCheckResult,
    github_token_source,
    is_github_api_url,
    is_github_token,
    resolve_github_token,
)
from beatneat.application.update_schedule import (
    STATE_FILE_NAME,
    ChannelRecord,
    UpdateCheckScheduler,
    UpdateCheckState,
    UpdateCheckStateStore,
    failure_cause,
    failure_kind,
    parse_result_document,
    plan_next_check,
    result_document,
    saved_github_credential_ref,
    update_status_document,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.providers.credentials import CredentialResolutionError
from beatneat.providers.http import (
    HttpRequest,
    HttpResponse,
    JsonHttpClient,
    ProviderHttpError,
    ProviderResponseError,
    RateLimiter,
    RetryPolicy,
    _PinnedHTTPSHandler,
)

# A value of a GitHub token's form that no test ever expects to see in any output.
TOKEN = "github_pat_TESTONLY_" + "a1B2c3" * 10
_TAG_PAGE = "https://github.com/DanTheRealMan/beatneat/releases/tag/"
_DOWNLOAD = "https://github.com/DanTheRealMan/beatneat/releases/download/"
T0 = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)


# --- fakes -----------------------------------------------------------------------------------


class PasswordDeleteError(Exception):
    """Stands in for ``keyring.errors.PasswordDeleteError``."""


class MemoryKeyring:
    """An in-memory ``keyring`` module: never the user's Windows Credential Manager."""

    def __init__(self, values: dict[tuple[str, str], str] | None = None) -> None:
        self.values = dict(values or {})
        self.reads: list[tuple[str, str]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> MemoryKeyring:
        errors = types.ModuleType("keyring.errors")
        errors.PasswordDeleteError = PasswordDeleteError  # type: ignore[attr-defined]
        module = types.ModuleType("keyring")
        module.get_password = self.get_password  # type: ignore[attr-defined]
        module.set_password = self.set_password  # type: ignore[attr-defined]
        module.delete_password = self.delete_password  # type: ignore[attr-defined]
        module.errors = errors  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "keyring", module)
        monkeypatch.setitem(sys.modules, "keyring.errors", errors)
        return self

    def get_password(self, service: str, username: str) -> str | None:
        self.reads.append((service, username))
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.values:
            raise PasswordDeleteError("not found")
        del self.values[(service, username)]


class FakeResolver:
    def __init__(self, outcome: str | Exception | None) -> None:
        self.outcome = outcome
        self.references: list[str] = []

    def resolve(self, reference: str) -> str | None:
        self.references.append(reference)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _listed(
    version: str,
    *,
    prerelease: bool = True,
    immutable: bool = False,
    installer: bool = False,
) -> dict[str, object]:
    tag = f"v{version}"
    name = f"beatneat-{version}-setup.exe"
    return {
        "tag_name": tag,
        "html_url": _TAG_PAGE + tag,
        "draft": False,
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


class GitHubFake:
    """Answers like GitHub; with ``private`` it answers 404 unless the right token is sent."""

    def __init__(
        self,
        listed: list[object],
        *,
        private: bool = False,
        error: ProviderHttpError | None = None,
        attestations: list[dict[str, object]] | None = None,
    ) -> None:
        self.listed = listed
        self.private = private
        self.error = error
        self.attestations = attestations if attestations is not None else []
        self.requests: list[HttpRequest] = []

    def _answer(self, request: HttpRequest) -> None:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        if self.private and request.headers.get("Authorization") != f"Bearer {TOKEN}":
            raise ProviderHttpError("Provider returned HTTP 404.", status=404, retryable=False)

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self._answer(request)
        if "/attestations/" in request.url:
            return {"attestations": self.attestations}
        return _listed("0.2.0", prerelease=False)

    def request_json_array(self, request: HttpRequest) -> list[object]:
        self._answer(request)
        return list(self.listed)


def _checker(
    fake: GitHubFake, *, token: str | None = TOKEN, releases: str = "prerelease"
) -> ReleaseUpdateChecker:
    source = None if token is None else (lambda: token)
    return ReleaseUpdateChecker(
        cast(JsonRequester, fake),
        releases=releases,  # type: ignore[arg-type]
        github_token=source,
    )


def _no_token_anywhere(*values: object) -> None:
    for value in values:
        text = value if isinstance(value, str) else json.dumps(value, default=repr)
        assert TOKEN not in text
        assert "Bearer" not in text


# --- the header: with a token, to api.github.com only ----------------------------------------


def test_the_token_is_sent_to_api_github_com_on_every_request_of_a_check() -> None:
    final = _listed("0.7.72", prerelease=False, immutable=True, installer=True)
    fake = GitHubFake([final], private=True, attestations=[{"repository_id": 1_498_719_732}])

    result = _checker(fake).check(current_version="0.7.71")

    assert result.status == "update_available" and result.authenticated is True
    # The release list and the attestation lookup: both on api.github.com, both with it.
    assert [request.url.split("?")[0] for request in fake.requests] == [
        RELEASE_LIST_URL.split("?")[0],
        "https://api.github.com/users/DanTheRealMan/attestations/sha256:" + "b" * 64,
    ]
    for request in fake.requests:
        assert is_github_api_url(request.url)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    _no_token_anywhere(repr(result), result_document(result))


def test_without_a_token_no_authorization_header_is_sent() -> None:
    fake = GitHubFake([_listed("0.7.72")])

    result = _checker(fake, token=None).check(current_version="0.7.71")

    assert result.status == "prerelease_available" and result.authenticated is False
    assert all("Authorization" not in request.headers for request in fake.requests)


def test_the_header_is_never_built_for_another_host() -> None:
    build = update_check_module._request
    for url in (
        "https://api.github.com.evil.example/repos",
        "https://evil.example/api.github.com/repos",
        "https://user@api.github.com/repos",
        "https://api.github.com:8443/repos",
        "http://api.github.com/repos",
        "https://github.com/DanTheRealMan/beatneat/releases",
        "https://objects.githubusercontent.com/release-assets/1",
    ):
        assert not is_github_api_url(url), url
        assert "Authorization" not in build(url, 1_000, None, TOKEN).headers, url
    assert build("https://api.github.com/repos/x", 1_000, None, TOKEN).headers["Authorization"] == (
        f"Bearer {TOKEN}"
    )
    assert "Authorization" not in build("https://api.github.com/repos/x", 1_000, None).headers


def test_the_real_transport_never_follows_a_redirect_with_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checker's own client: GitHub's answer redirects elsewhere; nothing follows it."""

    checker = ReleaseUpdateChecker(github_token=lambda: TOKEN)
    client = cast(JsonHttpClient, checker._requester)
    transport = client._transport._inner  # type: ignore[attr-defined]
    # No redirect policy: urllib's redirect handler refuses every redirect.
    assert transport._redirect_policy is None  # type: ignore[attr-defined]
    transport._address_resolver = lambda host: ("140.82.112.6",)  # type: ignore[attr-defined]
    handler = next(
        item
        for item in transport._opener.handlers  # type: ignore[attr-defined]
        if isinstance(item, _PinnedHTTPSHandler)
    )
    seen: list[tuple[str, dict[str, str]]] = []

    def redirecting(request: Request) -> addinfourl:
        seen.append((request.full_url, dict(request.header_items())))
        headers = email.message.Message()
        headers["Location"] = "https://objects.example.net/collect"
        response = addinfourl(io.BytesIO(b""), headers, request.full_url, code=302)
        response.msg = "Found"  # type: ignore[attr-defined]
        return response

    monkeypatch.setattr(handler, "https_open", redirecting)

    with pytest.raises(UpdateCheckError) as raised:
        checker.check(current_version="0.7.71")

    # 0.8.34 (part SC): reported as unavailable, the refused redirect as its cause.
    assert raised.value.kind == "unavailable" and "redirect (HTTP 302)" in str(raised.value)
    refused = raised.value.__cause__
    assert isinstance(refused, ProviderHttpError)
    assert refused.failure_kind == "policy" and refused.status == 302
    assert len(seen) == 1
    url, headers = seen[0]
    assert url == RELEASE_LIST_URL
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    _no_token_anywhere(str(raised.value), failure_kind(raised.value))


def test_an_answer_from_another_url_is_refused() -> None:
    class Elsewhere:
        def send(self, request: HttpRequest) -> HttpResponse:
            return HttpResponse(
                status=200, headers={}, body=b"[]", final_url="https://evil.example/x"
            )

    client = JsonHttpClient(transport=Elsewhere(), rate_limiter=RateLimiter(requests_per_second=50))
    checker = ReleaseUpdateChecker(cast(JsonRequester, client), github_token=lambda: TOKEN)

    with pytest.raises(ProviderResponseError, match="final destination"):
        checker.check(current_version="0.7.71")


# --- the answers ------------------------------------------------------------------------------


def test_a_private_repository_without_a_token_says_so_and_names_the_token() -> None:
    result = _checker(GitHubFake([_listed("0.7.72")], private=True), token=None).check(
        current_version="0.7.71"
    )

    assert result.status == "no_release" and result.authenticated is False
    assert result.summary == NOT_VISIBLE_ANONYMOUS_SUMMARY
    assert "the repository may be private" in result.summary
    assert "add a GitHub token" in result.summary


def test_the_token_makes_the_private_releases_visible() -> None:
    fake = GitHubFake([_listed("0.7.72"), _listed("0.7.71")], private=True)

    result = _checker(fake).check(current_version="0.7.71")

    # Every integrity rule is unchanged: a pre-release is notify-only with its verified page.
    assert result.status == "prerelease_available" and result.authenticated is True
    assert result.release_url == _TAG_PAGE + "v0.7.72"
    assert result.installer_url is None and result.attested is False


@pytest.mark.parametrize("releases", ["prerelease", "final"])
def test_a_404_with_the_token_says_the_token_lacks_access(releases: str) -> None:
    fake = GitHubFake([], error=ProviderHttpError("x", status=404, retryable=False))

    result = _checker(fake, releases=releases).check(current_version="0.7.71")

    assert result.status == "no_release" and result.authenticated is True
    assert result.summary == NOT_VISIBLE_AUTHENTICATED_SUMMARY
    assert "does not grant access" in result.summary


def test_a_working_token_on_a_repository_without_releases() -> None:
    result = _checker(GitHubFake([], private=True)).check(current_version="0.7.71")

    assert result.status == "no_release" and result.authenticated is True
    assert result.summary == (
        "No published release is available yet (checked with the GitHub token)."
    )


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("releases", ["prerelease", "final"])
def test_a_refused_token_is_a_failure_that_says_replace_it(status: int, releases: str) -> None:
    fake = GitHubFake([], error=ProviderHttpError("x", status=status, retryable=False))

    with pytest.raises(UpdateCheckError) as raised:
        _checker(fake, releases=releases).check(current_version="0.7.71")

    assert raised.value.kind == "token_refused"
    message = str(raised.value)
    assert f"HTTP {status}" in message and "The GitHub token was refused" in message
    assert "replace it" in message
    kind = failure_kind(raised.value)
    assert kind.endswith("[token_refused]")
    assert failure_cause(kind) == message
    _no_token_anywhere(message, kind)


def test_a_403_without_a_token_is_not_called_a_refused_token() -> None:
    fake = GitHubFake([], error=ProviderHttpError("x", status=403, retryable=False))

    # 0.8.34 (part SC): unavailable (the repository cannot be read), not token_refused.
    with pytest.raises(UpdateCheckError) as raised:
        _checker(fake, token=None).check(current_version="0.7.71")
    assert raised.value.kind == "unavailable" and "token" not in str(raised.value)


@pytest.mark.parametrize(
    ("error", "token", "hint"),
    [
        (ProviderHttpError("x", status=403, retryable=False, rate_limited=True), TOKEN, False),
        (ProviderHttpError("x", status=403, retryable=False, rate_limited=True), None, True),
        (ProviderHttpError("x", status=429, retryable=True), TOKEN, False),
    ],
)
def test_a_rate_limit_is_told_apart_from_a_refused_token(
    error: ProviderHttpError, token: str | None, hint: bool
) -> None:
    with pytest.raises(UpdateCheckError) as raised:
        _checker(GitHubFake([], error=error), token=token).check(current_version="0.7.71")

    assert raised.value.kind == "rate_limited"
    assert "rate limit was reached" in str(raised.value)
    assert ("a GitHub token raises the limit" in str(raised.value)) is hint


@pytest.mark.parametrize(
    ("headers", "status", "limited"),
    [
        ({"x-ratelimit-remaining": "0"}, 403, True),
        ({"retry-after": "60"}, 403, True),
        ({"x-ratelimit-remaining": "41"}, 403, False),
        ({}, 403, False),
        ({}, 401, False),
        ({}, 429, True),
    ],
)
def test_the_client_marks_a_rate_limit_from_the_headers_only(
    headers: dict[str, str], status: int, limited: bool
) -> None:
    class Answer:
        def send(self, request: HttpRequest) -> HttpResponse:
            return HttpResponse(
                status=status, headers=headers, body=b'{"message":"x"}', final_url=request.url
            )

    client = JsonHttpClient(
        transport=Answer(),
        rate_limiter=RateLimiter(requests_per_second=50),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    with pytest.raises(ProviderHttpError) as raised:
        client.request_json_array(
            HttpRequest("GET", RELEASE_LIST_URL, {}, None, 5.0, maximum_response_bytes=1_000)
        )
    assert raised.value.status == status and raised.value.rate_limited is limited


# --- the resolver: one path, a quiet failure that names the cause ---------------------------


def test_no_reference_means_no_token_and_no_credential_store_access() -> None:
    resolver = FakeResolver(TOKEN)

    assert resolve_github_token(None, resolver) is None
    assert resolve_github_token("  ", resolver) is None
    assert github_token_source(None, resolver) is None
    assert resolver.references == []


def test_the_source_resolves_only_when_the_check_runs() -> None:
    resolver = FakeResolver(f"  {TOKEN}\n")
    source = github_token_source(GITHUB_CREDENTIAL_REFERENCE, resolver)

    assert source is not None and resolver.references == []
    assert source() == TOKEN
    assert resolver.references == [GITHUB_CREDENTIAL_REFERENCE]


@pytest.mark.parametrize(
    ("outcome", "kind", "phrase"),
    [
        (
            CredentialResolutionError("x"),
            "credential_unavailable",
            "credential store is unavailable",
        ),
        (None, "credential_missing", "No GitHub token is stored"),
        ("   ", "credential_missing", "No GitHub token is stored"),
        (f"{TOKEN}\r\nX-Injected: 1", "token_invalid", "is not a GitHub token"),
        ("short_token", "token_invalid", "is not a GitHub token"),
    ],
)
def test_a_token_that_cannot_be_used_is_a_failure_naming_the_cause(
    outcome: str | Exception | None, kind: str, phrase: str
) -> None:
    fake = GitHubFake([_listed("0.7.72")])
    checker = ReleaseUpdateChecker(
        cast(JsonRequester, fake),
        github_token=github_token_source(GITHUB_CREDENTIAL_REFERENCE, FakeResolver(outcome)),
    )

    with pytest.raises(UpdateCheckError) as raised:
        checker.check(current_version="0.7.71")

    assert raised.value.kind == kind and phrase in str(raised.value)
    # Never an anonymous check in its place, never the value in the text.
    assert fake.requests == []
    _no_token_anywhere(str(raised.value), failure_kind(raised.value))
    assert "X-Injected" not in str(raised.value)


def test_the_operating_system_store_is_read_through_keyring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keyring = MemoryKeyring({("beatneat", "github"): TOKEN}).install(monkeypatch)

    assert resolve_github_token(GITHUB_CREDENTIAL_REFERENCE) == TOKEN
    assert keyring.reads == [("beatneat", "github")]
    with pytest.raises(UpdateCheckError) as raised:
        resolve_github_token("keyring:beatneat/other")
    assert raised.value.kind == "credential_missing"


def test_the_token_form() -> None:
    assert is_github_token(TOKEN)
    assert is_github_token("ghp_" + "A" * 36)
    assert is_github_token("0123456789abcdef0123456789abcdef01234567")
    for value in (
        "",
        "ghp_short",
        TOKEN + " x",
        TOKEN + "\r\nX-Injected: 1",
        "github_pat_ä" + "a" * 30,
        "a" * 256,
    ):
        assert not is_github_token(value), value


def test_the_token_never_reaches_a_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake = GitHubFake([], error=ProviderHttpError("x", status=401, retryable=False))

    with pytest.raises(UpdateCheckError):
        _checker(fake).check(current_version="0.7.71")
    _checker(GitHubFake([_listed("0.7.72")], private=True)).check(current_version="0.7.71")

    _no_token_anywhere(caplog.text)


# --- the shared state and the schedule -------------------------------------------------------


def test_the_state_records_whether_the_token_was_sent_and_never_the_token(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    result = _checker(GitHubFake([_listed("0.7.72")], private=True)).check(current_version="0.7.71")
    store.record_success("prerelease", result, at=T0, trigger="scheduled")
    fake = GitHubFake([], error=ProviderHttpError("x", status=401, retryable=False))
    with pytest.raises(UpdateCheckError) as raised:
        _checker(fake, releases="final").check(current_version="0.7.71")
    store.record_failure("final", failure_kind(raised.value), at=T0)

    text = (tmp_path / STATE_FILE_NAME).read_text(encoding="utf-8")
    _no_token_anywhere(text)
    document = json.loads(text)
    assert document["channels"]["prerelease"]["result"]["authenticated"] is True
    assert document["channels"]["final"]["failure"].endswith("[token_refused]")
    loaded = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME).load()
    assert loaded.problem is None
    stored = loaded.record("prerelease").result
    assert stored is not None and stored.authenticated is True


def test_a_result_part_a_recorded_counts_as_anonymous_and_a_bad_flag_is_dropped() -> None:
    document = result_document(
        UpdateCheckResult(status="current", current_version="0.7.71", channel="prerelease")
    )
    del document["authenticated"]
    parsed = parse_result_document(document)
    assert parsed is not None and parsed.authenticated is False
    assert parse_result_document({**document, "authenticated": "yes"}) is None


def _record(*, authenticated: bool, hours_ago: float = 1.0) -> UpdateCheckState:
    at = T0 - timedelta(hours=hours_ago)
    result = UpdateCheckResult(
        status="no_release",
        current_version="0.7.71",
        channel="prerelease",
        authenticated=authenticated,
    )
    return UpdateCheckState(
        channels={"prerelease": ChannelRecord(attempted_at=at, checked_at=at, result=result)}
    )


def test_a_token_added_or_removed_makes_a_scheduled_check_due() -> None:
    anonymous, authenticated = _record(authenticated=False), _record(authenticated=True)

    def plan(state: UpdateCheckState, configured: bool | None, schedule: str = "daily") -> Any:
        return plan_next_check(
            schedule, "prerelease", state, started_at=T0, now=T0, authenticated=configured
        )

    added = plan(anonymous, True)
    assert (added.due_at, added.reason) == (T0, "token_changed")
    removed = plan(authenticated, False)
    assert (removed.due_at, removed.reason) == (T0, "token_changed")
    # Unchanged configuration (or not considered): the regular interval.
    assert plan(authenticated, True).reason == "interval"
    assert plan(anonymous, False).reason == "interval"
    assert plan(anonymous, None).reason == "interval"
    assert plan(anonymous, True, "on_request").due_at is None
    # At each start: a check completed since this start counts only when made the same way.
    started = T0 - timedelta(hours=2)
    done = plan_next_check(
        "startup", "prerelease", authenticated, started_at=started, now=T0, authenticated=True
    )
    assert done.reason == "startup_done"
    again = plan_next_check(
        "startup", "prerelease", anonymous, started_at=started, now=T0, authenticated=True
    )
    assert (again.due_at, again.reason) == (started, "startup")


def test_a_failure_after_the_token_change_still_backs_off() -> None:
    state = _record(authenticated=False, hours_ago=2)
    record = state.record("prerelease")
    failed = UpdateCheckState(
        channels={
            "prerelease": ChannelRecord(
                attempted_at=T0,
                checked_at=record.checked_at,
                result=record.result,
                failures=1,
                failed_at=T0,
                failure="The GitHub token was refused (HTTP 401) [token_refused]",
            )
        }
    )

    plan = plan_next_check("daily", "prerelease", failed, started_at=T0, now=T0, authenticated=True)

    assert plan.reason == "retry_after_failure"
    assert plan.due_at == T0 + timedelta(minutes=15)


def test_the_status_document_reports_authenticated_and_the_cause_only() -> None:
    failed = UpdateCheckState(
        channels={
            "prerelease": ChannelRecord(
                attempted_at=T0,
                failures=1,
                failed_at=T0,
                failure=failure_kind(
                    UpdateCheckError("token_refused", "The GitHub token was refused (HTTP 401).")
                ),
            )
        }
    )

    status = update_status_document(
        schedule="daily",
        channel="prerelease",
        state=failed,
        now=T0,
        scheduler=None,
        authenticated=True,
    )

    assert status["authenticated"] is True
    assert status["last_failure"]["cause"] == "The GitHub token was refused (HTTP 401)."
    assert "sent only to api.github.com" in status["network"]
    _no_token_anywhere(status)
    other = update_status_document(
        schedule="daily",
        channel="prerelease",
        state=_record(authenticated=False),
        now=T0,
        scheduler=None,
    )
    assert other["authenticated"] is False and other["last_failure"] is None


def test_failure_cause_names_only_the_actionable_failures() -> None:
    assert failure_cause(None) is None
    assert failure_cause("GitHub update check failed with HTTP 503 [http]") is None
    assert failure_cause("Something [token_refused]") == "Something"
    assert failure_cause("A [rate_limited]") == "A"
    assert failure_cause("A [credential_unavailable]") == "A"


def test_the_saved_reference_is_read_without_a_writer(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    assert saved_github_credential_ref(database) is None
    engine = create_database(database)
    with create_session_factory(engine)() as session:
        UserSettingsRepository(session).save(
            UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE)
        )
        session.commit()
    engine.dispose()

    assert saved_github_credential_ref(database) == GITHUB_CREDENTIAL_REFERENCE


def test_the_server_scheduler_checks_at_once_when_a_token_is_configured(tmp_path: Path) -> None:
    store = UpdateCheckStateStore(tmp_path / STATE_FILE_NAME)
    anonymous = UpdateCheckResult(
        status="no_release", current_version="0.7.71", channel="prerelease"
    )
    store.record_success("prerelease", anonymous, at=T0 - timedelta(hours=1), trigger="scheduled")
    configured = {"value": False}
    checks: list[str] = []

    class Checker:
        def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult:
            checks.append("check")
            return UpdateCheckResult(
                status="no_release",
                current_version="0.7.71",
                channel="prerelease",
                authenticated=configured["value"],
            )

    scheduler = UpdateCheckScheduler(
        store=store,
        read_settings=lambda: ("daily", "prerelease"),
        checker_factory=lambda channel: Checker(),
        now=lambda: T0,
        monotonic=lambda: 1_000.0 + len(checks) * 120,
        token_configured=lambda: configured["value"],
    )
    scheduler.started_at = T0

    assert scheduler.step() > 0 and checks == []  # the anonymous check of an hour ago counts
    configured["value"] = True
    assert scheduler.step() == 0.0 and checks == ["check"]  # a token was added: due at once
    assert scheduler.step() > 0 and checks == ["check"]  # then the regular interval


# --- settings: machine-local, never in a profile ---------------------------------------------


def test_the_reference_is_validated_and_never_exported(tmp_path: Path) -> None:
    # 0.7.74: a pasted token is refused with a pointer to Store Token… (it was "not a keyring
    # reference" before).
    with pytest.raises(ValueError, match="Change"):
        UserSettings(github_credential_ref=TOKEN)
    settings = UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE)
    target = tmp_path / "profile.json"

    SettingsProfileService().export(settings, target)

    encoded = target.read_text(encoding="utf-8")
    document = json.loads(encoded)
    assert "keyring:" not in encoded
    assert "github_credential_ref" not in document["settings"]
    assert "github_credential_ref" in document["preserved_on_import"]


def test_profiles_written_before_part_c_import_and_keep_the_reference(tmp_path: Path) -> None:
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    # As 0.7.72 part A (and 0.7.71's v36 without the update settings) recorded the list (also
    # without 0.7.78 part B's MusicBrainz mirror settings; 0.7.80's machine-local take-over times
    # came later still, and 0.7.93's machine-local recovery usage checks).
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field
        not in {
            "github_credential_ref",
            "musicbrainz_mirror_url",
            "musicbrainz_mirror_requests_per_second",
            # 0.8.33: and the machine-local responsiveness monitor.
            "responsiveness_monitor_enabled",
            "responsiveness_monitor_threshold_ms",
            # 0.8.35 (part QD): and the machine-local worker processes and read lanes.
            "worker_processes",
            "nas_read_lanes",
            # 0.8.37 (part AI): and the AI evidence's machine-local Ollama models and address.
            "ai_research_report_ollama_model",
            "ai_cover_reading_ollama_model",
            "ai_evidence_ollama_url",
            *V0838CXA_MACHINE_LOCAL_FIELDS,
            # 0.8.37 (part QX): and the comparison's machine-local mirror folders.
            "backup_compare_mirror_roots",
            *V0838CXB_MACHINE_LOCAL_FIELDS,
            *V0839_MACHINE_LOCAL_FIELDS,
            *V0844CV_MACHINE_LOCAL_FIELDS,
            *V0848MS_MACHINE_LOCAL_FIELDS,
            "mood_analysis_enabled",
            "mood_model_directory",
            "local_removal_destination",
            "artwork_allow_artist_images_without_licence",
            "plex_playlist_refresh_existing",
            "desktop_takeover_idle_seconds",
            "desktop_takeover_wait_minutes",
            "recovery_usage_check",
            "recovery_usage_refresh_minutes",
            "recovery_usage_headroom_percent",
            # 0.7.95: the machine-local SQLite library came later still.
            "sqlite_library",
            # 0.7.96 part B: and the machine-local speech recognition.
            "content_speech_recognition",
            "content_speech_model",
            # 0.7.97 part B: and the speech add-on's machine-local settings.
            "content_speech_device",
            "content_speech_compute_type",
            "content_speech_cpu_threads",
            "content_speech_model_download",
            # 0.7.98 part B: and Plex's machine-local database folder.
            "plex_database_folder",
            # 0.8.7: and the Assistant's machine-local endpoint and model.
            "assistant_endpoint_url",
            "assistant_model",
            # 0.8.17: and the cache-space banner's machine-local thresholds.
            "cache_space_warning_percent",
            "cache_space_danger_percent",
            # 0.8.20: and the drained server's restart at close.
            "restart_drained_server_on_close",
            # 0.8.21: and the genre repair's mirror folders.
            "genre_restore_mirror_roots",
            # 0.8.37 (part RP): and the Full decode check's workers and share pause.
            "decode_verify_workers",
            "decode_verify_share_pause_ms",
            # 0.8.58: and Mood's machine-local review switch.
            "mood_review_low_confidence",
        }
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(github_credential_ref=GITHUB_CREDENTIAL_REFERENCE)

    preview = SettingsProfileService().preview_import(target, current)

    assert preview.settings.theme == "light"
    assert preview.settings.github_credential_ref == GITHUB_CREDENTIAL_REFERENCE
    assert "github_credential_ref" in preview.preserved_local_fields
    smuggled = dict(document)
    smuggled["settings"] = {**document["settings"], "github_credential_ref": "keyring:x/y"}
    target.write_text(json.dumps(smuggled), encoding="utf-8")
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_import(target, current)


def test_the_token_is_removed_from_the_credential_store_by_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.providers.credentials import CredentialStorageError, delete_keyring_secret

    keyring = MemoryKeyring({("beatneat", "github"): TOKEN}).install(monkeypatch)

    assert delete_keyring_secret(GITHUB_CREDENTIAL_REFERENCE) is True
    assert keyring.values == {}
    assert delete_keyring_secret(GITHUB_CREDENTIAL_REFERENCE) is False  # nothing stored
    with pytest.raises(ValueError, match="keyring reference"):
        delete_keyring_secret("env:GITHUB_TOKEN")

    def unavailable(service: str, username: str) -> None:
        raise OSError("backend down")

    monkeypatch.setattr(sys.modules["keyring"], "delete_password", unavailable)
    with pytest.raises(CredentialStorageError, match="unavailable"):
        delete_keyring_secret(GITHUB_CREDENTIAL_REFERENCE)
