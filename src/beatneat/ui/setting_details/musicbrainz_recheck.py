"""Explanation of Check matched tracks against MusicBrainz's row (0.8.61).

Settings > Identification and research > Research (advanced): how old a track's MusicBrainz
match must be before the on-request check compares it with MusicBrainz again
(``musicbrainz_recheck_age``; ``automation/musicbrainz_recheck_runs.py``).
"""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice

DETAILS: dict[str, SettingDetails] = {
    "musicbrainz_recheck_age": SettingDetails(
        decides=(
            "Which matched tracks Check matched tracks against MusicBrainz looks at "
            "(Tools > Songs and albums > Research > Check your matches again, or its automation "
            "run): only tracks "
            "whose MusicBrainz match is at least this old. A match counts from its approval in "
            "Review, or from its last check when that is newer, so a track checked recently "
            "waits before it is checked again. The check reads each recording from MusicBrainz "
            "as it is today and sends what changed (title, artist, album or release date) to "
            "Review as a normal proposal."
        ),
        options=(
            choice(
                "every_match",
                "Every match",
                "Every matched track is checked, however recently it was matched or checked.",
            ),
            choice(
                "30_days",
                "Older than 30 days",
                "Only matches made or checked more than 30 days ago.",
            ),
            choice(
                "90_days",
                "Older than 90 days · Recommended",
                "Only matches made or checked more than 90 days ago.",
            ),
            choice(
                "180_days",
                "Older than 180 days",
                "Only matches made or checked more than 180 days ago.",
            ),
            choice(
                "365_days",
                "Older than a year",
                "Only matches made or checked more than 365 days ago.",
            ),
        ),
        default=(
            "Older than 90 days: MusicBrainz's editors correct titles, credits and dates "
            "continually, but a match made last week has rarely changed, and every check costs "
            "one MusicBrainz request (one per second on musicbrainz.org)."
        ),
        example=(
            "A track was approved in March as “Dont Stop” from 1977. In August MusicBrainz "
            "corrects the title to “Don't Stop” and the release date to 1977-02-04. A check in "
            "September (the match is older than 90 days) proposes both in Review; a check in "
            "April would have skipped the track, and the check after the September one waits "
            "until December."
        ),
        interactions=(
            "Requests go to the MusicBrainz mirror when MusicBrainz mirror is set (at "
            "MusicBrainz mirror requests per second, with MusicBrainz mirror: when it is "
            "down), else to musicbrainz.org at MusicBrainz requests per second, never faster "
            "than one per second. Network privacy must allow online requests and MusicBrainz "
            "must be on. A running check keeps the tracks it chose when it started: a change "
            "of this setting applies to the next check."
        ),
        when_to_change=(
            "Choose Every match once, to bring a whole Library up to date with MusicBrainz; "
            "choose a longer age for a large Library on musicbrainz.org, where each track costs "
            "a second."
        ),
        safety=(
            "The check never writes a file: each difference waits in Review, and nothing "
            "changes until you approve and apply it, with its own preview and backup. Undo needs "
            "the backup, which BeatNeat keeps by default. A track with no difference gets no "
            "proposal, and a track without MusicBrainz's data of its match gets none either (its "
            "check records the data for the next one). A field you changed yourself (in Review "
            "or with the tag editor), and a track already waiting in Review, are never proposed "
            "over; a change you rejected is not offered again until MusicBrainz changes it "
            "again. Each check time is kept with the match, "
            "and no cache prune removes it (neither pruning the cache nor the prune after a "
            "shorter Cache retention), so pruning the cache does not make every match due "
            "again or bring back a rejected change."
        ),
    ),
}
