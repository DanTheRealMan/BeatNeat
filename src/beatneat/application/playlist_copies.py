"""Playlists as files for other programs (0.9.11).

* **Export**: M3U8, M3U, PLS, XSPF or CSV, where the person wants it. An existing file is only
  replaced after the question named it, and the old one is kept in the recovery folder.
* **Copy for Kodi**: an M3U8 file in the device's playlist folder, with the paths Kodi uses.
* **Copy for Navidrome**: an M3U8 file in the music folder, then a scan.

A copy goes through :class:`PlaylistFiles`, so it has a journal, recovery and an Undo, and BeatNeat
replaces only a file it wrote for the same playlist. Each file is read back and compared with the
order that was asked for. A song the other program can't find is named, never left out in silence.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final, Literal

from beatneat.application.kodi_playlists import kodi_form_for
from beatneat.application.media_server_settings import (
    KodiConnection,
    NavidromePathMapping,
    _longest_mapping,
    absolute_media_server_path,
    map_network_path,
)
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.playlist_arranger import ArrangePreviews, stops
from beatneat.application.playlist_contract import (
    Document,
    PlaylistControls,
    PlaylistEntry,
    PlaylistNotice,
    PlaylistReading,
    PlaylistRef,
    blocked,
    error_words,
)
from beatneat.application.playlist_export import (
    LEFT_OUT_REASONS,
    PLAYLIST_FORMATS,
    ExportSong,
    PlaylistExport,
    PlaylistExportError,
    PlaylistFormat,
    Spelling,
    beside_the_playlist,
    playlist_export,
    reads_in_order,
    same_paths,
)
from beatneat.application.playlist_file_writer import (
    PlaylistFileRefused,
    PlaylistFiles,
    playlist_file_change,
    playlist_file_name,
    playlist_file_owner,
    refuse,
    require_no_open_change,
)
from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.application.playlist_sources import saved_playlist_rule
from beatneat.application.plex_nfo_planning import stream_sidecar
from beatneat.db.inventory_scope import normalize_path
from beatneat.domain.naming import NamingError, sanitize_windows_segment
from beatneat.domain.playlist_files import MAX_PLAYLIST_PATH
from beatneat.writing_authority import changing_files

type CopyProgram = Literal["file", "kodi", "navidrome"]
COPY_PROGRAMS: Final[tuple[CopyProgram, ...]] = ("file", "kodi", "navidrome")
_IN_SETTINGS: Final = "Set it up in Settings first."
_FOLLOWS_NOT: Final = "The file does not follow later changes of the playlist."
_OTHER_SONGS: Final = (
    "BeatNeat read the new file and found other songs, so it can't write this kind of file. "
    "Choose M3U8."
)
_LOG: Final = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CopyTarget:
    """Where a playlist goes. ``path``: the whole file name of an export. ``name``: the file name
    of a copy, without its ending (None: the playlist's name). ``device``: a Kodi device by its
    name. ``folder``: Navidrome's music folder on this computer (None: the one that holds most of
    the songs)."""

    program: CopyProgram = "file"
    file_format: PlaylistFormat = "m3u8"
    path: str | None = None
    name: str | None = None
    device: str | None = None
    folder: str | None = None
    keep_missing: bool = False

    def __post_init__(self) -> None:
        if self.program not in COPY_PROGRAMS:
            raise ValueError("program is file, kodi or navidrome.")
        if self.file_format not in PLAYLIST_FORMATS:
            raise ValueError("format is m3u8, m3u, pls, xspf or csv.")
        if (self.program == "file") != (self.path is not None):
            raise ValueError("Give a path for a file, and none for Kodi or Navidrome.")
        if self.program != "file" and self.file_format != "m3u8":
            raise ValueError("Kodi and Navidrome get an M3U8 file.")
        if (self.program != "kodi" and self.device) or (
            self.program != "navidrome" and self.folder
        ):
            raise ValueError("device is for Kodi and folder for Navidrome only.")


@dataclass(frozen=True, slots=True)
class _Replaced:
    """The file that stands where an export goes."""

    size: int
    sha256: str
    changed_at: str


@dataclass(frozen=True, slots=True)
class _Copy:
    """One file as it would be written now. ``plan``: the journaled write of a copy."""

    reading: PlaylistReading
    places: tuple[int, ...]
    path: Path
    export: PlaylistExport
    place: str
    keeps_times: bool
    plan: PlaylistFilePlan | None = None
    replaced: _Replaced | None = None
    missing: frozenset[int] = frozenset()

    def evidence(self) -> str:
        """Everything the question rests on. Another value at the write refuses it."""

        what = self.plan.serialize() if self.plan else repr((str(self.path), self.replaced))
        if self.missing:
            what += repr(sorted(self.missing))
        return _sha256(f"{self.reading.digest}\0{self.export.payload.identity[1]}\0{what}".encode())


type Read = Callable[[PlaylistRef, PlaylistControls], PlaylistReading]


class PlaylistCopies:
    def __init__(
        self,
        read: Read,
        files: PlaylistFiles,
        previews: ArrangePreviews,
        writing: Callable[[], AbstractContextManager[object]],
    ) -> None:
        """``read`` gives a playlist with its block. ``writing`` takes the right to write."""

        self.read, self.files, self.previews, self.writing = read, files, previews, writing

    # ---- where it can go -------------------------------------------------------------------------
    def targets(self) -> Document:
        """The Kodi devices and the Navidrome folders a copy can go to, and what is missing."""

        settings = self.files.use.settings()
        rows: list[Document] = []
        for device in settings.media_server_kodi:
            block = _kodi_block(device)
            rows.append(
                {
                    "program": "kodi",
                    "device": device.label,
                    "folder": device.playlist_folder or None,
                    "blocked": None if block is None else block.document(),
                }
            )
        navidrome = settings.media_server_navidrome
        if navidrome.enabled:
            rows += [
                {
                    "program": "navidrome",
                    "device": None,
                    "folder": mapping.local_root,
                    "blocked": None,
                }
                for mapping in navidrome.mappings
            ]
        return {"formats": list(PLAYLIST_FORMATS), "targets": rows}

    # ---- the preview -----------------------------------------------------------------------------
    def preview(
        self,
        ref: PlaylistRef,
        target: CopyTarget,
        *,
        digest: str | None = None,
        order: Sequence[str] | None = None,
        controls: PlaylistControls | None = None,
    ) -> Document:
        """What would be written, which songs are left out, and a confirmation. ``order``: the
        entries of the reading ``digest``, in another order than the playlist's."""

        controls = controls or PlaylistControls()
        if order is not None and digest is None:
            raise ValueError("Give the digest of the reading the order comes from.")
        reading = self.read(ref, controls)
        row: Document = {
            "playlist": str(reading.ref),
            "name": reading.name,
            "digest": reading.digest,
            "songs": reading.songs,
            "program": target.program,
            "format": target.file_format,
            "path": None,
            "written": 0,
            "left_out": [],
            "warnings": [],
            "titles_changed": 0,
            "replaces": None,
            "confirmation_id": None,
        }
        try:
            made = self._made(reading, target, digest, order)
        except _Stopped as stopped:
            row |= stopped.found
            state = "unchanged" if stopped.notice.code == "in_order" else "blocked"
            return {**row, "status": state, "blocked": stopped.notice.document()}
        row |= {**_found(made), "blocked": None}
        if not controls.begin_write("Saving the preview."):
            return {**row, "status": "cancelled"}

        def document(_change_id: str) -> Document:
            return {
                "playlist": str(ref),
                "target": asdict(target),
                "digest": reading.digest,
                "order": None if order is None else list(order),
                "evidence": made.evidence(),
            }

        with self.writing():
            confirmation = self.previews.issue(
                f"export\0{target.program}\0{target.device}\0{reading.ref}", document
            )
        return {
            **row,
            "status": "ready",
            "message": _question(made, target),
            "confirmation_id": confirmation,
        }

    def _made(
        self,
        reading: PlaylistReading,
        target: CopyTarget,
        digest: str | None,
        order: Sequence[str] | None,
    ) -> _Copy:
        # A playlist that can't be changed can still be read: its copy is the way out.
        block = stops(reading.blocked, "a copy")
        if block is not None:
            raise _Stopped(block)
        if digest not in {None, reading.digest}:
            raise _Stopped(blocked("changed"))
        places = tuple(range(len(reading.entries))) if order is None else reading.places(order)
        if len(set(places)) != len(places):
            raise ValueError("Name each entry of the new order once.")
        entries = [reading.entries[place] for place in places]
        found: Document = {}
        try:
            path, spelling, place = self._target(reading, target, entries)
            missing: set[int] = set()
            for index, entry in enumerate(entries):
                if not entry.path or not (line := spelling(entry.path)):
                    continue
                if target.file_format in {"m3u", "m3u8"} and len(line) > MAX_PLAYLIST_PATH:
                    continue  # The exporter names paths that cannot fit, even if kept.
                # Do not contact a network share named by an untrusted playlist.
                local = Path(entry.path)
                try:
                    available = not local.drive.startswith("\\\\") and local.is_file()
                except (OSError, ValueError):
                    available = False
                if not available:
                    missing.add(index)
            keeps_times = target.program == "file" and target.file_format in {"m3u", "m3u8"}
            songs = [
                ExportSong(
                    None if index in missing and not target.keep_missing else e.path,
                    e.title,
                    e.artist,
                    e.album,
                    e.seconds,
                    None,
                    e.playback if keeps_times else replace(e.playback, times=()),
                )
                for index, e in enumerate(entries)
            ]
            try:
                export = playlist_export(
                    songs, target.file_format, name=target.name or reading.name, spelling=spelling
                )
            except PlaylistExportError as error:
                raise refuse("refused", detail=str(error)) from error
            made = _Copy(
                reading, places, path, export, place, keeps_times, missing=frozenset(missing)
            )
            found = _found(made)
            if not reads_in_order(export.payload, target.file_format, export.paths):
                raise refuse("refused", detail=_OTHER_SONGS)
            if not export.written:
                raise refuse("nothing_to_write")
            require_no_open_change(self.files.factory, path, path.stem)
            if target.program == "file":
                made = replace(made, replaced=self._replaced(reading, path))
                if made.replaced and made.replaced.sha256 == export.payload.identity[1]:
                    raise refuse("in_order")
                if made.replaced is None:
                    return made
            plan = self.files.plan(
                path,
                export.payload if made.replaced else export.data,
                export.paths if made.replaced else export.lines,
                recipe_id=playlist_file_owner("copy", target.program, place, str(reading.ref)),
                purpose="export" if made.replaced else "copy",
                playlist=str(reading.ref),
                name=reading.name,
                copy_name=path.stem,
                place=place,
            )
            if made.replaced and (
                plan.existing is None or plan.existing.identity.sha256_hex != made.replaced.sha256
            ):
                raise refuse("changed")
            return replace(made, plan=plan)
        except PlaylistFileRefused as refused:
            if target.program == "file" and refused.notice.code == "refused":
                raise _Stopped(
                    blocked("export_refused", detail=refused.notice.reason), found
                ) from refused
            raise _Stopped(refused.notice, found) from refused

    def _target(
        self, reading: PlaylistReading, target: CopyTarget, entries: Sequence[PlaylistEntry]
    ) -> tuple[Path, Spelling, str]:
        """The file, how it names the songs, and the program or device it is for."""

        settings = self.files.use.settings()
        if target.program == "file":
            return _export_path(target), same_paths, ""
        if target.program == "kodi":
            device = _kodi_device(settings.media_server_kodi, target.device)
            path = _copy_path(Path(device.playlist_folder), target.name, reading.name)
            return path, _kodi_spelling(device), device.label
        navidrome = settings.media_server_navidrome
        if not navidrome.enabled or not navidrome.mappings:
            raise _not_set_up("Navidrome")
        mapping = _navidrome_folder(navidrome.mappings, target.folder, entries)
        path = _copy_path(Path(mapping.local_root), target.name, reading.name)
        beside = beside_the_playlist(str(path), mapping.local_root)

        def spell(song: str) -> str | None:
            # A folder that Navidrome keeps as a library of its own isn't part of this one.
            match = _longest_mapping(song, navidrome.mappings)
            return beside(song) if match is not None and match[0] == mapping else None

        return path, spell, "Navidrome"

    def _replaced(self, reading: PlaylistReading, path: Path) -> _Replaced | None:
        """What an export would replace. The preview shows it, and only that file is replaced."""

        rule = saved_playlist_rule(self.files.factory, path)
        if rule is not None:
            notice = blocked("saved_rule", rule=rule)
            raise PlaylistFileRefused(replace(notice, help="Choose another file.", copy=False))
        if reading.ref.program == "file" and normalize_path(path) == normalize_path(
            Path(reading.ref.key)
        ):
            raise refuse("same_file")
        backup = settings_backup_root(self.files.use.settings())
        if backup is not None and path.is_relative_to(backup):
            raise refuse("export_inside")
        if not os.path.lexists(path):
            return None
        if backup is None:
            raise refuse("no_recovery_folder")
        return _look_at(path)

    # ---- the write -------------------------------------------------------------------------------
    def execute(
        self,
        confirmation_id: str,
        *,
        replace_file: bool = False,
        controls: PlaylistControls | None = None,
    ) -> Document:
        """Write the confirmed file, read it back and compare it. ``replace_file``: the person
        agreed that the file the preview names in ``replaces`` goes."""

        controls = controls or PlaylistControls()
        saved = self.previews.get(confirmation_id)
        with self.writing():
            pass  # refuse at once when this process can't write
        target, change_id = CopyTarget(**saved["target"]), confirmation_id[:32]
        reading = self.read(PlaylistRef.parse(saved["playlist"]), controls)
        row: Document = {
            "playlist": str(reading.ref),
            "name": reading.name,
            "program": target.program,
            "format": target.file_format,
            "path": None,
            "written": 0,
            "left_out": [],
            "warnings": [],
            "change_id": None,
            "choices": [],
        }
        try:
            made = self._made(reading, target, saved["digest"], saved["order"])
        except _Stopped as stopped:
            return _refused(row, stopped.notice)
        if made.evidence() != saved["evidence"]:
            return _refused(row, blocked("changed"))
        found = _found(made)
        if found["replaces"] is not None and not replace_file:
            raise ValueError(f"{made.path} is there already. Say with replace that it may go.")
        row |= {key: found[key] for key in ("path", "written", "left_out", "warnings", "missing")}
        if not controls.begin_write(f"Writing {made.path.name}."):
            words = f"Stopped. {made.path.name} was not written."
            return {**row, "status": "stopped", "message": words, "help": ""}
        claim = self.previews.claim(confirmation_id)
        try:
            with self.writing():
                if made.plan is not None:
                    self.files.write(
                        made.plan,
                        made.export.payload if made.replaced else made.export.data,
                        change_id,
                        claim,
                    )
                else:
                    with self.files.factory.begin() as session:
                        claim(session)
                    self._save(made)
        except (OSError, RuntimeError, ValueError) as error:
            return self._after_error(row, made, change_id, error)
        if made.plan is not None:
            row |= {"change_id": change_id, "choices": ["undo"]}
        controls.progress(f"Reading {made.path.name} back.")
        if not _reads_back(made, target.file_format):
            words = (
                f"BeatNeat wrote {made.path.name}, but reading it back gave something else. Look "
                "at the file before you use it."
            )
            return {**row, "status": "interrupted", "message": words, "help": ""}
        after = "Navidrome shows it after its next scan." if target.program == "navidrome" else ""
        words = (
            f"{made.path} was written with {_songs(made.export.written)}. BeatNeat read it back "
            "and compared every song."
        )
        if made.replaced:
            words += (
                " To bring the old file back, open History on the Playlists page and choose Undo."
            )
        return {**row, "status": "applied", "message": words, "help": after}

    def _after_error(
        self, row: Document, made: _Copy, change_id: str, error: Exception
    ) -> Document:
        """The journal covers copies and replacements. Only a new export has no earlier file."""

        _LOG.info("A playlist file was not written: %s", type(error).__name__)
        events = () if made.plan is None else self.files.transactions.store.transaction(change_id)
        change = playlist_file_change(events[-1]) if events else None
        if change is not None and change.state == "open":
            return {
                **row,
                "status": "interrupted",
                "message": change.message,
                "help": "",
                "change_id": change_id,
                "choices": list(change.choices),
            }
        return _refused(row, blocked("refused", detail=error_words(error)))

    def _save(self, made: _Copy) -> None:
        """Write an export beside its place, then give it its name in one step."""

        path, partial = made.path, None
        try:
            with NamedTemporaryFile(dir=path.parent, suffix=".partial", delete=False) as stream:
                partial = Path(stream.name)
                stream.writelines(made.export.payload.chunks())
                stream.flush()
                os.fsync(stream.fileno())
            # ``_made`` read these bytes as another program does. Only they take the place.
            if not _matches_export(partial, made.export):
                raise ValueError(f"{path.name} could not be written.")
            with changing_files():
                if os.name == "nt":
                    partial.rename(path)  # Windows refuses an existing name.
                else:
                    os.link(partial, path)
        except FileExistsError as error:
            raise ValueError(f"There now is a file with the name {path.name}.") from error
        finally:
            if partial is not None:
                partial.unlink(missing_ok=True)


