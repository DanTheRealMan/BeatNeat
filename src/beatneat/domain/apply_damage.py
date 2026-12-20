"""What Apply does with an approved damaged file, from the stored audit alone (0.8.61).

The setting ``approved_damage_handling`` (Settings > Backups and recovery > Writes > When an
approved file is damaged) decides it; ``automation/apply_repairs.py`` plans and runs the repairs.
This module holds the rule both it and Album mode read without touching a file: which fail
findings count (every fail finding except those that only say the audit could not judge the
bytes), which repair fixes each, and the words of a skip.

0.8.63: a finding that is no damage but keeps the format writer from writing the file until a
lossless repair corrects its container counts too (:data:`WRITE_BLOCKING_REPAIRS`). Example: an
M4A whose media-data size still counts the video track a downloader stripped out
(``mp4_media_size_stale``); every audio sample is present, but the MP4 writer refuses a box that
runs past the end of the file. Under "Repair it first" the MP4 container repair corrects the size
before the tags are written; under "Skip it" the file is left out with words that do not call it
damaged.

0.8.63: MPEG Layer II audio under an .mp3 name is no damage
either, but tags under an .mp3 name are written only to Layer III audio. The setting
``approved_layer_ii_handling`` (Settings > Backups and recovery > Writes > When an approved file is
MPEG Layer II under .mp3) leaves such a file out and names the conversion (``leave_out``, the
default), or converts it first (``convert_first``: a lossy re-encode through
``library.mp2_in_mp3``, shown as its own step, kind ``mp2_conversion``), only while MPEG Layer II
under .mp3 is set to Convert to a real MP3 and ffmpeg has libmp3lame. This module holds the
words; ``automation/apply_repairs.py`` reads the file to plan it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

from beatneat.domain.source_damage import (
    AUDIT_INCOMPLETE_FINDING_CODES,
    audit_findings,
    plain_finding_text,
)

REPAIR_FIRST: Final = "repair_first"
SKIP: Final = "skip"
SETTING_PATH: Final = "Settings > Backups and recovery > Writes > When an approved file is damaged"
# 0.8.63: Layer II under an .mp3 name (approved_layer_ii_handling).
LEAVE_OUT: Final = "leave_out"
CONVERT_FIRST: Final = "convert_first"
LAYER_II_SETTING_PATH: Final = (
    "Settings > Backups and recovery > Writes > When an approved file is MPEG Layer II under .mp3"
)
CONTAINER_SETTING_PATH: Final = (
    "Settings > Audio and formats > Formats and conversion > MPEG Layer II under .mp3"
)
LAYER_II_CODE: Final = "extension_content_mismatch"
type RepairKind = Literal[
    "final_frames", "duration_header", "flac_rebuild", "mp4_container", "mp2_conversion"
]
# Each fail finding a repair fixes, and the repair.
FINDING_REPAIRS: Final[Mapping[str, RepairKind]] = {
    "truncated_final_frame": "final_frames",
    "duration_header_wrong": "duration_header",
    "flac_structure_invalid": "flac_rebuild",
    "flac_truncated": "flac_rebuild",
}
# 0.8.63: findings that are no damage (attention) but that the format writer refuses until a
# lossless repair corrects the container, and the repair.
WRITE_BLOCKING_REPAIRS: Final[Mapping[str, RepairKind]] = {
    "mp4_media_size_stale": "mp4_container",
}
# Every finding a repair before Apply fixes.
PLANNED_REPAIRS: Final[Mapping[str, RepairKind]] = {
    **FINDING_REPAIRS,
    **WRITE_BLOCKING_REPAIRS,
}
# The order the repairs run in: the trim first (it ends the stream), then the header. 0.8.63: a
# Layer II conversion is a file's only step (it makes a new stream).
REPAIR_ORDER: Final[tuple[RepairKind, ...]] = (
    "mp2_conversion",
    "final_frames",
    "duration_header",
    "flac_rebuild",
    "mp4_container",
)
# The Tools windows' names of the repairs.
TOOL_NAMES: Final[Mapping[RepairKind, str]] = {
    "final_frames": "Repair final frames",
    "duration_header": "Repair duration header",
    "flac_rebuild": "FLAC repair",
    "mp4_container": "MP4 container repair",
    "mp2_conversion": "MPEG Layer II conversion",
}
# 0.8.63: each step's row label in an Apply confirmation (a conversion is no repair: it is lossy).
STEP_LABELS: Final[Mapping[RepairKind, str]] = {
    "final_frames": "Repair first",
    "duration_header": "Repair first",
    "flac_rebuild": "Repair first",
    "mp4_container": "Repair first",
    "mp2_conversion": "Convert first (lossy)",
}
# 0.8.63: the operation that runs each write-blocking repair on its own.
_BLOCKING_OPERATIONS: Final[Mapping[RepairKind, str]] = {
    "mp4_container": "audio.repair_mp4_container.preview",
}


def fail_codes(findings_document: object) -> tuple[str, ...]:
    """The stored audit's fail findings that count as damage here, in audit order."""

    return tuple(
        dict.fromkeys(
            code
            for code, severity, _summary in audit_findings(findings_document)
            if severity == "fail" and code not in AUDIT_INCOMPLETE_FINDING_CODES
        )
    )


