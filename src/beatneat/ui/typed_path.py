"""A path that a person typed or chose, on this computer or on the Windows PC that serves it."""

from __future__ import annotations

from pathlib import PurePath, PureWindowsPath


def typed_path(text: str) -> PurePath | None:
    """The whole path this names, from its drive, server or root on. None: only a part of one."""

    text = text.strip()
    for path in (PurePath(text), PureWindowsPath(text)):
        if text and path.is_absolute():
            return path
    return None
