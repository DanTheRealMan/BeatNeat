"""Labels for Review's desktop controls. Saved filters use the original keys."""

from collections.abc import Iterable
from typing import Final

from beatneat.application.metadata_comparison import DIFFERENCE_LABELS, DifferenceKind
from beatneat.application.review_facets import describe_facets
from beatneat.messages import Message
from beatneat.ui import review_messages as words

_GROUPS: Final = {
    "queue": words.QUEUE_SAVED,
    "issue": words.QUEUE_ISSUES,
    "change": words.QUEUE_WHAT,
    "evidence": words.DETAIL_HEADING,
}
_FACETS: Final[dict[str, Message]] = {
    "queue:strong": words.QUEUE_STRONG,
    "queue:look": words.QUEUE_LOOK,
    "queue:albums": words.QUEUE_ALBUMS,
    "issue:warning": words.WARNINGS,
    "issue:damaged": words.LIBRARY_DAMAGE_BADGE,
    "issue:outdated": words.LIBRARY_STATE_OLD,
    "issue:copy": words.QUEUE_COPY,
    "issue:low": words.QUEUE_LOW,
    "issue:held": words.QUEUE_HELD,
    "issue:letters": words.LETTERS_FILTER,
    "change:album": words.FIELD_ALBUM,
    "change:title": words.FIELD_TITLE,
    "change:artist": words.FIELD_ARTIST,
    "change:path": words.QUEUE_PATH,
    "change:cover": words.LIBRARY_COVER,
    "change:genre": words.FIELD_GENRE,
    "change:date": words.WHY_DATE,
    "change:composer": words.FIELD_COMPOSER,
    "change:producer": words.FIELD_PRODUCER,
    "change:publisher": words.FIELD_PUBLISHER,
    "change:album_artist": words.FIELD_ALBUM_ARTIST,
    "change:track": words.FIELD_TRACK,
    "change:disc": words.FIELD_DISC,
    "evidence:fingerprint": words.LIBRARY_FINGERPRINT,
    "evidence:store": words.QUEUE_STORE,
    "evidence:length": words.QUEUE_LENGTH,
    "evidence:file": words.QUEUE_TAGS,
    "evidence:lyrics": words.QUEUE_LYRICS,
    "evidence:backup": words.QUEUE_BACKUP,
    "evidence:sequence": words.QUEUE_SEQUENCE,
    "evidence:decisions": words.QUEUE_EARLIER,
}


_DIFFERENCES: Final[dict[DifferenceKind, Message]] = {
    "capitals": words.QUEUE_CAPITALS,
    "spaces": words.QUEUE_SPACES,
    "punctuation_style": words.QUEUE_PUNCTUATION,
    "look_alike": words.QUEUE_LOOKALIKE,
    "invisible": words.QUEUE_INVISIBLE,
    "unicode_form": words.QUEUE_UNICODE,
}


def difference_label(kind: DifferenceKind) -> str:
    message = _DIFFERENCES.get(kind)
    return message() if message else DIFFERENCE_LABELS[kind]


_ROW_LABELS: Final = {
    message.text: message
    for message in (
        *_FACETS.values(),
        words.WHY_ORIGIN_FILE_NAME_NAME,
        words.LIBRARY_FOLDER,
        words.LIBRARY_PATH,
        words.QUEUE_NO_CHANGES,
    )
}


def row_labels(text: str) -> str:
    """Only for the fixed labels of Changes and Evidence, never for tag values."""
    labels = []
    removed = words.RECIPE_PREVIEW_REMOVED
    for label in text.split(" · "):
        if label.startswith(f"{removed.text} (") and label.endswith(")"):
            fields = label[len(removed.text) + 2 : -1].split(", ")
            names = ", ".join(_row_label(name) for name in fields)
            labels.append(f"{removed()} ({names})")
        else:
            labels.append(_row_label(label))
    return " · ".join(labels)


def _row_label(text: str) -> str:
    message = _ROW_LABELS.get(text)
    return message() if message else text


def group_label(key: str, original: str) -> str:
    message = _GROUPS.get(key)
    return message() if message and message.text == original else original


def facet_label(key: str, original: str) -> str:
    """Brand names and any unrecognized labels stay as supplied."""
    message = _FACETS.get(key)
    return message() if message and message.text == original else original


def displayed_facets(keys: Iterable[str]) -> tuple[tuple[str, str], ...]:
    return tuple((key, facet_label(key, label)) for key, label in describe_facets(keys))
