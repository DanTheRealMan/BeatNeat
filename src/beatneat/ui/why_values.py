"""Present structured step details and confidence labels without interpreting user text."""

from __future__ import annotations

from dataclasses import replace

from beatneat.application.why_builder import display_date
from beatneat.domain.plugin_provider import is_plugin_provider
from beatneat.domain.why import WhyDocument, WhyMeter, WhyStep, WhyWording
from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.why_dates import release_date
from beatneat.ui.why_evidence import display_edition

_METER_WORDS = {
    message.text: message
    for message in (
        words.CONFIDENT,
        words.NEEDS_REVIEW,
        words.WHY_METER_PROVIDED,
        words.WHY_METER_YOU,
        words.WHY_METER_SUPPLIED,
        words.WHY_METER_FIELDS,
        words.WHY_METER_RECORDED,
        words.WHY_METER_CERTAIN,
        words.WHY_METER_LIKELY,
        words.WHY_METER_WEAK,
        words.WHY_METER_COPY,
        words.WHY_METER_FOLLOWS,
        words.WHY_METER_SAME,
        words.WHY_METER_CATALOGS,
        words.WHY_METER_NO_RECORDING,
        words.WHY_METER_DISCOGS,
        words.WHY_METER_WEB,
        words.WHY_METER_STRUCTURED,
        words.WHY_METER_UNSETTLED,
        words.WHY_METER_MISSING,
        words.WHY_METER_AGREE,
        words.WHY_METER_MUSICBRAINZ,
        words.WHY_METER_CHECK,
        words.WHY_METER_WEAK_RELEASE,
    )
}


def _meter_part(text: str) -> str:
    message = _METER_WORDS.get(text)
    return message() if message else text


def display_meter(meter: WhyMeter, wording: WhyWording) -> WhyMeter:
    word = _meter_part(meter.word)
    value = _meter_part(meter.value)
    if meter.label == words.WHY_METER_PROVIDED.text and wording.supplied:
        word = words.WHY_METER_SUPPLIED_WHEN(date=release_date(wording.supplied.isoformat()))
    if meter.label == words.WHY_METER_FIELDS.text:
        value = display_number(wording.fields)
        if wording.cleared:
            word = words.WHY_METER_CLEARED(count=display_number(wording.cleared))
    return replace(meter, label=_meter_part(meter.label), value=value, word=word)


def _position(data: WhyWording) -> str:
    parts = []
    if data.disc and data.discs and data.discs > 1:
        parts.append(words.WHY_STEP_DISC_TOTAL(number=str(data.disc), total=str(data.discs)))
    elif data.disc and data.disc > 1:
        parts.append(words.WHY_STEP_DISC(number=str(data.disc)))
    if data.track:
        if data.tracks:
            both = words.WHY_STEP_ON_DISC_TOTAL if parts else words.WHY_STEP_POSITION_TOTAL
            parts.append(both(number=str(data.track), total=str(data.tracks)))
        else:
            one = words.WHY_STEP_ON_DISC if parts else words.WHY_STEP_POSITION
            parts.append(one(number=str(data.track)))
    return " · ".join(parts)


def display_values(step: WhyStep, document: WhyDocument) -> WhyStep:
    data = document.wording
    if data is None or (step.detail_is_path and step.field != "source"):
        return step
    value, detail = step.value, step.detail
    if step.field == "source" and step.decided_by.id == "base.manual.values":
        value = words.WHY_ORIGIN_REVIEWER_NAME()
        if data.supplied:
            value += " · " + release_date(data.supplied.isoformat())
    elif step.field == "source" and step.decided_by.id == "base.written_twin.values":
        value = (
            words.WHY_STEP_TWIN_WRITTEN(date=release_date(data.written))
            if data.written
            else words.WHY_STEP_TWIN()
        )
    elif step.field == "track":
        value = _position(data) or value
    elif step.field == "album" and detail:
        edition = data.edition
        if edition and not is_plugin_provider(document.provider):
            edition = display_edition(edition)
        detail = " · ".join(part for part in (_position(data), edition) if part) or detail
    elif step.field == "names" and step.detail == words.FIELD_ALBUM_ARTIST.text:
        detail = words.FIELD_ALBUM_ARTIST()
    elif step.field == "date":
        for raw in (document.facts.get("date"), data.file_date):
            if raw and step.value == display_date(raw):
                value = release_date(raw)
                break
        if step.detail == words.WHY_STEP_FINER.text:
            detail = words.WHY_STEP_FINER()
        elif data.file_date and step.detail == words.WHY_STEP_FILE_DATE.text.format(
            date=data.file_date
        ):
            detail = words.WHY_STEP_FILE_DATE(date=data.file_date)
    return replace(step, value=value, detail=detail)
