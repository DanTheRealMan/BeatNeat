from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import pytest

from beatneat.providers.http import HttpResponse
from beatneat.providers.media_server_jellyfin_emby import MediaUpdateType, notify_library_changes


class RecordingRequester:
    def __init__(self, status: int = 204, error: RuntimeError | None = None) -> None:
        self.status = status
        self.error = error
        self.calls: list[tuple[str, str, Mapping[str, str] | None, object, object, object]] = []

    def send(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        query: Mapping[str, str] | None = None,
        document: object = None,
        form: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        self.calls.append((method, path, headers, query, document, form))
        if self.error is not None:
            raise self.error
        return HttpResponse(status=self.status, headers={}, body=b"")


@pytest.mark.parametrize(
    ("server", "status", "auth"),
    [
        ("jellyfin", 204, {"Authorization": 'MediaBrowser Token="test-key"'}),
        ("emby", 200, {"X-Emby-Token": "test-key"}),
    ],
)
def test_notifies_the_server_of_only_the_mapped_file_changes(
    server: Literal["jellyfin", "emby"], status: int, auth: dict[str, str]
) -> None:
    requester = RecordingRequester(status=status)
    updates: list[tuple[str, MediaUpdateType]] = [
        ("/music/Artist/Album/Earth \N{MUSICAL NOTE}.mp3", "modified"),
        (r"M:\Music\Artist\Album\New.mp3", "created"),
        (r"\\media.example\Music\Artist\Album\Old.mp3", "deleted"),
    ]

    notify_library_changes(requester, server=server, credential="test-key", updates=updates)

    assert requester.calls == [
        (
            "POST",
            "/Library/Media/Updated",
            auth,
            None,
            {
                "Updates": [
                    {"Path": updates[0][0], "UpdateType": "Modified"},
                    {"Path": updates[1][0], "UpdateType": "Created"},
                    {"Path": updates[2][0], "UpdateType": "Deleted"},
                ],
            },
            None,
        )
    ]


def test_no_changes_send_no_request() -> None:
    requester = RecordingRequester()

    notify_library_changes(requester, server="emby", credential="test-key", updates=[])

    assert requester.calls == []


@pytest.mark.parametrize("server", ["emby", "jellyfin"])
@pytest.mark.parametrize("invalid_credential", ["", "fake-value\r\nInjected: yes", "fake value"])
def test_refuses_unsafe_credentials_without_disclosing_them(
    server: Literal["jellyfin", "emby"], invalid_credential: str
) -> None:
    requester = RecordingRequester()

    with pytest.raises(ValueError, match="credential is missing or invalid") as failure:
        notify_library_changes(
            requester,
            server=server,
            credential=invalid_credential,
            updates=[("/music/track.mp3", "modified")],
        )

    assert "fake" not in str(failure.value)
    assert requester.calls == []


def test_jellyfin_encodes_delimiters_inside_the_quoted_token() -> None:
    requester = RecordingRequester()

    notify_library_changes(
        requester,
        server="jellyfin",
        credential='fake",Other="entry',
        updates=[("/music/track.mp3", "modified")],
    )

    assert requester.calls[0][2] == {
        "Authorization": 'MediaBrowser Token="fake%22%2COther%3D%22entry"'
    }


@pytest.mark.parametrize("path", ["", "/music/hidden\0.mp3"])
def test_invalid_paths_prevent_requesting_the_batch(path: str) -> None:
    requester = RecordingRequester()

    with pytest.raises(ValueError, match="server file path"):
        notify_library_changes(
            requester,
            server="emby",
            credential="test-key",
            updates=[("/music/track.mp3", "modified"), (path, "deleted")],
        )

    assert requester.calls == []


def test_rejected_notification_is_not_retried_or_replaced_with_a_scan() -> None:
    requester = RecordingRequester(error=RuntimeError("Media server rejected the request."))

    with pytest.raises(RuntimeError, match="Media server rejected"):
        notify_library_changes(
            requester,
            server="jellyfin",
            credential="test-key",
            updates=[("/music/track.mp3", "deleted")],
        )

    assert [(method, path) for method, path, *_ in requester.calls] == [
        ("POST", "/Library/Media/Updated")
    ]