def fail_texts(findings_document: object) -> tuple[str, ...]:
    """The same findings in plain words."""

    return tuple(
        dict.fromkeys(
            plain_finding_text(code, summary)
            for code, severity, summary in audit_findings(findings_document)
            if severity == "fail" and code not in AUDIT_INCOMPLETE_FINDING_CODES
        )
    )


def blocking_codes(findings_document: object) -> tuple[str, ...]:
    """0.8.63: the findings that are no damage but block the writer until a repair, in order."""

    return tuple(
        dict.fromkeys(
            code
            for code, _severity, _summary in audit_findings(findings_document)
            if code in WRITE_BLOCKING_REPAIRS
        )
    )


def blocking_texts(findings_document: object) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            plain_finding_text(code, summary)
            for code, _severity, summary in audit_findings(findings_document)
            if code in WRITE_BLOCKING_REPAIRS
        )
    )


def plan_codes(findings_document: object) -> tuple[str, ...]:
    """The fail findings, then the write-blocking ones: everything a plan answers for."""

    return tuple(
        dict.fromkeys((*fail_codes(findings_document), *blocking_codes(findings_document)))
    )


def plan_texts(findings_document: object) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys((*fail_texts(findings_document), *blocking_texts(findings_document)))
    )


def needs_plan(state: str | None, findings_document: object) -> bool:
    """Whether Apply must repair or skip the file: a failed audit with damage findings, or
    (0.8.63) an audit naming a finding the writer refuses until a repair corrects it."""

    if state == "fail" and fail_codes(findings_document):
        return True
    return state in {"fail", "attention"} and bool(blocking_codes(findings_document))


def damaged(findings_document: object) -> bool:
    """Whether the plan is about damage (fail findings), not only a write-blocking note."""

    return bool(fail_codes(findings_document))


def damage_words(findings_document: object) -> str:
    return " ".join(fail_texts(findings_document)) or "The integrity audit found damage."


def lead_words(findings_document: object) -> str:
    """What the audit found, as a skip reason starts: "Damaged: ..." for damage; for a
    write-blocking finding alone (0.8.63) its words and why the writer refuses it."""

    if damaged(findings_document):
        words = (damage_words(findings_document), *blocking_texts(findings_document))
        return f"Damaged: {' '.join(words)}"
    return (
        f"{' '.join(blocking_texts(findings_document))} The audio is complete, but the MP4 "
        "writer cannot write the file until its container size is corrected."
    )


def _repair_hint(findings_document: object) -> str:
    codes = blocking_codes(findings_document)
    kinds = dict.fromkeys(WRITE_BLOCKING_REPAIRS[code] for code in codes)
    if not kinds or damaged(findings_document):
        return "Repair it from Tools, then apply it again."
    named = " or ".join(f"{TOOL_NAMES[kind]} ({_BLOCKING_OPERATIONS[kind]})" for kind in kinds)
    return f"Correct it with {named}, which keeps every sample and tag, then apply it again."


# 0.8.64: an older audit's finding that today's audit could not check again (unknown).
CHECK_AGAIN_FIRST: Final = "Check again first"


def check_again_reason() -> str:
    """0.8.64: why Apply neither repairs nor writes a file whose finding is from an older version
    of the integrity audit, when today's audit could not check the file again: unknown, whatever
    the finding was and whatever the setting says."""

    return (
        f"{CHECK_AGAIN_FIRST}. An older version of the integrity audit found a problem in this "
        "file, and it could not be checked again just now, so Apply leaves it as it is. Use "
        "Tools > Audio files > Check files again, then apply it again."
    )


def skip_setting_reason(findings_document: object) -> str:
    return (
        f"{lead_words(findings_document)} {SETTING_PATH} is set to Skip it, so Apply leaves the "
        f"file as it is. {_repair_hint(findings_document)}"
    )


def unrepairable_reason(findings_document: object) -> str:
    return (
        f"Damaged: {damage_words(findings_document)} No repair in BeatNeat fixes this, so "
        "Apply leaves the file as it is. Replace it from a known-good copy (the original CD, a "
        "purchase or a backup), then scan it again."
    )


