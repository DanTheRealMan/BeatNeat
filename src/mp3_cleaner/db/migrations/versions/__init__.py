"""Four released migrations import earlier helpers by their original module name."""

import sys
from importlib import import_module

for _revision in (
    "0021_artwork_event_guards",
    "0027_artwork_only_authority",
    "0107_companion_creation",
    "0114_plex_music_nfo",
    "0119_artist_image_transactions",
    "0180_album_cover_file_events",
    "0181_pending_file_recovery",
):
    sys.modules[f"{__name__}.{_revision}"] = import_module(
        f"beatneat.db.migrations.versions.{_revision}"
    )