class _Stopped(Exception):
    """No file can be written now. ``found``: what is known of it already."""

    def __init__(self, notice: PlaylistNotice, found: Document | None = None) -> None:
        super().__init__(notice.reason)
        self.notice, self.found = notice, found or {}


# ---- where a file goes ---------------------------------------------------------------------------
def _not_set_up(program: str) -> PlaylistFileRefused:
    return PlaylistFileRefused(replace(blocked("not_set_up", program=program), help=_IN_SETTINGS))


def _export_path(target: CopyTarget) -> Path:
    path = Path(target.path or "")
    if (
        not path.is_absolute()
        or ".." in path.parts
        or path.suffix.lower() != f".{target.file_format}"
        or not path.stem
    ):
        raise ValueError(f"Give the full path of a file that ends in .{target.file_format}.")
    if absolute_media_server_path(str(path)) is None:
        raise refuse("bad_name", name=path.name)
    if not path.parent.is_dir():
        raise refuse("refused", detail=f"The folder {path.parent} is not there.")
    return path


def _copy_path(folder: Path, name: str | None, playlist: str) -> Path:
    if name is None:
        try:
            name = sanitize_windows_segment(playlist)
        except NamingError:
            name = "Playlist"
    path = playlist_file_name(folder, name, ".m3u8")
    if path is None:
        raise refuse("bad_name", name=name)
    return path


