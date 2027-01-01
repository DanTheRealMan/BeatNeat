"""An error of the operating system as a sentence that says what to do (0.9.12).

``[Errno 2] No such file or directory: 'C:\\\\Music\\\\First.mp3'`` names a code, and its words come
in the system's own language. The person needs the file, the cause and the next step:
``"C:\\Music\\First.mp3" is not there any more. Put it back, then try again.``

:func:`plain_reason` describes an error, :func:`plain_system_errors` a longer text that holds one.
The code alone decides, never the system's words. An unknown code keeps those words. The desktop
shows the same sentences in its own language (``ui/system_error_words``).
"""

from __future__ import annotations

import ast
import errno
import re
from collections.abc import Callable
from enum import StrEnum
from typing import Final

from beatneat.domain.not_in_library import NOT_IN_LIBRARY
from beatneat.domain.transient_errors import TRANSIENT_ERRNOS, TRANSIENT_WINERRORS


class SystemProblem(StrEnum):
    MISSING = "missing"
    MISSING_FILE = "missing_file"
    NO_ACCESS = "no_access"
    FULL = "full"
    AWAY = "away"
    OCCUPIED = "occupied"
    NAME = "name"


SENTENCES: Final[dict[SystemProblem, str]] = {
    SystemProblem.MISSING: "A file or folder is not there any more. Put it back, then try again.",
    SystemProblem.MISSING_FILE: '"{file}" is not there any more. Put it back, then try again.',
    SystemProblem.NO_ACCESS: (
        "Another program uses the file, or BeatNeat may not change it. Close that program or "
        "check the permissions, then try again."
    ),
    SystemProblem.FULL: "The drive is full. Free some space, then try again.",
    SystemProblem.AWAY: (
        "The drive or the network did not answer. Check the connection, then try again."
    ),
    SystemProblem.OCCUPIED: (
        "Another file already has this name. Move it or rename it, then try again."
    ),
    SystemProblem.NAME: (
        "The name is too long, or the drive does not take one of its characters. Choose another "
        "name, then try again."
    ),
}


# The Undo of a conversion whose files another program took. Shared with the desktop's languages.
CONVERTED_FILE_MISSED: Final = (
    '"{file}" was not there any more, so the FLAC may be there under another name.'
)
ORIGINAL_MISSING: Final = (
    'Undo refused. "{file}" is missing. It is the original of "{name}". Put it back there, then '
    "undo again. Nothing changed."
)


def converted_file_missed(file: str) -> str:
    return CONVERTED_FILE_MISSED.replace("{file}", file)


def original_missing(file: str, name: str) -> str:
    return ORIGINAL_MISSING.replace("{name}", name).replace("{file}", file)


_NAMING_A_FILE: Final = tuple(
    re.compile('[^"\\n]+'.join(map(re.escape, re.split(r"\{\w+\}", sentence))))
    for sentence in (ORIGINAL_MISSING, NOT_IN_LIBRARY)
)


def names_a_file(text: object) -> bool:
    """Whether ``text`` is, as a whole, a refusal that names the file a person has to look for."""

    return isinstance(text, str) and any(known.fullmatch(text) for known in _NAMING_A_FILE)


def _numbers(*names: str) -> frozenset[int]:
    found = (getattr(errno, name, None) for name in names)
    return frozenset(number for number in found if isinstance(number, int))


