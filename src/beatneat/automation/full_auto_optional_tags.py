"""Bind optional Apply settings and report the existing Full Auto backup policy once."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from beatneat.application.backup_policy import tag_backup_note
from beatneat.config import UserSettings
from beatneat.domain.song_artists import ID3V24_NAME, ID3V24_NOTE


def full_auto_tag_notes(
    settings: UserSettings,
    preview: dict[str, Any],
    write_refusals: Sequence[Mapping[str, object]],
) -> dict[str, str]:
    """Count each possible tag write once. Cue sheets hold moves only, not tag writes."""

    notes: dict[str, str] = {}
    bound = preview["settings"]
    if getattr(settings, "fill_missing_disc_titles", False):
        bound["fill_missing_disc_titles"] = True
        notes["disc_titles_note"] = (
            "Full Auto can fill missing disc titles from approved MusicBrainz releases "
            "only when writing other tag changes. When the album or disc changes, the old "
            "disc title is cleared even if no new title is known."
        )
    if getattr(settings, "fill_missing_sort_names", False):
        bound["fill_missing_sort_names"] = True
        notes["sort_names_note"] = (
            "Full Auto fills empty artist and album artist sort names only when the approved "
            "MusicBrainz release has a matching artist ID for that credit. When an artist "
            "changes, their old sort name is cleared even if no new one is known."
        )
    if getattr(settings, "fill_missing_song_artists", False):
        bound["fill_missing_song_artists"] = True
        notes["song_artists_note"] = (
            "When writing other tags, Full Auto can add the separate artists of an approved "
            "song credit. If the credit changes, a list matching the previous names and IDs "
            "can be replaced or removed. The original file is kept in either case. "
            "Other existing artist lists stay as they are."
        )
        if settings.song_artists_id3v24:
            bound["song_artists_id3v24"] = True
            notes["tag_version_note"] = (
                "When Full Auto adds this list to an MP3 with an ID3v2.3 tag, it changes the tag "
                f"to {ID3V24_NAME} and keeps the original file for Undo. {ID3V24_NOTE}"
            )
    if notes:
        bound["backup_strategy"] = settings.backup_strategy
        held = {row["path"] for row in write_refusals}
        for key in ("media_server_review_holds", "playlist_review_holds"):
            held.update(row["path"] for row in preview.get(key, ()))
        notes["backup_note"] = tag_backup_note(
            sum(row["size_bytes"] for row in preview["sources"] if row["path"] not in held),
            Path(settings.backup_directory or ""),
            retained=settings.backup_strategy == "full_file",
        )
        if "song_artists_note" in notes and settings.backup_strategy == "database_history":
            notes["backup_note"] = (
                "With your backup setting, additions alone cannot be undone. "
                "If Full Auto replaces or removes a list of artists, it keeps the original "
                "file for Undo."
                + (
                    f" It also keeps it when the tag changes to {ID3V24_NAME}."
                    if "tag_version_note" in notes
                    else ""
                )
            )
    return notes
