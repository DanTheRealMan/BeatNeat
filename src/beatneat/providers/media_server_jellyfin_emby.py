"""Send exact-path library change notifications to Jellyfin and Emby."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

if TYPE_CHECKING:
    from beatneat.providers.media_server_http import MediaServerRequester


MediaUpdateType = Literal["created", "modified", "deleted"]


def notify_library_changes(
    requester: MediaServerRequester,
    *,
    server: Literal["jellyfin", "emby"],
    credential: str,
    updates: Sequence[tuple[str, MediaUpdateType]],
) -> None:
    """Notify the server of a batch of mapped file events for its library monitor."""

    if not updates:
        return
    if not credential or any(not "!" <= character <= "~" for character in credential):
        raise ValueError("The media server credential is missing or invalid.")
    if any(not path.strip() or "\0" in path for path, _ in updates):
        raise ValueError("Each media change needs a server file path.")

    if server == "jellyfin":
        encoded = quote(credential, safe="")
        headers = {"Authorization": f'MediaBrowser Token="{encoded}"'}
    else:
        headers = {"X-Emby-Token": credential}

    requester.send(
        "POST",
        "/Library/Media/Updated",
        headers=headers,
        document={
            "Updates": [{"Path": path, "UpdateType": kind.capitalize()} for path, kind in updates]
        },
    )
