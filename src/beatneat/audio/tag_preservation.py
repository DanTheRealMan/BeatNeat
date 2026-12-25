"""The preservation invariant every tag and cover write passes before promotion (0.7.54).

Background (v0.7.51): ID3 writes that managed ``producer`` replaced the whole involved-people
frame, dropping engineer, mix, DJ-mix and arranger credits, and the post-write verification
compared only the managed fields, so nothing noticed. The general cause: a write rewrote data it
did not manage, and nothing compared what it did not manage.

This module is that comparison, shared by every writer (the ID3 writer for MP3 and MP2 and the
FLAC, Ogg Vorbis, MP4/M4A, APEv2 and ASF/WMA backends), so it runs for every path that reaches
them: single Apply, Bulk Apply, Full Auto (single rewrite and two-step), the artist-name
unification, the release-id repair, the credits repair, lossless conversion's tag carry-over,
cover embeds and Full Auto covers.

``capture(path, suffix)`` reads a file's tags into a ``TagSnapshot``: one ``TagItem`` per stored
value (an ID3 frame, or one role/person pair of an involved-people frame; a Vorbis comment; an
MP4 atom value; an APEv2 item; an ASF attribute; a FLAC metadata block), keyed by where it is
stored, valued by a canonical JSON text (binary data as its SHA-256 and size) and classified
into the logical field a write may manage (``title`` ... ``cover``, ``musicbrainz:<field>``) or
``None``. ``require_preserved(before, after, scope)`` then demands that every item the write's
``WriteScope`` does not manage is still there with the same values in the same order per key
(the order between different keys carries no meaning in any of these formats; the order of
several values of one key, of involved-people pairs and of pictures does); any other difference
raises ``TagPreservationError`` naming each field, before the staged copy can be promoted.

Normalizations the comparison accepts (each documented in docs/data-safety.md and tested):

1. ID3 text encoding: values are compared as text. An ID3v2.3 tag has no UTF-8, so a UTF-8
   frame of a v2.4 source is written as UTF-16.
2. ID3 tag version: a v2.4 source is written as ID3v2.3 (unless it holds frames Mutagen cannot
   convert); every frame keeps its own frame ID, and since 0.7.54 the v2.3-only frames Mutagen's
   translation drops or renames (RVAD, TRDA, TSIZ, TORY and the unknown EQUA) are written back.
   A v2.2 source's three-letter frames are upgraded by Mutagen on load (both snapshots see the
   upgraded frames).
3. APIC MIME types "PNG" and "JPG" read as "image/png" and "image/jpeg" (Mutagen's translation).
4. ID3v1: the title, artist, album, year, track and genre of an ID3v1 trailer mirror the ID3v2
   frames and are regenerated from them on every save; the comment has no ID3v2 counterpart and
   is kept (since 0.7.54).
5. Layout that carries no tag data: ID3 padding, header flags (unsynchronisation, the extended
   header), FLAC PADDING blocks and block positions, MP4 ``free`` atoms and chunk offsets, APEv2
   item order and its read-only item flag, the ASF header object an attribute is stored in.
6. A Vorbis comment block's vendor string may be added when a write creates the block.
7. A malformed ID3 LINK frame (its linked frame ID is not four capitals or digits) cannot be
   written by any ID3 writer and is dropped (since 0.6.x).
8. Mutagen merges stored duplicates when it reads a tag (two TXXX frames of one description, two
   MP4 freeform atoms of one name); the merged value is compared, and is written as one frame
   or atom with every value in order.

Not a normalization: a text frame that holds no text (a TCOP of only its encoding byte and a
byte-order mark) is data the comparison keeps. Mutagen's save skips such frames, so since 0.7.90
(part B) the ID3 writer gives them back to Mutagen as stored bytes
(``id3_writer.keep_empty_text_frames``), exactly as it does with frames Mutagen cannot read.

Frames a reader cannot parse at all are listed in ``TagSnapshot.unreadable`` (ID3v2.3/2.4 frame
IDs found by a raw walk of the tag that Mutagen did not read); losing one refuses the write too.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import Any, Final, Literal, cast

from beatneat.audio.classical_tags import COMMENT_FIELDS as CLASSICAL_COMMENT_FIELDS
from beatneat.audio.classical_tags import ID3_FIELDS as CLASSICAL_ID3_FIELDS
from beatneat.audio.classical_tags import MP4_FIELDS as CLASSICAL_MP4_FIELDS
from beatneat.audio.credit_values import PRODUCER_ROLE, is_role
from beatneat.audio.disc_titles import DISC_TITLE_FIELDS, disc_title_field
from beatneat.audio.id3_writer import ExactValueError, ID3WriteError
from beatneat.domain import album_frames, user_frames
from beatneat.domain.lyrics import ID3_LYRICS_KEY, MP4_LYRICS_KEY, VORBIS_LYRICS_KEY

POLICY_VERSION: Final = "tag-preservation-v1"
BEFORE_STATE_VERSION: Final = "tag-before-state-v1"

# Logical fields a write may manage.
CORE_FIELDS: Final = frozenset(
    {"title", "artist", "album_artist", "album", "track", "disc", "date", "genre"}
)
CREDIT_FIELDS: Final = frozenset({"composer", "producer", "publisher"})
INVOLVED_PEOPLE: Final = "involved_people"
COVER: Final = "cover"
LYRICS: Final = "lyrics"
_OTHER_LYRIC_KEYS: Final = frozenset(
    {
        "lyrics",
        "lyric",
        "unsyncedlyrics",
        "unsynchronizedlyrics",
        "syncedlyrics",
        "synchronizedlyrics",
        "lrc",
    }
)
# Items every ID3 rewrite drops by design (normalization 7).
_ALWAYS_REWRITTEN: Final = "unserializable"
# Items a write may add when it creates their container (normalization 6).
_CONTAINER: Final = "container"
# Picture types a cover write replaces: 3 front cover, 0 "other" (iTunes and older taggers
# store the cover so). Every other picture (back cover, leaflet, media, artist ...) is kept.
FRONT_COVER_TYPES: Final = frozenset({0, 3})
_MAX_PREVIEW_VALUES = 3
_MAX_PREVIEW_CHARACTERS = 160
# A value longer than this is recorded in the journal's before-state by its digest only.
_MAX_JOURNAL_VALUE_CHARACTERS = 2_048
MAX_BEFORE_STATE_BYTES: Final = 16_384

type Change = Literal["removed", "added", "changed", "reordered", "dropped_unreadable"]


@dataclass(frozen=True, slots=True)
class TagItem:
    """One stored tag value: where it is stored, its canonical value and its logical field."""

    key: str
    value: str
    field: str | None = None


@dataclass(frozen=True, slots=True)
class TagSnapshot:
    """Every tag value of one file, in stored order, and what no reader could parse."""

    tag_system: str
    items: tuple[TagItem, ...] = ()
    unreadable: tuple[TagItem, ...] = ()

    def values_by_key(self, scope: WriteScope | None = None) -> dict[str, list[str]]:
        """Values per key in stored order; with ``scope`` only the items it does not manage."""

        grouped: dict[str, list[str]] = {}
        for item in self.items:
            if scope is not None and scope.manages(item, tag_system=self.tag_system):
                continue
            grouped.setdefault(item.key, []).append(item.value)
        return grouped

    def digest(self, scope: WriteScope | None = None) -> str:
        """SHA-256 of the (unmanaged) items: equal digests mean equal preserved data."""

        document = json.dumps(
            sorted(self.values_by_key(scope).items()), ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(document.encode("utf-8")).hexdigest()


_CUSTOM_NATIVE_PREFIXES: Final[dict[str, tuple[str, ...]]] = {
    "id3": ("ID3:TXXX:",),
    "vorbis": ("FLAC:VORBIS:", "OGG:VORBIS:", "OGG:OPUS:"),
    "mp4": ("MP4:----:com.apple.iTunes:",),
    "apev2": ("APE:",),
}


@dataclass(frozen=True, slots=True)
class WriteScope:
    """The logical fields one write manages; every other item must be preserved.

    ``removals`` (0.7.57) are items the write removes, each exactly: (key, canonical value).
    Removing exactly those values is not a difference; any other change of such a key (another
    value, a value left behind, one added) still is.
    """

    fields: frozenset[str]
    kind: str = "metadata"
    removals: frozenset[tuple[str, str]] = frozenset()
    keep_malformed: bool = False

    def manages(self, item: TagItem, *, tag_system: str = "") -> bool:
        if "conductor" in self.fields:
            from beatneat.audio.conductor import conductor_key

            if conductor_key(item.key):
                return True
        for role in ("orchestra", "soloists"):
            if role in self.fields:
                from beatneat.audio.classical_credits import credit_key

                if credit_key(role, item.key):
                    return True
        if "song_artists" in self.fields:
            from beatneat.audio.song_artists import artist_list_key

            if artist_list_key(item.key):
                return True
        if f"key:{item.key}" in self.fields:
            return True  # one frame a repair writes back exactly (0.7.54)
        if self.fields >= DISC_TITLE_FIELDS and disc_title_field(item.key) in DISC_TITLE_FIELDS:
            return True  # Only a planned disc-title write can also manage a lowercase comment.
        if item.field is None:
            if self.kind != "tag_editor":
                return False
            prefixes = _CUSTOM_NATIVE_PREFIXES.get(tag_system, ())
            return any(
                item.key.startswith(prefix)
                and f"custom:{item.key.removeprefix(prefix).casefold()}" in self.fields
                for prefix in prefixes
            )
        return (
            not self.keep_malformed and item.field == _ALWAYS_REWRITTEN
        ) or item.field in self.fields


@dataclass(frozen=True, slots=True)
class PreservationDifference:
    """One unexplained difference between the source's and the staged copy's tags."""

    key: str
    change: Change
    before_count: int
    after_count: int
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()

    def summary(self) -> str:
        if self.change == "dropped_unreadable":
            # 0.7.60: the frame's name, so the message says what would be lost.
            name = _id3_frame_name(self.key)
            named = f"{name}: " if name else ""
            return (
                f"{_display_key(self.key)} ({named}a damaged frame no reader can parse would "
                "be dropped)"
            )
        return (
            f"{_display_key(self.key)} ({self.change}: {self.before_count} value(s) before, "
            f"{self.after_count} after)"
        )

    def document(self) -> dict[str, object]:
        return {
            "field": _display_key(self.key),
            "key": self.key,
            "change": self.change,
            "before_count": self.before_count,
            "after_count": self.after_count,
            "before": list(self.before),
            "after": list(self.after),
        }


class TagPreservationError(ID3WriteError):
    """A staged copy would change tag data its write does not manage (0.7.54); fail closed."""

    reason: Final = "unmanaged_tag_changed"

    def __init__(
        self, label: str, scope: WriteScope, differences: tuple[PreservationDifference, ...]
    ) -> None:
        self.label = label
        self.scope = scope
        self.differences = differences
        names = "; ".join(item.summary() for item in differences[:6])
        more = f"; and {len(differences) - 6} more" if len(differences) > 6 else ""
        # 0.7.60: a frame no reader can parse is written back exactly whenever the writer can
        # (``id3_writer.keep_unparsed_frames``); when it still cannot, say what to do.
        advice = (
            " The damaged frame cannot be written back exactly here (a tag the writer must "
            "save in another ID3 version, or one it cannot walk frame by frame); remove the "
            "damaged frame with a tag editor, rescan the file and write it again."
            if any(item.change == "dropped_unreadable" for item in differences)
            else ""
        )
        super().__init__(
            f"The staged {label} copy would change tag data this {scope.kind} write does not "
            f"manage: {names}{more}. Nothing was written; the source is unchanged.{advice}"
        )

    def document(self) -> dict[str, object]:
        return {
            "reason": self.reason,
            "policy": POLICY_VERSION,
            "label": self.label,
            "write_kind": self.scope.kind,
            "managed_fields": sorted(self.scope.fields),
            "removals": sorted(key for key, _value in self.scope.removals),
            "differences": [item.document() for item in self.differences],
        }


def preservation_error_document(exc: BaseException | None) -> dict[str, object] | None:
    """The structured reason of a ``TagPreservationError`` anywhere in an exception chain."""

    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, TagPreservationError):
            return exc.document()
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


# -- scopes ---------------------------------------------------------------------------------------


def metadata_scope(
    values: Any,
    current: Any | None = None,
    *,
    artwork: bool = False,
    kind: str = "metadata",
) -> WriteScope:
    """What a ``ManagedID3Values`` write manages.

    Title, artist, album artist, album, track, disc, date and genre always (``None`` removes
    them). Composer, producer and publisher only when set to another value than the reader reads
    from the source (``current``, an ``ID3Metadata``); a value equal to the file's leaves the
    field exactly as it is (0.7.51). The MusicBrainz fields of its plan (0.7.50), the exact
    involved-people list of a credits repair (0.7.54) and, with ``artwork``, the front cover.
    """

    if getattr(values, "tag_patch", None) is not None:
        from beatneat.audio.tag_editor import tag_patch_scope

        return tag_patch_scope(values.tag_patch)
    if getattr(values, "lyrics", None) is not None:
        return WriteScope(frozenset({LYRICS}), LYRICS)
    fields = set(CORE_FIELDS)
    if (disc_title := getattr(values, "disc_title", None)) is not None and disc_title.changes:
        from beatneat.domain.album_title import album_title_key

        if disc_title.previous is not None and (
            current is None
            or (
                current.disc_number == values.disc_number
                and album_title_key(current.album) == album_title_key(values.album)
            )
        ):
            raise ID3WriteError("A disc title cannot be removed from an unchanged disc.")
        fields.update(DISC_TITLE_FIELDS)
    if getattr(values, "classical_tags", None) is not None:
        fields.update(CLASSICAL_COMMENT_FIELDS.values())
    if (sorts := getattr(values, "planned_sorts", None)) is not None:
        fields.update(sorts.fields())
    if (artists := getattr(values, "song_artists", None)) is not None and artists.changes():
        fields.add("song_artists")
    if (performance := getattr(values, "conductor", None)) is not None and performance.value:
        fields.add("conductor")
    for role in ("orchestra", "soloists"):
        if (credit := getattr(values, role, None)) is not None and credit.values:
            fields.add(role)
    if (plan := getattr(values, "sort_names", None)) is not None and plan.previous:
        from beatneat.domain.sort_names import sort_belongs_to_old_artist

        for role, old, new in (
            ("artist_sort", "; ".join(current.artists) if current else None, values.artist),
            ("album_artist_sort", current.album_artist if current else None, values.album_artist),
        ):
            previous = getattr(plan.previous, role)
            if current is not None and not old and new and getattr(plan.values, role, None):
                # A sort without a credit can only give way to a proven replacement.
                continue
            if previous and not sort_belongs_to_old_artist(old, new, previous, (), ()):
                raise ID3WriteError("A sort name cannot be removed from an unchanged artist.")
        fields.update(plan.previous.fields())
    for name in ("composer", "producer", "publisher"):
        wanted = getattr(values, name, None)
        if wanted is not None and (current is None or getattr(current, name, None) != wanted):
            fields.add(name)
    musicbrainz = getattr(values, "musicbrainz", None)
    if musicbrainz is not None:
        fields.update(f"musicbrainz:{name}" for name in musicbrainz.managed_fields())
    if getattr(values, "involved_people", None) is not None:
        fields.update({INVOLVED_PEOPLE, "producer"})
    exact = getattr(values, "exact_credits", None)
    if exact is not None:
        fields.update(exact.fields())
        fields.update(f"key:ID3:{key}" for key, _values in exact.id3_frames)
        if getattr(exact, "id3v1_comment", None) is not None:
            fields.add("key:ID3v1:comment")  # 0.7.56: a credits repair restores it
    if artwork:
        fields.add(COVER)
    album_frames = getattr(values, "album_frames", None)
    if album_frames is not None:
        # 0.7.95 (ruling cl): an album write manages the frames a compilation rip left.
        fields.update(album_frames.fields())
    rating_frames = getattr(values, "user_frames", None)
    if rating_frames is not None:
        # 0.7.98 part A: exactly the rating and play-count identities it carries.
        fields.update(rating_frames.fields())
    removals: set[tuple[str, str]] = set()
    copied = getattr(values, "remove_copied_v1_comment", None)
    if copied is not None:
        # 0.7.57: exactly the frame an earlier write copied from the ID3v1 comment.
        removals.add(copied_v1_comment_item(copied))
    return WriteScope(frozenset(fields), kind, frozenset(removals))


def copied_v1_comment_item(value: str) -> tuple[str, str]:
    """The snapshot item (key, canonical value) of a ``COMM:ID3v1 Comment:eng`` frame holding
    exactly ``value`` (0.7.57), as ``capture`` lists it."""

    from mutagen.id3 import COMM

    from beatneat.audio.id3_writer import COPIED_V1_COMMENT_KEY

    frame = cast(Any, COMM)(encoding=0, lang="eng", desc="ID3v1 Comment", text=[value])
    return f"ID3:{COPIED_V1_COMMENT_KEY}", _json(_id3_frame_value(frame))


def cover_scope() -> WriteScope:
    """A cover write manages the front cover (pictures of type 3 or 0) and nothing else."""

    return WriteScope(frozenset({COVER}), "cover")


class LyricsPresentError(ID3WriteError):
    """An existing lyric field, including an unreadable one, rules out a copy."""


def require_empty_lyrics(snapshot: TagSnapshot) -> None:
    """Refuse occupied lyric slots, including alternate and unreadable lyrics tags."""

    if any(item.field == _ALWAYS_REWRITTEN for item in snapshot.items):
        raise ID3WriteError("The file has a damaged tag frame that cannot be preserved safely.")
    if any(
        _is_lyrics_item(item) and _has_lyrics_content(json.loads(item.value))
        for item in snapshot.items
    ) or any(_is_lyrics_item(item) for item in snapshot.unreadable):
        raise LyricsPresentError("The file's tags already contain lyrics.")


def _is_lyrics_item(item: TagItem) -> bool:
    if item.field == LYRICS or item.key == "FLAC:ID3v2":
        # An opaque ID3 tag before a FLAC stream may already hold lyrics.
        return True
    namespace, _, key = item.key.partition(":")
    if namespace == "ID3":
        frame_id = key.removeprefix("unknown:").split(":", 1)[0]
        if frame_id in {"USLT", "SYLT"}:
            return True
        if frame_id != "TXXX":
            return False
    label = key.rsplit(":", 1)[-1].casefold().translate(str.maketrans("", "", " _-"))
    return label in _OTHER_LYRIC_KEYS


def _has_lyrics_content(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(_has_lyrics_content(item) for item in value)
    if isinstance(value, dict):
        if "text" in value:
            return _has_lyrics_content(value["text"])
        if "data" in value:
            return _has_lyrics_content(value["data"])
    return True  # Unknown structure: keep it as it is.


def _require_written_lyrics(snapshot: TagSnapshot, text: str) -> None:
    written = [json.loads(item.value) for item in snapshot.items if item.field == LYRICS]
    if snapshot.tag_system == "id3":
        written = [value.get("text") if isinstance(value, dict) else None for value in written]
    if written != [text]:
        raise ID3WriteError("The staged copy failed exact lyrics verification.")


# -- comparison -----------------------------------------------------------------------------------


def compare(
    before: TagSnapshot, after: TagSnapshot, scope: WriteScope
) -> tuple[PreservationDifference, ...]:
    """Every unmanaged difference between two snapshots (empty when the write preserved them)."""

    old = before.values_by_key(scope)
    new = after.values_by_key(scope)
    differences: list[PreservationDifference] = []
    for key in dict.fromkeys((*old, *new)):
        previous = old.get(key, [])
        current = new.get(key, [])
        if previous == current:
            continue
        removed = sorted(value for removal, value in scope.removals if removal == key)
        if removed and not current and sorted(previous) == removed:
            continue  # 0.7.57: exactly the removal the write plans
        if not previous and key.endswith(":vendor"):
            continue  # normalization 6: a created comment block's vendor string
        if not current:
            change: Change = "removed"
        elif not previous:
            change = "added"
        elif sorted(previous) == sorted(current):
            change = "reordered"
        else:
            change = "changed"
        differences.append(
            PreservationDifference(
                key=key,
                change=change,
                before_count=len(previous),
                after_count=len(current),
                before=_preview(previous),
                after=_preview(current),
            )
        )
    still_unreadable = {item.key for item in after.unreadable}
    for item in before.unreadable:
        if scope.manages(item, tag_system=before.tag_system) or item.key in still_unreadable:
            continue
        differences.append(
            PreservationDifference(
                key=item.key,
                change="dropped_unreadable",
                before_count=1,
                after_count=0,
                before=(item.value,),
            )
        )
    return tuple(differences)


def require_preserved(
    before: TagSnapshot, after: TagSnapshot, scope: WriteScope, *, label: str
) -> None:
    """Raise ``TagPreservationError`` unless every unmanaged item is preserved exactly."""

    differences = compare(before, after, scope)
    if differences:
        raise TagPreservationError(label, scope, differences)


def _preview(values: list[str]) -> tuple[str, ...]:
    shown = [
        value if len(value) <= _MAX_PREVIEW_CHARACTERS else value[:_MAX_PREVIEW_CHARACTERS] + "..."
        for value in values[:_MAX_PREVIEW_VALUES]
    ]
    if len(values) > _MAX_PREVIEW_VALUES:
        shown.append(f"... {len(values) - _MAX_PREVIEW_VALUES} more")
    return tuple(shown)


def _display_key(key: str) -> str:
    system, _separator, rest = key.partition(":")
    return f"{rest} ({system})" if rest else key


def _id3_frame_name(key: str) -> str | None:
    """The ID3 frame's own name ("Original Artist/Performer" for TOPE), or ``None``."""

    system, _separator, frame_id = key.partition(":")
    if system != "ID3" or len(frame_id) != 4:
        return None
    from mutagen.id3 import Frames

    frame = Frames.get(frame_id)
    text = (getattr(frame, "__doc__", None) or "").strip()
    return text.splitlines()[0].rstrip(".") if text else None


