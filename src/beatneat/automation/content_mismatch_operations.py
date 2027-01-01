"""``library.content_mismatch.audit``: files whose bytes are another format than their name says
(0.7.90 part B).

Example: a few files of one album were MP4/AAC under ``.mp3`` names. The scan read them as MP3 files
without an ID3 tag, the integrity audit called them damaged (no MPEG audio header), research worked
from the fingerprint alone, and a write was refused at the end ("not a verified MPEG Layer III
file"). Since 0.7.90 the scan reads such a file with its real container's reader
(``audio.media.inspect_media``), the integrity audit audits it as that container with the attention
finding ``extension_content_mismatch``, and every writer refuses it with the rename that makes it
writable. This read-only audit lists them: each current Library file of the scope (``paths``,
``roots``, else the whole Library) has its first bytes read (``audio.media.sniff_container``: at
most two 4 KiB reads; ``workers`` at once) and is listed when they are another container than its
extension names, with the extension its content needs (``.m4a`` for MP4) and whether a file of that
name already exists. As an operation run it reports its position and stops between files.

0.8.62 (0.8.61's shared controls: Start, Pause, Continue and Cancel, no Stop): the audit saves its
position between two chunks of files (the files read in their sorted order, the last path read and
what it found), through the run's checkpoint hooks (``RunSpec.hooks`` ``checkpoint``), so a Pause
keeps it in the run's record, across a restart too, and Continue reads on after the last file read,
neither repeating nor skipping one (a file added before that place since is left for the next
audit). Cancel discards it, and a position for another scope or another ``matroska_rename_to_mka``
is not used (the audit starts over). The desktop's tool keeps the same position for its Continue.
No argument was added: the position travels in the run, never in the request.

0.8.x (unreleased; part C: AAC audio stored under an .mp3 name is renamed):
``library.content_mismatch.rename.preview`` / ``.execute`` / ``.undo``
(:class:`ContentMismatchRename`) rename such a file to its content's extension in the same folder
(``.m4a`` for MP4/AAC), never over an existing file, under the setting ``content_mismatch_files``
(``rename``, the default, or ``leave``). The rename is the filename-only transaction every rename
uses (``FilenameRenameService``: a verified backup, the journal ``filename_rename_events``, the
inventory's path history, recovery and Undo; naming template ``content-extension:v1``), inside
the Plex playlist carry's scope, so the file's static playlist entries and
(``plex_rename_user_data_carry``) its Plex stars, plays, collections and labels follow it to the
new Plex item. The renamed file is then scanned and audited again as its real container, and Plex
is synchronized when its synchronization is automatic. MPEG Layer II audio under an ``.mp3`` name
is never renamed here: ruling (dj) converts it (``library.mp2_in_mp3.preview``), renaming it to
``.mp2`` only when the conversion is impossible. A content no Library format reads (WAV, raw AAC)
is not renamed either: the file would leave the Library.

0.8.62 (``matroska_rename_to_mka``, off by default): a second kind of proposal, ``mka_name``.
Plex, Jellyfin, Emby and Navidrome skip ``.webm`` files and audio-only ``.mkv`` files in a music
library and add the same file named ``.mka`` (``application/mka_names``). While the setting is
on, the audit also lists each ``.webm`` and ``.mkv`` file whose bytes are Matroska or WebM and
whose every track is audio (``audio.matroska_media.has_only_audio_tracks``), with its ``.mka``
name in the same folder; the rename renames it the same way (a plain rename: WebM is Matroska).
A file with a video or subtitle track, or whose tracks cannot be read, is never proposed. Every
item says its ``kind`` (``content_mismatch`` or ``mka_name``). For both kinds a name is never
proposed when a file holds it (in any letter case on Windows), a current Library record holds
it, or another proposal of the listing or the preview would take it too.

0.8.62 (T0994): every file whose bytes are Matroska or WebM, whatever its name (a Matroska video
named ``.mp3`` too), passes the same track check before either kind of rename
(:func:`matroska_hold`): a file with a track that is not audio is never renamed (it is a read-only
Library row), nor one whose tracks cannot be read. The audit lists such a misnamed file without a
rename step, and the sibling check never counts it as wanting a name.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application import gui_yield
from beatneat.application.filename_rename import (
    CONTENT_EXTENSION_TEMPLATE,
    FilenameRenameError,
    FilenameRenameService,
    extension_changes_plan,
)
from beatneat.application.home_overview import plural
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mka_names import MKA_SUFFIX, is_renamed_name, mka_path
from beatneat.application.mka_names import REASON as MKA_REASON
from beatneat.application.move_warnings import preview_moves
from beatneat.application.playlist_file_updates import (
    PlaylistProblem,
    PlaylistReview,
    problems_needing_choice,
    review_library_playlist_review,
)
from beatneat.application.taken_names import TakenNames
from beatneat.audio.formats import WEBM, media_format_for_path
from beatneat.audio.matroska_media import has_only_audio_tracks
from beatneat.audio.media import (
    content_mismatch,
    is_supported_media_path,
    read_container,
    sniff_container,
)
from beatneat.automation.leveling_review import GONE
from beatneat.db.inventory_selection import InventorySelection, SelectionCancelled
from beatneat.db.left_out_files import UNUSABLE_STATES, LeftOut, left_out_scope
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.filesystem.path_identity import library_key

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.db.engine import SessionFactory

OPERATION: Final = "library.content_mismatch.audit"
RENAME_PREVIEW_OPERATION: Final = "library.content_mismatch.rename.preview"
RENAME_EXECUTE_OPERATION: Final = "library.content_mismatch.rename.execute"
RENAME_UNDO_OPERATION: Final = "library.content_mismatch.rename.undo"
MAX_RENAME_PATHS: Final = 256
MP2_OPERATION: Final = "library.mp2_in_mp3.preview"
MAX_ROOTS: Final = 256
MAX_LIMIT: Final = 5_000
MAX_WORKERS: Final = 16
_CHUNK: Final = 256
# 0.8.62: the audit's saved position (see the module): its version, and how often it is saved while
# the audit runs (it is always saved when the audit pauses).
# 2 (0.9.9): it also holds the files nothing is known of. An older position starts over.
_CHECKPOINT_VERSION: Final = 2
_CHECKPOINT_SECONDS: Final = 1.0
_QUERY_CHUNK: Final = 500
# 0.9.9: so many of the files that nothing is known of are named; all are counted.
_NAMED: Final = 1_000
# 0.8.62: the two kinds of proposal (see the module).
CONTENT_KIND: Final = "content_mismatch"
MKA_KIND: Final = "mka_name"
# 0.8.62: why a rename waits while a local playlist that may name a file cannot be checked.
PLAYLIST_REFUSAL: Final = (
    "A local playlist that may name these files cannot be checked, so nothing is renamed. "
    "Fix or move that playlist, or turn off Update matching M3U and M3U8 entries in Settings, "
    "then preview again."
)


class ContentMismatchAudit:
    """``library.content_mismatch.audit`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _files(
        self,
        paths: Sequence[Path] | None,
        roots: Sequence[Path] | None,
        left_out: LeftOut,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[list[str], int]:
        """The current Library files of the scope (supported extensions), and how many named
        paths are not current Library files. ``left_out`` counts those of the scope that the last
        scan left out (0.9.9, ``db/left_out_files``)."""

        record = InventoryRecordModel
        found: list[str] = []
        unknown = 0
        with self._service.session_factory() as session:
            if paths is not None:
                scope = InventorySelection(paths, is_cancelled)
                query = select(
                    record.path, record.normalized_path, record.status, record.error_message
                )
                for path, _normalized, status, message in scope.rows(session, query):
                    if status in UNUSABLE_STATES:
                        unknown += 1
                        if is_supported_media_path(path):
                            left_out.add(path, status, message)
                        continue
                    found.append(str(path))
                unknown += scope.unknown
            else:
                prefixes = (
                    None
                    if roots is None
                    # 0.9.9: a mapped drive's folder may be named by its share.
                    else [library_key(root).rstrip("\\/") for root in roots]
                )

                def in_scope(normalized: object) -> bool:
                    key = str(normalized)
                    return prefixes is None or any(
                        key == prefix
                        or key.startswith(prefix + "\\")
                        or key.startswith(prefix + "/")
                        for prefix in prefixes
                    )

                # 0.9.10: without ``roots``, your library alone. A named folder can be any one.
                mine = left_out_scope(session) if prefixes is None else ()
                rows = session.execute(
                    select(record.path, record.normalized_path).where(
                        record.status.not_in(UNUSABLE_STATES), *mine
                    )
                ).yield_per(_QUERY_CHUNK)
                for index, (path, normalized) in enumerate(rows):
                    if index % _QUERY_CHUNK == 0 and is_cancelled and is_cancelled():
                        raise SelectionCancelled
                    gui_yield.pause_for_gui()  # 0.8.35 (part QB): every library row
                    if in_scope(normalized):
                        found.append(str(path))
                # The status has an index, so the few that are left out cost little.
                for path, normalized, status, message in session.execute(
                    select(
                        record.path, record.normalized_path, record.status, record.error_message
                    ).where(record.status.in_(UNUSABLE_STATES), *mine)
                ):
                    gui_yield.pause_for_gui()
                    if in_scope(normalized) and is_supported_media_path(path):
                        left_out.add(path, status, message)
        files = [path for path in found if is_supported_media_path(path)]
        gui_yield.sort_pausing(files)
        return files, unknown

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        roots: Sequence[Path] | None = None,
        limit: int = 200,
        offset: int = 0,
        workers: int = 8,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        checkpoint: Mapping[str, Any] | None = None,
        save_checkpoint: Callable[[dict[str, Any]], None] | None = None,
        restart_count: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if paths is not None and roots is not None:
            raise ValueError("Name paths or roots, not both.")
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if roots is not None and not 1 <= len(roots) <= MAX_ROOTS:
            raise ValueError(f"roots names 1-{MAX_ROOTS} folders.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_LIMIT:
            raise ValueError(f"limit is 1-{MAX_LIMIT:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if isinstance(workers, bool) or not 1 <= int(workers) <= MAX_WORKERS:
            raise ValueError(f"workers is 1-{MAX_WORKERS}.")
        started = time.monotonic()
        with self._service.session_factory() as session:
            left_out = LeftOut.of(session)
        try:
            files, unknown = self._files(paths, roots, left_out, is_cancelled)
        except SelectionCancelled:
            return {
                "status": "stopped",
                "cancelled": True,
                "stop_reason": "cancelled",
                "selected": 0,
                "processed": 0,
                "next_step": None,
            }
        # 0.8.62: audio-only .webm and .mkv files are proposed the .mka name.
        mka = bool(self._service._settings().matroska_rename_to_mka)
        scope = _scope_key(paths, roots, mka)
        position = _Position.restored(checkpoint, scope)
        # 0.8.62: Continue reads on after the last file read (``files`` is in sorted order).
        place = 0 if position is None else bisect.bisect_right(files, position.after or "")
        if position is not None and place != position.checked:
            position, place = None, 0  # 0.9.9: files came or went before the place it stopped at
        if checkpoint is not None and position is None and restart_count is not None:
            restart_count()  # another scope, setting or list of files: the audit starts over
        position = position or _Position()
        mismatched = position.mismatched
        pairs = position.pairs
        mka_left = position.mka_left
        pending = files[place:]
        total = position.checked + len(pending)
        left = left_out.unread  # 0.9.9: part of the scope, and gone through from the start
        stopped = False
        saved_at = time.monotonic()

        def cancelled() -> bool:
            return is_cancelled is not None and is_cancelled()

        def save() -> None:
            nonlocal saved_at
            if save_checkpoint is not None:
                save_checkpoint(position.document(scope, total))
                saved_at = time.monotonic()

        def read(path: str) -> tuple[str, str | None, bool, bool | None]:
            gui_yield.pause_for_gui()  # each lane, before each file
            try:
                content = read_container(path)
            except OSError:
                # 0.9.9: not there, its drive away, or held open by another program.
                return path, None, False, None
            # 0.8.62 (T0994): Matroska bytes under any name a rename could change.
            audio_only = (
                has_only_audio_tracks(path)
                if content == "matroska"
                and (
                    (mka and is_renamed_name(path))
                    or content_mismatch(path, content=content) is not None
                )
                else None
            )
            return path, content, True, audio_only

        with ThreadPoolExecutor(
            max_workers=min(int(workers), max(1, len(pending))),
            thread_name_prefix="content-mismatch",
        ) as pool:
            for start in range(0, len(pending), _CHUNK):
                if cancelled():
                    # A safe point: every file before it is read and counted. Pause keeps it.
                    stopped = True
                    save()
                    break
                for path, content, readable, audio_only in pool.map(
                    read, pending[start : start + _CHUNK]
                ):
                    gui_yield.pause_for_gui()
                    position.checked += 1
                    position.after = path
                    if content is None:
                        # 0.9.9: nothing is known of it, so it is no file with the right name.
                        position.leave(path, "unrecognized" if readable else "unreadable")
                        continue
                    mismatch = content_mismatch(path, content=content)
                    if mismatch is None:
                        if mka and is_renamed_name(path):
                            if audio_only:
                                mismatched.append(_mka_entry(path))
                            elif audio_only is False:
                                mka_left["not_audio_only"] += 1
                            else:
                                mka_left["tracks_unreadable"] += 1
                                position.name(path, "tracks_unreadable")
                        continue
                    pairs[f"{mismatch.extension_format}->{mismatch.content}"] += 1
                    document = mismatch.document(path)
                    suggested = Path(str(document["suggested_path"]))
                    exists = _target_exists(suggested)
                    entry = {
                        "path": path,
                        "kind": CONTENT_KIND,
                        **document,
                        "suggested_path_exists": exists is not False,
                        "suggested_path_unchecked": exists is None,
                        "writable": False,
                    }
                    held = _track_hold(content, audio_only)
                    if held is not None:
                        # 0.8.62 (T0994): a Matroska video (or unreadable tracks) under another
                        # name is listed, never proposed a rename.
                        entry["matroska_tracks"] = held[1].removeprefix("matroska_")
                        entry["message"] = held[2]
                    elif mismatch.content == "mpeg_layer_2":
                        # 0.7.97 part B, ruling dj: converted (or renamed).
                        entry["next_step"] = {
                            "operation": MP2_OPERATION,
                            "arguments": {"paths": [path]},
                        }
                    elif exists is not None and renamable(
                        mismatch.content, mismatch.suggested_suffix
                    ):
                        # 0.8.x (unreleased; part C): content_mismatch_files = rename.
                        entry["next_step"] = {
                            "operation": RENAME_PREVIEW_OPERATION,
                            "arguments": {"paths": [path]},
                        }
                    mismatched.append(entry)
                if time.monotonic() - saved_at >= _CHECKPOINT_SECONDS:
                    save()
                if progress is not None:
                    found = sum(item["kind"] == CONTENT_KIND for item in mismatched)
                    progress(
                        left + position.checked,
                        left + total,
                        f"Read {position.checked:,} of {plural(total, 'file')}; "
                        f"{found:,} mismatched"
                        + (f", {len(mismatched) - found:,} to name .mka." if mka else "."),
                    )
        checked, unreadable = position.checked, position.unreadable
        policy = TakenNames(self._service.session_factory, self._service._settings())
        if policy.explicit:
            for item in mismatched:
                if not item.get("suggested_path_exists") or item.get("suggested_path_unchecked"):
                    continue
                if not _proposed(item) and item["kind"] != MKA_KIND:
                    continue
                source = Path(item["path"])
                taken = Path(item["suggested_path"])
                alternate = policy.alternative(source, taken, source.parent)
                if alternate is not None and not name_taken(alternate):
                    item.update(
                        occupied=str(taken),
                        suggested_path=str(alternate),
                        suggested_path_exists=False,
                        next_step={
                            "operation": RENAME_PREVIEW_OPERATION,
                            "arguments": {"paths": [str(source)]},
                        },
                    )
                    if item["kind"] == MKA_KIND:
                        item["message"] = MKA_REASON
        self._settle_inventory(mismatched)
        self._settle_names(mismatched, mka=mka)
        mka_names = sum(item["kind"] == MKA_KIND for item in mismatched)
        listed = mismatched[int(offset) : int(offset) + int(limit)]
        return {
            "read_only": True,
            "status": "stopped" if stopped else "completed",
            "cancelled": stopped,
            "scope": "paths" if paths is not None else "roots" if roots is not None else "library",
            "settings": {"matroska_rename_to_mka": mka},
            "counts": {
                "files": total,
                "checked": checked,
                "mismatched": len(mismatched) - mka_names,
                # 0.8.62: the .mka names proposed, and the .webm and .mkv files left out.
                "mka_names": mka_names,
                "mka_left_out": dict(mka_left),
                # 0.9.9: the listed files a rename can be previewed for, listed here or not.
                "to_rename": sum(_renames(item) for item in mismatched),
                "unreadable": unreadable,
                # 0.9.9: read, but it starts like no format BeatNeat knows.
                "unrecognized": position.unrecognized,
                # 0.9.9: in the scope, but the last scan did not find or could not read them.
                "left_out": left_out.document(),
                "not_current_inventory": unknown,
                "by_pair": dict(sorted(pairs.items())),
            },
            "items": listed,
            "count": len(listed),
            "offset": int(offset),
            "limit": int(limit),
            "truncated": int(offset) + int(limit) < len(mismatched),
            "paths": [item["path"] for item in listed],
            # 0.9.9: the first files that nothing is known of, and why.
            "not_checked": [*left_out.files, *position.not_checked][:_NAMED],
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "guidance": (
                "Each listed file contains a different format from its extension. A "
                "Library scan can read its tags. Use the suggested extension before "
                "writing it. If an MPEG Layer II file is named as MP3, preview converting "
                "it to a real MP3 instead. While Propose the .mka name for audio-only "
                ".webm and .mkv files is on, a file of kind mka_name is a .webm or .mkv "
                "file whose every track is audio: Plex, Jellyfin, Emby and Navidrome add it "
                "only named .mka, so the same rename proposes that name. A file with a "
                "video or subtitle track, or whose tracks cannot be read, is never "
                "proposed. A file whose new name is taken has no next step."
            ),
        }

    def _settle_names(self, items: list[dict[str, Any]], *, mka: bool) -> None:
        """Mark each proposed name that another listed file, or a Library file beside it that
        the listing does not hold, would take too, and withdraw its rename (0.8.62; both
        kinds)."""

        # 0.8.62 (T0994): a held Matroska file (a video under another name) wants no name.
        keys = Counter(
            normalize_path(Path(str(item["suggested_path"])))
            for item in items
            if "matroska_tracks" not in item
        )
        listed = {normalize_path(Path(str(item["path"]))) for item in items}
        for item in items:
            key = normalize_path(Path(str(item["suggested_path"])))
            item["suggested_path_claimed"] = keys[key] > 1 or (
                _proposed(item)
                and _claiming_sibling(
                    self._service.session_factory,
                    Path(str(item["path"])),
                    Path(str(item["suggested_path"])),
                    mka=mka,
                    listed=listed,
                )
                is not None
            )
            if item["suggested_path_claimed"] and _proposed(item):
                del item["next_step"]

    def _settle_inventory(self, items: list[dict[str, Any]]) -> None:
        """Mark each proposed name a current Library record holds (its file may be gone until
        the next scan) and withdraw its rename (0.8.62; both kinds)."""

        keyed = [(normalize_path(Path(str(item["suggested_path"]))), item) for item in items]
        held: set[str] = set()
        keys = sorted({key for key, _item in keyed})
        with self._service.session_factory() as session:
            for start in range(0, len(keys), _QUERY_CHUNK):
                held.update(
                    str(value)
                    for value in session.scalars(
                        select(InventoryRecordModel.normalized_path)
                        .where(
                            InventoryRecordModel.normalized_path.in_(
                                keys[start : start + _QUERY_CHUNK]
                            )
                        )
                        .where(InventoryRecordModel.status != "unavailable")
                    )
                )
        for key, item in keyed:
            item["suggested_path_in_inventory"] = key in held
            if key in held and _proposed(item):
                del item["next_step"]


def _scope_key(paths: Sequence[Path] | None, roots: Sequence[Path] | None, mka: bool) -> str:
    """What a saved position belongs to (0.8.62): the scope and the ``.mka`` setting."""

    named = None if paths is None else sorted(normalize_path(Path(path)) for path in paths)
    folders = None if roots is None else sorted(normalize_path(Path(root)) for root in roots)
    payload = json.dumps({"paths": named, "roots": folders, "mka": mka}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class _Position:
    """Where an audit stands (0.8.62): the files read, the last one, and what it found."""

    checked: int = 0
    after: str | None = None
    unreadable: int = 0
    unrecognized: int = 0
    not_checked: list[dict[str, str]] = field(default_factory=list)
    mismatched: list[dict[str, Any]] = field(default_factory=list)
    pairs: Counter[str] = field(default_factory=Counter)
    mka_left: Counter[str] = field(
        default_factory=lambda: Counter({"not_audio_only": 0, "tracks_unreadable": 0})
    )

    def leave(self, path: str, reason: str) -> None:
        """Count a file that nothing is known of (0.9.9)."""

        if reason == "unreadable":
            self.unreadable += 1
        else:
            self.unrecognized += 1
        self.name(path, reason)

    def name(self, path: str, reason: str) -> None:
        if len(self.not_checked) < _NAMED:
            self.not_checked.append({"path": path, "reason": reason})

    def document(self, scope: str, total: int) -> dict[str, Any]:
        return {
            "version": _CHECKPOINT_VERSION,
            "scope": scope,
            "checked": self.checked,
            "total": total,
            "after": self.after,
            "unreadable": self.unreadable,
            "unrecognized": self.unrecognized,
            "not_checked": [dict(item) for item in self.not_checked],
            "mismatched": json.loads(json.dumps(self.mismatched)),
            "pairs": dict(self.pairs),
            "mka_left": dict(self.mka_left),
        }

    @classmethod
    def restored(cls, document: Mapping[str, Any] | None, scope: str) -> _Position | None:
        """The position ``document`` saved for ``scope``; None: none, or not this audit's."""

        if not isinstance(document, Mapping) or document.get("version") != _CHECKPOINT_VERSION:
            return None
        if document.get("scope") != scope:
            return None
        after, found = document.get("after"), document.get("mismatched")
        counts = [document.get(name) for name in ("checked", "unreadable", "unrecognized")]
        names = document.get("not_checked")
        pairs, left = document.get("pairs"), document.get("mka_left")
        if (
            not isinstance(after, str)
            or not isinstance(found, list)
            or not all(isinstance(count, int) and count >= 0 for count in counts)
            or not isinstance(pairs, Mapping)
            or not isinstance(left, Mapping)
            or not isinstance(names, list)
        ):
            return None
        return cls(
            checked=int(document["checked"]),
            after=after,
            unreadable=int(document["unreadable"]),
            unrecognized=int(document["unrecognized"]),
            not_checked=[dict(item) for item in names if isinstance(item, Mapping)],
            mismatched=[dict(item) for item in found if isinstance(item, Mapping)],
            pairs=Counter({str(key): int(value) for key, value in pairs.items()}),
            mka_left=Counter(
                {"not_audio_only": 0, "tracks_unreadable": 0}
                | {str(key): int(value) for key, value in left.items()}
            ),
        )


type _Hold = tuple[str, str, str]
_NOT_AUDIO_ONLY: Final[_Hold] = (
    "skipped",
    "matroska_not_audio_only",
    "It has a video, subtitle or other track that is not audio: only a file whose every track "
    "is audio is renamed, and a Matroska or WebM video stays as it is.",
)
_UNREADABLE_TRACKS: Final[_Hold] = (
    "refused",
    "matroska_tracks_unreadable",
    "Its tracks cannot be read, so it is not renamed.",
)


def _track_hold(content: str | None, audio_only: bool | None) -> _Hold | None:
    if content != "matroska" or audio_only is True:
        return None
    return _NOT_AUDIO_ONLY if audio_only is False else _UNREADABLE_TRACKS


def matroska_hold(path: str | Path, content: str | None) -> _Hold | None:
    """Why a file is never renamed although its name is another format's (0.8.62, T0994): its
    bytes are Matroska or WebM, whatever its name, and a track is not audio (``skipped``,
    ``matroska_not_audio_only``) or its tracks cannot be read (``refused``,
    ``matroska_tracks_unreadable``). None for every other file. Both kinds of rename, the audit
    and the sibling claims use it, so a Matroska video named .mp3 is never renamed either."""

    if content != "matroska":
        return None
    return _track_hold(content, has_only_audio_tracks(path))


def _proposed(item: dict[str, Any]) -> bool:
    step = item.get("next_step")
    return isinstance(step, dict) and step.get("operation") == RENAME_PREVIEW_OPERATION


def _renames(item: dict[str, Any]) -> bool:
    """Whether a rename can be previewed for a listed file now: also its new name is free on
    disk, where a file may lie that the Library does not know yet (0.9.9)."""

    return _proposed(item) and not item.get("suggested_path_exists")


def name_taken(target: Path) -> bool:
    """Whether a file or folder holds ``target``'s name in its folder (0.8.62): that exact name,
    or on Windows the name in any letter case (a folder Windows reads case-sensitively, or a
    share, may hold ``Song.MKA`` beside ``Song.mka``). A folder that cannot be listed counts
    as taken: nothing is proposed into it."""

    return _target_exists(target) is not False


def _target_exists(target: Path) -> bool | None:
    """None means the destination cannot be checked and must stay blocked."""
    if os.path.lexists(target):
        return True
    if os.name != "nt":
        return False
    wanted = target.name.casefold()
    try:
        with os.scandir(target.parent) as entries:
            return any(entry.name.casefold() == wanted for entry in entries)
    except OSError:
        return None


def _mka_label(path: str | Path) -> str:
    media_format = media_format_for_path(path)
    return "WebM audio only" if media_format is WEBM else "Matroska audio only"


def _mka_entry(path: str) -> dict[str, Any]:
    """The audit's item for an audio-only .webm or .mkv file (0.8.62, kind ``mka_name``)."""

    target = mka_path(Path(path))
    media_format = media_format_for_path(path)
    exists = _target_exists(target)
    taken = exists is not False
    entry: dict[str, Any] = {
        "path": path,
        "kind": MKA_KIND,
        "extension_format": None if media_format is None else media_format.key,
        "content": "matroska",
        "content_label": _mka_label(path),
        "readable_as": "matroska",
        "suggested_suffix": MKA_SUFFIX,
        "suggested_path": str(target),
        "suggested_path_exists": taken,
        "suggested_path_unchecked": exists is None,
        "suggested_path_in_inventory": False,
        "writable": True,
        "message": (
            "The destination folder could not be checked."
            if exists is None
            else f"The name {target.name} is already taken; nothing is renamed over it."
            if taken
            else MKA_REASON
        ),
    }
    if not taken:
        entry["next_step"] = {
            "operation": RENAME_PREVIEW_OPERATION,
            "arguments": {"paths": [path]},
        }
    return entry


def renamable(content: str, suggested_suffix: str) -> bool:
    """Whether ``library.content_mismatch.rename`` renames a file of this content: a container a
    Library format reads under its own extension; never MPEG Layer II audio (ruling dj converts
    it) nor a content the Library does not read (WAV, raw AAC), which would leave the Library."""

    return content != "mpeg_layer_2" and is_supported_media_path(f"x{suggested_suffix}")


class ContentMismatchRename:
    """``library.content_mismatch.rename.*`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _backup(self) -> Path | None:
        settings = self._service._settings()
        if not settings.backup_directory:
            return None
        return Path(str(settings.backup_directory)).expanduser().resolve(strict=False)

    def preview(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Each named file's content, its new name and whether it can be renamed now, bound
        into a confirmation id (read-only).

        0.8.62: while ``playlist_files_follow_changes`` is on (0.8.60's local playlist files),
        the exact M3U and M3U8 lines that name a ready file follow it to its new name
        (``playlist_edits``), bound into the confirmation and restored by Undo. A playlist that
        may name one but cannot be checked (``playlist_problems``) holds the whole rename: this
        rename has no way to leave a playlist unchanged. 0.8.64: a library folder the search
        could not look in is listed there too, and holds nothing."""

        return self._preview(paths)[0]

    def _preview(self, paths: Sequence[Path]) -> tuple[dict[str, Any], PlaylistReview]:
        if not 1 <= len(paths) <= MAX_RENAME_PATHS:
            raise ValueError(f"{RENAME_PREVIEW_OPERATION} takes 1-{MAX_RENAME_PATHS} paths.")
        service = self._service
        found = service._library_records([Path(path) for path in paths], maximum=MAX_RENAME_PATHS)
        settings = service._settings()
        mode = settings.content_mismatch_files
        mka = bool(settings.matroska_rename_to_mka)
        backup = self._backup()
        items = [
            # 0.9.10: a file that was renamed or moved since the check; the others go on.
            {"path": str(path), "status": "refused", "reason": "not_in_library", "message": GONE}
            if record is None
            else self._item(Path(record.path), mode=mode, mka=mka, backup=backup)
            for path, record in found
        ]
        _refuse_claimed(items)
        self._refuse_sibling_claims(items, mka=mka)
        ready = [item for item in items if item["status"] == "ready"]
        playlists = self._playlists(ready, follow=bool(settings.playlist_files_follow_changes))
        capacity = None
        if ready and backup is not None:
            from beatneat.automation.serialization import jsonable

            capacity = jsonable(
                service._recovery_capacity(
                    backup,
                    planned_file_count=len(ready) + len(playlists.edits),
                    planned_bytes=sum(int(item["size_bytes"]) for item in ready)
                    + sum(edit.original.identity.size_bytes for edit in playlists.edits),
                    reserve=False,
                )
            )
        edits = [edit.document() for edit in playlists.edits]
        # 0.8.64: shown with their kind; only a playlist that cannot be checked holds the
        # rename (a library folder the search could not look in is listed for information).
        problems = [problem.display_document() for problem in playlists.problems]
        holding = bool(problems_needing_choice(playlists.problems))
        document: dict[str, Any] = {
            **preview_moves(
                settings, ((item["path"], item["target_path"]) for item in ready if not holding)
            ),
            "items": items,
            "files": [{"path": item["path"], "target_path": item["target_path"]} for item in ready],
            "count": len(items),
            "ready_count": len(ready),
            "refused": [item for item in items if item["status"] == "refused"],
            "skipped": [item for item in items if item["status"] == "skipped"],
            "settings": {
                "content_mismatch_files": mode,
                "matroska_rename_to_mka": mka,
                "playlist_files_follow_changes": bool(settings.playlist_files_follow_changes),
            },
            "recovery_capacity": capacity,
            "playlist_edits": edits,
            "playlist_problems": problems,
            # 0.8.64: plain lines that need no confirmation, such as a Kodi device whose
            # playlist files weren't checked.
            "playlist_notes": [note.document() for note in playlists.notes],
            "confirmation_id": (
                _rename_confirmation(ready, mode, mka, edits) if ready and not holding else None
            ),
            "executable": bool(ready) and not holding,
            "media_changed": False,
        }
        if ready and holding:
            document["playlist_refusal"] = PLAYLIST_REFUSAL
        return document, playlists

    def _playlists(self, ready: Sequence[dict[str, Any]], *, follow: bool) -> PlaylistReview:
        """The local playlist lines that follow the ready renames (0.8.62), and the playlists
        that may name one but cannot be checked; none while the setting is off."""

        if not ready or not follow:
            return PlaylistReview()
        moving: dict[Path, Path | None] = {
            Path(str(item["path"])): Path(str(item["target_path"])) for item in ready
        }
        try:
            return review_library_playlist_review(self._service.session_factory, moving)
        except ValueError as error:
            return PlaylistReview(problems=(PlaylistProblem(None, str(error)[:300]),))

    def _item(self, path: Path, *, mode: str, mka: bool, backup: Path | None) -> dict[str, Any]:
        item: dict[str, Any] = {"path": str(path)}
        if not os.path.isfile(path):
            return {**item, "status": "refused", "reason": "unavailable"}
        content = sniff_container(path)
        mismatch = content_mismatch(path, content=content)
        if mismatch is None:
            if is_renamed_name(path):
                return self._mka_item(path, content=content, mka=mka, backup=backup)
            return {**item, "status": "skipped", "reason": "not_mismatched"}
        # 0.8.62 (T0994): Matroska bytes under another name pass the same track check as the
        # .mka proposals before any rename.
        held = matroska_hold(path, content)
        document = mismatch.document(path)
        item.update(
            kind=CONTENT_KIND,
            content=mismatch.content,
            content_label=mismatch.content_label,
            extension_format=mismatch.extension_format,
            readable_as=document["readable_as"],
            target_path=str(document["suggested_path"]),
        )
        if held is not None:
            status, reason, message = held
            return {**item, "status": status, "reason": reason, "message": message}
        if mismatch.content == "mpeg_layer_2":
            # Ruling (dj): converted to a real MP3; renamed to .mp2 only when that is impossible.
            return {
                **item,
                "status": "skipped",
                "reason": "mpeg_layer_2",
                "message": (
                    "MPEG Layer II audio is converted to a real MP3 by library.mp2_in_mp3 "
                    "(renamed to .mp2 only when the conversion is impossible)."
                ),
                "next_step": {"operation": MP2_OPERATION, "arguments": {"paths": [str(path)]}},
            }
        if not renamable(mismatch.content, mismatch.suggested_suffix):
            return {
                **item,
                "status": "skipped",
                "reason": "content_not_in_library_formats",
                "message": (
                    f"{mismatch.content_label} under its own extension would leave the Library; "
                    "convert it instead."
                ),
            }
        if mode != "rename":
            return {
                **item,
                "status": "refused",
                "reason": "content_mismatch_files_leave",
                "message": (
                    "The Files named as another format setting leaves these files as they are."
                ),
            }
        return self._ready(item, path, Path(str(document["suggested_path"])), backup)

    def _mka_item(
        self, path: Path, *, content: str | None, mka: bool, backup: Path | None
    ) -> dict[str, Any]:
        """A .webm or .mkv file whose bytes are no other format (0.8.62, kind ``mka_name``):
        ready only while ``matroska_rename_to_mka`` is on and every track is audio."""

        target = mka_path(path)
        media_format = media_format_for_path(path)
        item: dict[str, Any] = {
            "path": str(path),
            "kind": MKA_KIND,
            "content": "matroska",
            "content_label": _mka_label(path),
            "extension_format": None if media_format is None else media_format.key,
            "readable_as": "matroska",
            "target_path": str(target),
            "reason_text": MKA_REASON,
        }
        if not mka:
            return {
                **item,
                "status": "refused",
                "reason": "matroska_rename_to_mka_off",
                "message": (
                    "Settings leave .webm and .mkv names as they are (matroska_rename_to_mka)."
                ),
            }
        # 0.8.62 (T0994): the track check every Matroska rename passes (``matroska_hold``).
        held = matroska_hold(path, content) if content == "matroska" else _UNREADABLE_TRACKS
        if held is not None:
            status, reason, message = held
            return {**item, "status": status, "reason": reason, "message": message}
        return self._ready(item, path, target, backup)

    def _ready(
        self, item: dict[str, Any], path: Path, target: Path, backup: Path | None
    ) -> dict[str, Any]:
        """``item`` ready to rename to ``target``, or refused: no backup folder, a name a file
        (any letter case on Windows) or a current Library record holds, or unreadable bytes."""

        if backup is None:
            return {**item, "status": "refused", "reason": "no_backup_directory"}
        if name_taken(target):
            settings = self._service._settings()
            alternative = TakenNames(self._service.session_factory, settings).alternative(
                path, target, path.parent
            )
            if alternative is not None:
                item.update(
                    occupied=str(target),
                    target_path=str(alternative),
                    ask=settings.tranche_filename_collisions == "ask",
                )
                target = alternative
        with self._service.session_factory() as session:
            occupant = InventoryRepository(session).get_by_path(target)
        if name_taken(target) or (occupant is not None and occupant.status != "unavailable"):
            return {
                **item,
                "status": "refused",
                "reason": "target_exists",
                "message": f"The name {target.name} is already taken; nothing is renamed over it.",
            }
        try:
            identity = capture_source_identity(path)
        except (OSError, ValueError) as error:
            return {**item, "status": "refused", "reason": "unreadable", "error": str(error)[:300]}
        item.update(
            size_bytes=identity.size_bytes,
            modified_time_ns=identity.modified_time_ns,
            sha256=identity.sha256_hex,
        )
        return {**item, "status": "ready"}

    def _refuse_sibling_claims(self, items: list[dict[str, Any]], *, mka: bool) -> None:
        """Refuse every ready item whose new name a Library file beside it, outside this
        preview, would be proposed too (0.8.62: ``song.webm`` previewed alone while
        ``song.mkv`` waits in the audit's list): the audit proposes neither, so neither is
        renamed. Only a file of the same name in another letter case or extension can want the
        same name."""

        selected = {normalize_path(Path(str(item["path"]))) for item in items}
        for index, item in enumerate(items):
            if item["status"] != "ready":
                continue
            target = Path(str(item["target_path"]))
            sibling = _claiming_sibling(
                self._service.session_factory,
                Path(str(item["path"])),
                target,
                mka=mka,
                listed=selected,
            )
            if sibling is None:
                continue
            items[index] = {
                **item,
                "status": "refused",
                "reason": "target_claimed",
                "message": f"{sibling.name} beside it would be proposed the name "
                f"{target.name} too; neither is renamed.",
            }

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Rename every ready file of an unchanged preview in one filename-only transaction."""

        del is_cancelled  # one transaction: complete or rolled back
        current, playlists = self._preview(paths)
        if current.get("playlist_refusal"):
            raise ValueError(str(current["playlist_refusal"]))
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current rename preview.")
        service = self._service
        backup = self._backup()
        if backup is None:
            raise ValueError("Settings name no backup directory.")
        ready = [item for item in current["items"] if item["status"] == "ready"]
        if progress is not None:
            progress(0, len(ready), "Renaming")
        plan = extension_changes_plan(
            service.session_factory,
            [(Path(str(item["path"])), Path(str(item["target_path"])).suffix) for item in ready],
            backup_root=backup,
            naming_template=CONTENT_EXTENSION_TEMPLATE,
            reviewed_targets={Path(item["path"]): Path(item["target_path"]) for item in ready},
            playlist_edits=playlists.edits,
        )
        service._require_recovery_capacity(
            service._recovery_capacity(
                backup, planned_file_count=plan.file_count, planned_bytes=plan.backup_bytes
            )
        )
        bound = {normalize_path(Path(str(item["path"]))): str(item["sha256"]) for item in ready}
        if any(
            bound.get(normalize_path(member.source.path)) != member.source.sha256_hex
            for member in plan.members
        ):
            raise FilenameRenameError("A file changed after the preview.")
        service.require_tags_read_by_navidrome([member.source.path for member in plan.members])
        with service._plex_playlists().scope(
            [member.source.path for member in plan.members],
            operation_kind="library.content_mismatch.rename",
        ) as playlist_carry:
            receipt = FilenameRenameService(service.session_factory).execute(
                plan, confirmation_id=plan.plan_id
            )
            for member in receipt.plan.members:
                playlist_carry.moved(member.source.path, member.target_path)
        targets = [member.target_path for member in receipt.plan.members]
        registration = self._register(targets)
        result: dict[str, Any] = {
            "operation_id": receipt.operation_id,
            "file_count": len(receipt.plan.members),
            "renamed_count": len(receipt.plan.members),
            "changes": [
                {"source": str(member.source.path), "target": str(member.target_path)}
                for member in receipt.plan.members
            ],
            # 0.8.62: the local playlist lines that followed the files (Undo restores them).
            "playlist_edits": [edit.document() for edit in receipt.plan.playlist_edits],
            "registration": registration,
            "not_ready": [item for item in current["items"] if item["status"] != "ready"],
            # 0.8.62: how many renames of each kind (content_mismatch, mka_name).
            "kinds": dict(Counter(str(item["kind"]) for item in ready)),
            "mp3_bytes_changed": False,
            "media_changed": True,
            "undo": {
                "available": True,
                "operation": RENAME_UNDO_OPERATION,
                "operation_id": receipt.operation_id,
                "arguments": {"operation_id": receipt.operation_id},
            },
        }
        plex_sync = service._automatic_plex_after_apply(targets, scan_required=True)
        if plex_sync is not None:
            result["plex_sync"] = plex_sync
        carry = playlist_carry.summary()
        if carry is not None:
            result["playlist_carry"] = carry
        if progress is not None:
            progress(len(ready), len(ready), "done")
        return result

    def _register(self, paths: Sequence[Path]) -> dict[str, Any]:
        """Scan the renamed (or restored) files again as their real container and audit them."""

        service = self._service
        outcome: dict[str, Any] = {}
        steps: tuple[tuple[str, Callable[[], object]], ...] = (
            ("scan", lambda: service.scan(selected_files=list(paths), after_write=True)),
            ("integrity_audit", lambda: service.integrity_audit(list(paths))),
        )
        for name, step in steps:
            try:
                step()
                outcome[name] = "done"
            except Exception as error:  # reported; the rename stands
                outcome[name] = f"{type(error).__name__}: {error}"[:300]
        return outcome

    def undo(self, operation_id: str) -> dict[str, Any]:
        """Put every file of one content-mismatch rename back to its former name."""

        service = self._service
        committed = FilenameRenameService(service.session_factory).committed_receipt(operation_id)
        if committed.plan.naming_template != CONTENT_EXTENSION_TEMPLATE:
            raise ValueError(
                "Use Undo rename for this earlier rename. This undo is for a file renamed "
                "to match its format."
            )
        undone = service.undo_filename_rename(operation_id, synchronize_plex=False)
        restored = [Path(path) for path in undone.get("restored_paths", [])]
        undone["registration"] = self._register(restored) if restored else {}
        plex_sync = service._automatic_plex_after_apply(restored, scan_required=True)
        if plex_sync is not None:
            undone["plex_sync"] = plex_sync
        undone["media_changed"] = True
        return undone


def _claiming_sibling(
    session_factory: SessionFactory, source: Path, target: Path, *, mka: bool, listed: set[str]
) -> Path | None:
    """A current Library file beside ``source`` (its stem in any letter case, another
    extension), not among ``listed``, that would be proposed ``target`` too (0.8.62)."""

    stem = source.stem.casefold()
    try:
        with os.scandir(source.parent) as entries:
            names = sorted(
                entry.name
                for entry in entries
                if entry.name != source.name
                and Path(entry.name).stem.casefold() == stem
                and is_supported_media_path(entry.name)
            )
    except OSError:
        return None
    wanted = normalize_path(target)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        for name in names:
            sibling = source.parent / name
            if normalize_path(sibling) in listed:
                continue
            record = inventory.get_by_path(sibling)
            if record is None or record.status in UNUSABLE_STATES:
                continue
            proposed = _proposed_name(sibling, mka=mka)
            if proposed is not None and normalize_path(proposed) == wanted:
                return sibling
    return None


def _proposed_name(path: Path, *, mka: bool) -> Path | None:
    """The name the audit proposes for ``path`` (either kind), else None."""

    content = sniff_container(path)
    mismatch = content_mismatch(path, content=content)
    if mismatch is not None:
        if mismatch.content == "mpeg_layer_2" or not renamable(
            mismatch.content, mismatch.suggested_suffix
        ):
            return None
        if matroska_hold(path, content) is not None:
            return None  # 0.8.62 (T0994): a Matroska video under another name wants no name
        return Path(str(mismatch.suggested_path(path)))
    if mka and content == "matroska" and is_renamed_name(path) and has_only_audio_tracks(path):
        return mka_path(path)
    return None


def _refuse_claimed(items: list[dict[str, Any]]) -> None:
    """Refuse every ready item whose new name another ready item of the preview takes too
    (0.8.62: ``song.webm`` and ``song.mkv`` both want ``song.mka``): neither is renamed."""

    keys = Counter(
        normalize_path(Path(str(item["target_path"])))
        for item in items
        if item["status"] == "ready"
    )
    for index, item in enumerate(items):
        if item["status"] != "ready" or keys[normalize_path(Path(str(item["target_path"])))] < 2:
            continue
        name = Path(str(item["target_path"])).name
        items[index] = {
            **item,
            "status": "refused",
            "reason": "target_claimed",
            "message": f"Another file of this rename would take the name {name} too; neither "
            "is renamed.",
        }


def _rename_confirmation(
    items: Sequence[dict[str, Any]],
    mode: str,
    mka: bool,
    playlist_edits: Sequence[dict[str, Any]] = (),
) -> str:
    bound = [
        {
            "path": item["path"],
            "kind": item["kind"],
            "target": item["target_path"],
            "sha256": item["sha256"],
            "size_bytes": item["size_bytes"],
            "modified_time_ns": item["modified_time_ns"],
        }
        for item in items
    ]
    document: dict[str, Any] = {"mode": mode, "matroska_rename_to_mka": mka, "items": bound}
    if playlist_edits:
        # 0.8.62: the exact local playlist lines that follow the files.
        document["playlist_edits"] = list(playlist_edits)
    payload = json.dumps(document, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "CONTENT_KIND",
    "MAX_RENAME_PATHS",
    "MKA_KIND",
    "OPERATION",
    "RENAME_EXECUTE_OPERATION",
    "RENAME_PREVIEW_OPERATION",
    "RENAME_UNDO_OPERATION",
    "ContentMismatchAudit",
    "ContentMismatchRename",
    "name_taken",
    "renamable",
]
