"""Mixed covers: the plan of *Use the album's main cover* (0.8.17). Read-only.

The production cover-facts read left about 2,500 albums whose tracks embed different pictures,
most of them with tracks in more than one folder: a song tagged with its original album (the
compilation rulings) whose file still carries the compilation's, soundtrack's or iPod backup's
picture. The fix: write the album's main cover to its odd tracks, after the user pre-reviews
it. This module plans it from the database alone (the album index, the
cover facts, the cover journals and the reviewer decisions); nothing here reads a media file or
writes anything. ``automation/mixed_covers_operations`` previews (reads the main cover's bytes
from the album's own file, checks each odd track on disk) and writes through the existing
artwork transaction.

**The album** is the Albums view's (``album_index``): the tracks that share an album title and an
owner (album artist, else artist), compared without case.

**Left out** (``skipped``), each with a plain reason:

* ``compilation``: the album artist is a Various Artists name and ``mixed_covers_compilations``
  is ``leave`` (the default, ruling (ar): per-track original covers inside a compilation are
  fine). The preview also reads the tracks' compilation flag (``compilation_flag``).
* ``not_mixed``: the album's covered tracks carry one picture (re-encodes count as one).
* ``tie``: no clear main picture (the most carried pictures, or under ``album_folder`` the
  pictures of the folders holding most of the album, tie) while ``mixed_covers_ties`` is
  ``leave``. With ``ask`` (the default since 0.8.19: the user picks in the pre-review) a
  tied album is not left out: it **needs a choice** (``needs_choice``) and lists its tied
  **candidates**, each with its largest rendition, its size, its file, how many tracks carry it,
  from which folders and the odd tracks it would be written to. A stand-in never counts as a
  candidate, so a tie with a stand-in's picture is no tie. A ``choice`` (the SHA-256 of a
  candidate's picture) makes that candidate the main cover; one that names no candidate (or
  another picture than a clear main cover) leaves the album out as ``choice_mismatch``. There is
  never an automatic tie-break.
* ``stand_in_only``: every candidate picture is a stand-in; a stand-in is never the main cover.
* ``no_main_in_folder``: under ``album_folder``, no track of the album's main folder carries a
  picture other than a stand-in.
* ``small``: the largest rendition of the main picture is under the Albums view's small-cover
  size (``albums_small_cover_min_pixels``): Find a better cover is offered instead.
* ``nothing_to_write``: no odd track can be offered (their tags do not read, or their facts are
  not current).
* ``choice_mismatch``: the picture chosen for the album is not (any more) one of its candidates.

**The main picture.** The album's covered tracks are grouped as the Mixed covers rule groups them
(``domain/cover_facts.picture_groups``: the same SHA-256, or difference hashes within 8 bits).
``mixed_covers_main_cover`` decides which group is main: ``most_tracks`` (default) the group most
of the album's tracks carry; ``album_folder`` the group most tracks carry in the folder that
holds most of the album. Tracks whose cover is a stand-in (the cover journal's representative
marker) never vote. Within the main group the **largest rendition** the album's own files carry
is written (most pixels, then most bytes; never a stand-in track's), and its file is the source
of the bytes: no provider lookup.

**The odd tracks** are the album's tracks with current facts whose picture is not the main
picture: another picture (``different_picture``), no picture (``no_picture``) or a picture that
does not read (``unreadable_picture``). A track carrying a smaller rendition of the main picture
is not odd (ruling (as): a cover is replaced only when it is wrong or missing, never merely
because it is small). A track whose tag does not read, or whose facts are not current, is
counted, never offered. Each odd track says whether its current cover is a **reviewed** cover
(an active reviewer cover decision), one a reviewer **kept** (keep the current cover), one
**waiting** to be written (a pending reviewed-cover retry) or a **stand-in**: those are offered
unchecked, never overwritten silently.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.album_index import (
    ALBUM_CACHE,
    AlbumEntry,
    AlbumIndex,
    AlbumTrack,
    album_tracks,
    is_compilation_album,
    read_album_index,
)
from beatneat.application.cover_facts import CurrentFact, current_facts
from beatneat.domain.cover_facts import PictureRendition, picture_groups, pixel_size

type MainCoverRule = Literal["most_tracks", "album_folder"]
type CompilationChoice = Literal["leave", "include"]
type TieChoice = Literal["ask", "leave"]

MAIN_COVER_RULES: Final[tuple[MainCoverRule, ...]] = ("most_tracks", "album_folder")
COMPILATION_CHOICES: Final[tuple[CompilationChoice, ...]] = ("leave", "include")
TIE_CHOICES: Final[tuple[TieChoice, ...]] = ("ask", "leave")
DEFAULT_TIES: Final[TieChoice] = "ask"
DEFAULT_MAIN_COVER: Final[MainCoverRule] = "most_tracks"
DEFAULT_COMPILATIONS: Final[CompilationChoice] = "leave"
DEFAULT_SMALL_COVER_MIN_PIXELS: Final = 300

SKIP_REASONS: Final[tuple[str, ...]] = (
    "compilation",
    "compilation_flag",
    "not_mixed",
    "tie",
    "stand_in_only",
    "no_main_in_folder",
    "small",
    "nothing_to_write",
    "choice_mismatch",
)
ODD_REASONS: Final[tuple[str, ...]] = ("different_picture", "no_picture", "unreadable_picture")
PROTECTIONS: Final[tuple[str, ...]] = ("reviewed", "kept", "waiting", "stand_in")
PROTECTION_WORDS: Final[dict[str, str]] = {
    "reviewed": "a reviewed cover",
    "kept": "a cover a reviewer chose to keep",
    "waiting": "a reviewed cover waiting to be written",
    "stand_in": "a stand-in cover",
}

# Active reviewer cover decisions of the given records (not stale, superseded or revoked):
# record id and whether the decision keeps the current cover.
_COVER_DECISIONS: Final = (
    "SELECT d.inventory_record_id, "
    "coalesce(json_extract(d.document, '$.cover.keep_current'), 0) "
    "FROM reviewer_decisions AS d WHERE d.kind = 'cover' AND d.inventory_record_id IN ({ids}) "
    "AND NOT EXISTS (SELECT 1 FROM reviewer_decision_events AS e "
    "WHERE e.decision_id = d.id AND e.event IN ('stale', 'superseded', 'revoked'))"
)
_CHUNK: Final = 900


@dataclass(frozen=True, slots=True)
class MixedCoverRules:
    """The settings that decide the plan."""

    main_cover: MainCoverRule = DEFAULT_MAIN_COVER
    compilations: CompilationChoice = DEFAULT_COMPILATIONS
    small_cover_min_pixels: int = DEFAULT_SMALL_COVER_MIN_PIXELS
    # 0.8.19 (``mixed_covers_ties``): a tie is offered for the user's pick (ask) or left
    # out (leave).
    ties: TieChoice = DEFAULT_TIES
    require_choice: bool = False

    @classmethod
    def from_settings(cls, settings: Any) -> MixedCoverRules:
        main = str(getattr(settings, "mixed_covers_main_cover", DEFAULT_MAIN_COVER))
        compilations = str(getattr(settings, "mixed_covers_compilations", DEFAULT_COMPILATIONS))
        ties = str(getattr(settings, "mixed_covers_ties", DEFAULT_TIES))
        return cls(
            main_cover="album_folder" if main == "album_folder" else "most_tracks",
            compilations="include" if compilations == "include" else "leave",
            small_cover_min_pixels=int(
                getattr(settings, "albums_small_cover_min_pixels", DEFAULT_SMALL_COVER_MIN_PIXELS)
            ),
            ties="leave" if ties == "leave" else "ask",
            require_choice=getattr(settings, "artwork_selection", "ranked") != "ranked",
        )

    def document(self) -> dict[str, Any]:
        return {
            "main_cover": self.main_cover,
            "compilations": self.compilations,
            "small_cover_min_pixels": self.small_cover_min_pixels,
            "ties": self.ties,
            **({"require_choice": True} if self.require_choice else {}),
        }


def is_compilation_owner(owner: str | None) -> bool:
    """Whether an album's owner (its album artist) names a compilation (the Albums view's own
    rule, ``album_index.is_compilation_album``)."""

    return is_compilation_album(owner)


def folder_of(path: str) -> str:
    """The folder of a library path, in the path's own separators.

    A path with a backslash is a Windows path (``M:\\Music\\…``, a UNC share); any other path
    keeps its forward slashes, so a POSIX library path is never rewritten with backslashes.
    """

    if "\\" in path:
        return str(PureWindowsPath(path).parent)
    return str(PurePosixPath(path).parent)


def _folder_key(path: str) -> str:
    return folder_of(path).casefold()


@dataclass(frozen=True, slots=True)
class PictureSize:
    """A picture's identity and size, as the cover facts read it."""

    sha256: str
    width: int
    height: int
    byte_count: int

    @property
    def short_side(self) -> int:
        return min(self.width, self.height)

    def text(self) -> str:
        return pixel_size(f"{self.width:,}", f"{self.height:,}")

    def document(self) -> dict[str, Any]:
        return {
            "sha256": self.sha256,
            "width": self.width,
            "height": self.height,
            "bytes": self.byte_count,
            "short_side": self.short_side,
        }