# "Connection refused" and a name the network does not know are the network's answer as well.
_WINDOWS: Final[tuple[tuple[frozenset[int], SystemProblem], ...]] = (
    (frozenset({2, 3}), SystemProblem.MISSING),
    (frozenset({5, 19, 32, 33, 1224}), SystemProblem.NO_ACCESS),
    (frozenset({39, 112}), SystemProblem.FULL),
    (frozenset({80, 183}), SystemProblem.OCCUPIED),
    (frozenset({111, 123, 206}), SystemProblem.NAME),
    (
        TRANSIENT_WINERRORS | {10051, 10053, 10054, 10060, 10061, 10065, 11001, 11002},
        SystemProblem.AWAY,
    ),
)
_POSIX: Final[tuple[tuple[frozenset[int], SystemProblem], ...]] = (
    (_numbers("ENOENT", "ENOTDIR"), SystemProblem.MISSING),
    (_numbers("EACCES", "EPERM", "EBUSY", "EROFS", "ETXTBSY"), SystemProblem.NO_ACCESS),
    (_numbers("ENOSPC", "EDQUOT"), SystemProblem.FULL),
    (_numbers("EEXIST"), SystemProblem.OCCUPIED),
    (_numbers("ENAMETOOLONG"), SystemProblem.NAME),
    (
        TRANSIENT_ERRNOS | _numbers("EIO", "ENXIO", "ENODEV", "ECONNREFUSED") | {11001, 11002},
        SystemProblem.AWAY,
    ),
)
_QUOTED: Final = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
_LETTER: Final = r"(?:[^'\":.<>\n]|(?<=\w)'(?=\w))"
_WITH_FILE: Final = re.compile(
    rf"\[(?P<kind>WinError|Errno) (?P<code>-?\d+)\] ?(?P<words>{_LETTER}*)"
    rf": (?P<file>{_QUOTED})(?: -> {_QUOTED})?\.?"
)
# Without a file, its words go up to the next sentence. Those of Windows can be in any language,
# with capitals inside.
_WITHOUT_FILE: Final = re.compile(
    rf"\[(?:(?P<kind>WinError) (?P<code>-?\d+)\] ?(?P<words>{_LETTER}*)"
    rf"|Errno (?P<number>-?\d+)\] ?(?P<said>{_LETTER}*?)(?= [A-Z]|[.<>\n]|$))\.?"
)
_REQUEST: Final = re.compile(r"<urlopen error ([^<>]*)>")

Say = Callable[[SystemProblem, str], str]


def problem_of(code: int, *, windows: bool) -> SystemProblem | None:
    for codes, problem in _WINDOWS if windows else _POSIX:
        if code in codes:
            return problem
    return None


def say_in_english(problem: SystemProblem, file: str) -> str:
    return SENTENCES[problem].replace("{file}", file)


def plain_system_errors(text: str, say: Say = say_in_english) -> str:
    """``text`` with each error of the system in plain words. Other text stays as it is."""

    if "[WinError " not in text and "[Errno " not in text:
        return text

    def sentence(code: str, windows: bool, words: str, file: str) -> str:
        problem = problem_of(int(code), windows=windows)
        if problem is not None:
            return _said(problem, file, say)
        words = " ".join(words.split()) or "The system gave no reason"
        return f'{words}: "{file}".' if file else f"{words}."

    def with_file(match: re.Match[str]) -> str:
        windows = match["kind"] == "WinError"
        return sentence(match["code"], windows, match["words"], _unquoted(match["file"]))

    def without_file(match: re.Match[str]) -> str:
        if match["kind"]:
            return sentence(match["code"], True, match["words"], "")
        return sentence(match["number"], False, match["said"], "")

    text = _WITH_FILE.sub(with_file, _REQUEST.sub(r"\1", text))
    return _WITHOUT_FILE.sub(without_file, text)


def plain_reason(error: BaseException, say: Say = say_in_english) -> str | None:
    """Why ``error`` happened, when an error of the system caused it, else None."""

    seen: set[int] = set()
    current: BaseException | None = error
    found: OSError | None = None
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError):
            found = current
        current = current.__cause__ or current.__context__
    if found is None:
        return None
    number = getattr(found, "winerror", None)
    windows = isinstance(number, int)
    if not isinstance(number, int):
        number = found.errno
    if not isinstance(number, int):
        return None
    problem = problem_of(number, windows=windows)
    file = str(found.filename) if isinstance(found.filename, str) else ""
    if problem is not None:
        return _said(problem, file, say)
    return plain_system_errors(str(found), say)


def _said(problem: SystemProblem, file: str, say: Say) -> str:
    if problem is SystemProblem.MISSING and file:
        problem = SystemProblem.MISSING_FILE
    return say(problem, file)


def _unquoted(text: str) -> str:
    try:
        value = ast.literal_eval(text)
    except (SyntaxError, ValueError):
        return text[1:-1]
    return value if isinstance(value, str) else text[1:-1]


__all__ = [
    "CONVERTED_FILE_MISSED",
    "ORIGINAL_MISSING",
    "SENTENCES",
    "SystemProblem",
    "plain_reason",
    "plain_system_errors",
    "problem_of",
    "say_in_english",
]