# -- the journal's before-state (0.7.54) --------------------------------------------------------


def before_state_document(
    snapshot: TagSnapshot,
    *,
    max_bytes: int = MAX_BEFORE_STATE_BYTES,
    early_fields: frozenset[str] = frozenset(),
) -> dict[str, object]:
    """A compact record of a source's tags for the journal, so a loss stays recoverable.

    Every item is listed as ``[key, value, field]`` (credits and multi-valued keys first, then
    the rest in stored order) until ``max_bytes``; a value longer than 2,048 characters is listed
    by its SHA-256 (pictures and other binary data are digests already). ``snapshot_sha256`` is
    the digest of every item, so a later reader can prove whether the listed items are all of
    them (``omitted`` counts what the size bound left out).
    """

    multi_keys = {key for key, values in snapshot.values_by_key().items() if len(values) > 1}

    def priority(item: TagItem) -> int:
        if item.field in CREDIT_FIELDS or item.field == INVOLVED_PEOPLE:
            return 0
        if item.field is not None and item.field in early_fields:
            return 0  # 0.7.96 part B: the fields a values row clears come first
        if item.key in multi_keys or "TMCL" in item.key:
            return 1
        if item.field is not None and item.field.startswith("album_frames:"):
            return 1  # 0.7.95 (ruling cl): an album write may change them; keep them early
        if item.field is not None and item.field.startswith(user_frames.FIELD_PREFIX):
            return 1  # 0.7.98 part A: a duplicate removal's carry may change them
        if item.field is None:
            return 2
        return 3

    ordered = sorted(enumerate(snapshot.items), key=lambda pair: (priority(pair[1]), pair[0]))
    listed: list[list[object]] = []
    size = 256
    omitted = 0
    for _index, item in ordered:
        value = item.value
        if len(value) > _MAX_JOURNAL_VALUE_CHARACTERS:
            value = json.dumps(
                {"sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(), "chars": len(value)}
            )
        entry: list[object] = [item.key, value, item.field]
        cost = len(json.dumps(entry, ensure_ascii=False)) + 1
        if size + cost > max_bytes:
            omitted += 1
            continue
        listed.append(entry)
        size += cost
    return {
        "version": BEFORE_STATE_VERSION,
        "policy": POLICY_VERSION,
        "tag_system": snapshot.tag_system,
        "snapshot_sha256": snapshot.digest(),
        "item_count": len(snapshot.items),
        "items": listed,
        "omitted": omitted,
        "unreadable": [item.key for item in snapshot.unreadable],
    }


def validate_before_state_document(document: object) -> None:
    """Raise ``ValueError`` unless ``document`` has exactly the before-state shape."""

    if not isinstance(document, dict) or set(document) != {
        "version",
        "policy",
        "tag_system",
        "snapshot_sha256",
        "item_count",
        "items",
        "omitted",
        "unreadable",
    }:
        raise ValueError("Tag before-state has an unexpected shape.")
    if document["version"] != BEFORE_STATE_VERSION or document["policy"] != POLICY_VERSION:
        raise ValueError("Tag before-state has an unknown version.")
    if document["tag_system"] not in {"id3", "mp4", "vorbis", "apev2", "asf", "matroska"}:
        raise ValueError("Tag before-state names an unknown tag system.")
    digest = document["snapshot_sha256"]
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Tag before-state digest is malformed.")
    for name in ("item_count", "omitted"):
        count = document[name]
        if not isinstance(count, int) or isinstance(count, bool) or not 0 <= count <= 1_000_000:
            raise ValueError("Tag before-state counts are malformed.")
    items = document["items"]
    if not isinstance(items, list) or len(items) > 10_000:
        raise ValueError("Tag before-state items are malformed.")
    for entry in items:
        if (
            not isinstance(entry, list)
            or len(entry) != 3
            or not isinstance(entry[0], str)
            or not isinstance(entry[1], str)
            or not (entry[2] is None or isinstance(entry[2], str))
        ):
            raise ValueError("Tag before-state item is malformed.")
    unreadable = document["unreadable"]
    if not isinstance(unreadable, list) or any(not isinstance(key, str) for key in unreadable):
        raise ValueError("Tag before-state unreadable list is malformed.")
    if len(json.dumps(document, ensure_ascii=False)) > MAX_BEFORE_STATE_BYTES + 1_024:
        raise ValueError("Tag before-state exceeds its size bound.")


# -- capture --------------------------------------------------------------------------------------


def capture(path: str | PathLike[str], suffix: str | None = None) -> TagSnapshot:
    """Read every tag value of ``path``; ``suffix`` names the format of a ``.stage`` copy."""

    from beatneat.audio.formats import media_backend, media_format_for_suffix

    source = Path(path)
    media_format = media_format_for_suffix(suffix or source.suffix)
    if media_format is None:
        raise ID3WriteError("The tag snapshot names an unsupported media format.")
    if media_format.tag_system == "id3":
        if media_format.backend_module is not None:
            read_embedded = media_backend(media_format).read_embedded_id3_tag
            if read_embedded is None:
                raise ID3WriteError("The format has no verified embedded ID3 reader.")
            snapshot = capture_id3_tag_bytes(read_embedded(source))
            if media_format.key == "wav":
                # The RIFF INFO list's texts, beside the ID3 chunk (audio/wav_media).
                from beatneat.audio.wav_media import info_items

                items = snapshot.items + info_items(source)
                snapshot = TagSnapshot("id3", items, snapshot.unreadable)
            return snapshot
        return _capture_id3(source)
    if media_format.key == "flac":
        return _capture_flac(source)
    if media_format.key in {"ogg", "opus"}:
        return _capture_ogg(source, opus=media_format.key == "opus")
    if media_format.tag_system == "mp4":
        return _capture_mp4(source)
    if media_format.tag_system == "apev2":
        return _capture_ape(source)
    if media_format.tag_system == "asf":
        return _capture_asf(source)
    if media_format.tag_system == "matroska":
        return _capture_matroska(source)
    raise ID3WriteError("The tag snapshot names an unsupported tag system.")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _binary(data: bytes) -> dict[str, object]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _canonical(value: object) -> object:
    """A JSON-ready, comparable form of a parsed tag value (binary data by digest)."""

    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, bytes | bytearray | memoryview):
        return _binary(bytes(value))
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in value]
    frames = getattr(value, "values", None)
    if callable(frames) and hasattr(value, "getall"):
        # Nested ID3 frames (CHAP/CTOC sub-frames).
        nested = sorted((str(frame.HashKey), _id3_frame_value(frame)) for frame in frames())
        return [[key, item] for key, item in nested]
    text = getattr(value, "text", None)
    if isinstance(text, str):
        return text
    return str(value)


