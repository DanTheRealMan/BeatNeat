"""Read-only, explainable album cohort inference."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from beatneat.audio.media import is_supported_media_path

_MAX_TRACKS = 100_000
_MAX_COHORT_SIZE = 10_000
_MAX_TEXT = 500
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class CohortTrack:
    """One immutable inventory snapshot used only for inference."""

    path: Path
    album_artist: str | None
    album: str | None
    artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    date: str | None
    genre: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not is_supported_media_path(self.path):
            raise ValueError("Cohort source must be a supported audio path.")
        for name in ("album_artist", "album", "artist", "date", "genre"):
            _validate_optional_text(name, getattr(self, name))
        for name in ("track_number", "track_total", "disc_number", "disc_total"):
            _validate_position(name, getattr(self, name))


@dataclass(frozen=True, slots=True)
class ConsensusValue[T: str | int]:
    """One supported field proposal and its complete-cohort confidence."""

    value: T
    support: int
    observations: int
    method: str = "tag_consensus"

    @property
    def confidence(self) -> float:
        return self.support / self.observations


@dataclass(frozen=True, slots=True)
class CohortIssue:
    """An explainable inconsistency that should remain visible to Review."""

    code: str
    summary: str
    paths: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class AlbumCohort:
    """One read-only album grouping and its consensus proposals."""

    key: str
    members: tuple[CohortTrack, ...]
    album_artist: ConsensusValue[str] | None
    track_total: ConsensusValue[int] | None
    disc_total: ConsensusValue[int] | None
    date: ConsensusValue[str] | None
    genre: ConsensusValue[str] | None
    issues: tuple[CohortIssue, ...]


def infer_album_cohorts(
    tracks: tuple[CohortTrack, ...],
    *,
    minimum_members: int = 2,
    minimum_confidence: float = 0.6,
) -> tuple[AlbumCohort, ...]:
    """Group inventory snapshots and return proposals without persistence or file mutation."""

    if len(tracks) > _MAX_TRACKS:
        raise ValueError("Album inference accepts at most 100000 tracks per run.")
    if minimum_members < 2 or minimum_members > _MAX_COHORT_SIZE:
        raise ValueError("Minimum cohort size must be between 2 and 10000.")
    if (
        isinstance(minimum_confidence, bool)
        or not isinstance(minimum_confidence, (int, float))
        or not math.isfinite(minimum_confidence)
        or not 0.5 < minimum_confidence <= 1
    ):
        raise ValueError("Minimum confidence must be finite and greater than 0.5 through 1.0.")

    grouped: dict[str, list[CohortTrack]] = defaultdict(list)
    for track in tracks:
        key = _cohort_key(track)
        if key is not None:
            grouped[key].append(track)

    cohorts: list[AlbumCohort] = []
    for key, members in grouped.items():
        if len(members) < minimum_members:
            continue
        if len(members) > _MAX_COHORT_SIZE:
            raise ValueError("One album cohort exceeds the 10000-track safety bound.")
        ordered = tuple(sorted(members, key=lambda item: _path_key(item.path)))
        cohorts.append(
            AlbumCohort(
                key=key,
                members=ordered,
                album_artist=_consensus(
                    tuple(member.album_artist for member in ordered),
                    observations=len(ordered),
                    minimum_confidence=minimum_confidence,
                ),
                track_total=(
                    _consensus(
                        tuple(member.track_total for member in ordered),
                        observations=len(ordered),
                        minimum_confidence=minimum_confidence,
                    )
                    or _inferred_track_total(ordered)
                ),
                disc_total=(
                    _consensus(
                        tuple(member.disc_total for member in ordered),
                        observations=len(ordered),
                        minimum_confidence=minimum_confidence,
                    )
                    or _inferred_disc_total(ordered)
                ),
                date=_consensus(
                    tuple(member.date for member in ordered),
                    observations=len(ordered),
                    minimum_confidence=minimum_confidence,
                ),
                genre=_consensus(
                    tuple(member.genre for member in ordered),
                    observations=len(ordered),
                    minimum_confidence=minimum_confidence,
                ),
                issues=_cohort_issues(ordered),
            )
        )
    return tuple(sorted(cohorts, key=lambda cohort: cohort.key))


def _cohort_key(track: CohortTrack) -> str | None:
    if not track.album:
        return None
    album = cohort_tag_key(track.album)
    if track.album_artist:
        owner = f"album-artist:{cohort_tag_key(track.album_artist)}"
    else:
        owner = f"directory:{_path_key(track.path.parent)}"
    return f"{owner}|album:{album}"


def _consensus[T: str | int](
    values: tuple[T | None, ...],
    *,
    observations: int,
    minimum_confidence: float,
) -> ConsensusValue[T] | None:
    present = tuple(value for value in values if value is not None)
    if not present:
        return None
    counts = Counter(present)
    top = counts.most_common()
    value, support = top[0]
    if support < 2 or support / observations < minimum_confidence:
        return None
    if len(top) > 1 and top[1][1] == support:
        return None
    return ConsensusValue(value=value, support=support, observations=observations)


def _cohort_issues(members: tuple[CohortTrack, ...]) -> tuple[CohortIssue, ...]:
    issues: list[CohortIssue] = []
    positions: dict[tuple[int, int], list[Path]] = defaultdict(list)
    for member in members:
        if member.track_number is not None:
            positions[(member.disc_number or 1, member.track_number)].append(member.path)
        if (
            member.track_number is not None
            and member.track_total is not None
            and member.track_number > member.track_total
        ):
            issues.append(
                CohortIssue(
                    code="track_out_of_range",
                    summary=(
                        f"Track {member.track_number} exceeds declared total {member.track_total}."
                    ),
                    paths=(member.path,),
                )
            )
        if (
            member.disc_number is not None
            and member.disc_total is not None
            and member.disc_number > member.disc_total
        ):
            issues.append(
                CohortIssue(
                    code="disc_out_of_range",
                    summary=(
                        f"Disc {member.disc_number} exceeds declared total {member.disc_total}."
                    ),
                    paths=(member.path,),
                )
            )
    for (disc, track), paths in sorted(positions.items()):
        if len(paths) > 1:
            issues.append(
                CohortIssue(
                    code="duplicate_position",
                    summary=f"Disc {disc}, track {track} appears more than once.",
                    paths=tuple(sorted(paths, key=_path_key)),
                )
            )
    _append_conflict_issue(issues, members, field="track_total")
    _append_conflict_issue(issues, members, field="disc_total")
    return tuple(sorted(issues, key=lambda issue: (issue.code, issue.summary)))


def _inferred_track_total(members: tuple[CohortTrack, ...]) -> ConsensusValue[int] | None:
    if any(member.track_total is not None for member in members):
        return None
    if any(member.track_number is None or member.disc_number != 1 for member in members):
        return None
    positions = [member.track_number for member in members if member.track_number is not None]
    unique = set(positions)
    if len(unique) != len(members) or unique != set(range(1, max(unique) + 1)):
        return None
    return ConsensusValue(
        value=max(unique),
        support=len(members),
        observations=len(members),
        method="contiguous_sequence",
    )


def _inferred_disc_total(members: tuple[CohortTrack, ...]) -> ConsensusValue[int] | None:
    if any(member.disc_total is not None for member in members):
        return None
    if any(member.disc_number is None for member in members):
        return None
    discs = {member.disc_number for member in members if member.disc_number is not None}
    if not discs or discs != set(range(1, max(discs) + 1)):
        return None
    return ConsensusValue(
        value=max(discs),
        support=len(members),
        observations=len(members),
        method="observed_disc_range",
    )


def _append_conflict_issue(
    issues: list[CohortIssue], members: tuple[CohortTrack, ...], *, field: str
) -> None:
    values = {getattr(member, field) for member in members if getattr(member, field) is not None}
    if len(values) > 1:
        issues.append(
            CohortIssue(
                code=f"conflicting_{field}",
                summary=f"Cohort contains conflicting {field.replace('_', ' ')} values.",
                paths=tuple(
                    member.path for member in members if getattr(member, field) is not None
                ),
            )
        )


def _validate_optional_text(name: str, value: object) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError(f"{name.replace('_', ' ').title()} must be text or None.")
    if not value.strip() or len(value) > _MAX_TEXT or "\x00" in value:
        label = name.replace("_", " ").title()
        raise ValueError(f"{label} must be bounded non-blank text or None.")


def _validate_position(name: str, value: object) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 100_000:
        raise ValueError(f"{name.replace('_', ' ').title()} must be a positive bounded integer.")


def cohort_tag_key(value: str | None) -> str:
    """Compare album cohort tags while retaining punctuation and edition qualifiers."""
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value or "").strip()).casefold()


def _path_key(path: Path) -> str:
    return unicodedata.normalize("NFC", str(path)).casefold()
