"""Send exact-path library change notifications to Jellyfin and Emby."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

from beatneat.providers.http import HttpResponse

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
    headers = _headers(server, credential)
    if any(not path.strip() or "\0" in path for path, _ in updates):
        raise ValueError("Each media change needs a server file path.")

    requester.send(
        "POST",
        "/Library/Media/Updated",
        headers=headers,
        document={
            "Updates": [{"Path": path, "UpdateType": kind.capitalize()} for path, kind in updates]
        },
    )


def _headers(server: Literal["jellyfin", "emby"], credential: str) -> dict[str, str]:
    if not credential or any(not "!" <= character <= "~" for character in credential):
        raise ValueError("The media server credential is missing or invalid.")
    if server == "jellyfin":
        encoded = quote(credential, safe="")
        return {"Authorization": f'MediaBrowser Token="{encoded}"'}
    return {"X-Emby-Token": credential}


class PlaylistRequests:
    def __init__(
        self, requester: MediaServerRequester, server: Literal["jellyfin", "emby"], credential: str
    ) -> None:
        self._requester = requester.for_playlists()
        self._headers = _headers(server, credential)

    def send(
        self,
        method: Literal["GET", "POST", "DELETE"],
        path: str,
        *,
        query: dict[str, str] | None = None,
    ) -> HttpResponse:
        return self._requester.send(method, path, headers=self._headers, query=query)


def identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("The program did not identify a playlist or a song.")
    return value


class UserPlaylists:
    """Both servers expose a user's library and playlist entries in pages."""

    def __init__(self, requests: PlaylistRequests, user: str) -> None:
        self.requests = requests
        self.user = identifier(user)

    def machine(self) -> str:
        return identifier(json.loads(self.requests.send("GET", "/System/Info").body)["Id"])

    def rows(self, kind: str, key: str = "") -> Iterator[dict[str, Any]]:
        path = f"/Users/{self.user}/Items"
        query = {
            "Recursive": "true",
            "IncludeItemTypes": kind,
            "Fields": "Path" if kind == "Audio" else "ChildCount",
        }
        if key:
            path = f"/Playlists/{identifier(key)}/Items"
            query = {"UserId": self.user}
        seen: set[str] = set()
        total: int | None = None
        while total is None or len(seen) < total:
            query.update(StartIndex=str(len(seen)), Limit="250")
            data = json.loads(self.requests.send("GET", path, query=query).body)
            rows, count = data["Items"], data["TotalRecordCount"]
            if (
                type(count) is not int
                or not 0 <= count <= 500000
                or (total is not None and count != total)
                or not isinstance(rows, list)
                or len(rows) > min(250, count - len(seen))
                or (not rows and count)
            ):
                raise ValueError("The program returned an incomplete list.")
            total = count
            for row in rows:
                row_id = identifier(row["PlaylistItemId" if key else "Id"])
                if row_id in seen:
                    raise ValueError("The program repeated part of the list.")
                seen.add(row_id)
                yield row

    def create(self, name: str) -> str:
        response = self.requests.send(
            "POST",
            "/Playlists",
            query={"Name": name, "UserId": self.user, "MediaType": "Audio", "IsPublic": "false"},
        )
        return identifier(json.loads(response.body)["Id"])

    def change(self, key: str, ids: list[str], *, remove: bool) -> None:
        path = f"/Playlists/{identifier(key)}/Items"
        for offset in range(0, len(ids), 20):
            page = ",".join(identifier(i) for i in ids[offset : offset + 20])
            if remove:
                self.requests.send("DELETE", path, query={"EntryIds": page})
            else:
                self.requests.send("POST", path, query={"Ids": page, "UserId": self.user})
