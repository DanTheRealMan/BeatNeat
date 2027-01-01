"""Use the album's main cover (0.8.17): ``library.albums.mixed_covers.plan`` /
``.preview`` / ``.execute``.

The Albums view flags *Mixed covers*: an album whose tracks carry more than one picture. The fix
writes the album's main cover to its odd tracks, after the user pre-reviews it, through the
**existing artwork transaction** (``AutomationService._execute_confirmed_artwork_plan``: the
artwork-only authorization, the execution snapshot, a verified backup per file, the staged and
verified copy, the artwork journal, the projection, Undo with ``artwork.undo``). There is no new
write path.

* **plan** (read-only, the database only): ``application/mixed_covers.plan_mixed_covers`` for
  the named albums, or every Mixed covers album: the main cover (its size, how many tracks carry
  it, from which folders, the file its largest rendition comes from), each odd track (why it is
  odd, whether its current cover is a reviewed, kept, waiting or stand-in cover, which are
  unchecked) and the albums left out with why.
* **preview** (reads files, writes nothing): plans the named albums, then reads what the write
  will use. The main cover's bytes are read from the album's own file with the cover facts' reader
  and must still have the SHA-256 the facts chose; that file and each odd track must still have
  the size and modification time the inventory holds (a track changed on disk is left out, and
  so is an album whose main cover's file changed). With ``mixed_covers_compilations`` ``leave``
  it also reads every track's compilation flag: an album most of whose tracks carry it is left
  out (``compilation_flag``). It answers the plan with a ``confirmation_id`` that binds every
  album's main cover (file, size, time, SHA-256), every offered track (record, path, size, time,
  checked or not), the rules and the write settings; it is held for 15 minutes and used once.
  The id is the hash of that binding alone, so another process (a one-shot ``automation call``)
  can rebuild it: an execute that names the preview's ``keys`` previews them again and accepts
  only an identical binding (any change since, a written track included, refuses it).
* **Ties** (0.8.19; ``mixed_covers_ties`` ``ask``): a tied album comes back
  ``needs_choice`` with its candidates (each candidate's main cover and the odd tracks it would be
  written to) and is not bound. ``choices`` (album key -> the SHA-256 of the picked candidate's
  picture) makes the preview treat that candidate as the album's main cover, checked on disk and
  bound like any other; the confirmation id binds the choice. There is never an automatic
  tie-break.
* **execute** (writes media): the preview's ``confirmation_id`` and the ``record_ids`` to write
  (default: the tracks offered checked; never one the preview did not offer). Per album, the main
  cover's file is read again and must still hold the bound bytes, and every chosen track must
  still be as previewed (otherwise that album is refused, nothing of it written). The cover is
  then written by one artwork transaction per track (per album and container, so a cover a
  container does not take as it is is converted as ``artwork.embed`` converts it). Activity
  folds the transactions of one execute into one row (``choices``, when given, must be the
  preview's: a pick changed since refuses the confirmation); Plex is synchronized once, for every
  written file, unless ``synchronize_plex`` is false; the cover facts of the written files are
  read again afterwards (``cover_facts_at_write``). The result names every ``operation_id``
  (``undo`` names only writes confirmed with retained backups).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.application.album_artwork_cohort import AlbumArtworkCohort
from beatneat.application.album_index import AlbumTrack, album_tracks, read_album_index
from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.backup_policy import backup_confirmation
from beatneat.application.cover_fact_reader import read_front_picture
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mixed_covers import (
    AlbumCoverPlan,
    MixedCoverRules,
    plan_mixed_covers,
)
from beatneat.application.mutation_plan import keep_artist_list_version
from beatneat.application.plex_poster_state import image_size
from beatneat.audio.formats import media_format_for_path
from beatneat.audio.media import read_media_compilation_flag
from beatneat.automation.serialization import document
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.local_artwork import embedded_artwork_url

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PLAN: Final = "library.albums.mixed_covers.plan"
PREVIEW: Final = "library.albums.mixed_covers.preview"
EXECUTE: Final = "library.albums.mixed_covers.execute"
MAX_PAGE: Final = 500
COVER_WRITE_SIZE: Final = 500
PREVIEW_SECONDS: Final = 15 * 60
MAX_HELD_PREVIEWS: Final = 16
PLAN_STATUSES: Final = ("all", "offered", "needs_choice", "skipped")
PROVIDER_NAME: Final = "The album's main cover"
CONTEXT_PREFIX: Final = "album-main-cover:"
# Why the preview leaves an album out beyond the plan's reasons.
PREVIEW_SKIPS: Final[dict[str, str]] = {
    "compilation_flag": (
        "Most of its tracks carry the compilation flag: each track keeps its own original cover. "
        "Settings > Covers and art > Albums view: compilation albums can include them."
    ),
    "source_changed": (
        "The file that holds its main cover changed since it was scanned or its cover facts were "
        "read; scan it again (or Read cover facts) before using its cover."
    ),
    "source_unreadable": "The file that holds its main cover cannot be read now.",
    "nothing_current": "Every odd track changed on disk since it was scanned; scan them again.",
}

type Progress = Callable[[int, int, str], None]


@dataclass(frozen=True, slots=True)
class _HeldTrack:
    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    checked: bool


@dataclass(frozen=True, slots=True)
class _HeldAlbum:
    key: str
    title: str
    owner: str
    sha256: str
    source: str
    source_size: int
    source_mtime_ns: int
    width: int
    height: int
    tracks: tuple[_HeldTrack, ...]
    # 0.8.19: the picture picked for a tied album (its SHA-256), else None.
    choice: str | None = None

    @property
    def release_id(self) -> str:
        return "album:" + hashlib.sha256(self.key.encode()).hexdigest()

    @property
    def selection_reason(self) -> str:
        return "manual" if self.choice else "ranked"

    def binding(self) -> dict[str, Any]:
        bound: dict[str, Any] = {} if self.choice is None else {"choice": self.choice}
        return {
            **bound,
            "key": self.key,
            "selection_reason": self.selection_reason,
            "release_id": self.release_id,
            "sha256": self.sha256,
            "source": self.source,
            "source_size": self.source_size,
            "source_mtime_ns": self.source_mtime_ns,
            "tracks": [
                [
                    track.record_id,
                    track.path,
                    track.size_bytes,
                    track.modified_time_ns,
                    track.checked,
                ]
                for track in self.tracks
            ],
        }


@dataclass(frozen=True, slots=True)
class _HeldPreview:
    write_id: str
    expires_at: float
    albums: tuple[_HeldAlbum, ...]
    settings: Mapping[str, Any]
    backup_retained: bool

    @property
    def confirmation_id(self) -> str:
        return backup_confirmation(self.write_id, self.backup_retained)

    @property
    def choices(self) -> dict[str, str]:
        """The picks it binds: album key -> SHA-256."""

        return {album.key: album.choice for album in self.albums if album.choice is not None}


class _Held:
    """The previews of one service, each used once and kept for ``PREVIEW_SECONDS``."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.previews: dict[str, _HeldPreview] = {}

    def put(self, preview: _HeldPreview) -> None:
        now = time.monotonic()
        with self.lock:
            for key in [key for key, value in self.previews.items() if value.expires_at <= now]:
                del self.previews[key]
            self.previews[preview.confirmation_id] = preview
            while len(self.previews) > MAX_HELD_PREVIEWS:
                oldest = min(self.previews, key=lambda key: self.previews[key].expires_at)
                del self.previews[oldest]

    def take(self, confirmation_id: str) -> _HeldPreview | None:
        now = time.monotonic()
        with self.lock:
            preview = self.previews.pop(confirmation_id, None)
        if preview is None or preview.expires_at <= now:
            return None
        return preview


