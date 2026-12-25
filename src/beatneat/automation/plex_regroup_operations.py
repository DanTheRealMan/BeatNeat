"""Plex regrouping after tag writes (0.7.96, part B; ``plex_regroup_after_write``).

Example: after a write of album artist "LaserLight Digital" and album "Halloween Sound Effects"
(and the other non-music groupings), Plex kept each track in its own one-track album container
under "[unknown]": ``plex.check.resync`` (many metadata edits, item refreshes, a targeted scan)
left dozens of tracks misfiled and several album splits, because plex.sync merges only the
containers its own edits create (``PlexAlbumSplitRepair``: ``not_this_operation``). This module
regroups them.

* :meth:`PlexRegroupOperations.plan` reads ``plex.check`` items and groups the files whose
  container disagrees with their tags (``misfiled``, ``album_split``, an album or album-artist
  difference) by the album the tags name: one folder's album (``plex_regroup_scope`` =
  ``same_folder``, the same-folder rule) or every folder's (``tags_agree``). The
  target is the container titled as the tags' album and credited to their album artist (an
  agent-matched one first, then the one holding most of the album's tracks), else one titled as
  the album (``title_only``: its artist is left for the next resync). Every other container
  holding the album's tracks is merged into it, but only when it holds nothing else
  (``shared_container``). Without a container of the album's title, ``plex_regroup_missing_album``
  = ``targeted_scan`` scans the folder and refreshes the tracks once, then plans again; otherwise
  the album is reported (``target_missing``) with the folder round trip as the manual step (
  BeatNeat never renames folders).
* :meth:`execute` journals each regroup (``plex_regroup_events``, migration 0077): ``STARTED``
  with every container's rating key, title, artist, year, guid and tracks before the merge, then
  ``MERGED`` when the target holds every track and ``plex.check`` no longer reports a split or a
  misfile for them, ``UNVERIFIED`` when it still does, ``FAILED`` when Plex refused.
  0.7.97 part B: Plex settles a merge a while after it accepts it (example: a post-scan
  sweep's merge journaled ``UNVERIFIED``; minutes later ``plex.check`` showed every track in
  one album). The verification is asked up to
  ``plex_regroup_verify_attempts`` times, each later attempt after Plex's library activity ended
  (at most :data:`SCAN_WAIT_SECONDS`) and ``plex_regroup_verify_delay_seconds`` more; the
  outcome records every attempt (``attempts``, ``waited_seconds``).
* :meth:`undo` moves each merged container's tracks back out by reparenting them to the album
  title and artist the container had (Plex creates containers named as before, with new rating
  keys: a merge itself cannot be reversed), journaled ``UNDONE`` / ``UNDO_FAILED``.

**Plex did not take the tags** (example: "Ice MC"): right after tool writes Plex can add tracks with
no track artist, no date and a year that is not the file's, grouped with their folder neighbours
under an unrelated artist ("Ice MC", "Kid Ory's Creole Jazz Band") in ``local://`` containers titled
after other acts' albums (Huey Lewis's "I Want a New Drug" in "Bananarama"); one container held two
albums' tracks (Roxy Music's "Siren" and Spooky Tooth's "Spooky Two" in "Bloody Tourists"), and a
refresh changed nothing. :func:`ignored_tags` tells such a track (``no_track_artist_or_date``: Plex
has neither while the file has both; ``unrelated_container``: the container's title is not the tags'
album and its artist is neither of the tags' artists).
Under ``plex_regroup_ignored_tags`` = ``move_tracks`` the regroup never merges or renames such a
container: it **moves each track** to the album its tags name (a reparenting edit of the album and
album artist, the track artist when it differs and the date; Plex creates the album when absent,
one container per edit), then merges the new containers of one album and folder into one, verifies
with ``plex.check`` and journals each move with the container and the Plex fields it had, so
``plex.regroup.undo`` moves the tracks back (the album, album artist and date; a track artist the
move set stays). ``report`` lists them only.

**Shared containers** (0.8.1, ``plex_regroup_shared_containers``; example: "Wanted! The
Outlaws": one folder of tracks of two albums by first release, the 1976 original and the 2019
"Expanded Edition", held by several containers, one of which mixed both albums' tracks and a few
tracks of another act, so the preview refused it as ``shared_container``;
``plex.check.resync`` on the ``album_split`` tracks fixed it by hand). Under ``move_tracks``
(default) a container to merge that holds tracks the album does not own is never merged or
renamed: when its title folds to another album or its artist is not the tags' album artist,
each of the album's tracks in it is **moved** on its own (a reparenting edit of the album and
album artist; ``reasons`` ``["shared_container"]``, the container it leaves in ``from`` and how
many of its tracks stay in ``staying``, bound into the confirmation and moved back by the undo
like the ignored-tags moves); when it already is the album (title and artist fit) the tracks
stay (``kept_in_shared_container``; status ``kept_in_shared_container`` when nothing else is
planned): the other tracks leave through their own albums' moves and a later regroup merges it.
Without a container of the album's title the moves create the album (``ready``, not
``target_missing``) and the album's containers that hold nothing else are merged into it after
the moves; a target titled and credited as the tags takes in the containers the moves create.
``refuse`` is the 0.8.0 behaviour (``refused``: ``shared_container``).

``plex.regroup.preview`` / ``plex.regroup.execute`` (bound by the preview's confirmation),
``plex.regroup.journal`` and ``plex.regroup.undo`` expose it; ``plex.check.resync`` and a
tranche's Plex step run it after their sync under ``plex_regroup_after_write`` = ``regroup``
(``report`` lists the plan only). No media file is touched.
"""

from __future__ import annotations

