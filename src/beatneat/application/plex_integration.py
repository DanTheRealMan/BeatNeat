"""Bounded Plex Media Server discovery, comparison, and selective refresh support."""

from __future__ import annotations

import contextvars
import copy
import hashlib
import http.client
import json
import os
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import date
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Literal, cast

if TYPE_CHECKING:
    from beatneat.application.plex_fields import Recorder
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from beatneat import APP_NAME, __version__, work_wait
from beatneat.application.metadata_comparison import repair_lookalike_punctuation
from beatneat.application.plex_health import observe_answered, observe_unavailable
from beatneat.domain.playlist_files import contains_playlist_control
from beatneat.domain.plex_user_data import PlexUserData
from beatneat.providers.credential_health import CREDENTIALS
from beatneat.providers.server_endpoint import parse_server_endpoint, resolves_to_private_network

_MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
_RESPONSE_TOO_LARGE: Final = "Plex response exceeded the safe size limit."
# What Plex shows for BeatNeat in its list of devices. The identifier keeps its first value: a new
# one would add a second device, and the old one would stay in that list.
_CLIENT_HEADERS: Final[Mapping[str, str]] = {
    "X-Plex-Product": APP_NAME,
    "X-Plex-Version": __version__,
    "X-Plex-Client-Identifier": "mp3-cleaner-desktop-v1",
}
MAX_PLEX_ARTWORK_UPLOAD_BYTES: Final = 10_000_000
# Plex 1.43.6 warns that it will refuse larger pages with HTTP 400.
PLEX_MAX_PAGE_SIZE: Final = 1_000
_PAGE_SIZE: Final = PLEX_MAX_PAGE_SIZE
_MAX_TRACKS: Final = 1_000_000
_DIRECT_PATH_QUERY_LIMIT: Final = 64
_MAX_PARALLEL_PATH_QUERIES: Final = 8
_RATING_KEY_BATCH_SIZE: Final = 64
_MAX_PARALLEL_RATING_KEY_QUERIES: Final = 8
_MAX_ALBUM_TRACKS: Final = 10_000
_VARIOUS_ARTIST_KEYS: Final = frozenset({"variousartists", "variousartist", "various", "va"})
_TARGETED_TITLE_QUERY_LIMIT: Final = 16
# 0.7.58: Plex's ``file=`` filter is a case-insensitive *substring* match over every media part
# (measured read-only: an album folder's path returns all of its tracks; each query cost
# 3.3-5.3 s of server time on a library of about 190,000 tracks while Plex was scanning,
# whatever the value). One query per folder holding two or more requested files resolves them
# all from at most two pages instead of one full scan per file; the files it does not resolve
# keep their own exact-path query.
_FOLDER_QUERY_MIN_PATHS: Final = 2
_FOLDER_QUERY_MAX_PAGES: Final = 2
# 0.7.59: the tracks Plex created after a rating key, read newest first (``sort=id:desc``, the
# sort Plex accepts for albums since 0.7.49) in pages of this size, at most
# this many tracks per listing. A batch writer's renamed files are new Plex items (measured
# read-only: every renamed file of five unification batches got a rating key above the batch's
# start), so one listing finds them all instead of one ``file=`` query each.
_NEW_TRACK_PAGE_SIZE: Final = 500
_NEW_TRACK_MAX_TRACKS: Final = 4_000
_MAX_PARALLEL_TITLE_QUERIES: Final = 4
_TRACK_FIELDS: Final = (
    "ratingKey,parentRatingKey,grandparentRatingKey,title,grandparentTitle,originalTitle,parentTitle,"
    "originallyAvailableAt,year,thumb,parentThumb,updatedAt,file"
)
# 0.7.44: album containers. One page of 1,000 albums is about 0.3 MB with these fields.
_ALBUM_FIELDS: Final = (
    "ratingKey,parentRatingKey,parentTitle,title,year,guid,addedAt,updatedAt,viewCount,"
    "userRating,lastViewedAt,originallyAvailableAt,type,thumb"
)
# 0.8.1: Plex's own log download (Settings > Troubleshooting > Download Logs), read
# for the database-backup task's runs, and its scheduled tasks.
MAX_PLEX_LOG_DOWNLOAD_BYTES: Final = 64 * 1024 * 1024
_ALBUM_PAGE_SIZE: Final = PLEX_MAX_PAGE_SIZE
_MAX_ALBUMS: Final = 1_000_000
_MAX_ARTIST_ALBUMS: Final = 10_000
# 0.7.46: the artist catalog (artist names): rating key, exact title, agent guid, album count.
_ARTIST_FIELDS: Final = "ratingKey,title,guid,childCount,type"
_MAX_ARTISTS: Final = 1_000_000
# 0.7.62: an artist item as a repair binds it. ``name`` and ``locked`` are the attributes of the
# ``Field`` elements Plex adds for locked fields (measured read-only: with a
# restricted ``includeFields`` the elements stay but lose these attributes unless named here).
_ARTIST_DETAIL_FIELDS: Final = "ratingKey,title,titleSort,guid,type,name,locked"
# 0.7.62: the track catalog of the artist audit: which artist and album hold each file.
_MEMBERSHIP_FIELDS: Final = "ratingKey,parentRatingKey,grandparentRatingKey,type,file"
_MEMBERSHIP_PAGE_SIZE: Final = PLEX_MAX_PAGE_SIZE
_MAX_ARTIST_MEMBERSHIP: Final = 200_000
# 0.8.64: the whole-library plays read (``iter_track_plays``): each track's rating key, the
# token's account's play count, last played time and rating, and its files, one page at a time
# (never in parallel). 1,000 per page keeps every answer well under the response bound.
_PLAYS_FIELDS: Final = "ratingKey,type,viewCount,lastViewedAt,userRating,file"
PLEX_PLAYS_PAGE_SIZE: Final = 1_000
# 0.8.64: the server's play history (``iter_play_history``), newest first, every account's
# plays of the music library (an owner's token lists them all).
PLEX_HISTORY_PAGE_SIZE: Final = 1_000
_MAX_HISTORY_ENTRIES: Final = 5_000_000
# 0.7.45: playlist entries carry Media/Part, about 2 KB each; 500 per page stays far below the
# response bound.
_PLAYLIST_PAGE_SIZE: Final = 500
# Even a page of 20-digit keys fits a short, URL-encoded Plex command.
PLAYLIST_APPEND_PAGE: Final = 250
_MAX_PLAYLIST_ITEMS: Final = _MAX_TRACKS
MAX_PLEX_PLAYLIST_ITEMS: Final = _MAX_PLAYLIST_ITEMS
_EDITABLE_TRACK_FIELDS: Final = frozenset({"title", "artist", "album_artist", "album", "date"})
# 0.7.98 part A: a listener's user data on a track.
_LIBRARY_IDENTIFIER: Final = "com.plexapp.plugins.library"
_USER_TAG_KINDS: Final = frozenset({"collection", "label", "mood", "genre"})
_USER_TAG_ELEMENTS: Final[Mapping[str, str]] = {
    "Collection": "collection",
    "Label": "label",
    "Mood": "mood",
    "Genre": "genre",
}
# Guid prefixes of an online music-agent match (0.7.21): the Plex Music agent ("plex://artist/..."),
# MusicBrainz ("mbid://...", example: the local artist "Alan O\u2019Day" matched to "Dan O'Day")
# and the legacy Last.fm and Plex Music agents. A local identity ("local://",
# "tv.plex.agents.none://", "com.plexapp.agents.none://", "com.plexapp.agents.localmedia://")
# is never an agent match.
_PLEX_ONLINE_AGENT_GUID_PREFIXES: Final = (
    "plex://",
    "mbid://",
    "com.plexapp.agents.lastfm://",
    "com.plexapp.agents.plexmusic://",
)
_PLEX_PATH_PUNCTUATION: Final = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u02bc": "'",
        "\uff07": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\uff02": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\ufe58": "-",
        "\ufe63": "-",
        "\uff0d": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u202f": " ",
    }
)


class PlexIntegrationError(RuntimeError):
    """A Plex request or mapping failed without exposing credentials."""

    # The HTTP status that Plex answered with. None: it was no such answer.
    status: int | None = None


type PlexUnavailableCause = Literal[
    "timeout",
    "connection_refused",
    "connection_reset",
    "connection_failed",
    "incomplete_response",
    "http_429",
    "http_502",
    "http_503",
    "http_504",
]
_TRANSIENT_HTTP_STATUSES: Final = frozenset({429, 502, 503, 504})


class PlexUnavailableError(PlexIntegrationError):
    """Plex did not answer (0.7.58): a timeout, a refused, reset or failed connection, an
    incomplete response, or HTTP 429/502/503/504. Retrying a read later may succeed.

    ``cause`` names which; ``attempts`` is how many times the read was sent (1 without retry).
    """

    def __init__(self, message: str, *, cause: PlexUnavailableCause, attempts: int = 1) -> None:
        super().__init__(message)
        self.cause: PlexUnavailableCause = cause
        self.attempts = attempts


def _unavailable_error(exc: BaseException, timeout: float) -> PlexUnavailableError:
    """Name what "unavailable" was: the bare 0.7.57 message hid a timeout from a refusal."""

    reason: object = exc
    if isinstance(exc, URLError) and isinstance(exc.reason, BaseException):
        reason = exc.reason
    cause: PlexUnavailableCause
    if isinstance(reason, TimeoutError):
        cause, detail = "timeout", f"no response within {timeout:g} s"
    elif isinstance(reason, ConnectionRefusedError):
        cause, detail = "connection_refused", "connection refused"
    elif isinstance(reason, (ConnectionResetError, ConnectionAbortedError)):
        cause, detail = "connection_reset", "connection reset"
    elif isinstance(reason, http.client.HTTPException):
        cause, detail = "incomplete_response", "incomplete response"
    else:
        cause, detail = "connection_failed", "connection failed"
    return PlexUnavailableError(f"Plex server is unavailable ({detail}).", cause=cause)


# 0.8.64 (review T1011d): set while the plays read asks the admin check
# (:meth:`PlexClient.token_is_admin`), whose refusal says nothing about the token.
_ADMIN_PROBE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "mp3_cleaner_plex_admin_probe", default=False
)


def _http_error(code: int) -> PlexIntegrationError:
    message = f"Plex rejected the request with HTTP {code}."
    if code == 401 and not _ADMIN_PROBE.get():
        # 0.8.x (unreleased): a refused token is ``system.status``'s
        # ``provider_credentials`` attention item (Settings > Plex > Store Token…), as a refused
        # AcoustID or Discogs key is; Plex requests already fail at once, so none is paused.
        CREDENTIALS.rejected(
            "plex", secret=None, reason="token refused (HTTP 401)", http_status=401
        )
    if code in _TRANSIENT_HTTP_STATUSES:
        return PlexUnavailableError(message, cause=cast("PlexUnavailableCause", f"http_{code}"))
    if code in {401, 403}:
        return PlexAccessRefusedError(message, status=code)
    kind = {404: PlexNotFoundError, 410: PlexGoneError}.get(code, PlexIntegrationError)
    error = kind(message)
    error.status = code
    return error


class PlexNotFoundError(PlexIntegrationError):
    """The server explicitly returned HTTP 404 for this resource."""


class PlexGoneError(PlexIntegrationError):
    """The server explicitly returned HTTP 410 for this resource."""


class PlexAccessRefusedError(PlexIntegrationError):
    """0.8.64: Plex refused the request for this token (HTTP 401 or 403): the token may not
    read it (a play history of another account's plays, for one)."""

    def __init__(self, message: str, *, status: int) -> None:
        super().__init__(message)
        self.status = status


class PlexListingChangedError(PlexIntegrationError):
    """0.8.64: a paged listing changed while it was read (a page repeated part of an earlier
    one, or the total moved), so the pages may have missed entries: never taken as complete."""


class PlexListingUnprovenError(PlexIntegrationError):
    """0.8.64 (review T1011e): a history answer that doesn't show it is whole: a page without
    its rows (no ``Metadata`` and no explicit size or total of 0), a ``size`` other than its
    rows, or, where the whole history must be proven, no ``totalSize``
    (:class:`PlexListingTotalMissingError`)."""


class PlexListingTotalMissingError(PlexListingUnprovenError):
    """0.8.64 (review T1011g): a history page without its ``totalSize`` where the whole history
    must be proven: a server that leaves it out does so on every read (unlike a page that didn't
    hold its rows, which may be a passing problem)."""


def _next_offset(
    container: Mapping[str, Any], offset: int, page_size: int, received: int, what: str
) -> int | None:
    """0.8.64: where the next page of a paged listing starts, None at its end.

    Plex may return fewer entries than asked for. When the answer names its window
    (``offset``, ``totalSize``), the listing goes on until the total; the window must be the one
    asked for, and a page before the end must hold entries. Without a total (Plex leaves the
    sizes out when the fields are restricted) a short page ends the listing."""

    returned = _optional_integer(container.get("offset"))
    if returned is not None and returned != offset:
        raise PlexIntegrationError(f"Plex returned another part of the {what} than asked for.")
    total = _optional_integer(container.get("totalSize"))
    following = offset + received
    if total is not None:
        if following >= total:
            return None
        if received <= 0:
            raise PlexIntegrationError(f"Plex stopped listing the {what} before its end.")
        return following
    return None if received < page_size else following


@dataclass(frozen=True, slots=True)
class PlexReadRetryPolicy:
    """How often and how long a busy Plex read is retried (settings ``plex_read_retry_*``)."""

    attempts: int = 4
    window_seconds: float = 120.0
    initial_delay_seconds: float = 2.0
    max_delay_seconds: float = 15.0

    def __post_init__(self) -> None:
        if not 1 <= self.attempts <= 10:
            raise ValueError("Plex read attempts must be between 1 and 10.")
        if self.window_seconds < 0 or self.initial_delay_seconds < 0:
            raise ValueError("Plex retry times must not be negative.")


class PlexReadRetry:
    """Bounded retry, with exponential backoff, of one operation's Plex reads (0.7.58).

    Only reads (``GET`` requests answered with a JSON container) are retried, and only when
    Plex did not answer (:class:`PlexUnavailableError`); a refused request (HTTP 401, 404,
    500 ...) or an unreadable answer is never sent again, and nothing that changes Plex (a
    metadata edit, an artwork upload, a merge, a scan request) ever is. The delays double from
    ``initial_delay_seconds`` up to ``max_delay_seconds``. The window starts at the
    operation's first unanswered read: no retry starts after it closes, and from then on every
    unanswered read of the operation fails at once (a breaker for the rest of the operation,
    so a server that is down costs one window, not one per request). The reads' own
    parallelism is unchanged. Thread-safe; ``document()`` reports what happened.
    """

    def __init__(
        self,
        policy: PlexReadRetryPolicy | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.policy = policy or PlexReadRetryPolicy()
        self._sleep = sleep
        self._clock = clock
        self._lock = Lock()
        self._deadline: float | None = None
        self._window_closed = False
        self.reads = 0
        self.sent = 0
        self.retried_reads = 0
        self.recovered_reads = 0
        self.failed_reads = 0
        self.waited_seconds = 0.0
        self.causes: dict[str, int] = {}

    def run[T](self, call: Callable[[], T]) -> T:
        attempt = 1
        started = self._clock()
        while True:
            with self._lock:
                self.sent += 1
            try:
                result = call()
            except PlexUnavailableError as exc:
                delay = self._retry_delay(attempt, exc.cause)
                if delay is None:
                    raise self._gave_up(exc, attempt, started) from exc
                with work_wait.waiting(work_wait.PLEX, retry=delay):
                    self._sleep(delay)
                with self._lock:
                    self.waited_seconds += delay
                    if attempt == 1:
                        self.retried_reads += 1
                attempt += 1
                continue
            with self._lock:
                self.reads += 1
                if attempt > 1:
                    self.recovered_reads += 1
            return result

    def _retry_delay(self, attempt: int, cause: str) -> float | None:
        policy = self.policy
        now = self._clock()
        with self._lock:
            self.causes[cause] = self.causes.get(cause, 0) + 1
            if self._deadline is None:
                self._deadline = now + policy.window_seconds
            if attempt >= policy.attempts or self._window_closed:
                return None
            delay = min(
                policy.max_delay_seconds, policy.initial_delay_seconds * float(1 << (attempt - 1))
            )
            if now + delay > self._deadline:
                self._window_closed = True
                return None
            return delay

    def _gave_up(
        self, exc: PlexUnavailableError, attempt: int, started: float
    ) -> PlexUnavailableError:
        with self._lock:
            self.reads += 1
            self.failed_reads += 1
            window_closed = self._window_closed
        if attempt == 1 and self.policy.attempts == 1:
            return exc
        elapsed = self._clock() - started
        return PlexUnavailableError(
            f"{exc} Gave up after {attempt} attempt(s) over {elapsed:.0f} s"
            + (" (the retry window had closed)." if window_closed else "."),
            cause=exc.cause,
            attempts=attempt,
        )

    def document(self) -> dict[str, Any]:
        with self._lock:
            return {
                "attempts_per_read": self.policy.attempts,
                "window_seconds": self.policy.window_seconds,
                "reads": self.reads,
                "requests_sent": self.sent,
                "retried_reads": self.retried_reads,
                "recovered_reads": self.recovered_reads,
                "failed_reads": self.failed_reads,
                "waited_seconds": round(self.waited_seconds, 3),
                "unavailable_causes": dict(sorted(self.causes.items())),
                "window_closed": self._window_closed,
            }


@dataclass(frozen=True, slots=True)
class PlexServerStatus:
    name: str
    version: str
    machine_identifier: str
    authenticated: bool
    # 0.8.64: the root reports the server is signed in to Plex (``myPlexSigninState`` "ok"
    # and ``myPlex`` not false); None when the status did not come from the root.
    signed_in: bool | None = None


# 0.7.69: the Plex activities (``GET /activities``) that index files: a library section scan,
# whole or of one folder (``/library/sections/<key>/refresh[?path=]``). Metadata refreshes, agent
# matches and media analysis are other activities and are not waited for as a scan.
PLEX_SCAN_ACTIVITY_PREFIXES: Final = ("library.update.section",)


@dataclass(frozen=True, slots=True)
class PlexActivity:
    """One running Plex server activity (``GET /activities``, 0.7.69)."""

    uuid: str
    activity_type: str
    title: str | None
    subtitle: str | None
    progress: int | None
    library_key: str | None

    @property
    def is_scan(self) -> bool:
        return self.activity_type.startswith(PLEX_SCAN_ACTIVITY_PREFIXES)

    def document(self) -> dict[str, Any]:
        return {
            "uuid": self.uuid,
            "type": self.activity_type,
            "title": self.title,
            "subtitle": self.subtitle,
            "progress": self.progress,
            "library_key": self.library_key,
        }


@dataclass(frozen=True, slots=True)
class PlexLibrary:
    key: str
    title: str
    library_type: str
    locations: tuple[str, ...]
    prefer_local_metadata: bool | None = None


@dataclass(frozen=True, slots=True)
class PlexTrack:
    rating_key: str
    file_path: str
    title: str | None
    artist: str | None
    album: str | None
    date: str | None
    has_artwork: bool
    artwork_path: str | None = None
    file_paths: tuple[str, ...] = ()
    matched_path: str | None = None
    match_strategy: str | None = None
    parent_rating_key: str | None = None
    album_artist: str | None = None
    artist_rating_key: str | None = None
    # 0.9.10: when Plex last read or changed the item, as a Unix time in seconds.
    updated_at: int | None = None
    track_number: int | None = None
    duration_ms: int | None = None

    def __post_init__(self) -> None:
        # Plex omits the track-specific ``originalTitle`` override when Artist inherits the
        # album hierarchy artist. Old serialized selections likewise predate ``album_artist``.
        # Treat an omitted value as the effective artist without erasing a distinct value that
        # Plex returned explicitly.
        if self.album_artist is None:
            object.__setattr__(self, "album_artist", self.artist)


@dataclass(frozen=True, slots=True)
class PlexArtist:
    """One Plex artist (album-artist container) with its agent match guid (0.7.19)."""

    rating_key: str
    title: str | None
    guid: str | None
    # 0.7.46: the number of albums Plex lists under the artist (``childCount``), when read.
    album_count: int | None = None

    @property
    def agent_matched(self) -> bool:
        """Plex's online music agent matched this artist to an online identity."""

        return bool(
            self.guid and self.guid.strip().casefold().startswith(_PLEX_ONLINE_AGENT_GUID_PREFIXES)
        )


@dataclass(frozen=True, slots=True)
class PlexArtistDetails:
    """One Plex artist item as a repair binds it (0.7.62).

    ``title`` and ``title_sort`` are exactly what Plex stores (no whitespace folding), ``None``
    when Plex omits them (an absent sort title sorts by the title). ``title_locked`` and
    ``title_sort_locked`` are Plex's field locks (``Field`` elements): a locked field keeps its
    value when the agent refreshes the artist.
    """

    rating_key: str
    title: str | None
    title_sort: str | None
    guid: str | None
    title_locked: bool = False
    title_sort_locked: bool = False

    @property
    def agent_matched(self) -> bool:
        """Plex's online music agent matched this artist to an online identity."""

        return bool(
            self.guid and self.guid.strip().casefold().startswith(_PLEX_ONLINE_AGENT_GUID_PREFIXES)
        )

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "title": self.title,
            "title_sort": self.title_sort,
            "guid": self.guid,
            "agent_matched": self.agent_matched,
            "title_locked": self.title_locked,
            "title_sort_locked": self.title_sort_locked,
        }


