"""Whether a music folder moved: every song BeatNeat knows at the old place against the new one.

First the names and sizes of all songs, then the contents of a sample, then of all songs. Each song
ends as one of these:

* ``same``: the file has the saved SHA-256 (``bytes``), or its size, its sound (the saved
  fingerprint) and its tags are the saved ones (``sound``);
* ``changed``: a file with that name is there, with another size or other contents;
* ``unproven``: the size fits, but nothing saved can show that it is the same song;
* ``missing``: no file with that name;
* ``claimed``: BeatNeat has choices of its own for the song at the new place already.

A copy at a second place looks the same as a move, so the old place is looked at as well
(``moved_folder_listing.look_at_old_place``). Results are saved in small groups: a comparison that
was stopped continues where it was, and a file that changed since is compared again. Nothing here
changes a music file or anything BeatNeat knows of a song.
"""

from __future__ import annotations

import hashlib
import os
import subprocess  # nosec B404 - only its exception type
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import batched, repeat
from pathlib import Path
from typing import Any, Final, Literal, NamedTuple
from unicodedata import normalize

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.application.check_steps import CheckStopped
from beatneat.application.gui_yield import giving_way, release_pausing
from beatneat.application.library_manifest import sha256_of
from beatneat.application.moved_folder_listing import (
    MAX_NAMED,
    FolderListing,
    FoundSong,
    list_folder,
    look_at_old_place,
)
from beatneat.application.parallel_work import read_lanes
from beatneat.application.volume_reachability import volume_answers, volume_root
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintGenerationError,
    FingerprintToolMissing,
)
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.left_out_files import LeftOut
from beatneat.db.models import FingerprintModel
from beatneat.db.moved_folders import (
    FolderMove,
    MoveSong,
    choices_of,
    drop_songs,
    find_move,
    inside,
    is_retired,
    now_text,
    open_comparison,
    outcome_counts,
    save_songs,
    save_state,
    songs_of,
    under,
    writing,
)
from beatneat.filesystem.path_identity import (
    absolute_path_spelling,
    mapped_drive_roots,
    mapped_share_spelling,
)
from beatneat.media_reads import read_slot

type Depth = Literal["names", "sample", "full"]
type Progress = Callable[[int, int, str], None]

DEPTHS: Final = ("names", "sample", "full")
# With 300 songs that are all the same, fewer than 1 in 100 of all songs differ (19 times in 20).
SAMPLE_SONGS: Final = 300
_SAVED_AT_ONCE: Final = 2_000
_PROVED_AT_ONCE: Final = 64
_TAGS: Final = (
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "disc_number",
    "year",
    "date",
    "genre",
    "composer",
    "artwork_count",
)

_SAVED_DIGEST: Final = text(
    "SELECT lower(hex(sha256)) FROM file_comparisons WHERE inventory_record_id=:id "
    "AND path_key=:path AND size_bytes=:size AND modified_time_ns=:time AND sha256 IS NOT NULL"
)
_REMEMBERED_DIGEST: Final = text(
    "SELECT json_extract(result,'$.sha256') FROM file_check_memory WHERE normalized_path=:key "
    "AND check_kind='file_sha256' AND size_bytes=:size AND modified_time_ns=:time"
)
# A scan that finds a song gone takes the fingerprint off its record. Its research still has it.
_FINGERPRINT: Final = text(
    "SELECT coalesce(song.current_fingerprint_id,(SELECT run.fingerprint_id "
    "FROM identification_runs AS run WHERE run.inventory_record_id=song.id "
    "AND run.source_size_bytes=:size AND run.source_modified_time_ns=:time "
    "AND run.fingerprint_id IS NOT NULL ORDER BY run.created_at DESC LIMIT 1)) "
    "FROM inventory_records AS song WHERE song.id=:id"
)
_SAVED_TAGS: Final = text(
    f"SELECT {','.join(_TAGS)} FROM inventory_records "  # nosec B608 - fixed names
    "WHERE id=:id AND metadata_state='read'"
)

