"""File-level user ratings and play counts a duplicate removal carries (0.7.98 part A).

Duplicate removal checks whether the removed track is part of a playlist or collection, was
given stars, or was tagged; if so, the remaining track receives that metadata, so it is not lost
when the lesser-quality duplicate is removed.

Players store a listener's stars and play counts in the file itself:

* ID3 (MP3, MP2): ``POPM`` popularimeter frames, one per player (its e-mail: Windows Media Player
  writes ``Windows Media Player 9 Series``, MediaMonkey ``no@email``; a rating byte 1-255 and an
  optional play counter), the ``PCNT`` play counter, and the text frames ``TXXX:RATING`` (foobar2000
  and others, 1-5 or 0-100), ``TXXX:FMPS_Rating`` (0.0-1.0) and ``TXXX:FMPS_Playcount``
  (freedesktop.org's Free Media Player Specifications);
* Vorbis comments (FLAC, Ogg): ``RATING``, ``FMPS_RATING``, ``FMPS_PLAYCOUNT``;
* MP4 (M4A): MediaMonkey's ``rate`` atom (0-100) and the iTunes-style freeform atoms
  ``----:com.apple.iTunes:RATING``, ``FMPS_Rating`` and ``FMPS_Playcount``. The ``rtng`` atom is
  **not** a listener's rating: it is iTunes' content advisory (0 none, 1 or 4 explicit, 2 clean),
  a fact of the recording that a tag write never treats as stars;
* ASF (WMA): ``WM/SharedUserRating`` (Windows: 1, 25, 50, 75, 99 for one to five stars),
  ``FMPS/Rating`` and ``FMPS/Playcount``.

A frame's *identity* names the player it belongs to (``id3:popm:no@email``, ``vorbis:rating``,
...): two copies of one tag system hold the same identity when the same player rated both.
:func:`plan_user_frames` merges the removed copies' frames into the kept copy's, identity by
identity, under the settings:

* ``duplicate_copies_user_data_rating``: ``prefer_kept`` (default) keeps a rating the kept copy
  already has and adds only the ones it lacks; ``prefer_highest`` takes the higher of the two;
  ``prefer_removed`` lets the removed copy's rating replace the kept copy's;
* ``duplicate_copies_user_data_play_counts``: ``add`` (default) adds the removed copy's count to
  the kept copy's (the plays happened on either copy), ``highest`` keeps the larger, ``off``
  carries none;
* ``duplicate_copies_user_data_file_frames``: ``same_or_fmps`` (default) carries same-tag-system
  frames identity by identity and, between tag systems (an MP3's POPM onto a FLAC), writes the
  removed copy's best rating and play count as the kept format's FMPS frames (the one
  cross-player standard); ``same_format_only`` carries only same-tag-system frames (the others are
  listed); ``off`` carries no file frame.

:class:`UserFramePlan` is what one write sets: exactly the listed frames (each replaces the frames
of its identity), nothing else; the tag-preservation invariant treats exactly those identities as
managed (``user_frames:<identity>``) and keeps every other frame byte for byte. Pure values; no
I/O (``audio/user_frames`` reads and writes the files).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

FIELD_PREFIX: Final = "user_frames:"
RATING_POLICIES: Final[tuple[str, ...]] = ("prefer_kept", "prefer_highest", "prefer_removed")
PLAY_COUNT_POLICIES: Final[tuple[str, ...]] = ("add", "highest", "off")
FILE_FRAME_POLICIES: Final[tuple[str, ...]] = ("same_or_fmps", "same_format_only", "off")
RATING_POLICY_LABELS: Final[Mapping[str, str]] = {
    "prefer_kept": "keep the kept copy's rating; add the removed copy's only where it has none",
    "prefer_highest": "the higher of the two ratings",
    "prefer_removed": "the removed copy's rating replaces the kept copy's",
}
PLAY_COUNT_POLICY_LABELS: Final[Mapping[str, str]] = {
    "add": "the kept copy's count plus the removed copy's",
    "highest": "the larger of the two counts",
    "off": "play counts are not carried",
}
FILE_FRAME_POLICY_LABELS: Final[Mapping[str, str]] = {
    "same_or_fmps": "same-format frames by player; another format's as the FMPS frames",
    "same_format_only": "same-format frames by player only",
    "off": "no file frame is carried",
}

# Tag systems by file suffix (the formats whose writers manage these frames; APEv2, WAV and AIFF
# writers leave them as they are).
_SYSTEMS: Final[Mapping[str, str]] = {
    ".mp3": "id3",
    ".mp2": "id3",
    ".m4a": "mp4",
    ".mp4": "mp4",
    ".m4b": "mp4",
    ".flac": "vorbis",
    ".ogg": "vorbis",
    ".opus": "vorbis",
    ".oga": "vorbis",
    ".wma": "asf",
    ".asf": "asf",
}
USER_FRAME_SUFFIXES: Final = frozenset(_SYSTEMS)
MP4_FREEFORM_PREFIX: Final = "----:com.apple.iTunes:"
MAX_FRAME_TEXT: Final = 64

# The kinds of each recognized name (casefolded): a rating, a play count; POPM holds both.
_TEXT_KINDS: Final[Mapping[str, str]] = {
    "rating": "rating",
    "fmps_rating": "rating",
    "fmps_playcount": "play_count",
}
_ASF_KINDS: Final[Mapping[str, str]] = {
    "wm/shareduserrating": "rating",
    "fmps/rating": "rating",
    "fmps/playcount": "play_count",
}
# The FMPS frames each tag system writes for a carry between tag systems: (identity, key).
FMPS_RATING: Final[Mapping[str, tuple[str, str]]] = {
    "id3": ("id3:txxx:fmps_rating", "TXXX:FMPS_Rating"),
    "vorbis": ("vorbis:fmps_rating", "FMPS_RATING"),
    "mp4": ("mp4:fmps_rating", f"{MP4_FREEFORM_PREFIX}FMPS_Rating"),
    "asf": ("asf:fmps/rating", "FMPS/Rating"),
}
FMPS_PLAYCOUNT: Final[Mapping[str, tuple[str, str]]] = {
    "id3": ("id3:txxx:fmps_playcount", "TXXX:FMPS_Playcount"),
    "vorbis": ("vorbis:fmps_playcount", "FMPS_PLAYCOUNT"),
    "mp4": ("mp4:fmps_playcount", f"{MP4_FREEFORM_PREFIX}FMPS_Playcount"),
    "asf": ("asf:fmps/playcount", "FMPS/Playcount"),
}


def tag_system_of(suffix: str) -> str | None:
    """``id3``, ``mp4``, ``vorbis`` or ``asf`` for a supported suffix, else None."""

    return _SYSTEMS.get(suffix.casefold())


# -- identities -----------------------------------------------------------------------------------


def id3_identity(frame_id: str, *, desc: str = "", email: str = "") -> str | None:
    """The identity of an ID3 frame (POPM by its e-mail, PCNT, a recognized TXXX), else None."""

    if frame_id == "POPM":
        return f"id3:popm:{email.casefold()}"
    if frame_id == "PCNT":
        return "id3:pcnt"
    if frame_id == "TXXX":
        name = desc.strip().casefold()
        if name in _TEXT_KINDS:
            return f"id3:txxx:{name}"
    return None


def vorbis_identity(key: str) -> str | None:
    name = key.strip().casefold()
    return f"vorbis:{name}" if name in _TEXT_KINDS else None


def mp4_identity(key: str) -> str | None:
    if key == "rate":
        return "mp4:rate"
    if key.startswith(MP4_FREEFORM_PREFIX):
        name = key[len(MP4_FREEFORM_PREFIX) :].strip().casefold()
        if name in _TEXT_KINDS:
            return f"mp4:{name}"
    return None


def asf_identity(key: str) -> str | None:
    name = key.strip().casefold()
    return f"asf:{name}" if name in _ASF_KINDS else None


def field_of(identity: str) -> str:
    """The tag-preservation field of an identity (``user_frames:<identity>``)."""

    return f"{FIELD_PREFIX}{identity}"


def kind_of(identity: str) -> str:
    """``popm`` (a rating and a counter), ``rating`` or ``play_count``."""

    if identity.startswith("id3:popm:"):
        return "popm"
    if identity == "id3:pcnt":
        return "play_count"
    if identity == "mp4:rate":
        return "rating"
    name = identity.split(":", 1)[1]
    if name.startswith("txxx:"):
        name = name[len("txxx:") :]
    return _ASF_KINDS.get(name) or _TEXT_KINDS.get(name) or "rating"


# -- values ---------------------------------------------------------------------------------------


def _number(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        value = float(str(text).strip())
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def _stars(fraction: float) -> float:
    """A fraction rounded to the nearest fifth (one to five stars)."""

    return max(0.2, min(1.0, round(fraction * 5) / 5))


def normalized_rating(identity: str, rating: str | None) -> float | None:
    """A frame's rating as a fraction 0.2-1.0 (one to five stars; FMPS keeps its own value), or
    None when it holds no rating (0, empty, unreadable)."""

    value = _number(rating)
    if value is None or value <= 0:
        return None
    if identity.startswith("id3:popm:"):
        # The Windows Media Player / MediaMonkey bands: 1-31 one star ... 224-255 five.
        byte = int(value)
        if byte <= 0:
            return None
        for limit, stars in ((31, 0.2), (95, 0.4), (159, 0.6), (223, 0.8)):
            if byte <= limit:
                return stars
        return 1.0
    if identity.endswith("fmps_rating") or identity == "asf:fmps/rating":
        return max(0.0, min(1.0, value)) or None
    if identity == "asf:wm/shareduserrating":
        for limit, stars in ((24, 0.2), (49, 0.4), (74, 0.6), (98, 0.8)):
            if value <= limit:
                return stars
        return 1.0
    # RATING text frames and MediaMonkey's MP4 rate: 1-5 stars, 0-10 or 0-100.
    if value <= 5:
        return _stars(value / 5)
    if value <= 10:
        return _stars(value / 10)
    if value <= 100:
        return _stars(value / 100)
    return None


def fmps_text(fraction: float) -> str:
    """An FMPS rating's text (``0.8``)."""

    text = f"{round(max(0.0, min(1.0, fraction)), 3):.3f}".rstrip("0").rstrip(".")
    return text or "0"