def _musicbrainz_ids(values: Sequence[str | None]) -> tuple[str, ...]:
    """The MusicBrainz ids among guids (``mbid://<id>``), lower case, each once."""

    found: dict[str, None] = {}
    for value in values:
        if not value:
            continue
        text = value.strip()
        if text.casefold().startswith("mbid://"):
            identifier = text[len("mbid://") :].strip().strip("/").casefold()
            if identifier:
                found.setdefault(identifier, None)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class PlexAgentIdentity:
    """An artist item's agent guid and the external ids Plex lists for it (0.7.97 part B)."""

    rating_key: str
    title: str | None
    guid: str | None
    external_ids: tuple[str, ...] = ()

    @property
    def agent_matched(self) -> bool:
        return bool(
            self.guid and self.guid.strip().casefold().startswith(_PLEX_ONLINE_AGENT_GUID_PREFIXES)
        )

    @property
    def musicbrainz_ids(self) -> tuple[str, ...]:
        """The MusicBrainz artist ids of the match (an ``mbid://`` guid or external id)."""

        return _musicbrainz_ids((self.guid, *self.external_ids))

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "title": self.title,
            "guid": self.guid,
            "agent_matched": self.agent_matched,
            "external_ids": list(self.external_ids),
            "musicbrainz_ids": list(self.musicbrainz_ids),
        }


@dataclass(frozen=True, slots=True)
class PlexMatchCandidate:
    """One agent entry Plex's Fix Match search lists for an item (0.7.97 part B)."""

    guid: str
    name: str | None
    year: int | None
    score: int | None
    external_ids: tuple[str, ...] = ()
    # 0.7.98 part B: the entry's summary when Plex lists one (bounded); weighed
    # like a MusicBrainz disambiguation when MusicBrainz says nothing about the entry.
    summary: str | None = None

    @property
    def musicbrainz_ids(self) -> tuple[str, ...]:
        return _musicbrainz_ids((self.guid, *self.external_ids))

    def document(self) -> dict[str, Any]:
        return {
            "guid": self.guid,
            "name": self.name,
            "year": self.year,
            "score": self.score,
            "external_ids": list(self.external_ids),
            "musicbrainz_ids": list(self.musicbrainz_ids),
            "summary": self.summary,
        }


def _external_ids(item: Mapping[str, Any]) -> tuple[str, ...]:
    values = item.get("Guid", [])
    if not isinstance(values, list):
        return ()
    return tuple(
        str(entry["id"]).strip()
        for entry in values
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip()
    )[:32]


@dataclass(frozen=True, slots=True)
class PlexItemPlays:
    """0.8.64: one track's plays for the token's account: its rating key, play count
    (``viewCount``, 0 when Plex omits it), last played time (``lastViewedAt``, Unix seconds) and
    its files in Plex's order (an item with several parts names each), and the account's rating
    (``userRating``, 0-10; None when it is unrated)."""

    rating_key: str
    view_count: int
    last_viewed_at: int | None
    file_paths: tuple[str, ...]
    user_rating: float | None = None


@dataclass(frozen=True, slots=True)
class PlexPlay:
    """0.8.64: one entry of the server's play history: its id (``historyKey``), the account
    that played it (``accountID``), the item played (``ratingKey``) and when (``viewedAt``)."""

    history_id: str
    account_id: int
    rating_key: str
    viewed_at: int


@dataclass(frozen=True, slots=True)
class PlexAccount:
    """0.8.64: one account of the server (``/accounts``): its id and name."""

    account_id: int
    name: str


@dataclass(frozen=True, slots=True)
class PlexTrackMembership:
    """Which Plex artist (and album) holds one track, and its files (0.7.62)."""

    rating_key: str
    artist_rating_key: str | None
    album_rating_key: str | None
    file_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlexAlbum:
    """One Plex album container (0.7.44): its artist, title, year, agent guid and album-level
    user data (play count, rating) that a merge does not carry over from a duplicate."""

    rating_key: str
    title: str
    artist_rating_key: str | None
    artist_title: str | None
    year: int | None = None
    guid: str | None = None
    added_at: int | None = None
    updated_at: int | None = None
    view_count: int | None = None
    user_rating: float | None = None
    last_viewed_at: int | None = None
    originally_available_at: str | None = None
    # 0.8.1: the album's poster reference (``/library/metadata/<k>/thumb/<ts>``),
    # None when Plex has none.
    thumb: str | None = None


@dataclass(frozen=True, slots=True)
class PlexPoster:
    """0.8.1: one poster Plex lists for an item (``GET
    /library/metadata/<k>/posters``): ``rating_key`` is the poster's own reference
    (``upload://posters/...``, ``metadata://posters/...`` or an agent URL), which ``PUT
    /library/metadata/<k>/poster?url=`` selects again."""

    rating_key: str
    key: str | None
    selected: bool
    provider: str | None
    thumb: str | None

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "key": self.key,
            "selected": self.selected,
            "provider": self.provider,
        }


@dataclass(frozen=True, slots=True)
class PlexArtistPosterItem:
    """Exact artist identity and current thumbnail in the configured Plex section."""

    rating_key: str
    title: str | None
    musicbrainz_ids: tuple[str, ...]
    thumb: str


@dataclass(frozen=True, slots=True)
class PlexPlaylist:
    """One audio playlist (0.7.45). Smart playlists are rules, not entries, and are never
    edited. ``guid`` (0.9.12): Plex's lasting name for it, which no other server uses."""

    rating_key: str
    title: str
    smart: bool
    leaf_count: int | None = None
    guid: str | None = None


@dataclass(frozen=True, slots=True)
class PlaylistIdentity:
    """Bind the server's playlist ID, name, kind and count independently of play history."""

    rating_key: str
    title: str
    static_audio: bool
    count: int | None
    stable_digest: str
    digest: str = dataclass_field(compare=False)


@dataclass(frozen=True, slots=True)
class PlexPlaylistItem:
    """One entry of a playlist, in order (0.7.45): the entry id and the item it points at."""

    playlist_item_id: int
    rating_key: str
    guid: str | None
    title: str | None
    artist: str | None
    file_paths: tuple[str, ...]
    # 0.9.11: shown for a song the Library doesn't hold. They say nothing about the entry.
    album: str | None = dataclass_field(default=None, compare=False)
    album_artist: str | None = dataclass_field(default=None, compare=False)
    seconds: float | None = dataclass_field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class PlexNewTracks:
    """The tracks Plex created after a rating key, newest first (0.7.59).

    ``complete`` is true when the listing reached a track at or below that key (or the end of
    the library) in descending key order, so no track created after it is missing; false when
    the listing stopped at its bound or Plex did not return the keys in descending order (the
    tracks it returned above the key are still genuine, only the absence of others is
    unproven). ``pages`` is the number of listing requests sent.
    """

    tracks: tuple[PlexTrack, ...]
    complete: bool
    pages: int


@dataclass(frozen=True, slots=True)
class PlexMetadataComparison:
    source_path: str
    plex_path: str
    rating_key: str | None
    status: str
    differences: Mapping[str, tuple[str | None, str | None]]
    match_strategy: str | None = None
    match_diagnostic: str | None = None


Transport = Callable[[str, str, Mapping[str, str], float, int], bytes]
UploadTransport = Callable[[str, str, Mapping[str, str], float, int, bytes], bytes]
LookupProgress = Callable[[int, int | None, str], None]


class _NoRedirectHandler(HTTPRedirectHandler):
    """Keep the Plex token on the configured origin."""

    def redirect_request(
        self,
        _request: Request,
        _file_pointer: object,
        _code: int,
        _message: str,
        _headers: object,
        _new_url: str,
    ) -> None:
        return None


class PlexPathMapper:
    """Map a bounded Windows library root to its Plex-host-local POSIX root."""

    def __init__(self, windows_root: str, plex_root: str) -> None:
        self.windows_root = PureWindowsPath(windows_root)
        self.plex_root = PurePosixPath(plex_root)
        # Local paths come back in the root's own spelling: a POSIX host (CI) may name a POSIX
        # library root, which Windows keeps refusing.
        self._local_root: PurePath = self.windows_root
        if not self.windows_root.is_absolute():
            if os.name == "nt" or not PurePosixPath(windows_root).is_absolute():
                raise ValueError("The Windows Plex mapping root must be absolute.")
            self._local_root = PurePosixPath(windows_root)
        if not self.plex_root.is_absolute() or ".." in self.plex_root.parts:
            raise ValueError("The Plex server mapping root must be an absolute safe path.")

    def to_plex(self, source: Path | str) -> str:
        candidate = PureWindowsPath(str(source))
        root_parts = self.windows_root.parts
        candidate_parts = candidate.parts
        if len(candidate_parts) < len(root_parts) or tuple(
            part.casefold() for part in candidate_parts[: len(root_parts)]
        ) != tuple(part.casefold() for part in root_parts):
            raise PlexIntegrationError("The selected file is outside the configured Plex mapping.")
        relative = candidate_parts[len(root_parts) :]
        if any(part in {"", ".", ".."} for part in relative):
            raise PlexIntegrationError("The selected file has an unsafe Plex-relative path.")
        return str(self.plex_root.joinpath(*relative))

    def to_windows(self, plex_path: str) -> PurePath | None:
        """Map a Plex-host path below the configured root back to its Windows path (0.7.19).

        The supported QNAP volume alias (``/share/CACHEDEVn_DATA/<share>`` for ``/share/<share>``)
        maps like the configured root. Any other path, or an unsafe one, returns ``None``.
        """

        parts = _qnap_alias_parts(PurePosixPath(_normalize_plex_path(plex_path)).parts)
        root = _qnap_alias_parts(self.plex_root.parts)
        if len(parts) <= len(root) or tuple(part.casefold() for part in parts[: len(root)]) != (
            tuple(part.casefold() for part in root)
        ):
            return None
        relative = parts[len(root) :]
        if any(part in {"", ".", ".."} for part in relative):
            return None
        return self._local_root.joinpath(*relative)


DistinctFileProbe = Callable[[str, str], bool]


class PlexLocalFileProbe:
    """Tell a folded Plex path match apart from a different local file (0.7.19).

    Two files can differ only by typography (a U+2019 or a plain apostrophe, a U+2010 hyphen,
    letter case) and Windows keeps both. Plex path folding treats their paths as one file, so a
    renamed copy was bound to the original's Plex item, whose metadata every later sync then
    overwrote.
    ``is_distinct_file(expected, item)`` maps both Plex paths back to local paths and reports
    whether the item's exact spelling is a separate existing file (or cannot be checked, which
    fails closed). Directory listings are cached for the probe's lifetime.
    """

    def __init__(
        self,
        to_local: Callable[[str], PurePath | None] | None,
        *,
        list_directory: Callable[[PurePath], Iterable[str]] | None = None,
    ) -> None:
        self._to_local = to_local
        self._list_directory = list_directory or (lambda directory: os.listdir(str(directory)))
        self._listings: dict[str, frozenset[str] | None] = {}
        self._lock = Lock()

    def is_distinct_file(self, expected_plex_path: str, item_plex_path: str) -> bool:
        expected = _normalize_plex_path(expected_plex_path)
        item = _normalize_plex_path(item_plex_path)
        if expected == item:
            return False
        if self._to_local is None:
            return True
        local_expected = self._to_local(expected)
        local_item = self._to_local(item)
        if local_expected is None or local_item is None:
            return True
        expected_parts = tuple(_nfc(part) for part in local_expected.parts)
        item_parts = tuple(_nfc(part) for part in local_item.parts)
        if len(expected_parts) != len(item_parts):
            return True
        first = next(
            (
                index
                for index, (left, right) in enumerate(zip(expected_parts, item_parts, strict=True))
                if left != right
            ),
            None,
        )
        if first is None:
            # One local spelling (for example the QNAP volume alias of the same file).
            return False
        if first == 0:
            return True
        directory = type(local_expected)(*local_expected.parts[:first])
        names = self._names(directory)
        if names is None:
            return True
        if item_parts[first] not in names:
            # The item's spelling is gone: a genuinely renamed source that Plex has not rescanned.
            return False
        if (
            expected_parts[first] not in names
            and expected_parts[first].casefold() == item_parts[first].casefold()
        ):
            # A case-insensitive directory lists the same entry in the item's spelling.
            return False
        current = directory / local_item.parts[first]
        for part in item_parts[first + 1 :]:
            names = self._names(current)
            if names is None:
                return True
            if part not in names:
                return False
            current = current / part
        return True

    def _names(self, directory: PurePath) -> frozenset[str] | None:
        key = str(directory)
        with self._lock:
            if key in self._listings:
                return self._listings[key]
        try:
            names: frozenset[str] | None = frozenset(
                _nfc(name) for name in self._list_directory(directory)
            )
        except OSError:
            names = None
        with self._lock:
            self._listings[key] = names
        return names


def plex_track_is_same_file(
    expected_plex_path: str,
    track: PlexTrack,
    distinct_file: DistinctFileProbe | None,
) -> bool:
    """A resolved track may stand for the expected file: exact spelling, or a folded path
    whose Plex spelling is not another existing local file (0.7.19)."""

    paths = _track_file_paths(track)
    if expected_plex_path in paths:
        return True
    expected = _normalize_plex_path(expected_plex_path)
    if any(_normalize_plex_path(path) == expected for path in paths):
        return True
    equivalent = [path for path in paths if plex_paths_equivalent(expected, path)]
    if not equivalent:
        return False
    return distinct_file is None or any(not distinct_file(expected, path) for path in equivalent)


