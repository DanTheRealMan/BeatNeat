"""Sync to Plex for a library of any size: compared, and sent, one part after the other (0.9.10).

The page compares a long list in parts that keep albums together. A completed local
comparison gets one exact preview for the final selection. When the comparison stopped
early or a remote writer needs separate requests, each send is rechecked against the
one question the person answered.

Nothing here knows of the window: the calls to the service are given.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Protocol

from beatneat.application.job_progress import plex_detail
from beatneat.application.plex_album_joins import album_in_plex, expected_tags, folded
from beatneat.application.plex_integration import PlexTrack
from beatneat.automation.plex_moved_albums import (
    AlbumStart,
    ConfirmedSong,
    album_locations,
    over_a_stop,
    read_ends,
    remember,
    remember_listings,
)
from beatneat.automation.plex_sync_notes import field_checked
from beatneat.db.sync_tracks import PART, in_parts
from beatneat.ui.messages_tools_plex import PLEX_SYNC_INCOMPLETE
from beatneat.ui.plex_sync_rows import RECHECK_RETRIES, Left, SyncReview, sync_review

type Progress = Callable[[int, int, str], None]

# What is kept of each track that an update read back.
_READ_BACK: Final = (
    "source_path",
    "status",
    "preserved_plex_fields",
    "left_in_plex",
    "rating_key",
    "artwork_rating_key",
    "not_compared",
)


class PartService(Protocol):
    """Compare and send one part, then check earlier songs when the whole update ends."""

    def list_tracks_by_rating_keys(self, keys: Sequence[str]) -> tuple[PlexTrack, ...]: ...

    def compare(self, paths: Sequence[Path], progress: Progress) -> Mapping[str, Any]: ...

    def send(
        self,
        paths: Sequence[Path],
        confirmation: str,
        leave_out: Mapping[str, Sequence[str]],
        progress: Progress,
    ) -> Mapping[str, Any]: ...

    def reached(self, failure: Exception) -> bool:
        """Whether Plex may have got something before a ``send`` failed."""
        ...


def compare_parts(
    review: SyncReview,
    compare: Callable[[Sequence[Path], Progress], Mapping[str, Any]],
    progress: Progress,
    *,
    stopped: Callable[[], bool],
    show: Callable[[SyncReview], object],
    size: int = PART,
) -> tuple[SyncReview, Exception | None]:
    """Compare the songs of ``review`` that wait. ``show`` gets the comparison after each part.
    A failure comes back beside what was compared before it."""

    songs = review.songs
    first = review.waiting[0] if review.waiting else len(songs)
    for places in in_parts(songs, start=first, size=size):
        paths = [Path(songs.path[at]) for at in places]
        try:
            result = compare(paths, _inside(progress, places.start, len(songs)))
        except Exception as failure:
            return review, failure
        if stopped() or not isinstance(result.get("preview"), Mapping):
            break
        # A missing answer must never turn into a match by subtraction in plus().
        items = result["preview"].get("comparisons", ())
        if (
            not isinstance(items, (list, tuple))
            or len(items) != len(paths)
            or any(
                not isinstance(item, Mapping) or item.get("source_path") != songs.path[place]
                for item, place in zip(items, places, strict=True)
            )
        ):
            return review, ValueError(PLEX_SYNC_INCOMPLETE())
        review = review.plus(sync_review(result), places)
        show(review)
        progress(places.stop, len(songs), "")
    return review, None


@dataclass(frozen=True, slots=True)
class Sending:
    """An update in parts: what was confirmed, and how far it came."""

    review: SyncReview
    chosen: frozenset[int]  # every track that the person confirmed
    at: int = 0  # the part that is next
    left: Mapping[int, Left] = field(default_factory=dict)
    # What the finished parts did, as one result of the service, and what a part that was stopped
    # half-way did.
    result: Mapping[str, Any] = field(default_factory=dict)
    stopped: Mapping[str, Any] = field(default_factory=dict)
    # Why it ended early, and whether the part under way may have reached Plex.
    failure: Exception | None = None
    doubtful: bool = False
    # {track: the part that sends it}, where that is not the part that compared it. All tracks
    # that get one album go together: only so can one request put together what Plex splits.
    # ``send_parts`` works it out, away from the window: of 300,000 songs it takes half a second.
    sent_with: Mapping[int, int] | None = None
    # First listings of the unfinished part, including songs discovered inside the scan.
    first: Mapping[str, AlbumStart] = field(default_factory=dict)

    def part(self, at: int) -> list[int]:
        """The confirmed tracks of one part."""

        begins, elsewhere = (0, *self.review.cuts), self.sent_with or {}
        own = [
            track
            for track in range(begins[at], begins[at + 1])
            if track in self.chosen and track not in elsewhere
        ]
        return sorted([*own, *(track for track, part in elsewhere.items() if part == at)])

    @property
    def done(self) -> bool:
        return self.at >= len(self.review.cuts)

    @property
    def outcome(self) -> dict[str, Any]:
        """The whole update as one result of the service; of a stopped one also what became of
        each confirmed track."""

        found = merged(self.result, self.stopped)
        if not self.done:
            found["cancelled"] = True
            if self.doubtful and "unsent_paths" not in self.stopped:
                found["part_sent_paths"] = [
                    *found.get("part_sent_paths", ()),
                    *(
                        self.review.tracks[t].path
                        for t in self.part(self.at)
                        if t not in self.left
                        and self.review.tracks[t].path not in found.get("matched_before_send", ())
                    ),
                ]
        if self.done and not any(k in found for k in _RECEIPTS):
            return found
        sent = set(found.get("sent_paths", ()))
        partial = set(found.get("part_sent_paths", ())) - sent
        matched = set(found.get("matched_before_send", ())) - sent - partial
        paths = [self.review.tracks[t].path for t in sorted(self.chosen)]
        if "matched_before_send" in found:
            found["matched_before_send"] = [p for p in paths if p in matched]
        found["sent_paths"] = [p for p in paths if p in sent]
        found["part_sent_paths"] = [p for p in paths if p in partial]
        accounted = sent | partial | matched
        found["unsent_paths"] = [p for p in paths if p not in accounted]
        return found


def _one_part_each(review: SyncReview, chosen: Collection[int]) -> dict[int, int]:
    """The tracks of an album whose confirmed tracks were compared in several parts, each with
    the first of those parts."""

    first: dict[tuple[str, str], int] = {}
    moved: dict[int, int] = {}
    for track in sorted(review.bound.keys() & chosen) if len(review.cuts) > 1 else ():
        artist, album = map(folded, review.bound[track])
        if artist and album:
            at = bisect_right(review.cuts, track)
            if (part := first.setdefault((artist, album), at)) != at:
                moved[track] = part
    return moved


_RECEIPTS = ("sent_paths", "part_sent_paths", "unsent_paths", "sync_rows")
# What a run says of the albums that it left in pieces: the next one can't put those together.
_ALBUMS = ("album_splits", "songs_apart")


def _continued(
    previous: Mapping[str, Any], result: Mapping[str, Any], matched: list[str]
) -> dict[str, Any]:
    """Keep the interrupted requests. A later match is their read-back."""
    prior = set(previous.get("sent_paths", ())) | set(previous.get("part_sent_paths", ()))
    now = [p for p in matched if p in prior]
    already = [p for p in matched if p not in prior]
    held = {k: previous[k] for k in (*_RECEIPTS, *_ALBUMS) if k in previous}
    latest = {
        item["source_path"]: item for item in (result.get("verification") or {}).get("items", ())
    }
    if now:
        held["sent_paths"] = [*held.get("sent_paths", ()), *now]
        held["verification"] = {
            "items": [dict(source_path=p, status="synchronized") for p in now if p not in latest]
        }
    if already:
        held["matched_before_send"] = already
    combined = merged(held, result)
    if "sync_rows" in combined:
        rows: dict[tuple[str, str], dict[str, Any]] = {}
        for row in combined["sync_rows"]:
            key = row["path"], row["field"]
            if key not in rows or row["state"] != "unsent":
                rows[key] = dict(row)
        for (path, field_name), row in rows.items():
            if row["state"] == "unsent" or field_name == "album_merge":
                continue
            if path in prior and (path in now or path in latest):
                item = latest.get(path)
                proved = item is None or (
                    field_checked(item, field_name)
                    and row.get("target")
                    == item.get("artwork_rating_key" if field_name == "artwork" else "rating_key")
                )
                row["state"] = "verified" if proved else "unconfirmed"
        combined["sync_rows"] = list(rows.values())
    return combined


def send_parts(
    sending: Sending, service: PartService, progress: Progress, *, stopped: Callable[[], bool]
) -> Sending:
    """Send the confirmed tracks of the parts that are left. Each part is compared once more
    first, and nothing is sent that the confirmation did not show."""

    begun = frozenset(sending.stopped.get("part_sent_paths") or ()) | frozenset(
        sending.stopped.get("sent_paths") or ()
    )
    if sending.sent_with is None:
        together = _one_part_each(sending.review, sending.chosen)
        sending = replace(sending, sent_with=together)
    total = len(sending.chosen)
    sent = sum(len(sending.part(at)) for at in range(sending.at))
    earlier: Mapping[str, Any] = sending.result if sending.stopped or sending.doubtful else {}
    while not sending.done and not stopped():
        part = sending.part(sending.at)
        tracks = [track for track in part if track not in sending.left]
        inside = _inside(progress, sent, total)
        # Each file of this part as Plex showed it last.
        seen: dict[str, Mapping[str, Any]] = {}
        first = dict(sending.first)
        for t in part:
            track = sending.review.tracks[t]
            if key := track.item.get("rating_key"):
                first.setdefault(
                    track.path,
                    AlbumStart(
                        str(key), album_in_plex(track.item), t not in sending.review.untitled
                    ),
                )
        _locations(sending.stopped, first)
        try:
            ready = (
                _plan(sending.review, tracks, begun, service, inside, stopped, seen, first)
                if tracks
                else {}
            )
        except Exception as failure:
            return replace(sending, failure=failure, first=first)
        if ready is None:
            return replace(sending, first=first)
        sending = replace(sending, left={**sending.left, **ready.get("left", {})}, first=first)
        matches = ready.get("matched", [])
        result: dict[str, Any] = {}
        if paths := ready.get("paths"):
            earlier = sending.result
            dispatched: set[str] = set()
            try:
                prior = (song for song in _moving(sending, part, begun) if song.path in begun)
                with remember_listings(first, prior, seen) as dispatched:
                    answer = service.send(paths, ready["confirmation"], ready["leave_out"], inside)
                seen.update(_by_file((answer.get("verification") or {}).get("items")))
                result = _slim(_without(answer, ready["along"]), ready["leave_out"])
            except Exception as failure:
                lost = {"part_sent_paths": sorted(dispatched)} if dispatched else {}
                interrupted = _continued(sending.stopped, lost, matches)
                doubtful = sending.doubtful or service.reached(failure)
                if doubtful and sending.review.merges:
                    # No final reply. Keep the first listings, never a previous success.
                    uncertain = [s.path for s in _moving(sending, part, begun)]
                    if uncertain:
                        interrupted["album_unconfirmed"] = uncertain
                        interrupted["album_splits"] = [
                            row
                            for row in interrupted.get("album_splits", ())
                            if not row["together"]
                        ]
                return replace(
                    sending,
                    stopped=interrupted,
                    failure=failure,
                    doubtful=doubtful,
                )
            if not result.get("cancelled") and "sent_paths" not in result:
                # Older writers only acknowledged the entire part.
                along = {*matches, *ready["along"]}
                result["sent_paths"] = [str(p) for p in paths if str(p) not in along]
        finished = _continued(sending.stopped, result, matches)
        if sending.review.merges and (sending.stopped or sending.doubtful or ready.get("alone")):
            asked = {*begun, *finished.get("sent_paths", ()), *finished.get("part_sent_paths", ())}
            if sending.doubtful:  # nobody knows what the run that failed had sent
                asked.update(matches)
            songs = list(_moving(sending, part, asked))
            ends = _locations(result, first)
            if not paths and songs:
                # Even if all remaining tags match, use a fresh read by song key.
                keys = sorted({song.key for song in songs if song.key})
                ends = read_ends(service.list_tracks_by_rating_keys, keys, stopped=False)
            if songs:
                confirmed = {song.path: first[song.path] for song in songs if song.path in first}
                finished["album_locations"] = album_locations(confirmed, ends)
            told = over_a_stop(finished, songs, seen.values(), asked=asked, ends=ends)
            finished |= {
                kind: albums for kind, albums in told.items() if albums or kind in finished
            }
        if result.get("cancelled") is True:
            return replace(sending, stopped=finished)
        sending = replace(
            sending,
            at=sending.at + 1,
            stopped={},
            first={},
            failure=None,
            doubtful=False,
            result=merged(sending.result, finished),
        )
        begun = frozenset()
        sent += len(part)
        progress(sent, total, "")
    if sending.done and earlier.get("album_locations"):
        return _after_parts(sending, service, earlier)
    return sending


def _after_parts(sending: Sending, service: PartService, earlier: Mapping[str, Any]) -> Sending:
    """The last part read its own songs. Ask for the earlier ones now, after all requests."""
    review = sending.review
    first: dict[str, AlbumStart] = {}
    previous = _locations(earlier, first)
    tracks = [
        t for t in sorted(sending.chosen & review.bound.keys()) if review.tracks[t].path in first
    ]
    if not tracks:
        return sending
    keys = {first[review.tracks[t].path].key for t in tracks}
    ends = read_ends(service.list_tracks_by_rating_keys, sorted(keys), stopped=False)
    if all(ends.get(key) == previous.get(key) for key in keys):
        return sending
    result = dict(sending.result)
    locations = []
    for row in result.get("album_locations", ()):
        if row["rating_key"] in keys:
            album, artist = ends.get(row["rating_key"], ("", ""))
            row = dict(row, after=album, artist=artist)
        locations.append(row)
    result["album_locations"] = locations
    asked = set(earlier.get("sent_paths", ())) | set(earlier.get("part_sent_paths", ()))
    songs = _moving(replace(sending, first=first), tracks, asked)
    verified = _by_file((earlier.get("verification") or {}).get("items"))
    items = []
    for t in sorted(set(tracks) | review.joined(tracks)):
        track = review.tracks[t]
        item = {**track.item, "source_path": track.path, **verified.get(track.path, {})}
        item["differences"] = dict.fromkeys(item.get("differences") or ())
        items.append(item)
    counted = over_a_stop(result, songs, items, asked=asked, ends=ends)
    counted["album_unconfirmed"].extend(
        path for path in result.get("album_unconfirmed", ()) if path not in first
    )
    return replace(sending, result=result | counted)


def _locations(
    result: Mapping[str, Any], first: dict[str, AlbumStart]
) -> dict[str, tuple[str, str]]:
    """First listing by path, last answer by exact song key. Never reuse the last run's answer."""
    ends: dict[str, tuple[str, str]] = {}
    for row in result.get("album_locations") or ():
        key, path = row["rating_key"], row["path"]
        start = first.setdefault(path, AlbumStart(key, row["before"], row["titled"]))
        if start.key == key:
            ends[key] = row["after"], row["artist"]
    return ends


