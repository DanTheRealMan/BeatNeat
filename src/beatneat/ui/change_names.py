"""Name just the files in the preview or the receipt, never the whole selection."""

from collections.abc import Iterable
from pathlib import PureWindowsPath

from beatneat.ui import messages_tools_audio as words


def file_names(paths: Iterable[object], *, count: bool = False) -> str:
    files = tuple(dict.fromkeys(str(path) for path in paths if path))
    if not files:
        return ""
    names = ", ".join(PureWindowsPath(path).name for path in files[:5])
    if len(files) > 5:
        names = words.CHANGE_MORE(names=names, n=len(files) - 5)
    return words.CHANGE_FILES(n=len(files), names=names) if count else names


def file_result(text: str, paths: Iterable[object], *, undo: bool = False) -> str:
    names = file_names(paths)
    if not names:
        return text
    return " ".join(filter(None, (text, names + ".", words.CHANGE_UNDO() if undo else "")))
