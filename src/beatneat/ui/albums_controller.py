"""The Albums view's logic: one read per refresh, filters and sorts in memory, thumbnails, actions.

``AlbumsController`` owns the Albums view (``ui/albums_view.py``):

* **Reads, off the GUI thread.** One read of the album index per refresh
  (``album_index.read_album_index``: one ``SELECT`` of the Library's tracks, grouped in memory),
  then the journals' and the cover facts' part (``read_album_facts``: Check cover, Approved, the
  cover facts' summary). While a read runs the previous grid stays, dimmed. A refresh is asked for
  when the window's data changed (``mark_stale``), when the cover facts were read
  (``cover_facts_changed``) and when the view is shown stale; Home's read can hand its index over
  (``offer_index``), so opening Albums after Home needs no read of its own.
* **In memory.** ``AlbumSelection`` classifies every album once; a chip, the text filter, a sort
  or the one-track choice walks the kept order (no database read). 0.8.33: a read builds the
  selection and its first answers (the order, the counts) with the rows, off the GUI thread
  (``_Prepared``); the index Home hands over while Albums is hidden is classified when Albums
  is next shown, also off the GUI thread (classifying a production library took 0.5 s on it).
* **Thumbnails.** ``AlbumThumbnails`` reads each visible tile's cover off the GUI thread (two
  lanes, newest requests first), scales it once and keeps it in a disk cache (the app's cache
  folder; none without one) and a bounded memory cache. A placeholder shows until it lands.
* **Actions** go through the window's existing flows (``AlbumsHost``): Write a cover with the
  album's files as its scope, research, identification, Show tracks, Review, Plex, the player,
  Folder artwork and the Recycle Bin's remove confirmation. 0.8.17: Use the album's main
  cover on N tracks… (``ui/mixed_covers_flow.py``) writes a Mixed covers album's main cover to its
  odd tracks through the existing cover write; the details panel reads the album's plan
  (``application/mixed_covers``, the database only) with its tracks to count them. No new write
  path.
* **Remembered choices** (Tracks or Albums, grid or list, tile size, filter, sort, one-track
  albums, Details) are interface state (``AlbumsViewStateRepository``), not settings.

``shutdown`` (from the window's ``closeEvent``) stops its timers and ignores every read still
running.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Any, Final

import shiboken6
from PySide6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    QObject,
    QSignalBlocker,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, QImageWriter, QPixmap
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application import mixed_covers
from beatneat.application.album_completeness import (
    INCOMPLETE_FILTER,
    AlbumCompleteness,
    completeness_csv,
    read_album_completeness,
)
from beatneat.application.album_index import (
    EMPTY_FACTS,
    FACT_FILTERS,
    AlbumEntry,
    AlbumFacts,
    AlbumIndex,
    AlbumRows,
    AlbumRules,
    AlbumSelection,
    AlbumStates,
    AlbumTrack,
    _record_ids_for_paths,
    album_tracks,
    read_album_facts,
    read_album_index,
)
from beatneat.application.cover_fact_reader import facts_from_picture
from beatneat.application.cover_fact_reader import (
    read_front_picture as read_media_embedded_front_cover,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.job_progress import progress_text, time_left_text
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord
from beatneat.db.ui_state_repository import AlbumsViewState, AlbumsViewStateRepository
from beatneat.domain.cover_facts import PictureFact, picture_fact, picture_groups
from beatneat.domain.saved_views import AlbumViewLayout
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import messages_albums
from beatneat.ui import review_messages as words
from beatneat.ui.albums_view import (
    ALBUM_ROLE,
    SINGLES_KEY,
    SORT_COLUMNS,
    AlbumsView,
    DetailsFacts,
    album_filter_label,
    cover_badge_key,
    local_day,
    plural,
)
from beatneat.ui.cover_pictures import ThumbnailCache
from beatneat.ui.cover_views import cover_size, dimensions
from beatneat.ui.gui_thread_priority import full_collections_paused
from beatneat.ui.image_decode import decode_image, decode_to_fit
from beatneat.ui.mixed_covers_flow import MixedCoversFlow, MixedCoversHost
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior

# The stored thumbnail's longer side: sharp at Large tiles on a 150 % screen.
THUMBNAIL_SIDE: Final = 384
THUMBNAIL_FOLDER: Final = "album-thumbnails"
# Pixmaps kept in memory (a few screens of tiles); covers read per call of a lane.
MEMORY_THUMBNAILS: Final = 600
THUMBNAIL_BYTES: Final = 64 * 1024 * 1024
THUMBNAIL_BATCH: Final = 8
THUMBNAIL_LANES: Final = 2
# Requests waiting beyond this are dropped, oldest first (the user scrolled past them).
PENDING_THUMBNAILS: Final = 240
# Bounds of the window's existing flows.
MAX_SHOWN_TRACKS: Final = 500
DETAIL_TRACK_LINES: Final = 100
_META_KEY: Final = "mp3c-cover"
REFRESH_DELAY_MS: Final = 400


@dataclass(frozen=True, slots=True)
class CoverMeta:
    """The original embedded cover a thumbnail was made from."""

    width: int
    height: int
    byte_count: int
    mime: str

    def text(self) -> str:
        kind = self.mime.rpartition("/")[2].upper() or words.LIBRARY_ALBUM_IMAGE()
        size = cover_size(self.byte_count)
        return f"{dimensions(self.width, self.height, unit=False)} · {size} · {kind}"

    def encode(self) -> str:
        return f"{self.width};{self.height};{self.byte_count};{self.mime}"

    @classmethod
    def decode(cls, value: str) -> CoverMeta | None:
        parts = value.split(";")
        if len(parts) != 4:
            return None
        try:
            return cls(int(parts[0]), int(parts[1]), int(parts[2]), parts[3][:64])
        except ValueError:
            return None


@dataclass(frozen=True, slots=True)
class ThumbnailResult:
    token: str
    key: str
    image: QImage | None
    meta: CoverMeta | None


def thumbnail_token(entry: AlbumEntry) -> str | None:
    """A thumbnail's memory key: the album and the track its cover is read from."""

    if entry.cover_record_id is None:
        return None
    return f"{entry.key}\x1e{entry.cover_record_id}"


def _track_thumbnail_token(record_id: int, path: Path | str, size: int, modified: int) -> str:
    return f"{record_id}\x1e{size}\x1e{modified}\x1e{path}"


def _matches_cover_source(track: AlbumTrack) -> bool:
    try:
        stat = Path(track.path).stat()
    except OSError:
        return False
    return (stat.st_size, stat.st_mtime_ns) == (track.size_bytes, track.modified_time_ns)


def _cache_file(cache_dir: Path, track: AlbumTrack, side: int) -> Path:
    digest = hashlib.sha256(
        f"{track.path}\n{track.size_bytes}\n{track.modified_time_ns}\n{side}\nv1".encode()
    ).hexdigest()
    return cache_dir / digest[:2] / digest


def _load_cached(base: Path) -> tuple[QImage, CoverMeta | None] | None:
    for suffix in (".jpg", ".png"):
        candidate = base.with_suffix(suffix)
        if not candidate.is_file():
            continue
        # 0.8.64: read() first, then the picture's own text. reader.text() picked the image's
        # handler with the interpreter lock held (see scaled_cover).
        image = QImageReader(str(candidate)).read()
        if not image.isNull():
            return image, CoverMeta.decode(image.text(_META_KEY))
    return None


