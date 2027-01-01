"""Plex album posters Plex lost: the audit, the misidentified albums, the repair and its undo;
0.8.1.

Plex can lose album posters: recently added or changed albums point at poster images Plex no
longer has (``/library/metadata/<k>/thumb/<ts>`` answers HTTP 404) or have none, while their files
embed good covers. Each album's majority embedded cover, uploaded with
``PlexClient.set_item_artwork``, fixes them; Plex takes at most 10 MB, so a larger image (such as
an 11 MB 2842 px PNG) goes up as a re-encoded copy. Albums that embed no cover at all mostly carry
wrong or placeholder tags ("[Unknown Album]" by an unrelated artist in another act's folder, one
band's track in another band's folder, "Ana Rivera" in an "Ana Riviera" folder): they are
researched, never "repaired". The folder artist stops at the library container folders
(``library_container_folders``, 0.8.59). After a write Plex can also re-create an album under a
new rating key with a 300 px poster instead of the reviewed 3000 px cover, or an album's poster
link can answer 404 right after the write; uploading to the album's current key fixes both.

* :meth:`PlexPosterOperations.audit` (``plex.posters.audit``, read-only) lists the library's
  albums (or the named ones) in rating-key order and fetches each poster with at most
  ``plex_poster_audit_workers`` fetches at once: ``ok``, ``missing`` (HTTP 404/410 or no bytes),
  ``none`` (no poster reference) or ``unreadable`` (Plex did not answer, the image does not
  decode: nothing is known). A ``missing``/``none`` album is classified by its files' embedded
  covers: ``repairable`` (a majority cover under ``plex_poster_repair_cover_choice`` ->
  ``plex.posters.repair.preview``), ``covers_disagree``, ``no_embedded_cover`` or
  ``misidentified`` (no cover and placeholder tags or a folder artist the tags do not name,
  under ``plex_poster_misidentified_check``; :mod:`beatneat.domain.placeholder_tags`) ->
  ``library.deep_research`` on its paths; ``not_local`` (no track maps to a local file) and
  ``tracks_unreadable`` (Plex did not list the tracks). A page audits ``limit`` albums from
  ``offset`` (``next_offset`` continues); ``report`` streams every album to
  ``<data>/reports/plex-posters-*.jsonl`` and returns the counts and the broken albums.
* :meth:`misidentified_audit` (``plex.posters.misidentified.audit``, read-only): the same audit
  restricted to the ``misidentified`` albums (and, as a second list, ``no_embedded_cover``): their
  folders, each file's title, artist, album and album artist, the reasons and the research step.
* :meth:`repair_preview` (``plex.posters.repair.preview``, read-only, 1-500 albums): each album's
  poster (``missing`` or ``none``; an ``ok`` one is ``poster_ok`` and left alone) and the cover
  its tracks embed (source path, sha256, bytes, pixel size, votes) with the upload plan (a copy
  re-encoded to ``plex_poster_upload_max_pixels`` at ``plex_poster_upload_jpeg_quality`` when it
  is over 10 MB). The confirmation binds the albums, their actions and cover digests, the
  tracks' identities (path, size, mtime) and the two upload settings. Only the files' own
  covers are ever uploaded (covers are pre-reviewed, never a provider image).
* :meth:`repair_execute` (``plex.posters.repair.execute``): the preview again (the confirmation
  must match), then per album: journal ``STARTED`` (``plex_poster_repair_events``, migration 0081:
  the poster reference, the posters Plex lists and the one selected, the cover), the cover read
  again and its digest checked, the album's current rating key resolved (a write can re-key it:
  ``read_albums``, else the tracks' current album, else the album of a track's file), the upload,
  and the poster fetched back: it must load, be the cover (perceptual hash) and not be much
  smaller (``plex_check_poster_size``). One more upload after :attr:`retry_delay_seconds`, then
  ``REPAIRED``, ``UNVERIFIED`` (``poster_not_applied``, with what was seen) or ``FAILED``.
* :meth:`repair_undo` (``plex.posters.repair.undo``) selects again the poster Plex had selected
  before, where Plex still lists it (``UNDONE``); a poster Plex no longer lists (the broken one it
  lost) cannot come back: ``UNDO_FAILED`` ``former_poster_gone`` and the upload stays.
  :meth:`repair_journal` (``plex.posters.repair.journal``) lists the journal.

No media file is ever written: the upload is a copy and the files' covers stay as they are.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, ClassVar, Final

from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import (
    MAX_PLEX_ARTWORK_UPLOAD_BYTES,
    PLEX_MAX_PAGE_SIZE,
    PlexAlbum,
    PlexIntegrationError,
)
from beatneat.application.plex_poster_state import (
    CoverVote,
    MajorityCover,
    PosterFetch,
    fetch_poster,
    fingerprint_image,
    majority_cover,
    same_image,
    smaller_poster,
    upload_copy,
)
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.db.plex_repair_journal import (
    PLEX_POSTER_REPAIR_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.not_in_library import NO_RECORD
from beatneat.domain.placeholder_tags import FileTags, library_containers, misidentified_reasons

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

ProgressCallback = Callable[[int, int | None, str], None]

POSTER_STATES: Final[tuple[str, ...]] = ("ok", "missing", "none", "unreadable")
CLASSES: Final[tuple[str, ...]] = (
    "repairable",
    "covers_disagree",
    "no_embedded_cover",
    "misidentified",
    "not_local",
    "tracks_unreadable",
)
RESEARCH_CLASSES: Final = frozenset({"covers_disagree", "no_embedded_cover", "misidentified"})
BROKEN_STATES: Final = frozenset({"missing", "none"})
# The album page Plex lists at once, and the most albums one library listing reads.
ALBUM_PAGE: Final = PLEX_MAX_PAGE_SIZE
MAX_LIBRARY_ALBUMS: Final = 500_000
MAX_AUDIT_KEYS: Final = 20_000
MAX_AUDIT_PAGE: Final = 5_000
MAX_REPAIR_ALBUMS: Final = 500
MAX_UNDO_IDS: Final = 500
# The most tracks of one album whose covers and tags are read, and the paths one research step
# names (``library.deep_research`` takes 1-256).
MAX_ALBUM_TRACKS: Final = 500
MAX_RESEARCH_PATHS: Final = 256
MAX_INLINE_ALBUMS: Final = 2_000
MAX_NEXT_STEPS: Final = 100
MAX_JOURNAL_POSTERS: Final = 50
_REPAIR_PREVIEW: Final = "plex.posters.repair.preview"
_RESEARCH: Final = "library.deep_research"
_UPLOAD_MIME_TYPES: Final = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
_UNDOABLE: Final = frozenset({"REPAIRED", "UNVERIFIED", "UNDO_FAILED"})


def _int_key(value: str) -> tuple[int, str]:
    try:
        return int(value), value
    except ValueError:
        return 0, value


def _rating_keys(
    values: Iterable[object], *, maximum: int, label: str = "rating_keys"
) -> list[str]:
    """Distinct Plex rating keys (ASCII digits), 1-``maximum`` of them, in order."""

    if isinstance(values, str | bytes):
        raise ValueError(f"{label} is a list of Plex rating keys.")
    keys: list[str] = []
    for value in values:
        text = str(value).strip()
        if not (text.isascii() and text.isdigit()) or len(text) > 20:
            raise ValueError(f"{label} holds Plex rating keys (digits): {text[:40]!r}.")
        keys.append(text)
    keys = list(dict.fromkeys(keys))
    if not 1 <= len(keys) <= maximum:
        raise ValueError(f"{label} names 1-{maximum:,} albums.")
    return keys


def _chunks(values: Sequence[Any], size: int) -> list[list[Any]]:
    return [list(values[start : start + size]) for start in range(0, len(values), size)]


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _clean_mime(mime_type: str) -> str:
    clean = mime_type.strip().casefold()
    return "image/jpeg" if clean == "image/jpg" else clean


@dataclass(frozen=True, slots=True)
class _LocalTrack:
    rating_key: str
    plex_path: str
    path: str


@dataclass(slots=True)
class _AlbumFacts:
    """What the audit found for one album."""

    album: PlexAlbum
    state: str
    poster: PosterFetch | None
    klass: str | None = None
    track_count: int = 0
    track_keys: list[str] = field(default_factory=list)
    local: list[_LocalTrack] = field(default_factory=list)
    missing_files: int = 0
    unmapped: int = 0
    tracks_truncated: bool = False
    votes: list[CoverVote] = field(default_factory=list)
    majority: MajorityCover | None = None
    tags: list[FileTags] = field(default_factory=list)
    reasons: tuple[dict[str, Any], ...] = ()
    error: str | None = None

    @property
    def paths(self) -> list[str]:
        return [track.path for track in self.local]

    @property
    def folders(self) -> list[str]:
        return sorted({str(Path(track.path).parent) for track in self.local})


@dataclass(slots=True)
class _Stream:
    """Albums worked on by a bounded pool, yielded in input order; cancellable."""

    workers: int
    is_cancelled: Callable[[], bool] | None
    cancelled: bool = False

    def run(
        self, items: Sequence[PlexAlbum], work: Callable[[PlexAlbum], _AlbumFacts]
    ) -> Iterator[_AlbumFacts]:
        window = max(1, self.workers) * 2
        pending: deque[Future[_AlbumFacts]] = deque()
        source = iter(items)
        with ThreadPoolExecutor(
            max_workers=max(1, self.workers), thread_name_prefix="plex-posters"
        ) as pool:

            def fill() -> None:
                while len(pending) < window and not self.cancelled:
                    if self.is_cancelled is not None and self.is_cancelled():
                        self.cancelled = True
                        return
                    album = next(source, None)
                    if album is None:
                        return
                    pending.append(pool.submit(work, album))

            fill()
            while pending:
                yield pending.popleft().result()
                fill()


class PlexPosterOperations:
    """Audit, preview, repair, undo and list Plex album posters (see the module)."""

    # The waits before each fetch of the poster back after an upload, and before the one retry
    # (tests set them to 0).
    verify_delays_seconds: ClassVar[tuple[float, ...]] = (2.0, 5.0)
    retry_delay_seconds: ClassVar[float] = 3.0

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, PLEX_POSTER_REPAIR_SPEC)

    # -- shared: the albums and one album's facts -----------------------------------------------

    @staticmethod
    def _library_albums(
        client: Any, library_key: str, is_cancelled: Callable[[], bool] | None
    ) -> list[PlexAlbum]:
        found: dict[str, PlexAlbum] = {}
        offset = 0
        while True:
            if is_cancelled is not None and is_cancelled():
                break
            page = client.list_albums_page(library_key, offset=offset, size=ALBUM_PAGE)
            for album in page:
                found.setdefault(str(album.rating_key), album)
            if len(page) < ALBUM_PAGE:
                break
            offset += len(page)
            if offset >= MAX_LIBRARY_ALBUMS:
                raise ValueError(f"The library lists more than {MAX_LIBRARY_ALBUMS:,} albums.")
        return sorted(found.values(), key=lambda album: _int_key(str(album.rating_key)))

    def _albums(
        self,
        client: Any,
        settings: Any,
        rating_keys: Sequence[object] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[list[PlexAlbum], list[str]]:
        """The albums audited (library order by rating key) and the named keys Plex lacks."""

        if rating_keys is None:
            return self._library_albums(client, str(settings.plex_library_key), is_cancelled), []
        keys = _rating_keys(rating_keys, maximum=MAX_AUDIT_KEYS)
        try:
            found = {str(album.rating_key): album for album in client.read_albums(keys)}
        except PlexIntegrationError as error:
            raise ValueError(f"Plex did not return the albums: {error}") from error
        albums = sorted(found.values(), key=lambda album: _int_key(str(album.rating_key)))
        return albums, [key for key in keys if key not in found]

    @staticmethod
    def _local_tracks(client: Any, mapper: Any, facts: _AlbumFacts) -> list[_LocalTrack] | None:
        """The album's tracks that map to local files (None when Plex did not list them)."""

        try:
            tracks = client.list_album_tracks(str(facts.album.rating_key))
        except PlexIntegrationError as error:
            facts.error = str(error)[:200] or type(error).__name__
            return None
        facts.track_count = len(tracks)
        facts.track_keys = [str(track.rating_key) for track in tracks]
        local: list[_LocalTrack] = []
        for track in tracks:
            candidates = tuple(track.file_paths or ()) or (track.file_path,)
            mapped_any = False
            chosen: _LocalTrack | None = None
            for plex_path in candidates:
                if not plex_path:
                    continue
                try:
                    windows = mapper.to_windows(str(plex_path))
                except (TypeError, ValueError):
                    windows = None
                if windows is None:
                    continue
                mapped_any = True
                if _is_file(str(windows)):
                    chosen = _LocalTrack(str(track.rating_key), str(plex_path), str(windows))
                    break
            if chosen is not None:
                local.append(chosen)
            elif mapped_any:
                facts.missing_files += 1
            else:
                facts.unmapped += 1
        local.sort(key=lambda item: item.path.casefold())
        if len(local) > MAX_ALBUM_TRACKS:
            facts.tracks_truncated = True
            local = local[:MAX_ALBUM_TRACKS]
        return local

    @staticmethod
    def _votes(tracks: Sequence[_LocalTrack]) -> list[CoverVote]:
        votes: list[CoverVote] = []
        for track in tracks:
            try:
                artwork = read_media_embedded_front_cover(Path(track.path))
            except Exception:  # an unreadable cover only leaves the track without one
                artwork = None
            if artwork is None or not artwork.data:
                continue
            found = fingerprint_image(bytes(artwork.data))
            if found is None:
                continue
            fingerprint, width, height = found
            votes.append(
                CoverVote(
                    source_path=track.path,
                    fingerprint=fingerprint,
                    sha256=hashlib.sha256(artwork.data).hexdigest(),
                    byte_count=len(artwork.data),
                    mime_type=_clean_mime(artwork.mime_type or "image/jpeg"),
                    width=width,
                    height=height,
                )
            )
        return votes

    @staticmethod
    def _tags(tracks: Sequence[_LocalTrack]) -> list[FileTags]:
        found: list[FileTags] = []
        for track in tracks:
            try:
                metadata = inspect_media(Path(track.path)).metadata
            except Exception:  # an unreadable file is listed with no tags
                found.append(FileTags(track.path, None, None, None, None))
                continue
            artists = "; ".join(metadata.artists) if metadata.artists else None
            found.append(
                FileTags(track.path, metadata.title, artists, metadata.album, metadata.album_artist)
            )
        return found

    def _facts(
        self,
        client: Any,
        mapper: Any,
        settings: Any,
        album: PlexAlbum,
        *,
        classify: bool,
        want_tags: bool,
        check_misidentified: bool = True,
    ) -> _AlbumFacts:
        """Fetch one album's poster and, for a missing/none one, classify it (see the module).
        Without ``check_misidentified`` (the repair plan) an album without a cover is
        ``no_embedded_cover`` and its tags are not read."""

        thumb = album.thumb
        poster = None if not thumb else fetch_poster(client, str(thumb))
        facts = _AlbumFacts(album, "none" if poster is None else poster.state, poster)
        if not classify or facts.state not in BROKEN_STATES:
            return facts
        local = self._local_tracks(client, mapper, facts)
        if local is None:
            facts.klass = "tracks_unreadable"
            return facts
        facts.local = local
        if not local:
            facts.klass = "not_local"
            return facts
        facts.votes = self._votes(local)
        facts.majority = majority_cover(
            facts.votes, choice=str(settings.plex_poster_repair_cover_choice)
        )
        if facts.majority.status == "chosen":
            facts.klass = "repairable"
        elif facts.majority.status == "covers_disagree":
            facts.klass = "covers_disagree"
        else:
            check = str(settings.plex_poster_misidentified_check)
            if not check_misidentified:
                check = "off"
            if want_tags or check != "off":
                facts.tags = self._tags(local)
                facts.reasons = misidentified_reasons(
                    facts.tags,
                    check=check,
                    root=_mapper_root(mapper),
                    containers=library_containers(
                        getattr(settings, "library_container_folders", None)
                    ),
                )
            facts.klass = "misidentified" if facts.reasons else "no_embedded_cover"
        return facts

    # -- the audit ------------------------------------------------------------------------------

    @staticmethod
    def _item(facts: _AlbumFacts, *, files: bool = False) -> dict[str, Any]:
        album = facts.album
        item: dict[str, Any] = {
            "rating_key": str(album.rating_key),
            "title": album.title,
            "artist": album.artist_title,
            "artist_rating_key": album.artist_rating_key,
            "year": album.year,
            "added_at": album.added_at,
            "updated_at": album.updated_at,
            "thumb": album.thumb,
            "state": facts.state,
            "poster": None if facts.poster is None else facts.poster.document(),
            "class": facts.klass,
        }
        if facts.klass is None:
            if facts.state == "unreadable":
                item["next_step"] = {
                    "operation": "plex.posters.audit",
                    "arguments": {"rating_keys": [str(album.rating_key)]},
                }
            return item
        item.update(
            track_count=facts.track_count,
            local_track_count=len(facts.local),
            missing_file_count=facts.missing_files,
            unmapped_track_count=facts.unmapped,
            covered_track_count=len(facts.votes),
            folders=facts.folders[:20],
        )
        if facts.tracks_truncated:
            item["tracks_truncated"] = True
        if facts.error:
            item["error"] = facts.error
        if facts.majority is not None:
            item["cover"] = facts.majority.document()
        if facts.reasons:
            item["reasons"] = list(facts.reasons)
        if files and facts.tags:
            item["files"] = [tags.document() for tags in facts.tags[:MAX_RESEARCH_PATHS]]
        if facts.klass == "repairable":
            item["next_step"] = {
                "operation": _REPAIR_PREVIEW,
                "arguments": {"rating_keys": [str(album.rating_key)]},
            }
        elif facts.klass in RESEARCH_CLASSES:
            paths = facts.paths[:MAX_RESEARCH_PATHS]
            item["paths"] = paths
            item["next_step"] = {"operation": _RESEARCH, "arguments": {"paths": paths}}
        else:
            item["next_step"] = None
        return item

    def _settings_document(self, settings: Any) -> dict[str, Any]:
        return {
            "plex_poster_audit_workers": int(settings.plex_poster_audit_workers),
            "plex_poster_repair_cover_choice": str(settings.plex_poster_repair_cover_choice),
            "plex_poster_misidentified_check": str(settings.plex_poster_misidentified_check),
            "library_container_folders": ", ".join(
                library_containers(getattr(settings, "library_container_folders", None))
            ),
            "plex_poster_upload_max_pixels": int(settings.plex_poster_upload_max_pixels),
            "plex_poster_upload_jpeg_quality": int(settings.plex_poster_upload_jpeg_quality),
            "plex_check_poster_size": str(settings.plex_check_poster_size),
        }

    @staticmethod
    def _next_steps(
        repairable: Sequence[str], research: Sequence[str], unreadable: Sequence[str] = ()
    ) -> dict[str, Any]:
        """The follow-up calls: repair previews (500 albums each), research (256 paths each)
        and a fresh audit of the posters Plex did not answer for."""

        previews = [
            {"operation": _REPAIR_PREVIEW, "arguments": {"rating_keys": chunk}}
            for chunk in _chunks(list(dict.fromkeys(repairable)), MAX_REPAIR_ALBUMS)
        ]
        researches = [
            {"operation": _RESEARCH, "arguments": {"paths": chunk}}
            for chunk in _chunks(list(dict.fromkeys(research)), MAX_RESEARCH_PATHS)
        ]
        audits = [
            {"operation": "plex.posters.audit", "arguments": {"rating_keys": chunk}}
            for chunk in _chunks(list(dict.fromkeys(unreadable)), MAX_AUDIT_PAGE)
        ]
        steps = [*previews, *researches, *audits]
        return {
            "next_steps": steps[:MAX_NEXT_STEPS],
            "next_steps_truncated": len(steps) > MAX_NEXT_STEPS,
        }

    def audit(
        self,
        *,
        rating_keys: Sequence[object] | None = None,
        statuses: Sequence[str] | None = None,
        offset: int = 0,
        limit: int = 500,
        report: bool = False,
        classify: bool = True,
        is_cancelled: Callable[[], bool] | None = None,
        progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """``plex.posters.audit`` (read-only; see the module). A page audits ``limit``
        (1-5,000) albums from ``offset`` and lists those whose state or class is in
        ``statuses`` (every one when omitted); ``report`` audits every album (``offset``,
        ``limit`` and ``statuses`` aside) into a report file."""

        wanted = _statuses(statuses)
        return self._run(
            rating_keys=rating_keys,
            offset=offset,
            limit=limit,
            report=report,
            classify=classify,
            want_tags=False,
            is_cancelled=is_cancelled,
            progress=progress,
            name_prefix="plex-posters",
            listed=lambda facts: (
                wanted is None or facts.state in wanted or (facts.klass or "") in wanted
            ),
            shape=self._audit_result,
        )

    def misidentified_audit(
        self,
        *,
        rating_keys: Sequence[object] | None = None,
        offset: int = 0,
        limit: int = 500,
        report: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """``plex.posters.misidentified.audit`` (read-only; see the module): the audit's
        ``misidentified`` and ``no_embedded_cover`` albums with each file's tags."""

        return self._run(
            rating_keys=rating_keys,
            offset=offset,
            limit=limit,
            report=report,
            classify=True,
            want_tags=True,
            is_cancelled=is_cancelled,
            progress=progress,
            name_prefix="plex-posters-misidentified",
            listed=lambda facts: facts.klass in {"misidentified", "no_embedded_cover"},
            shape=self._misidentified_result,
        )

    def _run(
        self,
        *,
        rating_keys: Sequence[object] | None,
        offset: int,
        limit: int,
        report: bool,
        classify: bool,
        want_tags: bool,
        is_cancelled: Callable[[], bool] | None,
        progress: ProgressCallback | None,
        name_prefix: str,
        listed: Callable[[_AlbumFacts], bool],
        shape: Callable[[_Collected, Mapping[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        if int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if not 1 <= int(limit) <= MAX_AUDIT_PAGE:
            raise ValueError(f"limit is 1-{MAX_AUDIT_PAGE:,} albums.")
        started = time.monotonic()
        settings, client, mapper = self._service._configured_plex()
        albums, not_found = self._albums(client, settings, rating_keys, is_cancelled)
        selected = albums if report else albums[int(offset) : int(offset) + int(limit)]
        stream = _Stream(int(settings.plex_poster_audit_workers), is_cancelled)
        files = want_tags

        def work(album: PlexAlbum) -> _AlbumFacts:
            return self._facts(
                client, mapper, settings, album, classify=classify, want_tags=want_tags
            )

        # The audit's report holds every album; only its broken ones come back inline.
        collected = _Collected(
            listed=listed,
            files=files,
            item=self._item,
            keep_items=not (report and name_prefix == "plex-posters"),
        )
        report_document: dict[str, Any] | None = None
        if report:
            report_document = self._write_report(
                stream.run(selected, work),
                collected,
                total=len(selected),
                name_prefix=name_prefix,
                header={
                    "library_key": str(settings.plex_library_key),
                    "named_albums": None if rating_keys is None else len(albums),
                    "settings": self._settings_document(settings),
                },
                progress=progress,
                write_all=name_prefix == "plex-posters",
            )
        else:
            for facts in stream.run(selected, work):
                collected.add(facts)
                if progress is not None:
                    progress(collected.audited, len(selected), facts.album.title or "")
        end = (0 if report else int(offset)) + collected.audited
        context = {
            "mode": "report" if report else "page",
            "library_key": str(settings.plex_library_key),
            "album_count": len(albums),
            "offset": 0 if report else int(offset),
            "limit": None if report else int(limit),
            "audited": collected.audited,
            "next_offset": None if report or end >= len(albums) else end,
            "cancelled": stream.cancelled,
            "not_found_rating_keys": not_found[:MAX_INLINE_ALBUMS],
            "report": report_document,
            "settings": self._settings_document(settings),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        return shape(collected, context)

    def _audit_result(self, collected: _Collected, context: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(context)
        result["counts"] = collected.counts()
        if context["mode"] == "report":
            result["broken"] = collected.broken[:MAX_INLINE_ALBUMS]
            result["broken_count"] = collected.broken_count
            result["broken_truncated"] = collected.broken_count > MAX_INLINE_ALBUMS
        else:
            result["items"] = collected.items
            result["item_count"] = len(collected.items)
        result.update(
            self._next_steps(collected.repairable, collected.research, collected.unreadable)
        )
        result["read_only"] = True
        result["media_changed"] = False
        return result

    def _misidentified_result(
        self, collected: _Collected, context: Mapping[str, Any]
    ) -> dict[str, Any]:
        result = dict(context)
        misidentified = [item for item in collected.items if item["class"] == "misidentified"]
        no_cover = [item for item in collected.items if item["class"] == "no_embedded_cover"]
        result["counts"] = collected.counts()
        result["misidentified"] = misidentified[:MAX_INLINE_ALBUMS]
        result["misidentified_count"] = collected.classes.get("misidentified", 0)
        result["no_embedded_cover"] = no_cover[:MAX_INLINE_ALBUMS]
        result["no_embedded_cover_count"] = collected.classes.get("no_embedded_cover", 0)
        result["truncated"] = result["misidentified_count"] > len(
            result["misidentified"]
        ) or result["no_embedded_cover_count"] > len(result["no_embedded_cover"])
        paths = [path for item in [*misidentified, *no_cover] for path in item.get("paths") or ()]
        result.update(self._next_steps((), paths))
        result["read_only"] = True
        result["media_changed"] = False
        return result

    def _write_report(
        self,
        facts_stream: Iterator[_AlbumFacts],
        collected: _Collected,
        *,
        total: int,
        name_prefix: str,
        header: Mapping[str, Any],
        progress: ProgressCallback | None,
        write_all: bool,
    ) -> dict[str, Any]:
        """Stream the audited albums to ``<data>/reports/<prefix>-<stamp>-<id>.jsonl`` (a header
        line, one line per album, a summary line)."""

        directory = self._service.paths.data_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        generated = datetime.now(UTC)
        stamp = generated.strftime("%Y%m%dT%H%M%SZ")
        path = directory / f"{name_prefix}-{stamp}-{uuid.uuid4().hex[:8]}.jsonl"
        written = 0
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            _line(
                stream,
                {
                    "kind": "header",
                    "generated_at": generated.isoformat(timespec="seconds"),
                    "albums": total,
                    **header,
                },
            )
            for facts in facts_stream:
                item = collected.add(facts)
                if write_all or collected.listed(facts):
                    _line(stream, {"kind": "album", **(item or collected.document(facts))})
                    written += 1
                if progress is not None:
                    progress(collected.audited, total, facts.album.title or "")
                if written and written % 200 == 0:
                    stream.flush()
            _line(
                stream,
                {
                    "kind": "summary",
                    "audited": collected.audited,
                    "albums_written": written,
                    "counts": collected.counts(),
                },
            )
        return {"path": str(path), "format": "jsonl", "albums_written": written}

    # -- the repair: plan -----------------------------------------------------------------------

    def _plan(self, rating_keys: Sequence[object]) -> dict[str, Any]:
        keys = _rating_keys(rating_keys, maximum=MAX_REPAIR_ALBUMS)
        settings, client, mapper = self._service._configured_plex()
        try:
            found = {str(album.rating_key): album for album in client.read_albums(keys)}
        except PlexIntegrationError as error:
            raise ValueError(f"Plex did not return the albums: {error}") from error
        ordered = sorted(found.values(), key=lambda album: _int_key(str(album.rating_key)))
        stream = _Stream(int(settings.plex_poster_audit_workers), None)

        def work(album: PlexAlbum) -> _AlbumFacts:
            return self._facts(
                client,
                mapper,
                settings,
                album,
                classify=True,
                want_tags=False,
                check_misidentified=False,
            )

        by_key = {str(facts.album.rating_key): facts for facts in stream.run(ordered, work)}
        max_pixels = int(settings.plex_poster_upload_max_pixels)
        quality = int(settings.plex_poster_upload_jpeg_quality)
        entries: list[dict[str, Any]] = []
        for key in sorted(keys, key=_int_key):
            facts = by_key.get(key)
            if facts is None:
                entries.append(
                    {
                        "rating_key": key,
                        "status": "not_found",
                        "action": "none",
                        "message": "Plex no longer lists this album.",
                        "track_identities": [],
                    }
                )
                continue
            entries.append(self._plan_album(facts, max_pixels=max_pixels, quality=quality))
        authority = {
            "operation": "plex.posters.repair",
            "albums": [
                {
                    "rating_key": entry["rating_key"],
                    "status": entry["status"],
                    "action": entry["action"],
                    "cover_sha256": (entry.get("cover") or {}).get("sha256"),
                    "tracks": entry["track_identities"],
                }
                for entry in entries
            ],
            "upload": {"max_pixels": max_pixels, "jpeg_quality": quality},
        }
        uploads = [entry for entry in entries if entry["action"] == "upload_embedded_cover"]
        counts = Counter(str(entry["status"]) for entry in entries)
        held = [entry for entry in entries if entry["action"] != "upload_embedded_cover"]
        confirmation = _digest(authority) if uploads else None
        steps: list[dict[str, Any]] = []
        no_cover = [entry["rating_key"] for entry in held if entry["status"] == "no_embedded_cover"]
        if no_cover:
            steps.append(
                {
                    "operation": "plex.posters.misidentified.audit",
                    "arguments": {"rating_keys": no_cover},
                }
            )
        research = [
            path
            for entry in held
            if entry["status"] in {"covers_disagree", "misidentified"}
            for path in entry.get("paths") or ()
        ]
        steps.extend(
            {"operation": _RESEARCH, "arguments": {"paths": chunk}}
            for chunk in _chunks(list(dict.fromkeys(research)), MAX_RESEARCH_PATHS)[:MAX_NEXT_STEPS]
        )
        return {
            "albums": entries,
            "album_count": len(entries),
            "upload_count": len(uploads),
            "held_count": len(held),
            "status_counts": dict(sorted(counts.items())),
            "library_key": str(settings.plex_library_key),
            "settings": self._settings_document(settings),
            "confirmation_id": confirmation,
            "preview_id": confirmation,
            "executable": bool(uploads),
            "execute": (
                {
                    "operation": "plex.posters.repair.execute",
                    "arguments": {"rating_keys": keys, "confirmation_id": confirmation},
                }
                if uploads
                else None
            ),
            "next_steps": steps,
            "media_changed": False,
        }

    def _plan_album(self, facts: _AlbumFacts, *, max_pixels: int, quality: int) -> dict[str, Any]:
        album = facts.album
        identities: list[list[Any]] = []
        for track in facts.local:
            try:
                stat = os.stat(track.path)
            except OSError:
                identities.append([track.path, None, None])
                continue
            identities.append([track.path, int(stat.st_size), int(stat.st_mtime_ns)])
        entry: dict[str, Any] = {
            "rating_key": str(album.rating_key),
            "title": album.title,
            "artist": album.artist_title,
            "thumb": album.thumb,
            "poster_state": facts.state,
            "poster": None if facts.poster is None else facts.poster.document(),
            "class": facts.klass,
            "track_count": facts.track_count,
            "local_track_count": len(facts.local),
            "covered_track_count": len(facts.votes),
            "folders": facts.folders[:20],
            "track_rating_keys": facts.track_keys[:MAX_ALBUM_TRACKS],
            "track_plex_paths": [track.plex_path for track in facts.local[:16]],
            "track_identities": sorted(identities, key=lambda item: str(item[0])),
            "action": "none",
        }
        if facts.state == "ok":
            entry.update(status="poster_ok", message="Plex's poster loads; not in scope.")
            return entry
        if facts.state == "unreadable":
            entry.update(
                status="poster_unreadable",
                message="Plex did not serve the poster; nothing is known about it. Audit again.",
            )
            return entry
        status = facts.klass or "not_local"
        if facts.majority is not None:
            entry["cover_vote"] = {
                "status": facts.majority.status,
                "votes": facts.majority.votes,
                "covered_tracks": facts.majority.covered,
                "groups": list(facts.majority.groups),
            }
        chosen = None if facts.majority is None else facts.majority.cover
        if status == "repairable" and chosen is not None and facts.majority is not None:
            mime = _clean_mime(chosen.mime_type)
            over = chosen.byte_count > MAX_PLEX_ARTWORK_UPLOAD_BYTES
            entry.update(
                status="upload_embedded_cover",
                action="upload_embedded_cover",
                cover={
                    "source_path": chosen.source_path,
                    "sha256": chosen.sha256,
                    "bytes": chosen.byte_count,
                    "mime_type": mime,
                    "width": chosen.width,
                    "height": chosen.height,
                    "fingerprint": chosen.fingerprint,
                    "votes": facts.majority.votes,
                    "covered_tracks": facts.majority.covered,
                },
                upload={
                    "reencode": over or mime not in _UPLOAD_MIME_TYPES,
                    "reason": "over_10_mb"
                    if over
                    else (None if mime in _UPLOAD_MIME_TYPES else "mime_type"),
                    "limit_bytes": MAX_PLEX_ARTWORK_UPLOAD_BYTES,
                    "max_pixels": max_pixels,
                    "jpeg_quality": quality,
                },
            )
            return entry
        entry["status"] = status
        if status in {"covers_disagree", "misidentified", "no_embedded_cover"}:
            entry["paths"] = facts.paths[:MAX_RESEARCH_PATHS]
        if status == "covers_disagree":
            entry["message"] = (
                "The tracks embed different covers, with no majority. A reviewer can "
                "choose a cover, or research can find the release."
            )
        elif status == "no_embedded_cover":
            entry["message"] = (
                "No track embeds a cover. Check for misidentified Plex albums to compare "
                "the files' tags, then run Deep Research."
            )
        elif status == "not_local":
            entry["message"] = "No track maps to a local file under the library root."
        elif status == "tracks_unreadable":
            entry["message"] = f"Plex did not list the album's tracks: {facts.error}"
        return entry

    def repair_preview(self, rating_keys: Sequence[object]) -> dict[str, Any]:
        """``plex.posters.repair.preview`` (read-only, 1-500 albums; see the module)."""

        plan = self._plan(rating_keys)
        plan["read_only"] = True
        return plan

    # -- the repair: execution ------------------------------------------------------------------

    def repair_execute(
        self,
        rating_keys: Sequence[object],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        """``plex.posters.repair.execute``: the preview again (``confirmation_id`` must
        match), then each album's upload, journaled and verified (see the module)."""

        plan = self._plan(rating_keys)
        if not plan["executable"] or confirmation_id != plan["confirmation_id"]:
            raise ValueError(
                "The confirmation does not match the current Plex poster repair preview; "
                "preview again."
            )
        settings, client, _mapper = self._service._configured_plex()
        run = uuid.uuid4().hex
        journal = self._journal()
        uploads = [entry for entry in plan["albums"] if entry["action"] == "upload_embedded_cover"]
        results: list[dict[str, Any]] = []
        for index, entry in enumerate(uploads, start=1):
            if is_cancelled is not None and is_cancelled():
                results.append(
                    {"rating_key": entry["rating_key"], "state": "cancelled", "outcome": None}
                )
                continue
            results.append(self._repair_album(client, settings, journal, run, entry))
            if progress is not None:
                progress(index, len(uploads), str(entry.get("title") or entry["rating_key"]))
        counts = Counter(str(result["state"]) for result in results)
        unverified = [
            result.get("current_rating_key") or result["rating_key"]
            for result in results
            if result["state"] == "UNVERIFIED"
        ]
        return {
            "run_id": run,
            "results": results,
            "counts": dict(sorted(counts.items())),
            "repaired_count": counts.get("REPAIRED", 0),
            "held": [
                {"rating_key": entry["rating_key"], "status": entry["status"]}
                for entry in plan["albums"]
                if entry["action"] != "upload_embedded_cover"
            ],
            "journal": {"operation": "plex.posters.repair.journal", "arguments": {"run_id": run}},
            "undo": {"operation": "plex.posters.repair.undo", "arguments": {"run_id": run}},
            "recheck": (
                {"operation": "plex.posters.audit", "arguments": {"rating_keys": unverified}}
                if unverified
                else None
            ),
            "next_steps": plan["next_steps"],
            "media_changed": False,
        }

    def _repair_album(
        self,
        client: Any,
        settings: Any,
        journal: RepairJournal,
        run: str,
        entry: Mapping[str, Any],
    ) -> dict[str, Any]:
        key = str(entry["rating_key"])
        cover = dict(entry["cover"])
        repair_id = uuid.uuid4().hex
        posters_error: str | None = None
        try:
            posters = tuple(client.list_item_posters(key))
        except PlexIntegrationError as error:
            posters = ()
            posters_error = str(error)[:200] or type(error).__name__
        selected = next((poster for poster in posters if poster.selected), None)
        journal.append(
            NewJournalEvent(
                repair_id,
                "STARTED",
                run,
                key,
                f"Upload the embedded cover of {entry.get('title')!r} ({key}): its poster is "
                f"{entry['poster_state']}.",
                {
                    "album_rating_key": key,
                    "title": entry.get("title"),
                    "artist": entry.get("artist"),
                    "library_key": str(settings.plex_library_key),
                    "poster_reference": entry.get("thumb"),
                    "poster_state": entry["poster_state"],
                    "posters": [poster.document() for poster in posters[:MAX_JOURNAL_POSTERS]],
                    "poster_count": len(posters),
                    "selected_poster": None if selected is None else selected.rating_key,
                    "posters_error": posters_error,
                    "cover": cover,
                    "upload_plan": entry.get("upload"),
                    "track_rating_keys": list(entry.get("track_rating_keys") or ())[:200],
                    "track_plex_paths": list(entry.get("track_plex_paths") or ())[:16],
                },
            )
        )

        def finish(state: str, outcome: str, message: str, **details: Any) -> dict[str, Any]:
            journal.append(
                NewJournalEvent(
                    repair_id, state, run, key, message, {"outcome": outcome, **details}
                )
            )
            return {
                "repair_id": repair_id,
                "rating_key": key,
                "current_rating_key": details.get("current_rating_key"),
                "title": entry.get("title"),
                "artist": entry.get("artist"),
                "state": state,
                "outcome": outcome,
                "message": message,
                **{
                    name: details[name]
                    for name in ("re_keyed", "upload", "seen", "attempts", "error")
                    if name in details
                },
            }

        def apply() -> dict[str, Any]:
            try:
                artwork = read_media_embedded_front_cover(Path(str(cover["source_path"])))
            except Exception as error:  # the cover could not be read again: nothing is uploaded
                artwork = None
                read_error: str | None = str(error)[:200] or type(error).__name__
            else:
                read_error = None
            if artwork is None or hashlib.sha256(artwork.data).hexdigest() != cover["sha256"]:
                return finish(
                    "FAILED",
                    "cover_changed",
                    "The embedded cover is not the one the preview chose (changed or unreadable); "
                    "nothing was uploaded.",
                    current_rating_key=None,
                    error=read_error,
                )
            try:
                copy = upload_copy(
                    bytes(artwork.data),
                    artwork.mime_type or str(cover.get("mime_type") or "image/jpeg"),
                    max_pixels=int(settings.plex_poster_upload_max_pixels),
                    quality=int(settings.plex_poster_upload_jpeg_quality),
                )
            except ValueError as error:
                return finish(
                    "FAILED",
                    "upload_copy_failed",
                    f"No copy of the cover fits Plex's upload: {error}"[:300],
                    current_rating_key=None,
                    error=str(error)[:200],
                )
            thumbs: set[str] = {str(entry["thumb"])} if entry.get("thumb") else set()
            attempts: list[dict[str, Any]] = []
            current: str | None = key
            uploaded = False
            verified = False
            seen: dict[str, Any] = {}
            track_keys = [str(value) for value in entry.get("track_rating_keys") or ()]
            plex_paths = [str(value) for value in entry.get("track_plex_paths") or ()]
            for attempt in (1, 2):
                if attempt == 2:
                    delay = float(type(self).retry_delay_seconds)
                    if delay > 0:
                        time.sleep(delay)
                current, how = self._current_key(
                    client, settings, current or key, track_keys, plex_paths
                )
                if current is None:
                    attempts.append({"attempt": attempt, "uploaded": False, "error": "album_gone"})
                    break
                try:
                    self._service._run_plex_mutation(
                        client.set_item_artwork, current, copy.data, copy.mime_type
                    )
                except (PlexIntegrationError, ValueError) as error:
                    attempts.append(
                        {
                            "attempt": attempt,
                            "rating_key": current,
                            "resolved": how,
                            "uploaded": False,
                            "error": str(error)[:300] or type(error).__name__,
                        }
                    )
                    continue
                uploaded = True
                check = self._verify(client, settings, current, cover, track_keys, plex_paths)
                seen = check
                if check.get("thumb"):
                    thumbs.add(str(check["thumb"]))
                if check.get("rating_key"):
                    current = str(check["rating_key"])
                attempts.append(
                    {"attempt": attempt, "rating_key": current, "resolved": how, "uploaded": True}
                    | {name: value for name, value in check.items() if name != "rating_key"}
                )
                if check["verified"]:
                    verified = True
                    break
            self._forget_remote_fingerprints(thumbs)
            applied: dict[str, Any] = {
                "current_rating_key": current,
                "re_keyed": current is not None and current != key,
                "upload": copy.document(),
                "attempts": attempts,
                "seen": seen,
            }
            if verified:
                return finish(
                    "REPAIRED",
                    "repaired",
                    f"Plex shows the cover on album {current}"
                    + (f" (re-keyed from {key})" if current != key else "")
                    + ".",
                    **applied,
                )
            if uploaded:
                return finish(
                    "UNVERIFIED",
                    "poster_not_applied",
                    "Plex took the upload but its poster is not the cover after "
                    f"{plural(len(attempts), 'attempt')}: {_seen_text(seen)}.",
                    **applied,
                )
            outcome = "album_gone" if current is None else "upload_refused"
            return finish(
                "FAILED",
                outcome,
                "Plex no longer lists the album or its tracks; nothing was uploaded."
                if current is None
                else "Plex refused the upload: "
                + "; ".join(str(item.get("error")) for item in attempts)[:300],
                error=None if not attempts else attempts[-1].get("error"),
                **applied,
            )

        try:
            return apply()
        except Exception as error:  # one album's failure never stops the others
            return finish(
                "FAILED",
                "unexpected_error",
                f"The repair stopped: {error}"[:300],
                current_rating_key=None,
                error=str(error)[:200] or type(error).__name__,
            )

    def _current_key(
        self,
        client: Any,
        settings: Any,
        key: str,
        track_keys: Sequence[str],
        plex_paths: Sequence[str],
    ) -> tuple[str | None, str]:
        """The album's rating key now: itself (``same``), the album its tracks are in now
        (``tracks``) or the album of a track's file (``path``); ``(key, "unconfirmed")`` when
        Plex did not answer, ``(None, "gone")`` when nothing holds the tracks."""

        try:
            if client.read_albums([key]):
                return key, "same"
        except PlexIntegrationError:
            return key, "unconfirmed"
        parents: Counter[str] = Counter()
        try:
            if track_keys:
                for track in client.list_tracks_by_rating_keys(list(track_keys)):
                    if track.parent_rating_key:
                        parents[str(track.parent_rating_key)] += 1
            if not parents and plex_paths:
                for track in client.list_tracks_for_paths(
                    str(settings.plex_library_key),
                    path_titles={path: None for path in plex_paths},
                ):
                    if track.parent_rating_key:
                        parents[str(track.parent_rating_key)] += 1
        except PlexIntegrationError:
            return key, "unconfirmed"
        if not parents:
            return None, "gone"
        best = sorted(parents.items(), key=lambda pair: (-pair[1], _int_key(pair[0])))[0][0]
        return best, "tracks" if track_keys else "path"

    def _verify(
        self,
        client: Any,
        settings: Any,
        key: str,
        cover: Mapping[str, Any],
        track_keys: Sequence[str],
        plex_paths: Sequence[str],
    ) -> dict[str, Any]:
        """Fetch the album's poster back (its current key each time): it loads, is the cover
        and, under ``plex_check_poster_size`` = ``smaller_is_different``, is not much smaller."""

        delays = tuple(type(self).verify_delays_seconds) or (0.0,)
        check: dict[str, Any] = {"verified": False}
        size_matters = str(settings.plex_check_poster_size) == "smaller_is_different"
        for delay in delays:
            if delay > 0:
                time.sleep(delay)
            current, _how = self._current_key(client, settings, key, track_keys, plex_paths)
            if current is None:
                check = {"verified": False, "rating_key": None, "poster_state": "album_gone"}
                continue
            key = current
            try:
                albums = client.read_albums([current])
            except PlexIntegrationError as error:
                check = {
                    "verified": False,
                    "rating_key": current,
                    "poster_state": "unreadable",
                    "reason": str(error)[:200],
                }
                continue
            thumb = albums[0].thumb if albums else None
            if not thumb:
                check = {"verified": False, "rating_key": current, "poster_state": "none"}
                continue
            fetched = fetch_poster(client, str(thumb))
            check = {
                "verified": False,
                "rating_key": current,
                "thumb": thumb,
                "poster_state": fetched.state,
                "poster": fetched.document(),
            }
            if fetched.state != "ok":
                continue
            same = same_image(fetched.fingerprint, str(cover.get("fingerprint") or ""))
            poster_size = (
                None
                if fetched.width is None or fetched.height is None
                else (int(fetched.width), int(fetched.height))
            )
            smaller = smaller_poster(
                poster_size,
                (int(cover["width"]), int(cover["height"])),
                max_pixels=int(settings.plex_poster_upload_max_pixels),
            )
            check.update(same_image=same, smaller=smaller)
            if same and not (smaller and size_matters):
                check["verified"] = True
                return check
        return check

    def _forget_remote_fingerprints(self, artwork_paths: Iterable[str]) -> None:
        """Drop the cached fingerprints of posters this repair replaced or read."""

        service = self._service
        cache = getattr(service, "_plex_artwork_fingerprint_cache", None)
        lock = getattr(service, "_plex_artwork_fingerprint_cache_lock", None)
        if cache is None or lock is None:
            return
        removed = False
        with lock:
            for path in artwork_paths:
                removed = cache.pop(path, None) is not None or removed
        if removed:
            service._persist_plex_artwork_fingerprint_cache()

    # -- the journal and the undo ---------------------------------------------------------------

    def repair_journal(self, *, run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        """``plex.posters.repair.journal``: the most recent repairs (of one run), newest
        first, and the recent runs."""

        journal = self._journal()
        entries = journal.list_recent(limit=limit, run_id=run_id)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": journal.runs(limit=20),
            "media_changed": False,
        }

    def repair_undo(
        self, *, repair_ids: Sequence[str] | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """``plex.posters.repair.undo``: select again the poster each album had selected
        before its repair (see the module)."""

        if (repair_ids is None) == (run_id is None):
            raise ValueError("Name repair_ids or a run_id.")
        journal = self._journal()
        entries: list[JournalEntry] = []
        if repair_ids is not None:
            identifiers = list(dict.fromkeys(str(value) for value in repair_ids))
            if not 1 <= len(identifiers) <= MAX_UNDO_IDS:
                raise ValueError(f"repair_ids names 1-{MAX_UNDO_IDS} repairs.")
            for identifier in identifiers:
                validate_hex_id(identifier, "A poster repair id")
                entry = journal.entry(identifier)
                if entry is not None:
                    entries.append(entry)
        elif run_id is not None:
            entries = list(journal.run_entries(run_id))
        if not entries:
            raise ValueError(NO_RECORD)
        settings, client, _mapper = self._service._configured_plex()
        results: list[dict[str, Any]] = []
        for entry in entries:
            if entry.state not in _UNDOABLE:
                results.append(
                    {
                        "repair_id": entry.entry_id,
                        "rating_key": entry.scope,
                        "state": entry.state,
                        "undone": False,
                        "reason": "not_undoable",
                    }
                )
                continue
            results.append(self._undo_one(client, settings, journal, entry))
        counts = Counter(str(result["state"]) for result in results)
        return {
            "results": results,
            "count": len(results),
            "counts": dict(sorted(counts.items())),
            "media_changed": False,
        }

    def _undo_one(
        self, client: Any, settings: Any, journal: RepairJournal, entry: JournalEntry
    ) -> dict[str, Any]:
        started = entry.started
        outcome = entry.outcome or {}
        former = started.get("selected_poster")
        known = str(outcome.get("current_rating_key") or entry.scope)
        current, how = self._current_key(
            client,
            settings,
            known,
            [str(value) for value in started.get("track_rating_keys") or ()],
            [str(value) for value in started.get("track_plex_paths") or ()],
        )

        def finish(state: str, reason: str | None, message: str) -> dict[str, Any]:
            journal.append(
                NewJournalEvent(
                    entry.entry_id,
                    state,
                    entry.run_id,
                    entry.scope,
                    message,
                    {
                        "reason": reason,
                        "current_rating_key": current or known,
                        "resolved": how,
                        "selected_poster": former,
                    },
                )
            )
            return {
                "repair_id": entry.entry_id,
                "rating_key": entry.scope,
                "current_rating_key": current or known,
                "state": state,
                "undone": state == "UNDONE",
                "reason": reason,
                "message": message,
            }

        if not former:
            return finish(
                "UNDO_FAILED",
                "no_former_poster",
                "Plex had no poster selected before the repair (the album had none); the "
                "uploaded cover stays.",
            )
        if current is None:
            return finish(
                "UNDO_FAILED",
                "album_gone",
                "Plex no longer lists the album or its tracks; nothing to undo.",
            )
        try:
            listed = tuple(client.list_item_posters(current))
        except PlexIntegrationError as error:
            return finish(
                "UNDO_FAILED", "posters_unreadable", f"Plex did not list the posters: {error}"[:300]
            )
        if not any(poster.rating_key == former for poster in listed):
            return finish(
                "UNDO_FAILED",
                "former_poster_gone",
                "Plex no longer lists the poster the album had before (the image Plex had lost), "
                "so it cannot be selected again; the uploaded cover stays.",
            )
        thumbs = self._album_thumbs(client, current)
        try:
            self._service._run_plex_mutation(client.select_item_poster, current, str(former))
            after = tuple(client.list_item_posters(current))
        except (PlexIntegrationError, ValueError) as error:
            return finish(
                "UNDO_FAILED", "select_refused", f"Plex refused the selection: {error}"[:300]
            )
        self._forget_remote_fingerprints(thumbs | self._album_thumbs(client, current))
        if not any(poster.rating_key == former and poster.selected for poster in after):
            return finish(
                "UNDO_FAILED",
                "not_selected",
                "Plex accepted the selection but does not show the former poster selected.",
            )
        return finish("UNDONE", None, "The poster the album had before is selected again.")

    @staticmethod
    def _album_thumbs(client: Any, key: str) -> set[str]:
        try:
            return {str(album.thumb) for album in client.read_albums([key]) if album.thumb}
        except PlexIntegrationError:
            return set()


@dataclass(slots=True)
class _Collected:
    """The audited albums' counts, listed items and follow-ups."""

    listed: Callable[[_AlbumFacts], bool]
    files: bool
    item: Callable[..., dict[str, Any]]
    keep_items: bool = True
    audited: int = 0
    states: Counter[str] = field(default_factory=Counter)
    classes: Counter[str] = field(default_factory=Counter)
    items: list[dict[str, Any]] = field(default_factory=list)
    broken: list[dict[str, Any]] = field(default_factory=list)
    broken_count: int = 0
    repairable: list[str] = field(default_factory=list)
    research: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)

    def document(self, facts: _AlbumFacts) -> dict[str, Any]:
        return self.item(facts, files=self.files)

    def add(self, facts: _AlbumFacts) -> dict[str, Any] | None:
        """Count one album; the item when it is listed or broken."""

        self.audited += 1
        self.states[facts.state] += 1
        if facts.klass is not None:
            self.classes[facts.klass] += 1
        key = str(facts.album.rating_key)
        if facts.klass == "repairable":
            self.repairable.append(key)
        elif facts.klass in RESEARCH_CLASSES:
            self.research.extend(facts.paths[:MAX_RESEARCH_PATHS])
        if facts.state == "unreadable":
            self.unreadable.append(key)
        item: dict[str, Any] | None = None
        if self.keep_items and self.listed(facts):
            item = self.document(facts)
            if len(self.items) < MAX_AUDIT_PAGE + MAX_INLINE_ALBUMS:
                self.items.append(item)
        if facts.state in BROKEN_STATES:
            self.broken_count += 1
            if len(self.broken) < MAX_INLINE_ALBUMS:
                self.broken.append(item or self.document(facts))
        return item

    def counts(self) -> dict[str, Any]:
        return {
            "states": {state: self.states.get(state, 0) for state in POSTER_STATES},
            "classes": {klass: self.classes.get(klass, 0) for klass in CLASSES},
            "audited": self.audited,
        }


def _statuses(statuses: Sequence[str] | None) -> frozenset[str] | None:
    if statuses is None:
        return None
    if isinstance(statuses, str):
        statuses = [statuses]
    known = set(POSTER_STATES) | set(CLASSES)
    wanted = frozenset(str(value) for value in statuses)
    unknown = sorted(wanted - known)
    if unknown or not wanted:
        raise ValueError(
            f"statuses holds poster states and classes: {', '.join((*POSTER_STATES, *CLASSES))}."
        )
    return wanted


def _is_file(path: str) -> bool:
    try:
        return Path(path).is_file()
    except OSError:
        return False


def _mapper_root(mapper: Any) -> str | None:
    root = getattr(mapper, "windows_root", None) or getattr(mapper, "root", None)
    return None if root is None else str(root)


def _seen_text(seen: Mapping[str, Any]) -> str:
    if not seen:
        return "nothing was read back"
    state = seen.get("poster_state")
    parts = [f"album {seen.get('rating_key')}", f"poster {state}"]
    poster = seen.get("poster") or {}
    if poster.get("width"):
        parts.append(f"{poster.get('width')}x{poster.get('height')} px")
    if "same_image" in seen:
        parts.append("same image" if seen["same_image"] else "another image")
    if seen.get("smaller"):
        parts.append("much smaller than the cover")
    return ", ".join(parts)


def _line(stream: IO[str], value: Mapping[str, Any]) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")


__all__ = [
    "BROKEN_STATES",
    "CLASSES",
    "MAX_AUDIT_PAGE",
    "MAX_REPAIR_ALBUMS",
    "POSTER_STATES",
    "RESEARCH_CLASSES",
    "PlexPosterOperations",
]