# 0.8.63: why a convert-first Apply does not convert a Layer II file, by cause.
_NOT_CONVERTED: Final[Mapping[str, str]] = {
    "rename_to_mp2": (
        f"{CONTAINER_SETTING_PATH} is set to Rename to .mp2, and Apply converts only when it is "
        "set to Convert to a real MP3"
    ),
    "report": (
        f"{CONTAINER_SETTING_PATH} is set to Report only, and Apply converts only when it is set "
        "to Convert to a real MP3"
    ),
    "no_encoder": (
        "ffmpeg with the MP3 encoder (libmp3lame) was not found (Settings > Audio and formats > "
        "Formats and conversion > ffmpeg)"
    ),
    "no_backup_directory": (
        "a conversion needs a backup folder (Settings > Backups and recovery > Backups and Undo "
        "> Backup directory)"
    ),
}
LAYER_II_WORDS: Final = (
    "The file holds MPEG Layer II audio under an .mp3 name. Its audio is not damaged, but tags "
    "under an .mp3 name are written only to MPEG Layer III audio."
)


def layer_ii_not_converted_reason(cause: str, detail: str | None = None) -> str:
    """0.8.63: why a file of MPEG Layer II audio under an .mp3 name is left out although When an
    approved file is MPEG Layer II under .mp3 is set to Convert it first (``cause``: the MPEG
    Layer II setting's other choice, ``no_encoder``, ``no_backup_directory`` or the conversion
    preview's refusal, then named by ``detail``)."""

    why = _NOT_CONVERTED.get(cause) or (
        f"the conversion cannot be made ({(detail or cause).replace('_', ' ')})"
    )
    return (
        f"{LAYER_II_WORDS} {LAYER_II_SETTING_PATH} is set to Convert it first, but {why}, so "
        "Apply leaves the file out. Convert it yourself with the MPEG Layer II conversion "
        "(library.mp2_in_mp3.preview, then .execute), then apply it again."
    )


def stored_layer_ii(findings_document: object) -> bool:
    """Whether a stored audit says the file is MPEG Layer II audio under an .mp3 name (its
    content-mismatch finding names Layer II)."""

    return any(
        code == LAYER_II_CODE and "MPEG Layer II audio" in summary
        for code, _severity, summary in audit_findings(findings_document)
    )


def layer_ii_hold_reason(
    findings_document: object, *, layer_ii_mode: str, container_mode: str
) -> str | None:
    """0.8.63: Album mode's hold for a Layer II file Apply would leave out, from the stored audit
    and the saved settings alone (None: Apply converts it first, or the audit names no Layer II).
    A missing encoder or backup folder is found by the Apply preview, which reads the file."""

    if not stored_layer_ii(findings_document):
        return None
    if layer_ii_mode == CONVERT_FIRST:
        if container_mode == "convert_to_mp3":
            return None
        return layer_ii_not_converted_reason(container_mode)
    return (
        f"{LAYER_II_WORDS} Convert it to a real MP3 first with the MPEG Layer II conversion "
        f"(library.mp2_in_mp3.preview, then .execute), or set {LAYER_II_SETTING_PATH} to "
        "Convert it first."
    )


def stored_skip_reason(state: str | None, findings_document: object, mode: str) -> str | None:
    """Why Apply would skip the file, judged from the stored audit alone (None: Apply writes it,
    repairing it first when the mode says so). A repair that turns out not to be ready is found
    by the preview, which reads the file."""

    if not needs_plan(state, findings_document):
        return None
    if mode == SKIP:
        return skip_setting_reason(findings_document)
    if any(code not in FINDING_REPAIRS for code in fail_codes(findings_document)):
        return unrepairable_reason(findings_document)
    return None


__all__ = [
    "CHECK_AGAIN_FIRST",
    "CONTAINER_SETTING_PATH",
    "CONVERT_FIRST",
    "FINDING_REPAIRS",
    "LAYER_II_CODE",
    "LAYER_II_SETTING_PATH",
    "LAYER_II_WORDS",
    "LEAVE_OUT",
    "PLANNED_REPAIRS",
    "REPAIR_FIRST",
    "REPAIR_ORDER",
    "SETTING_PATH",
    "SKIP",
    "STEP_LABELS",
    "TOOL_NAMES",
    "WRITE_BLOCKING_REPAIRS",
    "RepairKind",
    "blocking_codes",
    "blocking_texts",
    "check_again_reason",
    "damage_words",
    "damaged",
    "fail_codes",
    "fail_texts",
    "layer_ii_hold_reason",
    "layer_ii_not_converted_reason",
    "lead_words",
    "needs_plan",
    "plan_codes",
    "plan_texts",
    "skip_setting_reason",
    "stored_layer_ii",
    "stored_skip_reason",
    "unrepairable_reason",
]