def _kodi_block(device: KodiConnection) -> PlaylistNotice | None:
    if not device.enabled or kodi_form_for(device.label, device.mappings) is None:
        return _not_set_up(device.label).notice
    if not device.playlist_folder:
        return blocked("no_playlist_folder", device=device.label)
    return None


def _kodi_device(devices: Sequence[KodiConnection], label: str | None) -> KodiConnection:
    if label is None and len(devices) > 1:
        raise ValueError("Name the Kodi device: " + ", ".join(d.label for d in devices) + ".")
    device = next((d for d in devices if label is None or d.label == label), None)
    if device is None:
        raise _not_set_up(label or "Kodi")
    block = _kodi_block(device)
    if block is not None:
        raise PlaylistFileRefused(block)
    return device


def _kodi_spelling(device: KodiConnection) -> Spelling:
    """The path or address Kodi uses, when BeatNeat reads it back as the same file."""

    form = kodi_form_for(device.label, device.mappings)

    def spell(path: str) -> str | None:
        line = map_network_path(path, device.mappings)
        local = None if line is None or form is None else form.local_path(line)
        same = local is not None and normalize_path(local) == normalize_path(Path(path))
        return line if same else None

    return spell


def _navidrome_folder(
    mappings: Sequence[NavidromePathMapping], folder: str | None, entries: Sequence[PlaylistEntry]
) -> NavidromePathMapping:
    if folder is not None:
        chosen = next(
            (m for m in mappings if normalize_path(m.local_root) == normalize_path(folder)), None
        )
        if chosen is None:
            raise ValueError("Choose one of Navidrome's music folders from Settings.")
        return chosen
    holds: Counter[str] = Counter()
    for entry in entries:
        match = None if entry.path is None else _longest_mapping(entry.path, mappings)
        if match is not None:
            holds[match[0].local_root] += 1
    return max(mappings, key=lambda mapping: holds[mapping.local_root])


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _look_at(path: Path) -> _Replaced:
    if path.is_symlink() or not path.is_file():
        raise refuse("refused", detail=f"{path} is not an ordinary file.")
    try:
        found = stream_sidecar(path).identity
    except (OSError, RuntimeError, ValueError) as error:
        raise refuse("refused", detail=error_words(error)) from error
    return _Replaced(
        found.size_bytes,
        found.sha256_hex,
        datetime.fromtimestamp(found.modified_time_ns / 1e9, UTC).isoformat(),
    )