# -- ID3 ------------------------------------------------------------------------------------------

_ID3_FIELDS: Final[dict[str, str]] = {
    "TIT2": "title",
    "TPE1": "artist",
    "TPE2": "album_artist",
    "TALB": "album",
    "TRCK": "track",
    "TPOS": "disc",
    "TDRC": "date",
    "TYER": "date",
    "TDAT": "date",
    "TIME": "date",
    "TCON": "genre",
    "TCOM": "composer",
    "TPUB": "publisher",
    **CLASSICAL_ID3_FIELDS,
    "TSOP": "artist_sort",
}
_APIC_MIME_ALIASES: Final = {"PNG": "image/png", "JPG": "image/jpeg"}
_ID3_FRAME_ID = re.compile(rb"[A-Z0-9]{4}")


def _id3_frame_value(frame: Any) -> object:
    values: dict[str, object] = {}
    for spec in (*frame._framespec, *getattr(frame, "_optionalspec", ())):
        name = str(spec.name)
        if name == "encoding":
            continue  # normalization 1
        value = getattr(frame, name, None)
        if name == "mime" and isinstance(value, str):
            value = _APIC_MIME_ALIASES.get(value, value)  # normalization 3
        values[name] = _canonical(value)
    return values


def id3_frame_value(frame: Any) -> object:
    """A frame's canonical value without its text encoding (normalization 1; 0.7.55 public)."""

    return _id3_frame_value(frame)