@dataclass(frozen=True, slots=True)
class UserFrame:
    """One stored rating or play-count frame: its identity, the key it is stored under, its rating
    text (POPM: the byte; else the stored text) and its play count."""

    identity: str
    key: str
    rating: str | None = None
    play_count: int | None = None

    def __post_init__(self) -> None:
        if not self.identity or not self.key:
            raise ValueError("A user frame names its identity and key.")
        if self.rating is not None and (
            not isinstance(self.rating, str) or len(self.rating) > MAX_FRAME_TEXT
        ):
            raise ValueError("A user frame's rating is a short text.")
        if self.play_count is not None and (
            isinstance(self.play_count, bool)
            or not isinstance(self.play_count, int)
            or not 0 <= self.play_count <= 10_000_000
        ):
            raise ValueError("A user frame's play count is 0-10,000,000.")
        if self.identity.startswith("id3:popm:"):
            byte = _number(self.rating)
            if self.rating is not None and (byte is None or not 0 <= byte <= 255):
                raise ValueError("A POPM rating is a byte 0-255.")

    @property
    def kind(self) -> str:
        return kind_of(self.identity)

    @property
    def normalized(self) -> float | None:
        return None if self.kind == "play_count" else normalized_rating(self.identity, self.rating)

    def document(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "key": self.key,
            "rating": self.rating,
            "play_count": self.play_count,
        }

    @classmethod
    def from_document(cls, value: object) -> UserFrame:
        if not isinstance(value, Mapping) or set(value) != {
            "identity",
            "key",
            "rating",
            "play_count",
        }:
            raise ValueError("The user frame document is invalid.")
        identity, key = value["identity"], value["key"]
        rating, count = value["rating"], value["play_count"]
        if not isinstance(identity, str) or not isinstance(key, str):
            raise ValueError("The user frame document is invalid.")
        if rating is not None and not isinstance(rating, str):
            raise ValueError("The user frame document is invalid.")
        if count is not None and (isinstance(count, bool) or not isinstance(count, int)):
            raise ValueError("The user frame document is invalid.")
        return cls(identity, key, rating, count)