@dataclass(frozen=True, slots=True)
class MainCover:
    """The album's main picture and the file its largest rendition comes from."""

    picture: PictureSize
    # Covered tracks carrying any rendition of it (stand-ins included), and of the album.
    tracks: int
    covered: int
    renditions: int
    folders: tuple[str, ...]
    source_record_id: int
    source_path: str
    rule: MainCoverRule

    def document(self) -> dict[str, Any]:
        return {
            **self.picture.document(),
            "tracks": self.tracks,
            "covered_tracks": self.covered,
            "renditions": self.renditions,
            "folders": list(self.folders),
            "source_record_id": self.source_record_id,
            "source_path": self.source_path,
            "source_folder": folder_of(self.source_path),
            "rule": self.rule,
        }


@dataclass(frozen=True, slots=True)
class OddTrack:
    """One track of the album whose cover is not the main picture."""

    record_id: int
    path: str
    title: str | None
    reason: str
    picture: PictureSize | None
    protection: str | None
    size_bytes: int
    modified_time_ns: int

    @property
    def checked(self) -> bool:
        """Offered checked: nothing protects its current cover."""

        return self.protection is None

    @property
    def folder(self) -> str:
        return folder_of(self.path)

    @property
    def pinned(self) -> bool:
        return self.protection in {"kept", "reviewed", "waiting"}

    def why(self) -> str:
        if self.pinned:
            from beatneat.ui.messages_pages import COVER_PINNED

            return COVER_PINNED()
        if self.reason == "no_picture":
            text_ = "It has no cover."
        elif self.reason == "unreadable_picture":
            text_ = "Its cover does not read."
        elif self.picture is not None:
            text_ = f"It carries another picture ({self.picture.text()})."
        else:
            text_ = "It carries another picture."
        if self.protection is not None:
            text_ += (
                f" Its cover is {PROTECTION_WORDS[self.protection]}, so it is left unchecked: "
                "check it only if the main cover is right for it."
            )
        return text_

    def document(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "path": self.path,
            "folder": self.folder,
            "title": self.title,
            "reason": self.reason,
            "picture": None if self.picture is None else self.picture.document(),
            "protection": self.protection,
            "pinned": self.pinned,
            "checked": self.checked,
            "why": self.why(),
        }


