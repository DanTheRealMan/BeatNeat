"""Fixed captions for Tools artwork adapters. User and provider values never pass here."""

from beatneat.ui import review_messages as words

_WRITE = {
    message.text: message
    for message in (
        words.COVERS_WRITE_INFO,
        words.FIELD_ALBUM,
        words.TRACK,
        words.COVERS_WRITE_CURRENT,
        words.COVERS_WRITE_RESULT,
        words.TOOL_ADAPTER_WHY,
        words.COVERS_WRITE_WRITE_BUTTON,
        words.TOOL_RUN_UNDO_BUTTON,
        words.LIBRARY_SHOW,
        words.HOME_ALL,
        words.COVERS_WRITE_GETS,
        words.TOOLS_BADGE_UP_TO_DATE,
        words.COVERS_WRITE_CHOICE,
        words.COVERS_WRITE_KEPT,
        words.COVERS_WRITE_ORIGINAL,
        words.COVERS_WRITE_ORIGINAL_TIP,
        words.COVERS_WRITE_ALL,
        words.COVERS_WRITE_ALL_TIP,
        words.COVERS_WRITE_POSTER,
        words.COVERS_WRITE_POSTER_TIP,
        words.COVERS_WRITE_INCLUDE,
        words.COVERS_WRITE_INCLUDE_TIP,
        words.COVERS_WRITE_PATH,
        words.COVERS_WRITE_PATH_HINT,
    )
}


_FOLDER = {
    message.text: message
    for message in (
        words.FOLDER_ART_DESCRIPTION,
        words.FOLDER_ART_FOLDER,
        words.FOLDER_ART_COMPARISON,
        words.FOLDER_ART_STATE,
        words.FOLDER_ART_ROOTS,
        words.FOLDER_ART_SCOPE,
        words.FOLDER_ART_RECURSIVE,
        words.FOLDER_ART_ONE,
        words.FOLDER_ART_WAITING,
        words.FOLDER_ART_CAN_MOVE,
        words.FOLDER_ART_MOVE,
        words.FOLDER_ART_MOVE_TIP,
        words.FOLDER_ART_MOVE_MANY,
        words.FOLDER_ART_MOVE_MANY_TIP,
        words.FOLDER_ART_REPAIR,
        words.FOLDER_ART_REPAIR_TIP,
        words.FOLDER_ART_REPAIR_MANY,
        words.FOLDER_ART_REPAIR_MANY_TIP,
        words.HOME_ALL,
        words.STATE_APPROVED,
        words.TOOLS_BADGE_UP_TO_DATE,
    )
}


def cover_text(key: str, original: str) -> str:
    message = (_FOLDER if key == "folder_art" else _WRITE).get(original)
    return message() if message else original
