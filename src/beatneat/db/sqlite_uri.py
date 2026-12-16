"""SQLite ``file:`` URIs that open local, mapped-drive and network (UNC) paths (0.7.83).

``Path.as_uri()`` is not a SQLite URI for every path. On Windows ``Path("M:/x").resolve()``
turns a mapped network drive into its UNC path (``\\\\nas\\music\\x``), and ``as_uri()`` of a
UNC path names the server as the URI's authority (``file://nas/music/x``). SQLite accepts only an
empty or ``localhost`` authority, so every read-only connection to a database on a share failed
("unable to open database file"): the validation of a compacted copy, a backup and a scheduled
restore all reported a sound file as damaged.

:func:`sqlite_file_uri` keeps the server in the path instead (``file:////server/share/x``, an
empty authority), which SQLite hands to Windows as ``\\\\server\\share\\x``. A drive path becomes
``file:///C:/x`` and a POSIX path ``file:///x``. Every other character outside the unreserved set
is percent-encoded, so ``?``, ``#``, ``%`` and spaces in a folder name cannot end the path early.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
from urllib.parse import quote, urlencode

__all__ = ["sqlite_file_uri"]


def sqlite_file_uri(
    path: str | os.PathLike[str],
    /,
    *,
    windows: bool | None = None,
    **parameters: str,
) -> str:
    """The SQLite URI of ``path`` with the query ``parameters`` (``mode="ro"``, ...).

    ``windows`` chooses the path rules (default: this computer's); a relative path is made
    absolute against the working directory first. Never resolves links or mapped drives, so a
    mapped drive letter stays a drive letter.
    """

    nt = os.name == "nt" if windows is None else windows
    text = os.fspath(path)
    location = _windows_location(text) if nt else _posix_location(text)
    query = urlencode(parameters) if parameters else ""
    return f"file://{location}" + (f"?{query}" if query else "")


def _posix_location(text: str) -> str:
    absolute = posixpath.abspath(text) if os.name != "nt" else posixpath.normpath(text)
    if not absolute.startswith("/"):
        raise ValueError("A SQLite database path must be absolute.")
    # "//x" is the same POSIX folder as "/x"; one slash keeps the authority empty.
    return quote("/" + absolute.lstrip("/"), safe="/")


def _windows_location(text: str) -> str:
    candidate = text.replace("/", "\\")
    if os.name == "nt" and not candidate.startswith("\\\\"):
        candidate = ntpath.abspath(candidate)
    if candidate.startswith("\\\\?\\UNC\\"):
        candidate = "\\\\" + candidate[len("\\\\?\\UNC\\") :]
    elif candidate.startswith("\\\\?\\") or candidate.startswith("\\\\.\\"):
        rest = candidate[4:]
        if not (len(rest) >= 3 and rest[1] == ":" and rest[0].isalpha() and rest[2] == "\\"):
            raise ValueError("A SQLite database path must be a drive or network (UNC) path.")
        candidate = rest
    candidate = ntpath.normpath(candidate)
    drive, tail = ntpath.splitdrive(candidate)
    segments = tail.replace("\\", "/")
    if drive.startswith("\\\\"):
        server_share = drive.lstrip("\\").replace("\\", "/")
        if "/" not in server_share or not server_share.split("/", 1)[1]:
            raise ValueError("A network database path must name a server and a share.")
        # Empty authority, then "//server/share/...": SQLite opens \\server\share\...
        return "//" + quote(server_share + segments, safe="/")
    if len(drive) == 2 and drive[1] == ":" and drive[0].isalpha() and segments.startswith("/"):
        return "/" + drive + quote(segments, safe="/")
    raise ValueError("A SQLite database path must be absolute.")