@dataclass(frozen=True, slots=True)
class UserFrames:
    """The rating and play-count frames one file holds (its tag system and frames)."""

    tag_system: str
    frames: tuple[UserFrame, ...] = ()

    def by_identity(self) -> dict[str, UserFrame]:
        return {frame.identity: frame for frame in self.frames}

    @property
    def empty(self) -> bool:
        return not any(
            (frame.normalized is not None) or (frame.play_count or 0) > 0 for frame in self.frames
        )

    def best_rating(self) -> float | None:
        """The rating to translate into another tag system: FMPS first (exact), then the text
        ratings, POPM (Windows Media Player first), MP4 rate and Windows' WMA rating."""

        def order(frame: UserFrame) -> tuple[int, str]:
            identity = frame.identity
            if "fmps" in identity:
                return (0, identity)
            if identity.endswith(":rating") or identity == "id3:txxx:rating":
                return (1, identity)
            if identity.startswith("id3:popm:windows media player"):
                return (2, identity)
            return (3, identity)

        for frame in sorted(self.frames, key=order):
            if frame.normalized is not None:
                return frame.normalized
        return None

    def best_play_count(self) -> int | None:
        """The largest play count any player stored (each counts on its own)."""

        counts = [frame.play_count for frame in self.frames if frame.play_count]
        return max(counts) if counts else None

    def document(self) -> dict[str, Any]:
        return {
            "tag_system": self.tag_system,
            "frames": [frame.document() for frame in self.frames],
        }

    @classmethod
    def from_document(cls, value: object) -> UserFrames:
        if not isinstance(value, Mapping) or set(value) != {"tag_system", "frames"}:
            raise ValueError("The user frames document is invalid.")
        system, frames = value["tag_system"], value["frames"]
        if not isinstance(system, str) or not isinstance(frames, list):
            raise ValueError("The user frames document is invalid.")
        return cls(system, tuple(UserFrame.from_document(item) for item in frames))


