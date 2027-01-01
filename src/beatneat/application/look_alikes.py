"""Fingerprint look-alikes (0.9.10): what a check found, how sure each group is, and the copies
a person chose. Nothing here removes a file or shows a window."""

from __future__ import annotations

import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal, Self

from beatneat.application.duplicate_recycle import same_physical_file
from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    LookAlikeCoverage,
    LookAlikeScope,
    group_key,
    keep_order,
    left_alone,
    stores_lossless,
    unproven_keeper,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.config import UserSettings
from beatneat.db.repositories import normalize_path
from beatneat.domain.duplicate_copies import suffix_codec
from beatneat.domain.source_damage import SourceIntegrityClass

Fact = Literal["quality", "check", "length", "size", "identified", "tags", "cover"]
FACTS: Final[tuple[Fact, ...]] = (
    "quality",
    "check",
    "length",
    "size",
    "identified",
    "tags",
    "cover",
)

DoubtKind = Literal[
    "damaged",  # every copy failed the integrity check
    "format",  # one copy may have been made from the other
    "held",  # the ranking of Duplicates leaves the group to a person
    "length",
    "length_unknown",
    "title",
    "artist",
    "album",
    "too_many",
]
LeftOutReason = Literal[
    "not_a_group",  # the copies no longer share a fingerprint, or one copy is left
    "copy_changed",  # a copy to remove changed or is not there any more
    "keep_changed",  # the copy that stays changed or is not there any more
    "same_file",  # both names reach one file
]

# How many copies of one group a check reads. A group with more is never sure.
GROUP_COPIES: Final = 256
# One question names every copy, so it asks for at most this many; the others stay marked.
REMOVE_COPIES: Final = 256
# The most files, staying ones included, that one removal takes.
REMOVE_FILES: Final = 1024
# A check reads this many groups at a time: it can pause and show its progress between them.
_CHUNK: Final = 500


