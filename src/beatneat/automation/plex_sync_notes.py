"""What one sync has sent to Plex, and what it has waited for in vain (0.9.10).

Plex publishes an accepted change within one series of looks, or within the next one after the
change was sent once more. A name that Plex keeps for itself never comes: a sync used to wait for
it in five series, forty seconds for three songs. The notes end that: nothing is waited for twice
unless it was sent again, and nothing is sent more than twice.

They also say what a cancelled sync had sent by then (:meth:`SyncNotes.outcome`).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from beatneat.db.workflow_activity_repository import (
    PLEX_RECEIPT,
    PlexAlbumListing,
    WorkflowActivityEventStore,
)

if TYPE_CHECKING:
    from beatneat.automation.plex_moved_albums import MovedAlbums

_COVER: Final = "artwork"
_MERGE: Final = "album_merge"
_MOVE: Final = frozenset({"album", "album_artist"})


def field_checked(item: Mapping[str, Any], field: str) -> bool:
    """Unanswered artwork does not invalidate checked tags on the same track."""
    gaps = item.get("not_compared") or {}
    return (
        item.get("status") in {"synchronized", "different"}
        # The "artist" gap is the separate artist container, not the track's Artist tag.
        and not {"tags", "track"}.intersection(gaps)
        and (field != _COVER or _COVER not in gaps)
        and field not in (item.get("differences") or {})
    )


@dataclass(frozen=True, slots=True)
class ConfirmedTrack:
    key: str
    album: str
    fields: frozenset[str]
    expected: Mapping[str, Any]
    new: bool

    def permits(self, item: Mapping[str, Any], fields: set[str]) -> set[str]:
        if not self.new and self.key != item.get("rating_key"):
            return set()
        values = item.get("effective_expected", item.get("expected")) or {}
        permitted = {f for f in fields & self.fields if values.get(f) == self.expected.get(f)}
        pair = {"album", "album_artist"}
        if any(values.get(f) != self.expected.get(f) for f in pair):
            permitted -= pair
        return permitted


class SyncNotes:
    """Frozen authority from the preview, separate from the receipts of one execution."""

    def __init__(
        self,
        activity: WorkflowActivityEventStore | None = None,
        batch: str = "",
        *,
        controls: Any | None = None,
        apply_ids: Mapping[Path, str] | None = None,
    ) -> None:
        from beatneat.automation.plex_moved_albums import current_attempt

        self._attempt = current_attempt.get()
        self._lock = Lock()
        self.sending = Lock()
        self._activity = activity
        self.operation_id = batch
        self.apply_ids = dict(apply_ids or {})
        self._batch = batch
        self._run = getattr(controls, "run_id", None) or batch
        self._listed_before: dict[str, PlexAlbumListing] = {}
        self._recorded: set[str] = set()
        self._asked_before: set[str] = set()
        self._album_result: dict[str, Any] | None = None
        previous = getattr(controls, "resumed_from", None)
        if activity is not None and (previous or getattr(controls, "segment", 1) > 1):
            self._listed_before, self._asked_before = activity.plex_album_history(
                self._run, previous
            )
        if self._attempt is not None:
            for song in self._attempt.earlier:
                self._listed_before.setdefault(song.path, PlexAlbumListing(*song[1:]))
                self._asked_before.add(song.path)
        self._confirmed: dict[str, ConfirmedTrack] = {}
        self._parents: dict[str, dict[str, str]] = {}
        self._requests: dict[str, set[str]] = {}
        self._targets: dict[tuple[str, str], str] = {}
        self._listed: dict[str, str] = {}
        self._accepted: dict[str, set[str]] = {}
        self._kept: dict[str, frozenset[str]] = {}
        self._times: dict[str, int] = {}
        self._covered: dict[str, int] = {}
        self._held: set[str] = set()
        self._shared: set[str] = set()
        # The albums that this sync takes apart, and the songs whose move it has requested.
        self.moved: MovedAlbums | None = None
        self.asked: set[str] = set()
        self._album_rows: set[str] = set()
        self.updates = 0
        self.covers = 0

    def seen(self, items: Iterable[Mapping[str, Any]]) -> None:
        """Bind only the confirmed comparison. Polls and retries cannot add targets."""
        for item in items:
            expected = item.get("effective_expected", item.get("expected")) or {}
            new = item.get("status") == "not_in_plex"
            fields = set(expected) - {_COVER} if new else set(item.get("differences") or {})
            if not new and fields.intersection({"album", "album_artist"}):
                self.parents(item)
            key = str(item.get("rating_key") or "")
            album = _album(item)
            self._confirmed.setdefault(
                _path(item),
                ConfirmedTrack(
                    key,
                    album if key and album != key and not new else "",
                    frozenset(fields),
                    dict(expected),
                    new,
                ),
            )

    def parents(self, item: Mapping[str, Any]) -> Mapping[str, str]:
        """Freeze both Plex titles at comparison, or first discovery for an unlisted song."""
        return self._parents.setdefault(_path(item), dict(item.get("plex_parents") or {}))

    def permitted(self, item: Mapping[str, Any], fields: set[str]) -> set[str]:
        plan = self._confirmed.get(_path(item))
        if plan is None:
            return set() if self._confirmed else fields
        if plan.new:
            # Once discovered, a different track may not inherit a retry.
            key = item.get("rating_key")
            if not isinstance(key, str) or self._listed.setdefault(_path(item), key) != key:
                return set()
        return plan.permits(item, fields)

    def cover_target(self, item: Mapping[str, Any]) -> str:
        path = _path(item)
        plan = self._confirmed.get(path)
        if (
            plan
            and path not in self._held
            and plan.album == _album(item)
            and (_COVER in plan.permits(item, {_COVER}))
        ):
            return plan.album
        return ""

    def hold(self, item: Mapping[str, Any]) -> None:
        with self._lock:
            self._held.add(_path(item))

    def uploaded_twice(self, item: Mapping[str, Any]) -> bool:
        return self._covered.get(self.cover_target(item), 0) >= 2

    def _scope(self, path: str, fields: Iterable[str]) -> str:
        return f"{PLEX_RECEIPT}{self._batch}/{','.join(sorted(fields))}/{path}"

    def record_plan(self, wanted: Mapping[str, Collection[str]]) -> None:
        """A crash before dispatch must still leave evidence of each untouched row."""
        from beatneat.ui import messages_tools_plex as msg
        from beatneat.ui.plex_sync_rows import sync_field_name

        if self._activity is None:
            return
        for path, fields in wanted.items():
            for field in sorted(fields):
                self._activity.append(
                    operation_kind="plex_sync",
                    event_type="BLOCKED",
                    source_path=self._scope(path, [field]),
                    operation_id=uuid4().hex,
                    message=f"{sync_field_name(field)} · {msg.PLEX_SYNC_ROW_UNSENT()}",
                )

    @contextmanager
    def request(
        self, path: str, target: str, fields: Iterable[str], *, cover: bool = False
    ) -> Iterator[None]:
        """Commit intent before entering the client. A lost reply is still a request."""
        told = set(fields)
        operation = uuid4().hex
        if self._activity is not None:
            from beatneat.ui import messages_tools_plex as msg
            from beatneat.ui.plex_sync_rows import sync_field_name

            label = ", ".join(sync_field_name(f) for f in sorted(told)) + " · " + target
            pending = f"{label} · {msg.PLEX_SYNC_UNCONFIRMED()}"
            self._activity.append(
                operation_kind="plex_sync",
                event_type="STARTED",
                source_path=self._scope(path, told),
                operation_id=operation,
                message=pending,
            )
        with self._lock:
            if self._attempt is not None and told >= _MOVE:
                self._attempt.dispatched.add(path)
            self._requests.setdefault(path, set()).update(told)
            for field in told:
                self._targets[path, field] = target
            if not cover:
                self._times[path] = self._times.get(path, 0) + 1
                self._kept.pop(path, None)
        try:
            yield
        except Exception:
            if self._activity is not None:
                self._activity.append(
                    operation_kind="plex_sync",
                    event_type="FAILED",
                    source_path=self._scope(path, told),
                    operation_id=operation,
                    message=pending,
                )
            self._left_album(target, told)
            raise
        else:
            with self._lock:
                self._accepted.setdefault(path, set()).update(told)
                if cover:
                    self.covers += 1
                    self._covered[target] = self._covered.get(target, 0) + 1
                else:
                    self.updates += 1
            if self._activity is not None:
                self._activity.append(
                    operation_kind="plex_sync",
                    event_type="COMPLETED",
                    source_path=self._scope(path, told),
                    operation_id=operation,
                    message=pending,
                )
            self._left_album(target, told)

    def _left_album(self, key: str, told: set[str]) -> None:
        """Plex makes an album for each song that moves. Until the pieces are together again,
        Activity says so, also when BeatNeat ends in between."""

        if self.moved is None or key not in self.moved.songs or not told >= _MOVE:
            return
        with self._lock:
            self.asked.add(key)
            song = self.moved.songs[key]
            several = len(self.moved.origins[song.group.origin]) > 1
            if song.path in self._album_rows or not (several or song.expects):
                return  # sent once more, or a song alone that belongs to no other album
            self._album_rows.add(song.path)
        if self._activity is not None:
            self._activity.append(
                operation_kind="plex_sync",
                event_type="BLOCKED",
                source_path=self._scope(song.path, [_MERGE]),
                operation_id=uuid4().hex,
                message=_split_words(together=False) if several else _apart_words(),
            )

    def record_albums(self) -> None:
        """Save first listings, including those of songs that have no request yet."""
        from beatneat.automation.plex_moved_albums import AlbumStart

        if self.moved is None or self._activity is None:
            return
        # Link every batch to its own STARTED receipts, even a second continuation that
        # discovers no new song. Repeated polls within the same batch add only new listings.
        new: dict[str, PlexAlbumListing] = {}
        for path, start in self.moved.first.items():
            if path in self._recorded:
                continue
            song = self.moved.songs.get(start.key)
            new[path] = self._listed_before.get(path) or PlexAlbumListing(
                *start,
                song.release["album_artist"] if song else "",
                song.release["album"] if song else "",
                song.group.joins if song else "",
            )
        self._activity.record_plex_albums(self._run, self._batch, new)
        self._recorded.update(new)
        self._listed_before.update(new)
        # Only the final read uses this evidence. The proof for a merge is still this
        # comparison's own, including its original check of the exact members.
        for path, entry in self._listed_before.items():
            self.moved.first[path] = AlbumStart(entry.key, entry.home, entry.titled)

    @property
    def needs_album_read(self) -> bool:
        return bool(self.asked or self._asked_before)

    def finish_albums(self, items: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Freeze one answer for the result, the Activity summary and each song's receipt."""
        from beatneat.automation.plex_moved_albums import ConfirmedSong, over_a_stop

        result = self.albums()
        if self.moved is not None and self._asked_before:
            songs = (
                ConfirmedSong(path, *entry)
                for path, entry in self._listed_before.items()
                if entry.album
            )
            asked = self._asked_before.union(self.moved.songs[key].path for key in self.asked)
            if self._attempt is not None:
                # A track left out on a later recheck still supplies its file's date.
                compared = dict(self._attempt.compared)
                compared.update((_path(item), item) for item in items)
                items = compared.values()
            result.update(over_a_stop(result, songs, items, asked=asked, ends=self.moved.ends))
        self._album_result = result
        return result

    def albums(self) -> dict[str, Any]:
        """For the result: what became of the albums that this sync took apart."""
        from beatneat.automation.plex_moved_albums import album_locations

        if self._album_result is not None:
            return self._album_result
        if self.moved is None:
            return {"album_splits": [], "songs_apart": []}
        with self._lock:
            return self.moved.report(self.asked) | {
                "album_locations": album_locations(self.moved.first, self.moved.ends)
            }

    def merged(self, items: Iterable[Mapping[str, Any]], *, verified: bool) -> None:
        """Album merges already have their own durable intent and verification journal."""
        group = list(items)
        albums = ", ".join(sorted({_album(item) for item in group}))
        # The merge journal belongs to the album. Also attach the dispatch to each
        # member of this sync before the client can lose its reply.
        self._record(
            [
                dict(
                    path=_path(item),
                    field=_MERGE,
                    target=albums,
                    state="verified" if verified else "unconfirmed",
                )
                for item in group
            ]
        )
        with self._lock:
            for item in group:
                path = _path(item)
                self._targets[path, "album_merge"] = albums
                self._requests.setdefault(path, set()).add("album_merge")
                # Pieces that were merged can go on into another album: the last request counts.
                accepted = self._accepted.setdefault(path, set())
                if verified:
                    accepted.add(_MERGE)
                else:
                    accepted.discard(_MERGE)

    def share(self, path: str) -> None:
        with self._lock:
            self._shared.add(path)

    def shared_count(self, items: Iterable[Mapping[str, Any]]) -> int:
        return sum(
            _path(i) in self._shared and self.cover_target(i) in self._covered for i in items
        )

    def outcome(
        self,
        wanted: Mapping[str, Collection[str]],
        not_found: Iterable[str] = (),
        *,
        verified: Iterable[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        """Receipt states are about requests. Only a matching read proves the outcome."""
        read = {_path(i): i for i in verified}
        result: dict[str, Any] = {
            "sent_paths": [],
            "part_sent_paths": [],
            "unsent_paths": [],
            "sync_rows": [],
        }
        with self._lock:
            for path in dict.fromkeys((*wanted, *self._requests, *not_found)):
                plan = self._confirmed.get(path)
                fields = set(wanted.get(path, ())) | self._requests.get(path, set())
                if not fields:
                    if path not in wanted:
                        result["unsent_paths"].append(path)
                    continue
                sent = self._requests.get(path, set()).copy()
                accepted = self._accepted.get(path, set()).copy()
                if (
                    _COVER in fields
                    and path in self._shared
                    and path not in self._held
                    and plan
                    and plan.album in self._covered
                ):
                    sent.add(_COVER)
                    accepted.add(_COVER)
                state = "sent" if fields <= accepted else "part_sent" if sent else "unsent"
                result[state + "_paths"].append(path)
                item = read.get(path, {})
                for field in sorted(fields):
                    checked = (
                        field_checked(item, field)
                        and (
                            not plan
                            or (plan.key or self._listed.get(path)) == item.get("rating_key")
                        )
                        and (field != _COVER or (plan and plan.album == _album(item)))
                    )
                    if field == "album_merge":
                        checked = field in accepted
                    target = self._targets.get(
                        (path, field), plan.album if plan and field == _COVER else ""
                    )
                    result["sync_rows"].append(
                        dict(
                            path=path,
                            field=field,
                            target=target,
                            state="unsent"
                            if field not in sent
                            else "verified"
                            if checked
                            else "unconfirmed",
                        )
                    )
        return result

    def record_result(self, result: Mapping[str, Any]) -> None:
        """Leave the last check for each file in Activity, before closing the overall update."""

        self._record(result["sync_rows"], self.albums())

    def _record(
        self, rows: Iterable[Mapping[str, Any]], albums: Mapping[str, Any] | None = None
    ) -> None:
        from beatneat.ui.plex_sync_rows import receipt_text, sync_field_name

        if self._activity is not None:
            by_path: dict[str, list[str]] = {}
            waiting: set[str] = set()
            fields: dict[str, list[str]] = {}
            for row in rows:
                path = row["path"]
                fields.setdefault(path, []).append(row["field"])
                label = sync_field_name(row["field"])
                if row["target"]:
                    label += " · " + row["target"]
                by_path.setdefault(path, []).append(label + " · " + receipt_text(row))
                if row["state"] != "verified":
                    waiting.add(path)
            if albums is not None:
                from beatneat.ui import messages_tools_plex as msg

                for path in albums.get("album_unconfirmed", ()):
                    by_path.setdefault(path, []).append(msg.PLEX_SYNC_ALBUM_UNKNOWN())
                    waiting.add(path)
                for path in self._album_rows.intersection(by_path):
                    if _MERGE not in fields[path]:
                        fields[path].append(_MERGE)  # it speaks for the row written on the way
                for split in albums["album_splits"]:
                    for path in split["source_paths"]:
                        by_path.setdefault(path, []).append(
                            _split_words(together=split["together"], dates=split["needs_one_date"])
                        )
                        if not split["together"]:
                            waiting.add(path)
                for song in albums["songs_apart"]:
                    by_path.setdefault(song["path"], []).append(
                        _apart_words(dates=song["needs_one_date"])
                    )
                    waiting.add(song["path"])
            for path, lines in by_path.items():
                self._activity.append(
                    operation_kind="plex_sync",
                    event_type="BLOCKED" if path in waiting else "COMPLETED",
                    source_path=self._scope(path, fields.get(path, [_MERGE])),
                    operation_id=uuid4().hex,
                    message=" | ".join(lines),
                )

    # -- what it waited for ----------------------------------------------------------------------

    def waits_for(self, item: Mapping[str, Any], fields: Collection[str]) -> bool:
        """Whether looking again can show one of these fields."""

        return not frozenset(fields) <= self._kept.get(_path(item), frozenset())

    def waited(self, item: Mapping[str, Any], fields: Collection[str]) -> None:
        """A whole series of looks has not shown these fields."""

        with self._lock:
            kept = self._kept.get(_path(item), frozenset())
            self._kept[_path(item)] = kept.union(fields)

    def sends_again(self, item: Mapping[str, Any], fields: Collection[str]) -> bool:
        """Whether sending these fields once more can help: not what was sent twice in vain."""

        return self._times.get(_path(item), 0) < 2 or self.waits_for(item, fields)


def _split_words(*, together: bool, dates: bool = False) -> str:
    from beatneat.ui import messages_tools_plex as msg

    if together:
        return msg.PLEX_SYNC_TOGETHER(n=1)
    return (msg.PLEX_SYNC_IN_PIECES_DATES if dates else msg.PLEX_SYNC_IN_PIECES)(n=1)


def _apart_words(*, dates: bool = False) -> str:
    from beatneat.ui import messages_tools_plex as msg

    return (msg.PLEX_SYNC_OWN_ALBUM_DATE if dates else msg.PLEX_SYNC_OWN_ALBUM)(n=1)


def _path(item: Mapping[str, Any]) -> str:
    return str(item.get("source_path", ""))


def _album(item: Mapping[str, Any]) -> str:
    value = item.get("artwork_rating_key")
    return value if isinstance(value, str) else ""


__all__ = ["SyncNotes"]