def _musicbrainz_field(key: str) -> str | None:
    from beatneat.audio.release_identity import field_of_key

    found = field_of_key(key)
    return None if found is None else f"musicbrainz:{found}"


def _id3_frame_items(frame: Any) -> Iterator[TagItem]:
    frame_id = str(frame.FrameID)
    if frame_id in {"TIPL", "IPLS", "TMCL"}:
        key = f"ID3:{frame_id}"
        for pair in frame.people:
            role, person = (str(pair[0]), str(pair[1])) if len(pair) >= 2 else (str(pair), "")
            field_name: str | None = None
            if frame_id != "TMCL":
                field_name = "producer" if is_role(role, PRODUCER_ROLE) else INVOLVED_PEOPLE
            yield TagItem(key, _json([role, person]), field_name)
        return
    value = _id3_frame_value(frame)
    if frame_id == "APIC":
        picture_type = int(getattr(frame, "type", 0))
        yield TagItem(
            "ID3:APIC", _json(value), COVER if picture_type in FRONT_COVER_TYPES else None
        )
        return
    if frame_id == "LINK":
        linked = getattr(frame, "frameid", None)
        malformed = not (isinstance(linked, str) and re.fullmatch(r"[A-Z0-9]{4}", linked))
        yield TagItem(
            f"ID3:{frame.HashKey}", _json(value), _ALWAYS_REWRITTEN if malformed else None
        )
        return
    hash_key = str(frame.HashKey)
    if frame_id in {"TXXX", "UFID"}:
        name = hash_key if frame_id == "TXXX" else f"ufid:{getattr(frame, 'owner', '')}"
        field_of = _musicbrainz_field(name)
        if field_of is None and frame_id == "TXXX" and frame.desc.casefold() == "work":
            field_of = "classical_work"
        if field_of is None and frame_id == "TXXX":
            field_of = album_frames.txxx_field(str(getattr(frame, "desc", "")))
        if field_of is None and frame_id == "TXXX":
            field_of = _user_frame_field(
                user_frames.id3_identity("TXXX", desc=str(getattr(frame, "desc", "")))
            )
        yield TagItem(f"ID3:{hash_key}", _json(value), field_of)
        return
    if frame_id in {"POPM", "PCNT"}:
        # 0.7.98 part A: a player's rating and play counter.
        identity = user_frames.id3_identity(frame_id, email=str(getattr(frame, "email", "")))
        yield TagItem(f"ID3:{hash_key}", _json(value), _user_frame_field(identity))
        return
    yield TagItem(
        f"ID3:{hash_key}",
        _json(value),
        LYRICS
        if hash_key == ID3_LYRICS_KEY
        else (
            "tag_editor_lyrics"
            if frame_id == "USLT"
            else (_ID3_FIELDS.get(frame_id) or album_frames.ID3_FRAMES.get(frame_id))
        ),
    )