class PlexClient:
    """Small direct Plex API client with strict bounds and sanitized failures."""

    def __init__(
        self,
        server_url: str,
        *,
        token: str | None = None,
        timeout_seconds: float = 10.0,
        transport: Transport | None = None,
        upload_transport: UploadTransport | None = None,
        read_retry: PlexReadRetry | None = None,
    ) -> None:
        self.server_url = _validated_server_url(server_url)
        self._token = token.strip() if token and token.strip() else None
        self._timeout = max(1.0, min(float(timeout_seconds), 60.0))
        self._transport = transport or _urllib_transport
        self._upload_transport = upload_transport or _urllib_upload_transport
        self._read_retry = read_retry
        self._cancel_requested: Callable[[], bool] | None = None
        self.field_recorder: Recorder | None = None
        self._request_lock = Lock()

    def with_request_guard(self, cancelled: Callable[[], bool]) -> PlexClient:
        """A private cancellable client. All pages, retries and uploads use the same gate."""

        clone = copy.copy(self)
        clone._cancel_requested = cancelled
        clone._request_lock = Lock()
        return clone

    def _send(self, send: Callable[[], bytes]) -> bytes:
        if self._cancel_requested is None:
            return _observed(send)
        with self._request_lock:
            if self._cancel_requested():
                raise PlexIntegrationError("Plex synchronization cancelled.")
            return _observed(send)

    @property
    def read_retry(self) -> PlexReadRetry | None:
        """The bounded retry of this client's reads (0.7.58), ``None`` when reads are sent once."""

        return self._read_retry

    def with_read_retry(self, retry: PlexReadRetry | None) -> PlexClient:
        """A client for the same server and token whose reads use ``retry`` (0.7.58)."""

        clone = copy.copy(self)
        clone._read_retry = retry
        return clone

    def status(self) -> PlexServerStatus:
        container = self._container("/")
        return PlexServerStatus(
            name=_text(container.get("friendlyName")) or "Plex Media Server",
            version=_text(container.get("version")) or "unknown",
            machine_identifier=_text(container.get("machineIdentifier")) or "unknown",
            authenticated=bool(self._token),
            signed_in=_signed_in(container),
        )

    def list_music_libraries(self) -> tuple[PlexLibrary, ...]:
        container = self._container("/library/sections")
        directories = container.get("Directory", [])
        if not isinstance(directories, list):
            raise PlexIntegrationError("Plex returned an invalid library response.")
        libraries: list[PlexLibrary] = []
        for item in directories:
            if not isinstance(item, dict) or item.get("type") not in {"artist", "music"}:
                continue
            locations = item.get("Location", [])
            libraries.append(
                PlexLibrary(
                    key=_required_text(item.get("key"), "library key"),
                    title=_required_text(item.get("title"), "library title"),
                    library_type=_text(item.get("type")) or "artist",
                    locations=tuple(
                        path
                        for entry in locations
                        if isinstance(entry, dict)
                        and (path := _path_text(entry.get("path"))) is not None
                    ),
                    # Plex does not reliably expose this agent preference in the section list.
                    prefer_local_metadata=None,
                )
            )
        return tuple(libraries)

    def list_tracks(
        self,
        library_key: str,
        *,
        wanted_paths: set[str] | None = None,
        title: str | None = None,
        file_path: str | None = None,
        folder: str | None = None,
        max_pages: int | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        progress: LookupProgress | None = None,
        catalog_page: Callable[[list[PlexTrack], bool], None] | None = None,
    ) -> tuple[PlexTrack, ...]:
        """Tracks of a music library, paged; filtered by title, file or (0.7.58) folder.

        ``file_path`` and ``folder`` use Plex's ``file=`` filter, a case-insensitive substring
        match: a folder (sent with its trailing ``/``) returns every track below it.
        ``max_pages`` bounds the requests of one call (``None``: until the end or until every
        wanted path is found).
        A catalog observer receives each page and whether it reached the end. Without
        a path filter the observer consumes the tracks instead of returning them all.
        """

        key = _safe_identifier(library_key, "library key")
        if max_pages is not None and max_pages < 1:
            raise ValueError("A Plex track listing reads at least one page.")
        if folder is not None and file_path is not None:
            raise ValueError("A Plex track listing filters by one file or one folder.")
        wanted = None if wanted_paths is None else {_plex_path_key(path) for path in wanted_paths}
        remaining = set(wanted or ())
        catalog_total: int | None = None
        wanted_equivalent = (
            None
            if wanted_paths is None
            else {_plex_path_identity_key(path) for path in wanted_paths}
        )
        wanted_names = (
            None if wanted_paths is None else {_plex_filename_key(path) for path in wanted_paths}
        )
        wanted_equivalent_names = (
            None
            if wanted_paths is None
            else {_plex_filename_identity_key(path) for path in wanted_paths}
        )
        found: list[PlexTrack] = []
        offset = 0
        pages = 0
        while offset < _MAX_TRACKS:
            if is_cancelled is not None and is_cancelled():
                break
            if max_pages is not None and pages >= max_pages:
                break
            pages += 1
            query_values: dict[str, str | int] = {
                "type": 10,
                "includeFields": _TRACK_FIELDS,
                # PMS API 1.x treats includeElements as an allow-list. Request Part explicitly;
                # otherwise a server may return Media containers without the file paths needed
                # for an exact match.
                "includeElements": "Media,Part",
            }
            if title is not None:
                clean_title = " ".join(title.split()).strip()
                if not clean_title or len(clean_title) > 500:
                    raise ValueError("Plex track title filter is invalid.")
                query_values["title"] = clean_title
            if file_path is not None:
                clean_file_path = _normalize_plex_path(file_path)
                if (
                    not PurePosixPath(clean_file_path).is_absolute()
                    or ".." in PurePosixPath(clean_file_path).parts
                    or len(clean_file_path) > 4_000
                ):
                    raise ValueError("Plex track file filter is invalid.")
                query_values["file"] = clean_file_path
            if folder is not None:
                clean_folder = _normalize_plex_path(folder)
                folder_path = PurePosixPath(clean_folder)
                if (
                    not folder_path.is_absolute()
                    or len(folder_path.parts) < 2
                    or ".." in folder_path.parts
                    or len(clean_folder) > 4_000
                ):
                    raise ValueError("Plex track folder filter is invalid.")
                # The trailing separator keeps "Album" from also matching "Album (Deluxe)".
                query_values["file"] = clean_folder.rstrip("/") + "/"
            query = urlencode(query_values)
            container = self._container(
                f"/library/sections/{key}/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(_PAGE_SIZE),
                },
            )
            if is_cancelled is not None and is_cancelled():
                break
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid track response.")
            page: list[PlexTrack] = []
            for item in metadata:
                if is_cancelled is not None and is_cancelled():
                    return tuple(found)
                track = _parse_track(item) if isinstance(item, dict) else None
                if track is None:
                    continue
                if catalog_page is not None:
                    page.append(track)
                    if wanted is None:
                        continue  # The observer retains identities, not the whole catalog.
                track_paths = _track_file_paths(track)
                if (
                    wanted is None
                    or any(_plex_path_key(path) in wanted for path in track_paths)
                    or (
                        wanted_equivalent is not None
                        and any(
                            _plex_path_identity_key(path) in wanted_equivalent
                            for path in track_paths
                        )
                    )
                    or (
                        wanted_names is not None
                        and any(_plex_filename_key(path) in wanted_names for path in track_paths)
                    )
                    or (
                        wanted_equivalent_names is not None
                        and any(
                            _plex_filename_identity_key(path) in wanted_equivalent_names
                            for path in track_paths
                        )
                    )
                ):
                    found.append(track)
                    if wanted is not None:
                        remaining.difference_update(_plex_path_key(path) for path in track_paths)
            size = _integer(container.get("size"), len(metadata))
            if catalog_page is not None:
                reported = container.get("totalSize", catalog_total)
                if (
                    len(page) != len(metadata)
                    or size != len(metadata)
                    or container.get("offset", offset) != offset
                    or (
                        reported is not None
                        and (
                            type(reported) is not int
                            or reported < offset + size
                            or (not size and reported != offset)
                            or (catalog_total is not None and reported != catalog_total)
                        )
                    )
                    or (offset + size >= _MAX_TRACKS and reported != offset + size)
                ):
                    raise PlexIntegrationError("Plex returned an invalid track response.")
                catalog_total = reported
                catalog_page(page, size == 0 or reported == offset + size)
            if wanted is not None and not remaining:
                break
            if size <= 0:
                break
            response_offset = _integer(container.get("offset"), offset)
            next_offset = response_offset + size
            if next_offset <= offset:
                raise PlexIntegrationError("Plex repeated a paginated track response.")
            total_value = container.get("totalSize")
            total = (
                total_value
                if isinstance(total_value, int) and not isinstance(total_value, bool)
                else None
            )
            offset = next_offset
            if progress is not None:
                progress(offset, total, "catalog_page")
            # totalSize is explicitly optional in the PMS API. Without it, keep paging until
            # Plex returns an empty page or the wanted physical paths have all been resolved.
            if total is not None and offset >= total:
                break
        return tuple(found)

    def list_tracks_for_paths(
        self,
        library_key: str,
        *,
        path_titles: Mapping[str, str | None],
        is_cancelled: Callable[[], bool] | None = None,
        progress: LookupProgress | None = None,
        allow_catalog_fallback: bool = True,
        allow_title_fallback: bool = False,
        distinct_file: DistinctFileProbe | None = None,
        group_by_folder: bool = True,
        ambiguous: set[str] | None = None,
        catalog_page: Callable[[list[PlexTrack], bool], None] | None = None,
    ) -> tuple[PlexTrack, ...]:
        """Resolve bounded selections by physical path, with safe fallbacks.

        ``distinct_file`` (0.7.19) refuses a folded path match whose Plex path is another
        existing local file; such a path stays unresolved and keeps the fallbacks.

        ``ambiguous`` (0.9.7): receives the requested paths left unresolved because more than
        one Plex item could be the file (normalized Plex paths), so a caller can say so.

        ``group_by_folder`` (0.7.58): Plex's ``file=`` filter is a substring match, so each
        query costs Plex a scan of every media part whatever it asks for. The files that share
        a folder with another requested file are first looked up with one query for that
        folder (one page); of its tracks only those whose path is a requested file's, exactly
        or in letter case and Unicode normalization, become candidates. Every path that pass
        does not resolve gets its own exact-path query as before, so no path is resolved
        differently; a batch of an album's files costs one query instead of one per file.
        """

        ordered_paths = tuple(dict.fromkeys(_normalize_plex_path(path) for path in path_titles))
        wanted = set(ordered_paths)
        if not wanted:
            return ()
        seen_ambiguous: set[str] = set()
        found = self._tracks_for_paths(
            library_key,
            path_titles=path_titles,
            ordered_paths=ordered_paths,
            is_cancelled=is_cancelled,
            progress=progress,
            allow_catalog_fallback=allow_catalog_fallback,
            allow_title_fallback=allow_title_fallback,
            distinct_file=distinct_file,
            group_by_folder=group_by_folder,
            seen_ambiguous=seen_ambiguous,
            catalog_page=catalog_page,
        )
        if ambiguous is not None:
            matched = {track.matched_path for track in found}
            ambiguous.update(path for path in seen_ambiguous if path not in matched)
        return found

    def _tracks_for_paths(
        self,
        library_key: str,
        *,
        path_titles: Mapping[str, str | None],
        ordered_paths: tuple[str, ...],
        is_cancelled: Callable[[], bool] | None,
        progress: LookupProgress | None,
        allow_catalog_fallback: bool,
        allow_title_fallback: bool,
        distinct_file: DistinctFileProbe | None,
        group_by_folder: bool,
        seen_ambiguous: set[str],
        catalog_page: Callable[[list[PlexTrack], bool], None] | None,
    ) -> tuple[PlexTrack, ...]:
        wanted = set(ordered_paths)
        candidates: list[PlexTrack] = []
        direct_paths = ordered_paths
        if group_by_folder and not (is_cancelled is not None and is_cancelled()):
            candidates.extend(
                self._folder_candidates(library_key, ordered_paths, is_cancelled=is_cancelled)
            )
            if candidates:
                resolved_by_folder = _resolve_track_matches(
                    ordered_paths, candidates, distinct_file=distinct_file, ambiguous=seen_ambiguous
                )
                direct_paths = tuple(
                    path for path in ordered_paths if path not in resolved_by_folder
                )
                if progress is not None:
                    progress(len(resolved_by_folder), len(wanted), "exact_path")

        # Physical paths are more authoritative than Plex title/artist metadata. Resolve normal
        # interactive and bulk selections this way first: it avoids paging hundreds of thousands
        # of tracks even when a large Plex library contains incorrect artist or album groupings.
        # (0.7.58: the ``file`` filter is a substring match, not an index lookup: each query
        # costs Plex a pass over every media part, hence the folder pass above.)
        completed_queries = len(ordered_paths) - len(direct_paths)
        for start in range(0, len(direct_paths), _DIRECT_PATH_QUERY_LIMIT):
            if is_cancelled is not None and is_cancelled():
                break
            batch = direct_paths[start : start + _DIRECT_PATH_QUERY_LIMIT]
            workers = min(_MAX_PARALLEL_PATH_QUERIES, len(batch))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="plex-path"
            ) as executor:
                path_requests = {
                    executor.submit(
                        self.list_tracks,
                        library_key,
                        wanted_paths={path},
                        file_path=path,
                        is_cancelled=is_cancelled,
                    ): path
                    for path in batch
                }
                for future in as_completed(path_requests):
                    if is_cancelled is not None and is_cancelled():
                        for pending in path_requests:
                            pending.cancel()
                        break
                    try:
                        candidates.extend(future.result())
                    except BaseException:
                        # 0.7.58: a lookup that failed (after its retries) fails the call; the
                        # queries not yet sent are not sent.
                        for pending in path_requests:
                            pending.cancel()
                        raise
                    completed_queries += 1
                    if progress is not None:
                        progress(completed_queries, len(wanted), "exact_path")

        found_by_path = _resolve_track_matches(
            ordered_paths, candidates, distinct_file=distinct_file, ambiguous=seen_ambiguous
        )
        unresolved = wanted.difference(found_by_path)
        if not unresolved or (is_cancelled is not None and is_cancelled()):
            return tuple(found_by_path[path] for path in ordered_paths if path in found_by_path)
        if not (allow_catalog_fallback or allow_title_fallback):
            # A caller that already has an explicit post-rename scan root only needs the fast
            # physical-path probe here. The accepted scan and bounded post-scan resolution will
            # discover the new Plex item; paging the entire library before that scan cannot help.
            return tuple(found_by_path[path] for path in ordered_paths if path in found_by_path)

        title_groups: dict[str, set[str]] = {}
        for path, title in path_titles.items():
            normalized_path = _normalize_plex_path(path)
            if normalized_path not in unresolved:
                continue
            clean_title = " ".join(title.split()).strip() if isinstance(title, str) else ""
            if clean_title:
                title_groups.setdefault(clean_title, set()).add(normalized_path)

        def catalog() -> tuple[PlexTrack, ...]:
            options: dict[str, Any] = {}
            if progress is not None:
                options["progress"] = progress
            if catalog_page is not None:
                options["catalog_page"] = catalog_page
            return self.list_tracks(
                library_key, wanted_paths=unresolved, is_cancelled=is_cancelled, **options
            )

        if len(unresolved) > _TARGETED_TITLE_QUERY_LIMIT or not title_groups:
            if not allow_catalog_fallback:
                return tuple(found_by_path[path] for path in ordered_paths if path in found_by_path)
            paged_candidates = catalog()
            candidates.extend(paged_candidates)
            found_by_path.update(
                _resolve_track_matches(
                    tuple(unresolved),
                    candidates,
                    distinct_file=distinct_file,
                    ambiguous=seen_ambiguous,
                )
            )
            return tuple(found_by_path[path] for path in ordered_paths if path in found_by_path)

        workers = min(_MAX_PARALLEL_TITLE_QUERIES, len(title_groups))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="plex-title") as executor:
            requests = {
                executor.submit(
                    self.list_tracks,
                    library_key,
                    # Preserve every same-title candidate so canonical and QNAP-alias matching
                    # can decide safely after all Media/Part paths are available.
                    wanted_paths=None,
                    title=title,
                    is_cancelled=is_cancelled,
                ): title
                for title, paths in title_groups.items()
            }
            for future in as_completed(requests):
                if is_cancelled is not None and is_cancelled():
                    for pending in requests:
                        pending.cancel()
                    break
                for track in future.result():
                    candidates.append(track)
                if progress is not None:
                    resolved_titles = sum(
                        len(title_groups[title])
                        for completed, title in requests.items()
                        if completed.done()
                    )
                    progress(
                        min(resolved_titles, len(unresolved)),
                        len(unresolved),
                        "title_fallback",
                    )

        found_by_path.update(
            _resolve_track_matches(
                tuple(unresolved),
                candidates,
                distinct_file=distinct_file,
                ambiguous=seen_ambiguous,
            )
        )
        unresolved = wanted.difference(found_by_path)
        if allow_catalog_fallback and unresolved and not (is_cancelled and is_cancelled()):
            fallback_tracks = catalog()
            for track in fallback_tracks:
                candidates.append(track)
            found_by_path.update(
                _resolve_track_matches(
                    tuple(unresolved),
                    candidates,
                    distinct_file=distinct_file,
                    ambiguous=seen_ambiguous,
                )
            )
        return tuple(found_by_path[path] for path in ordered_paths if path in found_by_path)

    def _folder_candidates(
        self,
        library_key: str,
        ordered_paths: Sequence[str],
        *,
        is_cancelled: Callable[[], bool] | None,
    ) -> list[PlexTrack]:
        """The tracks of the folders holding two or more requested paths (one page each)."""

        folders: dict[str, list[str]] = {}
        for path in ordered_paths:
            parent = PurePosixPath(path).parent
            if len(parent.parts) >= 2:
                folders.setdefault(str(parent), []).append(path)
        grouped = {
            folder: paths
            for folder, paths in folders.items()
            if len(paths) >= _FOLDER_QUERY_MIN_PATHS
        }
        if not grouped:
            return []
        keys = {_plex_path_key(path) for paths in grouped.values() for path in paths}
        found: list[PlexTrack] = []
        workers = min(_MAX_PARALLEL_PATH_QUERIES, len(grouped))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="plex-folder") as executor:
            requests = {
                executor.submit(
                    self.list_tracks,
                    library_key,
                    wanted_paths=set(paths),
                    folder=folder,
                    max_pages=_FOLDER_QUERY_MAX_PAGES,
                    is_cancelled=is_cancelled,
                ): paths
                for folder, paths in grouped.items()
            }
            for future in as_completed(requests):
                if is_cancelled is not None and is_cancelled():
                    for pending in requests:
                        pending.cancel()
                    break
                try:
                    tracks = future.result()
                except BaseException:
                    for pending in requests:
                        pending.cancel()
                    raise
                for track in tracks:
                    # Only an item whose path is a requested file's (exactly, or in letter
                    # case and Unicode normalization) may resolve it; a same-named file in a
                    # subfolder or a punctuation variant waits for its own exact-path query.
                    if any(_plex_path_key(path) in keys for path in _track_file_paths(track)):
                        found.append(track)
        return found

    def list_tracks_by_rating_keys(
        self,
        rating_keys: Sequence[str],
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[PlexTrack, ...]:
        """Fetch fresh metadata for cached Plex identities in bounded multi-ID requests."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "rating key") for value in rating_keys)
        )
        if not ordered:
            return ()
        # Limit the queued requests without splitting a 64-key request across groups.
        group_size = _RATING_KEY_BATCH_SIZE * 80
        if len(ordered) > group_size:
            found: list[PlexTrack] = []
            for offset in range(0, len(ordered), group_size):
                if is_cancelled is not None and is_cancelled():
                    break
                found.extend(
                    self.list_tracks_by_rating_keys(
                        ordered[offset : offset + group_size], is_cancelled=is_cancelled
                    )
                )
            return tuple(found)
        batches = tuple(
            ordered[start : start + _RATING_KEY_BATCH_SIZE]
            for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE)
        )

        def read_batch(batch: tuple[str, ...]) -> tuple[PlexTrack, ...]:
            ids = ",".join(batch)
            query = urlencode(
                {
                    "includeFields": _TRACK_FIELDS,
                    "includeElements": "Media,Part",
                    "skipRefresh": 1,
                }
            )
            container = self._container(f"/library/metadata/{ids}?{query}")
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid cached metadata response.")
            return tuple(
                track
                for item in metadata
                if isinstance(item, dict) and (track := _parse_track(item)) is not None
            )

        if len(batches) == 1:
            return read_batch(batches[0])
        results: dict[int, tuple[PlexTrack, ...]] = {}
        workers = min(_MAX_PARALLEL_RATING_KEY_QUERIES, len(batches))
        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="plex-rating-key"
        ) as executor:
            requests = {
                executor.submit(read_batch, batch): index for index, batch in enumerate(batches)
            }
            for future in as_completed(requests):
                if is_cancelled is not None and is_cancelled():
                    for pending in requests:
                        pending.cancel()
                    break
                results[requests[future]] = future.result()
        return tuple(track for index in range(len(batches)) for track in results.get(index, ()))

    def scan_directory(self, library_key: str, plex_directory: str) -> None:
        key = _safe_identifier(library_key, "library key")
        directory = _normalize_plex_path(plex_directory)
        if not PurePosixPath(directory).is_absolute():
            raise PlexIntegrationError("A targeted Plex scan requires an absolute server path.")
        self._command("GET", f"/library/sections/{key}/refresh?{urlencode({'path': directory})}")

    def scan_library(self, library_key: str) -> None:
        """Request one full section refresh when Plex rejects a path-scoped refresh."""

        key = _safe_identifier(library_key, "library key")
        self._command("GET", f"/library/sections/{key}/refresh")

    def library_is_scanning(self, library_key: str) -> bool:
        """Return Plex's current official library-level refreshing state."""

        key = _safe_identifier(library_key, "library key")
        container = self._container("/library/sections")
        directories = container.get("Directory", [])
        if not isinstance(directories, list):
            raise PlexIntegrationError("Plex returned an invalid library response.")
        for item in directories:
            if not isinstance(item, dict) or _text(item.get("key")) != key:
                continue
            value = item.get("refreshing")
            if isinstance(value, bool):
                return value
            if isinstance(value, int):
                return value != 0
            if isinstance(value, str):
                return value.strip().casefold() in {"1", "true", "yes"}
            return False
        raise PlexIntegrationError("The configured Plex music library is no longer available.")

    def list_activities(self) -> tuple[PlexActivity, ...]:
        """The server's running activities (``GET /activities``, 0.7.69; read-only)."""

        container = self._container("/activities")
        items = container.get("Activity", [])
        if not isinstance(items, list):
            raise PlexIntegrationError("Plex returned an invalid activities response.")
        activities: list[PlexActivity] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            activity_type = _text(item.get("type"))
            if not activity_type:
                continue
            context = item.get("Context")
            section = _text(context.get("librarySectionID")) if isinstance(context, dict) else None
            progress = item.get("progress")
            activities.append(
                PlexActivity(
                    uuid=_text(item.get("uuid")) or "",
                    activity_type=activity_type,
                    title=_text(item.get("title")),
                    subtitle=_text(item.get("subtitle")),
                    progress=(
                        int(progress)
                        if isinstance(progress, int | float) and not isinstance(progress, bool)
                        else None
                    ),
                    library_key=section,
                )
            )
        return tuple(activities)

    def library_scan_activities(self, library_key: str) -> tuple[PlexActivity, ...]:
        """The running scans of one library section (0.7.69): ``library.update.section``
        activities naming the section, or naming no section at all (Plex reported scans of
        the whole server without a context in some versions)."""

        key = _safe_identifier(library_key, "library key")
        return tuple(
            activity
            for activity in self.list_activities()
            if activity.is_scan and activity.library_key in {key, None}
        )

    def refresh_item(self, rating_key: str) -> None:
        key = _safe_identifier(rating_key, "rating key")
        self._command("PUT", f"/library/metadata/{key}/refresh")

    def unmatch_item(self, rating_key: str) -> None:
        """Remove an agent match; Plex restores the item's local (tag) identity (0.7.19)."""

        key = _safe_identifier(rating_key, "rating key")
        self._command("PUT", f"/library/metadata/{key}/unmatch")

    def read_artists(self, rating_keys: Sequence[str]) -> tuple[PlexArtist, ...]:
        """Read the current title and agent guid of exact artist items in bounded batches."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "artist rating key") for value in rating_keys)
        )
        artists: list[PlexArtist] = []
        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            batch = ordered[start : start + _RATING_KEY_BATCH_SIZE]
            query = urlencode({"includeFields": "ratingKey,title,guid,type", "skipRefresh": 1})
            container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid artist response.")
            for item in metadata:
                if not isinstance(item, dict):
                    continue
                rating_key = _text(item.get("ratingKey"))
                if rating_key is None or rating_key not in batch:
                    continue
                artists.append(
                    PlexArtist(
                        rating_key=rating_key,
                        title=_text(item.get("title")),
                        guid=_text(item.get("guid")),
                    )
                )
        return tuple(artists)

    def list_artists_page(
        self, library_key: str, *, offset: int, size: int = _ALBUM_PAGE_SIZE
    ) -> tuple[PlexArtist, ...]:
        """One page of the library's artist items (0.7.46), read-only."""

        key = _safe_identifier(library_key, "library key")
        if offset < 0 or not 1 <= size <= _ALBUM_PAGE_SIZE:
            raise ValueError(f"A Plex artist page holds between 1 and {_ALBUM_PAGE_SIZE} artists.")
        query = urlencode({"type": 8, "includeFields": _ARTIST_FIELDS})
        container = self._container(
            f"/library/sections/{key}/all?{query}",
            request_headers={
                "X-Plex-Container-Start": str(offset),
                "X-Plex-Container-Size": str(size),
            },
        )
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid artist response.")
        return tuple(
            artist
            for item in metadata
            if isinstance(item, dict)
            and item.get("type") in {None, "artist"}
            and (artist := _parse_artist(item)) is not None
        )

    def list_artists(
        self,
        library_key: str,
        *,
        page_size: int = _ALBUM_PAGE_SIZE,
        is_cancelled: Callable[[], bool] | None = None,
        progress: LookupProgress | None = None,
    ) -> tuple[PlexArtist, ...]:
        """Every artist item of a music library, read in bounded pages (0.7.46)."""

        artists: list[PlexArtist] = []
        seen: set[str] = set()
        offset = 0
        while offset < _MAX_ARTISTS:
            if is_cancelled is not None and is_cancelled():
                break
            page = self.list_artists_page(library_key, offset=offset, size=page_size)
            fresh = [artist for artist in page if artist.rating_key not in seen]
            if page and not fresh:
                raise PlexIntegrationError("Plex repeated a paginated artist response.")
            for artist in fresh:
                seen.add(artist.rating_key)
                artists.append(artist)
            offset += page_size
            if progress is not None:
                progress(len(artists), None, "artist_page")
            if len(page) < page_size:
                break
        return tuple(artists)

    def has_artist_named(self, library_key: str, name: str) -> bool:
        """Whether the library has an artist of this name (0.9.10), read-only. A name that is a
        part of more artists than one page holds fails closed."""

        key = _safe_identifier(library_key, "library key")
        query = urlencode({"type": 8, "includeFields": _ARTIST_FIELDS, "title": name})
        metadata = self._container(
            f"/library/sections/{key}/all?{query}",
            request_headers={
                "X-Plex-Container-Start": "0",
                "X-Plex-Container-Size": str(_ALBUM_PAGE_SIZE),
            },
        ).get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid artist response.")
        titles = (item.get("title") for item in metadata if isinstance(item, dict))
        if any(plex_artist_names_equal(name, title) for title in titles):
            return True
        if len(metadata) >= _ALBUM_PAGE_SIZE:
            raise PlexIntegrationError("More artists have this in their names than one page holds.")
        return False

    def list_artists_added_since(
        self, library_key: str, *, since_epoch: int, max_artists: int = 10_000
    ) -> tuple[PlexArtist, ...]:
        """The artist items Plex added at or after a time (0.7.82 part B), read-only.

        A Plex-only sync that gives a track a new album artist makes Plex create that artist,
        and Plex's online agent may then match it to an unrelated artist; the misfile audit
        checks those first. Bounded: at most ``max_artists`` items (fail closed beyond).
        """

        key = _safe_identifier(library_key, "library key")
        if isinstance(since_epoch, bool) or not 0 <= int(since_epoch) <= 10**11:
            raise ValueError("The added-since time is a Unix time in seconds.")
        query = urlencode(
            {"type": 8, "includeFields": _ARTIST_FIELDS, "addedAt>>": int(since_epoch)}
        )
        artists: list[PlexArtist] = []
        seen: set[str] = set()
        offset = 0
        while True:
            container = self._container(
                f"/library/sections/{key}/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(_ALBUM_PAGE_SIZE),
                },
            )
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid artist response.")
            page = [
                artist
                for item in metadata
                if isinstance(item, dict)
                and item.get("type") in {None, "artist"}
                and (artist := _parse_artist(item)) is not None
            ]
            fresh = [artist for artist in page if artist.rating_key not in seen]
            if page and not fresh:
                raise PlexIntegrationError("Plex repeated a paginated artist response.")
            for artist in fresh:
                seen.add(artist.rating_key)
                artists.append(artist)
            if len(artists) > max_artists:
                raise PlexIntegrationError("More artists were added than the bounded listing.")
            if len(metadata) < _ALBUM_PAGE_SIZE:
                return tuple(artists)
            offset += _ALBUM_PAGE_SIZE

    def list_artist_tracks(self, rating_key: str) -> tuple[PlexTrack, ...]:
        """Return every physical track below one Plex artist, or fail closed (0.7.19).

        An artist unmatch affects every track of the artist, so the caller needs the complete,
        bounded membership; a partial response never authorizes it.
        """

        key = _safe_identifier(rating_key, "artist rating key")
        query = urlencode(
            {
                "includeFields": _TRACK_FIELDS,
                "includeElements": "Media,Part",
                "skipRefresh": 1,
            }
        )
        metadata = self._whole_listing(
            f"/library/metadata/{key}/allLeaves?{query}",
            limit=_MAX_ALBUM_TRACKS,
            kind="artist-track",
            incomplete=("Plex did not return the complete bounded artist membership."),
        )
        tracks = tuple(
            track
            for item in metadata
            if isinstance(item, dict) and (track := _parse_track(item)) is not None
        )
        if len(tracks) != len(metadata):
            raise PlexIntegrationError("Plex omitted a physical path from artist membership.")
        return tracks

    def read_artist_details(self, rating_keys: Sequence[str]) -> tuple[PlexArtistDetails, ...]:
        """Exact artist items with their sort title and field locks (0.7.62), read-only.

        Batches of 64 keys; a key Plex no longer knows (HTTP 404) is simply absent, and an item
        that is not an artist is never returned.
        """

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "artist rating key") for value in rating_keys)
        )
        query = urlencode({"includeFields": _ARTIST_DETAIL_FIELDS, "skipRefresh": 1})

        def read(batch: tuple[str, ...]) -> list[PlexArtistDetails]:
            try:
                container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            except PlexNotFoundError:
                if len(batch) == 1:
                    return []
                return [item for value in batch for item in read((value,))]
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid artist response.")
            return [
                details
                for item in metadata
                if isinstance(item, dict)
                and item.get("type") in {None, "artist"}
                and (details := _parse_artist_details(item)) is not None
                and details.rating_key in batch
            ]

        found: list[PlexArtistDetails] = []
        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            found.extend(read(ordered[start : start + _RATING_KEY_BATCH_SIZE]))
        return tuple(found)

    def list_track_membership(
        self,
        library_key: str,
        *,
        folder: str | None = None,
        page_size: int = _MEMBERSHIP_PAGE_SIZE,
        require_complete: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: LookupProgress | None = None,
    ) -> tuple[PlexTrackMembership, ...]:
        """Every track of a music library with the artist and album that hold it (0.7.62).

        ``folder`` (0.9.11): only the tracks of files with this folder in their path.

        Read-only, one page at a time (never in parallel), only the rating keys and file paths;
        a page shorter than requested ends the listing (PMS omits the sizes when fields are
        restricted). A repeated page fails closed.
        """

        key = _safe_identifier(library_key, "library key")
        if not 1 <= page_size <= _MEMBERSHIP_PAGE_SIZE:
            raise ValueError(
                f"A Plex track membership page holds between 1 and {_MEMBERSHIP_PAGE_SIZE} tracks."
            )
        query = urlencode(
            {
                "type": 10,
                "includeFields": _MEMBERSHIP_FIELDS,
                "includeElements": "Media,Part",
                **({} if folder is None else {"file": folder.rstrip("/") + "/"}),
            }
        )
        found: list[PlexTrackMembership] = []
        seen: set[str] = set()
        offset = 0
        while offset < _MAX_TRACKS:
            if is_cancelled is not None and is_cancelled():
                break
            container = self._container(
                f"/library/sections/{key}/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(page_size),
                },
            )
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid track response.")
            fresh = [
                membership
                for item in metadata
                if isinstance(item, dict)
                and (membership := _parse_membership(item)) is not None
                and membership.rating_key not in seen
            ]
            if require_complete and len(fresh) != len(metadata):
                raise PlexIntegrationError(
                    "Plex did not return the complete bounded artist membership."
                )
            if metadata and not fresh:
                raise PlexIntegrationError("Plex repeated a paginated track response.")
            for membership in fresh:
                seen.add(membership.rating_key)
                found.append(membership)
            offset += page_size
            if progress is not None:
                progress(len(found), None, "track_membership_page")
            if len(metadata) < page_size:
                break
        else:
            if require_complete:
                raise PlexIntegrationError(
                    "Plex did not return the complete bounded artist membership."
                )
        return tuple(found)

    # -- 0.8.64: plays for the Genre explorer (read-only) --------------------------------------

    def iter_track_plays(
        self,
        library_key: str,
        *,
        page_size: int = PLEX_PLAYS_PAGE_SIZE,
        is_cancelled: Callable[[], bool] | None = None,
        verify_paths: bool = False,
        page_progress: Callable[[int, int], None] | None = None,
    ) -> Iterator[tuple[PlexItemPlays, ...]]:
        """Every track of a music library with the token's account's plays, one page at a time.

        Read-only and sequential (the next page is asked for only when the caller takes it);
        only the rating key, play count, last played time, rating and file paths are asked for.
        The next page starts after the entries Plex returned (``_next_offset``: Plex's window
        when it names one, else a short page ends the listing); a repeated page fails closed,
        and so does a library larger than the read's bound (never taken for a complete one).
        Each track is yielded once. When checking playlist paths, require consistent
        pages and distinct track IDs. An item without a file has no path to match.
        """

        key = _safe_identifier(library_key, "library key")
        if not 1 <= page_size <= _MEMBERSHIP_PAGE_SIZE:
            raise ValueError(
                f"A Plex plays page holds between 1 and {_MEMBERSHIP_PAGE_SIZE} tracks."
            )
        query = urlencode(
            {"type": 10, "includeFields": _PLAYS_FIELDS, "includeElements": "Media,Part"}
        )
        seen: set[str] = set()
        expected_total: int | None = None
        offset: int | None = 0
        while offset is not None:
            if offset >= _MAX_TRACKS:
                raise PlexIntegrationError(
                    f"The Plex library lists more than {_MAX_TRACKS:,} tracks; the read stopped "
                    "before its end."
                )
            if is_cancelled is not None and is_cancelled():
                return
            container = self._container(
                f"/library/sections/{key}/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(page_size),
                },
            )
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid track response.")
            total = _optional_integer(container.get("totalSize"))
            if verify_paths:
                if expected_total is not None and total is not None and total != expected_total:
                    raise PlexListingChangedError("The Plex song count changed while reading.")
                if (
                    ("size" in container and _optional_integer(container["size"]) != len(metadata))
                    or ("offset" in container and _optional_integer(container["offset"]) != offset)
                    or (
                        "totalSize" in container
                        and (total is None or total < offset + len(metadata))
                    )
                    or (expected_total is not None and total is None)
                    or (
                        "Metadata" not in container
                        and total != 0
                        and _optional_integer(container.get("size")) != 0
                    )
                ):
                    raise PlexIntegrationError("Plex returned an incomplete music library page.")
                expected_total = total
            fresh: list[PlexItemPlays] = []
            for item in metadata:
                plays = _parse_item_plays(item) if isinstance(item, dict) else None
                if verify_paths:
                    identifier = _text(item.get("ratingKey")) if isinstance(item, dict) else None
                    if (
                        not identifier
                        or not identifier.isascii()
                        or item.get("type") not in {None, "track"}
                    ):
                        raise PlexIntegrationError("Plex returned an unreadable music item.")
                    if identifier in seen:
                        raise PlexListingChangedError("Plex repeated a song while reading.")
                    seen.add(identifier)
                    if plays is not None:
                        fresh.append(plays)
                elif plays is not None and plays.rating_key not in seen:
                    seen.add(plays.rating_key)
                    fresh.append(plays)
            if metadata and not fresh and not verify_paths:
                raise PlexIntegrationError("Plex repeated a paginated track response.")
            offset = _next_offset(container, offset, page_size, len(metadata), "tracks")
            if page_progress is not None and total is not None and total > 0:
                page_progress(len(seen), total)
            yield tuple(fresh)

    def iter_play_history(
        self,
        library_key: str,
        *,
        after: int | None = None,
        page_size: int = PLEX_HISTORY_PAGE_SIZE,
        is_cancelled: Callable[[], bool] | None = None,
        incomplete: Callable[[], None] | None = None,
        listed_only: Callable[[str], None] | None = None,
        require_total: bool = False,
        total_named: Callable[[bool], None] | None = None,
    ) -> Iterator[tuple[PlexPlay, ...]]:
        """The server's play history of a music library, newest first, one page at a time.

        ``GET /status/sessions/history/all`` (sorted by ``viewedAt``, filtered to the library
        and, with ``after``, to plays after that Unix time). With the server owner's token it
        lists every account's plays; Plex answers only for the token, never with another
        account's token. Read-only and sequential; only tracks are yielded, each history entry
        once. Pages follow as for ``iter_track_plays`` (``_next_offset``); a history longer than
        the read's bound fails closed. 0.8.64: so does a listing that changed while it was read
        (``PlexListingChangedError``): a page repeating any entry of an earlier one, or a total
        other than the first page's, means entries moved between pages and some may be missed,
        so it is never taken as complete (the plays cache drops stored plays Plex no longer
        lists only after a complete listing). ``incomplete`` is told of each entry that may be
        a track but cannot be read (no history id, or a track without its item, account or
        time): it still takes its place in the pages, but the listing is not complete enough to
        say that a play Plex leaves out was removed. Another kind of entry (a video) is skipped.

        0.8.64 (review T1011e): an entry is listed by its id. ``incomplete`` hears only of an
        entry that may be a track and has no history id; one with its id but without its item,
        account or time goes to ``listed_only`` (its id: listed, though neither a play to keep
        nor to count). Each page must show its rows: a page without ``Metadata`` is empty only
        with an explicit ``size`` or ``totalSize`` of 0, and a ``size`` must be its rows'
        number; ``require_total`` (Read all plays again): every page must name its
        ``totalSize``, so the end is proven (:class:`PlexListingUnprovenError` otherwise).
        ``total_named`` (review T1011f) hears, for each page, whether it named its ``totalSize``
        (nothing else of the answer is passed on).
        """

        key = _safe_identifier(library_key, "library key")
        if not 1 <= page_size <= _MEMBERSHIP_PAGE_SIZE:
            raise ValueError(
                f"A Plex history page holds between 1 and {_MEMBERSHIP_PAGE_SIZE} entries."
            )
        values: dict[str, str | int] = {"sort": "viewedAt:desc", "librarySectionID": key}
        if after is not None:
            if isinstance(after, bool) or not isinstance(after, int) or after < 0:
                raise ValueError("A Plex history read starts after a Unix time.")
            values["viewedAt>"] = after
        query = urlencode(values)
        seen: set[str] = set()
        total: int | None = None
        offset: int | None = 0
        while offset is not None:
            if offset >= _MAX_HISTORY_ENTRIES:
                raise PlexIntegrationError(
                    f"Plex's play history lists more than {_MAX_HISTORY_ENTRIES:,} plays; the "
                    "read stopped before its end."
                )
            if is_cancelled is not None and is_cancelled():
                return
            container = self._container(
                f"/status/sessions/history/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(page_size),
                },
            )
            metadata = container.get("Metadata")
            size = _optional_integer(container.get("size"))
            named = _optional_integer(container.get("totalSize"))
            if metadata is None:
                if size != 0 and named != 0:
                    raise PlexListingUnprovenError(
                        "Plex answered for its play history without listing its plays."
                    )
                metadata = []
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid history response.")
            if "size" in container and size != len(metadata):
                raise PlexListingUnprovenError(
                    "Plex's play history page did not hold the plays it named."
                )
            if total_named is not None:
                total_named(named is not None)
            if require_total and named is None:
                raise PlexListingTotalMissingError(
                    "Plex did not say how many plays its history holds."
                )
            if offset and named != total:
                raise PlexListingChangedError(
                    "Plex's play history changed while it was read (its total moved)."
                )
            total = named
            fresh: list[PlexPlay] = []
            for item in metadata:
                play = _parse_play(item) if isinstance(item, dict) else None
                entry = _history_entry_id(item) if isinstance(item, dict) else None
                # Any type but text (an array, for one) is an entry that can't be read.
                kind = item.get("type") if isinstance(item, dict) else None
                maybe_track = kind is None or kind == "track" or not isinstance(kind, str)
                if entry is None:
                    if incomplete is not None and maybe_track:
                        incomplete()
                    continue
                if entry in seen:
                    raise PlexListingChangedError(
                        "Plex's play history changed while it was read (a page repeated part "
                        "of an earlier one)."
                    )
                seen.add(entry)
                if play is not None:
                    fresh.append(play)
                elif maybe_track and listed_only is not None:
                    listed_only(entry)
            offset = _next_offset(container, offset, page_size, len(metadata), "play history")
            yield tuple(fresh)

    def token_is_admin(self) -> bool | None:
        """0.8.64: True when ``GET /myplex/account`` answers (HTTP 200), which the server
        does for its admin's own token; None for anything else (401, 403, 404, another error):
        no conclusion either way (review T1011d). A refusal here never marks the token as
        refused (the shared credential check is not told). The answer alone does not name
        the account: the plays read also needs the root to report the server is signed in to
        Plex (:attr:`PlexServerStatus.signed_in`). Read-only; the answer's body is not read or
        kept. 0.8.64 (review T1011e): HTTP 200 exactly, with a body (a 204 or another success
        without content says nothing)."""

        probe = _ADMIN_PROBE.set(True)
        try:
            answer = self._request_bytes("GET", "/myplex/account")
        except (PlexIntegrationError, OSError, ValueError):
            return None
        finally:
            _ADMIN_PROBE.reset(probe)
        return True if answer.strip() else None

    def list_accounts(self) -> tuple[PlexAccount, ...]:
        """The server's accounts (``GET /accounts``): each one's id and name; read-only.
        Account 1 is the server owner's."""

        container = self._container("/accounts")
        entries = container.get("Account", [])
        if not isinstance(entries, list):
            raise PlexIntegrationError("Plex returned an invalid accounts response.")
        found: dict[int, PlexAccount] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            account = _optional_integer(entry.get("id"))
            name = _text(entry.get("name"))
            if account is None or account < 1 or name is None:
                continue
            found.setdefault(account, PlexAccount(account, name[:200]))
        return tuple(found[account] for account in sorted(found))

    def list_artist_membership(
        self, rating_key: str, *, max_tracks: int = _MAX_ARTIST_MEMBERSHIP
    ) -> tuple[PlexTrackMembership, ...]:
        """Every track below one artist (0.7.62), paged, complete or fail closed.

        Unlike :meth:`list_artist_tracks` (at most 10,000, with the track fields) this
        pages ``allLeaves`` with only the keys and files, so an artist of any size (Various
        Artists) is read in full; reaching ``max_tracks`` raises instead of returning a part.
        """

        key = _safe_identifier(rating_key, "artist rating key")
        if not 1 <= max_tracks <= _MAX_ARTIST_MEMBERSHIP:
            raise ValueError("An artist membership read holds 1-200,000 tracks.")
        query = urlencode(
            {
                "includeFields": _MEMBERSHIP_FIELDS,
                "includeElements": "Media,Part",
                "skipRefresh": 1,
            }
        )
        found: list[PlexTrackMembership] = []
        seen: set[str] = set()
        offset = 0
        while True:
            container = self._container(
                f"/library/metadata/{key}/allLeaves?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(_MEMBERSHIP_PAGE_SIZE),
                },
            )
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid artist-track response.")
            page = [item for item in metadata if isinstance(item, dict)]
            parsed = [_parse_membership(item) for item in page]
            if any(membership is None for membership in parsed):
                raise PlexIntegrationError("Plex omitted a physical path from artist membership.")
            fresh = [
                membership
                for membership in cast("list[PlexTrackMembership]", parsed)
                if membership.rating_key not in seen
            ]
            if page and not fresh:
                raise PlexIntegrationError("Plex repeated a paginated artist-track response.")
            for membership in fresh:
                seen.add(membership.rating_key)
                found.append(membership)
            if len(found) >= max_tracks and len(page) == _MEMBERSHIP_PAGE_SIZE:
                raise PlexIntegrationError(
                    "Plex did not return the complete bounded artist membership."
                )
            if len(page) < _MEMBERSHIP_PAGE_SIZE:
                return tuple(found)
            offset += _MEMBERSHIP_PAGE_SIZE

    def _field_edit(self, section: str, query: list[tuple[str, str | int]]) -> None:
        if self.field_recorder is not None:
            self.field_recorder.send(self, section, query)
        else:
            self._command("PUT", f"/library/sections/{section}/all?{urlencode(query)}")

    def edit_artist_title(
        self,
        library_key: str,
        rating_key: str,
        *,
        title: str,
        lock: bool,
        title_sort: str | None = None,
        title_sort_lock: bool | None = None,
    ) -> None:
        """Set one artist item's title (and sort title) and their locks (0.7.62).

        Plex Web's item edit for an artist (``type=8``). The title is sent exactly as given (a
        curly apostrophe or a U+2010 hyphen stays), never through the ASCII punctuation of the
        track reparenting route. ``lock`` locks (or unlocks) the title so the agent keeps it on a
        refresh; ``title_sort`` and ``title_sort_lock`` do the same for the sort title when
        given. Nothing else of the item (its match, poster, albums or tracks) is changed.
        """

        section = _safe_identifier(library_key, "library key")
        item = _safe_identifier(rating_key, "artist rating key")
        query: list[tuple[str, str | int]] = [
            ("type", 8),
            ("id", item),
            ("title.value", _artist_edit_value(title, "artist title")),
            ("title.locked", 1 if lock else 0),
        ]
        if title_sort is not None:
            sort_locked = lock if title_sort_lock is None else title_sort_lock
            query.extend(
                (
                    (
                        "titleSort.value",
                        "" if title_sort == "" else _artist_edit_value(title_sort, "sort title"),
                    ),
                    ("titleSort.locked", 1 if sort_locked else 0),
                )
            )
        elif title_sort_lock is not None:
            query.append(("titleSort.locked", 1 if title_sort_lock else 0))
        self._field_edit(section, query)

    def match_item(self, rating_key: str, *, guid: str, name: str) -> None:
        """Match an item to an exact agent guid (Plex Web's Fix Match; 0.7.62, Undo only).

        Used only to put back the agent match a repair removed: the guid is the one Plex itself
        reported for the item before, and must be an online agent guid.
        """

        key = _safe_identifier(rating_key, "rating key")
        clean_guid = guid.strip()
        if (
            not clean_guid
            or len(clean_guid) > 500
            or any(character.isspace() for character in clean_guid)
            or not clean_guid.casefold().startswith(_PLEX_ONLINE_AGENT_GUID_PREFIXES)
        ):
            raise ValueError("A Plex match needs the online agent guid Plex reported.")
        clean_name = _validated_metadata_edit_value(name, "match name")
        self._command(
            "PUT",
            f"/library/metadata/{key}/match?{urlencode({'guid': clean_guid, 'name': clean_name})}",
        )

    def read_agent_identities(self, rating_keys: Sequence[str]) -> tuple[PlexAgentIdentity, ...]:
        """0.7.97 part B: each artist item's agent guid and the external ids Plex
        lists for it (``includeGuids``: ``mbid://`` for a MusicBrainz identity), read-only."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "artist rating key") for value in rating_keys)
        )
        if len(ordered) > 10_000:
            raise ValueError("One agent identity read accepts at most 10,000 rating keys.")
        identities: list[PlexAgentIdentity] = []
        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            batch = ordered[start : start + _RATING_KEY_BATCH_SIZE]
            query = urlencode({"includeGuids": 1, "skipRefresh": 1})
            container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid artist response.")
            for item in metadata:
                if not isinstance(item, dict):
                    continue
                rating_key = _text(item.get("ratingKey"))
                if rating_key is None or rating_key not in batch:
                    continue
                identities.append(
                    PlexAgentIdentity(
                        rating_key=rating_key,
                        title=_text(item.get("title")),
                        guid=_text(item.get("guid")),
                        external_ids=_external_ids(item),
                    )
                )
        return tuple(identities)

    def match_candidates(
        self, rating_key: str, *, title: str, year: int | None = None, limit: int = 20
    ) -> tuple[PlexMatchCandidate, ...]:
        """0.7.97 part B: the agent entries Plex's Fix Match search lists for an
        item and a title (``GET /library/metadata/{id}/matches?manual=1``), read-only."""

        key = _safe_identifier(rating_key, "rating key")
        parameters: dict[str, Any] = {
            "manual": 1,
            "title": _validated_metadata_edit_value(title, "match title"),
        }
        if year is not None:
            parameters["year"] = int(year)
        container = self._container(f"/library/metadata/{key}/matches?{urlencode(parameters)}")
        results = container.get("SearchResult", container.get("Metadata", []))
        if not isinstance(results, list):
            raise PlexIntegrationError("Plex returned an invalid match response.")
        candidates: list[PlexMatchCandidate] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            guid = _text(item.get("guid"))
            if guid is None:
                continue
            candidates.append(
                PlexMatchCandidate(
                    guid=guid,
                    name=_text(item.get("name")) or _text(item.get("title")),
                    year=_optional_integer(item.get("year")),
                    score=_optional_integer(item.get("score")),
                    external_ids=_external_ids(item),
                    summary=(_text(item.get("summary")) or "")[:500] or None,
                )
            )
        return tuple(candidates[: max(1, min(int(limit), 100))])

    def list_album_tracks(self, rating_key: str) -> tuple[PlexTrack, ...]:
        """Return every physical track currently owned by one exact Plex album item.

        Album consolidation is destructive to Plex's hierarchy, so callers need a complete,
        bounded child listing before deciding whether a merge is safe. Partial responses fail
        closed instead of silently authorizing a merge from an incomplete album view.
        """

        key = _safe_identifier(rating_key, "album rating key")
        query = urlencode(
            {
                "includeFields": _TRACK_FIELDS + ",index,duration",
                "includeElements": "Media,Part",
                "skipRefresh": 1,
            }
        )
        metadata = self._whole_listing(
            f"/library/metadata/{key}/children?{query}",
            limit=_MAX_ALBUM_TRACKS,
            kind="album-track",
            incomplete=(
                "Plex did not return the complete bounded album membership needed for a safe merge."
            ),
        )
        tracks = tuple(
            track
            for item in metadata
            if isinstance(item, dict) and (track := _parse_track(item)) is not None
        )
        if len(tracks) != len(metadata):
            raise PlexIntegrationError(
                "Plex omitted a physical path from album membership; the album was not merged."
            )
        return tracks

    def merge_metadata_items(
        self,
        primary_rating_key: str,
        duplicate_rating_keys: Sequence[str],
    ) -> None:
        """Merge exact duplicate Plex metadata containers into one selected primary item."""

        primary = _safe_identifier(primary_rating_key, "primary rating key")
        duplicates = tuple(
            dict.fromkeys(
                _safe_identifier(value, "duplicate rating key") for value in duplicate_rating_keys
            )
        )
        if not duplicates:
            raise ValueError("A Plex metadata merge requires at least one duplicate item.")
        if primary in duplicates:
            raise ValueError("The primary Plex metadata item cannot also be a duplicate.")
        if len(duplicates) > 255:
            raise ValueError("One Plex metadata merge accepts at most 255 duplicate items.")
        self._command(
            "PUT",
            f"/library/metadata/{primary}/merge?{urlencode({'ids': ','.join(duplicates)})}",
        )

    def list_albums_page(
        self, library_key: str, *, offset: int, size: int = _ALBUM_PAGE_SIZE
    ) -> tuple[PlexAlbum, ...]:
        """One page of the library's album containers (0.7.44), read-only.

        PMS omits ``size``/``totalSize`` from a container whose fields are restricted, so the
        caller pages until a page is shorter than requested.
        """

        key = _safe_identifier(library_key, "library key")
        if offset < 0 or not 1 <= size <= _ALBUM_PAGE_SIZE:
            raise ValueError(f"A Plex album page holds between 1 and {_ALBUM_PAGE_SIZE} albums.")
        query = urlencode({"type": 9, "includeFields": _ALBUM_FIELDS})
        container = self._container(
            f"/library/sections/{key}/all?{query}",
            request_headers={
                "X-Plex-Container-Start": str(offset),
                "X-Plex-Container-Size": str(size),
            },
        )
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid album response.")
        return tuple(
            album
            for item in metadata
            if isinstance(item, dict) and (album := _parse_album(item)) is not None
        )

    def list_albums(
        self,
        library_key: str,
        *,
        page_size: int = _ALBUM_PAGE_SIZE,
        is_cancelled: Callable[[], bool] | None = None,
        progress: LookupProgress | None = None,
    ) -> tuple[PlexAlbum, ...]:
        """Every album container of a music library, read in bounded pages (0.7.44)."""

        albums: list[PlexAlbum] = []
        seen: set[str] = set()
        offset = 0
        while offset < _MAX_ALBUMS:
            if is_cancelled is not None and is_cancelled():
                break
            page = self.list_albums_page(library_key, offset=offset, size=page_size)
            fresh = [album for album in page if album.rating_key not in seen]
            if page and not fresh:
                raise PlexIntegrationError("Plex repeated a paginated album response.")
            for album in fresh:
                seen.add(album.rating_key)
                albums.append(album)
            offset += page_size
            if progress is not None:
                progress(len(albums), None, "album_page")
            if len(page) < page_size:
                break
        return tuple(albums)

    def latest_album_rating_key(self, library_key: str) -> str | None:
        """The highest album rating key of a music library now (0.7.49), read-only.

        Plex allocates rating keys in increasing order, so an album container whose key is
        greater than this one was created afterwards. ``sort=id:desc`` is accepted by
        Plex Media Server (``ratingKey:desc`` answers HTTP 500). ``None`` when
        the library has no album or Plex returned no numeric key.
        """

        key = _safe_identifier(library_key, "library key")
        query = urlencode({"type": 9, "sort": "id:desc", "includeFields": "ratingKey,type"})
        container = self._container(
            f"/library/sections/{key}/all?{query}",
            request_headers={"X-Plex-Container-Start": "0", "X-Plex-Container-Size": "1"},
        )
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list) or not metadata or not isinstance(metadata[0], dict):
            return None
        value = _text(metadata[0].get("ratingKey"))
        return value if value is not None and value.isascii() and value.isdigit() else None

    def latest_track_rating_key(self, library_key: str) -> str | None:
        """The highest track rating key of a music library now (0.7.59), read-only.

        The track form of ``latest_album_rating_key`` (the same ``sort=id:desc`` listing of one
        row): a track whose key is greater was created afterwards. ``None`` when the library has
        no track or Plex returned no numeric key.
        """

        key = _safe_identifier(library_key, "library key")
        query = urlencode({"type": 10, "sort": "id:desc", "includeFields": "ratingKey,type"})
        container = self._container(
            f"/library/sections/{key}/all?{query}",
            request_headers={"X-Plex-Container-Start": "0", "X-Plex-Container-Size": "1"},
        )
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list) or not metadata or not isinstance(metadata[0], dict):
            return None
        value = _text(metadata[0].get("ratingKey"))
        return value if value is not None and value.isascii() and value.isdigit() else None

    def list_tracks_added_after(
        self,
        library_key: str,
        *,
        after_rating_key: str,
        max_tracks: int = _NEW_TRACK_MAX_TRACKS,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PlexNewTracks:
        """The tracks Plex created after ``after_rating_key``, newest first (0.7.59), read-only.

        Pages the library's tracks by descending rating key (``sort=id:desc``) until a track at
        or below the key, a short page (the end of the library) or ``max_tracks``. Only tracks
        above the key are returned. A response whose keys do not descend is not trusted for
        completeness (``complete`` false) and paging stops, so a server that ignores the sort
        costs one page and the caller's exact lookups stay in charge.
        """

        key = _safe_identifier(library_key, "library key")
        if not (after_rating_key.isascii() and after_rating_key.isdigit()):
            raise ValueError("A Plex rating-key watermark is a decimal number.")
        if not 1 <= max_tracks <= _MAX_TRACKS:
            raise ValueError("A Plex new-track listing reads between 1 and 1,000,000 tracks.")
        floor = int(after_rating_key)
        query = urlencode(
            {
                "type": 10,
                "sort": "id:desc",
                "includeFields": _TRACK_FIELDS,
                "includeElements": "Media,Part",
            }
        )
        found: list[PlexTrack] = []
        previous: int | None = None
        offset = 0
        pages = 0
        while len(found) < max_tracks:
            if is_cancelled is not None and is_cancelled():
                return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)
            size = min(_NEW_TRACK_PAGE_SIZE, max_tracks - len(found))
            container = self._container(
                f"/library/sections/{key}/all?{query}",
                request_headers={
                    "X-Plex-Container-Start": str(offset),
                    "X-Plex-Container-Size": str(size),
                },
            )
            pages += 1
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid track response.")
            if container.get("offset", offset) != offset or container.get(
                "size", len(metadata)
            ) != len(metadata):
                return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)
            for item in metadata:
                value = _text(item.get("ratingKey")) if isinstance(item, dict) else None
                if value is None or not (value.isascii() and value.isdigit()):
                    return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)
                number = int(value)
                if previous is not None and number >= previous:
                    # Not descending: Plex did not apply the sort; prove nothing more.
                    return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)
                previous = number
                if number <= floor:
                    # Validate the rest of this page too. An ignored sort may begin
                    # with an old key followed immediately by the new songs.
                    continue
                track = _parse_track(cast("Mapping[str, Any]", item))
                if track is None:
                    return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)
                found.append(track)
            if previous is not None and previous <= floor:
                return PlexNewTracks(tracks=tuple(found), complete=True, pages=pages)
            if len(metadata) < size:
                complete = container.get("totalSize", offset + len(metadata)) == offset + len(
                    metadata
                )
                return PlexNewTracks(tracks=tuple(found), complete=complete, pages=pages)
            offset += len(metadata)
        return PlexNewTracks(tracks=tuple(found), complete=False, pages=pages)

    def list_albums_of_artist(
        self, library_key: str, artist_rating_key: str
    ) -> tuple[PlexAlbum, ...]:
        """Exactly the library catalog's album containers of one artist, fresh (0.7.58).

        The section listing filtered by ``artist.id``: one indexed request (measured
        read-only: 0.03-0.07 s for artists of 4-83 albums, against 16 pages of up to 8 s for a
        catalog of about 30,000 albums while Plex scans). It returns the same containers
        the catalog lists under the artist, compilations and live albums included, which the
        artist's ``/library/metadata/{key}/children`` leaves out: Plex limits it to the artist's
        "Albums" hub (in one measurement 1,044 instead of 1,259 albums for 100 artists; Various
        Artists 436 of 903). In two read-only checks, every album it left out carried Plex's
        Subformat "Compilation" (agent matches and ``tv.plex.agents.none`` containers alike) and
        every album it listed none; Plex reclassifies albums, so the hub membership changes
        (three of those albums had lost the Subformat by the second check and were back in
        ``/children``).
        Every reader of an artist's albums uses this listing since 0.7.69 (the duplicate-album
        check since 0.7.58); ``/children`` is no longer read for them. It fails closed when Plex
        returns an album of another artist (the filter not applied) or the bound is reached.
        """

        section = _safe_identifier(library_key, "library key")
        key = _safe_identifier(artist_rating_key, "artist rating key")
        query = urlencode({"type": 9, "artist.id": key, "includeFields": _ALBUM_FIELDS})
        metadata = self._whole_listing(
            f"/library/sections/{section}/all?{query}",
            limit=_MAX_ARTIST_ALBUMS,
            kind="artist-album",
            incomplete=("Plex did not return the complete bounded artist albums."),
        )
        albums = [
            album
            for item in metadata
            if isinstance(item, dict)
            and item.get("type") in {None, "album"}
            and (album := _parse_album(item)) is not None
        ]
        if any(album.artist_rating_key != key for album in albums):
            raise PlexIntegrationError("Plex did not filter the album listing by artist.")
        return tuple(albums)

    def read_albums(self, rating_keys: Sequence[str]) -> tuple[PlexAlbum, ...]:
        """Fresh album items by rating key; a key Plex no longer knows is simply absent."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "album rating key") for value in rating_keys)
        )
        query = urlencode({"includeFields": _ALBUM_FIELDS, "skipRefresh": 1})
        found: list[PlexAlbum] = []

        def read(batch: tuple[str, ...]) -> list[PlexAlbum]:
            try:
                container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            except PlexNotFoundError:
                if len(batch) == 1:
                    return []
                return [album for value in batch for album in read((value,))]
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid album response.")
            return [
                album
                for item in metadata
                if isinstance(item, dict)
                and item.get("type") in {None, "album"}
                and (album := _parse_album(item)) is not None
                and album.rating_key in batch
            ]

        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            found.extend(read(ordered[start : start + _RATING_KEY_BATCH_SIZE]))
        return tuple(found)

    def set_item_artwork(self, rating_key: str, data: bytes, mime_type: str) -> None:
        """Upload one verified embedded cover directly to an exact Plex item."""

        key = _safe_identifier(rating_key, "rating key")
        clean_mime = mime_type.strip().casefold()
        if clean_mime not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError("Plex artwork must be JPEG, PNG, or WebP.")
        if not data or len(data) > MAX_PLEX_ARTWORK_UPLOAD_BYTES:
            raise ValueError("Plex artwork must contain between 1 byte and 10 MB.")
        headers = {
            "Accept": "application/json",
            "Content-Type": clean_mime,
            "Content-Length": str(len(data)),
            **_CLIENT_HEADERS,
            "X-Plex-Pms-Api-Version": "1.2.2",
        }
        if self._token is not None:
            headers["X-Plex-Token"] = self._token
        # Existing PMS music libraries expose uploaded album covers through the established
        # plural ``posters`` route even though returned metadata references the selection as
        # ``thumb``. The singular OpenAPI artwork route is not available on every PMS release.
        url = urljoin(f"{self.server_url}/", f"library/metadata/{key}/posters")
        self._send(
            lambda: self._upload_transport(
                "POST", url, headers, self._timeout, _MAX_RESPONSE_BYTES, data
            )
        )

    def update_track_metadata(
        self,
        library_key: str,
        rating_key: str,
        *,
        values: Mapping[str, str],
    ) -> None:
        """Update and lock exact track fields through Plex's supported management API.

        This is deliberately item-scoped and therefore does not depend on, or alter,
        the library-wide ``Prefer local metadata`` preference. Track Artist is Plex's
        item-level ``originalTitle`` override. Album Artist and Album are sent together
        because Plex requires both when reparenting a track's album hierarchy.

        0.7.46: Title and the track Artist (``originalTitle``) are sent exactly as the tag
        spells them ("Bachman<U+2013>Turner Overdrive", "Takin<U+2019> Care of Business"). Since
        0.7.x reused the reparenting helper for ``originalTitle``, an en dash or a curly
        apostrophe became ASCII in Plex and split the artist's spelling again. Only the two
        reparenting fields (``artist.title.value``, ``album.title.value``) keep the ASCII display
        punctuation the 0.6.11 reparenting route was built with.
        """

        section = _safe_identifier(library_key, "library key")
        item = _safe_identifier(rating_key, "rating key")
        unknown = set(values).difference(_EDITABLE_TRACK_FIELDS)
        if unknown:
            raise ValueError(f"Unsupported Plex metadata fields: {', '.join(sorted(unknown))}")
        clean = {
            field: _validated_metadata_edit_value(value, field) for field, value in values.items()
        }
        if not clean:
            raise ValueError("A Plex metadata update requires at least one changed field.")
        if ("album_artist" in clean) != ("album" in clean):
            raise ValueError("Plex album artist and album updates must include both values.")

        # Match Plex Web's item-edit contract. External media inclusion is required for
        # consistent edits on tracks whose source is outside Plex's canonical artist tree.
        query: list[tuple[str, str | int]] = [
            ("type", 10),
            ("id", item),
            ("includeExternalMedia", 1),
        ]
        if "title" in clean:
            query.extend((("title.value", clean["title"]), ("title.locked", 1)))
        if "artist" in clean:
            query.extend(
                (
                    ("originalTitle.value", clean["artist"]),
                    ("originalTitle.locked", 1),
                )
            )
        if "album_artist" in clean and "album" in clean:
            # PMS re-parents tracks through these two fields. Unlike ordinary scalar fields,
            # Plex's management contract does not accept nested ``*.locked`` parameters; adding
            # either one makes the whole item edit fail with HTTP 400.
            query.extend(
                (
                    ("artist.title.value", _plex_edit_text(clean["album_artist"])),
                    ("album.title.value", _plex_edit_text(clean["album"])),
                )
            )
        if "date" in clean:
            query.extend(
                (
                    ("originallyAvailableAt.value", _plex_release_date(clean["date"])),
                    ("originallyAvailableAt.locked", 1),
                )
            )
        self._field_edit(section, query)

    def clear_track_metadata(
        self,
        library_key: str,
        rating_key: str,
        *,
        fields: Sequence[str],
    ) -> None:
        """Clear only Plex fields whose empty value is safe and supported by PMS."""

        section = _safe_identifier(library_key, "library key")
        item = _safe_identifier(rating_key, "rating key")
        selected = tuple(dict.fromkeys(fields))
        if not selected or set(selected).difference({"album", "date"}):
            raise ValueError("Only Plex album and date support explicit empty-field clearing.")
        query: list[tuple[str, str | int]] = [("type", 10), ("id", item)]
        if "album" in selected:
            query.append(("album.title.value", ""))
        if "date" in selected:
            query.extend((("originallyAvailableAt.value", ""), ("originallyAvailableAt.locked", 1)))
        self._field_edit(section, query)

    def artwork_bytes(self, artwork_path: str, *, maximum_bytes: int) -> bytes:
        """Fetch one same-origin Plex metadata image with a strict byte bound."""

        parsed = urlparse(artwork_path)
        if (
            parsed.scheme
            or parsed.netloc
            or not parsed.path.startswith("/library/metadata/")
            or ".." in PurePosixPath(parsed.path).parts
            or parsed.fragment
        ):
            raise PlexIntegrationError("Plex artwork reference is invalid.")
        if not 1 <= maximum_bytes <= 25_000_000:
            raise ValueError("Plex artwork size limit must be between 1 byte and 25 MB.")
        headers = {
            "Accept": "image/jpeg, image/png, image/webp",
            **_CLIENT_HEADERS,
        }
        if self._token is not None:
            headers["X-Plex-Token"] = self._token
        url = urljoin(f"{self.server_url}/", artwork_path.lstrip("/"))
        return self._send(
            lambda: self._transport("GET", url, headers, self._timeout, maximum_bytes)
        )

    # -- 0.8.1: an item's posters, and Plex's logs and scheduled tasks ------------

    def artist_poster_item(self, library_key: str, rating_key: str) -> PlexArtistPosterItem:
        key = _safe_identifier(rating_key, "artist rating key")
        section = _safe_identifier(library_key, "music library key")
        query = urlencode({"includeGuids": 1, "skipRefresh": 1})
        container = self._container(f"/library/metadata/{key}?{query}")
        items = container.get("Metadata")
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            raise PlexIntegrationError("Plex did not return one exact artist.")
        (item,) = items
        item_section = _text(item.get("librarySectionID")) or _text(
            container.get("librarySectionID")
        )
        thumb = _text(item.get("thumb"))
        if (
            item.get("type") != "artist"
            or _text(item.get("ratingKey")) != key
            or item_section != section
            or thumb is None
            or re.fullmatch(rf"/library/metadata/{re.escape(key)}/thumb(?:/[0-9]+)?", thumb) is None
        ):
            raise PlexIntegrationError("Plex could not identify a recoverable artist poster.")
        return PlexArtistPosterItem(
            key,
            _text(item.get("title")),
            _musicbrainz_ids((_text(item.get("guid")), *_external_ids(item))),
            thumb,
        )

    def list_item_posters(self, rating_key: str) -> tuple[PlexPoster, ...]:
        """The posters Plex lists for one item (the selected one marked), read-only."""

        key = _safe_identifier(rating_key, "rating key")
        container = self._container(f"/library/metadata/{key}/posters")
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid poster listing.")
        posters: list[PlexPoster] = []
        for item in metadata:
            if not isinstance(item, dict):
                continue
            reference = _text(item.get("ratingKey"))
            if reference is None or len(reference) > 2048:
                continue
            selected = item.get("selected")
            posters.append(
                PlexPoster(
                    rating_key=reference,
                    key=_text(item.get("key")),
                    selected=selected is True or str(selected).casefold() in {"1", "true"},
                    provider=_text(item.get("provider")),
                    thumb=_text(item.get("thumb")),
                )
            )
        return tuple(posters)

    def select_item_poster(self, rating_key: str, poster_rating_key: str) -> None:
        """Select one of an item's listed posters again (``PUT .../poster?url=``)."""

        key = _safe_identifier(rating_key, "rating key")
        reference = str(poster_rating_key or "").strip()
        if not reference or len(reference) > 2048 or any(ord(ch) < 32 for ch in reference):
            raise ValueError("A Plex poster reference is 1-2048 printable characters.")
        self._command("PUT", f"/library/metadata/{key}/poster?{urlencode({'url': reference})}")

    def download_logs(self, *, maximum_bytes: int = MAX_PLEX_LOG_DOWNLOAD_BYTES) -> bytes:
        """Plex's log download (a zip of its current logs, what Plex Web's Download Logs
        fetches: ``GET /diagnostics/logs``), bounded; read-only."""

        if not 1 <= maximum_bytes <= MAX_PLEX_LOG_DOWNLOAD_BYTES:
            raise ValueError("The Plex log download limit is 1 byte to 64 MB.")
        headers = {
            "Accept": "application/zip, application/octet-stream",
            **_CLIENT_HEADERS,
        }
        if self._token is not None:
            headers["X-Plex-Token"] = self._token
        url = urljoin(f"{self.server_url}/", "diagnostics/logs")
        return self._send(
            lambda: self._transport("GET", url, headers, self._timeout, maximum_bytes)
        )

    def butler_tasks(self) -> tuple[dict[str, Any], ...]:
        """Plex's scheduled maintenance tasks (``GET /butler``: name, title, enabled, interval
        in days ...), read-only."""

        payload = self._request("GET", "/butler")
        container = payload.get("ButlerTasks")
        if not isinstance(container, dict):
            container = payload.get("MediaContainer")
        tasks = container.get("ButlerTask", []) if isinstance(container, dict) else []
        if not isinstance(tasks, list):
            raise PlexIntegrationError("Plex returned an invalid scheduled-task listing.")
        found: list[dict[str, Any]] = []
        for task in tasks[:256]:
            if not isinstance(task, dict) or not _text(task.get("name")):
                continue
            found.append(
                {
                    "name": _text(task.get("name")),
                    "title": _text(task.get("title")),
                    "description": _text(task.get("description")),
                    "enabled": task.get("enabled") is True
                    or str(task.get("enabled")).casefold() in {"1", "true"},
                    "interval_days": _optional_integer(task.get("interval")),
                    "schedule_randomized": task.get("scheduleRandomized") is True
                    or str(task.get("scheduleRandomized")).casefold() in {"1", "true"},
                }
            )
        return tuple(found)

    def compare(
        self,
        *,
        source_path: Path | str,
        plex_path: str,
        expected: Mapping[str, str | None],
        track: PlexTrack | None,
        expected_artist_aliases: Sequence[str] = (),
        expected_album_artist_aliases: Sequence[str] = (),
        artwork_equivalent: bool | None = None,
        poster_missing: bool = False,
    ) -> PlexMetadataComparison:
        """``poster_missing`` (0.8.1): the poster Plex lists could not be fetched
        (HTTP 404), so a file with a cover differs in its artwork though Plex says "present"."""

        mismatched_path = track is not None and not any(
            plex_paths_equivalent(plex_path, path) for path in _track_file_paths(track)
        )
        if track is None or mismatched_path:
            return PlexMetadataComparison(
                source_path=str(source_path),
                plex_path=plex_path,
                rating_key=None,
                status="not_in_plex",
                differences={},
                match_strategy=None,
                match_diagnostic=(
                    "The returned Plex item has no verified path matching the selected source; "
                    "no synchronization claim or mutation target was accepted."
                    if mismatched_path
                    else "No unique Plex path match yet; Synchronize will refresh the selected "
                    "root, "
                    "retry canonical and QNAP-alias paths, and use one full-library fallback."
                ),
            )
        plex_values = {
            "title": track.title,
            "artist": track.artist,
            "album_artist": track.album_artist,
            "album": track.album,
            "date": track.date,
            "artwork": "present" if track.has_artwork else "missing",
        }
        differences = {}
        for field, value in expected.items():
            plex_value = plex_values.get(field)
            # A provider alias may name Plex's artist entity (Album Artist), but the track's own
            # credit is written verbatim: "Stairsteps" is not "The Five Stairsteps" (0.7.8).
            artist_aliases = expected_album_artist_aliases if field == "album_artist" else ()
            same = (
                _same_plex_release_date(value, plex_value)
                if field == "date"
                else (
                    _same_plex_artist(value, plex_value)
                    or any(_same_plex_artist(alias, plex_value) for alias in artist_aliases)
                )
                if field in {"artist", "album_artist"}
                else _same_plex_album(value, plex_value)
                if field == "album"
                else _clean_metadata(value) == _clean_metadata(plex_value)
            )
            if field == "artwork" and same and artwork_equivalent is False:
                same = False
            poster_gone = bool(
                field == "artwork" and same and poster_missing and value == "present"
            )
            if poster_gone:
                same = False
            if not same:
                differences[field] = (
                    ("present · media image", "missing · Plex poster cannot be fetched")
                    if poster_gone
                    else ("present · media image", "present · different Plex image")
                    if field == "artwork"
                    and value == "present"
                    and plex_value == "present"
                    and artwork_equivalent is False
                    else (_text(value), _text(plex_value))
                )
        return PlexMetadataComparison(
            source_path=str(source_path),
            plex_path=plex_path,
            rating_key=track.rating_key,
            status="different" if differences else "synchronized",
            differences=differences,
            match_strategy=track.match_strategy or "exact_path",
            match_diagnostic=None,
        )

    # -- 0.7.98 part A: a listener's user data on an item ---------------------------

    def read_user_data(self, rating_keys: Sequence[str]) -> tuple[PlexUserData, ...]:
        """The user data of exact items (rating, plays, last played, skips, collections, labels,
        moods, genres and which tag fields are user-edited), read in bounded multi-ID requests.

        Plex answers for the account of the token (the server owner's)."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "rating key") for value in rating_keys)
        )
        if len(ordered) > 100_000:
            raise ValueError("One Plex user-data read accepts at most 100,000 rating keys.")
        found: list[PlexUserData] = []
        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            batch = ordered[start : start + _RATING_KEY_BATCH_SIZE]
            query = urlencode({"skipRefresh": 1})
            container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid metadata response.")
            for item in metadata:
                if isinstance(item, dict) and (data := parse_user_data(item)) is not None:
                    found.append(data)
        return tuple(found)

    def read_user_data_with_parts(
        self, rating_keys: Sequence[str]
    ) -> tuple[tuple[PlexUserData, tuple[str, ...]], ...]:
        """0.7.99: :meth:`read_user_data` with each item's media part paths (the
        same bounded multi-ID requests), so a caller that knows an item's rating key from a
        database backup can confirm the item still holds its file without a ``file=`` query
        (which costs Plex a pass over every media part)."""

        ordered = tuple(
            dict.fromkeys(_safe_identifier(value, "rating key") for value in rating_keys)
        )
        if len(ordered) > 100_000:
            raise ValueError("One Plex user-data read accepts at most 100,000 rating keys.")
        found: list[tuple[PlexUserData, tuple[str, ...]]] = []
        for start in range(0, len(ordered), _RATING_KEY_BATCH_SIZE):
            batch = ordered[start : start + _RATING_KEY_BATCH_SIZE]
            query = urlencode({"skipRefresh": 1})
            container = self._container(f"/library/metadata/{','.join(batch)}?{query}")
            metadata = container.get("Metadata", [])
            if not isinstance(metadata, list):
                raise PlexIntegrationError("Plex returned an invalid metadata response.")
            for item in metadata:
                if not isinstance(item, dict) or (data := parse_user_data(item)) is None:
                    continue
                parts: list[str] = []
                for media in item.get("Media") or ():
                    if not isinstance(media, dict):
                        continue
                    for part in media.get("Part") or ():
                        if isinstance(part, dict) and isinstance(part.get("file"), str):
                            parts.append(str(part["file"]))
                found.append((data, tuple(parts)))
        return tuple(found)

    def rate_item(self, rating_key: str, rating: float | None) -> None:
        """Set a listener's rating (0-10, stars x 2) of an item; None clears it."""

        key = _safe_identifier(rating_key, "rating key")
        if rating is not None and not 0 < float(rating) <= 10:
            raise ValueError("A Plex rating is 0-10.")
        value = "-1" if rating is None else f"{float(rating):g}"
        query = urlencode({"key": key, "identifier": _LIBRARY_IDENTIFIER, "rating": value})
        self._command("PUT", f"/:/rate?{query}")

    def scrobble_item(self, rating_key: str) -> None:
        """Count one play of an item (Plex adds one to its play count and sets its last-played
        time to now; there is no setter for either)."""

        key = _safe_identifier(rating_key, "rating key")
        query = urlencode({"key": key, "identifier": _LIBRARY_IDENTIFIER})
        self._command("GET", f"/:/scrobble?{query}")

    def unscrobble_item(self, rating_key: str) -> None:
        """Mark an item unplayed (Plex sets its play count to 0)."""

        key = _safe_identifier(rating_key, "rating key")
        query = urlencode({"key": key, "identifier": _LIBRARY_IDENTIFIER})
        self._command("GET", f"/:/unscrobble?{query}")

    def add_item_tags(
        self,
        library_key: str,
        rating_key: str,
        kind: str,
        values: Sequence[str],
        *,
        existing: Sequence[str],
    ) -> None:
        """Add tags (``collection``, ``label``, ``mood`` or ``genre``) to one track: Plex replaces
        the field's list with the one sent, so the existing tags are sent first; the field is
        locked (a listener's edit)."""

        section = _safe_identifier(library_key, "library key")
        item = _safe_identifier(rating_key, "rating key")
        if kind not in _USER_TAG_KINDS:
            raise ValueError(f"Plex track tags are {', '.join(sorted(_USER_TAG_KINDS))}.")
        unique = list(dict.fromkeys(_validated_tag(value) for value in (*existing, *values)))
        if not values or len(unique) > 500:
            raise ValueError("A Plex tag edit adds 1-500 tags.")
        query: list[tuple[str, str | int]] = [("type", 10), ("id", item)]
        query.extend((f"{kind}[{index}].tag.tag", value) for index, value in enumerate(unique))
        query.append((f"{kind}.locked", 1))
        self._field_edit(section, query)

    def remove_item_tags(
        self,
        library_key: str,
        rating_key: str,
        kind: str,
        values: Sequence[str],
        *,
        locked: bool,
    ) -> None:
        """Remove exactly these tags from one track's field and set its lock as given."""

        section = _safe_identifier(library_key, "library key")
        item = _safe_identifier(rating_key, "rating key")
        if kind not in _USER_TAG_KINDS:
            raise ValueError(f"Plex track tags are {', '.join(sorted(_USER_TAG_KINDS))}.")
        removed = [_validated_tag(value) for value in values]
        if not removed or len(removed) > 500:
            raise ValueError("A Plex tag edit removes 1-500 tags.")
        query: list[tuple[str, str | int]] = [
            ("type", 10),
            ("id", item),
            (f"{kind}[].tag.tag-", ",".join(quote(value, safe="") for value in removed)),
            (f"{kind}.locked", 1 if locked else 0),
        ]
        self._field_edit(section, query)

    def list_playlists(self) -> tuple[PlexPlaylist, ...]:
        """Every audio playlist of the server (0.7.45), read-only."""

        container = self._container("/playlists?playlistType=audio")
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid playlist response.")
        playlists: list[PlexPlaylist] = []
        for item in metadata:
            if not isinstance(item, dict):
                continue
            key = _text(item.get("ratingKey"))
            if key is None:
                continue
            smart = item.get("smart")
            playlists.append(
                PlexPlaylist(
                    rating_key=_safe_identifier(key, "playlist rating key"),
                    title=_text(item.get("title")) or "",
                    smart=smart is True or _text(smart) in {"1", "true"},
                    leaf_count=_optional_integer(item.get("leafCount")),
                    guid=_text(item.get("guid")),
                )
            )
        return tuple(playlists)

    def list_static_audio_playlists(self) -> tuple[PlexPlaylist, ...]:
        """Read only playlists that Plex explicitly identifies as static and audio."""
        container = self._container("/playlists?playlistType=audio")
        return _static_audio_playlists(container)

    def playlist_inventory(self) -> tuple[PlaylistIdentity, ...]:
        """Include smart lists and other media types. Never assume a missing name is free."""
        rows = _complete_playlist_metadata(self._container("/playlists"))
        result: list[PlaylistIdentity] = []
        seen: set[str] = set()
        for row in rows:
            key = str(row["ratingKey"])
            # An untitled list cannot take a name, but its ID remains reserved.
            title = row.get("title") or ""
            if (
                not isinstance(title, str)
                or not re.fullmatch(r"[1-9][0-9]{0,19}", key)
                or key in seen
            ):
                raise PlexIntegrationError("Plex returned an incomplete playlist identity.")
            seen.add(key)
            smart = row.get("smart")
            # Playback, timestamps, artwork and song metadata can change independently.
            stable = {
                k: row.get(k) for k in ("ratingKey", "guid", "title", "playlistType", "smart")
            }
            result.append(
                PlaylistIdentity(
                    key,
                    title,
                    row.get("playlistType") == "audio"
                    and (smart is False or _text(smart) in {"0", "false"}),
                    _optional_integer(row.get("leafCount")),
                    hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest(),
                    hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest(),
                )
            )
        return tuple(result)

    def playlist_exists(self, playlist_rating_key: str) -> bool:
        """Verify a playlist's presence across types when reconciling an exact deletion."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        container = self._container("/playlists")
        rows = _complete_playlist_metadata(container)
        if (
            _optional_integer(container.get("offset", 0)) != 0
            or not ({"totalSize", "size"} & container.keys())
            or len({_text(row["ratingKey"]) for row in rows}) != len(rows)
        ):
            raise PlexIntegrationError("Plex returned an incomplete playlist response.")
        return any(_text(row["ratingKey"]) == key for row in rows)

    def playlist_gone(self, playlist_rating_key: str) -> bool:
        """Without an acknowledged delete, require direct and inventory proof."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        try:
            direct = self._container(f"/playlists/{key}")
        except PlexNotFoundError:
            pass
        else:
            if (
                _optional_integer(direct.get("size")) != 0
                or _optional_integer(direct.get("totalSize", 0)) != 0
                or _optional_integer(direct.get("offset", 0)) != 0
                or direct.get("Metadata", []) != []
                or any(isinstance(value, (list, dict)) and value for value in direct.values())
            ):
                return False
        return not self.playlist_exists(key)

    def create_static_audio_playlist(self, title: str) -> PlexPlaylist:
        """Create one empty static audio playlist and require its returned identity."""
        if not title.strip() or len(title) > 120 or contains_playlist_control(title):
            raise ValueError("A Plex playlist title must have 1 to 120 printable characters.")
        query = urlencode({"type": "audio", "title": title, "smart": 0})
        payload = self._request("POST", f"/playlists?{query}")
        container = payload.get("MediaContainer")
        if isinstance(container, dict):
            matches = _static_audio_playlists(container)
            if len(matches) == 1 and matches[0].title == title:
                return matches[0]
        raise PlexIntegrationError("Plex did not return the exact identity of the new playlist.")

    def delete_static_audio_playlist(self, playlist_rating_key: str) -> None:
        """Remove a confirmed, app-created playlist by its exact identity."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        self._command("DELETE", f"/playlists/{key}")

    def _playlist_window(
        self, key: str, offset: int, limit: int
    ) -> tuple[tuple[PlexPlaylistItem, ...], int | None]:
        container = self._container(
            f"/playlists/{key}/items",
            request_headers={
                "X-Plex-Container-Start": str(offset),
                "X-Plex-Container-Size": str(limit),
            },
        )
        metadata = container.get("Metadata", [])
        if not isinstance(metadata, list):
            raise PlexIntegrationError("Plex returned an invalid playlist item response.")
        if "offset" in container and _optional_integer(container["offset"]) != offset:
            raise PlexIntegrationError("Plex returned another part of the playlist order.")
        if "size" in container and _optional_integer(container["size"]) != len(metadata):
            raise PlexIntegrationError("Plex returned an incomplete playlist item page.")
        total = _optional_integer(container.get("totalSize"))
        if "totalSize" in container and (total is None or total < 0):
            raise PlexIntegrationError("Plex returned an invalid playlist item count.")
        items = []
        for item in metadata:
            entry = _parse_playlist_item(item) if isinstance(item, dict) else None
            if entry is None:
                raise PlexIntegrationError(
                    "Plex returned a playlist entry without its entry id or item."
                )
            items.append(entry)
        return tuple(items), total

    def playlist_item_page(
        self, playlist_rating_key: str, *, offset: int, limit: int
    ) -> tuple[PlexPlaylistItem, ...]:
        """Read just the appended tail. The writer independently checks the playlist count."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        if not 1 <= limit <= PLAYLIST_APPEND_PAGE or not 0 <= offset <= _MAX_PLAYLIST_ITEMS - limit:
            raise ValueError("Choose a bounded playlist page.")
        rows, total = self._playlist_window(key, offset, limit)
        if (
            len(rows) > limit
            or (total is not None and offset + len(rows) != total)
            or len({item.playlist_item_id for item in rows}) != len(rows)
        ):
            raise PlexIntegrationError("Plex did not verify the appended playlist entries.")
        return rows

    def list_playlist_items(self, playlist_rating_key: str) -> tuple[PlexPlaylistItem, ...]:
        """Every entry of one playlist in order (0.7.45), read in bounded pages; fail closed."""

        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        return self._playlist_order(key, _PLAYLIST_PAGE_SIZE)

    def read_after_playlist_page(
        self, playlist_rating_key: str, *, expected: int | None = None
    ) -> tuple[PlexPlaylistItem, ...]:
        """Verify the complete prefix in wider windows under the same response byte limit."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        return self._playlist_order(key, 5_000, expected=expected)

    def _playlist_order(
        self, key: str, window: int, *, expected: int | None = None
    ) -> tuple[PlexPlaylistItem, ...]:
        items: list[PlexPlaylistItem] = []
        seen: set[int] = set()
        offset = 0
        declared_total = None
        while offset < _MAX_PLAYLIST_ITEMS:
            try:
                rows, total = self._playlist_window(key, offset, window)
            except PlexIntegrationError as error:
                # Long tags can overflow a wide verification GET. Keep the verified prefix
                # and read from the same offset. Only the transport's exact size refusal
                # permits a retry. The preceding PUT must never be repeated.
                if window == 1 or error.args != (_RESPONSE_TOO_LARGE,):
                    raise
                window //= 2
                continue
            for entry in rows:
                if entry.playlist_item_id in seen:
                    raise PlexIntegrationError("Plex repeated a paginated playlist response.")
                seen.add(entry.playlist_item_id)
                items.append(entry)
            offset += len(rows)
            if total is not None:
                if declared_total is not None and declared_total != total:
                    raise PlexIntegrationError("The playlist item count changed during paging.")
                declared_total = total
            if declared_total is not None:
                if offset == declared_total:
                    return tuple(items)
                if offset > declared_total or not rows:
                    raise PlexIntegrationError("Plex returned an incomplete playlist order.")
            if len(rows) < window:
                # A short page need not be the end, even when totalSize was omitted.
                if declared_total is None and (not rows or expected is None or offset >= expected):
                    return tuple(items)
                window = max(1, window // 2)
        raise PlexIntegrationError("The playlist exceeded the bounded entry count.")

    def add_playlist_item(
        self, playlist_rating_key: str, rating_key: str, *, machine_identifier: str
    ) -> None:
        """Append one library item to a static playlist (0.7.45)."""

        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        item = _safe_identifier(rating_key, "rating key")
        server = _safe_identifier(machine_identifier, "machine identifier")
        uri = f"server://{server}/com.plexapp.plugins.library/library/metadata/{item}"
        self._command("PUT", f"/playlists/{key}/items?{urlencode({'uri': uri})}")

    def add_playlist_items(
        self, playlist_rating_key: str, rating_keys: tuple[str, ...], *, machine_identifier: str
    ) -> None:
        """Append one bounded, ordered page to a new static playlist."""
        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        server = _safe_identifier(machine_identifier, "machine identifier")
        if (
            not 1 <= len(rating_keys) <= PLAYLIST_APPEND_PAGE
            or len(set(rating_keys)) != len(rating_keys)
            or any(not re.fullmatch(r"[1-9][0-9]{0,19}", item) for item in rating_keys)
        ):
            raise ValueError("Plex needs a page of distinct, numeric song IDs.")
        uri = f"server://{server}/{_LIBRARY_IDENTIFIER}/library/metadata/{','.join(rating_keys)}"
        self._command("PUT", f"/playlists/{key}/items?{urlencode({'uri': uri})}")

    def move_playlist_item(
        self, playlist_rating_key: str, playlist_item_id: int, *, after_item_id: int | None
    ) -> None:
        """Move one entry after another entry, or to the first position (0.7.45)."""

        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        entry = _positive_entry_id(playlist_item_id)
        path = f"/playlists/{key}/items/{entry}/move"
        if after_item_id is not None:
            path += f"?{urlencode({'after': _positive_entry_id(after_item_id)})}"
        self._command("PUT", path)

    def remove_playlist_item(self, playlist_rating_key: str, playlist_item_id: int) -> None:
        """Remove one entry (not the library item) from a static playlist (0.7.45)."""

        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        entry = _positive_entry_id(playlist_item_id)
        self._command("DELETE", f"/playlists/{key}/items/{entry}")

    def clear_playlist_items(self, playlist_rating_key: str) -> None:
        """Take every entry out of a static playlist; the playlist itself stays (0.9.11). The
        caller holds a copy of the entries it has read back. A long playlist takes Plex longer than
        other commands, and an answer that comes too late helps nobody."""

        key = _safe_identifier(playlist_rating_key, "playlist rating key")
        self._request_bytes("DELETE", f"/playlists/{key}/items", timeout=max(self._timeout, 60.0))

    def _whole_listing(self, path: str, *, limit: int, kind: str, incomplete: str) -> list[object]:
        """Every entry of one listing, in pages that Plex accepts, or an error.

        The library can change between two pages. Each page therefore starts with the last entry
        of the one before: if another entry is there, the listing moved and could have a gap.
        """

        entries: list[object] = []
        while True:
            start = max(0, len(entries) - 1)
            container = self._container(
                path,
                request_headers={
                    "X-Plex-Container-Start": str(start),
                    "X-Plex-Container-Size": str(PLEX_MAX_PAGE_SIZE),
                },
            )
            page = container.get("Metadata", [])
            if not isinstance(page, list):
                raise PlexIntegrationError(f"Plex returned an invalid {kind} response.")
            total = _integer(container.get("totalSize"), -1)
            fresh = page
            if entries:
                if not page or not _same_entry(entries[-1], page[0]):
                    raise PlexIntegrationError(incomplete)
                fresh = page[1:]
            entries.extend(fresh)
            if max(total, len(entries)) > limit:
                raise PlexIntegrationError(incomplete)
            # Without a total, a page that isn't full is the last one.
            if len(entries) >= total if total >= 0 else len(page) < PLEX_MAX_PAGE_SIZE:
                return entries
            if not fresh:
                raise PlexIntegrationError(incomplete)

    def _container(
        self,
        path: str,
        *,
        request_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        retry = self._read_retry
        with work_wait.waiting(work_wait.PLEX):
            payload = (
                self._request("GET", path, request_headers=request_headers)
                if retry is None
                else retry.run(lambda: self._request("GET", path, request_headers=request_headers))
            )
        container = payload.get("MediaContainer")
        if not isinstance(container, dict):
            raise PlexIntegrationError("Plex returned an invalid response envelope.")
        return container

    def _request(
        self,
        method: str,
        path: str,
        *,
        request_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        encoded = self._request_bytes(method, path, request_headers=request_headers)
        try:
            payload = json.loads(encoded.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise PlexIntegrationError("Plex returned unreadable metadata.") from exc
        if not isinstance(payload, dict):
            raise PlexIntegrationError("Plex returned an invalid response.")
        return payload

    def _command(self, method: str, path: str) -> None:
        """Send a successful Plex command whose response body is intentionally optional."""

        self._request_bytes(method, path)

    def _request_bytes(
        self,
        method: str,
        path: str,
        *,
        request_headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> bytes:
        headers = {
            "Accept": "application/json",
            **_CLIENT_HEADERS,
            "X-Plex-Pms-Api-Version": "1.2.2",
        }
        if self._token is not None:
            headers["X-Plex-Token"] = self._token
        if request_headers:
            headers.update(request_headers)
        url = urljoin(f"{self.server_url}/", path.lstrip("/"))
        return self._send(
            lambda: self._transport(
                method, url, headers, timeout or self._timeout, _MAX_RESPONSE_BYTES
            )
        )


def _observed(send: Callable[[], bytes]) -> bytes:
    """0.7.98 part B: every outcome of a Plex request tells the Plex health tracker
    whether Plex answers (a long 503 outage is reported in system.status and plex.status). The
    0.7.98 merge routes every request through it: the JSON reads and commands (part A's user-data
    reads, ratings, scrobbles and tag edits among them), the artwork fetch and the poster upload."""

    try:
        payload = send()
    except PlexUnavailableError as exc:
        observe_unavailable(exc.cause, str(exc))
        raise
    except PlexIntegrationError:
        observe_answered()
        raise
    observe_answered()
    return payload


def discover_mapping(
    library: PlexLibrary,
    *,
    candidate_windows_roots: Sequence[str],
) -> tuple[str, str] | None:
    """Choose the first reachable Windows root whose suffix matches a Plex location."""

    for plex_root in library.locations:
        plex_name = PurePosixPath(plex_root).name.casefold()
        for windows_root in candidate_windows_roots:
            path = Path(windows_root)
            if path.name.casefold() == plex_name and path.is_dir():
                return str(path), plex_root
    return None


def windows_root_candidates(
    configured: Sequence[str], library_roots: Sequence[Path | str]
) -> tuple[str, ...]:
    """The local folders Settings > Integrations > Test & Discover offers ``discover_mapping``.

    0.7.71 (part D): the configured Windows music root and default location first, then every
    saved library root and each folder above it (a root inside the music folder, such as
    ``<drive>\\Music\\Albums``, offers ``<drive>\\Music``), in that order without repeats. Until
    0.7.71 two hard-coded folders were tried as well, whatever was configured.
    """

    candidates: list[str] = [value.strip() for value in configured if value.strip()]
    for root in library_roots:
        path = Path(root)
        candidates.append(str(path))
        candidates.extend(
            str(parent) for parent in path.parents if str(parent) != path.anchor and parent.name
        )
    return tuple(dict.fromkeys(candidates))


def _validated_server_url(value: str) -> str:
    endpoint = parse_server_endpoint(value, service="Plex")
    if endpoint.scheme == "http" and not resolves_to_private_network(endpoint):
        raise ValueError("Unencrypted Plex connections are limited to private network hosts.")
    return endpoint.base_url


def _urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    timeout: float,
    max_bytes: int,
) -> bytes:
    request = Request(url, method=method, headers=dict(headers))
    try:
        with build_opener(_NoRedirectHandler()).open(request, timeout=timeout) as response:
            final = urlparse(response.geturl())
            initial = urlparse(url)
            if final.hostname != initial.hostname or final.scheme != initial.scheme:
                raise PlexIntegrationError(
                    "Plex redirected the request outside the configured server."
                )
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > max_bytes:
                raise PlexIntegrationError(_RESPONSE_TOO_LARGE)
            payload = cast("bytes", response.read(max_bytes + 1))
            # A reply that names no status (not urllib's) is not a proven HTTP 200.
            status = getattr(response, "status", None)
            if status is None and callable(getattr(response, "getcode", None)):
                status = response.getcode()
    except HTTPError as exc:
        raise _http_error(exc.code) from exc
    except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise _unavailable_error(exc, timeout) from exc
    if len(payload) > max_bytes:
        raise PlexIntegrationError(_RESPONSE_TOO_LARGE)
    if _ADMIN_PROBE.get() and status != 200:
        # 0.8.64 (review T1011e): the admin check counts HTTP 200 only.
        raise PlexIntegrationError(f"Plex answered the admin check with HTTP {status}.")
    CREDENTIALS.accepted("plex")
    return payload


def _urllib_upload_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    timeout: float,
    max_bytes: int,
    body: bytes,
) -> bytes:
    """Send a bounded same-origin Plex command with an explicit binary body."""

    request = Request(url, data=body, method=method, headers=dict(headers))
    try:
        with build_opener(_NoRedirectHandler()).open(request, timeout=timeout) as response:
            final = urlparse(response.geturl())
            initial = urlparse(url)
            if final.hostname != initial.hostname or final.scheme != initial.scheme:
                raise PlexIntegrationError(
                    "Plex redirected the request outside the configured server."
                )
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > max_bytes:
                raise PlexIntegrationError("Plex response exceeded the safe size limit.")
            payload = cast("bytes", response.read(max_bytes + 1))
    except HTTPError as exc:
        raise _http_error(exc.code) from exc
    except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise _unavailable_error(exc, timeout) from exc
    if len(payload) > max_bytes:
        raise PlexIntegrationError("Plex response exceeded the safe size limit.")
    CREDENTIALS.accepted("plex")
    return payload


def _parse_track(item: Mapping[str, Any]) -> PlexTrack | None:
    media = item.get("Media", [])
    paths: list[str] = []
    if isinstance(media, list):
        for medium in media:
            if not isinstance(medium, dict):
                continue
            parts = medium.get("Part", [])
            if isinstance(parts, list):
                # A file path is kept exactly as Plex stores it (0.7.21): "Artist -  Title.mp3"
                # (two spaces) is another file than "Artist - Title.mp3".
                paths.extend(
                    path
                    for part in parts
                    if isinstance(part, dict) and (path := _path_text(part.get("file"))) is not None
                )
    if not paths:
        return None
    date = _text(item.get("originallyAvailableAt"))
    if date is None and item.get("year") is not None:
        date = str(item["year"])
    album_artist = _text(item.get("grandparentTitle"))
    return PlexTrack(
        rating_key=_required_text(item.get("ratingKey"), "track rating key"),
        file_path=paths[0],
        title=_text(item.get("title")),
        # ``originalTitle`` is the editable, track-level Artist field in Plex.  Do not
        # substitute the album hierarchy artist when it is absent: Plex may render the
        # inherited Album Artist in list views while leaving the track's Edit > Artist
        # value empty.  Keeping the missing value observable lets synchronization write
        # and lock the explicit track Artist requested by the user.
        artist=_text(item.get("originalTitle")),
        album=_text(item.get("parentTitle")),
        date=date,
        has_artwork=bool(_text(item.get("thumb")) or _text(item.get("parentThumb"))),
        artwork_path=_text(item.get("thumb")) or _text(item.get("parentThumb")),
        file_paths=tuple(dict.fromkeys(paths)),
        parent_rating_key=_text(item.get("parentRatingKey")),
        album_artist=album_artist,
        artist_rating_key=_text(item.get("grandparentRatingKey")),
        updated_at=_optional_integer(item.get("updatedAt")),
        track_number=_optional_integer(item.get("index")),
        duration_ms=_optional_integer(item.get("duration")),
    )


def _parse_artist(item: Mapping[str, Any]) -> PlexArtist | None:
    rating_key = _text(item.get("ratingKey"))
    if rating_key is None or not rating_key.isascii():
        return None
    return PlexArtist(
        rating_key=rating_key,
        title=_text(item.get("title")),
        guid=_text(item.get("guid")),
        album_count=_optional_integer(item.get("childCount")),
    )


def _parse_artist_details(item: Mapping[str, Any]) -> PlexArtistDetails | None:
    """An artist item exactly as Plex stores it (0.7.62); field locks from ``Field``."""

    rating_key = _text(item.get("ratingKey"))
    if rating_key is None or not rating_key.isascii():
        return None
    locked: set[str] = set()
    fields = item.get("Field", [])
    if isinstance(fields, list):
        for entry in fields:
            if (
                isinstance(entry, dict)
                and isinstance(entry.get("name"), str)
                and (entry.get("locked") is True or entry.get("locked") in {1, "1", "true"})
            ):
                locked.add(str(entry["name"]))
    return PlexArtistDetails(
        rating_key=rating_key,
        title=_exact_text(item.get("title")),
        title_sort=_exact_text(item.get("titleSort")),
        guid=_text(item.get("guid")),
        title_locked="title" in locked,
        title_sort_locked="titleSort" in locked,
    )


def _media_part_paths(item: Mapping[str, Any]) -> tuple[str, ...]:
    paths: list[str] = []
    media = item.get("Media", [])
    if isinstance(media, list):
        for medium in media:
            parts = medium.get("Part", []) if isinstance(medium, dict) else []
            if isinstance(parts, list):
                paths.extend(
                    path
                    for part in parts
                    if isinstance(part, dict) and (path := _path_text(part.get("file"))) is not None
                )
    return tuple(dict.fromkeys(paths))


def _parse_item_plays(item: Mapping[str, Any]) -> PlexItemPlays | None:
    """0.8.64: a track's plays from a restricted listing; an item without a rating key, of
    another type, or without a file is skipped."""

    rating_key = _text(item.get("ratingKey"))
    if rating_key is None or not rating_key.isascii() or item.get("type") not in {None, "track"}:
        return None
    paths = _media_part_paths(item)
    if not paths:
        return None
    count = _optional_integer(item.get("viewCount"))
    last = _optional_integer(item.get("lastViewedAt"))
    return PlexItemPlays(
        rating_key=rating_key,
        view_count=max(0, count or 0),
        last_viewed_at=last if last is not None and last > 0 else None,
        file_paths=paths,
        user_rating=_plays_rating(item.get("userRating")),
    )


def _plays_rating(value: object) -> float | None:
    """0.8.64: a track's ``userRating`` (0-10, one decimal); None when unrated or invalid."""

    if value is None or isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    if number != number or number <= 0:
        return None
    return min(10.0, round(number, 1))