def _moving(
    sending: Sending, part: Sequence[int], asked: Collection[str]
) -> Iterator[ConfirmedSong]:
    """The songs of a part that were confirmed to move, without the ones that it left out."""

    review = sending.review
    for track in part:
        said = review.tracks[track]
        if track not in review.bound or (track in sending.left and said.path not in asked):
            continue
        start = sending.first.get(said.path, AlbumStart("", "", False))
        yield ConfirmedSong(
            said.path,
            start.key,
            start.home,
            start.titled,
            *review.bound[track],
            review.joined_album(track),
        )


def _by_file(items: object) -> dict[str, Mapping[str, Any]]:
    found = items if isinstance(items, list | tuple) else ()
    return {str(item.get("source_path")): item for item in found if isinstance(item, Mapping)}


def _without(result: Mapping[str, Any], along: Collection[str]) -> Mapping[str, Any]:
    """A result without the files that were only compared along, though they have a change of their
    own: what this part says of them is not what becomes of them."""

    if not along:
        return result
    found = dict(result)
    if isinstance(locations := found.get("album_locations"), list):
        found["album_locations"] = [row for row in locations if row["path"] not in along]
    for key in ("sent_paths", "part_sent_paths", "unsent_paths"):
        if isinstance(paths := found.get(key), list):
            found[key] = [path for path in paths if path not in along]
    for key in ("sync_rows", "attention_items", "failed_items"):
        if isinstance(rows := found.get(key), list):
            found[key] = [row for row in rows if row.get("path") not in along]
    if isinstance(gaps := found.get("not_compared"), list):
        kept = (
            {**gap, "paths": [path for path in gap.get("paths") or () if path not in along]}
            for gap in gaps
        )
        found["not_compared"] = [
            new for gap, new in zip(gaps, kept, strict=True) if new["paths"] or not gap.get("paths")
        ]
    read = found.get("verification")
    if isinstance(read, Mapping) and isinstance(items := read.get("items"), list):
        items = [item for item in items if item.get("source_path") not in along]
        found["verification"] = {**read, "items": items}
    return found


