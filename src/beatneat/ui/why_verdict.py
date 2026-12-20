"""Display a recorded verdict as whole sentences with named, reorderable music values."""

from __future__ import annotations

from string import Formatter

from beatneat.application.why_builder import display_date
from beatneat.domain.why import WhyDocument, WhySegment
from beatneat.ui import review_messages as words
from beatneat.ui.why_dates import release_date

_SENTENCES = {
    "manual": words.WHY_VERDICT_MANUAL,
    "manual_album": words.WHY_VERDICT_MANUAL_ALBUM,
    "fingerprint": words.WHY_VERDICT_FINGERPRINT,
    "fingerprint_tags": words.WHY_VERDICT_FINGERPRINT_TAGS,
    "length_fingerprint": words.WHY_VERDICT_LENGTH_FINGERPRINT,
    "tags_folder": words.WHY_VERDICT_TAGS_FOLDER,
    "independent": words.WHY_VERDICT_INDEPENDENT,
    "song": words.WHY_VERDICT_SONG,
    "filename": words.WHY_VERDICT_FILENAME,
    "filename_length": words.WHY_VERDICT_FILENAME_LENGTH,
    "written": words.WHY_VERDICT_WRITTEN,
    "written_album": words.WHY_VERDICT_WRITTEN_ALBUM,
    "approved": words.WHY_VERDICT_APPROVED,
    "approved_album": words.WHY_VERDICT_APPROVED_ALBUM,
    "catalogs_album_length": words.WHY_VERDICT_CATALOGS_ALBUM_LENGTH,
    "catalogs_album": words.WHY_VERDICT_CATALOGS_ALBUM,
    "catalogs_length": words.WHY_VERDICT_CATALOGS_LENGTH,
    "catalogs": words.WHY_VERDICT_CATALOGS,
    "catalogs_default_album_length": words.WHY_VERDICT_CATALOGS_DEFAULT_ALBUM_LENGTH,
    "catalogs_default_album": words.WHY_VERDICT_CATALOGS_DEFAULT_ALBUM,
    "catalogs_default_length": words.WHY_VERDICT_CATALOGS_DEFAULT_LENGTH,
    "catalogs_default": words.WHY_VERDICT_CATALOGS_DEFAULT,
    "discogs": words.WHY_VERDICT_DISCOGS,
    "discogs_album": words.WHY_VERDICT_DISCOGS_ALBUM,
    "discogs_album_dated": words.WHY_VERDICT_DISCOGS_ALBUM_DATED,
    "web": words.WHY_VERDICT_WEB,
    "web_dated": words.WHY_VERDICT_WEB_DATED,
    "musicbrainz": words.WHY_VERDICT_MUSICBRAINZ,
    "musicbrainz_dated": words.WHY_VERDICT_MUSICBRAINZ_DATED,
    "single": words.WHY_VERDICT_SINGLE,
    "single_dated": words.WHY_VERDICT_SINGLE_DATED,
    "release": words.WHY_VERDICT_RELEASE,
    "release_dated": words.WHY_VERDICT_RELEASE_DATED,
    "album": words.WHY_VERDICT_ALBUM,
    "album_dated": words.WHY_VERDICT_ALBUM_DATED,
}


def display_verdict(document: WhyDocument) -> tuple[WhySegment, ...]:
    """Keep all original segments if a sentence is unknown, stale or untranslated."""
    wording = document.wording
    if not wording or not wording.sentences:
        return document.verdict
    values = dict(document.facts)
    if "title" in values:
        values["title"] = f"“{values['title']}”"
    if wording.catalogs:
        values["catalogs"] = wording.catalogs
    when = values.get("date")
    if when:
        values["date"] = display_date(when) or ""
    english = []
    forms = []
    for key in wording.sentences:
        message = _SENTENCES.get(key)
        if message is None or not values.keys() >= message.fields.keys():
            return document.verdict
        english.append(message.text.format_map(values))
        # Read the validated order first. Never parse a title or an artist as a format string.
        form = message(**{name: "{" + name + "}" for name in message.fields})
        if form == message.text:
            return document.verdict
        forms.append(form)
    if " ".join(english) != document.verdict_text:
        return document.verdict
    if when:
        values["date"] = release_date(when)
    segments = []
    for text, field, _, _ in Formatter().parse(" ".join(forms)):
        if text:
            segments.append(WhySegment(text))
        if field:
            segments.append(WhySegment(values[field], bold=field in {"title", "album", "date"}))
    return tuple(segments)