def _signed_in(container: Mapping[str, Any]) -> bool:
    """0.8.64: whether the server's root reports it is signed in to Plex
    (``myPlexSigninState`` "ok" and ``myPlex`` not false). The account name it may carry
    is not read."""

    state = container.get("myPlexSigninState")
    flag = container.get("myPlex")
    return isinstance(state, str) and state == "ok" and flag not in (False, 0, "0", "false")


def _history_entry_id(item: Mapping[str, Any]) -> str | None:
    """0.8.64: a history entry's own id (``historyKey``, ``/status/sessions/history/<id>``)."""

    key = _text(item.get("historyKey"))
    if key is None:
        return None
    entry = key.rstrip("/").rsplit("/", 1)[-1]
    return entry if entry.isascii() and entry.isalnum() and len(entry) <= 64 else None


def _parse_play(item: Mapping[str, Any]) -> PlexPlay | None:
    """0.8.64: one history entry of a track; any other entry (a video, a malformed one) is
    skipped."""

    if item.get("type") != "track":
        return None
    entry = _history_entry_id(item)
    rating_key = _text(item.get("ratingKey"))
    account = _optional_integer(item.get("accountID"))
    viewed = _optional_integer(item.get("viewedAt"))
    if (
        entry is None
        or rating_key is None
        or not rating_key.isascii()
        or len(rating_key) > 64
        or account is None
        or account < 0
        or viewed is None
        or viewed <= 0
    ):
        return None
    return PlexPlay(entry, account, rating_key, viewed)


