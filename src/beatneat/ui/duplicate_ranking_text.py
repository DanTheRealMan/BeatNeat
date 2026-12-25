"""Display the saved duplicate ranking without changing its decisions or supplied data."""

from __future__ import annotations

from collections.abc import Mapping

from beatneat.messages import Message, viewing_draft
from beatneat.ui import review_messages as msg

_STEPS = {
    "drm": msg.DUP_STEP_DRM,
    "lossless": msg.DUP_STEP_LOSSLESS,
    "integrity": msg.DUP_STEP_INTEGRITY,
    "completeness": msg.DUP_STEP_COMPLETENESS,
    "authenticity": msg.DUP_STEP_AUTHENTICITY,
    "origin": msg.DUP_STEP_ORIGIN,
    "resolution": msg.DUP_STEP_RESOLUTION,
    "bitrate": msg.DUP_STEP_BITRATE,
    "encoding": msg.DUP_STEP_ENCODING,
    "level": msg.DUP_STEP_LEVEL,
    "fingerprint": msg.DUP_STEP_FINGERPRINT,
    "repair": msg.DUP_STEP_REPAIR,
    "remaster": msg.DUP_STEP_REMASTER,
    "location": msg.DUP_STEP_LOCATION,
    "folder_fit": msg.DUP_STEP_FOLDER_FIT,
    "tags": msg.DUP_STEP_TAGS,
    "standard_name": msg.DUP_STEP_STANDARD_NAME,
    "reach": msg.DUP_STEP_REACH,
    "path": msg.DUP_STEP_PATH,
    "integrity.repair": msg.DUP_STEP_REPAIR,
}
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
_RULES = {
    rule.text: rule for rule in (msg.DUP_RANK_TOGETHER, msg.DUP_RANK_DECIDED, msg.DUP_RANK_BOTH)
}


def policy_text(text: str) -> str:
    rule = _RULES.get(text)
    return rule() if rule else text


def step_label(step: Mapping[str, object]) -> str:
    original = str(step.get("label") or "")
    label = _STEPS.get(str(step.get("id")))
    return label() if label and original == label.text else original


def origin_text(text: str) -> str:
    """The words "made from an MP3 file" in a saved fact, as displayed."""

    if "made from " not in text or not viewing_draft():
        return text
    for source in _ORIGINS:
        original = msg.DUP_ORIGIN_MADE.text.format(source=source.text)
        if original in text:
            return text.replace(original, msg.DUP_ORIGIN_MADE(source=source()))
    return text


def _origin_value(text: str) -> str:
    """The same phrase as a table value, with its first letter in upper case."""

    shown = origin_text(text[0].lower() + text[1:])
    return shown[0].upper() + shown[1:]


def step_value(step: Mapping[str, object], value: object) -> str:
    if not value:
        return msg.DUP_PROOF_UNMEASURED()
    original = str(value)
    step_id = str(step.get("id"))
    if step_id == "path":
        count, _, unit = original.partition(" ")
        if unit == "characters" and count.isascii() and count.isdecimal() and len(count) <= 8:
            return msg.DUP_RANK_CHARACTER(n=int(count))
    if original.startswith("Made from "):
        return _origin_value(original)
    return next((word() for word in _VALUES.get(step_id, ()) if word.text == original), original)


def decision_fact(stage: str, original: str) -> str:
    wording = _CRITERIA.get(stage)
    return wording() if wording and wording.text == original else original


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
