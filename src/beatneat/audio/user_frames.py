"""A file's rating and play-count frames, read and written per format (0.7.98 part A;
``domain/user_frames``).

:func:`read_user_frames` reads the frames a duplicate removal carries (read-only). Each
``apply_*`` changes a mutagen tag object in place following a
:class:`~beatneat.domain.user_frames.UserFramePlan`: every frame of a planned identity is
replaced by the planned frame; nothing else is touched. Each ``*_written`` checks a saved copy (the
writers verify the staged file with it).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from mutagen.apev2 import APEv2

from beatneat.domain.user_frames import (
    MAX_FRAME_TEXT,
    UserFrame,
    UserFramePlan,
    UserFrames,
    asf_identity,
    id3_identity,
    kind_of,
    mp4_identity,
    tag_system_of,
    vorbis_identity,
)


def _count(value: object) -> int | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if number != number or number < 0 or number > 10_000_000:
        return None
    return int(number)


def _text(value: object) -> str | None:
    if isinstance(value, bytes | bytearray):
        value = bytes(value).decode("utf-8", "replace")
    text = str(value).strip()
    return text[:MAX_FRAME_TEXT] if text else None


def _frame(identity: str, key: str, text: str | None) -> UserFrame | None:
    """A text-stored frame: a rating keeps its text, a play count its number."""

    if text is None:
        return None
    if kind_of(identity) == "play_count":
        count = _count(text)
        return None if count is None else UserFrame(identity, key, None, count)
    return UserFrame(identity, key, text, None)


# -- ID3 ------------------------------------------------------------------------------------------


def id3_frames(tags: Any) -> list[UserFrame]:
    found: list[UserFrame] = []
    if tags is None:
        return found
    for frame in tags.values():
        frame_id = str(frame.FrameID)
        if frame_id == "POPM":
            email = str(getattr(frame, "email", ""))
            identity = id3_identity("POPM", email=email)
            if identity is None:
                continue
            count = getattr(frame, "count", None)
            found.append(
                UserFrame(
                    identity,
                    str(frame.HashKey),
                    str(int(getattr(frame, "rating", 0) or 0)),
                    None if count is None else _count(count),
                )
            )
        elif frame_id == "PCNT":
            count = _count(getattr(frame, "count", None))
            if count is not None:
                found.append(UserFrame("id3:pcnt", "PCNT", None, count))
        elif frame_id == "TXXX":
            identity = id3_identity("TXXX", desc=str(getattr(frame, "desc", "")))
            if identity is None:
                continue
            texts = [str(text) for text in getattr(frame, "text", ())]
            item = _frame(identity, str(frame.HashKey), _text(texts[0]) if texts else None)
            if item is not None:
                found.append(item)
    return found


def _id3_matches(frame: Any, identity: str) -> bool:
    frame_id = str(frame.FrameID)
    if frame_id == "POPM":
        return id3_identity("POPM", email=str(getattr(frame, "email", ""))) == identity
    if frame_id in {"PCNT", "TXXX"}:
        return id3_identity(frame_id, desc=str(getattr(frame, "desc", ""))) == identity
    return False


def apply_id3_user_frames(tags: Any, plan: UserFramePlan) -> None:
    from mutagen.id3 import PCNT, POPM, TXXX

    for planned in plan.frames:
        for frame in list(tags.values()):
            if _id3_matches(frame, planned.identity):
                tags.delall(str(frame.HashKey))
        if planned.identity.startswith("id3:popm:"):
            email = planned.key.split(":", 1)[1] if ":" in planned.key else ""
            tags.add(
                cast(Any, POPM)(
                    email=email,
                    rating=int(float(planned.rating or 0)),
                    count=int(planned.play_count or 0),
                )
            )
        elif planned.identity == "id3:pcnt":
            tags.add(cast(Any, PCNT)(count=int(planned.play_count or 0)))
        else:
            description = planned.key.split(":", 1)[1] if ":" in planned.key else planned.key
            value = (
                str(planned.play_count) if kind_of(planned.identity) == "play_count" else None
            ) or (planned.rating or "")
            tags.add(cast(Any, TXXX)(encoding=1, desc=description, text=[value]))


def _same(found: list[UserFrame], planned: UserFrame) -> bool:
    mine = [frame for frame in found if frame.identity == planned.identity]
    if len(mine) != 1:
        return False
    frame = mine[0]
    if kind_of(planned.identity) == "play_count":
        return frame.play_count == planned.play_count
    if kind_of(planned.identity) == "popm":
        return _count(frame.rating) == _count(planned.rating) and (frame.play_count or 0) == (
            planned.play_count or 0
        )
    return frame.rating == planned.rating


def id3_user_frames_written(tags: Any, plan: UserFramePlan) -> bool:
    found = id3_frames(tags)
    return all(_same(found, planned) for planned in plan.frames)


# -- Vorbis comments ----------------------------------------------------------------------------


def vorbis_frames(tags: Any) -> list[UserFrame]:
    found: list[UserFrame] = []
    if tags is None:
        return found
    # APEv2 uses the same free-text keys, but iteration over it yields names, not pairs.
    keys = (
        {str(key) for key in tags}
        if isinstance(tags, APEv2)
        else {str(key) for key, _value in list(tags)}
    )
    for key in sorted(keys):
        identity = vorbis_identity(key)
        if identity is None:
            continue
        values = [str(value) for value in tags[key]]
        item = _frame(identity, key, _text(values[0]) if values else None)
        if item is not None:
            found.append(item)
    return found


def apply_vorbis_user_frames(tags: Any, plan: UserFramePlan) -> None:
    for planned in plan.frames:
        for key in sorted({str(key) for key, _value in list(tags)}):
            if vorbis_identity(key) == planned.identity:
                del tags[key]
        value = (
            str(planned.play_count)
            if kind_of(planned.identity) == "play_count"
            else planned.rating or ""
        )
        tags[planned.key] = [value]


def vorbis_user_frames_written(tags: Any, plan: UserFramePlan) -> bool:
    found = vorbis_frames(tags)
    return all(_same(found, planned) for planned in plan.frames)


# -- MP4 ------------------------------------------------------------------------------------------


def _mp4_first(value: Any) -> str | None:
    items = value if isinstance(value, list | tuple) else [value]
    return _text(items[0]) if items else None


def mp4_frames(tags: Any) -> list[UserFrame]:
    found: list[UserFrame] = []
    if tags is None:
        return found
    for key in list(tags.keys()):
        name = str(key)
        identity = mp4_identity(name)
        if identity is None:
            continue
        item = _frame(identity, name, _mp4_first(tags[name]))
        if item is not None:
            found.append(item)
    return found


def apply_mp4_user_frames(tags: Any, plan: UserFramePlan) -> None:
    from mutagen.mp4 import AtomDataType, MP4FreeForm

    for planned in plan.frames:
        for key in list(tags.keys()):
            if mp4_identity(str(key)) == planned.identity:
                del tags[str(key)]
        value = (
            str(planned.play_count)
            if kind_of(planned.identity) == "play_count"
            else planned.rating or ""
        )
        if planned.key.startswith("----:"):
            tags[planned.key] = [
                cast(Any, MP4FreeForm)(value.encode("utf-8"), dataformat=AtomDataType.UTF8)
            ]
        else:
            tags[planned.key] = [value]


def mp4_user_frames_written(tags: Any, plan: UserFramePlan) -> bool:
    found = mp4_frames(tags)
    return all(_same(found, planned) for planned in plan.frames)


# -- ASF ------------------------------------------------------------------------------------------


def _asf_value(value: Any) -> str | None:
    raw = getattr(value, "value", value)
    if isinstance(raw, bool):
        return "1" if raw else "0"
    if isinstance(raw, bytes | bytearray):
        return _text(bytes(raw).decode("utf-16-le", "replace").rstrip("\x00"))
    return _text(raw)


def _asf_keys(tags: Any) -> list[str]:
    names = tags.keys()
    return sorted({str(name) for name in names})


def asf_frames(tags: Any) -> list[UserFrame]:
    found: list[UserFrame] = []
    if tags is None:
        return found
    for key in _asf_keys(tags):
        identity = asf_identity(key)
        if identity is None:
            continue
        values = list(tags[key])
        item = _frame(identity, key, _asf_value(values[0]) if values else None)
        if item is not None:
            found.append(item)
    return found


def apply_asf_user_frames(tags: Any, plan: UserFramePlan) -> None:
    from mutagen.asf._attrs import ASFDWordAttribute

    for planned in plan.frames:
        for key in _asf_keys(tags):
            if asf_identity(key) == planned.identity:
                del tags[key]
        if planned.identity == "asf:wm/shareduserrating":
            tags[planned.key] = [cast(Any, ASFDWordAttribute)(int(float(planned.rating or 0)))]
        elif kind_of(planned.identity) == "play_count":
            tags[planned.key] = [str(planned.play_count or 0)]
        else:
            tags[planned.key] = [planned.rating or ""]


def asf_user_frames_written(tags: Any, plan: UserFramePlan) -> bool:
    found = asf_frames(tags)
    return all(_same(found, planned) for planned in plan.frames)


# -- reading ------------------------------------------------------------------------------------


def read_user_frames(path: Path) -> UserFrames | None:
    """The rating and play-count frames of a file (empty for a format that keeps none, or a file
    without tags); None when the file cannot be read."""

    system = tag_system_of(path.suffix)
    if system is None:
        return UserFrames("unsupported", ())
    try:
        if system == "id3":
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                tags: Any = cast(Any, ID3)(path, translate=False, load_v1=False)
            except ID3NoHeaderError:
                return UserFrames("id3", ())
            return UserFrames("id3", tuple(id3_frames(tags)))
        if system == "mp4":
            from mutagen.mp4 import MP4

            return UserFrames("mp4", tuple(mp4_frames(cast(Any, MP4)(path).tags)))
        if system == "asf":
            from mutagen.asf import ASF

            return UserFrames("asf", tuple(asf_frames(cast(Any, ASF)(path).tags)))
        if path.suffix.casefold() == ".flac":
            from mutagen.flac import FLAC

            return UserFrames("vorbis", tuple(vorbis_frames(cast(Any, FLAC)(path).tags)))
        from mutagen.oggopus import OggOpus
        from mutagen.oggvorbis import OggVorbis

        loader = OggOpus if path.suffix.casefold() == ".opus" else OggVorbis
        return UserFrames("vorbis", tuple(vorbis_frames(cast(Any, loader)(path).tags)))
    except Exception:
        return None


def user_frames_written(tags: Any, plan: UserFramePlan) -> bool:
    """Whether reloaded tags (Vorbis comments or ASF attributes) hold the plan's frames."""

    if plan.tag_system == "vorbis":
        return vorbis_user_frames_written(tags, plan)
    if plan.tag_system == "asf":
        return asf_user_frames_written(tags, plan)
    if plan.tag_system == "mp4":
        return mp4_user_frames_written(tags, plan)
    return id3_user_frames_written(tags, plan)


__all__ = [
    "apply_asf_user_frames",
    "apply_id3_user_frames",
    "apply_mp4_user_frames",
    "apply_vorbis_user_frames",
    "asf_frames",
    "asf_user_frames_written",
    "id3_frames",
    "id3_user_frames_written",
    "mp4_frames",
    "mp4_user_frames_written",
    "read_user_frames",
    "user_frames_written",
    "vorbis_frames",
    "vorbis_user_frames_written",
]