def _parse_membership(item: Mapping[str, Any]) -> PlexTrackMembership | None:
    rating_key = _text(item.get("ratingKey"))
    if rating_key is None or not rating_key.isascii():
        return None
    paths: list[str] = []
    media = item.get("Media", [])
    if isinstance(media, list):
        for medium in media:
            parts = medium.get("Part", []) if isinstance(medium, dict) else []
            if isinstance(parts, list):
                paths.extend(
                    path
                    for part in parts
                    if isinstance(part, dict) and (path := _path_text(part.get("file"))) is not None
                )
    if not paths:
        return None
    return PlexTrackMembership(
        rating_key=rating_key,
        artist_rating_key=_text(item.get("grandparentRatingKey")),
        album_rating_key=_text(item.get("parentRatingKey")),
        file_paths=tuple(dict.fromkeys(paths)),
    )


def _exact_text(value: object) -> str | None:
    """A text attribute exactly as Plex stores it (0.7.62), ``None`` when absent or blank."""

    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return None
    return value


def _parse_album(item: Mapping[str, Any]) -> PlexAlbum | None:
    rating_key = _text(item.get("ratingKey"))
    if rating_key is None or not rating_key.isascii():
        return None
    rating = item.get("userRating")
    return PlexAlbum(
        rating_key=rating_key,
        title=_text(item.get("title")) or "",
        artist_rating_key=_text(item.get("parentRatingKey")),
        artist_title=_text(item.get("parentTitle")),
        year=_optional_integer(item.get("year")),
        guid=_text(item.get("guid")),
        added_at=_optional_integer(item.get("addedAt")),
        updated_at=_optional_integer(item.get("updatedAt")),
        view_count=_optional_integer(item.get("viewCount")),
        user_rating=(
            float(rating)
            if isinstance(rating, int | float) and not isinstance(rating, bool)
            else None
        ),
        last_viewed_at=_optional_integer(item.get("lastViewedAt")),
        originally_available_at=_text(item.get("originallyAvailableAt")),
        thumb=_text(item.get("thumb")),
    )


