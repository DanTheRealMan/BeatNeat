"""Next steps shared by the quick and full audio checks."""

from collections.abc import Sequence

from beatneat.ui import review_messages as words

_REPAIR_NOTES = {
    "flac_rebuild": words.SOUND_REPAIR_FLAC,
    "duration_header": words.SOUND_REPAIR_LENGTH,
    "mp4_container": words.SOUND_REPAIR_MP4,
    "final_frames": words.SOUND_REPAIR_END,
}


def repair_note(kinds: Sequence[str]) -> str:
    return " ".join(_REPAIR_NOTES.get(kind, words.CHECK_UNKNOWN)() for kind in kinds)