# ---- documents and words -------------------------------------------------------------------------
_WARNINGS: Final = {
    "whole_file": "This copy plays the whole file instead of the selected part.",
    "options": "This copy leaves out other playback options. It may sound different.",
    "title": "M3U changes letters in this title. Choose M3U8 to keep them.",
}


def _found(made: _Copy) -> Document:
    entries = made.reading.entries
    replaces: Document | None = None
    if made.replaced is not None:
        replaces = {"size_bytes": made.replaced.size, "changed_at": made.replaced.changed_at}
    elif made.plan is not None and made.plan.existing is not None:
        identity = made.plan.existing.identity
        changed = datetime.fromtimestamp(identity.modified_time_ns / 1e9, UTC)
        replaces = {"size_bytes": identity.size_bytes, "changed_at": changed.isoformat()}
    omitted = {song.place: song.reason for song in made.export.left_out}
    changed_titles = set(made.export.changed_places)
    left_out, warnings, missing = [], [], []
    for place, index in enumerate(made.places):
        entry = entries[index]
        playback = entry.playback
        details: Document = {
            "place": place + 1,
            "entry": entry.entry_id,
            "title": entry.title,
            "artist": entry.artist,
            **playback.range_fields(),
        }
        if place in made.missing:
            problem = {
                **details,
                "path": entry.path,
                "reason": "missing",
                "message": "File missing or unavailable on this computer",
            }
            missing.append(problem)
            if place in omitted:
                left_out.append(problem)
                continue
            warnings.append(problem)
        if reason := omitted.get(place):
            left_out.append({**details, "reason": reason, "message": LEFT_OUT_REASONS[reason]})
            continue
        notices = []
        if playback.times and not made.keeps_times:
            notices.append("whole_file")
        elif playback.other_options:
            notices.append("options")
        if place in changed_titles:
            notices.append("title")
        for code in notices:
            warnings.append({**details, "reason": code, "message": _WARNINGS[code]})
    return {
        "path": str(made.path),
        "written": made.export.written,
        "missing": missing,
        "left_out": left_out,
        "warnings": warnings,
        "titles_changed": made.export.titles_changed,
        "replaces": replaces,
    }