def _store(base: Path, image: QImage, meta: CoverMeta) -> None:
    suffix = ".png" if image.hasAlphaChannel() else ".jpg"
    target = base.with_suffix(suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{os.getpid()}.part")
    writer = QImageWriter(str(temporary), b"png" if suffix == ".png" else b"jpeg")
    if suffix == ".jpg":
        writer.setQuality(86)
    writer.setText(_META_KEY, meta.encode())
    written = writer.write(image)
    # The writer holds its file open until it is gone (Windows refuses to replace an open file).
    del writer
    if written:
        os.replace(temporary, target)
    else:
        temporary.unlink(missing_ok=True)


def scaled_cover(data: bytes, side: int) -> tuple[QImage, int, int] | None:
    """Decode ``data`` scaled to fit ``side`` (a JPEG decodes at the reduced size directly).

    0.8.64: never with the interpreter lock held while Qt chooses the picture's handler, which
    deadlocked a thumbnail worker against the GUI thread; 0.8.65: the shared
    ``ui.image_decode.decode_to_fit`` (see that module)."""

    return decode_to_fit(data, side)


def read_thumbnails(
    factory: sessionmaker[Session],
    cache_dir: Path | None,
    items: Sequence[tuple[str, str, int]],
    *,
    side: int = THUMBNAIL_SIDE,
    exact_track: bool = False,
) -> list[ThumbnailResult]:
    """Thumbnails of ``(token, album key, record id)`` items: from the disk cache, else read from
    the track's embedded cover (read-only; never on the GUI thread).

    0.8.36 (part RB, U-06): each item first gives way to a busy GUI thread (``pause_for_gui``):
    the tag reads and decodes of the visible tiles' covers held the interpreter lock while the
    window sorted or scrolled the albums (stalls of about 1 s on a production copy)."""

    tracks = {track.record_id: track for track in album_tracks(factory, [i[2] for i in items])}
    results: list[ThumbnailResult] = []
    for token, key, record_id in items:
        pause_for_gui()
        track = tracks.get(record_id)
        if track is None:
            results.append(ThumbnailResult(token, key, None, None))
            continue
        if exact_track and token != _track_thumbnail_token(
            track.record_id, track.path, track.size_bytes, track.modified_time_ns
        ):
            results.append(ThumbnailResult(token, key, None, None))
            continue
        base = None if cache_dir is None else _cache_file(cache_dir, track, side)
        if base is not None:
            try:
                cached = _load_cached(base)
            except OSError:
                cached = None
            if cached is not None:
                results.append(ThumbnailResult(token, key, cached[0], cached[1]))
                continue
        if exact_track and not _matches_cover_source(track):
            results.append(ThumbnailResult(token, key, None, None))
            continue
        try:
            cover = read_media_embedded_front_cover(track.path)
        except Exception:  # an unreadable file shows the placeholder, never an error
            cover = None
        if exact_track and not _matches_cover_source(track):
            cover = None
        decoded = None if cover is None or not cover.data else scaled_cover(cover.data, side)
        if cover is None or decoded is None:
            results.append(ThumbnailResult(token, key, None, None))
            continue
        image, width, height = decoded
        meta = CoverMeta(
            width, height, len(cover.data), cover.mime_type or words.LIBRARY_ALBUM_IMAGE()
        )
        if base is not None:
            # The cache is a convenience: the thumbnail still shows when it cannot be kept.
            with contextlib.suppress(OSError):
                _store(base, image, meta)
        results.append(ThumbnailResult(token, key, image, meta))
    return results


def _no_thumbnail(_entry: AlbumEntry) -> QPixmap | None:
    return None


def _no_why(_entry: AlbumEntry) -> str:
    return ""


class AlbumThumbnails(QObject):
    """Visible album or track covers, read on workers into a disk and memory cache."""

    ready = Signal(str)

    def __init__(
        self,
        parent: QObject,
        factory: Callable[[], sessionmaker[Session]],
        cache_dir: Path | None,
        *,
        lanes: int = THUMBNAIL_LANES,
        side: int = THUMBNAIL_SIDE,
        exact_track: bool = False,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._cache_dir = None if cache_dir is None else cache_dir / THUMBNAIL_FOLDER
        self._side = side
        self._exact_track = exact_track
        self._memory = ThumbnailCache[str](MEMORY_THUMBNAILS, THUMBNAIL_BYTES)
        self._meta: dict[str, CoverMeta] = {}
        self._pending: OrderedDict[str, tuple[str, int]] = OrderedDict()
        self._in_flight: dict[int, tuple[str, ...]] = {}
        self._missing: OrderedDict[str, None] = OrderedDict()
        self._closed = False
        self.reads = 0
        self._runners: list[TaskRunner] = []
        for lane in range(max(1, lanes)):
            runner = TaskRunner(self)
            runner.succeeded.connect(
                lambda _phase, result, number=lane: self._on_done(number, result)
            )
            runner.failed.connect(lambda _phase, _message, number=lane: self._on_failed(number))
            self._runners.append(runner)
        self._pump_timer = QTimer(self)
        self._pump_timer.setObjectName(
            "trackThumbnailPump" if exact_track else "albumThumbnailPump"
        )
        self._pump_timer.setSingleShot(True)
        self._pump_timer.setInterval(70 if exact_track else 0)
        self._pump_timer.timeout.connect(self._pump)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def busy(self) -> bool:
        return any(runner.busy for runner in self._runners)

    @property
    def timers(self) -> tuple[QTimer, ...]:
        return (self._pump_timer,)

    def pixmap(self, entry: AlbumEntry) -> QPixmap | None:
        token = thumbnail_token(entry)
        if token is None or entry.cover_record_id is None:
            return None
        return self._pixmap_or_request(token, entry.key, entry.cover_record_id)

    def pixmap_for_track(self, record: InventoryRecord) -> QPixmap | None:
        """Read a thumbnail only for a track with indexed front-cover evidence."""
        if record.artwork_count <= 0:
            return None
        token = _track_thumbnail_token(
            record.id, record.path, record.size_bytes, record.modified_time_ns
        )
        return self._pixmap_or_request(token, str(record.id), record.id)

    def pixmap_for_record(self, key: str, record_id: int) -> QPixmap | None:
        """0.8.62: the cover of album ``key`` read from track ``record_id`` (the album's stored
        main cover, as ``thumbnail_token`` names it): from the cache, else read on a worker
        (``ready(key)`` when it arrives) and None for now."""

        return self._pixmap_or_request(f"{key}\x1e{record_id}", key, record_id)

    def _pixmap_or_request(self, token: str, key: str, record_id: int) -> QPixmap | None:
        found = self._memory.get(token)
        if found is not None:
            return found
        self._request(token, key, record_id)
        return None

    def meta(self, entry: AlbumEntry) -> CoverMeta | None:
        token = thumbnail_token(entry)
        return None if token is None else self._meta.get(token)

    def request(self, entry: AlbumEntry) -> None:
        token = thumbnail_token(entry)
        if token is not None and entry.cover_record_id is not None:
            self._request(token, entry.key, entry.cover_record_id)

    def _request(self, token: str, key: str, record_id: int) -> None:
        if (
            self._closed
            or token in self._missing
            or token in self._memory
            or any(token in tokens for tokens in self._in_flight.values())
        ):
            return
        newly_visible = token not in self._pending
        self._pending[token] = (key, record_id)
        self._pending.move_to_end(token, last=False)
        while len(self._pending) > PENDING_THUMBNAILS:
            self._pending.popitem(last=True)
        if not self._pump_timer.isActive() or (self._exact_track and newly_visible):
            self._pump_timer.start()

    def forget(self, keys: Iterable[str]) -> None:
        """Read these albums' covers again (a cover was written)."""

        wanted = set(keys)
        for token in [token for token in self._memory if token.split("\x1e")[0] in wanted]:
            self._memory.forget(token)
            self._meta.pop(token, None)
        for token in tuple(self._missing):
            if token.split("\x1e")[0] in wanted:
                self._missing.pop(token, None)

    def _pump(self) -> None:
        if self._closed:
            return
        factory = self._factory()
        cache_dir = self._cache_dir
        side, exact_track = self._side, self._exact_track
        for lane, runner in enumerate(self._runners):
            if not self._pending:
                break
            if runner.busy:
                continue
            batch: list[tuple[str, str, int]] = []
            while self._pending and len(batch) < THUMBNAIL_BATCH:
                token, (key, record_id) = self._pending.popitem(last=False)
                batch.append((token, key, record_id))
            self._in_flight[lane] = tuple(token for token, _key, _record in batch)
            items = tuple(batch)

            def work(
                _progress: Progress, chosen: tuple[tuple[str, str, int], ...] = items
            ) -> object:
                return read_thumbnails(
                    factory, cache_dir, chosen, side=side, exact_track=exact_track
                )

            runner.start("thumbnails", work)

    def _on_done(self, lane: int, result: object) -> None:
        self._in_flight.pop(lane, None)
        if self._closed:
            return
        for item in result if isinstance(result, list) else ():
            if not isinstance(item, ThumbnailResult):
                continue
            self.reads += 1
            if item.image is None:
                self._remember_missing((item.token,))
                continue
            evicted = self._memory.remember(item.token, item.image)
            if item.meta is not None:
                self._meta[item.token] = item.meta
            for old in evicted:
                self._meta.pop(old, None)
            self.ready.emit(item.key)
        self._pump()

    def _on_failed(self, lane: int) -> None:
        self._remember_missing(self._in_flight.pop(lane, ()))
        if not self._closed:
            self._pump()

    def _remember_missing(self, tokens: Iterable[str]) -> None:
        self._missing.update((token, None) for token in tokens)
        while len(self._missing) > MEMORY_THUMBNAILS:
            self._missing.popitem(last=False)

    def shutdown(self) -> None:
        self._closed = True
        self._pending.clear()
        self._pump_timer.stop()
        for runner in self._runners:
            runner.discard()
        # The pictures are let go here, on the GUI thread (a QPixmap belongs to it).
        self._memory.clear()
        self._meta.clear()
        self._missing.clear()
        for runner in self._runners:
            runner.discard()


@dataclass(frozen=True, slots=True)
class _Prepared:
    """0.8.33: a read's result (the index or the facts; None for a classification only) with
    the selection built from it off the GUI thread, under the inputs it was asked with."""

    value: AlbumIndex | AlbumFacts | None
    selection: AlbumSelection


@dataclass(frozen=True, slots=True)
class _CompletenessRead:
    index: AlbumIndex
    mirror_url: str | None
    results: dict[str, AlbumCompleteness]


def prepare_selection(
    index: AlbumIndex,
    facts: AlbumFacts,
    rules: AlbumRules,
    applied: frozenset[str],
    state: AlbumsViewState,
    text: str,
    mode: tuple[str, bool],
) -> AlbumSelection:
    """Classify ``index`` and compute what the view shows first (off the GUI thread)."""

    selection = AlbumSelection(index, facts, rules, applied)
    # 0.8.37 (part UX): every sort order and search text, so the GUI thread only walks them.
    selection.prepare()
    one_track, grouped = mode
    album_filter = state.filter
    if album_filter == INCOMPLETE_FILTER:
        album_filter = "all"
    if album_filter in FACT_FILTERS and not facts.facts_available:
        album_filter = "needs_attention"
    selection.select_rows(
        album_filter=album_filter,
        sort=state.sort,
        descending=state.descending,
        text_filter=text,
        one_track=one_track,
    )
    if grouped:
        selection.select_rows(
            album_filter=album_filter,
            sort=state.sort,
            descending=state.descending,
            text_filter=text,
            one_track="singles",
        )
    selection.counts(text_filter=text, one_track=one_track if not grouped else "show")
    selection.one_track_count(text_filter=text)
    return selection


def _noop(*_args: object) -> None:
    return None


@dataclass(frozen=True)
class AlbumsHost:
    """What the window lends the Albums view: its database, settings and existing flows."""

    session_factory: Callable[[], sessionmaker[Session]]
    settings: Callable[[], Any]
    cache_dir: Path | None = None
    # The worker in Write a cover resolves these selected album track IDs.
    choose_cover: Callable[[tuple[int, ...], bool, Callable[[frozenset[int]], None]], None] = _noop
    research: Callable[[tuple[Path, ...]], None] = _noop
    deep_research: Callable[[tuple[Path, ...]], None] = _noop
    identify: Callable[[tuple[Path, ...], str], None] = _noop
    show_tracks: Callable[[tuple[Path, ...], str], None] = _noop
    show_in_review: Callable[[tuple[Path, ...]], None] = _noop
    sync_plex: Callable[[tuple[Path, ...]], None] = _noop
    play: Callable[[Path], None] = _noop
    # 0.8.61: MusicBrainz's Add Release form for the album with this key (see
    # application/musicbrainz_add_release.py).
    add_to_musicbrainz: Callable[[str], None] = _noop
    why_split: Callable[[str], None] = _noop
    recycle: Callable[[tuple[Path, ...]], None] = _noop
    folder_posters: Callable[[Path], None] = _noop
    read_cover_facts: Callable[[], None] = _noop
    show_artwork: Callable[[QPixmap, str], None] = _noop
    scan: Callable[[], None] = _noop
    # Why media files may not change now (Safe Mode), or None.
    media_blocker: Callable[[], str | None] = lambda: None
    text_factor: Callable[[], float] = lambda: 1.0
    # 0.8.17: Use the album's main cover (None: not offered, as in a bare test host).
    main_covers: MixedCoversHost | None = None
    # 0.8.35 (part QA): whether the view's choices are saved off the GUI thread (the desktop).
    save_in_background: Callable[[], bool] = lambda: False


def _save_albums_state(factory: sessionmaker[Session], state: AlbumsViewState) -> None:
    try:
        with factory.begin() as session:
            AlbumsViewStateRepository(session).save(state, include_sort=False)
    except Exception:
        return


_STATE_SAVER: ThreadPoolExecutor | None = None


# 0.8.36 (part RB): the pause in typing after which the Albums view filters (as Review's).
TYPING_PAUSE_MS = 150


def _state_saver() -> ThreadPoolExecutor:
    """One thread that saves the Albums view's choices, in the order they were made."""

    global _STATE_SAVER
    if _STATE_SAVER is None:
        _STATE_SAVER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="albums-state")
    return _STATE_SAVER


def singles_entry(count: int) -> AlbumEntry:
    """The pseudo album that stands for the one-track albums under Group as Singles."""

    return AlbumEntry(
        key=SINGLES_KEY,
        title=words.LIBRARY_SINGLES(),
        owner=words.LIBRARY_ALBUM_SINGLE_COUNT(n=count),
        tracks=count,
        with_cover=count,
        discs=1,
        year_min=None,
        year_max=None,
        genre=None,
        formats=(),
        added_at="",
        live_genre_tracks=0,
        record_ids=(),
        cover_record_id=None,
        first_title=None,
    )


def home_counts(index: AlbumIndex) -> tuple[int, int, int]:
    """Home's albums line: albums without any cover, with some tracks missing one, and all."""

    return index.home_counts()


def home_line(counts: tuple[int, int, int] | None) -> str:
    if counts is None:
        return "Reading albums…"
    no_cover, some, total = counts
    if total == 0:
        return "No albums yet"
    if no_cover:
        return f"{plural(no_cover, 'album has', 'albums have')} no cover"
    if some:
        return f"{plural(some, 'album has', 'albums have')} tracks without a cover"
    return f"Every album has a cover ({plural(total, 'album')})"


def _album_explanation(
    entry: AlbumEntry, states: AlbumStates, rules: AlbumRules, facts: AlbumFacts
) -> str:
    """Display album_index.why_flagged from the same facts, without parsing operation output."""

    lines: list[str] = []
    if states.no_cover:
        lines.append(
            words.LIBRARY_WHY_NO_COVER()
            if entry.tracks == 1
            else words.LIBRARY_WHY_NO_COVERS(count=entry.tracks)
        )
    elif states.some_missing:
        lines.append(words.LIBRARY_WHY_MISSING(n=entry.tracks_without_cover, total=entry.tracks))
    check = facts.check.get(entry.key)
    if check and check.stand_in:
        lines.append(words.LIBRARY_WHY_STANDIN())
    if check and check.waiting:
        lines.append(words.LIBRARY_WHY_WAITING(n=check.waiting))
    if states.mixed_covers:
        lines.append(words.LIBRARY_WHY_MIXED())
    if states.small_cover and states.short_side is not None:
        lines.append(
            words.LIBRARY_WHY_SMALL(size=states.short_side, limit=rules.small_cover_min_pixels)
        )
    if states.approved:
        lines.append(words.LIBRARY_WHY_APPROVED())
    if states.ready and not lines:
        lines.append(words.LIBRARY_WHY_READY(n=states.in_review))
    if states.applied:
        lines.insert(0, words.LIBRARY_WHY_APPLIED())
    if not lines:
        lines.append(
            words.LIBRARY_WHY_OK() if facts.facts_available else words.LIBRARY_WHY_UNREAD()
        )
    if states.live_show:
        lines.append(words.LIBRARY_WHY_LIVE())
    return " ".join(lines)


def details_facts(
    entry: AlbumEntry,
    states: AlbumStates,
    facts: AlbumFacts,
    rules: AlbumRules,
    meta: CoverMeta | None,
) -> DetailsFacts:
    """The details panel's words for one album."""

    subtitle = [entry.owner or words.LIBRARY_UNKNOWN_ARTIST()]
    if entry.year_text:
        subtitle.append(entry.year_text)
    subtitle.append(words.LIBRARY_ALBUM_TRACKS(n=entry.tracks))
    if entry.discs > 1:
        subtitle.append(
            words.LIBRARY_ALBUM_DISCS(
                count=display_number(entry.discs) if viewing_draft() else str(entry.discs)
            )
        )
    rows: list[tuple[str, str]] = []
    if entry.with_cover == 0:
        in_files = (
            words.LIBRARY_ALBUM_NONE_EMBEDDED()
            if entry.tracks == 1
            else words.LIBRARY_ALBUM_NOT_EMBEDDED(count=entry.tracks)
        )
    elif entry.with_cover < entry.tracks:
        in_files = words.LIBRARY_ALBUM_PARTIAL(present=entry.with_cover, total=entry.tracks)
    else:
        in_files = (
            words.LIBRARY_ALBUM_ONE_EMBEDDED()
            if entry.tracks == 1
            else words.LIBRARY_ALBUM_BOTH_EMBEDDED()
            if entry.tracks == 2
            else words.LIBRARY_ALBUM_ALL_EMBEDDED(count=entry.tracks)
        )
    rows.append((words.LIBRARY_ALBUM_COVER_FILES(), in_files))
    check = facts.check.get(entry.key)
    if check is not None and check.stand_in:
        source = words.LIBRARY_ALBUM_STANDIN_SOURCE(
            tracks=words.LIBRARY_ALBUM_TRACKS(n=check.stand_in)
        )
    elif check is not None and check.waiting:
        source = words.LIBRARY_ALBUM_WAITING_SOURCE(
            tracks=words.LIBRARY_ALBUM_TRACKS(n=check.waiting)
        )
    elif entry.with_cover == 0:
        source = words.LIBRARY_ALBUM_NOTHING()
    else:
        source = words.LIBRARY_ALBUM_EMBEDDED_SOURCE()
    if not facts.loaded:
        source += words.LIBRARY_ALBUM_JOURNALS_READING()
    rows.append((words.LIBRARY_ALBUM_SOURCE(), source))
    summary = facts.summaries.get(entry.key) if facts.facts_available else None
    if meta is not None:
        size = meta.text()
    elif entry.with_cover == 0:
        size = "\u2014"
    else:
        size = words.LIBRARY_ALBUM_READ_WHEN_SHOWN()
    if summary is not None and summary.short_side is not None:
        size += words.LIBRARY_ALBUM_COVER_PIXELS(size=summary.short_side)
    rows.append((words.LIBRARY_ALBUM_SIZE(), size))
    if summary is not None:
        agree = (
            words.LIBRARY_ALBUM_COMPILATION()
            if states.mixed_compilation
            else words.LIBRARY_ALBUM_DIFFER()
            if summary.mixed
            else words.LIBRARY_ALBUM_AGREE()
            if summary.tracks_with_facts
            else words.LIBRARY_ALBUM_NO_READ()
        )
        rows.append((words.LIBRARY_ALBUM_COMPARE(), agree))
        rows.append(
            (
                words.LIBRARY_ALBUM_PICTURES(),
                words.LIBRARY_ALBUM_COMPLETE_COUNT(
                    present=summary.tracks_with_facts, n=summary.tracks_total
                ),
            )
        )
    else:
        rows.append((words.LIBRARY_ALBUM_COMPARE(), words.LIBRARY_ALBUM_AFTER_READ()))
    rows.append(
        (
            words.LIBRARY_ALBUM_CHOSEN(),
            words.LIBRARY_ALBUM_CHOSEN_WAITING()
            if states.approved
            else words.LIBRARY_ALBUM_UNCHOSEN(),
        )
    )
    rows.append(
        (
            words.LIBRARY_ALBUM_IN_REVIEW(),
            words.LIBRARY_ALBUM_WAITING_COUNT(n=states.in_review)
            if states.in_review
            else words.LIBRARY_ALBUM_NONE_WAITING()
            if facts.loaded
            else words.LIBRARY_READING_ALBUM(),
        )
    )
    if entry.formats:
        rows.append(
            (words.LIBRARY_ALBUM_FORMATS(), ", ".join(value.upper() for value in entry.formats))
        )
    rows.append((words.LIBRARY_GENRE(), entry.genre or "\u2014"))
    added = local_day(entry.added_at)
    if added:
        rows.append((words.LIBRARY_ALBUM_ADDED(), added))
    if states.live_show:
        rows.append((words.LIBRARY_ALBUM_LIVE_TITLE(), words.LIBRARY_ALBUM_LIVE_SHAPE()))
    # 0.8.61: Add to MusicBrainz… only for an album research looked for and found nothing for,
    # by the operation's own rule (application/musicbrainz_add_release.py).
    can_add_release = False
    if entry.key == SINGLES_KEY:
        add_release = words.LIBRARY_ALBUM_NO_MB()
    elif not facts.loaded:
        add_release = words.LIBRARY_ALBUM_MB_WAIT()
    else:
        from beatneat.application.musicbrainz_add_release import add_release_refusal

        add_release = add_release_refusal(
            entry.tracks,
            known=entry.tracks - states.not_identified_tracks,
            unresolved=states.unresolved_tracks,
        )
        # Only the operation's refusal determines availability, never a translated label.
        can_add_release = not add_release
    return DetailsFacts(
        title=entry.title or words.LIBRARY_UNTITLED_ALBUM(),
        subtitle=" · ".join(subtitle),
        badge=cover_badge_key(states),
        rows=tuple(rows),
        why=_album_explanation(entry, states, rules, facts),
        choose_enabled=True,
        choose_reason="",
        in_review=states.in_review > 0,
        main_cover="reading" if states.mixed_covers else None,
        add_to_musicbrainz=can_add_release,
        add_to_musicbrainz_reason=add_release,
    )


def mixed_pictures(tracks: Sequence[AlbumTrack]) -> list[tuple[str, QImage | None]]:
    """Only show current pictures. Keep file access and decoding on the details worker."""
    pictures: list[tuple[str, QImage | None]] = []
    facts: list[PictureFact] = []
    for track in tracks:
        pause_for_gui()
        try:
            front = (
                read_media_embedded_front_cover(track.path)
                if _matches_cover_source(track)
                else None
            )
            if front is not None and _matches_cover_source(track):
                decoded = scaled_cover(front.data, 64)
                fact = picture_fact(facts_from_picture(front.data, front.mime_type))
                if decoded is not None and fact is not None:
                    facts.append(fact)
                    pictures.append((fact[0], decoded[0]))
                    continue
        except (ValueError, OSError, ID3WriteError):
            pass
        pictures.append(("", None))
    groups = {item.sha256: group[0].sha256 for group in picture_groups(facts) for item in group}
    return [(groups.get(digest, digest), image) for digest, image in pictures]


def main_cover_facts(facts: DetailsFacts, plan: mixed_covers.AlbumCoverPlan | None) -> DetailsFacts:
    """0.8.17: the details panel's words once the album's plan is read."""

    if facts.main_cover is None or plan is None:
        return facts
    if plan.offered:
        return replace(facts, main_cover="offer", main_cover_tracks=len(plan.odd))
    if plan.needs_choice:
        # 0.8.19: a tie; the user picks the picture in the write confirmation.
        return replace(facts, main_cover="choose", main_cover_reason=plan.why())
    if plan.skipped == "small":
        return replace(facts, main_cover="better", main_cover_reason=plan.why())
    return replace(facts, main_cover="none", main_cover_reason=plan.why())


# The details panel's empty words, completed by ``main_cover_facts`` when a plan lands.
_EMPTY_DETAILS: Final = DetailsFacts(
    title="",
    subtitle="",
    badge=None,
    rows=(),
    why="",
    choose_enabled=False,
    choose_reason="",
    in_review=False,
)


class AlbumsController(QObject):
    """Read, filter, sort and act for the Albums view (see the module)."""

    # The album index changed (Home's line follows it).
    index_changed = Signal()

    def __init__(self, view: AlbumsView, host: AlbumsHost, parent: QObject) -> None:
        super().__init__(parent)
        self.view = view
        self.host = host
        self.runner = TaskRunner(self)
        self.runner.succeeded.connect(self._on_read)
        self.runner.failed.connect(self._on_read_failed)
        self.path_runner = TaskRunner(self)
        self.details_runner = TaskRunner(self)
        self.details_runner.succeeded.connect(self._on_details_read)
        self.details_runner.busy_changed.connect(self._details_idle)
        self._details_pending = False
        self.thumbnails = AlbumThumbnails(self, host.session_factory, host.cache_dir)
        self.thumbnails.ready.connect(self._thumbnail_ready)
        # 0.8.17: Use the album's main cover (its preview, confirmation and write).
        self.main_covers: MixedCoversFlow | None = None
        if host.main_covers is not None:
            self.main_covers = MixedCoversFlow(host.main_covers, self)
            self.main_covers.albums_written.connect(self._main_covers_written)
            self.main_covers.busy_changed.connect(lambda _busy: self._selection_changed())
        self._details_plan: tuple[str, mixed_covers.AlbumCoverPlan | None] | None = None
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(REFRESH_DELAY_MS)
        self.refresh_timer.timeout.connect(self._refresh_if_shown)
        # 0.8.36 (part RB, U-05): the desktop application filters once typing pauses (each key
        # filtered, counted and showed every album: 0.7-1.1 s for a query typed on a production
        # copy, 22,275 albums).
        self._typed = ""
        self.typing_timer = QTimer(self)
        self.typing_timer.setSingleShot(True)
        self.typing_timer.setInterval(TYPING_PAUSE_MS)
        self.typing_timer.timeout.connect(self._typing_paused)
        self.index: AlbumIndex | None = None
        self._completeness: dict[str, AlbumCompleteness] | None = None
        self._completeness_failed = False
        self._mirror_url: str | None = getattr(host.settings(), "musicbrainz_mirror_url", None)
        self.facts: AlbumFacts = EMPTY_FACTS
        self.rules = AlbumRules.from_settings(host.settings())
        view.set_removal_destination(
            getattr(host.settings(), "local_removal_destination", "managed_recovery")
        )
        self.applied: set[str] = set()
        self.selection: AlbumSelection | None = None
        header = view.table.horizontalHeader()
        self._list_layout = header.findChild(PersistentTableBehavior)
        local_sort = None
        if self._list_layout is not None and self._list_layout.restored_sort:
            local_sort = next(
                (
                    name
                    for name, column in SORT_COLUMNS.items()
                    if column == header.sortIndicatorSection()
                ),
                None,
            )
        self.state = self._load_state(include_sort=local_sort is None)
        if local_sort is not None:
            self.state = replace(
                self.state,
                sort=local_sort,
                descending=header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder,
            )
        self.text = ""
        self.in_singles = False
        self._stale = True
        self._wanted = False
        self._facts_wanted = False
        self._closed = False
        self._details_key: str | None = None
        self._shown = False
        # 0.8.21: the track whose album Show in Albums selects once the albums are read.
        self._reveal_record: int | None = None
        # 0.8.33: the index was taken while the view was hidden; it is classified (off the GUI
        # thread) when the view is next shown. Only with ``classify_when_shown`` (the desktop
        # application sets it); tests and embedders classify Home's index at once.
        self._unclassified = False
        self.classify_when_shown = False
        self.last_render_seconds = 0.0
        model = view.model
        model._thumbnail = self.thumbnails.pixmap
        model._why = self._why
        view.set_text_factor(host.text_factor())
        view.set_layout_choice(self.state.layout)
        view.apply_tile_size(self.state.tile_size)
        view.set_sort_choice(self.state.sort, self.state.descending)
        if self._list_layout is not None and local_sort is None:
            self._list_layout.remember_current_sort()
        view.set_one_track_choice(self.state.one_track)
        view.set_filter_choice(self.state.filter)
        view.set_details_visible(self.state.details)
        view.filter_changed.connect(self.set_filter)
        view.text_changed.connect(self._text_typed)
        view.sort_changed.connect(self.set_sort)
        view.one_track_changed.connect(self.set_one_track)
        view.layout_changed.connect(self.set_layout)
        view.tile_size_changed.connect(self.set_tile_size)
        view.details_toggled.connect(self._details_toggled)
        view.action_requested.connect(self.act)
        view.facts_offer.connect(self._facts_offer)
        view.singles_left.connect(self.leave_singles)
        view.scan_requested.connect(lambda: self.host.scan())
        view.show_all_requested.connect(lambda: self.set_filter("all"))
        view.details.cover_activated.connect(self._open_full_cover)
        selection_model = view.grid.selectionModel()
        selection_model.selectionChanged.connect(lambda *_args: self._selection_changed())
        selection_model.currentChanged.connect(lambda *_args: self._current_changed())
        self._render()

    # -- state ---------------------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def stale(self) -> bool:
        return self._stale

    @property
    def reading(self) -> bool:
        return self.runner.busy

    def _load_state(self, *, include_sort: bool = True) -> AlbumsViewState:
        try:
            with self.host.session_factory()() as session:
                return AlbumsViewStateRepository(session).load(include_sort=include_sort)
        except Exception:  # an unreadable database keeps the defaults
            return AlbumsViewState()

    def _save_state(self) -> None:
        # Interface state, not a setting: a read-only window (or Safe Mode) keeps it unsaved.
        # 0.8.35 (part QA): the desktop application saves it off the GUI thread, one save at a
        # time in order (the Tracks | Albums switch held the window 0.14 s on a production copy
        # beside the API server, while the refused write asked for the writer lease).
        state = self.state
        factory = self.host.session_factory()
        if self.host.save_in_background():
            _state_saver().submit(_save_albums_state, factory, state)
        else:
            _save_albums_state(factory, state)

    def _update_state(self, **changes: Any) -> None:
        self.state = replace(self.state, **changes)
        self._save_state()

    def remember_view(self, view: str) -> None:
        """Library's Tracks | Albums switch: remembered with the other choices."""

        if view in {"tracks", "albums"} and view != self.state.view:
            self._update_state(view=view)

    # -- reading -------------------------------------------------------------------------------

    def on_shown(self) -> None:
        """The view became visible: read it when it is stale (or never read)."""

        self._shown = True
        self.view.set_text_factor(self.host.text_factor())
        if self._closed:
            return
        if self.index is None or self._stale:
            self.refresh()
        elif self._unclassified:
            # Home's index first (its grid at once), then the facts (``_on_read``).
            self._start_classify()
        elif not self.facts.loaded or self._facts_wanted:
            self._start_facts()
        else:
            self._start_completeness()

    def on_hidden(self) -> None:
        self._shown = False

    def mark_stale(self) -> None:
        """The window's data changed (a scan, a write, a removal): read again when shown."""

        if self._closed:
            return
        self._stale = True
        if self.view.isVisible():
            self.refresh_timer.start()

    def _refresh_if_shown(self) -> None:
        if not self._closed and self.view.isVisible() and self._stale:
            self.refresh()

    def refresh(self) -> None:
        if self._closed:
            return
        if self.runner.busy:
            self._wanted = True
            return
        self._stale = False
        self._wanted = False
        factory = self.host.session_factory()
        self.view.set_reading(words.LIBRARY_ALBUM_LOADING())
        inputs = self._selection_inputs()

        def read(_progress: Progress) -> _Prepared:
            index = read_album_index(factory)
            return _Prepared(index, prepare_selection(index, *inputs))

        self.runner.start("index", read)

    def _start_facts(self) -> None:
        if self._closed or self.index is None:
            return
        if self.runner.busy:
            self._facts_wanted = True
            return
        self._facts_wanted = False
        factory = self.host.session_factory()
        index = self.index
        self.view.set_reading(words.LIBRARY_ALBUM_JOURNALS())
        _facts, rules, applied, state, text, mode = self._selection_inputs()

        def read(_progress: Progress) -> _Prepared:
            facts = read_album_facts(factory, index)
            return _Prepared(
                facts, prepare_selection(index, facts, rules, applied, state, text, mode)
            )

        self.runner.start("facts", read)

    def _start_completeness(self) -> None:
        index, mirror_url = self.index, self._mirror_url
        if (
            index is None
            or self._closed
            or self.runner.busy
            or self._unclassified
            or self._completeness is not None
            or self._completeness_failed
        ):
            return
        if (
            self.state.filter != INCOMPLETE_FILTER
            and self.state.layout != "list"
            and not self.state.details
        ):
            return
        factory = self.host.session_factory()

        def read(_progress: Progress) -> _CompletenessRead:
            return _CompletenessRead(
                index, mirror_url, read_album_completeness(factory, index, mirror_url=mirror_url)
            )

        self.runner.start("completeness", read)

    def _selection_inputs(
        self,
    ) -> tuple[AlbumFacts, AlbumRules, frozenset[str], AlbumsViewState, str, tuple[str, bool]]:
        return (
            self.facts,
            self.rules,
            frozenset(self.applied),
            self.state,
            self.text,
            self._mode(),
        )

    def _start_classify(self) -> None:
        """Classify the index taken while hidden, off the GUI thread (0.8.33)."""

        index = self.index
        if self._closed or index is None:
            return
        if self.runner.busy:
            return  # the running read classifies on arrival
        inputs = self._selection_inputs()
        self.runner.start(
            "classify", lambda _progress: _Prepared(None, prepare_selection(index, *inputs))
        )

    def cover_facts_changed(self) -> None:
        """The cover facts were read (part AF's signal): read the summaries again."""

        if self._closed:
            return
        self._facts_wanted = True
        if self.view.isVisible():
            self._start_facts()

    def offer_index(self, index: AlbumIndex) -> None:
        """Home read the album index: take it when this view has none or a stale one."""

        if self._closed or self.runner.busy:
            return
        if self.index is not None and not self._stale:
            return
        visible = self.view.isVisible()
        self._adopt_index(index, classify=visible or not self.classify_when_shown)
        if visible:
            self._start_facts()

    def _adopt_index(
        self,
        index: AlbumIndex,
        *,
        prepared: AlbumSelection | None = None,
        classify: bool = True,
    ) -> None:
        previous = self.index
        self.index = index
        # An album can keep its key and track IDs through a write or Undo. Its song
        # lines and mixed-cover plan belong to the old inventory snapshot.
        self._forget_details()
        self._completeness = None
        self._completeness_failed = False
        self.view.model.set_completeness(None)
        self._stale = False
        if previous is not None:
            changed = index.changed_cover_records(previous)
            if changed:
                self.thumbnails.forget(changed)
        self._facts_wanted = True
        if classify:
            self._rebuild(prepared)
        else:
            # 0.8.33: Home's index while Albums is hidden: classified when Albums is shown.
            self.selection = None
            self._unclassified = True
        self.index_changed.emit()
        if classify:
            self._reveal_pending()

    def _on_read(self, phase: str, result: object) -> None:
        if self._closed:
            return
        self.view.set_reading("")
        prepared = result.selection if isinstance(result, _Prepared) else None
        value = result.value if isinstance(result, _Prepared) else result
        if phase == "index" and isinstance(value, AlbumIndex):
            self._adopt_index(value, prepared=prepared)
        elif phase == "facts" and isinstance(value, AlbumFacts):
            self.facts = value
            # The same selection can gain or lose the mixed-cover comparison.
            if self._details_key is not None:
                self._forget_details()
            self._rebuild(prepared)
        elif phase == "classify" and self._unclassified:
            self._rebuild(prepared)
            self._reveal_pending()
        elif (
            isinstance(value, _CompletenessRead)
            and self.index is value.index
            and self._mirror_url == value.mirror_url
            and not self._wanted
        ):
            self._completeness = value.results
            self.view.model.set_completeness(value.results)
            if self.state.filter == INCOMPLETE_FILTER:
                self._render()
            else:
                self._current_changed()
        if self._wanted:
            self.refresh()
        elif self._facts_wanted and (self.view.isVisible() or self._shown):
            self._start_facts()
        elif self.view.isVisible() or self._shown:
            self._start_completeness()

    def _on_read_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        self.view.set_reading("")
        if phase == "completeness":
            self._completeness_failed = True
            self.view.model.set_completeness({})
            self._render()
            if self._wanted:
                self.refresh()
            return
        self.view.set_count_line(
            words.LIBRARY_ALBUM_READ_FAILED()
            if phase == "index"
            else words.LIBRARY_ALBUM_JOURNAL_FAILED()
        )
        self.view.count_line.setToolTip(message[:500])
        self._stale = phase == "index"

    def settings_changed(self, settings: Any) -> None:
        rules = AlbumRules.from_settings(settings)
        self.view.set_text_factor(self.host.text_factor())
        self.view.set_removal_destination(
            getattr(settings, "local_removal_destination", "managed_recovery")
        )
        mirror_url = getattr(settings, "musicbrainz_mirror_url", None)
        if self._mirror_url != mirror_url:
            self._mirror_url = mirror_url
            self._completeness = None
            self._completeness_failed = False
            self.view.model.set_completeness(None)
            if self._shown or self.view.isVisible():
                self._start_completeness()
        if rules != self.rules:
            self.rules = rules
            self._rebuild()

    # -- in memory -----------------------------------------------------------------------------

    def _rebuild(self, prepared: AlbumSelection | None = None) -> None:
        self._unclassified = False
        if self.index is None:
            self.selection = None
        elif (
            prepared is not None
            and prepared.index is self.index
            and prepared.facts is self.facts
            and prepared.rules == self.rules
            and prepared.applied == frozenset(self.applied)
        ):
            # 0.8.33: built off the GUI thread with the inputs that still hold.
            self.selection = prepared
        else:
            self.selection = AlbumSelection(self.index, self.facts, self.rules, self.applied)
        self._render()

    def _mode(self) -> tuple[str, bool]:
        """The one-track choice to select with, and whether the Singles tile leads the grid."""

        if self.state.one_track == "singles":
            return ("singles", False) if self.in_singles else ("hide", True)
        return self.state.one_track, False

    def _render(self) -> None:
        import time

        started = time.perf_counter()
        view = self.view
        selection = self.selection
        facts = self.facts
        current = self._current_key()
        selected = set(self.selected_keys())
        if selection is None:
            view.model.set_rows([], {})
            view.set_counts({}, facts_available=False, facts_loaded=False)
            view.set_count_line(words.LIBRARY_ALBUM_LOADING() if self.index is None else "")
            view.set_empty(None)
            view.set_singles(None)
            view.set_facts_offer(False)
            self._selection_changed()
            return
        mode, grouped = self._mode()
        state = self.state
        album_filter = state.filter
        if album_filter in FACT_FILTERS and not facts.facts_available:
            # A filter of the cover facts, remembered while they existed: Needs attention.
            album_filter = "needs_attention"
        for_edition = album_filter == INCOMPLETE_FILTER
        known = self._completeness or {}

        def selected_albums(one_track: str) -> AlbumRows:
            entries = selection.select_rows(
                album_filter="all" if for_edition else album_filter,
                sort=state.sort,
                descending=state.descending,
                text_filter=self.text,
                one_track=one_track,
            )
            if not for_edition:
                return entries
            return entries.filter_keys(lambda key: key in known and bool(known[key].missing))

        rows = selected_albums(mode)
        if grouped:
            singles = len(selected_albums("singles"))
            if singles:
                rows = rows.prepend(singles_entry(singles))
        counts = selection.counts(text_filter=self.text, one_track=mode if not grouped else "show")
        view.model.set_rows(rows, selection.states)
        view.set_counts(counts, facts_available=facts.facts_available, facts_loaded=facts.loaded)
        view.set_filter_choice(album_filter)
        singles_count = selection.one_track_count(text_filter=self.text)
        view.set_singles(
            words.LIBRARY_ALBUM_SINGLES_COUNT(
                albums=words.LIBRARY_ALBUM_SINGLE_COUNT(n=singles_count)
            )
            if self.in_singles
            else None
        )
        shown = len(rows) - (1 if rows and rows[0].key == SINGLES_KEY else 0)
        view.set_count_line(self._count_line(shown, album_filter))
        index = self.index
        if index is not None and not index.albums:
            view.set_empty(
                "no_albums",
                title=words.LIBRARY_ALBUM_EMPTY(),
                body=words.LIBRARY_ALBUM_EMPTY_HINT(),
                button=words.LIBRARY_ALBUM_SCAN(),
            )
        elif for_edition and self._completeness is None:
            view.set_count_line(
                words.LIBRARY_ALBUM_CACHE_FAILED()
                if self._completeness_failed
                else words.LIBRARY_ALBUM_READ_CACHE()
            )
            view.set_empty(None)
        elif not rows:
            label = album_filter_label(album_filter, lower=True)
            view.set_empty(
                "filtered",
                title=(
                    words.LIBRARY_ALBUM_NO_FILTERED(filter=label)
                    if label and album_filter != "all"
                    else words.LIBRARY_ALBUM_NO_MATCH()
                ),
                body=words.LIBRARY_ALBUM_MATCH_HINT(),
                button=words.LIBRARY_ALBUM_MATCH_ALL(),
            )
        else:
            view.set_empty(None)
        view.set_facts_offer(
            bool(index is not None and index.albums)
            and facts.loaded
            and not facts.facts_available
            and not state.facts_offer_dismissed
        )
        self._restore(selected, current)
        self._selection_changed()
        self._current_changed()
        self.last_render_seconds = time.perf_counter() - started

    def _count_line(self, shown: int, album_filter: str) -> str:
        index = self.index
        if index is None:
            return words.LIBRARY_ALBUM_LOADING()
        total = len(index.albums)
        # 0.9.10: a list with less than all albums says so first, then what makes it shorter.
        if album_filter != "all" or self.text or self.in_singles:
            parts = [words.LIBRARY_ALBUM_SHOWN(shown=shown, n=total)]
        else:
            parts = [words.HOME_ALBUM_COUNT(n=shown)]
        if album_filter != "all":
            parts.append(album_filter_label(album_filter))
        if index.tracks_without_album:
            parts.append(words.LIBRARY_ALBUM_TAG_MISSING(n=index.tracks_without_album))
        coverage = self.facts.coverage
        if self.facts.facts_available:
            parts.append(
                words.LIBRARY_ALBUM_FACTS_COUNT(
                    coverage=words.LIBRARY_ALBUM_COMPLETE_COUNT(
                        present=coverage.tracks_with_facts, n=coverage.tracks_in_scope
                    )
                )
            )
        if coverage.tracks_stale:
            # 0.8.15: stale facts, counted apart (Read cover facts reads them again).
            parts.append(words.LIBRARY_ALBUM_STALE(n=coverage.tracks_stale))
        return " · ".join(parts)

    def _why(self, entry: AlbumEntry) -> str:
        selection = self.selection
        if selection is None or entry.key == SINGLES_KEY:
            return ""
        states = selection.states.get(entry.key)
        return "" if states is None else _album_explanation(entry, states, self.rules, self.facts)

    # -- the user's choices --------------------------------------------------------------------

    def apply_saved_filter(self, saved: AlbumViewLayout) -> None:
        if saved.album_filter in FACT_FILTERS and not self.facts.facts_available:
            raise ValueError("Read the cover facts before reopening this Albums view.")
        self.in_singles = False
        self._update_state(
            filter=saved.album_filter,
            sort=saved.sort,
            descending=saved.descending,
            one_track=saved.one_track,
        )
        self._set_sort_choice(saved.sort, saved.descending)
        self.view.set_one_track_choice(saved.one_track)
        self.view.set_filter_choice(saved.album_filter)
        with QSignalBlocker(self.view.search_box):
            self.view.search_box.setText(saved.text)
        self.set_text(saved.text)
        if saved.album_filter == INCOMPLETE_FILTER:
            self._start_completeness()

    def set_filter(self, album_filter: str, *, from_result: bool = False) -> None:
        if from_result:
            # The link counts the whole library, independently of a previous Albums search or
            # of hidden one-track albums (0.9.11: whatever the filter). A filter of the cover
            # facts is kept through their background read.
            self.typing_timer.stop()
            self.text = self._typed = ""
            with QSignalBlocker(self.view.search_box):
                self.view.search_box.clear()
            self.in_singles = False
            one_track = self.state.one_track
            if one_track == "hide" or (album_filter == "small_cover" and one_track != "show"):
                self._update_state(one_track="show")
                self.view.set_one_track_choice("show")
        elif album_filter in FACT_FILTERS and not self.facts.facts_available:
            self.view.set_filter_choice(self.state.filter)
            return
        if album_filter != self.state.filter:
            self._update_state(filter=album_filter)
        self._render()
        if album_filter == INCOMPLETE_FILTER:
            self._start_completeness()

    def _typing_paused(self) -> None:
        self.set_text(self._typed)

    def _text_typed(self, text: str) -> None:
        if not self.host.save_in_background():
            self.set_text(text)  # tests and embedders: at once, as before
            return
        self._typed = text
        self.typing_timer.start()

    def set_text(self, text: str) -> None:
        self.typing_timer.stop()
        self.text = text
        self._render()

    def set_sort(self, sort: str, descending: bool) -> None:
        self.state = replace(self.state, sort=sort, descending=descending)
        self._set_sort_choice(sort, descending)
        self._render()

    def _set_sort_choice(self, sort: str, descending: bool) -> None:
        self.view.set_sort_choice(sort, descending)
        if self._list_layout is not None:
            self._list_layout.remember_current_sort()

    def set_one_track(self, one_track: str) -> None:
        self.in_singles = False
        self._update_state(one_track=one_track)
        self._render()

    def set_layout(self, layout: str) -> None:
        self._update_state(layout=layout)
        self.view.set_layout_choice(layout)
        self._render()
        if layout == "list":
            self._start_completeness()

    def set_tile_size(self, size: str) -> None:
        self._update_state(tile_size=size)
        self.view.apply_tile_size(size)

    def _details_toggled(self, shown: bool) -> None:
        self._update_state(details=shown)
        if shown:
            self._current_changed()
            self._start_completeness()

    def enter_singles(self) -> None:
        self.in_singles = True
        self._render()

    def leave_singles(self) -> None:
        self.in_singles = False
        self._render()

    def _facts_offer(self, choice: str) -> None:
        if choice == "read":
            self.host.read_cover_facts()
        elif choice == "dismiss":
            self._update_state(facts_offer_dismissed=True)
            self.view.set_facts_offer(False)

    # -- selection and details -----------------------------------------------------------------

    def selected_entries(self) -> list[AlbumEntry]:
        selection_model = self.view.grid.selectionModel()
        from beatneat.ui.table_widgets import selected_rows

        rows = selected_rows(selection_model)
        entries = []
        for row in rows:
            entry = self.view.model.entry(row)
            if entry is not None and entry.key != SINGLES_KEY:
                entries.append(entry)
        return entries

    def selected_keys(self) -> list[str]:
        return [entry.key for entry in self.selected_entries()]

    def _current_key(self) -> str | None:
        index = self.view.grid.selectionModel().currentIndex()
        entry = self.view.model.entry(index.row()) if index.isValid() else None
        return None if entry is None else entry.key

    def _restore(self, selected: set[str], current: str | None) -> None:
        model = self.view.model
        selection_model = self.view.grid.selectionModel()

        chosen = QItemSelection()
        for key in selected:
            row = model.row_of(key)
            if row >= 0:
                chosen.select(model.index(row, 0), model.index(row, model.columnCount() - 1))
        if not chosen.isEmpty():
            selection_model.select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if current is not None and model.row_of(current) >= 0:
            index = model.index(model.row_of(current), 0)
            selection_model.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.view.current_view().scrollTo(index)

    def select_album(self, key: str) -> bool:
        """Select one album (tests, and Home's or another workspace's link)."""

        model = self.view.model
        row = model.row_of(key)
        selection_model = self.view.grid.selectionModel()
        if row < 0:
            return False

        index = model.index(row, 0)
        selection_model.setCurrentIndex(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        return True

    def reveal_path(self, path: Path) -> bool:
        """Select the album that holds this track (0.8.21: the right-click menus' Show in
        Albums), now or once the albums are read. The filter, the words and the one-track choice
        give way when they hide it. ``False`` when the track is not in the Library."""

        with self.host.session_factory()() as session:
            found = _record_ids_for_paths(session, [str(path)])
        if not found:
            return False
        self._reveal_record = next(iter(found.values()))
        self._reveal_pending()
        return True

    def _reveal_pending(self) -> None:
        record = self._reveal_record
        if record is None or self.index is None or self._closed:
            return
        self._reveal_record = None
        entry = next((album for album in self.index.albums if record in album.record_ids), None)
        if entry is None:
            self.view.set_count_line(words.LIBRARY_ALBUM_NOT_FOUND())
            return
        if self.in_singles:
            self.leave_singles()
        if self.view.model.row_of(entry.key) < 0:
            self.text = ""
            self.view.search_box.clear()
            if self.state.one_track != "show" and entry.tracks == 1:
                self.set_one_track("show")
                self.view.set_one_track_choice("show")
            self.set_filter("all")
        if self.select_album(entry.key):
            row = self.view.model.row_of(entry.key)
            self.view.current_view().scrollTo(self.view.model.index(row, 0))

    def _selection_changed(self) -> None:
        entries = self.selected_entries()
        count = len(entries)
        tracks = sum(entry.tracks for entry in entries)
        view = self.view
        view.set_selection_summary(count, tracks)
        none = words.LIBRARY_ALBUM_FIRST()
        one = words.LIBRARY_ALBUM_ONE_STANDIN()
        view.set_action_state("research", count > 0, none)
        mixed = [entry for entry in entries if self._mixed(entry)]
        view.main_cover_button.setText(words.LIBRARY_ALBUM_MAIN())
        view.main_cover_button.setAccessibleName(words.LIBRARY_ALBUM_MAIN())
        flow = self.main_covers
        if flow is None:
            view.set_action_state("main_cover", False, words.LIBRARY_ALBUM_UNAVAILABLE())
        elif flow.busy:
            view.set_action_state("main_cover", False, words.LIBRARY_ALBUM_WAIT_WRITES())
        elif self.host.media_blocker() is not None:
            view.set_action_state("main_cover", False, str(self.host.media_blocker()))
        else:
            view.set_action_state(
                "main_cover",
                bool(mixed),
                none if count == 0 else words.LIBRARY_ALBUM_NONE_MIXED() if not mixed else "",
            )
        view.set_action_state("choose_cover", count > 0, none if count == 0 else "")
        view.set_action_state("stand_in", count == 1, none if count == 0 else one)
        view.set_action_state(
            "folder_posters", count == 1, none if count == 0 else words.LIBRARY_ALBUM_JUST_ONE()
        )
        view.set_action_state(
            "play", count == 1, none if count == 0 else words.LIBRARY_ALBUM_JUST_ONE()
        )
        too_many = words.LIBRARY_ALBUM_SELECTION_LIMIT(max=MAX_SHOWN_TRACKS)
        for name in ("identify", "show_tracks"):
            view.set_action_state(name, count > 0, none)
        view.set_action_state(
            "sync_plex", count > 0 and tracks <= MAX_SHOWN_TRACKS, none if count == 0 else too_many
        )
        view.set_action_state("deep_research", count > 0, none)
        view.set_action_state(
            "show_in_review",
            any(self._in_review(entry) for entry in entries),
            none if count == 0 else words.LIBRARY_ALBUM_NO_REVIEW(),
        )
        blocker = self.host.media_blocker()
        if count == 0:
            view.set_action_state("recycle", False, none)
        elif blocker is not None:
            view.set_action_state("recycle", False, blocker)
        else:
            view.set_action_state("recycle", True)
        view.set_action_state("clear_selection", count > 0)
        # Ctrl-click and Clear selection can leave the keyboard current index unchanged.
        self._current_changed()

    def _mixed(self, entry: AlbumEntry) -> bool:
        selection = self.selection
        states = None if selection is None else selection.states.get(entry.key)
        return bool(states is not None and states.mixed_covers)

    def _in_review(self, entry: AlbumEntry) -> int:
        selection = self.selection
        states = None if selection is None else selection.states.get(entry.key)
        return 0 if states is None else states.in_review

    def _forget_details(self) -> None:
        self.details_runner.discard()
        self._details_key = None
        self._details_plan = None

    def _current_changed(self) -> None:
        view = self.view
        show_details = view.details.isVisible() or view.details_toggle.isChecked()
        entry = self._details_entry()
        selection = self.selection
        if entry is None or selection is None:
            self._details_key = None
            view.details.show_empty()
            view.show_album_tracks(None)
            return
        states = selection.states.get(entry.key)
        if states is None:
            view.details.show_empty()
            view.show_album_tracks(None)
            return
        if show_details:
            shown = details_facts(
                entry, states, self.facts, self.rules, self.thumbnails.meta(entry)
            )
            plan = self._details_plan
            if plan is not None and plan[0] == entry.key:
                shown = main_cover_facts(shown, plan[1])
            view.details.show_facts(shown)
            view.details.set_completeness(
                (self._completeness or {}).get(entry.key),
                loaded=self._completeness is not None or self._completeness_failed,
            )
            view.details.set_cover(self.thumbnails.pixmap(entry), empty=entry.with_cover == 0)
        if self._details_key != entry.key:
            loading = (words.LIBRARY_ALBUM_TRACKS_LOADING(),)
            view.details.set_tracks(loading)
            view.show_album_tracks(entry, loading)
            if self.details_runner.busy:
                # The read running is for another album: ignore it and read this one after.
                self.details_runner.discard()
                self._details_pending = True
                return
            self._details_key = entry.key
            self._details_plan = None
            factory = self.host.session_factory()
            records = entry.record_ids[:DETAIL_TRACK_LINES]
            key = entry.key
            rules = self._main_cover_rules() if states.mixed_covers else None

            def read(_progress: Progress) -> object:
                tracks = album_tracks(factory, records)
                if rules is None:
                    return key, tracks
                plan = mixed_covers.plan_mixed_covers(factory, rules, [key])
                return (
                    key,
                    tracks,
                    (plan.albums[0] if plan.albums else None),
                    mixed_pictures(tracks),
                )

            self.details_runner.start("tracks", read)

    def _details_idle(self, busy: bool) -> None:
        if not busy and self._details_pending and not self._closed:
            self._details_pending = False
            self._details_key = None
            self._current_changed()

    def _details_entry(self) -> AlbumEntry | None:
        model = self.view.model
        selection = self.view.grid.selectionModel()
        index = selection.currentIndex()
        entry = (
            model.entry(index.row()) if index.isValid() and selection.isSelected(index) else None
        )
        if entry is None or entry.key == SINGLES_KEY:
            selected = self.selected_entries()
            return selected[0] if selected else None
        return entry

    def _main_cover_rules(self) -> mixed_covers.MixedCoverRules:
        return mixed_covers.MixedCoverRules.from_settings(self.host.settings())

    def _on_details_read(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or len(result) not in {2, 3, 4}:
            return
        key, tracks = result[0], result[1]
        if len(result) >= 3:
            self._details_plan = (str(key), result[2])
        entry = self._details_entry()
        if entry is None or entry.key != key:
            # The selection moved while the tracks were read: read the new album's.
            self._details_key = None
            self._current_changed()
            return
        images = result[3] if len(result) == 4 else ()
        counts = Counter(digest for digest, image in images if image is not None).most_common()
        frequent = ""
        if (
            len(tracks) == entry.tracks
            and len(counts) > 1
            and counts[0][1] > counts[1][1]
            and sum(n for _, n in counts) == entry.with_cover
        ):
            frequent = counts[0][0]
        pictures: list[QPixmap | None] = []
        lines = []
        for number, track in enumerate(tracks, start=1):
            cover = (
                words.LIBRARY_ALBUM_HAS_COVER()
                if track.artwork_count
                else words.LIBRARY_ALBUM_MISSING_COVER()
            )
            if images:
                digest, image = images[number - 1]
                pixmap = QPixmap.fromImage(image) if image is not None else None
                if pixmap is not None:
                    pixmap.setDevicePixelRatio(2)
                elif track.artwork_count:
                    cover = words.COVER_CARDS_NOT_CHECKED()
                pictures.append(pixmap)
                if digest and digest == frequent:
                    cover = words.COVER_FREQUENT()
            lines.append(f"{number}. {track.title or Path(track.path).name} · {cover}")
        if entry.tracks > len(tracks):
            lines.append(words.LIBRARY_ALBUM_MORE_TRACKS(n=entry.tracks - len(tracks)))
        shown = lines or [words.LIBRARY_ALBUM_NO_TRACKS()]
        self.view.details.set_tracks(shown, pictures)
        self.view.show_album_tracks(entry, shown, pictures)
        plan = self._details_plan
        if plan is not None and plan[0] == key:
            panel = self.view.details
            if (
                frequent
                and plan[1] is not None
                and plan[1].offered
                and plan[1].main is not None
                and plan[1].main.picture.sha256 == frequent
                and self.selected_entries() == [entry]
            ):
                self.view.main_cover_button.setText(words.COVER_USE_MAIN())
                self.view.main_cover_button.setAccessibleName(words.COVER_USE_MAIN())
            facts = main_cover_facts(replace(_EMPTY_DETAILS, main_cover="reading"), plan[1])
            panel.set_main_cover(facts.main_cover, facts.main_cover_tracks, facts.main_cover_reason)

    def _thumbnail_ready(self, key: str) -> None:
        self.view.model.thumbnail_ready(key)
        if self._details_key == key:
            entry = self._details_entry()
            if entry is not None and entry.key == key:
                self._current_changed()

    def _open_full_cover(self) -> None:
        entry = self._details_entry()
        if entry is None or entry.cover_record_id is None:
            return
        factory = self.host.session_factory()
        tracks = album_tracks(factory, [entry.cover_record_id])
        if not tracks:
            return
        try:
            cover = read_media_embedded_front_cover(tracks[0].path)
        except Exception:
            cover = None
        # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
        pixmap = QPixmap() if cover is None else QPixmap.fromImage(decode_image(cover.data))
        if pixmap.isNull():
            return
        self.host.show_artwork(pixmap, f"{entry.title} · {entry.owner}".strip(" ·"))

    # -- actions -------------------------------------------------------------------------------

    def read_paths(
        self,
        entries: Sequence[AlbumEntry],
        action: str,
        copy: Callable[[str, int], None] | None = None,
        *,
        opened: Callable[[tuple[Path, ...]], None] | None = None,
    ) -> None:
        """Resolve the original selection away from the window. Never send a partial set."""
        if self._closed or self.path_runner.busy:
            return
        factory = self.host.session_factory()
        chosen = tuple(entries)
        started = monotonic()
        runner = self.path_runner

        def read(progress: Progress) -> object:
            records = [record for entry in chosen for record in entry.record_ids]
            if action in {"play", "folder_posters", "open_folder"}:
                records = records[:1]
            elif len(records) != sum(entry.tracks for entry in chosen):
                raise ValueError(messages_albums.SELECTION_CHANGED())
            names: list[str] = []
            selected: list[Path] = []
            model = InventoryRecordModel
            with full_collections_paused(large_selection=len(records) > 900), factory() as session:
                for first in range(0, len(records), 900):
                    chunk = records[first : first + 900]
                    paths = dict(
                        session.execute(select(model.id, model.path).where(model.id.in_(chunk)))
                        .tuples()
                        .all()
                    )
                    if any(key not in paths for key in chunk):
                        raise ValueError(messages_albums.SELECTION_CHANGED())
                    if copy is not None:
                        names.extend(paths[key] for key in chunk)
                    else:
                        selected.extend(Path(paths[key]) for key in chunk)
                    progress(first + len(chunk), len(records), "")
                    pause_for_gui()
            if copy is not None:
                return ("\n".join(names), len(names))
            return tuple(selected)

        def update(_phase: str, done: int, total: int, _label: str) -> None:
            if not self._closed:
                eta = (monotonic() - started) * (total - done) / done if done else None
                self.view.set_reading(
                    " · ".join(
                        (
                            messages_albums.READING_SELECTION(),
                            progress_text(done, total),
                            time_left_text(eta),
                        )
                    )
                )

        def clear() -> None:
            runner.progress.disconnect(update)
            runner.succeeded.disconnect(finish)
            runner.failed.disconnect(failed)
            if not self._closed:
                self.view.set_reading("")

        def failed(_phase: str, message: str) -> None:
            clear()
            if not self._closed:
                self.view.set_count_line(words.LIBRARY_ALBUM_READ_FAILED())
                self.view.count_line.setToolTip(message)

        def finish(_phase: str, result: Any) -> None:
            clear()
            if self._closed or not result:
                return
            if opened is not None:
                opened(result)
            elif copy is not None:
                copy(*result)
            elif action in {"identify", "show_tracks"}:
                getattr(self.host, action)(result, self._label(chosen))
            elif action == "play":
                self.host.play(result[0])
            elif action == "folder_posters":
                self.host.folder_posters(result[0].parent)
            elif action in {
                "research",
                "deep_research",
                "show_in_review",
                "sync_plex",
                "recycle",
            } and (action != "recycle" or self.host.media_blocker() is None):
                getattr(self.host, action)(result)

        runner.progress.connect(update)
        runner.succeeded.connect(finish)
        runner.failed.connect(failed)
        self.view.set_reading(messages_albums.READING_SELECTION())
        runner.start(action, read)

    @staticmethod
    def _label(entries: Sequence[AlbumEntry]) -> str:
        if len(entries) == 1:
            entry = entries[0]
            return " · ".join(value for value in (entry.title, entry.owner) if value)
        return plural(len(entries), "album")

    def act(self, action: str) -> None:
        """One action of the selection bar or the details panel, through the window's flows."""

        if self._closed:
            return
        if action == "why_split":
            entry = self._details_entry()
            self.host.why_split(entry.title if entry and entry.key != SINGLES_KEY else "")
            return
        if action == "copy_completeness":
            entry = self._details_entry()
            if entry is not None and (report := (self._completeness or {}).get(entry.key)):
                data = {"album": entry.title, "album_artist": entry.owner, **report.document()}
                QGuiApplication.clipboard().setText(completeness_csv([data]))
            return
        if action == "activate":
            entry = self._activated_entry()
            if entry is not None and entry.key == SINGLES_KEY:
                self.enter_singles()
            elif entry is not None:
                self.view.set_details_visible(True)
                self._update_state(details=True)
                self._current_changed()
            return
        if action == "clear_selection":
            self.view.current_view().clearSelection()
            return
        entries = self.selected_entries()
        if not entries:
            entry = self._details_entry()
            entries = [entry] if entry is not None else []
        if not entries:
            return
        if action in {"main_cover", "main_cover_album"}:
            # The details panel's button is for its album; the selection bar's for every
            # selected Mixed covers album.
            if action == "main_cover_album":
                current = self._details_entry()
                entries = [current] if current is not None else []
            keys = [entry.key for entry in entries if self._mixed(entry)]
            if self.main_covers is not None and keys and self.host.media_blocker() is None:
                self.main_covers.start(keys)
            return
        if action in {"choose_cover", "stand_in"}:
            if action == "stand_in":
                entries = entries[:1]
            ids = tuple(record for entry in entries for record in entry.record_ids)
            records_by_album = {entry.key: frozenset(entry.record_ids) for entry in entries}

            def written(changed: frozenset[int]) -> None:
                for key, records in records_by_album.items():
                    if changed & records:
                        self._cover_written(key)

            self.host.choose_cover(ids, action == "stand_in", written)
        elif action in {
            "research",
            "deep_research",
            "show_in_review",
            "show_tracks",
            "identify",
            "sync_plex",
            "play",
            "folder_posters",
        }:
            self.read_paths(entries, action)
        elif action == "add_to_musicbrainz":
            # The details panel's album (the More menu is the panel's), one at a time.
            current = self._details_entry() or (entries[0] if len(entries) == 1 else None)
            if current is not None and current.key != SINGLES_KEY:
                self.host.add_to_musicbrainz(current.key)
        elif action == "recycle":
            tracks = sum(entry.tracks for entry in entries)
            if tracks and self.host.media_blocker() is None:
                self.read_paths(entries, "recycle")

    def _activated_entry(self) -> AlbumEntry | None:
        index = self.view.current_view().currentIndex()
        entry = index.data(ALBUM_ROLE) if index.isValid() else None
        return entry if isinstance(entry, AlbumEntry) else None

    def _main_covers_written(self, keys: object) -> None:
        """Use the album's main cover wrote these albums: Applied until the window closes."""

        if self._closed or not isinstance(keys, tuple):
            return
        self.applied.update(str(key) for key in keys)
        self.thumbnails.forget({str(key) for key in keys})
        self._details_plan = None
        self._details_key = None
        self._stale = True
        if self.view.isVisible():
            self.refresh()
        else:
            self._rebuild()

    @property
    def writing(self) -> bool:
        """Use the album's main cover writes now (the cover facts read waits for it)."""

        return self.main_covers is not None and self.main_covers.writing

    def _cover_written(self, key: str) -> None:
        """A cover was written to the album from this view: Applied until the window closes."""

        if self._closed:
            return
        self.applied.add(key)
        self.thumbnails.forget({key})
        self._stale = True
        if self.view.isVisible():
            self.refresh()
        else:
            self._rebuild()

    # -- the window closes -----------------------------------------------------------------------

    def shutdown(self) -> None:
        """The window is closing: stop the timers and ignore every read still running."""

        self._closed = True
        self._wanted = False
        self._facts_wanted = False
        self.refresh_timer.stop()
        self.runner.discard()
        self.details_runner.discard()
        self.path_runner.discard()
        self.thumbnails.shutdown()
        if self.main_covers is not None:
            self.main_covers.shutdown()
        # The model no longer calls back into the controller (its thumbnails, its Why text):
        # the window's wrappers form no cycle through them once it is gone.
        model = self.view.model
        if shiboken6.isValid(model):
            model._thumbnail = _no_thumbnail
            model._why = _no_why

    @property
    def timers(self) -> tuple[QTimer, ...]:
        return (self.refresh_timer, self.typing_timer, *self.thumbnails.timers)


__all__ = [
    "MAX_SHOWN_TRACKS",
    "THUMBNAIL_FOLDER",
    "THUMBNAIL_SIDE",
    "AlbumThumbnails",
    "AlbumsController",
    "AlbumsHost",
    "CoverMeta",
    "ThumbnailResult",
    "details_facts",
    "home_counts",
    "home_line",
    "read_thumbnails",
    "scaled_cover",
    "singles_entry",
    "thumbnail_token",
]