def id3_frame_items(frame: Any) -> tuple[TagItem, ...]:
    """One loaded frame's items, as ``capture`` lists them."""

    return tuple(_id3_frame_items(frame))


def _capture_id3(path: Path) -> TagSnapshot:
    from mutagen.id3 import ID3, ID3NoHeaderError

    tags: Any = None
    try:
        # 0.7.56: without the ID3v1 trailer, which Mutagen otherwise merges into the ID3v2 view
        # as frames the tag does not hold ("COMM:ID3v1 Comment:eng", a title...); the trailer
        # is its own items (``_id3v1_items``).
        tags = cast(Any, ID3)(path, translate=False, load_v1=False)
    except ID3NoHeaderError:
        tags = None
    items, parsed_ids = _id3_tag_items(tags)
    items.extend(_id3v1_items(path))
    return TagSnapshot("id3", tuple(items), _unreadable_items(_raw_id3_frame_ids(path), parsed_ids))


def capture_id3_tag_bytes(data: bytes) -> TagSnapshot:
    """The snapshot of an ID3v2 tag held in memory (0.7.55, the writer's rehearsal).

    ``data`` is a whole ID3v2 tag (header, frames, padding; ``b""`` for none). The ID3v1 trailer
    is not part of it: compare it with a source snapshot from the same function.
    """

    import io

    from mutagen.id3 import ID3, ID3NoHeaderError

    tags: Any = None
    if data:
        try:
            tags = cast(Any, ID3)(io.BytesIO(data), translate=False, load_v1=False)
        except ID3NoHeaderError:
            tags = None
    items, parsed_ids = _id3_tag_items(tags)
    raw_ids = _raw_id3_frame_ids_in(io.BytesIO(data)) if data else []
    return TagSnapshot("id3", tuple(items), _unreadable_items(raw_ids, parsed_ids))


def _id3_tag_items(tags: Any) -> tuple[list[TagItem], set[str]]:
    items: list[TagItem] = []
    parsed_ids: set[str] = set()
    if tags is None:
        return items, parsed_ids
    for frame in tags.values():
        parsed_ids.add(str(frame.FrameID))
        items.extend(_id3_frame_items(frame))
    for raw in getattr(tags, "unknown_frames", ()):
        frame_id = bytes(raw[:4]).decode("latin-1", "replace")
        parsed_ids.add(frame_id)
        items.append(
            TagItem(
                f"ID3:unknown:{frame_id}",
                _json(_binary(bytes(raw[10:]))),
                _ID3_FIELDS.get(frame_id),
            )
        )
    return items, parsed_ids


def _unreadable_items(raw_ids: list[str], parsed_ids: set[str]) -> tuple[TagItem, ...]:
    return tuple(
        TagItem(f"ID3:{frame_id}", "unreadable", _ID3_FIELDS.get(frame_id))
        for frame_id in dict.fromkeys(raw_ids)
        if frame_id not in parsed_ids
    )


def id3v1_comment(path: str | PathLike[str]) -> bytes | None:
    """The comment bytes of an ID3v1 trailer (28 with a v1.1 track number, else 30), or None."""

    trailer = id3v1_trailer(Path(path))
    if trailer is None:
        return None
    comment = trailer[97:127]
    if comment[28] == 0 and comment[29] != 0:
        return comment[:28]
    return comment


def id3v1_trailer(path: Path, *, strict: bool = False) -> bytes | None:
    """Read the complete ID3v1 trailer when present."""

    try:
        size = path.stat().st_size
        if size < 128:
            return None
        with path.open("rb") as stream:
            stream.seek(size - 128)
            trailer = stream.read(128)
    except OSError:
        if strict:
            raise
        return None
    if len(trailer) != 128 and strict:
        raise ID3WriteError("The complete legacy ID3 tag could not be read safely.")
    return trailer if len(trailer) == 128 and trailer.startswith(b"TAG") else None


def _id3v1_items(path: Path) -> list[TagItem]:
    comment = id3v1_comment(path)
    if comment is None:
        return []
    items = [TagItem("ID3v1:present", "true", None)]
    text = comment.rstrip(b"\x00").decode("latin-1")
    if text.strip():
        items.append(TagItem("ID3v1:comment", _json(text), None))
    return items


def _synchsafe(data: bytes) -> int:
    return (data[0] << 21) | (data[1] << 14) | (data[2] << 7) | data[3]


def _raw_id3_frame_ids(path: Path) -> list[str]:
    """The frame IDs a raw walk finds in an ID3v2.3/2.4 tag (empty when the walk is unsafe).

    The walk is used only to notice frames Mutagen could not parse; a tag it cannot walk to its
    end exactly (unsynchronised v2.3, inconsistent sizes) contributes nothing.
    """

    try:
        with path.open("rb") as stream:
            return _raw_id3_frame_ids_in(stream)
    except OSError:
        return []


def _raw_id3_frame_ids_in(stream: Any) -> list[str]:
    """``_raw_id3_frame_ids`` of an open binary stream positioned at the tag (0.7.55)."""

    return [frame_id for frame_id, _raw in _raw_id3_frames_in(stream)[1]]


def _raw_id3_frames_in(stream: Any) -> tuple[int, list[tuple[str, bytes]]]:
    """The tag's major version and each frame's ID and exact bytes (header and body, 0.7.60).

    ``(0, [])`` when the walk is unsafe (as ``_raw_id3_frame_ids``): not ID3v2.3/2.4, an
    unsynchronised v2.3 tag, or sizes that do not walk to the end exactly.
    """

    header = stream.read(10)
    if len(header) != 10 or not header.startswith(b"ID3"):
        return 0, []
    major, flags = header[3], header[5]
    if major not in {3, 4} or any(value & 0x80 for value in header[6:10]):
        return 0, []
    if major == 3 and flags & 0x80:
        return 0, []
    data = stream.read(_synchsafe(header[6:10]))
    position = 0
    if flags & 0x40:
        if len(data) < 4:
            return 0, []
        position = _synchsafe(data[:4]) if major == 4 else 4 + struct.unpack(">I", data[:4])[0]
    found: list[tuple[str, bytes]] = []
    while position + 10 <= len(data):
        frame_id = data[position : position + 4]
        if frame_id[0] == 0:
            break
        size_bytes = data[position + 4 : position + 8]
        if major == 4:
            if any(value & 0x80 for value in size_bytes):
                return 0, []
            size = _synchsafe(size_bytes)
        else:
            size = struct.unpack(">I", size_bytes)[0]
        start = position
        position += 10 + size
        if position > len(data):
            return 0, []
        if size and _ID3_FRAME_ID.fullmatch(frame_id):
            found.append((frame_id.decode("ascii"), bytes(data[start:position])))
    return major, found


def unparsed_id3_frames(data: bytes) -> tuple[tuple[str, bytes], ...]:
    """The frames of a whole ID3v2.3/2.4 tag ``data`` that Mutagen cannot read at all (0.7.60).

    Each frame's ID and exact stored bytes (its 10-byte header and its body), in stored order.
    A frame counts when Mutagen, reading a tag that holds only that frame, neither parses it nor
    keeps it as an unknown frame: Mutagen drops such a frame as junk when it loads the tag (an
    empty text frame, "TOPE" holding only its encoding byte, is the common case), so a save
    would drop it. Empty when the raw walk is unsafe (``_raw_id3_frames_in``).
    """

    import io

    major, frames = _raw_id3_frames_in(io.BytesIO(data))
    return tuple(
        (frame_id, raw) for frame_id, raw in frames if not _frame_survives_load(major, raw)
    )