def _complete_playlist_metadata(container: Mapping[str, Any]) -> list[dict[str, Any]]:
    metadata = container.get("Metadata")
    if metadata is None and any(
        _optional_integer(container.get(field)) == 0 for field in ("size", "totalSize")
    ):
        metadata = []
    if not isinstance(metadata, list):
        raise PlexIntegrationError("Plex returned an invalid playlist response.")
    for name in ("size", "totalSize"):
        if name in container and _optional_integer(container[name]) != len(metadata):
            raise PlexIntegrationError("Plex returned an incomplete playlist response.")
    rows: list[dict[str, Any]] = []
    for entry in metadata:
        if not isinstance(entry, dict) or _text(entry.get("ratingKey")) is None:
            raise PlexIntegrationError("Plex returned a playlist without its item identity.")
        rows.append(entry)
    return rows


def _static_audio_playlists(container: Mapping[str, Any]) -> tuple[PlexPlaylist, ...]:
    result: list[PlexPlaylist] = []
    for item in _complete_playlist_metadata(container):
        if item.get("playlistType") != "audio":
            continue
        smart = item.get("smart")
        if smart is not False and _text(smart) not in {"0", "false"}:
            continue
        key = _text(item.get("ratingKey"))
        title = item.get("title")
        if key is None or not isinstance(title, str) or not title.strip():
            raise PlexIntegrationError("Plex returned a playlist with incomplete identity.")
        if not key.isascii() or not key.isdecimal() or key.startswith("0") or len(key) > 20:
            raise PlexIntegrationError("Plex returned an invalid playlist identity.")
        result.append(PlexPlaylist(key, title, False, _optional_integer(item.get("leafCount"))))
    if len({item.rating_key for item in result}) != len(result):
        raise PlexIntegrationError("Plex returned repeated playlist identities.")
    return tuple(result)