_NO_FILE: Final = "There is no file with this name in the new folder."
_TWO_FILES: Final = "Two files in the new folder have names that differ only in letter case."
_OTHER_SIZE: Final = "The file has another size."
_OTHER_BYTES: Final = "The contents of the file are different."
_MOVED_AGAIN: Final = "The file changed while it was compared."
_NOT_READ: Final = "The file can't be read."
_NOTHING_SAVED: Final = "BeatNeat has nothing saved that could show it is the same file."
_OTHER_SOUND: Final = "The sound could not be shown to be the same."
_OTHER_TAGS: Final = "The sound is the same, but the tags are different."
_NO_FPCALC: Final = "fpcalc is needed to compare the sound. Set it in Settings."
_CLAIMED: Final = "BeatNeat already has your choices for this song at the new place."
_PLACE_TAKEN: Final = "Another file has its place in the new folder."


class Places(NamedTuple):
    """The two folders as given and as the Library keys them."""

    old: Path
    new: Path
    old_key: str
    new_key: str


class _Saved(NamedTuple):
    """What the Library has of one song to prove a file with."""

    sha256: str | None
    fingerprint: str | None
    tags: Mapping[str, Any]


class Verdict(NamedTuple):
    outcome: Literal["same", "changed", "unproven"]
    proof: Literal["bytes", "sound"] | None = None
    reason: str | None = None
    sha256: str | None = None


def check_places(old_root: str, new_root: str) -> Places:
    """Two different whole folders, neither inside the other."""

    for name, value in (("old_folder", old_root), ("new_folder", new_root)):
        if not value.strip() or "\0" in value or not Path(value).is_absolute():
            raise ValueError(f"`{name}` must be the full path of a folder.")
    old, new = absolute_path_spelling(old_root), absolute_path_spelling(new_root)
    if normalize_path(old) == normalize_path(new):
        raise ValueError("The old and the new folder are the same.")
    drives = mapped_drive_roots()
    left, right = (_parts(mapped_share_spelling(place, drives)) for place in (old, new))
    shared = min(len(left), len(right))
    # One folder under two names, such as a drive letter and its network path, is fine.
    if left != right and left[:shared] == right[:shared]:
        raise ValueError("One of the two folders is inside the other. Choose separate folders.")
    return Places(old, new, normalize_path(old), normalize_path(new))


def _parts(folder: Path) -> tuple[str, ...]:
    return tuple(same_name_key(part) for part in folder.parts)


def same_name_key(key: str) -> str:
    """Two names that show the same letters, however the accents are written and in any case."""

    return normalize("NFC", key).casefold()