def _plan(
    review: SyncReview,
    tracks: Sequence[int],
    begun: frozenset[str],
    service: PartService,
    progress: Progress,
    stopped: Callable[[], bool],
    seen: dict[str, Mapping[str, Any]],
    first: dict[str, AlbumStart],
) -> dict[str, Any] | None:
    """Compare the tracks of a part once more, until the comparison holds only what was confirmed:
    then its files, its confirmation and what is left out. None: stopped. ``seen`` gets every file
    as it was compared."""

    chosen, left = frozenset(tracks), dict[int, Left]()
    with_joined = True
    started = [track for track in tracks if review.tracks[track].path in begun]
    for _round in range(1 + RECHECK_RETRIES):
        if not chosen:
            return {"left": left}
        compared = (
            chosen
            | review.scan_neighbors(chosen)
            | (review.joined(chosen) if with_joined else frozenset())
        )
        paths = [Path(review.tracks[track].path) for track in sorted(compared)]
        result = service.compare(paths, progress)
        if not isinstance(preview := result.get("preview"), Mapping):
            return None
        listed = _by_file(preview.get("comparisons"))
        remember(first, listed.values())
        if stopped():
            return None
        seen.update(listed)
        again = review.recheck(chosen, sync_review(result), started)
        left |= again.left
        chosen -= again.left.keys()
        if not (again.left or again.unlisted):
            matched = [review.tracks[t].path for t in tracks if t in again.matched]
            if chosen <= again.matched:
                return {"left": left, "matched": matched}
            return {
                "left": left,
                "matched": matched,
                "paths": paths,
                "confirmation": str(result.get("confirmation_id") or ""),
                "leave_out": again.review.left_fields(),
                "along": {
                    review.tracks[track].path for track in (compared - chosen) & review.changing
                },
                # Without the album that a row named the service can't say who is not in it.
                "alone": not with_joined,
            }
        # The albums that the tracks join were only compared along: a change of theirs that
        # nobody asked for is not sent.
        with_joined = with_joined and not again.unlisted
    return {
        "left": left | dict.fromkeys(chosen - again.matched, Left.UNCONFIRMED),
        "matched": [review.tracks[t].path for t in tracks if t in again.matched],
    }