def empty_text_id3_frames(data: bytes) -> tuple[tuple[str, str, bytes], ...]:
    """The text frames of a whole ID3v2.3/2.4 tag ``data`` that hold no text (0.7.90 part B).

    Each frame's ID, the key Mutagen files it under (``HashKey``: "TCOP", "TXXX:desc") and its
    exact stored bytes, in stored order. Mutagen reads such a frame (a TCOP or TCOM holding only
    its encoding byte and a byte-order mark reads as ``text=[""]``) but its save skips every
    text frame whose text joins to nothing (``mutagen.id3._tags.save_frame``), so every rewrite
    dropped it and the tag preservation invariant refused the write (example:
    "Marshall Marz Mason - Ghetto Blues.mp3", "TCOP (ID3) (removed: 1 value(s) before, 0
    after); TCOM (ID3) (removed ...)"). ``id3_writer.keep_empty_text_frames`` writes them back
    byte for byte. Mutagen treats a comment (COMM) without text the same way. Empty when the raw
    walk is unsafe (``_raw_id3_frames_in``).
    """

    import io

    from mutagen.id3 import TextFrame

    major, frames = _raw_id3_frames_in(io.BytesIO(data))
    found: list[tuple[str, str, bytes]] = []
    for frame_id, raw in frames:
        if not frame_id.startswith("T") and frame_id != "COMM":
            continue
        loaded = _lone_frames(major, raw)
        if (
            len(loaded) == 1
            and isinstance(loaded[0], TextFrame)
            and str(loaded[0]) == ""
            and str(loaded[0].FrameID) == frame_id
        ):
            found.append((frame_id, str(loaded[0].HashKey), raw))
    return tuple(found)


def id3_frame_item(frame: Any) -> TagItem | None:
    """The snapshot item of one parsed ID3 frame (its first, for a paired frame; 0.7.90 part B)."""

    return next(iter(_id3_frame_items(frame)), None)


def _lone_frames(major: int, raw: bytes) -> list[Any]:
    """The frames Mutagen parses from a tag that holds only ``raw`` (one stored frame)."""

    import io

    from mutagen.id3 import ID3

    size = len(raw)
    header = (
        b"ID3"
        + bytes((major, 0, 0))
        + bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F))
    )
    try:
        tags = cast(Any, ID3)(io.BytesIO(header + raw), translate=False, load_v1=False)
    except Exception:
        return []
    return list(tags.values())


def unreadable_item(frame_id: str) -> TagItem:
    """The ``TagSnapshot.unreadable`` item of one frame no reader can parse (0.7.60 public)."""

    return TagItem(f"ID3:{frame_id}", "unreadable", _ID3_FIELDS.get(frame_id))


def _frame_survives_load(major: int, raw: bytes) -> bool:
    """Whether Mutagen keeps ``raw`` (one stored frame) when it loads a tag holding it."""

    import io

    from mutagen.id3 import ID3

    size = len(raw)
    header = (
        b"ID3"
        + bytes((major, 0, 0))
        + bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F))
    )
    try:
        tags = cast(Any, ID3)(io.BytesIO(header + raw), translate=False, load_v1=False)
    except Exception:
        return False
    return bool(list(tags.values())) or bool(getattr(tags, "unknown_frames", ()))


# -- Vorbis comments, FLAC and Ogg ---------------------------------------------------------------

_VORBIS_FIELDS: Final[dict[str, str]] = {
    VORBIS_LYRICS_KEY: LYRICS,
    "BPM": "bpm",
    "KEY": "initial_key",
    "MOOD": "mood",
    "TITLE": "title",
    "ARTIST": "artist",
    "ALBUMARTIST": "album_artist",
    "ALBUM ARTIST": "album_artist",
    "ALBUM_ARTIST": "album_artist",
    "ALBUM": "album",
    "TRACKNUMBER": "track",
    "TRACKTOTAL": "track",
    "TOTALTRACKS": "track",
    "DISCNUMBER": "disc",
    "DISCTOTAL": "disc",
    "TOTALDISCS": "disc",
    "DATE": "date",
    "YEAR": "date",
    "GENRE": "genre",
    "COMPOSER": "composer",
    "PRODUCER": "producer",
    "LABEL": "publisher",
    "ORGANIZATION": "publisher",
    "PUBLISHER": "publisher",
    "COVERART": COVER,
    "COVERARTMIME": COVER,
    **CLASSICAL_COMMENT_FIELDS,
    "ARTISTSORT": "artist_sort",
}


def _picture_value(picture: Any) -> tuple[dict[str, object], int]:
    picture_type = int(getattr(picture, "type", 0))
    return (
        {
            "type": picture_type,
            "mime": str(getattr(picture, "mime", "")),
            "desc": str(getattr(picture, "desc", "")),
            "width": int(getattr(picture, "width", 0)),
            "height": int(getattr(picture, "height", 0)),
            "depth": int(getattr(picture, "depth", 0)),
            "colors": int(getattr(picture, "colors", 0)),
            "data": _binary(bytes(getattr(picture, "data", b""))),
        },
        picture_type,
    )


def _vorbis_items(tags: Any, prefix: str) -> list[TagItem]:
    if tags is None:
        return []
    from mutagen.flac import Picture

    items = [TagItem(f"{prefix}:vendor", _json(str(getattr(tags, "vendor", ""))), _CONTAINER)]
    for key, value in list(tags):
        name = str(key)
        upper = name.upper()
        if upper == "METADATA_BLOCK_PICTURE":
            try:
                picture = cast(Any, Picture)(base64.b64decode(str(value), validate=True))
            except Exception:
                items.append(TagItem(f"{prefix}:{name}", _json(_binary(str(value).encode())), None))
                continue
            canonical, picture_type = _picture_value(picture)
            items.append(
                TagItem(
                    f"{prefix}:{name}",
                    _json(canonical),
                    COVER if picture_type in FRONT_COVER_TYPES else None,
                )
            )
            continue
        field_name = (
            _VORBIS_FIELDS.get(upper)
            or _musicbrainz_field(name)
            or album_frames.vorbis_field(name)
            or _user_frame_field(user_frames.vorbis_identity(name))
        )
        text = str(value)
        canonical_value: object = _binary(text.encode("utf-8")) if upper in {"COVERART"} else text
        items.append(TagItem(f"{prefix}:{name}", _json(canonical_value), field_name))
    return items


def _capture_flac(path: Path) -> TagSnapshot:
    from mutagen.flac import FLAC

    audio: Any = cast(Any, FLAC)(path)
    items: list[TagItem] = []
    head = _leading_id3_bytes(path)
    if head:
        items.append(TagItem("FLAC:ID3v2", _json(_binary(head)), None))
    for block in audio.metadata_blocks:
        code = int(getattr(block, "code", -1))
        if code in {0, 1}:
            continue  # STREAMINFO (the audio digest covers it) and PADDING (normalization 5)
        if code == 4:
            items.extend(_vorbis_items(block, "FLAC:VORBIS"))
        elif code == 6:
            canonical, picture_type = _picture_value(block)
            items.append(
                TagItem(
                    "FLAC:PICTURE",
                    _json(canonical),
                    COVER if picture_type in FRONT_COVER_TYPES else None,
                )
            )
        else:
            name = {2: "APPLICATION", 3: "SEEKTABLE", 5: "CUESHEET"}.get(code, f"BLOCK{code}")
            items.append(TagItem(f"FLAC:{name}", _json(_binary(_flac_block_bytes(block))), None))
    return TagSnapshot("vorbis", tuple(items))


def _flac_block_bytes(block: Any) -> bytes:
    write = getattr(block, "write", None)
    if callable(write):
        try:
            return bytes(write())
        except Exception:
            # A block mutagen cannot serialize again is compared by the bytes it was read from.
            return _flac_block_data(block)
    return _flac_block_data(block)


def _flac_block_data(block: Any) -> bytes:
    return bytes(getattr(block, "data", b"") or b"")


