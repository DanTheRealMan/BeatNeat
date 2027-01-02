"""Informationals for Trim song starts and ends."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, level

_SAFETY = (
    "Looking for silence only reads files. A cut needs its own preview and confirmation, and "
    "keeps a backup of the original for Undo. Full Auto never trims."
)

DETAILS = {
    "audio_trim_silence_seconds": SettingDetails(
        decides=(
            "Discs often leave a second or two of quiet after the music. Only a longer gap makes "
            "Tools > Files and sound > Sound workshop > Trim propose a cut."
        ),
        options=(
            level("1-2.9 s", "Also lists the short gaps that many discs have after each song."),
            level("3 s (default)", "Lists silence that is long enough to notice between songs."),
            level("3.1-60 s", "Lists only long stretches, such as the gap before a hidden track."),
        ),
        default=(
            "3 seconds. Discs often leave one or two seconds after a song, which belong to the "
            "album's pace."
        ),
        example=(
            "A song that ends with 4 seconds of silence is listed at 3 seconds, and left out "
            "at 5 seconds."
        ),
        interactions=(
            "Loudest background noise decides what counts as silence. Silence kept at a cut "
            "decides how much of it stays. A change reads no file again: run the search again "
            "and the stored measurements are judged with the new value."
        ),
        when_to_change="Lower it when gaps between songs still bother you in shuffled playlists.",
        safety=_SAFETY,
    ),
    "audio_trim_keep_seconds": SettingDetails(
        decides=(
            "A cut right at the first note sounds abrupt. Trim song starts and ends therefore "
            "leaves a natural pause before the first sound and after the last one."
        ),
        options=(
            level("0 s", "Cuts right at the first and last sound."),
            level("0.5 s (default)", "Leaves a short, natural moment of silence."),
            level("0.6-5 s", "Leaves a longer pause between songs."),
        ),
        default="0.5 seconds, close to the pause at the start of most discs' songs.",
        example=(
            "A song with 6 seconds of silence at its end loses 5.5 seconds of it. Between "
            "another song and this one, the cut never goes back into the other song."
        ),
        interactions=(
            "Shortest silence to report decides which songs are listed at all. Each cut can "
            "still be moved by hand on the page."
        ),
        when_to_change="Set 0 for gapless playback, or more for a pause between songs.",
        safety=_SAFETY,
    ),
    "audio_trim_silence_level_db": SettingDetails(
        decides=(
            "How loud the hiss, hum or crackle of a quiet stretch may be for Trim song starts "
            "and ends to call it silence. Each song is measured against its own noise, so a "
            "fade-out stays music until it has died away."
        ),
        options=(
            level("-80 to -61 dB", "Only very clean silence counts, such as a digital gap."),
            level("-60 dB (default)", "The quiet noise of most recordings also counts."),
            level("-59 to -40 dB", "Tape hiss and the surface noise of records count too."),
        ),
        default="-60 dB, which is hardly heard at a normal listening volume.",
        example=(
            "A tape transfer whose hiss lies at -52 dB is left out at -60 dB and listed at -50 dB."
        ),
        interactions=(
            "Shortest silence to report decides how long such a stretch must be. Digital "
            "silence always counts, whatever this value is."
        ),
        when_to_change="Raise it for transfers from tape or vinyl with a long run-out.",
        safety=_SAFETY,
    ),
}