def merged(one: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """Two results of the service as one: counts add up, and lists follow one another."""

    found = dict(one)
    for key, value in more.items():
        held = found.get(key)
        if key not in found or held is None:
            found[key] = value
        elif isinstance(value, bool) or isinstance(held, bool):
            found[key] = bool(held) or bool(value)
        elif isinstance(value, int | float) and isinstance(held, int | float):
            found[key] = held + value
        elif isinstance(value, list) and isinstance(held, list):
            found[key] = [*held, *value]
        elif isinstance(value, Mapping) and isinstance(held, Mapping):
            found[key] = merged(held, value)
        elif value is not None:
            found[key] = value
    return found


def _slim(
    result: Mapping[str, Any], excluded: Mapping[str, Sequence[str]] | None = None
) -> dict[str, Any]:
    """A result without what the comparison after it said in full of each track."""

    found = {key: value for key, value in result.items() if key != "preview"}
    read = found.get("verification")
    if isinstance(read, Mapping) and isinstance(items := read.get("items"), list):
        albums = {row["path"] for row in found.get("album_locations", ())}

        def evidence(item: Mapping[str, Any]) -> dict[str, Any]:
            # A scoped success can hide changes to excluded fields. Retain only
            # their two values and the keys needed for read_back's skipped count.
            full = item.get("full_comparison_differences")
            scoped = item.get("differences") or ()
            fields = (excluded or {}).get(str(item.get("source_path")), ())
            if not isinstance(full, Mapping):
                return {"full_comparison_differences": tuple(full or ())}
            return {
                "full_comparison_status": item.get("full_comparison_status", item.get("status")),
                "full_comparison_differences": {
                    key: pair if key not in scoped else None for key, pair in full.items()
                },
                "excluded_expected": {
                    key: value for key, value in expected_tags(item).items() if key in fields
                },
            }

        kept = [
            {key: item.get(key) for key in _READ_BACK}
            | evidence(item)
            | {
                "differences": tuple(item.get("differences") or ()),
            }
            | (
                {
                    "expected": {
                        k: expected_tags(item).get(k) for k in ("album_artist", "album", "date")
                    },
                    "artist_rating_key": item.get("artist_rating_key"),
                }
                if item.get("source_path") in albums
                else {}
            )
            for item in items
            if isinstance(item, Mapping)
        ]
        found["verification"] = {**read, "items": kept}
    return found


def _inside(progress: Progress, before: int, total: int) -> Progress:
    """The steps of one part, told as what of all the tracks is done before it."""

    def step(done: int, of: int, text: str) -> None:
        progress(before, total, plex_detail(text, done, of))

    return step


__all__ = ["PartService", "Sending", "compare_parts", "merged", "send_parts"]