def _leading_id3_bytes(path: Path) -> bytes:
    """An ID3v2 tag stored in front of a FLAC stream (kept as bytes by the FLAC writer)."""

    try:
        with path.open("rb") as stream:
            header = stream.read(10)
            if len(header) != 10 or not header.startswith(b"ID3"):
                return b""
            if any(value & 0x80 for value in header[6:10]):
                return b""
            size = _synchsafe(header[6:10]) + (10 if header[5] & 0x10 else 0)
            return header + stream.read(size)
    except OSError:
        return b""


def _capture_ogg(path: Path, *, opus: bool) -> TagSnapshot:
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis

    audio: Any = cast(Any, OggOpus if opus else OggVorbis)(path)
    prefix = "OGG:OPUS" if opus else "OGG:VORBIS"
    return TagSnapshot("vorbis", tuple(_vorbis_items(audio.tags, prefix)))


# -- MP4 ------------------------------------------------------------------------------------------

_MP4_FIELDS: Final[dict[str, str]] = {
    MP4_LYRICS_KEY: LYRICS,
    "tmpo": "bpm",
    "----:com.apple.iTunes:initialkey": "initial_key",
    "----:com.apple.iTunes:MOOD": "mood",
    "\N{COPYRIGHT SIGN}nam": "title",
    "\N{COPYRIGHT SIGN}ART": "artist",
    "aART": "album_artist",
    "\N{COPYRIGHT SIGN}alb": "album",
    "\N{COPYRIGHT SIGN}day": "date",
    "\N{COPYRIGHT SIGN}gen": "genre",
    "gnre": "genre",
    "\N{COPYRIGHT SIGN}wrt": "composer",
    "trkn": "track",
    "disk": "disc",
    "----:com.apple.iTunes:PRODUCER": "producer",
    "----:com.apple.iTunes:PUBLISHER": "publisher",
    "covr": COVER,
    **CLASSICAL_MP4_FIELDS,
    "soar": "artist_sort",
}


def _mp4_value(value: Any) -> object:
    from mutagen.mp4 import MP4Cover, MP4FreeForm

    if isinstance(value, MP4Cover):
        return {"imageformat": int(value.imageformat), "data": _binary(bytes(value))}
    if isinstance(value, MP4FreeForm):
        data = bytes(value)
        try:
            text: object = data.decode("utf-8")
        except UnicodeDecodeError:
            text = _binary(data)
        return {"dataformat": int(value.dataformat), "data": text}
    return _canonical(value)


def _mp4_field(key: str) -> str | None:
    return (
        _MP4_FIELDS.get(key)
        or _musicbrainz_field(key)
        or album_frames.mp4_field(key)
        or _user_frame_field(user_frames.mp4_identity(key))
    )


def _user_frame_field(identity: str | None) -> str | None:
    """0.7.98 part A: the field of a rating or play-count frame's identity."""

    return None if identity is None else user_frames.field_of(identity)


def _capture_mp4(path: Path) -> TagSnapshot:
    from mutagen.mp4 import MP4

    audio: Any = cast(Any, MP4)(path)
    tags = audio.tags
    items: list[TagItem] = []
    if tags is not None:
        for key, values in tags.items():
            name = str(key)
            for value in values if isinstance(values, list) else [values]:
                items.append(TagItem(f"MP4:{name}", _json(_mp4_value(value)), _mp4_field(name)))
        for key, failed in getattr(tags, "_failed_atoms", {}).items():
            for data in failed:
                items.append(
                    TagItem(
                        f"MP4:unparsed:{key}", _json(_binary(bytes(data))), _mp4_field(str(key))
                    )
                )
    items.extend(_mp4_container_items(path))
    return TagSnapshot("mp4", tuple(items))


def _mp4_container_items(path: Path) -> list[TagItem]:
    """The ``udta`` and ``meta`` atoms beside the ``ilst`` the writer rewrites (by digest)."""

    from mutagen.mp4._atom import Atoms

    items: list[TagItem] = []
    try:
        with path.open("rb") as stream:
            atoms: Any = cast(Any, Atoms)(stream)
            try:
                udta = atoms.path(b"moov", b"udta")[-1]
            except KeyError:
                return []
            for child in udta.children or ():
                name = bytes(child.name)
                if name == b"meta":
                    for grandchild in child.children or ():
                        inner = bytes(grandchild.name)
                        if inner in {b"ilst", b"free"}:
                            continue
                        items.append(_mp4_atom_item(stream, grandchild, f"meta/{_atom(inner)}"))
                elif name != b"free":
                    items.append(_mp4_atom_item(stream, child, f"udta/{_atom(name)}"))
    except Exception:
        return items
    return items


def _atom(name: bytes) -> str:
    return name.decode("latin-1")


def _mp4_atom_item(stream: Any, atom: Any, key: str) -> TagItem:
    ok, data = atom.read(stream)
    payload = bytes(data) if ok else b""
    return TagItem(f"MP4:{key}", _json(_binary(payload)), None)


# -- APEv2 -----------------------------------------------------------------------------------------

_APE_FIELDS: Final[dict[str, str]] = {
    "title": "title",
    "artist": "artist",
    "album artist": "album_artist",
    "albumartist": "album_artist",
    "album_artist": "album_artist",
    "album": "album",
    "track": "track",
    "disc": "disc",
    "year": "date",
    "genre": "genre",
    "composer": "composer",
    "producer": "producer",
    "label": "publisher",
    "publisher": "publisher",
    "cover art (front)": COVER,
    "cover art (other)": COVER,
    **{key.casefold(): field for key, field in CLASSICAL_COMMENT_FIELDS.items()},
}


def _capture_ape(path: Path) -> TagSnapshot:
    from mutagen.apev2 import BINARY, EXTERNAL, APENoHeaderError, APEv2

    try:
        tags: Any = cast(Any, APEv2)(path)
    except APENoHeaderError:
        return TagSnapshot("apev2")
    items: list[TagItem] = []
    for key in list(tags.keys()):
        name = str(key)
        value = tags[key]
        kind = int(getattr(value, "kind", 0))
        if kind == BINARY:
            canonical: object = _binary(bytes(value.value))
        elif kind == EXTERNAL:
            canonical = str(value)
        else:
            canonical = [str(item) for item in value]
        field_name = _APE_FIELDS.get(name.casefold()) or _musicbrainz_field(name)
        if field_name == COVER and kind != BINARY:
            field_name = None
        items.append(TagItem(f"APE:{name}", _json({"kind": kind, "value": canonical}), field_name))
    return TagSnapshot("apev2", tuple(items))


# -- ASF (WMA) ------------------------------------------------------------------------------------

_ASF_FIELDS: Final[dict[str, str]] = {
    "title": "title",
    "author": "artist",
    "wm/albumartist": "album_artist",
    "wm/albumtitle": "album",
    "wm/tracknumber": "track",
    "wm/track": "track",
    "totaltracks": "track",
    "wm/tracktotal": "track",
    "wm/partofset": "disc",
    "totaldiscs": "disc",
    "wm/year": "date",
    "wm/genre": "genre",
    "wm/composer": "composer",
    "wm/producer": "producer",
    "wm/publisher": "publisher",
}


def _capture_asf(path: Path) -> TagSnapshot:
    from mutagen.asf import ASF

    from beatneat.audio.asf_media import parse_picture

    audio: Any = cast(Any, ASF)(path)
    items: list[TagItem] = []
    for name, value in list(audio.tags or ()):
        key = str(name)
        raw = getattr(value, "value", value)
        attribute: dict[str, object] = {
            "type": int(getattr(value, "TYPE", -1)),
            "language": getattr(value, "language", None),
            "stream": getattr(value, "stream", None),
        }
        field_name: str | None
        if key.casefold() == "wm/picture":
            picture = parse_picture(raw)
            if picture is None:
                attribute["value"] = _binary(bytes(raw) if isinstance(raw, bytes) else b"")
                field_name = None
            else:
                picture_type, mime, description, data = picture
                attribute["value"] = {
                    "type": picture_type,
                    "mime": mime,
                    "desc": description,
                    "data": _binary(data),
                }
                field_name = COVER if picture_type in FRONT_COVER_TYPES else None
        else:
            attribute["value"] = _canonical(raw)
            field_name = (
                _ASF_FIELDS.get(key.casefold())
                or _musicbrainz_field(key)
                # 0.7.96 part B: the album frames an ASF album write manages.
                or album_frames.asf_field(key)
                # 0.7.98 part A: the rating frames a duplicate removal carries.
                or _user_frame_field(user_frames.asf_identity(key))
            )
        items.append(TagItem(f"ASF:{key}", _json(attribute), field_name))
    return TagSnapshot("asf", tuple(items))