@dataclass(frozen=True, slots=True)
class UserFramePlan:
    """What one write sets: exactly these frames, each replacing the frames of its identity."""

    tag_system: str
    frames: tuple[UserFrame, ...]

    def __post_init__(self) -> None:
        if self.tag_system not in set(_SYSTEMS.values()):
            raise ValueError("A user-frame plan names a supported tag system.")
        if not self.frames:
            raise ValueError("A user-frame plan writes at least one frame.")
        identities = [frame.identity for frame in self.frames]
        if len(set(identities)) != len(identities) or identities != sorted(identities):
            raise ValueError("A user-frame plan lists distinct identities in sorted order.")
        prefix = f"{self.tag_system}:"
        if any(not identity.startswith(prefix) for identity in identities):
            raise ValueError("A user-frame plan's frames belong to its tag system.")

    def fields(self) -> frozenset[str]:
        return frozenset(field_of(frame.identity) for frame in self.frames)

    def document(self) -> dict[str, Any]:
        return {
            "tag_system": self.tag_system,
            "frames": [frame.document() for frame in self.frames],
        }

    @classmethod
    def from_document(cls, value: object) -> UserFramePlan:
        frames = UserFrames.from_document(value)
        return cls(frames.tag_system, frames.frames)


# -- the merge ------------------------------------------------------------------------------------


@dataclass(slots=True)
class FramePlanOutcome:
    """A merge's plan (None: nothing to write), what each frame does and what was not carried."""

    plan: UserFramePlan | None
    changes: list[dict[str, Any]] = field(default_factory=list)
    not_carried: list[dict[str, Any]] = field(default_factory=list)

    def document(self) -> dict[str, Any]:
        return {
            "plan": None if self.plan is None else self.plan.document(),
            "changes": self.changes,
            "not_carried": self.not_carried,
        }


def _merged_rating(
    identity: str, kept: str | None, removed: str | None, policy: str
) -> tuple[str | None, str]:
    """The rating text an identity ends with, and what happened (``kept``, ``added``,
    ``replaced``, ``none``)."""

    kept_value = normalized_rating(identity, kept)
    removed_value = normalized_rating(identity, removed)
    if removed_value is None:
        return kept, "kept" if kept_value is not None else "none"
    if kept_value is None:
        return removed, "added"
    if policy == "prefer_removed" or (policy == "prefer_highest" and removed_value > kept_value):
        return (removed, "replaced") if removed != kept else (kept, "kept")
    return kept, "kept"


def _merged_count(kept: int | None, removed: int | None, policy: str) -> tuple[int | None, str]:
    if policy == "off" or not removed:
        return kept, "kept"
    if kept is None:
        return removed, "added"
    if policy == "add":
        return min(kept + removed, 10_000_000), "added_to"
    return (removed, "raised") if removed > kept else (kept, "kept")