@dataclass(frozen=True, slots=True)
class Doubt:
    """One reason to listen before a copy goes."""

    kind: DoubtKind
    # How many seconds the longest copy is longer than the shortest ("length").
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class LookAlike:
    """One group as the page shows it."""

    group: DuplicateCandidateGroup
    # The copies, the best first, by the ranking of Duplicates; and the rule that decided it.
    order: tuple[Path, ...]
    decided_by: str
    # None: BeatNeat does not know which copy is the best one.
    suggested: Path | None
    # Why the ranking of Duplicates leaves the group to a person: its refusal code.
    held: str | None
    # None of these: the group is sure.
    doubts: tuple[Doubt, ...]
    # The facts in which the copies differ, each with the records that have the better value
    # (none where no value is better than another).
    differs: Mapping[Fact, frozenset[int]]
    # The song's name as the best copy has it, else its file name.
    song: str
    # 0.9.11: the copies the person made, which the setting leaves alone, each with its song.
    own: Mapping[Path, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.group.key

    @property
    def sure(self) -> bool:
        return self.suggested is not None and not self.doubts

    @property
    def members(self) -> tuple[DuplicateCandidateMember, ...]:
        return self.group.members

    def member(self, path: Path) -> DuplicateCandidateMember | None:
        return next((member for member in self.members if member.path == path), None)

    @property
    def lossless_beside_lossy(self) -> bool:
        """The best copy is lossless, and another one is a lossy file."""

        best = self.member(self.order[0])
        return (
            best is not None
            and best.made_from is None
            and stores_lossless(best)
            and not all(map(stores_lossless, self.members))
        )

    @property
    def unread(self) -> bool:
        """Whether the header that says what a copy is could not be read."""

        return any(member.codec == "unread" for member in self.members)

    @property
    def suggested_unchecked(self) -> bool:
        """Whether the suggested copy was never checked for damage (or by an older check)."""

        member = None if self.suggested is None else self.member(self.suggested)
        return member is not None and member.integrity in {"not_checked", "outdated"}

    def others(self, keep: Path) -> frozenset[Path]:
        return frozenset(member.path for member in self.members if member.path != keep)

    @property
    def goes_for_suggested(self) -> frozenset[Path]:
        """What the suggestion marks: every other copy but those the setting leaves alone."""

        if self.suggested is None:
            return frozenset()
        return self.others(self.suggested) - self.own.keys()


def known_name(member: DuplicateCandidateMember, name: Literal["title", "artist", "album"]) -> str:
    """The name the identification gave, else the file's tag; empty when neither is known."""

    identified = getattr(member, f"identified_{name}")
    return str(identified or getattr(member, name) or "").strip()


def _name_key(text: str) -> str:
    return " ".join(text.casefold().split())


def _format(member: DuplicateCandidateMember) -> str:
    codec = suffix_codec(str(member.path), lossless=stores_lossless(member))
    return member.path.suffix.casefold() if codec == "unknown" else codec


def _mixed_formats(members: Sequence[DuplicateCandidateMember]) -> bool:
    """Whether one copy may have been made from another one. A copy that BeatNeat made from a
    lossy file is as good as that file: it counts with the file's format beside lossy copies,
    and says nothing against a lossless one."""

    plain = [member for member in members if member.made_from is None]
    formats = {_format(member) for member in plain}
    if not any(map(stores_lossless, plain)):
        formats |= {it.made_from.codec for it in members if it.made_from is not None}
    return len(formats) > 1


def _held(order: Sequence[DuplicateCandidateMember], settings: UserSettings) -> str | None:
    """Why no copy goes for the best one without a person's decision."""

    best, *others = order
    others = [member for member in others if not left_alone(member, settings)]
    if not others:
        return "own_copies"
    codes = (unproven_keeper(best, member, settings) for member in others)
    return next((code for code in codes if code is not None), None)


def _doubts(
    group: DuplicateCandidateGroup,
    members: Sequence[DuplicateCandidateMember],
    held: str | None,
    tolerance_seconds: float,
) -> tuple[Doubt, ...]:
    """``members``: the copies that are compared, all or all but the person's own."""

    found: list[Doubt] = []
    if held == "kept_copy_damaged":
        found.append(Doubt("damaged"))
    if _mixed_formats(members):
        found.append(Doubt("format"))
    elif held is not None and not found:
        found.append(Doubt("held"))
    if group.members_truncated:
        found.append(Doubt("too_many"))
    lengths = [member.duration_seconds for member in members]
    known = [length for length in lengths if length is not None]
    if len(known) < len(lengths):
        found.append(Doubt("length_unknown"))
    # A fingerprint covers the start of a song: a longer copy can go on after it.
    if known and (spread := max(known) - min(known)) > tolerance_seconds:
        found.append(Doubt("length", spread))
    names: tuple[Literal["title", "artist", "album"], ...] = ("title", "artist", "album")
    for name in names:
        values = {_name_key(known_name(member, name)) for member in members} - {""}
        if len(values) > 1:
            found.append(Doubt(name))
    return tuple(found)


def _best(values: Mapping[int, object], better: frozenset[int]) -> frozenset[int] | None:
    """None when every copy has the same value; else the copies with the better one."""

    if len(set(values.values())) < 2:
        return None
    return better if len(better) < len(values) else frozenset()


def _leaders(
    members: Sequence[DuplicateCandidateMember], rank: Callable[..., int]
) -> frozenset[int]:
    best = max(rank(member) for member in members)
    return frozenset(
        member.inventory_record_id for member in members if rank(member) == best and best > 0
    )


def _damaged(members: Sequence[DuplicateCandidateMember]) -> frozenset[int]:
    return frozenset(member.inventory_record_id for member in members if member.damaged)


def _better_quality(members: Sequence[DuplicateCandidateMember]) -> frozenset[int]:
    """The higher bit rate, among lossy files of one format. Nothing else can be compared here:
    a lossless file can be made from a lossy one, and its bit rate says how well it is packed."""

    if any(map(stores_lossless, members)) or _mixed_formats(members):
        return frozenset()
    return _leaders(members, lambda member: member.bitrate or 0) - _damaged(members)


_KNOWN_PROBLEMS: Final[frozenset[SourceIntegrityClass]] = frozenset(
    {"attention", "repairable", "fail", "damaged"}
)


def _tags_filled(member: DuplicateCandidateMember) -> int:
    return sum(
        bool(value and value.strip()) for value in (member.title, member.artist, member.album)
    )


def _differences(group: DuplicateCandidateGroup) -> dict[Fact, frozenset[int]]:
    members = group.members
    identified = _leaders(members, lambda member: int(member.identified_title is not None))
    compared: dict[Fact, tuple[dict[int, object], frozenset[int]]] = {
        "quality": (
            {
                member.inventory_record_id: (
                    member.path.suffix.casefold(),
                    member.bitrate,
                    member.sample_rate,
                    member.channels,
                )
                for member in members
            },
            _better_quality(members),
        ),
        # A copy that was not checked is no difference and no better: nothing is known of it.
        "check": (
            {
                member.inventory_record_id: "damaged"
                if member.damaged
                else member.integrity
                if member.integrity in _KNOWN_PROBLEMS
                else None
                for member in members
            },
            frozenset(
                member.inventory_record_id
                for member in members
                if member.integrity == "pass" and not member.damaged
            ),
        ),
        "length": (
            {
                member.inventory_record_id: None
                if member.duration_seconds is None
                else round(member.duration_seconds)
                for member in members
            },
            frozenset(),
        ),
        "size": (
            {member.inventory_record_id: member.size_bytes for member in members},
            frozenset(),
        ),
        "identified": (
            {
                member.inventory_record_id: (
                    member.identified_title,
                    member.identified_artist,
                    member.identified_album,
                    member.identification_candidate_status,
                )
                for member in members
            },
            identified,
        ),
        "tags": (
            {
                member.inventory_record_id: (member.title, member.artist, member.album)
                for member in members
            },
            _leaders(members, _tags_filled),
        ),
        "cover": (
            {member.inventory_record_id: bool(member.artwork_count) for member in members},
            _leaders(members, lambda member: int(bool(member.artwork_count))),
        ),
    }
    return {
        fact: best
        for fact, (values, better) in compared.items()
        if (best := _best(values, better)) is not None
    }


def look_alike(group: DuplicateCandidateGroup, settings: UserSettings) -> LookAlike:
    order = keep_order(group.members, settings)
    held = _held(order.members, settings)
    best = order.members[0]
    names = known_name(best, "title") or best.path.stem, known_name(best, "artist")
    own = {
        member.path: str(member.own_copy_of)
        for member in order.members
        if left_alone(member, settings)
    }
    compared = [member for member in order.members if member.path not in own]
    return LookAlike(
        group=group,
        order=tuple(member.path for member in order.members),
        decided_by=order.decided_by,
        suggested=None if held else best.path,
        held=held,
        doubts=_doubts(
            group,
            compared if len(compared) > 1 else group.members,
            held,
            settings.duplicate_copies_duration_tolerance_seconds,
        ),
        own=own,
        differs=_differences(group),
        song=" · ".join(name for name in names if name),
    )


def same_copies(before: LookAlike, now: LookAlike) -> bool:
    """Whether a choice made on ``before`` still holds: the same files, and none of them turned
    out to be damaged since."""

    return before.group.members == now.group.members and {
        member.path for member in before.members if member.damaged
    } == {member.path for member in now.members if member.damaged}


@dataclass(frozen=True, slots=True)
class CheckedScope:
    """What a check covered and when: its answer belongs to this scope and this time."""

    when: datetime
    coverage: LookAlikeCoverage
    # Tracks outside the scope that were not compared: a copy could be among them.
    elsewhere: int = 0
    # A cancelled check read only so many groups of all.
    part: tuple[int, int] | None = None

    @property
    def complete(self) -> bool:
        """Every track was compared with every other. Only then an empty list proves that no
        tracks sound the same."""

        return self.part is None and self.coverage.complete and not self.elsewhere


@dataclass(slots=True)
class LookAlikeCheck:
    """One check. Pause stops it between two reads; :meth:`read` then goes on from there."""

    service: DuplicateAnalysisService
    settings: UserSettings
    scope: LookAlikeScope | None = None
    ids: tuple[int, ...] | None = None
    coverage: LookAlikeCoverage = field(default_factory=LookAlikeCoverage)
    elsewhere: int = 0
    # How many groups were read, and what they are. Replaced as one, since the window can look
    # while the next groups are read.
    so_far: tuple[int, tuple[LookAlike, ...]] = (0, ())

    @property
    def place(self) -> int:
        return self.so_far[0]

    @property
    def found(self) -> tuple[LookAlike, ...]:
        return self.so_far[1]

    @property
    def finished(self) -> bool:
        return self.ids is not None and self.place >= len(self.ids)

    def covered(self, when: datetime) -> CheckedScope:
        part = None if self.finished else (self.place, len(self.ids or ()))
        return CheckedScope(when, self.coverage, self.elsewhere, part)

    def left_here(self) -> LookAlikeCheck:
        """This check as far as it came. A Cancel shows it and waits for no read."""

        return replace(self)

    def read(self, progress: Callable[[int, int], object], stopped: Callable[[], bool]) -> Self:
        if self.ids is None:
            listing = self.service.list_look_alikes(self.scope)
            self.coverage, self.elsewhere = listing.coverage, listing.elsewhere
            self.ids = listing.ids
        while not self.finished and not stopped():
            place, found = self.so_far
            chunk = self.ids[place : place + _CHUNK]
            read: list[LookAlike] = []
            for group in self.service.read_look_alikes(chunk, member_limit=GROUP_COPIES):
                pause_for_gui()
                read.append(look_alike(group, self.settings))
            self.so_far = place + len(chunk), (*found, *read)
            progress(self.place, len(self.ids))
        return self


@dataclass(frozen=True, slots=True)
class ChosenFile:
    """A file as the person saw it."""

    path: Path
    size_bytes: int
    modified_time_ns: int

    def __post_init__(self) -> None:
        if not self.path.is_absolute():
            raise ValueError("A chosen file needs its full path.")
        for value in (self.size_bytes, self.modified_time_ns):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("A chosen file needs the size and time it was shown with.")

    @classmethod
    def of(cls, member: DuplicateCandidateMember) -> ChosenFile:
        return cls(member.path, member.size_bytes, member.modified_time_ns)

    @property
    def key(self) -> str:
        return normalize_path(self.path)

    @property
    def identity(self) -> tuple[int, int]:
        return self.size_bytes, self.modified_time_ns


@dataclass(frozen=True, slots=True)
class ChosenGroup:
    """One group as a person decided it: the copies that stay, the best first, and those that go.

    A removed copy's plays, ratings and playlist places go to a copy that stays: the best one of
    its own kind (lossless or lossy), else the first one. A playlist setting of Duplicates can
    name another one.
    """

    digest: str
    duration_ms: int
    stays: tuple[ChosenFile, ...]
    goes: tuple[ChosenFile, ...]

    def __post_init__(self) -> None:
        if len(self.digest) != 64 or not set(self.digest) <= set("0123456789abcdef"):
            raise ValueError("A chosen group needs its fingerprint.")
        if (
            not isinstance(self.duration_ms, int)
            or isinstance(self.duration_ms, bool)
            or self.duration_ms < 1
        ):
            raise ValueError("A chosen group needs the length of its fingerprint.")
        if not self.stays:
            raise ValueError("One copy of a group always stays.")
        if not self.goes:
            raise ValueError("A chosen group names a copy to remove.")
        if len({file.key for file in self.files}) != len(self.files):
            raise ValueError("A file is named once: it stays or it goes.")

    @property
    def key(self) -> str:
        return group_key(self.digest, self.duration_ms)

    @property
    def files(self) -> tuple[ChosenFile, ...]:
        return (*self.stays, *self.goes)

    def document(self) -> dict[str, Any]:
        def listed(files: Sequence[ChosenFile]) -> list[list[Any]]:
            return [[str(file.path), *file.identity] for file in files]

        return {
            "digest": self.digest,
            "duration_ms": self.duration_ms,
            "stays": listed(self.stays),
            "goes": listed(self.goes),
        }

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> ChosenGroup:
        def read(files: object) -> tuple[ChosenFile, ...]:
            if not isinstance(files, list):
                raise ValueError("A saved choice lists its files.")
            return tuple(ChosenFile(Path(path), size, modified) for path, size, modified in files)

        return cls(
            str(document["digest"]),
            document["duration_ms"],
            read(document["stays"]),
            read(document["goes"]),
        )


@dataclass(frozen=True, slots=True)
class LeftOutGroup:
    key: str
    reason: LeftOutReason
    path: Path


# A group as the page showed it, with the copies marked for removal.
Mark = tuple[LookAlike, frozenset[Path]]


def chosen(shown: LookAlike, remove: frozenset[Path]) -> ChosenGroup:
    """The marked group as the removal takes it."""

    place = {path: number for number, path in enumerate(shown.order)}
    files = [
        (member.path in remove, ChosenFile.of(member))
        for member in sorted(shown.members, key=lambda member: place[member.path])
    ]
    return ChosenGroup(
        digest=shown.group.fingerprint_digest,
        duration_ms=shown.group.duration_ms,
        stays=tuple(file for gone, file in files if not gone),
        goes=tuple(file for gone, file in files if gone),
    )


def same_on_disk(file: ChosenFile) -> bool:
    """Whether the file is still the one the person saw."""

    try:
        found = file.path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(found.st_mode) and (found.st_size, found.st_mtime_ns) == file.identity


def for_one_question(marks: Sequence[Mark], limit: int = REMOVE_COPIES) -> tuple[Mark, ...]:
    """The first groups that one question can hold. A group is never split, so the first one
    always fits."""

    copies = files = 0
    for place, (shown, remove) in enumerate(marks):
        copies += len(remove)
        files += len(shown.members)
        if place and (copies > limit or files > REMOVE_FILES):
            return tuple(marks[:place])
    return tuple(marks)


def chosen_problem(group: ChosenGroup, now: DuplicateCandidateGroup | None) -> LeftOutGroup | None:
    """Why this group is not touched, or None. ``now`` is the group read again: when a copy is
    not the one the person saw, the whole group is left out."""

    if now is None:
        return LeftOutGroup(group.key, "not_a_group", group.stays[0].path)
    current = {
        normalize_path(member.path): (member.size_bytes, member.modified_time_ns)
        for member in now.members
    }
    for file in group.files:
        if current.get(file.key) != file.identity or not same_on_disk(file):
            reason: LeftOutReason = "keep_changed" if file in group.stays else "copy_changed"
            return LeftOutGroup(group.key, reason, file.path)
    for file in group.goes:
        if any(same_physical_file(file.path, kept.path) for kept in group.stays):
            return LeftOutGroup(group.key, "same_file", file.path)
    return None