# -- Matroska and WebM (0.8.62) -------------------------------------------------------------------


def _capture_matroska(path: Path) -> TagSnapshot:
    """Every SimpleTag (by level, target and name, nested ones under their parent), the Info
    Title and every attachment (``audio/matroska_media``)."""

    from beatneat.audio.ebml import EbmlError
    from beatneat.audio.matroska_media import read_file, snapshot_items

    try:
        items = snapshot_items(read_file(path))
    except (EbmlError, OSError) as exc:
        raise ID3WriteError(f"The Matroska tags could not be read: {exc}") from exc
    return TagSnapshot("matroska", tuple(TagItem(key, value, name) for key, value, name in items))


# -- credits (0.7.54) ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CreditView:
    """The credits a snapshot stores, value by value (what a credits audit compares).

    ``people`` are the involved-people pairs (ID3 TIPL and IPLS, in stored order, with their
    frame); ``composer``, ``producer`` and ``publisher`` are every stored value of the field
    (ID3: the TCOM/TPUB values and the producer entries of the involved people; Vorbis, MP4,
    APEv2 and ASF: one entry per stored value, the publisher aliases together).
    """

    tag_system: str
    people: tuple[tuple[str, str, str], ...] = ()
    composer: tuple[str, ...] = ()
    producer: tuple[str, ...] = ()
    publisher: tuple[str, ...] = ()
    musicians: tuple[tuple[str, str], ...] = ()

    @property
    def other_roles(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (role, person)
            for _frame, role, person in self.people
            if not is_role(role, PRODUCER_ROLE)
        )

    @property
    def people_frame(self) -> str | None:
        return self.people[0][0] if self.people else None

    def document(self) -> dict[str, object]:
        return {
            "people": [[frame, role, person] for frame, role, person in self.people],
            "composer": list(self.composer),
            "producer": list(self.producer),
            "publisher": list(self.publisher),
        }


def item_texts(value: str) -> list[str]:
    """The text values of a canonical item value (credits, text frames, comments)."""

    decoded = json.loads(value)
    if isinstance(decoded, str):
        return [decoded]
    if isinstance(decoded, dict):
        if "text" in decoded:
            inner = decoded["text"]
            return [str(item) for item in inner] if isinstance(inner, list) else [str(inner)]
        if "data" in decoded and isinstance(decoded["data"], str):
            return [decoded["data"]]
        if "value" in decoded:
            inner = decoded["value"]
            if isinstance(inner, list):
                return [str(item) for item in inner]
            if isinstance(inner, str):
                return [inner]
    if isinstance(decoded, list):
        return [str(item) for item in decoded]
    return []


def credit_view(snapshot: TagSnapshot) -> CreditView:
    """The credits of a snapshot (see ``CreditView``)."""

    people: list[tuple[str, str, str]] = []
    musicians: list[tuple[str, str]] = []
    fields: dict[str, list[str]] = {"composer": [], "producer": [], "publisher": []}
    for item in snapshot.items:
        system, _separator, rest = item.key.partition(":")
        if system == "ID3" and rest in {"TIPL", "IPLS"}:
            role, person = json.loads(item.value)
            people.append((rest, str(role), str(person)))
            if is_role(role, PRODUCER_ROLE):
                fields["producer"].append(str(person))
            continue
        if system == "ID3" and rest == "TMCL":
            role, person = json.loads(item.value)
            musicians.append((str(role), str(person)))
            continue
        if item.field in fields and not (system == "ID3" and item.field == "producer"):
            fields[str(item.field)].extend(text for text in item_texts(item.value) if text.strip())
    return CreditView(
        snapshot.tag_system,
        tuple(people),
        tuple(fields["composer"]),
        tuple(fields["producer"]),
        tuple(fields["publisher"]),
        tuple(musicians),
    )


def require_exact_credits(
    path: str | PathLike[str], suffix: str, credits: Any | None, *, label: str
) -> None:
    """Raise unless a staged copy stores exactly the credit values a repair wrote (0.7.54)."""

    if credits is None:
        return
    require_exact_credits_in(capture(path, suffix), credits, label=label)


def exact_credits_mismatch(snapshot: TagSnapshot, credits: Any | None) -> str | None:
    """The first exact credit value a snapshot does not hold exactly, by field (0.7.55)."""

    if credits is None:
        return None
    view = credit_view(snapshot)
    for name in ("composer", "producer", "publisher"):
        expected = getattr(credits, name)
        if expected is not None and tuple(getattr(view, name)) != tuple(expected):
            return str(name)
    for key, expected_values in getattr(credits, "id3_frames", ()):
        stored = [item for item in snapshot.items if item.key == f"ID3:{key}"]
        if len(stored) != 1 or tuple(item_texts(stored[0].value)) != tuple(expected_values):
            return str(key)
    v1_comment = getattr(credits, "id3v1_comment", None)
    if v1_comment is not None:
        stored = [item for item in snapshot.items if item.key == "ID3v1:comment"]
        if len(stored) != 1 or item_texts(stored[0].value) != [v1_comment]:
            return "ID3v1:comment"
    return None


def require_exact_credits_in(snapshot: TagSnapshot, credits: Any | None, *, label: str) -> None:
    """``require_exact_credits`` on a snapshot already read (0.7.55: shared with the rehearsal).

    Raises ``ExactValueError`` naming the field, so a batch can tell one refused class from
    another.
    """

    field_name = exact_credits_mismatch(snapshot, credits)
    if field_name is not None:
        raise ExactValueError(
            f"The staged {label} copy failed exact {field_name} verification.",
            field=field_name,
            reason="exact_verification_failed",
        )


# -- helpers for writers -------------------------------------------------------------------------


@dataclass(slots=True)
class PreservationCheck:
    """A writer's before-snapshot and the comparison after its save.

    ``PreservationCheck.start(path, suffix, scope)`` reads the source (or the unmodified staged
    copy); ``finish(staged, label)`` reads the staged copy and raises ``TagPreservationError``
    on any unexplained difference.
    """

    suffix: str
    scope: WriteScope
    before: TagSnapshot
    extra_fields: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.scope.kind == LYRICS:
            require_empty_lyrics(self.before)
        elif self.scope.kind == "release_fill":
            from beatneat.audio.release_fill import require_empty_fill_fields

            require_empty_fill_fields(self.suffix, self.scope, self.before)

    @classmethod
    def start(
        cls, path: str | PathLike[str], suffix: str | None, scope: WriteScope
    ) -> PreservationCheck:
        resolved = suffix or Path(path).suffix
        return cls(resolved, scope, capture(path, resolved))

    def finish(
        self, staged: str | PathLike[str], label: str, *, lyrics: str | None = None
    ) -> TagSnapshot:
        after = capture(staged, self.suffix)
        require_preserved(self.before, after, self.scope, label=label)
        if lyrics is not None:
            _require_written_lyrics(after, lyrics)
        return after


def unmanaged_differences_by_class(
    differences: Iterable[PreservationDifference],
) -> dict[str, int]:
    """Count differences per field class (``ID3:TXXX:...`` -> ``ID3:TXXX``) for reports."""

    counts: dict[str, int] = {}
    for difference in differences:
        system, _separator, rest = difference.key.partition(":")
        name = rest.split(":", 1)[0] if rest else ""
        label = f"{system}:{name}" if name else system
        counts[label] = counts.get(label, 0) + 1
    return counts


def frame_ids_of(snapshot: TagSnapshot) -> Callable[[str], list[TagItem]]:
    """Look up a snapshot's items by key (used by the credits audit)."""

    by_key: dict[str, list[TagItem]] = {}
    for item in snapshot.items:
        by_key.setdefault(item.key, []).append(item)
    return lambda key: list(by_key.get(key, []))
