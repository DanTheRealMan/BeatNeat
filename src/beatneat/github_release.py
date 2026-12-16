"""GitHub release identity shared by the app and the standard-library-only installer."""

from typing import Final

REPOSITORY: Final = "DanTheRealMan/beatneat"
REPOSITORY_ID: Final = 1_498_719_732
RELEASE_ASSET_HOST: Final = "release-assets.githubusercontent.com"
_HOST: Final = "https://github.com/"
_ROOT: Final = f"{_HOST}{REPOSITORY}"
RELEASE_PAGE_PREFIX: Final = f"{_ROOT}/releases/tag/"
DOWNLOAD_PREFIX: Final = f"{_ROOT}/releases/download/"


def matches_release_url(url: object, expected: str) -> bool:
    """Allow ASCII case changes only in GitHub's owner and repository name.

    Compare the raw URL so parsing cannot strip whitespace or turn an invalid URL into a
    match. The installer's loopback test addresses still require exact equality.
    """
    if url == expected:
        return True
    if (
        not isinstance(url, str)
        or not expected.startswith(_ROOT + "/")
        or not url.startswith(_HOST)
    ):
        return False
    name = url[len(_HOST) : len(_ROOT)]
    return (
        name.isascii()
        and name.lower() == REPOSITORY.lower()
        and url[len(_ROOT) :] == expected[len(_ROOT) :]
    )


def has_repository_attestation(items: object, repository_id: int) -> bool:
    """The digest query must contain the pinned repository's numeric GitHub ID."""
    return isinstance(items, list) and any(
        isinstance(item, dict)
        and isinstance(item.get("repository_id"), int)
        and item["repository_id"] == repository_id
        for item in items
    )