@dataclass(frozen=True, slots=True)
class CoverCandidate:
    """0.8.19: one of a tied album's pictures, as the plan would write it: its main
    cover (largest rendition, size, file, tracks, folders) and its odd tracks, or why it cannot
    be written (``skipped``: small, say)."""

    main: MainCover
    odd: tuple[OddTrack, ...] = ()
    skipped: str | None = None
    detail: str = ""

    @property
    def choice(self) -> str:
        """What ``choices`` names to pick it: its picture's SHA-256."""

        return self.main.picture.sha256

    @classmethod
    def from_plan(cls, plan: AlbumCoverPlan) -> CoverCandidate:
        if plan.main is None:  # finish() always sets the main cover
            raise ValueError("A tied picture's plan has no main cover.")
        return cls(main=plan.main, odd=plan.odd, skipped=plan.skipped, detail=plan.detail)

    def document(self) -> dict[str, Any]:
        return {
            **self.main.document(),
            "choice": self.choice,
            "odd_tracks": [track.document() for track in self.odd],
            "tracks_offered": len(self.odd),
            "tracks_checked": sum(1 for track in self.odd if track.checked),
            "skipped": self.skipped,
            "why": self.detail,
        }


@dataclass(frozen=True, slots=True)
class AlbumCoverPlan:
    """One album's plan: its main cover and odd tracks, its tied candidates (a choice is
    needed), or why it is left out."""

    key: str
    title: str
    owner: str
    tracks: int
    compilation: bool
    main: MainCover | None = None
    odd: tuple[OddTrack, ...] = ()
    skipped: str | None = None
    detail: str = ""
    tracks_without_facts: int = 0
    tracks_unreadable_tag: int = 0
    pictures: int = 0
    # 0.8.19: a tied album's candidates, and the picture chosen among them (its SHA-256).
    candidates: tuple[CoverCandidate, ...] = ()
    choice: str | None = None

    @property
    def offered(self) -> bool:
        return self.skipped is None and self.main is not None

    @property
    def needs_choice(self) -> bool:
        """A tie the user picks in the pre-review (``mixed_covers_ties`` ask)."""

        return self.skipped is None and self.main is None and bool(self.candidates)

    @property
    def status(self) -> str:
        return "offered" if self.offered else "needs_choice" if self.needs_choice else "skipped"

    @property
    def checked_tracks(self) -> int:
        return sum(1 for track in self.odd if track.checked)

    def why(self) -> str:
        """The plan in one or two plain sentences."""

        if self.skipped is not None or self.main is None:
            return self.detail
        offered = len(self.odd)
        protected = offered - self.checked_tracks
        sentence = (
            f"The main cover ({self.main.picture.text()}) is carried by "
            f"{_plural(self.main.tracks, 'track')}; {_plural(offered, 'track')} "
            f"{'carries' if offered == 1 else 'carry'} something else."
        )
        if protected:
            sentence += (
                f" {_plural(protected, 'of them has', 'of them have')} a reviewed, kept, waiting "
                "or stand-in cover and stay unchecked."
            )
        if self.tracks_without_facts:
            sentence += (
                f" {_plural(self.tracks_without_facts, 'track has', 'tracks have')} no current "
                "cover facts and are not offered (Read cover facts)."
            )
        return sentence

    def document(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "album": self.title,
            "album_artist": self.owner or None,
            "tracks": self.tracks,
            "compilation": self.compilation,
            "pictures": self.pictures,
            "status": self.status,
            "skipped": self.skipped,
            "why": self.why(),
            "main_cover": None if self.main is None else self.main.document(),
            "odd_tracks": [track.document() for track in self.odd],
            "tracks_offered": len(self.odd),
            "tracks_checked": self.checked_tracks,
            "tracks_without_facts": self.tracks_without_facts,
            "tracks_unreadable_tag": self.tracks_unreadable_tag,
            "needs_choice": self.needs_choice,
            "candidates": [candidate.document() for candidate in self.candidates],
            "choice": self.choice,
        }