def _parse_playlist_item(item: Mapping[str, Any]) -> PlexPlaylistItem | None:
    entry_id = _optional_integer(item.get("playlistItemID"))
    rating_key = _text(item.get("ratingKey"))
    if entry_id is None or entry_id <= 0 or rating_key is None:
        return None
    paths: list[str] = []
    media = item.get("Media", [])
    if isinstance(media, list):
        for medium in media:
            parts = medium.get("Part", []) if isinstance(medium, dict) else []
            if isinstance(parts, list):
                paths.extend(
                    path
                    for part in parts
                    if isinstance(part, dict) and (path := _path_text(part.get("file"))) is not None
                )
    return PlexPlaylistItem(
        playlist_item_id=entry_id,
        rating_key=rating_key,
        guid=_text(item.get("guid")),
        title=_text(item.get("title")),
        artist=_text(item.get("originalTitle")) or _text(item.get("grandparentTitle")),
        file_paths=tuple(dict.fromkeys(paths)),
        album=_text(item.get("parentTitle")),
        album_artist=_text(item.get("grandparentTitle")),
        seconds=None if not (length := _optional_integer(item.get("duration"))) else length / 1000,
    )


def _positive_entry_id(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2**63:
        raise ValueError("A Plex playlist entry id is invalid.")
    return value


def _validated_tag(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("A Plex tag is text.")
    text = " ".join(value.split())
    if not text or "\x00" in text or len(text) > 512:
        raise ValueError("A Plex tag is empty or exceeds the safe limit.")
    return text


def parse_user_data(item: Mapping[str, Any]) -> PlexUserData | None:
    """0.7.98 part A: one metadata item's user data (``None`` without a key)."""

    key = _text(item.get("ratingKey"))
    if key is None:
        return None
    tags: dict[str, list[str]] = {}
    for element, kind in _USER_TAG_ELEMENTS.items():
        entries = item.get(element)
        if isinstance(entries, list):
            tags[kind] = [
                str(entry.get("tag"))
                for entry in entries
                if isinstance(entry, dict) and _text(entry.get("tag")) is not None
            ]
    fields = item.get("Field")
    locked = frozenset(
        str(entry.get("name"))
        for entry in (fields if isinstance(fields, list) else [])
        if isinstance(entry, dict)
        and entry.get("name") in _USER_TAG_KINDS
        and (entry.get("locked") is True or _text(entry.get("locked")) in {"1", "true"})
    )
    return PlexUserData.of(
        rating_key=key,
        guid=_text(item.get("guid")),
        title=_text(item.get("title")),
        user_rating=item.get("userRating"),
        view_count=item.get("viewCount"),
        last_viewed_at=item.get("lastViewedAt"),
        skip_count=item.get("skipCount"),
        last_skipped_at=item.get("lastSkippedAt"),
        tags=tags,
        locked=locked,
        source="plex",
    )


def _optional_integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def _artist_edit_value(value: str, field: str) -> str:
    """Keep the spelling and spacing of the saved Plex field on Undo."""
    _validated_metadata_edit_value(value, field)
    if len(value) > 1000 or any(ord(char) < 32 for char in value):
        raise ValueError(f"Invalid Plex {field}.")
    return value


def _validated_metadata_edit_value(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"Plex {field} metadata must be text.")
    normalized = " ".join(value.split()).strip()
    if not normalized or "\x00" in normalized or len(normalized) > 1000:
        raise ValueError(f"Plex {field} metadata is empty or exceeds the safe limit.")
    return normalized


def _plex_edit_text(value: str) -> str:
    """Use stable ASCII display punctuation accepted by Plex's legacy reparenting route.

    Only the reparenting fields (``artist.title.value``, ``album.title.value``, 0.6.11) use it;
    scalar fields are sent exactly (0.7.46).
    """

    return value.translate(_PLEX_PATH_PUNCTUATION)


def _plex_release_date(value: str) -> str:
    """Return the full ISO date required by Plex from common audio-tag date precision."""

    parts = value.split("-")
    try:
        if len(parts) == 1 and len(parts[0]) == 4:
            parsed = date(int(parts[0]), 1, 1)
        elif len(parts) == 2 and len(parts[0]) == 4 and len(parts[1]) == 2:
            parsed = date(int(parts[0]), int(parts[1]), 1)
        elif len(parts) == 3:
            parsed = date.fromisoformat(value)
        else:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Plex release date must be YYYY, YYYY-MM, or YYYY-MM-DD.") from exc
    return parsed.isoformat()


def _same_plex_release_date(expected: object, current: object) -> bool:
    expected_text = _text(expected)
    current_text = _text(current)
    if expected_text is None or current_text is None:
        return expected_text == current_text
    try:
        normalized_expected = _plex_release_date(expected_text)
        normalized_current = _plex_release_date(current_text)
    except ValueError:
        return _clean_metadata(expected_text) == _clean_metadata(current_text)
    if len(expected_text) == 4:
        return normalized_expected[:4] == normalized_current[:4]
    if len(expected_text) == 7:
        return normalized_expected[:7] == normalized_current[:7]
    return normalized_expected == normalized_current


def _same_plex_artist(expected: object, current: object) -> bool:
    """Accept only conservative display aliases; never guess unrelated artist identities."""

    return _plex_artist_key(expected) == _plex_artist_key(current)


def plex_artist_names_equal(expected: object, current: object) -> bool:
    """The conservative Artist equality used by comparisons, for callers outside this module."""

    return _same_plex_artist(expected, current)


def _plex_artist_key(value: object) -> str | None:
    """Fold an artist name for comparison; ``None`` for an empty name."""

    cleaned = _clean_metadata(value)
    if cleaned is None:
        return None
    normalized = " ".join(cleaned.replace("+", " and ").replace("&", " and ").split())
    if normalized.startswith("the "):
        normalized = normalized[4:]
    number_words = {
        "zero": "0",
        "one": "1",
        "two": "2",
        "three": "3",
        "four": "4",
        "five": "5",
        "six": "6",
        "seven": "7",
        "eight": "8",
        "nine": "9",
        "ten": "10",
    }
    normalized = " ".join(number_words.get(token, token) for token in normalized.split())
    # Artist-credit punctuation changes often accompany Plex hierarchy reparenting. Fold
    # only display punctuation and whitespace; spelling, digits, accents, and every name
    # token still have to agree, so this cannot turn Brasil '65 into Brasil '66 or accept a
    # shortened/unrelated credit without explicit provider-backed aliases.
    return "".join(character for character in normalized if character.isalnum())


def plex_artist_names_same_identity(expected: object, current: object) -> bool:
    """Whether a Plex artist container's title names the expected album artist (0.7.21).

    Exact folded identity: the Artist comparison key of both names must be equal. The key folds
    case, whitespace, punctuation and its look-alikes (typographic apostrophes, quotes and dashes,
    U+2044 for "/"), "&"/"+"/"and", number words and a leading "The"; every letter and digit must
    still agree. There is no containment or similarity: "Dan O'Day" is not "Alan O\u2019Day",
    while "The B-52's" and "The B\u201052\u2019s" or "AC/DC" and "AC\u2044DC" are one artist.
    "Various Artists" matches only "Various Artists". A different name is an artist Plex's agent
    matched to someone else. (0.7.19 also accepted containment and 85 % similarity.)
    """

    left = _plex_artist_key(_lookalike_repaired(expected))
    right = _plex_artist_key(_lookalike_repaired(current))
    if left is None or right is None:
        return left is None and right is None
    if left in _VARIOUS_ARTIST_KEYS or right in _VARIOUS_ARTIST_KEYS:
        return left in _VARIOUS_ARTIST_KEYS and right in _VARIOUS_ARTIST_KEYS
    if not left or not right:
        return _clean_metadata(expected) == _clean_metadata(current)
    return left == right


def _lookalike_repaired(value: object) -> object:
    return repair_lookalike_punctuation(value) if isinstance(value, str) else value


def _same_plex_album(expected: object, current: object) -> bool:
    """Ignore only a conservative trailing year/volume package suffix added by a catalog."""

    expected_clean = _clean_metadata(expected)
    current_clean = _clean_metadata(current)
    if expected_clean == current_clean:
        return True
    if expected_clean is None or current_clean is None:
        return False
    suffix = re.compile(r"\s*\[(?:19|20)\d{2}(?:\s*[-\u2013]\s*\d{1,3})?\]\s*$")
    return suffix.sub("", expected_clean) == suffix.sub("", current_clean)


def _normalize_plex_path(value: str) -> str:
    return unicodedata.normalize("NFC", str(PurePosixPath(value.replace("\\", "/"))))


def normalize_plex_path(value: str) -> str:
    """One exact (NFC, forward-slash) spelling of a Plex path; letter case is kept."""

    return _normalize_plex_path(value)


def _plex_path_key(value: str) -> str:
    return _normalize_plex_path(value).casefold()


def plex_path_spelling(value: str) -> tuple[str, ...]:
    """Keep literal Unicode and case when comparing QNAP volume aliases."""
    return _qnap_alias_parts(PurePosixPath(value.replace("\\", "/")).parts)


def plex_path_match_key(value: str) -> tuple[str, ...]:
    """A lookup key under which equivalent Plex paths agree (0.7.45).

    Display punctuation and case are folded as in :func:`plex_paths_equivalent`, and the QNAP
    ``/share/CACHEDEVn_DATA`` volume segment is dropped, so a mapped Windows path finds the
    playlist entry whose Plex path spells the same file.
    """

    return _qnap_alias_parts(_plex_path_identity_key(value))


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def _qnap_alias_parts(parts: tuple[str, ...]) -> tuple[str, ...]:
    """Drop the QNAP ``CACHEDEVn_DATA`` volume segment of ``/share/CACHEDEVn_DATA/<share>``."""

    if (
        len(parts) >= 3
        and parts[0] == "/"
        and parts[1].casefold() == "share"
        and re.fullmatch(r"cachedev[0-9]+_data", parts[2].casefold()) is not None
    ):
        return parts[:2] + parts[3:]
    return parts


def _plex_filename_key(value: str) -> str:
    return PurePosixPath(_normalize_plex_path(value)).name.casefold()


def _plex_component_identity_key(value: str) -> str:
    """Fold filesystem-equivalent display punctuation without fuzzy title matching."""

    normalized = unicodedata.normalize("NFKC", value.translate(_PLEX_PATH_PUNCTUATION))
    return normalized.casefold()


def _plex_path_identity_key(value: str) -> tuple[str, ...]:
    return tuple(
        _plex_component_identity_key(part)
        for part in PurePosixPath(_normalize_plex_path(value)).parts
    )


def _plex_filename_identity_key(value: str) -> str:
    return _plex_component_identity_key(PurePosixPath(_normalize_plex_path(value)).name)


def _track_file_paths(track: PlexTrack) -> tuple[str, ...]:
    return track.file_paths or (track.file_path,)


def resolve_new_item_tracks(
    expected_paths: Iterable[str], tracks: Iterable[PlexTrack]
) -> dict[str, PlexTrack]:
    """Bind expected Plex paths to the new items that hold exactly them (0.7.59).

    ``tracks`` are items Plex created after a watermark (``list_tracks_added_after``). A path is
    bound only to the one item whose media part has exactly its spelling (NFC, letter case
    kept): no case, punctuation or QNAP-alias folding, and never when two new items hold it.
    That is the evidence a cached path identity carries (a fresh read of the item showing that
    exact file); every other path keeps the exact-path lookups. Keys are the expected paths in
    their normalized spelling; the tracks carry ``matched_path`` and ``match_strategy``
    ``new_item``.
    """

    holders: dict[str, dict[str, PlexTrack]] = {}
    for track in tracks:
        for path in _track_file_paths(track):
            holders.setdefault(_normalize_plex_path(path), {})[track.rating_key] = track
    bound: dict[str, PlexTrack] = {}
    for raw in expected_paths:
        expected = _normalize_plex_path(raw)
        found = holders.get(expected, {})
        if len(found) == 1:
            (track,) = found.values()
            bound[expected] = replace(track, matched_path=expected, match_strategy="new_item")
    return bound


def plex_paths_equivalent(left: str, right: str) -> bool:
    """Require complete canonical paths or a supported QNAP volume-root alias.

    A shared album directory and filename do not prove that two library copies are
    the same file. Only the explicit /share/CACHEDEVn_DATA/share-name root segment
    may be omitted; every remaining component must agree. Two different volumes
    are never made equivalent by stripping both of their roots.
    """

    if not left.strip() or not right.strip():
        return False
    if left == right and left.isascii() and ".." not in left:
        return True
    left_parts, right_parts = _plex_path_identity_key(left), _plex_path_identity_key(right)
    if ".." in left_parts or ".." in right_parts:
        return False
    if left_parts == right_parts:
        return True
    for expanded, alias in ((left_parts, right_parts), (right_parts, left_parts)):
        if (
            len(expanded) >= 5
            and len(expanded) == len(alias) + 1
            and expanded[:2] == alias[:2] == ("/", "share")
            and re.fullmatch(r"cachedev[0-9]+_data", expanded[2]) is not None
            and expanded[:2] + expanded[3:] == alias
        ):
            return True
    return False


def _resolve_track_matches(
    expected_paths: Sequence[str],
    candidates: Sequence[PlexTrack],
    *,
    distinct_file: DistinctFileProbe | None = None,
    ambiguous: set[str] | None = None,
) -> dict[str, PlexTrack]:
    """Bind each expected path only to one unambiguous Plex media item.

    Exact canonical equality wins. Only supported QNAP root aliases can follow it;
    an arbitrary shared relative suffix is never physical-file authority.

    0.7.19: every expected path is first bound to an item with its exact spelling, before any
    folded (letter case, display punctuation, QNAP alias) match may take an item, so a folded
    match never steals the item of another requested file. A folded match is also refused when
    ``distinct_file`` reports that the item's Plex path is another existing local file.

    ``ambiguous`` (0.9.7) receives each expected path that more than one item matched in a pass
    (it may still resolve in a later pass or call).
    """

    resolved: dict[str, PlexTrack] = {}
    used_rating_keys: set[str] = set()
    unique_candidates = tuple(
        {
            (
                track.rating_key,
                tuple(_plex_path_key(path) for path in _track_file_paths(track)),
            ): track
            for track in candidates
        }.values()
    )
    expected_list = tuple(
        dict.fromkeys(
            expected
            for expected in (_normalize_plex_path(raw) for raw in expected_paths)
            if plex_paths_equivalent(expected, expected)
        )
    )
    passes: tuple[tuple[str, Callable[[str, str], bool]], ...] = (
        ("exact_path", lambda expected, path: _normalize_plex_path(path) == expected),
        (
            "canonical_path",
            lambda expected, path: _plex_path_key(path) == _plex_path_key(expected),
        ),
        (
            "canonical_punctuation_path",
            lambda expected, path: (
                _plex_path_identity_key(path) == _plex_path_identity_key(expected)
            ),
        ),
        ("unique_relative_path", plex_paths_equivalent),
    )
    for strategy, matches in passes:
        folded = strategy != "exact_path"
        for expected in expected_list:
            if expected in resolved:
                continue
            found = [
                track
                for track in unique_candidates
                if track.rating_key not in used_rating_keys
                and any(
                    matches(expected, path)
                    and not (folded and distinct_file is not None and distinct_file(expected, path))
                    for path in _track_file_paths(track)
                )
            ]
            if len(found) != 1:
                if len(found) > 1 and ambiguous is not None:
                    ambiguous.add(expected)
                continue
            track = found[0]
            resolved[expected] = replace(track, matched_path=expected, match_strategy=strategy)
            used_rating_keys.add(track.rating_key)
    return resolved


def _clean_metadata(value: object) -> str | None:
    if value is None:
        return None
    clean = " ".join(str(value).split()).strip()
    return (
        unicodedata.normalize("NFKC", clean.translate(_PLEX_PATH_PUNCTUATION)).casefold()
        if clean
        else None
    )


def _safe_identifier(value: str, label: str) -> str:
    clean = value.strip()
    if (
        not clean
        or len(clean) > 128
        or not all(character.isalnum() or character in "-_" for character in clean)
    ):
        raise ValueError(f"Plex {label} is invalid.")
    return clean


def _text(value: object) -> str | None:
    clean = " ".join(str(value).split()).strip() if isinstance(value, (str, int)) else ""
    return clean or None


def _path_text(value: object) -> str | None:
    """A Plex path exactly as the server stores it, or ``None`` (0.7.21).

    Unlike ``_text`` this never collapses repeated whitespace or trims the ends: Plex stored
    ".../Weird Al Yankovic -  White And Nerdy.mp3" (two spaces), and the collapsed spelling is
    no file at all, so the track was never matched. An empty, blank or NUL-bearing value is
    rejected.
    """

    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return None
    return value


def _required_text(value: object, label: str) -> str:
    result = _text(value)
    if result is None:
        raise PlexIntegrationError(f"Plex response omitted the {label}.")
    return result


def _same_entry(one: object, other: object) -> bool:
    if not isinstance(one, dict) or not isinstance(other, dict):
        return False
    key = one.get("ratingKey")
    return key is not None and str(key) == str(other.get("ratingKey"))


def _integer(value: object, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default