import functools
import hashlib
import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.home_overview import plural
from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.db.plex_repair_journal import (
    REGROUP_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.plex_album_duplicates import album_title_identity, artist_identity_key

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# The check statuses whose container may disagree with the tags.
REGROUP_STATUSES: Final = frozenset({"misfiled", "album_split", "different", "va_split"})
# The check statuses of a track whose tags Plex may not have taken.
IGNORED_TAG_STATUSES: Final = frozenset({"misfiled", "va_split", "different"})
_UNRELATED_REASONS: Final = frozenset({"unrelated_artist", "va_split"})
_ALBUM_FIELDS: Final = frozenset({"album", "album_artist"})
MAX_PATHS: Final = 5_000
SCAN_WAIT_SECONDS: Final = 60.0
SCAN_POLL_SECONDS: Final = 2.0
ROUND_TRIP_ADVICE: Final = (
    "Rename the folder (for example add ' (1)'), let Plex scan it as a new folder, rename it "
    "back and run plex.check.resync; BeatNeat never renames library folders."
)
# 0.8.1: a shared container that already is the album keeps its tracks.
KEPT_ADVICE: Final = (
    "This album container has other tracks. Move those tracks through their own albums' "
    "repairs first, then preview regrouping this album."
)
SHARED_REASON: Final = "shared_container"


@dataclass(frozen=True, slots=True)
class _Container:
    rating_key: str
    title: str | None
    artist: str | None
    artist_rating_key: str | None
    guid: str | None
    year: int | None

    def document(self, tracks: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "title": self.title,
            "artist": self.artist,
            "artist_rating_key": self.artist_rating_key,
            "guid": self.guid,
            "year": self.year,
            **({"tracks": list(tracks)} if tracks else {}),
        }


@dataclass(slots=True)
class RegroupUnit:
    """The tracks of one album the tags name and the containers Plex holds them in."""

    key: str
    folder: str | None
    album: str
    album_artist: str | None
    paths: list[str] = field(default_factory=list)
    tracks: dict[str, str] = field(default_factory=dict)  # track rating key -> path
    containers: dict[str, _Container] = field(default_factory=dict)
    members_of: dict[str, list[str]] = field(default_factory=dict)  # container -> track keys
    needs_regroup: bool = False
    # 0.7.96 part B: tracks whose tags Plex did not take (track key -> what the check read).
    moves: dict[str, dict[str, Any]] = field(default_factory=dict)
    # 0.8.1: the track artist and date Plex has for each track (for the undo of a
    # shared container's move).
    former: dict[str, dict[str, str | None]] = field(default_factory=dict)

    def document(self) -> dict[str, Any]:
        return {
            "album_key": self.key,
            "folder": self.folder,
            "album": self.album,
            "album_artist": self.album_artist,
            "paths": sorted(self.paths)[:200],
            "containers": [
                self.containers[key].document() | {"unit_tracks": len(self.members_of.get(key, []))}
                for key in sorted(self.containers, key=int_key)
            ],
        }


def int_key(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        return 0


def _fold_title(value: str | None) -> str:
    return album_title_identity(value).key if value else ""


def _agent(guid: str | None) -> bool:
    return bool(guid) and not str(guid).startswith("local://")


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def ignored_tags(item: Mapping[str, Any]) -> tuple[str, ...]:
    """Why Plex did not take a file's tags (a ``plex.check`` item):
    ``no_track_artist_or_date`` (Plex has no track artist and no date while the file has both)
    and ``unrelated_container`` (the container's artist is neither of the tags' artists, which
    ``plex.check`` calls ``unrelated_artist`` or ``va_split``). Only for a track whose container
    is not titled as the tags' album (one that is goes to the merge). Empty otherwise."""

    if item.get("status") not in IGNORED_TAG_STATUSES:
        return ()
    tags = item.get("tags") or {}
    album = _text(tags.get("album"))
    if album is None:
        return ()
    plex = item.get("plex") or {}
    container = item.get("album") or {}
    if _fold_title(container.get("title") or plex.get("album")) == _fold_title(album):
        return ()
    reasons: list[str] = []
    if (
        _text(tags.get("artist"))
        and not _text(plex.get("artist"))
        and _text(tags.get("date"))
        and not _text(plex.get("date"))
    ):
        reasons.append("no_track_artist_or_date")
    container_artist = artist_identity_key(container.get("artist") or plex.get("album_artist"))
    named = {artist_identity_key(tags.get(name)) for name in ("artist", "album_artist")} - {""}
    if (
        container_artist
        and container_artist not in named
        and (item.get("misfile") or {}).get("reason") in _UNRELATED_REASONS
    ):
        reasons.append("unrelated_container")
    return tuple(reasons)


def _release_date(value: object) -> str | None:
    """A tag date Plex's date edit accepts (YYYY, YYYY-MM or YYYY-MM-DD), else None."""

    text = _text(value)
    if text is None:
        return None
    parts = text.split("-")
    if not parts[0].isdigit() or len(parts[0]) != 4 or len(parts) > 3:
        return None
    if any(not part.isdigit() or len(part) != 2 for part in parts[1:]):
        return None
    return text


class PlexRegroupOperations:
    """Plan, run, list and undo Plex regroups (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _journal(self) -> RepairJournal:
        return RepairJournal(self._service.session_factory, REGROUP_SPEC)

    # -- planning -------------------------------------------------------------------------------

    def units(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        scope: str,
        ignored: str = "move_tracks",
    ) -> list[RegroupUnit]:
        """The albums of ``items`` (check items) whose tracks Plex holds in containers that
        disagree with their tags; with ``ignored`` = ``move_tracks`` the tracks whose tags Plex
        did not take (:func:`ignored_tags`) are moved, not merged."""

        units: dict[str, RegroupUnit] = {}
        for item in items:
            tags = item.get("tags") or {}
            album = tags.get("album")
            if not album or not item.get("rating_key"):
                continue
            plex = item.get("plex") or {}
            container = item.get("album") or {}
            container_key = container.get("rating_key") or plex.get("album_rating_key")
            if not container_key:
                continue
            folder = str(Path(str(item.get("path"))).parent)
            album_artist = tags.get("album_artist") or tags.get("artist")
            key = "|".join(
                (
                    folder.casefold() if scope == "same_folder" else "*",
                    _fold_title(str(album)),
                    artist_identity_key(album_artist),
                )
            )
            unit = units.get(key)
            if unit is None:
                unit = units[key] = RegroupUnit(
                    key=key,
                    folder=folder if scope == "same_folder" else None,
                    album=str(album),
                    album_artist=None if album_artist is None else str(album_artist),
                )
            track_key = str(item["rating_key"])
            unit.paths.append(str(item.get("path")))
            unit.tracks[track_key] = str(item.get("path"))
            unit.containers.setdefault(
                str(container_key),
                _Container(
                    rating_key=str(container_key),
                    title=container.get("title") or plex.get("album"),
                    artist=container.get("artist") or plex.get("album_artist"),
                    artist_rating_key=plex.get("artist_rating_key"),
                    guid=container.get("guid"),
                    year=container.get("year"),
                ),
            )
            unit.members_of.setdefault(str(container_key), []).append(track_key)
            unit.former[track_key] = {
                "artist": _text(plex.get("artist")),
                "date": _text(plex.get("date")),
            }
            status = item.get("status")
            differences = set(item.get("different_fields") or ())
            reasons = ignored_tags(item)
            if reasons:
                unit.moves[track_key] = {
                    "reasons": list(reasons),
                    "container": str(container_key),
                    "artist": _text(tags.get("artist")),
                    "date": _text(tags.get("date")),
                    "plex_artist": _text(plex.get("artist")),
                    "plex_date": _text(plex.get("date")),
                    "report_only": ignored != "move_tracks",
                }
                unit.needs_regroup = True
            elif status in {"misfiled", "album_split"} or (
                status == "different" and differences & _ALBUM_FIELDS
            ):
                unit.needs_regroup = True
        return [
            unit
            for unit in units.values()
            if unit.needs_regroup and (len(unit.containers) > 1 or not self._fits(unit))
        ]

    @staticmethod
    def _fits(unit: RegroupUnit) -> bool:
        """One container whose title and artist are the tags' album and album artist."""

        return any(
            PlexRegroupOperations._is_album(unit, container)
            for container in unit.containers.values()
        )

    @staticmethod
    def _is_album(unit: RegroupUnit, container: _Container) -> bool:
        """Whether the container's title folds to the tags' album and its artist is their
        album artist."""

        return _fold_title(container.title) == _fold_title(unit.album) and artist_identity_key(
            container.artist
        ) == artist_identity_key(unit.album_artist)

    @staticmethod
    def _held(client: Any, key: str, cache: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
        """The rating keys of every track a container holds (read once per plan); Plex's
        error propagates."""

        if key not in cache:
            cache[key] = tuple(str(track.rating_key) for track in client.list_album_tracks(key))
        return cache[key]

    @staticmethod
    def target(unit: RegroupUnit) -> tuple[_Container | None, str]:
        """The container the album's other containers merge into, and how it was chosen."""

        title = _fold_title(unit.album)
        artist = artist_identity_key(unit.album_artist)

        def order(container: _Container) -> tuple[int, int, int]:
            return (
                0 if _agent(container.guid) else 1,
                -len(unit.members_of.get(container.rating_key, [])),
                int_key(container.rating_key),
            )

        exact = [
            container
            for container in unit.containers.values()
            if _fold_title(container.title) == title
            and artist_identity_key(container.artist) == artist
        ]
        if exact:
            return sorted(exact, key=order)[0], "exact"
        titled = [
            container
            for container in unit.containers.values()
            if _fold_title(container.title) == title
        ]
        if titled:
            return sorted(titled, key=order)[0], "title_only"
        return None, "target_missing"

    def _moves(
        self,
        client: Any,
        unit: RegroupUnit,
        cache: dict[str, tuple[str, ...]] | None = None,
    ) -> list[dict[str, Any]]:
        """Each track whose tags Plex did not take, moved on its own to the album its tags
        name: the reparenting edit's values, the container it leaves (with how many of its
        tracks stay: a container of several albums is split, never renamed) and the Plex
        fields it had (for the undo)."""

        moves: list[dict[str, Any]] = []
        album_artist = unit.album_artist
        cache = {} if cache is None else cache
        for track_key, facts in sorted(unit.moves.items(), key=lambda pair: int_key(pair[0])):
            if facts.get("report_only") or not album_artist:
                continue
            container = unit.containers[facts["container"]]
            try:
                held: Sequence[str] = self._held(client, container.rating_key, cache)
            except PlexIntegrationError:
                held = ()
            values: dict[str, str] = {"album": unit.album, "album_artist": album_artist}
            artist = facts.get("artist")
            if artist and artist_identity_key(artist) != artist_identity_key(album_artist):
                values["artist"] = artist
            date = _release_date(facts.get("date"))
            if date is not None:
                values["date"] = date
            moves.append(
                {
                    "rating_key": track_key,
                    "path": unit.tracks[track_key],
                    "reasons": facts["reasons"],
                    "from": container.document(),
                    "staying": len([key for key in held if key != track_key]),
                    "values": values,
                    "former": {"artist": facts.get("plex_artist"), "date": facts.get("plex_date")},
                }
            )
        return moves

    def _shared_moves(
        self, unit: RegroupUnit, container: _Container, held: Sequence[str]
    ) -> list[dict[str, Any]]:
        """0.8.1: each of the album's tracks in a shared container that is not
        the album, moved on its own to the album its tags name (the album and album artist;
        Plex took the other tags), with the container it leaves and how many of its tracks
        stay there."""

        album_artist = str(unit.album_artist)
        leaving = sorted((track for track in held if track in unit.tracks), key=int_key)
        staying = len(held) - len(leaving)
        return [
            {
                "rating_key": track,
                "path": unit.tracks[track],
                "reasons": [SHARED_REASON],
                "from": container.document(),
                "staying": staying,
                "values": {"album": unit.album, "album_artist": album_artist},
                "former": dict(unit.former.get(track) or {"artist": None, "date": None}),
            }
            for track in leaving
        ]

    def _plan_unit(
        self, client: Any, unit: RegroupUnit, *, shared: str = "move_tracks"
    ) -> dict[str, Any]:
        """One album's plan: its target, the containers merged into it, the tracks moved on
        their own (tags Plex did not take; 0.8.1: the album's tracks in a shared
        container under ``shared`` = ``move_tracks``), those kept and the refused containers."""

        cache: dict[str, tuple[str, ...]] = {}
        moves = self._moves(client, unit, cache)
        moving = {move["rating_key"] for move in moves}
        reported = sorted(key for key, facts in unit.moves.items() if facts.get("report_only"))
        target, chosen = self.target(unit)
        plan: dict[str, Any] = {**unit.document(), "target_choice": chosen}
        move_shared = shared == "move_tracks"
        merge: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        shared_moves: list[dict[str, Any]] = []
        # 0.8.0 left an album without a target to the targeted scan before reading any
        # container; under move_tracks its shared containers' moves create the album.
        candidates = list(unit.containers.items()) if target is not None or move_shared else []
        for key, container in candidates:
            if target is not None and key == target.rating_key:
                continue
            if set(unit.members_of.get(key, [])) & (moving | set(reported)):
                # The track leaves on its own (or is reported); its container is not merged.
                continue
            try:
                held = self._held(client, key, cache)
            except PlexIntegrationError as error:
                refused.append({"rating_key": key, "reason": f"unreadable: {error}"[:200]})
                continue
            foreign = [track for track in held if track not in unit.tracks]
            if not foreign:
                merge.append(
                    container.document(
                        [{"rating_key": track, "path": unit.tracks[track]} for track in held]
                    )
                )
                continue
            if not move_shared or not unit.album_artist:
                refused.append(
                    {"rating_key": key, "reason": SHARED_REASON, "other_tracks": len(foreign)}
                )
                continue
            if self._is_album(unit, container):
                # The tracks are in their album already: they stay, the others leave.
                kept.append(
                    {
                        **container.document(
                            [
                                {"rating_key": track, "path": unit.tracks[track]}
                                for track in held
                                if track in unit.tracks
                            ]
                        ),
                        "reason": SHARED_REASON,
                        "other_tracks": len(foreign),
                    }
                )
                continue
            shared_moves.extend(self._shared_moves(unit, container, held))
        planned = [*moves, *shared_moves]
        if planned or reported:
            plan["moves"] = planned
        if moves or reported:
            plan["ignored_tags"] = [
                {"rating_key": key, "path": unit.tracks[key], **unit.moves[key]}
                for key in sorted(unit.moves, key=int_key)
            ]
        if kept:
            plan["kept_in_shared_container"] = kept
        if target is None:
            if planned:
                # The moves create the album; under move_tracks the album's containers that
                # hold nothing else are merged into it after the moves.
                plan.update(target=None, merge=merge, refused=refused, status="ready")
            else:
                plan.update(status="target_missing", advice=ROUND_TRIP_ADVICE)
            return plan
        if planned or merge:
            status = "ready"
        elif refused:
            status = "blocked"
        elif kept:
            status = "kept_in_shared_container"
            plan["next_step"] = KEPT_ADVICE
        else:
            status = "nothing_to_merge"
        target_tracks = [
            {"rating_key": track, "path": unit.tracks[track]}
            for track in unit.members_of.get(target.rating_key, [])
        ]
        plan.update(
            target=target.document(target_tracks), merge=merge, refused=refused, status=status
        )
        return plan

    def preview(
        self,
        paths: Sequence[Path],
        *,
        check: Mapping[str, Any] | None = None,
        allow_scan: bool = False,
    ) -> dict[str, Any]:
        """``plex.regroup.preview`` (read-only): each album to regroup, its target, the
        containers merged into it, those refused, and a confirmation; an album without a
        container of its title is bound too when ``plex_regroup_missing_album`` is
        ``targeted_scan`` (the execute scans its folder first). ``allow_scan`` (the execute's
        own replanning) runs that scan here."""

        service = self._service
        if not paths or len(paths) > MAX_PATHS:
            raise ValueError(f"plex.regroup takes 1-{MAX_PATHS} paths.")
        settings, client, mapper = service._configured_plex()
        document = dict(check) if check is not None else service.plex_check(list(paths))
        units = self.units(
            list(document.get("items") or ()),
            scope=settings.plex_regroup_scope,
            ignored=settings.plex_regroup_ignored_tags,
        )
        # 0.8.1: a shared container's tracks are moved (or 0.8.0's refusal).
        shared = settings.plex_regroup_shared_containers
        plans = [self._plan_unit(client, unit, shared=shared) for unit in units]
        scanned: list[str] = []
        missing = [plan for plan in plans if plan["status"] == "target_missing"]
        if missing and allow_scan and settings.plex_regroup_missing_album == "targeted_scan":
            for plan in missing:
                for folder in {str(Path(path).parent) for path in plan["paths"]}:
                    try:
                        service._run_plex_mutation(
                            client.scan_directory,
                            str(settings.plex_library_key),
                            mapper.to_plex(folder),
                        )
                        scanned.append(folder)
                    except (PlexIntegrationError, ValueError):
                        continue
                for unit in units:
                    if unit.key == plan["album_key"]:
                        for container in unit.containers:
                            try:
                                service._run_plex_mutation(client.refresh_item, container)
                            except PlexIntegrationError:
                                continue
            self._wait_for_scan(client, str(settings.plex_library_key))
            document = service.plex_check(list(paths))
            units = self.units(
                list(document.get("items") or ()),
                scope=settings.plex_regroup_scope,
                ignored=settings.plex_regroup_ignored_tags,
            )
            plans = [self._plan_unit(client, unit, shared=shared) for unit in units]
        ready = [plan for plan in plans if plan["status"] == "ready"]
        scannable = (
            [plan for plan in plans if plan["status"] == "target_missing"]
            if settings.plex_regroup_missing_album == "targeted_scan"
            else []
        )
        for plan in scannable:
            plan["next_step"] = "Regrouping scans the folder first."
        bound = [*ready, *scannable]
        ignored_paths = [
            entry["path"] for plan in plans for entry in plan.get("ignored_tags") or ()
        ]
        return {
            "albums": plans,
            "count": len(plans),
            "ready_count": len(ready),
            "scan_count": len(scannable),
            # 0.7.96 part B: tracks whose tags Plex did not take, and the moves planned.
            "ignored_tags_count": len(ignored_paths),
            "ignored_tags_paths": ignored_paths[:500],
            "move_count": sum(len(plan.get("moves") or ()) for plan in plans),
            # 0.8.1: the moves out of shared containers and the tracks kept in one.
            "shared_container_move_count": sum(
                SHARED_REASON in (move.get("reasons") or ())
                for plan in plans
                for move in plan.get("moves") or ()
            ),
            "kept_in_shared_container_count": sum(
                len(entry.get("tracks") or ())
                for plan in plans
                for entry in plan.get("kept_in_shared_container") or ()
            ),
            "paths_checked": len(list(document.get("items") or ())),
            "scanned_folders": scanned,
            "not_in_plex_paths": [
                str(item.get("path"))
                for item in document.get("items") or ()
                if item.get("status") == "not_in_plex"
            ][:500],
            "settings": {
                "plex_regroup_after_write": settings.plex_regroup_after_write,
                "plex_regroup_missing_album": settings.plex_regroup_missing_album,
                "plex_regroup_scope": settings.plex_regroup_scope,
                "plex_regroup_ignored_tags": settings.plex_regroup_ignored_tags,
                "plex_regroup_verify_attempts": settings.plex_regroup_verify_attempts,
                "plex_regroup_verify_delay_seconds": settings.plex_regroup_verify_delay_seconds,
                "plex_regroup_shared_containers": shared,
            },
            "confirmation_id": _confirmation(bound) if bound else None,
            "executable": bool(bound),
            "media_changed": False,
        }

    @staticmethod
    def _wait_for_scan(client: Any, library_key: str) -> None:
        deadline = time.monotonic() + SCAN_WAIT_SECONDS
        while time.monotonic() < deadline:
            try:
                if not client.library_is_scanning(library_key):
                    return
            except PlexIntegrationError:
                return
            time.sleep(SCAN_POLL_SECONDS)

    # -- execution ------------------------------------------------------------------------------

    def execute(
        self,
        paths: Sequence[Path],
        *,
        confirmation_id: str | None,
        origin: str = "plex.regroup.execute",
        run_id: str | None = None,
        preview: Mapping[str, Any] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``plex.regroup.execute``: the preview again (``confirmation_id`` must match; the
        resync and the tranche pass their own preview), then each ready album's merge,
        journaled and verified."""

        service = self._service
        current = dict(preview) if preview is not None else self.preview(paths)
        if preview is None and (
            not current["executable"] or current["confirmation_id"] != confirmation_id
        ):
            raise ValueError("The confirmation does not match the current regroup preview.")
        settings, client, _mapper = service._configured_plex()
        ready = [plan for plan in current["albums"] if plan["status"] == "ready"]
        missing = [plan for plan in current["albums"] if plan["status"] == "target_missing"]
        scanned: list[str] = []
        if missing and settings.plex_regroup_missing_album == "targeted_scan":
            # The targeted scan and refresh let Plex create the album's container; the albums
            # it makes ready are regrouped in this run too.
            rescanned = self.preview(
                [Path(path) for plan in missing for path in plan["paths"]], allow_scan=True
            )
            scanned = list(rescanned["scanned_folders"])
            known = {plan["album_key"] for plan in ready}
            ready.extend(
                plan
                for plan in rescanned["albums"]
                if plan["status"] == "ready" and plan["album_key"] not in known
            )
        run = run_id or uuid.uuid4().hex
        journal = self._journal()
        results: list[dict[str, Any]] = []
        for plan in ready:
            if is_cancelled is not None and is_cancelled():
                results.append({"album_key": plan["album_key"], "state": "cancelled"})
                continue
            regroup_id = uuid.uuid4().hex
            scope = str(plan["album_key"])[:4096]
            journal.append(
                NewJournalEvent(
                    regroup_id,
                    "STARTED",
                    run,
                    scope,
                    f"Regroup {plan['album']!r}: "
                    f"move {plural(len(plan.get('moves') or ()), 'track')}, "
                    f"merge {plural(len(plan['merge']), 'container')} into "
                    f"{(plan.get('target') or {}).get('rating_key') or 'the album the moves make'} "
                    f"({origin}).",
                    {
                        "origin": origin,
                        "album": plan["album"],
                        "album_artist": plan["album_artist"],
                        "folder": plan["folder"],
                        "target": plan["target"],
                        "merge": plan["merge"],
                        "moves": plan.get("moves") or [],
                        **(
                            {"kept_in_shared_container": plan["kept_in_shared_container"]}
                            if plan.get("kept_in_shared_container")
                            else {}
                        ),
                        "paths": plan["paths"],
                        "library_key": str(settings.plex_library_key),
                    },
                )
            )
            if plan.get("moves"):
                results.append(self._execute_moves(client, plan, regroup_id, run, scope, settings))
                continue
            duplicates = [str(container["rating_key"]) for container in plan["merge"]]
            try:
                service._run_plex_mutation(
                    client.merge_metadata_items, str(plan["target"]["rating_key"]), duplicates
                )
            except (PlexIntegrationError, ValueError) as error:
                journal.append(
                    NewJournalEvent(
                        regroup_id, "FAILED", run, scope, f"Plex refused the merge: {error}"[:300]
                    )
                )
                results.append(
                    {"regroup_id": regroup_id, "album": plan["album"], "state": "FAILED"}
                )
                continue
            verification = self._settled(
                functools.partial(self._verify, client, plan), client, settings
            )
            state = "MERGED" if verification["verified"] else "UNVERIFIED"
            journal.append(
                NewJournalEvent(
                    regroup_id,
                    state,
                    run,
                    scope,
                    "The album's tracks are in one container. Plex check agrees."
                    if state == "MERGED"
                    else (
                        f"Merged, but Plex check still reports the tracks apart after "
                        f"{verification['attempts']} checks over "
                        f"{verification['waited_seconds']} seconds."
                    ),
                    verification,
                )
            )
            results.append(
                {
                    "regroup_id": regroup_id,
                    "album": plan["album"],
                    "state": state,
                    "target": plan["target"]["rating_key"],
                    "merged": duplicates,
                    "verification": verification,
                }
            )
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["state"])] = counts.get(str(result["state"]), 0) + 1
        return {
            "run_id": run,
            "results": results,
            "counts": counts,
            "not_ready": [plan for plan in current["albums"] if plan["status"] != "ready"],
            "scanned_folders": scanned,
            "journal": {"operation": "plex.regroup.journal", "arguments": {"run_id": run}},
            "undo": {"operation": "plex.regroup.undo", "arguments": {"run_id": run}},
            "media_changed": False,
        }

    def _execute_moves(
        self,
        client: Any,
        plan: Mapping[str, Any],
        regroup_id: str,
        run: str,
        scope: str,
        settings: Any,
    ) -> dict[str, Any]:
        """Move each track whose tags Plex did not take, merge what the album's other
        containers and the moves' new containers hold into one, verify, journal."""

        service = self._service
        library_key = str(settings.plex_library_key)
        moved: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for move in plan.get("moves") or ():
            try:
                service._run_plex_mutation(
                    client.update_track_metadata,
                    library_key,
                    str(move["rating_key"]),
                    values=dict(move["values"]),
                )
                moved.append(move)
            except (PlexIntegrationError, ValueError) as error:
                failed.append({"rating_key": move["rating_key"], "error": str(error)[:300]})
        if not moved:
            journal_state, note = (
                "FAILED",
                "Plex refused every move: " + "; ".join(item["error"] for item in failed),
            )
            self._journal().append(
                NewJournalEvent(
                    regroup_id, journal_state, run, scope, note[:300], {"failed": failed}
                )
            )
            return {"regroup_id": regroup_id, "album": plan["album"], "state": "FAILED"}
        merged: dict[str, Any] = {}
        if plan.get("target") and plan.get("merge"):
            duplicates = [str(container["rating_key"]) for container in plan["merge"]]
            try:
                service._run_plex_mutation(
                    client.merge_metadata_items, str(plan["target"]["rating_key"]), duplicates
                )
                merged["before_moves"] = {
                    "target": plan["target"]["rating_key"],
                    "merged": duplicates,
                }
            except (PlexIntegrationError, ValueError) as error:
                merged["before_moves_error"] = str(error)[:300]
        merged.update(self._merge_new_containers(client, plan))
        verification = self._settled(lambda: self._verify_moves(plan, moved), client, settings)
        verification["failed_moves"] = failed
        state = "MERGED" if verification["verified"] and not failed else "UNVERIFIED"
        self._journal().append(
            NewJournalEvent(
                regroup_id,
                state,
                run,
                scope,
                "Each track is in the album its tags name. Plex check agrees."
                if state == "MERGED"
                else "Moved, but Plex check still reports a track apart or a move failed.",
                {"moved": moved, "merged": merged, **verification},
            )
        )
        return {
            "regroup_id": regroup_id,
            "album": plan["album"],
            "state": state,
            "moved": [move["rating_key"] for move in moved],
            "merged": merged,
            "verification": verification,
        }

    def _merge_new_containers(self, client: Any, plan: Mapping[str, Any]) -> dict[str, Any]:
        """Plex files each reparenting edit into a new container: the containers now holding
        the album's tracks, titled and credited as the tags, are merged into one (an agent
        match first, then the one holding most of them). A container that holds other tracks is
        only ever the target.

        0.8.1: the plan's target is one of them (its tracks count as the album's:
        a move into an album that has a container joins it), and without a target the album's
        containers that hold nothing else (``merge``) are merged into the one the moves made."""

        keys = [str(move["rating_key"]) for move in plan.get("moves") or ()]
        keys += [
            str(track["rating_key"])
            for container in plan.get("merge") or ()
            for track in container.get("tracks") or ()
        ]
        keys += [
            str(track["rating_key"]) for track in (plan.get("target") or {}).get("tracks") or ()
        ]
        keys = list(dict.fromkeys(keys))
        album_tracks = set(keys)
        pending = (
            []
            if plan.get("target")
            else [str(container["rating_key"]) for container in plan.get("merge") or ()]
        )
        try:
            tracks = client.list_tracks_by_rating_keys(keys)
            parents = sorted(
                {str(track.parent_rating_key) for track in tracks if track.parent_rating_key},
                key=int_key,
            )
            albums = client.read_albums(parents) if parents else ()
        except PlexIntegrationError as error:
            return {"after_moves_error": f"unreadable: {error}"[:300]}
        title = _fold_title(plan["album"])
        artist = artist_identity_key(plan["album_artist"])
        matching = [
            album
            for album in albums
            if _fold_title(album.title) == title
            and artist_identity_key(album.artist_title) == artist
        ]
        if not matching or (len(matching) < 2 and not pending):
            return {
                "containers": [album.rating_key for album in matching],
                **({"not_merged": pending} if pending else {}),
            }
        held: dict[str, set[str]] = {}
        for key in [*(album.rating_key for album in matching), *pending]:
            if key in held:
                continue
            try:
                held[key] = {str(track.rating_key) for track in client.list_album_tracks(key)}
            except PlexIntegrationError:
                held[key] = {"?"}
        ordered = sorted(
            matching,
            key=lambda album: (
                0 if _agent(album.guid) else 1,
                -len(held[album.rating_key] & album_tracks),
                int_key(album.rating_key),
            ),
        )
        target = ordered[0].rating_key
        duplicates = [
            album.rating_key
            for album in ordered[1:]
            if held[album.rating_key] and held[album.rating_key] <= album_tracks
        ]
        duplicates += [
            key
            for key in pending
            if key != target and key not in duplicates and held[key] and held[key] <= album_tracks
        ]
        if not duplicates:
            return {"containers": [album.rating_key for album in matching]}
        try:
            self._service._run_plex_mutation(client.merge_metadata_items, target, duplicates)
        except (PlexIntegrationError, ValueError) as error:
            return {"after_moves_error": f"merge refused: {error}"[:300]}
        return {"after_moves": {"target": target, "merged": duplicates}}

    def _settled(
        self, verify: Callable[[], dict[str, Any]], client: Any, settings: Any
    ) -> dict[str, Any]:
        """0.7.97 part B: ``verify`` asked until it agrees, at most
        ``plex_regroup_verify_attempts`` times; before each later attempt the library's activity
        is waited out (at most :data:`SCAN_WAIT_SECONDS`) and then
        ``plex_regroup_verify_delay_seconds``. The last verification, with ``attempts``,
        ``waited_seconds`` and each attempt's verdict (``tries``)."""

        attempts = max(1, int(getattr(settings, "plex_regroup_verify_attempts", 1)))
        delay = max(0.0, float(getattr(settings, "plex_regroup_verify_delay_seconds", 0)))
        library_key = str(getattr(settings, "plex_library_key", "") or "")
        started = time.monotonic()
        tries: list[dict[str, Any]] = []
        verification: dict[str, Any] = {}
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                if library_key:
                    self._wait_for_scan(client, library_key)
                if delay:
                    time.sleep(delay)
            verification = dict(verify())
            tries.append(
                {
                    "attempt": attempt,
                    "verified": bool(verification.get("verified")),
                    "after_seconds": round(time.monotonic() - started, 1),
                }
            )
            if verification.get("verified"):
                break
        verification["attempts"] = len(tries)
        verification["waited_seconds"] = round(time.monotonic() - started, 1)
        verification["tries"] = tries
        verification["settle"] = {
            "plex_regroup_verify_attempts": attempts,
            "plex_regroup_verify_delay_seconds": delay,
        }
        return verification

    def _verify_moves(
        self, plan: Mapping[str, Any], moved: Sequence[Mapping[str, Any]]
    ) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        apart: list[str] = []
        try:
            check = self._service.plex_check([Path(path) for path in plan["paths"]])
        except Exception as error:
            return {"verified": False, "reason": f"Plex check failed: {error}"[:200]}
        moved_paths = {str(move["path"]) for move in moved}
        for item in check.get("items") or ():
            status = str(item.get("status"))
            statuses[status] = statuses.get(status, 0) + 1
            path = str(item.get("path") or item.get("requested_path"))
            if status in {"album_split", "misfiled", "va_split"} or (
                path in moved_paths and ignored_tags(item)
            ):
                apart.append(path)
        return {"verified": not apart, "check_statuses": statuses, "apart_paths": apart[:200]}

    def _verify(self, client: Any, plan: Mapping[str, Any]) -> dict[str, Any]:
        expected = {
            str(track["rating_key"]) for container in plan["merge"] for track in container["tracks"]
        }
        try:
            held = {
                track.rating_key for track in client.list_album_tracks(plan["target"]["rating_key"])
            }
        except PlexIntegrationError as error:
            return {"verified": False, "reason": f"target unreadable: {error}"[:200]}
        missing = sorted(expected - held)
        statuses: dict[str, int] = {}
        try:
            check = self._service.plex_check([Path(path) for path in plan["paths"]])
            for item in check.get("items") or ():
                status = str(item.get("status"))
                statuses[status] = statuses.get(status, 0) + 1
        except Exception as error:
            return {"verified": False, "reason": f"Plex check failed: {error}"[:200]}
        apart = statuses.get("album_split", 0) + statuses.get("misfiled", 0)
        return {
            "verified": not missing and apart == 0,
            "missing_from_target": missing,
            "check_statuses": statuses,
        }

    def after_resync(
        self,
        paths: Sequence[Path],
        *,
        origin: str,
        run_id: str | None = None,
        check: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """The regroup a resync or a tranche's Plex step runs after its sync, under
        ``plex_regroup_after_write``: ``regroup`` merges, ``report`` lists, ``off`` nothing."""

        settings = self._service._settings()
        mode = settings.plex_regroup_after_write
        if mode == "off" or not paths:
            return None
        try:
            preview = self.preview(paths, check=check)
        except (ValueError, PlexIntegrationError) as error:
            return {"mode": mode, "error": str(error)[:300]}
        if mode == "report" or not preview["executable"]:
            return {"mode": mode, "preview": _summary(preview)}
        result = self.execute(
            paths, confirmation_id=None, origin=origin, run_id=run_id, preview=preview
        )
        return {"mode": mode, "preview": _summary(preview), "result": result}

    # -- the journal and the undo ---------------------------------------------------------------

    def journal(self, *, run_id: str | None = None, limit: int = 200) -> dict[str, Any]:
        entries = self._journal().list_recent(limit=limit, run_id=run_id)
        return {
            "entries": [entry.document() for entry in entries],
            "count": len(entries),
            "runs": self._journal().runs(limit=20),
        }

    def undo(self, *, regroup_id: str | None = None, run_id: str | None = None) -> dict[str, Any]:
        """``plex.regroup.undo``: move each merged container's tracks back out (see the
        module)."""

        if (regroup_id is None) == (run_id is None):
            raise ValueError("Name a regroup_id or a run_id.")
        journal = self._journal()
        entries: list[JournalEntry]
        if regroup_id is not None:
            validate_hex_id(regroup_id, "A regroup id")
            entry = journal.entry(regroup_id)
            entries = [] if entry is None else [entry]
        elif run_id is not None:
            entries = list(journal.run_entries(run_id))
        else:
            entries = []
        if not entries:
            raise ValueError("No such regroup in the journal.")
        settings, client, _mapper = self._service._configured_plex()
        library_key = str(settings.plex_library_key)
        results: list[dict[str, Any]] = []
        for entry in entries:
            if entry.state not in {"MERGED", "UNVERIFIED", "UNDO_FAILED"}:
                results.append(
                    {"regroup_id": entry.entry_id, "state": entry.state, "undone": False}
                )
                continue
            moved: list[dict[str, Any]] = []
            problem: str | None = None
            # The moves the run made (its MERGED / UNVERIFIED event); after a failed undo,
            # every move is put back again.
            done_moves = (
                {
                    str(move.get("rating_key"))
                    for move in (entry.outcome or {}).get("moved") or ()
                    if isinstance(move, Mapping)
                }
                if entry.state in {"MERGED", "UNVERIFIED"}
                else set()
            )
            for move in entry.started.get("moves") or ():
                if done_moves and str(move.get("rating_key")) not in done_moves:
                    continue
                problem = self._undo_move(client, library_key, move)
                if problem:
                    break
                moved.append({"rating_key": move["rating_key"], "album": move["from"]["title"]})
            for container in () if problem else entry.started.get("merge") or ():
                title = container.get("title")
                artist = container.get("artist")
                if not title or not artist:
                    problem = "a merged container had no title or artist to restore"
                    break
                for track in container.get("tracks") or ():
                    try:
                        self._service._run_plex_mutation(
                            client.update_track_metadata,
                            library_key,
                            str(track["rating_key"]),
                            values={"album": str(title), "album_artist": str(artist)},
                        )
                        moved.append({"rating_key": track["rating_key"], "album": title})
                    except (PlexIntegrationError, ValueError) as error:
                        problem = f"{track['rating_key']}: {error}"[:300]
                        break
                if problem:
                    break
            state = "UNDO_FAILED" if problem else "UNDONE"
            journal.append(
                NewJournalEvent(
                    entry.entry_id,
                    state,
                    entry.run_id,
                    entry.scope,
                    problem
                    or "The merged containers' tracks went back to containers named as "
                    "before (new rating keys).",
                    {"moved": moved},
                )
            )
            results.append({"regroup_id": entry.entry_id, "state": state, "moved": moved})
        return {"results": results, "count": len(results), "media_changed": False}

    def _undo_move(self, client: Any, library_key: str, move: Mapping[str, Any]) -> str | None:
        """Put one moved track back into a container named as before (the album, album
        artist and date it had in Plex), or say why not."""

        source = move.get("from") or {}
        if not source.get("title") or not source.get("artist"):
            return f"{move.get('rating_key')}: the container it left had no title or artist"
        values, clear_date = _former_values(move)
        try:
            self._service._run_plex_mutation(
                client.update_track_metadata,
                library_key,
                str(move["rating_key"]),
                values=values,
            )
            if clear_date:
                self._service._run_plex_mutation(
                    client.clear_track_metadata,
                    library_key,
                    str(move["rating_key"]),
                    fields=["date"],
                )
        except (PlexIntegrationError, ValueError) as error:
            return f"{move.get('rating_key')}: {error}"[:300]
        return None


def _former_values(move: Mapping[str, Any]) -> tuple[dict[str, str], bool]:
    """The reparenting values that put a moved track back, and whether its date is cleared
    (Plex had none)."""

    source = move.get("from") or {}
    values = {"album": str(source.get("title")), "album_artist": str(source.get("artist"))}
    former = move.get("former") or {}
    clear_date = False
    if "date" in (move.get("values") or {}):
        date = _release_date(former.get("date"))
        if date is not None:
            values["date"] = date
        else:
            clear_date = True
    return values, clear_date


def _summary(preview: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "count": preview.get("count"),
        "ready_count": preview.get("ready_count"),
        "albums": [
            {
                "album": plan.get("album"),
                "album_artist": plan.get("album_artist"),
                "status": plan.get("status"),
                "target_choice": plan.get("target_choice"),
                "merge": len(plan.get("merge") or ()),
                "moves": len(plan.get("moves") or ()),
                "refused": plan.get("refused") or [],
                # 0.8.1: shared containers' moves and the containers kept.
                "shared_container_moves": sum(
                    SHARED_REASON in (move.get("reasons") or ()) for move in plan.get("moves") or ()
                ),
                "kept_in_shared_container": [
                    entry.get("rating_key") for entry in plan.get("kept_in_shared_container") or ()
                ],
            }
            for plan in preview.get("albums") or ()
        ][:200],
        "shared_container_move_count": preview.get("shared_container_move_count") or 0,
        "kept_in_shared_container_count": preview.get("kept_in_shared_container_count") or 0,
        "scanned_folders": preview.get("scanned_folders") or [],
        "not_in_plex_paths": preview.get("not_in_plex_paths") or [],
        "ignored_tags_count": preview.get("ignored_tags_count") or 0,
        "ignored_tags_paths": (preview.get("ignored_tags_paths") or [])[:200],
    }


def _confirmation(plans: Sequence[Mapping[str, Any]]) -> str:
    bound = [
        {
            "album_key": plan["album_key"],
            "status": plan["status"],
            "target": (plan.get("target") or {}).get("rating_key"),
            "merge": sorted(str(container["rating_key"]) for container in plan.get("merge") or ()),
            "moves": sorted(
                (str(move["rating_key"]), json.dumps(move["values"], sort_keys=True))
                for move in plan.get("moves") or ()
            ),
        }
        for plan in plans
    ]
    payload = json.dumps(bound, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "IGNORED_TAG_STATUSES",
    "REGROUP_STATUSES",
    "ROUND_TRIP_ADVICE",
    "PlexRegroupOperations",
    "RegroupUnit",
    "ignored_tags",
]
