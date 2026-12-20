"""The two ways Kodi 22 picks up a picture saved in an album folder."""

from typing import Final

COVER_GUIDANCE: Final = (
    "Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder."
)
SAVED_GUIDANCE: Final = (
    "For a new picture, choose More > Scan saved folders in Kodi or use Kodi's Update library. "
    "For a replacement, refresh cached covers in Tools > Kodi library."
)
UNDO_GUIDANCE: Final = (
    "Refresh cached covers in Tools > Kodi library after restoring or removing a picture. "
    "Scan the folder in Kodi to show an embedded picture again."
)