@dataclass(frozen=True, slots=True)
class MixedCoversPlan:
    """The plan of several albums, with what it counted."""

    albums: tuple[AlbumCoverPlan, ...]
    rules: MixedCoverRules
    seconds: float
    unknown_keys: tuple[str, ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)

    @property
    def offered(self) -> tuple[AlbumCoverPlan, ...]:
        return tuple(album for album in self.albums if album.offered)

    def skipped_by_reason(self) -> dict[str, int]:
        counted = Counter(album.skipped for album in self.albums if album.skipped is not None)
        return {reason: counted[reason] for reason in SKIP_REASONS if counted[reason]}

    def totals(self) -> dict[str, Any]:
        offered = self.offered
        waiting = [album for album in self.albums if album.needs_choice]
        return {
            "albums": len(self.albums),
            "albums_offered": len(offered),
            "albums_needing_choice": len(waiting),
            "albums_skipped": len(self.albums) - len(offered) - len(waiting),
            "tracks_offered": sum(len(album.odd) for album in offered),
            "tracks_checked": sum(album.checked_tracks for album in offered),
            "skipped_by_reason": self.skipped_by_reason(),
        }


def _count_word(count: int) -> str:
    """A small count in words ("two"), a larger one in digits."""

    words = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
    return words[count] if 0 <= count < len(words) else f"{count:,}"


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count:,} {singular if count == 1 else (plural or singular + 's')}"


# -- one album -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Marks:
    """What protects the album's tracks' current covers (record id -> protection)."""

    stand_in: frozenset[int] = frozenset()
    waiting: frozenset[int] = frozenset()
    reviewed: frozenset[int] = frozenset()
    kept: frozenset[int] = frozenset()

    def protection(self, record_id: int) -> str | None:
        if record_id in self.waiting:
            return "waiting"
        if record_id in self.kept:
            return "kept"
        if record_id in self.reviewed:
            return "reviewed"
        if record_id in self.stand_in:
            return "stand_in"
        return None


