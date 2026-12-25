"""Read a disc's own title without treating its album or track title as a substitute."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from beatneat.audio.formats import media_format_for_path
from beatneat.audio.id3_version import is_v24
from beatneat.domain.disc_titles import DiscTitlePlan, valid_disc_title

if TYPE_CHECKING:
    from beatneat.audio.tag_preservation import TagSnapshot

type DiscTitleKind = Literal["id3", "mp4", "vorbis", "apev2"]

_COMMENT = "DISCSUBTITLE"
_MP4 = "----:com.apple.iTunes:DISCSUBTITLE"
_ID3V23 = "TXXX:DISCSUBTITLE"
_ALIASES = frozenset({"discsubtitle", "disctitle", "setsubtitle", "disksubtitle", "disktitle"})


def _disc_key(key: str) -> bool:
    name = key.rsplit(":", 1)[-1].casefold().translate(str.maketrans("", "", " _-"))
    return name in _ALIASES or name == "tsst"


def disc_title_occupied(snapshot: TagSnapshot) -> bool:
    """Even a damaged frame or an opaque ID3 block may contain a title worth keeping."""

    return any(_possible_title(item.key) for item in (*snapshot.items, *snapshot.unreadable))


def _possible_title(key: str) -> bool:
    return _disc_key(key) or key in {
        "FLAC:ID3v2",
        "ID3:unknown:TXXX",
        "ID3:TXXX",
        "MP4:unparsed:----",
    }


_VORBIS_PREFIXES = ("FLAC:VORBIS", "OGG:VORBIS", "OGG:OPUS")


def disc_title_field(key: str) -> str:
    """Vorbis comment names are ASCII case-insensitive. Other native slots stay exact."""
    prefix, _, name = key.rpartition(":")
    if prefix in _VORBIS_PREFIXES and name.isascii() and name.upper() == _COMMENT:
        return f"key:{prefix}:{_COMMENT}"
    return f"key:{key}"


def native_disc_title(snapshot: TagSnapshot) -> str | None:
    """Only a single readable value in a supported native slot can change with its disc."""
    from beatneat.audio.tag_preservation import item_texts

    if any(_possible_title(item.key) for item in snapshot.unreadable):
        return None
    found = [item for item in snapshot.items if _possible_title(item.key)]
    if len(found) != 1 or disc_title_field(found[0].key) not in DISC_TITLE_FIELDS:
        return None
    values = item_texts(found[0].value)
    return values[0] if len(values) == 1 and valid_disc_title(values[0]) else None


def _keys(tags: Any) -> list[str]:
    if tags is None:
        return []
    keys = tags.keys()  # Vorbis iteration returns pairs.
    return [str(key) for key in keys if _disc_key(str(key))]


def read_disc_title(tags: Any, *, kind: DiscTitleKind) -> str | None:
    """Return just one unambiguous native value. Occupancy is checked separately."""

    keys = _keys(tags)
    if len(keys) != 1:
        return None
    value = tags[keys[0]]
    if kind == "id3":
        value = getattr(value, "text", ())
    if kind == "apev2":
        if getattr(value, "kind", None) != 0:
            return None
        value = list(value)
    if not isinstance(value, list) or len(value) != 1:
        return None
    text = value[0]
    if kind == "mp4" and isinstance(text, bytes):
        try:
            return text.decode("utf-8")
        except UnicodeError:
            return None
    return text if isinstance(text, str) else None


# Only the exact keys that a verified disc-title write may add. All variants remain
# protected and a writer still checks the source before touching any of these keys.
DISC_TITLE_FIELDS = frozenset(
    {
        f"key:ID3:{_ID3V23}",
        "key:ID3:TSST",
        f"key:MP4:{_MP4}",
        f"key:APE:{_COMMENT}",
        *(f"key:{prefix}:{_COMMENT}" for prefix in _VORBIS_PREFIXES),
    }
)


def supports_disc_title(path: Path) -> bool:
    media = media_format_for_path(path)
    return media is not None and media.key in {"mp3", "mp2", "mp4", "flac", "ogg", "opus", "ape"}


def ape_disc_title_occupied(path: Path) -> bool:
    """MPEG streams can have an APEv2 tag as well as, or instead of, ID3."""

    from mutagen import MutagenError
    from mutagen.apev2 import APENoHeaderError, APEv2

    try:
        return bool(_keys(cast(Any, APEv2)(path)))
    except APENoHeaderError:
        return False
    except (MutagenError, OSError, ValueError):
        # An unreadable additional tag cannot prove an empty slot.
        return True


def require_empty_id3_disc_title(path: Path) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if ape_disc_title_occupied(path):
        raise ID3WriteError("An APEv2 disc title may already be present. Nothing will be replaced.")


def require_empty_disc_title(snapshot: TagSnapshot) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    if disc_title_occupied(snapshot):
        raise ID3WriteError("A disc title may already be present. Nothing will be replaced.")


def apply_disc_title(tags: Any, title: str, *, kind: DiscTitleKind) -> None:
    from mutagen.id3 import TSST, TXXX
    from mutagen.mp4 import MP4FreeForm

    from beatneat.audio.id3_writer import ID3WriteError

    if not valid_disc_title(title) or _keys(tags):
        raise ID3WriteError("A disc title must be valid and the field must be empty.")
    if kind == "id3":
        # A newly constructed ID3 object reports v2.4. Ordinary Apply creates v2.3.
        tags._beatneat_keep_version = bool(tags.size)
        if is_v24(tags):
            tags.add(cast(Any, TSST)(encoding=3, text=[title]))
        elif not tags.size or tags.version[:2] == (2, 3):
            tags.add(cast(Any, TXXX)(encoding=1, desc=_COMMENT, text=[title]))
        else:
            raise ID3WriteError("This ID3 version does not support a disc title.")
    elif kind == "mp4":
        tags[_MP4] = [cast(Any, MP4FreeForm)(title.encode("utf-8"))]
    elif kind in {"vorbis", "apev2"}:
        tags[_COMMENT] = title
    else:
        raise ID3WriteError("This format does not support a disc title.")


def require_disc_title_written(tags: Any, title: str, *, kind: DiscTitleKind) -> None:
    from beatneat.audio.id3_writer import ID3WriteError

    expected_key = _COMMENT
    if kind == "id3" and tags is not None:
        expected_key = "TSST" if tags.version[:2] == (2, 4) else _ID3V23
    elif kind == "mp4":
        expected_key = _MP4
    keys = _keys(tags)
    if kind == "vorbis":
        keys = [key.upper() for key in keys]  # Mutagen returns lowercase Vorbis keys.
    if keys != [expected_key] or read_disc_title(tags, kind=kind) != title:
        raise ID3WriteError("The staged copy failed disc title verification.")


def add_planned_title(
    tags: Any, plan: DiscTitlePlan | None, before: TagSnapshot, *, kind: DiscTitleKind
) -> None:
    if plan is None or not plan.changes:
        return
    if plan.previous is not None:
        from beatneat.audio.id3_writer import ID3WriteError

        if (
            native_disc_title(before) != plan.previous
            or read_disc_title(tags, kind=kind) != plan.previous
        ):
            raise ID3WriteError("The previous disc title changed since preview.")
        del tags[_keys(tags)[0]]
        if kind == "id3":
            tags._beatneat_keep_version = True
    else:
        require_empty_disc_title(before)
    if plan.title is not None:
        apply_disc_title(tags, plan.title, kind=kind)


def verify_planned_title(tags: Any, plan: DiscTitlePlan | None, *, kind: DiscTitleKind) -> None:
    if plan is not None and plan.title is not None:
        require_disc_title_written(tags, plan.title, kind=kind)
    elif plan is not None and plan.previous is not None and _keys(tags):
        from beatneat.audio.id3_writer import ID3WriteError

        raise ID3WriteError("The staged copy still has the previous disc title.")