_HELD_LOCK: Final = threading.Lock()


def _held(service: AutomationService) -> _Held:
    with _HELD_LOCK:
        found = getattr(service, "_mixed_covers_held", None)
        if not isinstance(found, _Held):
            found = _Held()
            service._mixed_covers_held = found
        return found


def _identity(path: str) -> tuple[int, int] | None:
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return int(stat.st_size), int(stat.st_mtime_ns)


def _keys_argument(keys: object, *, required: bool) -> list[str] | None:
    if keys is None:
        if required:
            raise ValueError("Choose at least one album.")
        return None
    if isinstance(keys, str) or not isinstance(keys, Sequence):
        raise ValueError("keys is a list of album keys.")
    values = [str(key) for key in keys if isinstance(key, str) and key]
    if len(values) != len(keys) or not values:
        raise ValueError("Choose at least one album.")
    return list(dict.fromkeys(values))


def _choices_argument(choices: object, keys: Sequence[str] | None = None) -> dict[str, str]:
    """0.8.19: album key -> the SHA-256 of the picture picked for it (64 hex digits).
    With ``keys``, every chosen album must be one of them."""

    if choices is None:
        return {}
    if not isinstance(choices, Mapping):
        raise ValueError("choices maps album keys to the SHA-256 of the picture picked for each.")
    found: dict[str, str] = {}
    for key, value in choices.items():
        digest = str(value).strip().lower() if isinstance(value, str) else ""
        if (
            not isinstance(key, str)
            or not key
            or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            raise ValueError(
                "choices maps album keys to the SHA-256 (64 hex digits) of a tied picture."
            )
        found[key] = digest
    if keys is not None:
        outside = sorted(set(found) - set(keys))
        if outside:
            raise ValueError("choices names an album that is not among the keys previewed.")
    return found


def _write_settings(settings: Any) -> dict[str, Any]:
    return {
        "artwork_selection": settings.artwork_selection,
        "artwork_replacement": settings.artwork_replacement,
        "artwork_scope": settings.artwork_scope,
        "embed_artwork": bool(getattr(settings, "embed_artwork", False)),
        "backup_directory": str(getattr(settings, "backup_directory", "") or ""),
        "artwork_max_dimension": int(getattr(settings, "artwork_max_dimension", 0) or 0),
        **(
            {"fill_missing_song_artists": True}
            if getattr(settings, "fill_missing_song_artists", False)
            else {}
        ),
    }


def _require_write_settings(settings: Any) -> None:
    if not settings.embed_artwork:
        raise ValueError(
            "Enable artwork embedding in Settings > Covers and art > Writing covers first."
        )
    if not settings.backup_directory:
        raise ValueError(
            "Choose a backup directory in Settings > Backups and recovery > Backups and Undo first."
        )


def _compilation_flags(
    tracks: Iterable[AlbumTrack], reader: Callable[[Path], bool | None]
) -> tuple[int, int]:
    """(tracks carrying the compilation flag, tracks whose flag read)."""

    flagged = read = 0
    for track in tracks:
        try:
            flag = reader(Path(track.path))
        except (OSError, ValueError):
            flag = None
        if flag is None:
            continue
        read += 1
        flagged += int(bool(flag))
    return flagged, read


class MixedCoversOperations:
    """The three operations over one service (see the module)."""

    def __init__(
        self,
        service: AutomationService,
        *,
        flag_reader: Callable[[Path], bool | None] = read_media_compilation_flag,
    ) -> None:
        self._service = service
        self._flag_reader = flag_reader

    def _rules(self) -> MixedCoverRules:
        return MixedCoverRules.from_settings(self._service._settings())

    # -- plan ------------------------------------------------------------------------------------

    def plan(
        self,
        *,
        keys: Sequence[str] | None = None,
        status: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``library.albums.mixed_covers.plan`` (see the module)."""

        wanted = _keys_argument(keys, required=False)
        if status not in PLAN_STATUSES:
            raise ValueError(f"status is one of: {', '.join(PLAN_STATUSES)}.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_PAGE:
            raise ValueError(f"limit must be from 1 to {MAX_PAGE}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset must not be negative.")
        rules = self._rules()
        plan = plan_mixed_covers(self._service.session_factory, rules, wanted)
        chosen = [album for album in plan.albums if status in ("all", album.status)]
        page = chosen[int(offset) : int(offset) + int(limit)]
        return {
            "albums": [album.document() for album in page],
            "count": len(page),
            "total": len(chosen),
            "limit": int(limit),
            "offset": int(offset),
            "status": status,
            "scope": "named albums" if wanted is not None else "every Mixed covers album",
            "unknown_keys": list(plan.unknown_keys),
            "totals": plan.totals(),
            "rules": rules.document(),
            "elapsed_seconds": round(plan.seconds, 3),
            "read_only": True,
        }

    # -- preview ---------------------------------------------------------------------------------

    def preview(
        self,
        *,
        keys: Sequence[str],
        choices: Mapping[str, str] | None = None,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        confirmed_backup: bool | None = None,
    ) -> dict[str, Any]:
        """``library.albums.mixed_covers.preview`` (see the module)."""

        result, held = self._prepare(
            keys=keys,
            choices=choices,
            progress=progress,
            is_cancelled=is_cancelled,
            confirmed_backup=confirmed_backup,
        )
        if held is not None:
            _held(self._service).put(held)
        return result

    def _prepare(
        self,
        *,
        keys: Sequence[str],
        choices: Mapping[str, str] | None = None,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        confirmed_backup: bool | None = None,
    ) -> tuple[dict[str, Any], _HeldPreview | None]:
        """The preview's document and what it binds (None: nothing offered)."""

        wanted = _keys_argument(keys, required=True) or []
        picked = _choices_argument(choices, wanted)
        service = self._service
        settings = service._settings()
        _require_write_settings(settings)
        started = time.monotonic()
        rules = self._rules()
        factory = service.session_factory
        plan = plan_mixed_covers(factory, rules, wanted, choices=picked)
        index = read_album_index(factory)
        all_records = [
            record
            for album in plan.albums
            if (album.offered or album.needs_choice) and album.key in index.by_key
            for record in index.by_key[album.key].record_ids
        ]
        tracks_by_record = {track.record_id: track for track in album_tracks(factory, all_records)}
        held: list[_HeldAlbum] = []
        documents: list[dict[str, Any]] = []
        skipped_now: Counter[str] = Counter()
        left_out_tracks = 0
        for position, album in enumerate(plan.albums, start=1):
            if is_cancelled is not None and is_cancelled():
                raise RuntimeError("The preview was cancelled; nothing was bound.")
            if progress is not None:
                progress(position - 1, len(plan.albums), f"Checking {album.title or 'an album'}…")
            entry = index.by_key.get(album.key)
            album_tracks_ = [
                tracks_by_record[record]
                for record in (() if entry is None else entry.record_ids)
                if record in tracks_by_record
            ]
            checked = self._check_album(album, album_tracks_, rules)
            if isinstance(checked, str):
                skipped_now[checked] += 1
                document_ = album.document()
                from beatneat.ui.messages_pages import COVER_PINNED

                document_.update(
                    status="skipped",
                    skipped=checked,
                    why=COVER_PINNED() if checked == "pinned" else PREVIEW_SKIPS[checked],
                    tracks_offered=0,
                    tracks_checked=0,
                    needs_choice=False,
                )
                documents.append(document_)
                continue
            if checked is None:
                documents.append(album.document())
                continue
            held_album, left_out = checked
            if album.choice is not None:
                held_album = replace(held_album, choice=album.choice)
            left_out_tracks += len(left_out)
            held.append(held_album)
            document_ = album.document()
            for track in document_["odd_tracks"]:
                track["current"] = track["record_id"] not in left_out
                if not track["current"]:
                    track["checked"] = False
                    track["why"] += " It changed on disk since it was scanned, so it is left out."
            document_["selection_reason"] = held_album.selection_reason
            document_["release_id"] = held_album.release_id
            document_["tracks_left_out"] = len(left_out)
            document_["tracks_offered"] = len(held_album.tracks)
            document_["tracks_checked"] = sum(1 for track in held_album.tracks if track.checked)
            document_["main_cover"]["source_verified"] = True
            documents.append(document_)
        if progress is not None:
            progress(len(plan.albums), len(plan.albums), "Checked")
        write_settings = _write_settings(settings)
        binding = {
            "operation": PREVIEW,
            "rules": rules.document(),
            "settings": write_settings,
            "albums": [album.binding() for album in held],
        }
        write_id = hashlib.sha256(
            json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # The desktop binds a tie's final picture after the user picks it in the
        # confirmation. Keep the promise that dialog already showed.
        retained = (
            settings.backup_strategy == "full_file"
            if confirmed_backup is None
            else confirmed_backup
        )
        bound = (
            _HeldPreview(
                write_id=write_id,
                expires_at=time.monotonic() + PREVIEW_SECONDS,
                albums=tuple(held),
                settings=write_settings,
                backup_retained=retained,
            )
            if held
            else None
        )
        checked_tracks = [track for album in held for track in album.tracks if track.checked]
        capacity = service._recovery_capacity(
            Path(str(settings.backup_directory)).expanduser().resolve(strict=False),
            planned_file_count=len(checked_tracks),
            planned_bytes=sum(track.size_bytes for track in checked_tracks),
            reserve=False,  # 0.8.64: each album's write checks and reserves
        )
        totals = plan.totals()
        skipped = Counter(totals["skipped_by_reason"])
        skipped.update(skipped_now)
        waiting = [
            str(document_["key"])
            for document_ in documents
            if document_["status"] == "needs_choice"
        ]
        return {
            "keys": wanted,
            "choices": {album.key: album.choice for album in held if album.choice is not None},
            "albums": documents,
            "count": len(documents),
            "unknown_keys": list(plan.unknown_keys),
            "albums_offered": len(held),
            "albums_needing_choice": len(waiting),
            "needs_choice_keys": waiting,
            "tracks_offered": sum(len(album.tracks) for album in held),
            "tracks_checked": len(checked_tracks),
            "tracks_left_out": left_out_tracks,
            "skipped_by_reason": dict(skipped),
            "confirmation_id": bound.confirmation_id if bound else None,
            "backup_retained": retained,
            "expires_in_seconds": PREVIEW_SECONDS if held else 0,
            "recovery_capacity": document(capacity),
            "rules": rules.document(),
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "warning": (
                f"After confirmation, writes the album's main cover into "
                f"{len(checked_tracks):,} files. Each write is backed up and verified. "
                "Tags and file names stay as they are. "
                "Each cover write has its own Undo in Activity."
            ),
        }, bound

    def _check_album(
        self, album: AlbumCoverPlan, tracks: Sequence[AlbumTrack], rules: MixedCoverRules
    ) -> tuple[_HeldAlbum, set[int]] | str | None:
        """One planned album checked on disk: what the preview binds and the odd tracks left
        out; a preview skip reason; or None for an album the plan left out already."""

        if album.needs_choice:
            # A tie is offered for the user's pick, unless its tracks say it is a compilation.
            if rules.compilations == "leave":
                flagged, read = _compilation_flags(tracks, self._flag_reader)
                if read and flagged * 2 > read:
                    return "compilation_flag"
            return None
        if not album.offered or album.main is None:
            return None
        if rules.compilations == "leave":
            flagged, read = _compilation_flags(tracks, self._flag_reader)
            if read and flagged * 2 > read:
                return "compilation_flag"
        main = album.main
        by_record = {track.record_id: track for track in tracks}
        source_track = by_record.get(main.source_record_id)
        identity = _identity(main.source_path)
        if identity is None:
            return "source_unreadable"
        if source_track is None or identity != (
            source_track.size_bytes,
            source_track.modified_time_ns,
        ):
            return "source_changed"
        try:
            picture = read_front_picture(main.source_path)
        except Exception:  # any reader failure: the file cannot give its cover now
            return "source_unreadable"
        if picture is None:
            return "source_changed"
        data = bytes(picture.data)
        if hashlib.sha256(data).hexdigest() != main.picture.sha256:
            return "source_changed"
        size = image_size(data) or (main.picture.width, main.picture.height)
        left_out: set[int] = set()
        held_tracks: list[_HeldTrack] = []
        for track in album.odd:
            if track.pinned:
                continue
            current = _identity(track.path)
            if current != (track.size_bytes, track.modified_time_ns):
                left_out.add(track.record_id)
                continue
            held_tracks.append(
                _HeldTrack(
                    record_id=track.record_id,
                    path=track.path,
                    size_bytes=track.size_bytes,
                    modified_time_ns=track.modified_time_ns,
                    checked=track.checked,
                )
            )
        if not held_tracks:
            return "nothing_current" if left_out else "pinned"
        return (
            _HeldAlbum(
                key=album.key,
                title=album.title,
                owner=album.owner,
                sha256=main.picture.sha256,
                source=main.source_path,
                source_size=identity[0],
                source_mtime_ns=identity[1],
                width=int(size[0]),
                height=int(size[1]),
                tracks=tuple(held_tracks),
            ),
            left_out,
        )

    # -- execute ---------------------------------------------------------------------------------

    def execute(
        self,
        *,
        confirmation_id: str,
        record_ids: Sequence[int] | None = None,
        synchronize_plex: bool = True,
        keys: Sequence[str] | None = None,
        choices: Mapping[str, str] | None = None,
        progress: Progress | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``library.albums.mixed_covers.execute`` (see the module)."""

        if not isinstance(confirmation_id, str) or not confirmation_id.strip():
            raise ValueError("confirmation_id is the preview's confirmation_id.")
        picked = None if choices is None else _choices_argument(choices)
        service = self._service
        held = _held(service).take(confirmation_id.strip())
        if held is not None and picked is not None and picked != held.choices:
            raise ValueError(
                "The picture picked for a tied album is not the one the preview bound; preview "
                "again with the new choice."
            )
        if held is None and keys is not None:
            # Another process previewed (a one-shot terminal call): preview the same albums
            # (and picks) again; only an identical binding is accepted.
            _result, rebuilt = self._prepare(keys=keys, choices=picked)
            if rebuilt is not None:
                # The original (including older) ID promises a full backup. Only the
                # exact history-only digest of this same binding authorizes its release.
                rebuilt = replace(
                    rebuilt, backup_retained=rebuilt.write_id == confirmation_id.strip()
                )
                if rebuilt.confirmation_id == confirmation_id.strip():
                    held = rebuilt
        if held is None:
            raise ValueError(
                "The confirmation does not match a current album-cover preview. Use a "
                "fresh preview for these exact albums. A preview expires after 15 minutes "
                "or when consumed."
            )
        settings = service._settings()
        if _write_settings(settings) != dict(held.settings):
            raise ValueError(
                "The cover write settings changed since the preview (artwork embedding, the "
                "backup directory or the largest cover size); preview again."
            )
        _require_write_settings(settings)
        offered = {track.record_id for album in held.albums for track in album.tracks}
        if record_ids is None:
            chosen = {
                track.record_id for album in held.albums for track in album.tracks if track.checked
            }
        else:
            if isinstance(record_ids, str | bytes) or not isinstance(record_ids, Sequence):
                raise ValueError("record_ids is a list of the preview's odd-track record ids.")
            requested = set()
            for value in record_ids:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError("record_ids is a list of the preview's odd-track record ids.")
                requested.add(int(value))
            unknown = sorted(requested - offered)
            if unknown:
                raise ValueError(
                    f"record_ids names {len(unknown)} track(s) the preview did not offer "
                    f"({', '.join(str(value) for value in unknown[:5])}); preview again."
                )
            chosen = requested
        started = time.monotonic()
        albums = [
            album for album in held.albums if any(t.record_id in chosen for t in album.tracks)
        ]
        total = sum(1 for album in albums for track in album.tracks if track.record_id in chosen)
        done = 0
        outcomes: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []
        written_paths: list[Path] = []
        failed_paths: list[str] = []
        stopped = False
        selection_id = uuid4().hex
        for album in albums:
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            targets = [track for track in album.tracks if track.record_id in chosen]
            if progress is not None:
                progress(done, total, f"Writing the cover of {album.title or 'an album'}…")
            outcome = self._write_album(
                album, targets, settings, held.backup_retained, selection_id
            )
            outcomes.append(outcome)
            receipts.extend(outcome.pop("_receipts"))
            written_paths.extend(Path(path) for path in outcome["written_paths"])
            failed_paths.extend(outcome["failed_paths"])
            done += len(targets)
        if progress is not None:
            progress(done, total, "Written")
        result: dict[str, Any] = {
            "albums": outcomes,
            "albums_written": sum(1 for outcome in outcomes if outcome["written"]),
            "albums_refused": sum(1 for outcome in outcomes if outcome["status"] == "refused"),
            "tracks_written": len(written_paths),
            "tracks_failed": len(failed_paths),
            "written_paths": [str(path) for path in written_paths],
            "failed_paths": failed_paths,
            # 0.9.9: those of them that may have changed and could not be put back.
            "recovery_paths": [path for item in outcomes for path in item["recovery_paths"]],
            "stopped": stopped,
            "receipts": receipts,
            "operation_ids": [str(receipt["operation_id"]) for receipt in receipts],
            "undo": {
                "operation": "artwork.undo",
                "operation_ids": [str(receipt["operation_id"]) for receipt in receipts],
            },
            "backup_retained": held.backup_retained,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        if synchronize_plex and written_paths:
            plex_sync = service._automatic_plex_after_apply(
                service._inventory_paths_for(written_paths), scan_required=False
            )
            if plex_sync is not None:
                result["plex_sync"] = plex_sync
        return result

    def _write_album(
        self,
        album: _HeldAlbum,
        targets: Sequence[_HeldTrack],
        settings: Any,
        backup_retained: bool,
        selection_id: str | None = None,
    ) -> dict[str, Any]:
        """One album: re-check its main cover's file and its tracks, then write the cover by the
        existing artwork transaction, one plan per container."""

        outcome: dict[str, Any] = {
            "key": album.key,
            "release_id": album.release_id,
            "selection_reason": album.selection_reason,
            "album": album.title,
            "album_artist": album.owner or None,
            "status": "written",
            "written": 0,
            "written_paths": [],
            "failed_paths": [],
            "recovery_paths": [],
            "operation_ids": [],
            "refusal": None,
            "_receipts": [],
        }

        def refuse(reason: str) -> dict[str, Any]:
            outcome.update(status="refused", refusal=reason)
            return outcome

        if _identity(album.source) != (album.source_size, album.source_mtime_ns):
            return refuse("The file that holds the main cover changed since the preview.")
        try:
            picture = read_front_picture(album.source)
        except Exception:  # any reader failure refuses the album: nothing of it is written
            picture = None
        data = b"" if picture is None else bytes(picture.data)
        if picture is None or hashlib.sha256(data).hexdigest() != album.sha256:
            return refuse("The main cover's file no longer holds the previewed picture.")
        changed = [
            track.path
            for track in targets
            if _identity(track.path)
            != (
                track.size_bytes,
                track.modified_time_ns,
            )
        ]
        if changed:
            return refuse(
                f"{len(changed)} chosen track(s) changed on disk since the preview "
                f"({Path(changed[0]).name}); preview again."
            )
        groups: dict[str, list[_HeldTrack]] = {}
        for track in targets:
            media = media_format_for_path(track.path)
            groups.setdefault("" if media is None else media.key, []).append(track)
        for group in (
            part for tracks in groups.values() for part in batched(tracks, COVER_WRITE_SIZE)
        ):
            try:
                plan = self._artwork_plan(album, group, data, str(picture.mime_type), settings)
                written = self._service._execute_confirmed_artwork_plan(
                    replace(plan, backup_retained=backup_retained, selection_id=selection_id),
                    synchronize_plex=False,
                )
            except (ArtworkMutationError, OSError, ValueError) as error:
                outcome["failed_paths"].extend(track.path for track in group)
                outcome["recovery_paths"].extend(getattr(error, "recovery_paths", ()))
                outcome["refusal"] = str(error)
                continue
            for receipt in written.get("receipts", []):
                if isinstance(receipt, dict):
                    outcome["_receipts"].append(receipt)
                    outcome["operation_ids"].append(str(receipt.get("operation_id")))
                    outcome["written_paths"].append(str(receipt.get("source_path")))
            for key in ("failed_paths", "recovery_paths"):
                outcome[key].extend(str(path) for path in written.get(key, []))
        outcome["written"] = len(outcome["written_paths"])
        if not outcome["written"]:
            outcome["status"] = "failed"
        elif outcome["failed_paths"]:
            outcome["status"] = "partly_written"
        return outcome

    def _artwork_plan(
        self,
        album: _HeldAlbum,
        targets: Sequence[_HeldTrack],
        data: bytes,
        mime_type: str,
        settings: Any,
    ) -> Any:
        """The existing artwork transaction's plan for these tracks: the album's main cover
        from its own file (provider ``local``, its ``mp3art:`` reference), bound to the tracks'
        exact identities now (``capture_source_identity``), scope exact."""

        from beatneat.automation.service import _ArtworkPlan, _embedded_artwork

        paths = tuple(Path(track.path) for track in targets)
        source = Path(album.source)
        url = embedded_artwork_url(source)
        image_id = int.from_bytes(hashlib.sha256(url.encode()).digest()[:7], "big") + 1
        context_id = (
            CONTEXT_PREFIX
            + hashlib.sha256(f"{album.key}\x1f{album.sha256}".encode()).hexdigest()[:40]
        )
        image = CoverArtImage(
            image_id=image_id,
            image_url=url,
            thumbnail_urls=(),
            types=("Front", "Album's main cover"),
            front=True,
            back=False,
            approved=True,
            comment=f"The album's main cover, embedded in {source.name}",
            provider_key="local",
            provider_name=PROVIDER_NAME,
            provider_url=source.absolute().as_uri(),
        )
        candidate = ArtworkCandidate(image=image, thumbnail=None)
        discovery = ArtworkDiscovery(
            release=None,
            candidates=(candidate,),
            context_id=context_id,
            sources=(PROVIDER_NAME,),
        )
        artwork = _embedded_artwork(
            data, mime_type, settings.artwork_max_dimension, source_path=paths[0]
        )
        provenance = ArtworkProvenance(
            provider_key="local",
            provider_name=PROVIDER_NAME,
            candidate_id=str(image_id),
            context_id=context_id,
            release_id=album.release_id,
            selection_reason=album.selection_reason,
            expected_url=url,
            final_url=url,
            payload_sha256=hashlib.sha256(artwork.data).hexdigest(),
            provider_url=source.absolute().as_uri(),
        )
        cohort = AlbumArtworkCohort(
            album=album.title,
            artist=album.owner,
            paths=paths,
            candidate_id=context_id,
            shareable=True,
            scope_reason=(
                "Use the album's main cover: the album's own main cover, on the tracks the user "
                "checked in its pre-review."
            ),
        )
        identities = tuple(capture_source_identity(path) for path in paths)
        if any(
            (source_identity.size_bytes, source_identity.modified_time_ns)
            != (track.size_bytes, track.modified_time_ns)
            for source_identity, track in zip(identities, targets, strict=True)
        ):
            raise ValueError("A song changed since the preview. Check the album again.")
        width, height = image_size(artwork.data) or (album.width, album.height)
        plan_document = {
            "operation": EXECUTE,
            "context_id": context_id,
            "source": album.source,
            "payload_sha256": provenance.payload_sha256,
            "cohort": [
                {"path": str(identity.path), "identity": document(identity)}
                for identity in identities
            ],
            "backup_directory": settings.backup_directory,
        }
        keep_version = any(keep_artist_list_version(path, settings) for path in paths)
        if keep_version:
            plan_document["keep_artist_list_version"] = True
        plan_id = hashlib.sha256(
            json.dumps(plan_document, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return _ArtworkPlan(
            plan_id=plan_id,
            source=paths[0],
            review_candidate_id=context_id,
            discovery=discovery,
            candidate=candidate,
            artwork=artwork,
            provenance=provenance,
            backup_directory=Path(settings.backup_directory).expanduser().resolve(strict=False),
            selected_width=int(width),
            selected_height=int(height),
            cohort=cohort,
            source_identities=identities,
            keep_artist_list_version=keep_version,
            scope="exact",
            artwork_selection=settings.artwork_selection,
            artwork_replacement=settings.artwork_replacement,
            artwork_scope=settings.artwork_scope,
            cover_only=True,
            strong_cover_evidence=True,
        )


__all__ = [
    "EXECUTE",
    "PLAN",
    "PREVIEW",
    "PREVIEW_SKIPS",
    "MixedCoversOperations",
]
