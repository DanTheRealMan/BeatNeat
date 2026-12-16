"""The final channel (0.7.71's /releases/latest check; 0.7.72: `releases="final"`)."""

from typing import cast

import pytest

from beatneat.application.update_check import JsonRequester, ReleaseUpdateChecker
from beatneat.application.update_schedule import parse_result_document, result_document
from beatneat.providers.http import HttpRequest, ProviderHttpError


class FakeRequester:
    def __init__(self, responses: list[dict[str, object]]) -> None:
        self.responses = responses
        self.requests: list[HttpRequest] = []

    def request_json(self, request: HttpRequest) -> dict[str, object]:
        self.requests.append(request)
        return self.responses.pop(0)


class MissingReleaseRequester:
    def request_json(self, request: HttpRequest) -> dict[str, object]:
        raise ProviderHttpError("No release.", status=404, retryable=False)


def _release(*, version: str = "9.9.9") -> dict[str, object]:
    tag = f"v{version}"
    name = f"beatneat-{version}-setup.exe"
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/DanTheRealMan/beatneat/releases/tag/{tag}",
        "draft": False,
        "prerelease": False,
        "immutable": True,
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "digest": "sha256:" + "a" * 64,
                "browser_download_url": (
                    f"https://github.com/DanTheRealMan/beatneat/releases/download/{tag}/{name}"
                ),
            }
        ],
    }


def test_current_release_does_not_request_attestations() -> None:
    requester = FakeRequester([_release(version="0.2.0")])

    result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()

    assert result.status == "current"
    assert len(requester.requests) == 1


def test_missing_latest_release_is_a_successful_no_release_result() -> None:
    result = ReleaseUpdateChecker(
        cast(JsonRequester, MissingReleaseRequester()), releases="final"
    ).check()

    assert result.status == "no_release"
    # 0.7.72: a 404 is also what an anonymous client gets for a private repository; part C
    # says so and names the GitHub token that lets the check see it.
    assert result.summary.startswith(
        "No release is visible on GitHub: the repository may be private (or no release is "
        "published yet); add a GitHub token"
    )
    assert result.authenticated is False


@pytest.mark.parametrize(
    "repository",
    ["DanTheRealMan/beatneat", "DanTheRealMan/BeatNeat", "DanTheRealMan".lower() + "/BEATNEAT"],
)
def test_new_release_requires_digest_and_matching_repository_attestation(repository: str) -> None:
    release = _release()
    asset = cast(list[dict[str, str]], release["assets"])[0]
    expected_url = asset["browser_download_url"]
    release["html_url"] = str(release["html_url"]).replace("DanTheRealMan/beatneat", repository)
    asset["browser_download_url"] = expected_url.replace("DanTheRealMan/beatneat", repository)
    requester = FakeRequester([release, {"attestations": [{"repository_id": 1_498_719_732}]}])

    result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()

    assert result.status == "update_available"
    assert result.attested
    assert result.installer_sha256 == "a" * 64
    assert result.release_url is not None
    assert result.installer_url == expected_url
    assert parse_result_document(result_document(result)) == result
    assert len(requester.requests) == 2


def test_only_the_public_repository_integer_id_is_accepted() -> None:
    for wrong_id in (1_311_660_984, "1498719732", 1_498_719_732.0):
        requester = FakeRequester([_release(), {"attestations": [{"repository_id": wrong_id}]}])
        result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()
        assert result.status == "untrusted" and not result.attested
        assert result.installer_url is None and result.release_url is None


@pytest.mark.parametrize("part", ["html_url", "browser_download_url"])
def test_repository_case_does_not_relax_any_other_url_component(part: str) -> None:
    release = _release()
    asset = cast(list[dict[str, str]], release["assets"])[0]
    target = release if part == "html_url" else asset
    valid = str(target[part]).replace("/beatneat/", "/BeatNeat/")
    target[part] = valid
    requester = FakeRequester([release, {"attestations": [{"repository_id": 1_498_719_732}]}])
    assert ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check().attested
    for before, after in [
        ("https://", "HTTPS://"),
        ("github.com/", "Github.com/"),
        ("github.com/", "github.com.example/"),
        ("github.com/", "github.com@other.example/"),
        ("DanTheRealMan/", "AnotherOwner/"),
        ("/BeatNeat/", "/BeatNeat2/"),
        ("/BeatNeat/", "/Beat%4eeat/"),
        ("/BeatNeat/", "/BeatNeat//"),
        ("releases/", "Releases/"),
        ("v9.9.9", "V9.9.9"),
        ("v9.9.9", "v9.9.9?"),
    ]:
        target[part] = valid.replace(before, after)
        requester = FakeRequester([release])
        result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()
        assert result.status == "untrusted" and result.installer_url is None, after
        assert len(requester.requests) == 1


def test_unattested_release_is_not_offered() -> None:
    requester = FakeRequester([_release(), {"attestations": []}])

    result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()

    assert result.status == "untrusted"
    assert result.installer_url is None


def test_a_previous_repository_or_installer_name_cannot_substitute_for_the_new_release() -> None:
    for part in ("html_url", "name", "browser_download_url", "filename_case"):
        release = _release()
        asset = cast(list[dict[str, str]], release["assets"])[0]
        if part == "html_url":
            release[part] = str(release[part]).replace(
                "DanTheRealMan/beatneat", "DanTheRealMan/mp3-cleaner"
            )
        elif part == "filename_case":
            asset["browser_download_url"] = asset["browser_download_url"].replace(
                "-setup.exe", "-Setup.exe"
            )
        else:
            asset[part] = asset[part].replace(
                "beatneat-9.9.9-setup.exe", "mp3-cleaner-9.9.9-setup.exe"
            )
        requester = FakeRequester([release])
        result = ReleaseUpdateChecker(cast(JsonRequester, requester), releases="final").check()
        assert result.status == "untrusted"
        assert result.installer_url is None and not result.attested
        assert len(requester.requests) == 1
