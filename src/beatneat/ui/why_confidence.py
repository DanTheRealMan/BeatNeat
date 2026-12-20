"""Display the explanation chosen for each field without repeating confidence rules."""

from __future__ import annotations

from beatneat.domain.why import WhyConfidence, WhyDocument
from beatneat.messages import display_number
from beatneat.ui import review_messages as words

_KINDS = {
    "file": words.WHY_PROOF_KIND_FILE,
    "fingerprint": words.WHY_PROOF_KIND_FINGERPRINT,
    "musicbrainz": words.WHY_PROOF_KIND_MUSICBRAINZ,
    "discogs": words.WHY_PROOF_KIND_DISCOGS,
    "store": words.WHY_PROOF_KIND_STORE,
    "wikidata": words.WHY_PROOF_KIND_WIKIDATA,
    "length": words.WHY_PROOF_KIND_LENGTH,
    "lyrics": words.WHY_PROOF_KIND_LYRICS,
    "archive": words.WHY_PROOF_KIND_ARCHIVE,
    "backup": words.WHY_PROOF_KIND_BACKUP,
    "sequence": words.WHY_PROOF_KIND_SEQUENCE,
    "decisions": words.WHY_PROOF_KIND_DECISIONS,
}
_FIELDS = {
    "song": words.WHY_PROOF_SONG,
    "album": words.WHY_PROOF_ALBUM,
    "date": words.WHY_PROOF_DATE,
}
_RESULTS = {
    "confident": words.WHY_PROOF_CONFIDENT,
    "none": words.WHY_PROOF_NONE,
    "one": words.WHY_PROOF_ONE,
    "album": words.WHY_PROOF_NEEDS_ALBUM,
    "song": words.WHY_PROOF_NEEDS_SONG,
}


def _list(kinds: tuple[str, ...]) -> str:
    items = [_KINDS[kind]() for kind in kinds]
    if len(items) == 1:
        return items[0]
    return words.WHY_PROOF_AND(items=", ".join(items[:-1]), last=items[-1])


def _sentence(line: WhyConfidence) -> str:
    if line.name not in _FIELDS or any(
        kind not in _KINDS for kind in (*line.supports, *line.contradicts)
    ):
        return line.text
    if line.reason == "below":
        result = words.WHY_PROOF_BELOW(threshold=display_number(line.threshold))
    elif line.reason in _RESULTS:
        result = _RESULTS[line.reason]()
    else:
        return line.text
    if line.before is not None:
        result = words.WHY_PROOF_BEFORE(result=result, percent=display_number(line.before))
    rendered = words.WHY_PROOF_LINE(
        name=_FIELDS[line.name](),
        percent=display_number(line.percent),
        support=(
            words.WHY_PROOF_SUPPORTED(evidence=_list(line.supports))
            if line.supports
            else words.WHY_PROOF_UNSUPPORTED()
        ),
        result=result,
    )
    if line.contradicts:
        rendered += " " + words.WHY_PROOF_AGAINST(evidence=_list(line.contradicts))
    return rendered


def display_confidence(document: WhyDocument) -> tuple[str, ...]:
    lines = document.confidence_details
    if len(lines) != len(document.confidence):
        return document.confidence
    return tuple(
        _sentence(line) if line.text == original else original
        for line, original in zip(lines, document.confidence, strict=True)
    )