def _songs(count: int) -> str:
    return f"{count:,} song{'' if count == 1 else 's'}"


def _question(made: _Copy, target: CopyTarget) -> str:
    words = [f"BeatNeat writes {_songs(made.export.written)} to {made.path}."]
    if target.program == "kodi":
        words[0] = f"BeatNeat writes {_songs(made.export.written)} for {made.place} to {made.path}."
    if made.replaced is not None:
        words.append(
            "This replaces the file that is there now. BeatNeat keeps that one in the recovery "
            "folder."
        )
    elif made.plan is not None and made.plan.existing is not None:
        words.append("This replaces the copy that BeatNeat wrote there before.")
    if made.missing:
        words.append(
            "Files missing or unavailable here: "
            + ", ".join(
                str(made.reading.entries[made.places[i]].path) for i in sorted(made.missing)
            )
        )
    if made.export.left_out:
        words.append(f"It leaves out {_songs(len(made.export.left_out))}.")
    if count := made.export.titles_changed:
        titles = f"{count:,} title{'' if count == 1 else 's'}"
        words.append(f"M3U can't write every letter of {titles}. M3U8 keeps them.")
    words.append(_FOLLOWS_NOT)
    if target.program == "navidrome":
        words.append("Navidrome shows it after its next scan.")
    return " ".join(words)


def _refused(row: Document, notice: PlaylistNotice) -> Document:
    return {**row, "status": "refused", "message": notice.reason, "help": notice.help}


def _matches_export(path: Path, export: PlaylistExport) -> bool:
    try:
        found = stream_sidecar(path, maximum_bytes=export.payload.identity[0]).identity
    except (OSError, RuntimeError, ValueError):
        return False
    return (found.size_bytes, found.sha256_hex) == export.payload.identity


def _reads_back(made: _Copy, file_format: PlaylistFormat) -> bool:
    return _matches_export(made.path, made.export) and reads_in_order(
        made.export.payload, file_format, made.export.paths
    )


__all__ = ["COPY_PROGRAMS", "CopyProgram", "CopyTarget", "PlaylistCopies"]