def _size(rendition: PictureRendition) -> PictureSize:
    return PictureSize(rendition.sha256, rendition.width, rendition.height, rendition.byte_count)


def plan_album(
    entry: AlbumEntry,
    facts: Mapping[int, CurrentFact],
    tracks: Mapping[int, AlbumTrack],
    marks: _Marks,
    rules: MixedCoverRules,
    choice: str | None = None,
) -> AlbumCoverPlan:
    """The plan of one album (see the module). ``facts``: record id -> current facts (absent:
    none); ``tracks``: record id -> its path, title and identity. ``choice`` (0.8.19):
    the SHA-256 of the picture the user chose for a tied album (any rendition of its group)."""

    compilation = is_compilation_owner(entry.owner)
    records = list(dict.fromkeys(entry.record_ids))
    position = {record: number for number, record in enumerate(records)}
    base = AlbumCoverPlan(
        key=entry.key,
        title=entry.title,
        owner=entry.owner,
        tracks=entry.tracks,
        compilation=compilation,
        tracks_without_facts=sum(1 for record in records if record not in facts),
        tracks_unreadable_tag=sum(
            1 for record in records if record in facts and facts[record].status == "tag_unreadable"
        ),
    )
    if compilation and rules.compilations == "leave":
        return replace(
            base,
            skipped="compilation",
            detail=(
                "A compilation (album artist Various Artists): each track keeps its own original "
                "cover. Settings > Covers and art > Albums view: compilation albums can include "
                "them."
            ),
        )
    covered = [
        (record, picture)
        for record in records
        if (fact := facts.get(record)) is not None and (picture := fact.picture) is not None
    ]
    groups = picture_groups(picture for _record, picture in covered)
    if len(groups) <= 1:
        return replace(
            base,
            pictures=len(groups),
            skipped="not_mixed",
            detail="Its tracks carry one picture." if groups else "No track has a cover read.",
        )
    group_of = {
        rendition.sha256: index for index, group in enumerate(groups) for rendition in group
    }
    record_group = {record: group_of[picture[0]] for record, picture in covered}
    pictures = len(groups)
    base = replace(base, pictures=pictures)

    def votes(chosen: Iterable[int]) -> Counter[int]:
        counted: Counter[int] = Counter()
        for record in chosen:
            group = record_group.get(record)
            if group is not None and record not in marks.stand_in:
                counted[group] += 1
        return counted

    def leaders(counted: Counter[int]) -> list[int]:
        """The groups with the most votes (several: a tie), most carried first."""

        if not counted:
            return []
        top = max(counted.values())
        return sorted(group for group, count in counted.items() if count == top)

    tie_detail = (
        "No clear main cover: its most common pictures are carried by the same number of tracks."
    )
    if rules.main_cover == "album_folder":
        folders = Counter(
            _folder_key(tracks[record].path) for record in records if record in tracks
        )
        ranked_folders = folders.most_common()
        top_count = ranked_folders[0][1] if ranked_folders else 0
        tied_folders = [folder for folder, count in ranked_folders if count == top_count]
        candidates: list[int] = []
        for folder in tied_folders:
            in_folder = [
                record
                for record in records
                if record in tracks and _folder_key(tracks[record].path) == folder
            ]
            candidates.extend(
                group for group in leaders(votes(in_folder)) if group not in candidates
            )
        candidates.sort()
        if not candidates:
            return replace(
                base,
                skipped="no_main_in_folder",
                detail=(
                    "No track in the folder that holds most of this album carries a cover other "
                    "than a stand-in."
                ),
            )
        if len(tied_folders) > 1 and len(candidates) > 1:
            tie_detail = (
                f"No clear main cover: {_count_word(len(tied_folders))} folders hold "
                f"{_plural(top_count, 'track')} of this album each, with different pictures."
            )
    else:
        candidates = leaders(votes(records))
        if not candidates:
            return replace(
                base,
                skipped="stand_in_only",
                detail=(
                    "Every picture its tracks share is a stand-in, and a stand-in is never used "
                    "as an album's main cover."
                ),
            )

    def finish(index: int) -> AlbumCoverPlan:
        """The plan with group ``index`` as the album's main cover."""

        group = groups[index]
        in_group = {rendition.sha256 for rendition in group}
        # The largest rendition the album's own files carry (never a stand-in track's).
        sources = [
            (record, picture)
            for record, picture in covered
            if picture[0] in in_group and record not in marks.stand_in
        ]
        # Among equal renditions, the file whose path sorts first: the same file on every
        # platform (the album's record order follows the scan, and Linux lists a folder
        # unsorted).
        sources.sort(
            key=lambda item: (
                tracks[item[0]].path.casefold() if item[0] in tracks else "\uffff",
                position[item[0]],
            )
        )
        best_record, best = max(sources, key=lambda item: (item[1][2] * item[1][3], item[1][4]))
        rendition = next(item for item in group if item.sha256 == best[0])
        carriers = [record for record, picture in covered if picture[0] in in_group]
        carrier_folders = tuple(
            dict.fromkeys(folder_of(tracks[record].path) for record in carriers if record in tracks)
        )
        source_track = tracks.get(best_record)
        main = MainCover(
            picture=_size(rendition),
            tracks=len(carriers),
            covered=len(covered),
            renditions=len(group),
            folders=carrier_folders,
            source_record_id=best_record,
            source_path="" if source_track is None else source_track.path,
            rule=rules.main_cover,
        )
        if source_track is None:
            return replace(
                base,
                main=main,
                skipped="nothing_to_write",
                detail="The file that holds the main cover is no longer in the Library.",
            )
        if main.picture.short_side < rules.small_cover_min_pixels:
            return replace(
                base,
                main=main,
                skipped="small",
                detail=(
                    f"Its main cover is only {main.picture.text()}, under the "
                    f"{rules.small_cover_min_pixels:,} px small-cover size: Find a better "
                    "cover… instead of copying a small one."
                ),
            )
        odd: list[OddTrack] = []
        for record in records:
            fact = facts.get(record)
            track = tracks.get(record)
            if fact is None or track is None or fact.status == "tag_unreadable":
                continue
            picture = fact.picture
            if picture is not None and picture[0] in in_group:
                continue
            if picture is not None:
                reason = "different_picture"
                size: PictureSize | None = PictureSize(
                    picture[0], picture[2], picture[3], picture[4]
                )
            elif fact.status == "picture_unreadable":
                reason, size = "unreadable_picture", None
            else:
                reason, size = "no_picture", None
            odd.append(
                OddTrack(
                    record_id=record,
                    path=track.path,
                    title=track.title,
                    reason=reason,
                    picture=size,
                    protection=marks.protection(record),
                    size_bytes=track.size_bytes,
                    modified_time_ns=track.modified_time_ns,
                )
            )
        if not odd:
            return replace(
                base,
                main=main,
                skipped="nothing_to_write",
                detail=(
                    "None of its odd tracks can be offered: their tags do not read or their "
                    "cover facts are not current (Read cover facts)."
                ),
            )
        return replace(base, main=main, odd=tuple(odd))

    def chosen_group(options: Sequence[int]) -> int | None:
        if choice is None:
            return None
        return next(
            (
                index
                for index in options
                if any(rendition.sha256 == choice for rendition in groups[index])
            ),
            None,
        )

    if len(candidates) == 1:
        plan = finish(candidates[0])
        if rules.require_choice and choice is None and plan.offered:
            from beatneat.ui.messages_pages import COVER_PICK_MAIN

            return replace(
                base, candidates=(CoverCandidate.from_plan(plan),), detail=COVER_PICK_MAIN()
            )
        if choice is not None and chosen_group(candidates) is None:
            return replace(
                base,
                skipped="choice_mismatch",
                detail=(
                    "The picture chosen for it is no longer its main cover (the album is not a "
                    "tie any more); preview it again."
                ),
            )
        return plan if choice is None else replace(plan, choice=choice)
    # A tie: two or more pictures carried by the same number of tracks.
    if rules.ties == "leave":
        return replace(
            base,
            skipped="tie",
            detail=f"{tie_detail} Choose a cover… lets you pick one.",
        )
    options = tuple(CoverCandidate.from_plan(finish(index)) for index in candidates)
    chosen = chosen_group(candidates)
    if chosen is not None:
        return replace(finish(chosen), choice=choice, candidates=options)
    if choice is not None:
        return replace(
            base,
            candidates=options,
            skipped="choice_mismatch",
            detail=(
                "The picture chosen for it is not one of its tied pictures any more; preview it "
                "again."
            ),
        )
    if all(option.skipped is not None for option in options):
        # No tied picture could be written (each is small, say): left out as the first one is.
        first = options[0]
        return replace(
            base,
            candidates=options,
            skipped=first.skipped,
            detail=f"{tie_detail} {first.detail}",
        )
    return replace(
        base,
        candidates=options,
        detail=(
            f"{tie_detail} Choose the album's main cover: the tied pictures are shown side by "
            "side, and the one you pick is written to the tracks that do not carry it."
        ),
    )


