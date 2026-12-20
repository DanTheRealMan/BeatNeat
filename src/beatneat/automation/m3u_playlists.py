"""A local playlist becomes one new static Plex playlist after an exact preview."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unicodedata import normalize

from sqlalchemy.exc import IntegrityError

from beatneat.application.batch_planning import plan_digest
from beatneat.application.m3u_import import PlaylistMatches, match_playlist, playlist_unchanged
from beatneat.application.plex_integration import (
    PlaylistIdentity,
    PlexClient,
    PlexIntegrationError,
    PlexListingChangedError,
    PlexPathMapper,
    PlexPlaylistItem,
)
from beatneat.application.static_plex_playlist import (
    MAX_NEW_PLAYLIST_ITEMS,
    PlaylistEdit,
    edit_static_playlist,
    validate_playlist_order,
)
from beatneat.automation.playlist_recovery import (
    close_missing,
    keep_playlist,
    remove_verified_playlist,
)
from beatneat.automation.plex_playlist_operations import playlist_writer
from beatneat.automation.plex_playlist_recipes import (
    PlexPlaylistRecipes,
    _cancelled,
    _ignore_progress,
    _write_directly,
)
from beatneat.db.m3u_previews import M3uPreviews
from beatneat.db.plex_repair_journal import PLAYLIST_RECIPE_SPEC, NewJournalEvent, RepairJournal
from beatneat.db.writer_lease import WriterLease, WriterLeaseUnavailableError
from beatneat.domain.playlist_files import contains_playlist_control

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type Document = dict[str, Any]
type Items = tuple[PlexPlaylistItem, ...]
type Progress = Callable[[str], None]
type Position = Callable[[int, int, str], None]
type Begin = Callable[[str], bool]

_OPERATION = "plex.playlists.m3u."
_CHANGED = "The playlist or its songs have changed. Undo left the playlist alone."
_WAIT = "BeatNeat's other playlist work waits until then."


@dataclass(frozen=True, slots=True)
class _Plan:
    client: PlexClient
    machine: str
    scope: str
    library: str
    matches: PlaylistMatches
    report: Document


class _ScanCancelled(Exception):
    pass


def _name_key(name: str) -> str:
    return normalize("NFKC", name.strip()).casefold()


def _taken(name: str, existing: tuple[PlaylistIdentity, ...]) -> str | None:
    names = {_name_key(item.title) for item in existing}
    if _name_key(name) not in names:
        return None
    number = 2
    while True:
        suffix = f" ({number})"
        candidate = name[: 120 - len(suffix)].rstrip() + suffix
        if _name_key(candidate) not in names:
            return candidate
        number += 1


def _identity(client: PlexClient, key: str) -> PlaylistIdentity | None:
    return next((row for row in client.playlist_inventory() if row.rating_key == key), None)


def _digest(items: Items) -> str:
    return plan_digest([(i.playlist_item_id, i.rating_key) for i in items])


def _recorded_prefix(saved: Document, items: Items) -> bool:
    """A PUT can land in full or in part even if both its reply and read-back are lost."""
    count = saved["tracks"]
    adding = saved.get("adding", [])
    return (
        count <= len(items) <= count + len(adding)
        and len({row.playlist_item_id for row in items}) == len(items)
        and _digest(items[:count]) == saved["order"]
        and [row.rating_key for row in items[count:]] == adding[: len(items) - count]
    )


def _checkpoint(header: PlaylistIdentity, items: Items) -> Document:
    return {
        "playlist_key": header.rating_key,
        "stable": header.stable_digest,
        "order": _digest(items),
        "tracks": len(items),
    }


def _require_lease(lease: WriterLease) -> None:
    if not lease.renew():
        raise WriterLeaseUnavailableError("The BeatNeat writer lease was lost.")


def _event(change: str, scope: str, phase: str, document: Document) -> NewJournalEvent:
    return NewJournalEvent(change, phase, change, scope, "Plex playlist from M3U", document)


def _omissions(entries: list[Document]) -> Iterator[list[Document]]:
    """Leave room for the checkpoint in each 64 KB journal event, even with long paths."""
    chunk: list[Document] = []
    size = 0
    for row in entries:
        if row["position"] is not None:
            continue
        skipped = {k: row[k] for k in ("line", "path", "outcome", "reason")}
        length = len(json.dumps(skipped, ensure_ascii=False).encode()) + 1
        if chunk and size + length > 60_000:
            yield chunk
            chunk, size = [], 0
        if length > 60_000:
            # An unsupported line can be almost as long as the entire M3U.
            # Even an escaped control uses at most six JSON bytes per character.
            path = skipped["path"]
            for start in range(0, len(path), 9_000):
                yield [{**skipped, "path": path[start : start + 9_000], "offset": start}]
            continue
        chunk.append(skipped)
        size += length
    if chunk:
        yield chunk


class M3uPlaylists:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.previews = M3uPreviews(service.session_factory)
        self.journal = RepairJournal(service.session_factory, PLAYLIST_RECIPE_SPEC)

    @staticmethod
    def _basis(scope: str, library: str, mapper: PlexPathMapper, result: PlaylistMatches) -> str:
        return plan_digest(
            [
                scope,
                library,
                str(mapper.windows_root),
                str(mapper.plex_root),
                result.source.document(),
                result.evidence,
                result.plex_paths,
            ]
        )

    def _plan(
        self,
        path: str,
        name: str | None,
        allow_missing: bool,
        progress: Progress,
        is_cancelled: Callable[[], bool] | None,
        position: Position | None = None,
    ) -> _Plan | None:
        source = Path(path)
        title = (source.stem if name is None else name).strip(" ")
        if not title.strip() or len(title) > 120 or contains_playlist_control(title):
            raise ValueError("Choose a name of up to 120 characters on one line.")
        settings, client, mapper = self.service._configured_plex()
        library = settings.plex_library_key
        if not library:
            raise ValueError("Choose a Plex music library in Settings.")
        machine, scope = PlexPlaylistRecipes._server(client)

        def check(message: str) -> None:
            if is_cancelled is not None and is_cancelled():
                raise _ScanCancelled
            progress(message)

        def counted(done: int, total: int) -> None:
            if position is not None:
                position(done, total, f"Checked {done:,} of {total:,} Plex song paths.")

        try:
            check("Checking the playlist file and its songs.")
            result = match_playlist(
                self.service.session_factory,
                client,
                mapper,
                library,
                source,
                progress=check,
                page_progress=counted,
            )
            check("Checking whether the playlist name is free.")
        except _ScanCancelled:
            return None
        except PlexListingChangedError as exc:
            raise ValueError(str(exc)) from exc
        suggestion = _taken(title, client.playlist_inventory())
        count = len(result.order)
        repeats = sum(row["outcome"] == "repeat" for row in result.entries)
        missing = len(result.entries) - count - repeats
        reason = ""
        if suggestion is not None:
            reason = "Plex already has a playlist with that name. Choose a new name."
        elif not count:
            reason = "No songs matched. Check the paths and wait for Plex to scan the songs."
        elif count > MAX_NEW_PLAYLIST_ITEMS:
            reason = (
                f"This playlist has {count:,} different songs. BeatNeat can verify "
                f"up to {MAX_NEW_PLAYLIST_ITEMS:,} songs in one new playlist."
            )
        elif missing and not allow_missing:
            reason = "Some songs did not match. Check the skipped lines before you choose."
        else:
            validate_playlist_order(result.order, new_list=True)
        report = {
            "status": "blocked" if reason else "ready",
            "reason": reason,
            "name": title,
            "suggested_name": suggestion,
            "allow_missing": allow_missing,
            "path": str(source),
            "encoding": result.encoding,
            "entries": result.entries,
            "total": len(result.entries),
            "tracks": count,
            "missing": missing,
            "repeats": repeats,
            "basis": self._basis(scope, library, mapper, result),
        }
        return _Plan(client, machine, scope, library, result, report)

    def preview(
        self,
        *,
        path: str | None = None,
        name: str | None = None,
        allow_missing: bool = False,
        preview_id: str | None = None,
        skipped_only: bool = False,
        offset: int = 0,
        limit: int = 100,
        progress: Progress = _ignore_progress,
        begin_write: Begin = _write_directly,
        is_cancelled: Callable[[], bool] | None = None,
        position: Position | None = None,
    ) -> Document:
        if (
            type(limit) is not int
            or type(offset) is not int
            or not 1 <= limit <= 100
            or offset < 0
            or type(allow_missing) is not bool
            or type(skipped_only) is not bool
        ):
            raise ValueError("Choose 1 to 100 rows and a starting position of zero or more.")
        if preview_id is not None:
            if path is not None or name is not None or allow_missing:
                raise ValueError("For another page, use the preview ID and paging options.")
            report = self.previews.get(preview_id)
        else:
            if not path or offset:
                raise ValueError("Choose a playlist file and start at its first page.")
            plan = self._plan(path, name, allow_missing, progress, is_cancelled, position)
            if plan is None:
                return _cancelled()
            report = plan.report
            with playlist_writer(self.service, _OPERATION + "preview", "M3U preview"):
                if not begin_write("Saving the checked playlist lines."):
                    return _cancelled()
                preview_id = self.previews.issue(report)
        rows = report["entries"]
        if skipped_only:
            rows = [row for row in rows if row["position"] is None]
        return {
            **{k: v for k, v in report.items() if k not in {"entries", "basis"}},
            "skipped_only": skipped_only,
            "first_skipped": next(
                (i for i, row in enumerate(rows) if row["position"] is None), None
            ),
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "entries": rows[offset : offset + limit],
            "preview_id": preview_id,
            "confirmation_id": preview_id if report["status"] == "ready" else None,
        }

    def execute(
        self,
        confirmation_id: str,
        *,
        progress: Progress = _ignore_progress,
        begin_write: Begin = _write_directly,
        is_cancelled: Callable[[], bool] | None = None,
        position: Position | None = None,
    ) -> Document:
        confirmed = self.previews.get(confirmation_id)
        if confirmed["status"] != "ready":
            raise ValueError("This playlist preview still has issues to resolve.")
        plan = self._plan(
            confirmed["path"], confirmed["name"], confirmed["allow_missing"], progress, is_cancelled
        )
        if plan is None:
            return _cancelled()
        if plan.report != confirmed:
            raise ValueError("The playlist preview changed. Preview the file again.")
        change = confirmation_id[:32]
        with playlist_writer(self.service, _OPERATION + "execute", "M3U playlist") as lease:
            # Do not hold the process lock over an entire scan of the music section.
            if not begin_write(f"Creating and checking the new playlist in Plex. {_WAIT}"):
                return _cancelled()
            settings, current, mapper = self.service._configured_plex()
            if (
                settings.plex_library_key != plan.library
                or PlexPlaylistRecipes._server(current)[1] != plan.scope
                or self._basis(plan.scope, plan.library, mapper, plan.matches) != confirmed["basis"]
                or not playlist_unchanged(
                    self.service.session_factory,
                    mapper,
                    Path(confirmed["path"]),
                    plan.matches,
                    progress,
                )
            ):
                raise ValueError("The playlist preview changed. Preview the file again.")
            existing = plan.client.playlist_inventory()
            if _taken(confirmed["name"], existing):
                raise ValueError("Plex already has a playlist with that name. Choose a new name.")
            _require_lease(lease)
            started = {
                "source": "m3u",
                "path": confirmed["path"],
                "title": confirmed["name"],
                "library": plan.library,
                "created": True,
                "encoding": confirmed["encoding"],
                "allow_missing": confirmed["allow_missing"],
                "missing": confirmed["missing"],
                "repeats": confirmed["repeats"],
                "tracks": confirmed["tracks"],
                "plan_digest": confirmation_id[33:],
                "basis": confirmed["basis"],
                "source_file": plan.matches.source.document(),
            }
            try:
                self.journal.append(
                    _event(change, plan.scope, "STARTED", started),
                    project=lambda session: self.previews.consume(
                        session, confirmation_id, plan.report
                    ),
                )
            except IntegrityError as exc:
                raise ValueError(
                    "Finish the previous playlist change on this Plex server first."
                ) from exc
            try:
                return self._create(change, plan, existing, lease, progress, position)
            except PlexIntegrationError:
                entry = self.journal.entry(change)
                return {
                    "status": "interrupted",
                    "change_id": change,
                    "tracks": entry.outcome.get("tracks", 0) if entry else 0,
                    "message": "Plex stopped before the playlist was verified. Check the change "
                    "in Plex playlists before you use Undo.",
                }

    def _create(
        self,
        change: str,
        plan: _Plan,
        existing: tuple[PlaylistIdentity, ...],
        lease: WriterLease,
        progress: Progress,
        position: Position | None,
    ) -> Document:
        client = plan.client
        title = plan.report["name"]
        target = client.create_static_audio_playlist(title)
        key = target.rating_key
        header = _identity(client, key)
        if (
            any(item.rating_key == key for item in existing)
            or target.smart
            or target.title != title
            or header is None
            or not header.static_audio
            or header.title != title
            or header.count != 0
            or client.list_playlist_items(key)
        ):
            raise PlexIntegrationError("Plex did not verify an empty new playlist.")
        receipt = _checkpoint(header, ())
        total = len(plan.matches.order)
        if position is not None:
            position(0, total, f"Adding {total:,} songs to the new playlist. {_WAIT}")
        # Preserve every omitted line in this same entry before the first song is sent.
        self.journal.append_many(
            [
                _event(change, plan.scope, "CREATED", {**receipt, "title": title}),
                *(
                    _event(change, plan.scope, "EDIT_STEP", {**receipt, "omissions": chunk})
                    for chunk in _omissions(plan.matches.entries)
                ),
            ]
        )

        def record(phase: str, **details: Any) -> None:
            self.journal.append(_event(change, plan.scope, phase, {**receipt, **details}))

        def intent(edit: PlaylistEdit) -> None:
            progress(
                f"Sending songs {len(edit.before) + 1:,} to {len(edit.expected):,} "
                f"of {len(plan.matches.order):,}. {_WAIT}"
            )
            if (
                _identity(client, key) != header
                or (not edit.before and client.list_playlist_items(key))
                or PlexPlaylistRecipes._server(client)[1] != plan.scope
            ):
                raise PlexIntegrationError("The playlist changed during creation.")
            _require_lease(lease)
            record("EDIT_STEP", adding=edit.page)

        def observed(edit: PlaylistEdit, items: Items) -> None:
            # Check the reported count and the new entries only. The shared writer
            # rereads the entire order once after all pages have been sent.
            nonlocal header, receipt
            before = len(edit.before)
            checked = _identity(client, key)
            if (
                checked is None
                or checked.stable_digest != receipt["stable"]
                or checked.count != len(items)
                or not checked.static_audio
                or checked.title != title
                or not before <= len(items) <= len(edit.expected)
                or len({row.playlist_item_id for row in items}) != len(items)
                or any(
                    row.rating_key != plan.matches.order[i]
                    or plan.matches.plex_paths[i] not in row.file_paths
                    for i, row in enumerate(items[before:], before)
                )
                or (len(items) == before and checked != header)
            ):
                raise PlexIntegrationError("Plex did not verify the requested playlist page.")
            header = checked
            receipt = _checkpoint(checked, items)
            record("EDIT_STEP", verified=True)
            if position is not None:
                position(
                    len(items), total, f"Plex verified {len(items):,} of {total:,} songs. {_WAIT}"
                )

        result = edit_static_playlist(
            client,
            key,
            plan.machine,
            (),
            plan.matches.order,
            intent,
            append_page=lambda page: client.add_playlist_items(
                key, page, machine_identifier=plan.machine
            ),
            read_page=lambda offset, limit: client.playlist_item_page(
                key, offset=offset, limit=limit
            ),
            observed=observed,
        )
        inventory = client.playlist_inventory()
        if header not in inventory or PlexPlaylistRecipes._server(client)[1] != plan.scope:
            raise PlexIntegrationError("Plex did not verify the complete playlist.")
        same_name = any(
            row.rating_key != key and _name_key(row.title) == _name_key(title) for row in inventory
        )
        record("EDITED", same_name=same_name)
        return {
            "status": "applied",
            "change_id": change,
            "name": title,
            "playlist_key": key,
            "same_name": same_name,
            "message": (
                "Plex has another playlist with the same name. Undo removes only the new one."
                if same_name
                else "Plex verified the new playlist."
            ),
            "tracks": len(result),
            "missing": plan.report["missing"],
            "repeats": plan.report["repeats"],
        }

    def undo(
        self,
        change_id: str,
        *,
        mode: str = "undo",
        confirmation_id: str | None = None,
        progress: Progress = _ignore_progress,
        begin_write: Begin = _write_directly,
    ) -> Document:
        progress("Checking the new Plex playlist and every song in order.")
        with playlist_writer(self.service, _OPERATION + "undo", "M3U playlist Undo") as lease:
            entry = self.journal.entry(change_id)
            if (
                not entry
                or entry.started.get("source") != "m3u"
                or entry.state in {"UNDONE", "ABANDONED"}
            ):
                raise ValueError("There is no available M3U playlist Undo for this change.")
            settings, client, _ = self.service._configured_plex()
            _, scope = PlexPlaylistRecipes._server(client)
            if scope != entry.scope:
                raise ValueError("This playlist belongs to another Plex server.")
            if mode != "undo" or confirmation_id is not None:
                return keep_playlist(
                    self.journal, entry, self.previews, mode, confirmation_id, begin_write
                )
            if settings.plex_library_key != entry.started["library"]:
                raise ValueError(
                    f"This playlist belongs to Plex music library {entry.started['library']}. "
                    "Select that library in Settings before using Undo."
                )
            if entry.state == "STARTED":
                if not begin_write("Closing the interrupted import."):
                    return _cancelled()
                self.journal.append(_event(change_id, scope, "ABANDONED", {}))
                return {
                    "status": "abandoned",
                    "change_id": change_id,
                    "message": "Plex did not confirm a new playlist ID. Check Plex. "
                    "BeatNeat removed nothing.",
                }
            saved = entry.outcome
            key = saved["playlist_key"]
            header = _identity(client, key)
            if header is None:
                return close_missing(
                    self.journal, entry, client, key, PlexPlaylistRecipes._server, begin_write
                )
            if (
                not header.static_audio
                or header.title != entry.started["title"]
                or header.stable_digest != saved["stable"]
            ):
                raise ValueError(_CHANGED)
            items = client.list_playlist_items(key)
            if (
                header.count != len(items)
                or not _recorded_prefix(saved, items)
                or _identity(client, key) != header
            ):
                raise ValueError(_CHANGED)
            if not begin_write("Removing only the checked playlist."):
                return _cancelled()
            _require_lease(lease)
            # Freeze every observed entry ID, including the interrupted page's tail.
            # No unobserved remainder of that page can be accepted on a retry.
            checked = _checkpoint(header, items)
            self.journal.append(_event(change_id, scope, "UNDO_STARTED", checked))
            if (
                _digest(client.list_playlist_items(key)) != checked["order"]
                or _identity(client, key) != header
            ):
                raise ValueError(_CHANGED)
            _require_lease(lease)
            remove_verified_playlist(client, key, scope, PlexPlaylistRecipes._server)
            self.journal.append(_event(change_id, scope, "UNDONE", {"playlist_key": key}))
            return {"status": "undone", "change_id": change_id}
