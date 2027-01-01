"""The words a duplicate ranking saved in English, in the viewer's language."""

from __future__ import annotations

import re
from collections.abc import Mapping

from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as msg

_CRITERIA = {
    "lossless": msg.DUP_FACTOR_LOSSLESS,
    "bitrate": msg.DUP_FACTOR_BITRATE,
    "integrity": msg.DUP_FACTOR_INTEGRITY,
    "repair": msg.DUP_FACTOR_REPAIR,
    "location": msg.DUP_FACTOR_LOCATION,
    "folder_fit": msg.DUP_FACTOR_FOLDER_FIT,
    "tags": msg.DUP_FACTOR_TAGS,
    "standard_name": msg.DUP_FACTOR_STANDARD_NAME,
    "reach": msg.DUP_FACTOR_REACH,
    "path": msg.DUP_FACTOR_PATH,
    "remaster": msg.DUP_FACTOR_REMASTER,
    "album": msg.DUP_FACTOR_ALBUM,
    "chosen": msg.DUP_FACTOR_CHOSEN,
    "format_class": msg.DUP_FACTOR_FORMAT_CLASS,
    "drm": msg.DUP_FACTOR_DRM,
    "integrity.errors": msg.DUP_FACTOR_INTEGRITY_ERRORS,
    "completeness.truncated": msg.DUP_FACTOR_COMPLETENESS_TRUNCATED,
    "completeness.cut": msg.DUP_FACTOR_COMPLETENESS_CUT,
    "completeness.dropouts": msg.DUP_FACTOR_COMPLETENESS_DROPOUTS,
    "completeness.gaps": msg.DUP_FACTOR_COMPLETENESS_GAPS,
    "authenticity": msg.DUP_FACTOR_AUTHENTICITY,
    "authenticity.source": msg.DUP_FACTOR_AUTHENTICITY_SOURCE,
    "origin": msg.DUP_FACTOR_ORIGIN,
    "origin.source": msg.DUP_FACTOR_ORIGIN_SOURCE,
    "origin.sound": msg.DUP_FACTOR_ORIGIN_SOUND,
    "origin.original": msg.DUP_FACTOR_ORIGIN,
    "resolution.padding": msg.DUP_FACTOR_RESOLUTION_PADDING,
    "resolution.channels": msg.DUP_FACTOR_RESOLUTION_CHANNELS,
    "resolution.depth": msg.DUP_FACTOR_RESOLUTION_DEPTH,
    "resolution.sample_rate": msg.DUP_FACTOR_RESOLUTION_SAMPLE_RATE,
    "bitrate.lossless": msg.DUP_FACTOR_BITRATE_LOSSLESS,
    "encoding.vbr": msg.DUP_FACTOR_ENCODING_VBR,
    "encoding.encoder": msg.DUP_FACTOR_ENCODING_ENCODER,
    "encoding.genuine": msg.DUP_FACTOR_ENCODING_GENUINE,
    "encoding.md5": msg.DUP_FACTOR_ENCODING_MD5,
    "level.quiet": msg.DUP_FACTOR_LEVEL_QUIET,
    "level.clipping": msg.DUP_FACTOR_LEVEL_CLIPPING,
    "level.dynamic_range": msg.DUP_FACTOR_LEVEL_DYNAMIC_RANGE,
    "level.dc_offset": msg.DUP_FACTOR_LEVEL_DC_OFFSET,
    "fingerprint": msg.DUP_FACTOR_FINGERPRINT,
    "completeness": msg.DUP_FACTOR_COMPLETENESS,
    "resolution": msg.DUP_FACTOR_RESOLUTION,
    "encoding": msg.DUP_FACTOR_ENCODING,
    "level": msg.DUP_FACTOR_LEVEL,
    "integrity.playback": msg.DUP_FACTOR_INTEGRITY,
    "integrity.verdict": msg.DUP_FACTOR_INTEGRITY,
    "integrity.repair": msg.DUP_FACTOR_REPAIR,
    "bitrate.lossy": msg.DUP_FACTOR_BITRATE,
}
_FOLDERS = {
    "artist_album": msg.DUP_FOLDER_ARTIST_ALBUM,
    "album": msg.DUP_FOLDER_ALBUM,
    "artist": msg.DUP_FOLDER_ARTIST,
    "neutral": msg.DUP_FOLDER_NEUTRAL,
    "scrambled_ipod_folder": msg.DUP_FOLDER_SCRAMBLED_IPOD_FOLDER,
    "other_album": msg.DUP_FOLDER_OTHER_ALBUM,
    "sync_backup_folder": msg.DUP_FOLDER_SYNC_BACKUP_FOLDER,
}
_VALUES: dict[str, tuple[Message, ...]] = {
    "standard_name": (
        msg.DUP_NAME_0,
        msg.DUP_NAME_1,
        msg.DUP_NAME_2,
        msg.DUP_NAME_3,
        msg.DUP_NAME_4,
    ),
    "integrity": (
        msg.DUP_INTEGRITY_PASS,
        msg.DUP_INTEGRITY_NOT_CHECKED,
        msg.DUP_INTEGRITY_OUTDATED,
        msg.DUP_INTEGRITY_ATTENTION,
        msg.DUP_INTEGRITY_REPAIRABLE,
        msg.DUP_INTEGRITY_FAIL,
        msg.DUP_INTEGRITY_DAMAGED,
    ),
    "location": (msg.DUP_RANK_OTHER_FOLDER,),
    "folder_fit": tuple(_FOLDERS.values()),
    "tags": (msg.DUP_RANK_VERIFIED, msg.DUP_RANK_UNVERIFIED),
    "repair": (msg.DUP_RANK_REPAIR, msg.DUP_RANK_NO_REPAIR),
    "remaster": (msg.DUP_RANK_YES, msg.DUP_RANK_NO),
    "lossless": (msg.DUP_RANK_LOSSLESS, msg.DUP_RANK_LOSSY),
    "origin": (msg.DUP_STEP_ORIGIN,),
}
# What a lossless file was made from (domain ``LossyOrigin.phrase``), saved in English.
_ORIGINS = (
    msg.DUP_ORIGIN_MP3,
    msg.DUP_ORIGIN_MP2,
    msg.DUP_ORIGIN_AAC,
    msg.DUP_ORIGIN_VORBIS,
    msg.DUP_ORIGIN_OPUS,
    msg.DUP_ORIGIN_WMA,
    msg.DUP_ORIGIN_MUSEPACK,
    msg.DUP_ORIGIN_LOSSY,
)


