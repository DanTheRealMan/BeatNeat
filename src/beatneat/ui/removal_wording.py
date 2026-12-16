"""Where a confirmed removal moves files, in the words the Duplicates and Albums texts use.

Local files go where **Where removed local files go** (``local_removal_destination``) says: the
BeatNeat recovery folder by default, or the Windows Recycle Bin. Network files always go to
the recovery folder (``application/duplicate_recycle.removal_destination``). The texts follow
the saved setting instead of naming the Recycle Bin for every local file.
"""

from __future__ import annotations

from typing import Final

RECOVERY: Final = "the BeatNeat recovery folder"
RECYCLE_BIN: Final = "the Windows Recycle Bin"


def uses_recycle_bin(destination: str) -> bool:
    return destination == "windows_recycle_bin"


def local_removal_place(destination: str) -> str:
    """Where a removed local file goes: "the BeatNeat recovery folder" by default."""

    return RECYCLE_BIN if uses_recycle_bin(destination) else RECOVERY


def removal_places(destination: str) -> str:
    """Where removed files go, local and network: "to the BeatNeat recovery folder" or "to
    the Windows Recycle Bin, or to the BeatNeat recovery folder for network files"."""

    if uses_recycle_bin(destination):
        return f"to {RECYCLE_BIN}, or to {RECOVERY} for network files"
    return f"to {RECOVERY}"


def duplicate_safety_text(destination: str) -> str:
    """The note under the fingerprint look-alikes tool's actions."""

    return (
        "Verify bytes or play a copy to compare the fingerprint matches. Confirmed moves go "
        f"{removal_places(destination)}. Open Activity > Duplicates to find each removal batch "
        "and its restore options."
    )


def albums_removal_tooltip(destination: str) -> str:
    """The Albums view's Remove files… tooltip."""

    return (
        f"Move the selected albums' files {removal_places(destination)}, after one "
        "confirmation. Nothing is deleted permanently."
    )


__all__ = [
    "RECOVERY",
    "RECYCLE_BIN",
    "albums_removal_tooltip",
    "duplicate_safety_text",
    "local_removal_place",
    "removal_places",
    "uses_recycle_bin",
]