def plan_user_frames(
    target: UserFrames,
    removed: Sequence[tuple[str, UserFrames]],
    *,
    rating_policy: str = "prefer_kept",
    play_count_policy: str = "add",
    file_frame_policy: str = "same_or_fmps",
) -> FramePlanOutcome:
    """Merge the removed copies' frames (each with its path) into the kept copy's (see the
    module). The plan lists only the identities whose value changes."""

    if rating_policy not in RATING_POLICIES:
        raise ValueError(f"The rating policy is one of {', '.join(RATING_POLICIES)}.")
    if play_count_policy not in PLAY_COUNT_POLICIES:
        raise ValueError(f"The play count policy is one of {', '.join(PLAY_COUNT_POLICIES)}.")
    if file_frame_policy not in FILE_FRAME_POLICIES:
        raise ValueError(f"The file frame policy is one of {', '.join(FILE_FRAME_POLICIES)}.")
    outcome = FramePlanOutcome(plan=None)
    if file_frame_policy == "off":
        for path, frames in removed:
            if not frames.empty:
                outcome.not_carried.append(
                    {"path": path, "reason": "file_frames_off", "frames": frames.document()}
                )
        return outcome
    state = target.by_identity()
    original = dict(state)

    def merge(path: str, frame: UserFrame) -> None:
        current = state.get(frame.identity)
        kind = frame.kind
        rating: str | None = None if current is None else current.rating
        count: int | None = None if current is None else current.play_count
        rating_change = count_change = "kept"
        if kind in {"popm", "rating"}:
            rating, rating_change = _merged_rating(
                frame.identity, rating, frame.rating, rating_policy
            )
        if kind in {"popm", "play_count"}:
            count, count_change = _merged_count(count, frame.play_count, play_count_policy)
        if current is None:
            if rating_change != "added" and count_change != "added":
                return
            if kind == "popm":
                rating = rating if rating is not None else "0"
                count = count if count is not None else 0
            new = UserFrame(frame.identity, frame.key, rating, count)
        else:
            new = replace(current, rating=rating, play_count=count)
        if new == current:
            return
        state[frame.identity] = new
        outcome.changes.append(
            {
                "identity": frame.identity,
                "key": new.key,
                "from_path": path,
                "rating": rating_change,
                "play_count": count_change,
            }
        )

    for path, frames in removed:
        if frames.empty:
            continue
        if frames.tag_system == target.tag_system:
            for frame in sorted(frames.frames, key=lambda item: item.identity):
                merge(path, frame)
            continue
        if file_frame_policy != "same_or_fmps":
            outcome.not_carried.append(
                {"path": path, "reason": "other_tag_system", "frames": frames.document()}
            )
            continue
        best = frames.best_rating()
        plays = frames.best_play_count()
        rating_identity, rating_key = FMPS_RATING[target.tag_system]
        count_identity, count_key = FMPS_PLAYCOUNT[target.tag_system]
        if best is not None:
            merge(path, UserFrame(rating_identity, rating_key, fmps_text(best), None))
        if plays:
            merge(path, UserFrame(count_identity, count_key, None, plays))
    changed = sorted(
        (frame for identity, frame in state.items() if original.get(identity) != frame),
        key=lambda item: item.identity,
    )
    if changed:
        outcome.plan = UserFramePlan(target.tag_system, tuple(changed))
    return outcome


__all__ = [
    "FIELD_PREFIX",
    "FILE_FRAME_POLICIES",
    "FILE_FRAME_POLICY_LABELS",
    "FMPS_PLAYCOUNT",
    "FMPS_RATING",
    "MP4_FREEFORM_PREFIX",
    "PLAY_COUNT_POLICIES",
    "PLAY_COUNT_POLICY_LABELS",
    "RATING_POLICIES",
    "RATING_POLICY_LABELS",
    "USER_FRAME_SUFFIXES",
    "FramePlanOutcome",
    "UserFrame",
    "UserFramePlan",
    "UserFrames",
    "asf_identity",
    "field_of",
    "fmps_text",
    "id3_identity",
    "kind_of",
    "mp4_identity",
    "normalized_rating",
    "plan_user_frames",
    "tag_system_of",
    "vorbis_identity",
]
