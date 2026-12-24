"""Closed, ordered tag-edit actions. Planning changes no library or file state."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from string import Formatter
from typing import Annotated, Final, Literal, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from beatneat.domain.musical_tag_values import MOODS, MusicalTagValues

type TagField = Literal[
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "work",
    "movement_name",
    "movement_number",
    "bpm",
    "initial_key",
    "mood",
    "lyrics",
]
TAG_FIELDS: Final[frozenset[str]] = frozenset(get_args(TagField.__value__))
MULTI_VALUE_FIELDS: Final = frozenset({"artist", "genre", "composer", "producer", "publisher"})
_MAX_TEXT: Final = 4096
_MAX_LYRICS: Final = 65_536
_MAX_VALUES: Final = 64
MAX_ACTIONS: Final = 32

type TagText = Annotated[str, Field(min_length=1, max_length=_MAX_TEXT, strict=True)]
type SetText = Annotated[str, Field(min_length=1, max_length=_MAX_LYRICS, strict=True)]
type TagValue = tuple[str, ...]
UNREADABLE_CUSTOM_TAG: Final = "Cannot display this value"


def readable_custom_text(values: TagValue) -> TagValue:
    """Keep unsafe native text out of previews and UTF-8 projections."""
    if any(
        "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value) for value in values
    ):
        return (UNREADABLE_CUSTOM_TAG,)
    return values


CUSTOM_PREFIX: Final = "custom:"
CUSTOM_NAME_PATTERN: Final = r"[A-Za-z0-9][A-Za-z0-9_. +()-]{0,62}[A-Za-z0-9)]"
MAX_CUSTOM_FIELDS: Final = 64


def _reserved_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


_RESERVED_PREFIXES: Final = (
    "acoustid",
    "itunes",
    "musicbrainz",
    "musicip",
    "replaygain",
    "r128",
    "mp3cleaner",
    "wm",
    "originalrelease",
)
_RESERVED_CUSTOM_KEYS: Final = frozenset(
    _reserved_key(name)
    for name in TAG_FIELDS
    | {
        "albumartist",
        "albumartists",
        "album sort",
        "artist sort",
        "title sort",
        "album artist sort",
        "composer sort",
        "arranger",
        "artwork",
        "asin",
        "barcode",
        "comment",
        "comments",
        "compilation",
        "content group",
        "copyright",
        "cover",
        "cover art",
        "cover art front",
        "cover art back",
        "cuesheet",
        "disc",
        "disc subtitle",
        "discnumber",
        "encoded by",
        "encoder",
        "isrc",
        "key",
        "label",
        "language",
        "length",
        "lyricist",
        "media",
        "metadata block picture",
        "movement",
        "movement total",
        "original album",
        "original artist",
        "original date",
        "original year",
        "performer",
        "picture",
        "play count",
        "rating",
        "record label",
        "release country",
        "release status",
        "release type",
        "subtitle",
        "synced lyrics",
        "tempo",
        "total discs",
        "total tracks",
        "track",
        "tracknumber",
        "unsynced lyrics",
        "website",
        "year",
    }
)


def is_reserved_custom_name(name: str) -> bool:
    key = _reserved_key(name)
    return key in _RESERVED_CUSTOM_KEYS or key.startswith(_RESERVED_PREFIXES)


def validate_custom_name(name: str) -> str:
    if not isinstance(name, str) or re.fullmatch(CUSTOM_NAME_PATTERN, name) is None:
        raise ValueError(
            "Use 2 to 64 letters, numbers, spaces or simple punctuation for a custom field name."
        )
    if is_reserved_custom_name(name):
        raise ValueError(f"{name} is a reserved tag name.")
    return name


def custom_tag_name(field: str) -> str | None:
    """Return the native name when this is a custom field reference."""
    return field[len(CUSTOM_PREFIX) :] if field.startswith(CUSTOM_PREFIX) else None


def validate_tag_field(field: str) -> str:
    if field not in TAG_FIELDS:
        name = custom_tag_name(field)
        if name is None:
            raise ValueError("Choose a supported tag field.")
        validate_custom_name(name)
    return field


type CustomTagName = Annotated[str, Field(strict=True), AfterValidator(validate_custom_name)]


type CustomTagField = Annotated[
    str,
    Field(pattern=r"^custom:" + CUSTOM_NAME_PATTERN + "$", strict=True),
    AfterValidator(validate_tag_field),
]


def validate_tag_date(value: str) -> None:
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", value)
    if match is None or int(match.group(1)) == 0:
        raise ValueError("date must be a valid YYYY, YYYY-MM, or YYYY-MM-DD value.")
    month, day = match.group(2), match.group(3)
    if month is not None and not 1 <= int(month) <= 12:
        raise ValueError("date must contain a valid month.")
    if day is not None:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("date must contain a valid calendar day.") from exc


def tag_position_value(field: str, value: str) -> int:
    if re.fullmatch(r"[1-9][0-9]{0,3}", value) is None:
        raise ValueError(
            f"{field.replace('_', ' ').capitalize()} must be a whole number from 1 to 9999."
        )
    return int(value)


def validate_typed_tag_value(field: str, value: str) -> None:
    """Check the exact text accepted by the tag preview and native writer."""

    if field == "date":
        validate_tag_date(value)
    elif field == "movement_number":
        tag_position_value(field, value)
    elif field == "bpm":
        if re.fullmatch(r"[1-9][0-9]{0,2}", value) is None:
            raise ValueError("BPM must be a whole number from 1 to 999.")
    elif field == "initial_key":
        MusicalTagValues(initial_key=value)
    elif field == "mood" and value not in MOODS:
        raise ValueError("Choose one of the local mood labels.")


class _Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SetTag(_Action):
    field: TagField | CustomTagField
    action: Literal["set"] = "set"
    value: (
        SetText | Annotated[tuple[TagText, ...], Field(min_length=1, max_length=_MAX_VALUES)] | None
    )


class ReplaceTag(_Action):
    field: TagField
    action: Literal["replace"] = "replace"
    find: TagText
    replacement: str = Field(max_length=_MAX_TEXT, strict=True)


class ChangeTagCase(_Action):
    field: TagField
    action: Literal["case"] = "case"
    mode: Literal["upper", "lower", "title"]


class FillTagFromTemplate(_Action):
    field: TagField
    action: Literal["template"] = "template"
    template: TagText


class SplitTag(_Action):
    action: Literal["split"] = "split"
    field: Literal["artist", "genre", "composer", "producer", "publisher"]
    separator: TagText


class JoinTag(_Action):
    action: Literal["join"] = "join"
    field: Literal["artist", "genre", "composer", "producer", "publisher"]
    separator: TagText


type TagAction = Annotated[
    SetTag | ReplaceTag | ChangeTagCase | FillTagFromTemplate | SplitTag | JoinTag,
    Field(discriminator="action"),
]


@dataclass(frozen=True, slots=True)
class TagChange:
    field: str
    before: TagValue
    after: TagValue

    def document(self) -> dict[str, object]:
        return {"field": self.field, "before": list(self.before), "after": list(self.after)}


@dataclass(frozen=True, slots=True)
class TagPatch:
    """Exact selected values bound into an in-place mutation manifest."""

    fields: tuple[tuple[str, TagValue], ...]
    # A finished song uses the same manual, in-place execution snapshot. Its
    # release values are never offered as actions or accepted as ordinary edits.
    release_fill: bool = False

    def __post_init__(self) -> None:
        names = tuple(name for name, _value in self.fields)
        if (
            not names
            or not isinstance(self.release_fill, bool)
            or any(not isinstance(name, str) for name in names)
            or names != tuple(sorted(names))
            or len(set(name.casefold() for name in names)) != len(names)
        ):
            raise ValueError("A tag patch needs valid, distinct fields in canonical order.")
        for name, values in self.fields:
            if not isinstance(values, tuple) or any(not isinstance(value, str) for value in values):
                raise ValueError("Each tag patch field needs an ordered tuple of text values.")
            if self.release_fill:
                if name == "conductor":
                    from beatneat.domain.song_artists import valid_artist_text

                    if (
                        len(values) != 1
                        or not valid_artist_text(values[0])
                        or "\ufffd" in values[0]
                    ):
                        raise ValueError("A conductor fill needs one valid artist name.")
                    continue
                if name in {"orchestra", "soloists"}:
                    from beatneat.domain.classical_credits import valid_credit_values

                    if not valid_credit_values(name, values):
                        raise ValueError("A credit fill needs valid names from the recording.")
                    continue
                if name == "song_artists":
                    from beatneat.domain.song_artists import valid_names

                    if not valid_names(values):
                        raise ValueError(
                            "A song artist fill needs a complete ordered collaboration."
                        )
                    continue
                if (
                    name not in {"disc_title", "artist_sort", "album_artist_sort"}
                    or len(values) != 1
                    or not values[0].isprintable()
                    or values[0] != values[0].strip()
                ):
                    raise ValueError("A release fill needs a single saved name for each field.")
            else:
                validate_tag_field(name)
            _validate_value(name, values)
        for position in ("track", "disc"):
            number = f"{position}_number"
            total = f"{position}_total"
            if (number in names) != (total in names):
                raise ValueError(f"A tag patch must bind the {position} number and total together.")

    @classmethod
    def from_mapping(cls, values: Mapping[str, TagValue]) -> TagPatch:
        return cls(tuple(sorted(values.items())))

    @classmethod
    def from_document(cls, value: object) -> TagPatch:
        if not isinstance(value, dict):
            raise ValueError("Invalid tag patch.")
        release_fill = value.keys() == {"release_fill"}
        if release_fill:
            value = value["release_fill"]
            if not isinstance(value, dict):
                raise ValueError("Invalid release fill.")
        fields: dict[str, TagValue] = {}
        for name, items in value.items():
            if not isinstance(name, str) or not isinstance(items, list):
                raise ValueError("Invalid tag patch field.")
            fields[name] = tuple(items)
        return cls(tuple(sorted(fields.items())), release_fill=release_fill)

    def document(self) -> dict[str, object]:
        values: dict[str, object] = {name: list(items) for name, items in self.fields}
        return {"release_fill": values} if self.release_fill else values


def plan_tag_changes(
    current: Mapping[str, TagValue], actions: Sequence[TagAction]
) -> tuple[TagChange, ...]:
    """Evaluate each action against the preceding result and return the final exact changes."""

    if not 1 <= len(actions) <= MAX_ACTIONS:
        raise ValueError(f"Choose between 1 and {MAX_ACTIONS} tag actions per track.")
    values = dict(current)
    edited: dict[str, None] = {}
    custom_fields = {name.casefold(): name for name in current if custom_tag_name(name) is not None}
    for action in actions:
        field = action.field
        if custom_tag_name(field) is not None:
            field = custom_fields.setdefault(field.casefold(), field)
        before = values.get(field, ())
        after = _evaluate(action, before, values)
        if after != before:
            _validate_value(field, after)
            values[field] = after
            edited[field] = None
    return tuple(
        TagChange(field, current.get(field, ()), values[field])
        for field in edited
        if current.get(field, ()) != values[field]
    )


def _evaluate(action: TagAction, before: TagValue, values: Mapping[str, TagValue]) -> TagValue:
    if isinstance(action, SetTag):
        if action.value is None:
            return ()
        return (action.value,) if isinstance(action.value, str) else action.value
    if isinstance(action, ReplaceTag):
        limit = _MAX_LYRICS if action.field == "lyrics" else _MAX_TEXT
        expansion = len(action.replacement) - len(action.find)
        if any(len(value) + value.count(action.find) * expansion > limit for value in before):
            raise ValueError(f"The replacement makes {action.field} too long.")
        return tuple(value.replace(action.find, action.replacement) for value in before)
    if isinstance(action, ChangeTagCase):
        change = {"upper": str.upper, "lower": str.lower, "title": str.title}[action.mode]
        return tuple(change(value) for value in before)
    if isinstance(action, FillTagFromTemplate):
        limit = _MAX_LYRICS if action.field == "lyrics" else _MAX_TEXT
        return (_render_template(action.template, values, limit),)
    if isinstance(action, SplitTag):
        if sum(value.count(action.separator) + 1 for value in before) > _MAX_VALUES:
            raise ValueError(f"The split produces too many values for {action.field}.")
        return tuple(
            part
            for value in before
            for raw in value.split(action.separator)
            if (part := raw.strip())
        )
    if sum(map(len, before)) + max(0, len(before) - 1) * len(action.separator) > _MAX_TEXT:
        raise ValueError(f"The joined {action.field} is too long.")
    return (action.separator.join(before),) if before else ()


def _validate_value(field: str, values: TagValue) -> None:
    multi_value = field in MULTI_VALUE_FIELDS or custom_tag_name(field) is not None
    if len(values) > _MAX_VALUES or (len(values) > 1 and not multi_value):
        raise ValueError(f"{field.replace('_', ' ').capitalize()} cannot take that many values.")
    maximum = _MAX_LYRICS if field == "lyrics" else _MAX_TEXT
    for value in values:
        if not value.strip():
            raise ValueError(
                f"{field.replace('_', ' ').capitalize()} is empty. Use Clear to remove it."
            )
        if len(value) > maximum:
            raise ValueError(f"{field.replace('_', ' ').capitalize()} is too long.")
        if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
            raise ValueError(f"{field.replace('_', ' ').capitalize()} contains invalid text.")


def _render_template(template: str, values: Mapping[str, TagValue], limit: int) -> str:
    # Parse the same closed replacement-field syntax as naming, then append literal segments and
    # data directly. Neither expanded values nor the format parser can invoke dynamic access.
    try:
        parts = tuple(Formatter().parse(template))
    except ValueError as exc:
        raise ValueError("The tag template contains malformed braces.") from exc
    output: list[str] = []
    remaining = limit
    for literal, field, spec, conversion in parts:
        remaining -= len(literal)
        if remaining < 0:
            raise ValueError("The tag template output is too long.")
        output.append(literal)
        if field is None:
            continue
        if field not in TAG_FIELDS or spec or conversion:
            raise ValueError("The tag template uses an unsupported replacement field.")
        if not values.get(field):
            raise ValueError(
                f"{field.replace('_', ' ').capitalize()} is empty for the tag template."
            )
        value = values[field]
        remaining -= sum(map(len, value)) + 2 * (len(value) - 1)
        if remaining < 0:
            raise ValueError("The tag template output is too long.")
        output.append("; ".join(value))
    return "".join(output)