# -- reading ---------------------------------------------------------------------------------


def cover_decisions(session: Session, records: Sequence[int]) -> tuple[set[int], set[int]]:
    """Records with an active reviewer cover decision: (reviewed covers, kept covers)."""

    reviewed: set[int] = set()
    kept: set[int] = set()
    for start in range(0, len(records), _CHUNK):
        chunk = records[start : start + _CHUNK]
        parameters = {f"r{index}": value for index, value in enumerate(chunk)}
        placeholders = ", ".join(f":r{index}" for index in range(len(chunk)))
        statement = text(_COVER_DECISIONS.format(ids=placeholders))  # nosec B608
        for record_id, keep_current in session.execute(statement, parameters):
            (kept if int(keep_current or 0) == 1 else reviewed).add(int(record_id))
    return reviewed, kept


def mixed_album_keys(
    factory: sessionmaker[Session], index: AlbumIndex, rules: MixedCoverRules
) -> list[str]:
    """The albums whose tracks carry more than one picture (the Albums view's Mixed covers
    under ``rules``), in the index's order."""

    facts = ALBUM_CACHE.facts(factory, index)
    if not facts.facts_available:
        return []
    keys: list[str] = []
    for entry in index.albums:
        summary = facts.summaries.get(entry.key)
        if summary is None or not summary.mixed:
            continue
        if rules.compilations == "leave" and is_compilation_owner(entry.owner):
            continue
        keys.append(entry.key)
    return keys