class FolderComparer:
    """Compares an old and a new place and saves what it finds (see the module)."""

    def __init__(
        self,
        sessions: SessionFactory,
        settings: UserSettings,
        *,
        may_write: Callable[[Session], bool] = lambda _session: True,
        answers: Callable[[Path], bool] = volume_answers,
        fingerprints: Callable[[Path], str] | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._may_write = may_write
        self._answers = answers
        self._fingerprints = fingerprints

    def run(
        self,
        old_root: str,
        new_root: str,
        *,
        depth: Depth = "full",
        is_cancelled: Callable[[], bool] | None = None,
        progress: Progress | None = None,
    ) -> FolderMove:
        """Compare, or continue the comparison of these two places. ``CheckStopped``: cancelled;
        what was compared until then is saved."""

        stop = is_cancelled or (lambda: False)
        report = progress or (lambda _done, _total, _text: None)
        large: list[list[Any] | dict[Any, Any]] = []  # emptied a piece at a time at the end
        try:
            return self._run(check_places(old_root, new_root), depth, stop, report, large)
        finally:
            release_pausing(*large)

    def _run(
        self,
        places: Places,
        depth: Depth,
        stop: Callable[[], bool],
        report: Progress,
        large: list[list[Any] | dict[Any, Any]],
    ) -> FolderMove:
        if not self._answers(volume_root(places.new)) or not places.new.is_dir():
            raise ValueError("The new folder can't be opened. Connect its drive and try again.")
        rows = self._library(places)
        large.append(rows)
        known = frozenset(row.old_key for row in rows if row.outcome != "record")
        if not known:
            raise ValueError(
                f"BeatNeat knows no songs in {places.old}. Choose the folder where they were."
            )
        hidden = self._settings.scan_hidden_folders
        report(0, len(known), "Looking at the new folder")
        listing = list_folder(
            places.new,
            include_hidden=hidden,
            is_cancelled=stop,
            progress=lambda found: report(
                min(found, len(known)), len(known), "Looking at the new folder"
            ),
        )
        if str(places.new) in listing.unreadable:
            raise ValueError("The new folder can't be opened. Connect its drive and try again.")
        old_place, still_there = look_at_old_place(
            places.old,
            places.new,
            known,
            include_hidden=hidden,
            is_cancelled=stop,
            answers=self._answers,
        )
        with self._writing() as session:
            move = open_comparison(
                session,
                old_root=str(places.old),
                new_root=str(places.new),
                old_key=places.old_key,
                new_key=places.new_key,
            )
        songs, extra = self._match(places, rows, listing)
        large.append(songs)
        songs = self._keep_proofs(move, songs)
        large.extend((songs, listing.songs, extra))
        document = {
            "depth": depth,
            "old_place": old_place,
            "still_there": still_there,
            "songs": len(known),
            "files": len(listing.songs),
            "extra": len(extra),
            "extra_files": extra[:MAX_NAMED],
            "unreadable": len(listing.unreadable),
            "unreadable_places": listing.unreadable[:MAX_NAMED],
            "links": len(listing.links),
            "link_places": listing.links[:MAX_NAMED],
            "sample": _sampled(songs, ()),
        }
        self._save(move, document, "comparing")
        if depth != "names":
            self._prove(move, songs, document, depth, stop, report)
        waiting = any(song.outcome == "waiting" for song in songs) and depth != "full"
        self._save(move, document, "comparing" if waiting else "compared")
        with self._sessions() as session:
            found = find_move(session, move.move_id)
        if found is None:
            raise RuntimeError("The comparison is not there any more.")
        return found

    # ---- names and sizes ------------------------------------------------------------------------
    def _library(self, places: Places) -> list[MoveSong]:
        """The songs that were at the old place. A file BeatNeat itself removed, renamed or
        converted has only a record there: it follows without a file."""

        start, end = inside(places.old_key)
        with self._sessions() as session:
            left_out = LeftOut.of(session)
            rows = session.execute(
                text(
                    "SELECT id,path,normalized_path,size_bytes,modified_time_ns,status,"
                    "error_message FROM inventory_records "
                    "WHERE normalized_path>=:start AND normalized_path<:end ORDER BY id"
                ),
                {"start": start, "end": end},
            ).all()
        songs = []
        for record, path, key, size, modified, status, message in giving_way(rows):
            here = not is_retired(key) and (
                status != "unavailable" or left_out.reason(path, status, message) is not None
            )
            songs.append(
                MoveSong(
                    int(record),
                    str(path),
                    str(key),
                    int(size),
                    int(modified),
                    outcome="waiting" if here else "record",
                )
            )
        return songs

    def _match(
        self, places: Places, rows: Sequence[MoveSong], listing: FolderListing
    ) -> tuple[list[MoveSong], list[str]]:
        """Give each song the one file that has its name, and name the files left over."""

        claims = self._claims(places)
        alike: dict[str, list[str]] = {}
        for key in giving_way(listing.songs):
            alike.setdefault(same_name_key(key), []).append(key)
        wanted: dict[str, int] = {}
        for row in giving_way(rows):
            if row.outcome != "record":
                name = same_name_key(under(row.old_key, places.old_key, places.new_key))
                wanted[name] = wanted.get(name, 0) + 1
        used: set[str] = set()
        songs: list[MoveSong] = []
        records: list[MoveSong] = []
        for row in giving_way(rows):
            key = under(row.old_key, places.old_key, places.new_key)
            if row.outcome == "record":
                records.append(row._replace(new_key=key, new_path=_moved(row.old_path, places)))
                continue
            found = listing.songs.get(key)
            if found is None:
                # One spelling of an accent on this disk, another one there. Never a guess: only
                # when one song and one file have this name.
                name = same_name_key(key)
                others = alike.get(name, [])
                if len(others) == 1 and wanted[name] == 1:
                    key, found = others[0], listing.songs[others[0]]
            if found is None:
                songs.append(row._replace(outcome="missing", reason=_NO_FILE))
                continue
            used.add(key)
            songs.append(_first_look(row, key, found, twin=key in listing.twins, claims=claims))
        for row in records:
            free = row.new_key not in listing.songs
            songs.append(
                row if free else row._replace(new_key=None, new_path=None, reason=_PLACE_TAKEN)
            )
        songs.sort(key=lambda song: song.record_id)
        extra = sorted(song.path for key, song in listing.songs.items() if key not in used)
        return songs, extra

    def _claims(self, places: Places) -> frozenset[str]:
        """The songs at the new place that the person decided on or that BeatNeat wrote."""

        start, end = inside(places.new_key)
        with self._sessions() as session:
            return frozenset(
                str(key)
                for key in session.scalars(
                    text(
                        "SELECT normalized_path FROM inventory_records AS song "  # nosec B608
                        "WHERE normalized_path>=:start AND normalized_path<:end "
                        f"AND {choices_of('song')}"
                    ),
                    {"start": start, "end": end},
                )
            )

    def _keep_proofs(self, move: FolderMove, songs: list[MoveSong]) -> list[MoveSong]:
        """What an earlier part of this comparison proved, while neither side changed since."""

        with self._sessions() as session:
            before = {song.record_id: song for song in giving_way(songs_of(session, move.id))}
        kept: list[MoveSong] = []
        changed: list[MoveSong] = []
        for song in giving_way(songs):
            earlier = before.pop(song.record_id, None)
            if (
                earlier is not None
                and song.outcome == "waiting"
                and earlier.outcome in ("same", "changed")
                and earlier[1:9] == song[1:9]
            ):
                song = earlier
            if song != earlier:
                changed.append(song)
            kept.append(song)
        for group in batched(before, _SAVED_AT_ONCE):
            with self._writing() as session:
                drop_songs(session, move.id, group)
        for some in batched(changed, _SAVED_AT_ONCE):
            with self._writing() as session:
                save_songs(session, move.id, some)
        return kept

    # ---- contents -------------------------------------------------------------------------------
    def _prove(
        self,
        move: FolderMove,
        songs: list[MoveSong],
        document: dict[str, Any],
        depth: Depth,
        stop: Callable[[], bool],
        report: Progress,
    ) -> None:
        """Compare the contents of the files: the sample first, then every other song."""

        with_file = [n for n, song in enumerate(songs) if song.outcome in ("waiting", "same")]
        sample = _spread(with_file, SAMPLE_SONGS)
        chosen = set(sample)
        order = [*sample, *(n for n in with_file if n not in chosen)] if depth == "full" else sample
        todo = [n for n in order if songs[n].outcome == "waiting"]
        total, done = len(order), len(order) - len(todo)
        words = "Comparing the contents of the songs"
        document["sample"] = _sampled(songs, sample)
        report(done, total, words)
        with ThreadPoolExecutor(
            read_lanes(self._settings), thread_name_prefix="beatneat-folder-proof"
        ) as pool:
            for group in batched(todo, _PROVED_AT_ONCE):
                some = [songs[n] for n in group]
                saved = self._saved(some)
                found = list(
                    pool.map(
                        self._proof, some, (saved[song.record_id] for song in some), repeat(stop)
                    )
                )
                proved = [
                    song._replace(**verdict._asdict())
                    for song, verdict in zip(some, found, strict=True)
                    if verdict is not None
                ]
                unread = [song for song in proved if song.reason == _NOT_READ]
                if unread and not self._answers(volume_root(Path(str(unread[0].new_path)))):
                    raise ValueError(
                        "The new folder stopped answering. Connect its drive and continue."
                    )
                by_record = {song.record_id: song for song in proved}
                for n in group:
                    songs[n] = by_record.get(songs[n].record_id, songs[n])
                document["sample"] = _sampled(songs, sample)
                with self._writing() as session:
                    save_songs(session, move.id, proved)
                    save_state(session, move.id, "comparing", document)
                done += len(proved)
                report(done, total, words)
                if stop():
                    raise CheckStopped("Stopped. What was compared is kept; continue any time.")

    def _saved(self, songs: Sequence[MoveSong]) -> dict[int, _Saved]:
        """The saved SHA-256 or the fingerprint of the exact file, and its tags."""

        found: dict[int, _Saved] = {}
        with self._sessions() as session:
            for song in songs:
                values = {
                    "id": song.record_id,
                    "key": song.old_key,
                    "path": hashlib.sha256(song.old_key.encode("utf-8")).digest(),
                    "size": song.old_size,
                    "time": song.old_time,
                }
                digest = session.scalar(_SAVED_DIGEST, values) or session.scalar(
                    _REMEMBERED_DIGEST, values
                )
                if isinstance(digest, str) and len(digest) == 64:
                    found[song.record_id] = _Saved(digest, None, {})
                    continue
                number = session.scalar(_FINGERPRINT, values)
                saved = None if number is None else session.get(FingerprintModel, int(number))
                tags = session.execute(_SAVED_TAGS, values).mappings().first()
                found[song.record_id] = _Saved(
                    None, None if saved is None else saved.fingerprint_payload, dict(tags or {})
                )
        return found

    def _proof(
        self,
        song: MoveSong,
        saved: _Saved,
        stop: Callable[[], bool],
    ) -> Verdict | None:
        """What the file shows (None: stopped before it was compared)."""

        if stop():
            return None
        digest, fingerprint, tags = saved
        path = Path(str(song.new_path))
        if digest is None and not fingerprint:
            return Verdict("unproven", reason=_NOTHING_SAVED)
        try:
            if _facts(path) != (song.new_size, song.new_time):
                return Verdict("changed", reason=_MOVED_AGAIN)
            if digest is not None:
                with read_slot(stop) as reading:
                    now = sha256_of(path, is_cancelled=stop) if reading else None
                if now is None:
                    return None
                verdict = (
                    Verdict("same", "bytes", sha256=now)
                    if now == digest
                    else Verdict("changed", reason=_OTHER_BYTES, sha256=now)
                )
            else:
                verdict = self._sound(path, str(fingerprint), tags)
            if _facts(path) != (song.new_size, song.new_time):
                return Verdict("changed", reason=_MOVED_AGAIN)
            return verdict
        except OSError:
            return Verdict("unproven", reason=_NOT_READ)

    def _sound(self, path: Path, fingerprint: str, tags: Mapping[str, Any]) -> Verdict:
        try:
            now = (self._fingerprints or self._fpcalc)(path)
        except FingerprintToolMissing:
            return Verdict("unproven", reason=_NO_FPCALC)
        except (FingerprintGenerationError, subprocess.SubprocessError):
            return Verdict("unproven", reason=_NOT_READ)
        if now != fingerprint:
            return Verdict("unproven", reason=_OTHER_SOUND)
        with read_slot():
            read = inspect_media(path).to_record()
        if any(value != read.get(name) for name, value in tags.items()):
            return Verdict("changed", reason=_OTHER_TAGS)
        return Verdict("same", "sound")

    def _fpcalc(self, path: Path) -> str:
        return (
            ChromaprintAdapter(executable=self._settings.fingerprint_executable)
            .fingerprint(path)
            .fingerprint
        )

    # ---- saving ---------------------------------------------------------------------------------
    def _writing(self) -> Any:
        return writing(self._sessions, self._may_write)

    def _save(
        self, move: FolderMove, document: dict[str, Any], state: Literal["comparing", "compared"]
    ) -> None:
        times = {"compared_at": now_text()} if state == "compared" else {}
        with self._writing() as session:
            document["counts"] = outcome_counts(session, move.id)
            save_state(session, move.id, state, document, **times)


def _facts(path: Path) -> tuple[int, int]:
    found = os.stat(path, follow_symlinks=False)
    return found.st_size, found.st_mtime_ns


def _moved(path: str, places: Places) -> str:
    """The same place below the new folder, spelled as it was."""

    return str(places.new.joinpath(*Path(path).parts[len(places.old.parts) :]))


def _first_look(
    row: MoveSong, key: str, found: FoundSong, *, twin: bool, claims: frozenset[str]
) -> MoveSong:
    song = row._replace(
        new_path=found.path, new_key=key, new_size=found.size, new_time=found.modified_ns
    )
    if twin:
        return song._replace(outcome="unproven", reason=_TWO_FILES)
    if key in claims:
        return song._replace(outcome="claimed", reason=_CLAIMED)
    if found.size != row.old_size:
        return song._replace(outcome="changed", reason=_OTHER_SIZE)
    return song


def _sampled(songs: Sequence[MoveSong], sample: Sequence[int]) -> dict[str, int]:
    return {
        "songs": sum(songs[n].outcome != "waiting" for n in sample),
        "same": sum(songs[n].outcome == "same" for n in sample),
    }


def _spread(places: Sequence[int], count: int) -> list[int]:
    """At most ``count`` of them, evenly over all."""

    if len(places) <= count:
        return list(places)
    return [places[n * len(places) // count] for n in range(count)]


__all__ = [
    "DEPTHS",
    "SAMPLE_SONGS",
    "Depth",
    "FolderComparer",
    "Places",
    "check_places",
    "same_name_key",
]