_SOUND_PHRASE = re.compile(r"(sound changed|enhanced) in the Sound workshop(?: \(([^()]+)\))?")


def _shown_sound(found: re.Match[str]) -> str:
    steps = found[2]
    mark = "adds" if found[1] == "enhanced" else "changes"
    return sound_text({"changed": True, "mark": mark, "steps": steps.split(", ") if steps else []})


def origin_text(text: str) -> str:
    """The words "made from an MP3 file", and what the Sound workshop did, in a saved fact, as
    displayed."""

    if not viewing_draft():
        return text
    text = _SOUND_PHRASE.sub(_shown_sound, text)
    if "made from " not in text:
        return text
    for source in _ORIGINS:
        original = msg.DUP_ORIGIN_MADE.text.format(source=source.text)
        if original in text:
            return text.replace(original, msg.DUP_ORIGIN_MADE(source=source()))
    return text


def sound_text(sound: Mapping[str, object]) -> str:
    """What the Sound workshop did to a copy's sound, in words ("" when nothing)."""

    if not sound.get("changed"):
        return ""
    named = sound.get("steps")
    steps = ", ".join(map(str, named)) if isinstance(named, list) else ""
    if sound.get("mark") == "adds":
        return msg.DUP_SOUND_ENHANCED(steps=steps) if steps else msg.DUP_SOUND_ENHANCED_PLAIN()
    return msg.DUP_SOUND_CHANGED(steps=steps) if steps else msg.DUP_SOUND_CHANGED_PLAIN()


def _origin_value(text: str) -> str:
    """The same phrase as a table value, with its first letter in upper case."""

    shown = origin_text(text[0].lower() + text[1:])
    return shown[0].upper() + shown[1:]


def step_value(step: Mapping[str, object], value: object) -> str:
    """A saved value of the ranking's steps; one that is not known stays as it was saved."""

    if not value:
        return msg.DUP_PROOF_UNMEASURED()
    original = str(value)
    step_id = str(step.get("id"))
    if step_id == "path":
        count, _, unit = original.partition(" ")
        if unit == "characters" and count.isascii() and count.isdecimal() and len(count) <= 8:
            return msg.DUP_RANK_CHARACTER(n=int(count))
    if original.startswith("Made from ") or "in the Sound workshop" in original:
        return _origin_value(original)
    return next((word() for word in _VALUES.get(step_id, ()) if word.text == original), original)


def ranking_sentence(original: str) -> str:
    """Accept complete built-in sentences only. A saved explanation can name files."""
    if not viewing_draft():
        return original
    if original == msg.DUP_RANK_FOLDER_REASON.text:
        return msg.DUP_RANK_FOLDER_REASON()
    for form in (msg.DUP_RANK_CRITERION, msg.DUP_RANK_TIED):
        for word in _CRITERIA.values():
            if original == form.text.format(label=word.text):
                return form(label=word())
    if original.startswith("The copies' audio and location rank equal"):
        for kept in _FOLDERS.values():
            for other in _FOLDERS.values():
                if original == msg.DUP_RANK_FOLDERS.text.format(kept=kept.text, other=other.text):
                    return msg.DUP_RANK_FOLDERS(kept=kept(), other=other())
    return original