def plan_mixed_covers(
    factory: sessionmaker[Session],
    rules: MixedCoverRules,
    keys: Sequence[str] | None = None,
    *,
    index: AlbumIndex | None = None,
    choices: Mapping[str, str] | None = None,
) -> MixedCoversPlan:
    """Plan ``keys`` (album keys; None: every Mixed covers album) from the database alone.
    ``choices``: album key -> the SHA-256 of the picture chosen for it (a tie)."""

    started = time.perf_counter()
    album_index = index if index is not None else read_album_index(factory)
    wanted = list(dict.fromkeys(keys)) if keys is not None else None
    if wanted is None:
        wanted = mixed_album_keys(factory, album_index, rules)
    entries = [album_index.by_key[key] for key in wanted if key in album_index.by_key]
    unknown = tuple(key for key in wanted if key not in album_index.by_key)
    records = sorted({record for entry in entries for record in entry.record_ids})
    record_set = set(records)
    facts = current_facts(factory, record_set)
    tracks = {track.record_id: track for track in album_tracks(factory, records)}
    record_facts = ALBUM_CACHE.record_facts(factory)
    with factory() as session:
        reviewed, kept = cover_decisions(session, records)
    marks = _Marks(
        stand_in=frozenset(record for record in record_facts.stand_in if record in record_set),
        waiting=frozenset(record for record in record_facts.waiting if record in record_set),
        reviewed=frozenset(reviewed),
        kept=frozenset(kept),
    )
    picked = choices or {}
    albums = tuple(
        plan_album(entry, facts, tracks, marks, rules, picked.get(entry.key)) for entry in entries
    )
    return MixedCoversPlan(
        albums=albums,
        rules=rules,
        seconds=time.perf_counter() - started,
        unknown_keys=unknown,
        counts={"records": len(records), "facts": len(facts)},
    )


__all__ = [
    "COMPILATION_CHOICES",
    "DEFAULT_COMPILATIONS",
    "DEFAULT_MAIN_COVER",
    "DEFAULT_TIES",
    "MAIN_COVER_RULES",
    "ODD_REASONS",
    "PROTECTIONS",
    "PROTECTION_WORDS",
    "SKIP_REASONS",
    "TIE_CHOICES",
    "AlbumCoverPlan",
    "CompilationChoice",
    "CoverCandidate",
    "MainCover",
    "MainCoverRule",
    "MixedCoverRules",
    "MixedCoversPlan",
    "OddTrack",
    "PictureSize",
    "TieChoice",
    "folder_of",
    "is_compilation_owner",
    "mixed_album_keys",
    "plan_album",
    "plan_mixed_covers",
]
