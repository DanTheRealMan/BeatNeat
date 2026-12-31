"""One Plex membership listing shared by the cover and artist checks of one comparison."""

from collections.abc import Callable

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError


class SyncMembers:
    """Keep only paths and parent keys. Never reuse a listing after a send."""

    def __init__(self, library: str, cancelled: Callable[[], bool] | None) -> None:
        self.library = library
        self.cancelled = cancelled
        self.albums: dict[str, list[str]] = {}
        self.artists: dict[str, list[str]] = {}
        self.ready: bool | None = None

    def grouped(self, client: PlexClient, count: int) -> bool:
        # A couple of targeted requests are cheaper than paging a large library.
        if self.ready is not None:
            return True
        if count < 32 or not callable(getattr(client, "list_track_membership", None)):
            return False
        self.ready = False
        try:
            rows = client.list_track_membership(
                self.library, is_cancelled=self.cancelled, require_complete=True
            )
        except (PlexIntegrationError, ValueError):
            return True
        for row in rows:
            if self.cancelled and self.cancelled():
                return True
            if row.album_rating_key:
                self.albums.setdefault(row.album_rating_key, []).extend(row.file_paths)
            if row.artist_rating_key:
                self.artists.setdefault(row.artist_rating_key, []).extend(row.file_paths)
        self.ready = True
        return True
