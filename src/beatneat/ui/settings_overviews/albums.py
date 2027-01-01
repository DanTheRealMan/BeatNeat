"""Release ranking, automatic verification and Plex filing are separate decisions."""

from __future__ import annotations

from typing import TYPE_CHECKING

from beatneat.config import UserSettings
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews.row import Row

if TYPE_CHECKING:
    from beatneat.automation.album_overview import Song


def explain(song: Song) -> str:
    from beatneat.ui.why_verdict import display_verdict

    current = msg.SONG_NOW(album=song.current or "—", credit=song.current_credit or "—")
    if not song.album:
        return current + "\n\n" + msg.SONG_UNKNOWN()
    why = {
        "leading": msg.SONG_LEADING,
        "approved": msg.SONG_APPROVED,
        "original": msg.SONG_ORIGINAL,
    }[song.reason]
    evidence = ""
    if song.evidence is not None:
        evidence = " ".join("".join(part.text for part in display_verdict(song.evidence)).split())
    action = {
        "approval": msg.SONG_APPROVAL,
        "compilation": msg.SONG_COMPILATION,
        "verify": msg.SONG_VERIFY,
        "earlier": msg.SONG_EARLIER,
        "same": msg.SONG_SAME,
        "change": msg.SONG_CHANGE,
        "review": msg.SONG_REVIEW,
    }[song.outcome]
    filing = {None: msg.SONG_UNSURE, True: msg.SONG_FLAG, False: msg.SONG_KEEP}[song.flag]
    return "\n\n".join(
        (
            current,
            " ".join(
                (msg.SONG_WINNER(album=song.album, credit=song.credit or "—"), why(), evidence)
            ).strip(),
            action(),
            filing(),
        )
    )


def rows(s: UserSettings) -> tuple[Row, ...]:
    return (
        Row(
            "original_album_policy",
            msg.EDITION_FIRST()
            if s.original_album_policy == "earliest_release"
            else msg.ALBUM_FIRST(),
        ),
        Row(
            "album_choice_va_original_later_album",
            msg.OVERVIEW_LATER()
            if s.album_choice_va_original_later_album == "first_artist_album"
            else msg.ORIGINAL(),
        ),
        Row(
            "full_auto_verify_va_originals",
            msg.VERIFY() if s.full_auto_verify_va_originals else msg.OVERVIEW_EXACT(),
        ),
        Row(
            "full_auto_hold_compilation_albums",
            msg.HOLD() if s.full_auto_hold_compilation_albums else msg.ALLOW(),
        ),
        Row(
            "plex_check_va_originals_correct",
            msg.VA_OK() if s.plex_check_va_originals_correct else msg.VA_REVIEW(),
        ),
        Row(
            "plex_various_artists_tag_authority",
            msg.VA_ENFORCE()
            if s.plex_various_artists_tag_authority == "enforce"
            else msg.VA_TRACK(),
            True,
        ),
        Row(
            "plex_various_artists_split_repair_scope",
            msg.VA_DECIDED()
            if s.plex_various_artists_split_repair_scope == "decided_only"
            else msg.VA_ALL(),
            True,
        ),
    )
