"""Informationals for playback loudness and audio leveling."""

from __future__ import annotations

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_SAFETY = (
    "The audit and preview only read files. A confirmed write changes only ReplayGain tags "
    "and retains a verified full-file backup for Undo."
)
_LEVELING_SAFETY = (
    "Measurement leaves files untouched. Apply requires the exact preview confirmation, "
    "backs up each file, and verifies the change. Undo restores the exact original."
)

DETAILS = {
    "loudness_tags_enabled": SettingDetails(
        decides="Whether Tools > Files and sound > Sound workshop > Level the volume can "
        "prepare and apply "
        "ReplayGain tag changes.",
        options=(
            on("Measure selected tracks, preview the tags and confirm a write."),
            off("Use the read-only loudness audit at any time."),
        ),
        default="Off. Your current ReplayGain tags are preserved.",
        interactions="The audit works with the setting off. FFmpeg measures the preview.",
        example="Audit a new album before deciding whether to add playback loudness tags.",
        when_to_change="Enable it when you want to level playback in a ReplayGain-aware player.",
        safety=_SAFETY,
    ),
    "loudness_tags_reference_lufs": SettingDetails(
        decides="The playback loudness at which the calculated gain is zero.",
        options=(
            level("-30 to -19 LUFS", "A lower target means quieter playback."),
            level("-18 LUFS", "The ReplayGain 2.0 reference level."),
            level("-17 to -10 LUFS", "A higher target means louder playback."),
        ),
        default="-18 LUFS, the reference level that ReplayGain 2.0 players expect.",
        interactions="The same reference is used for track and album gain.",
        example="A track measured at -21 LUFS gets +3 dB of playback gain at -18 LUFS.",
        when_to_change="Match a different reference level already used in your collection.",
        safety=_SAFETY,
        row_only=True,
    ),
    "loudness_tags_album": SettingDetails(
        decides=(
            "When every track of an album folder and its disc folders is selected, album values "
            "are prepared together, so an interlude can stay quieter than the song before it; "
            "off, only track values."
        ),
        options=(
            on("Write album values together so tracks keep their relative levels."),
            off("Preview the individual track gain and peak only."),
        ),
        default="On. Select every track in the album folder and its disc folders.",
        interactions="The existing loudness tags setting decides when album gain can be written.",
        example="An album interlude can stay quieter than the song before it in album playback.",
        when_to_change="Turn it off to prepare track gain only, for example for a singles folder.",
        safety=_SAFETY,
    ),
    "loudness_tags_true_peak": SettingDetails(
        decides="How the peak tagged for clipping prevention is measured.",
        options=(
            on("Measure peaks between samples as well as peaks at samples."),
            off("Measure peaks at samples only."),
        ),
        default="On. True peak accounts for levels reached during reconstruction.",
        interactions="The same peak method is used for track and album tags.",
        example="A player can use a peak above full scale to decide how much gain to apply.",
        when_to_change="Use sample peak to match tags already calculated by a sample-peak tool.",
        safety=_SAFETY,
        row_only=True,
    ),
    "loudness_tags_write_mode": SettingDetails(
        decides="How the loudness preview handles ReplayGain tags already in the file.",
        options=(
            choice(
                "missing",
                "Only where missing",
                "Keep existing track values. Add album values only when the whole album has none.",
            ),
            choice(
                "recompute", "Recompute", "Replace the measured values in the confirmed preview."
            ),
        ),
        default="Only where missing. Preserve gains already applied to your collection.",
        interactions="This setting is used after loudness tag writes are enabled.",
        example="After adding a track, choose Recompute and select the entire album.",
        when_to_change="Choose Recompute to replace stale album tags or inconsistent gain values.",
        safety=_SAFETY,
        row_only=True,
    ),
    "audio_leveling_method": SettingDetails(
        decides="Which method the Audio leveling tool selects when you start a new measurement.",
        options=(
            choice("tags", "Tags only", "Write playback loudness tags and keep the audio intact."),
            choice(
                "mp3",
                "Lossless gain for MP3 and AAC",
                "Change the gain of eligible MP3 and AAC-LC frames in 1.5 dB steps without "
                "re-encoding.",
            ),
            choice(
                "reencode",
                "Re-encode audio",
                "Apply gain to decoded audio and encode it to the original format where supported.",
            ),
        ),
        default="Tags only. A ReplayGain-aware player can level playback without changing audio.",
        interactions=(
            "Allow lossy re-encoding controls which sources a re-encode can use. AAC files with "
            "lossless gain decides what the lossless method does to AAC files."
        ),
        example="Use Tags only for a collection you play with ReplayGain enabled.",
        when_to_change="Choose audio gain when a playback device needs the audio itself leveled.",
        safety=_LEVELING_SAFETY,
    ),
    "audio_leveling_mode": SettingDetails(
        decides="Whether Audio leveling starts with track gain, a shared album gain, or both.",
        options=(
            choice("track", "Track", "Level each track individually to suit mixed playlists."),
            choice("album", "Album", "Use one gain for the album to keep its internal dynamics."),
            choice("both", "Both", "Include playback values for each track and for its album."),
        ),
        default="Track. Independent adjustments suit playback drawn from several albums.",
        interactions="Leveling Both with audio gain controls which methods can use Both.",
        example="Album mode lets a quiet interlude stay quieter than the song that follows it.",
        when_to_change="Choose Album for full records, or Both for track and album tag values.",
        safety=_LEVELING_SAFETY,
    ),
    "audio_leveling_target_lufs": SettingDetails(
        decides=(
            "New Audio leveling measurements start at this integrated loudness and propose the "
            "gain that brings each track to it: a track at -21 LUFS gets up to +3 dB toward -18 "
            "LUFS, unless the -1 dBTP true peak limit stops it sooner."
        ),
        options=(
            choice("-18", "-18 LUFS (ReplayGain 2.0)", "Use the ReplayGain 2.0 reference level."),
            choice(
                "-14", "-14 LUFS", "Use a target 4 LU higher than the ReplayGain 2.0 reference."
            ),
            choice(
                "-16", "-16 LUFS", "Use a target 2 LU higher than the ReplayGain 2.0 reference."
            ),
            choice("-23", "-23 LUFS", "Use the quieter EBU R128 reference level."),
        ),
        default="-18 LUFS. This matches the reference level ReplayGain 2.0 uses for playback.",
        interactions="The -1 dBTP true peak limit can reduce the gain below the target's gain.",
        example="A track at -21 LUFS gets up to +3 dB of gain toward the -18 LUFS target.",
        when_to_change="Choose a different reference when your collection already uses that level.",
        safety=_LEVELING_SAFETY,
    ),
    "audio_leveling_missing_only": SettingDetails(
        decides=(
            "When on, measurement and preview cover only tracks lacking playback loudness tags, "
            "so new imports are leveled without the albums measured last month; off lets "
            "previously tagged tracks in, as when changing the target."
        ),
        options=(
            on("Measure and preview changes for tracks without playback loudness tags."),
            off("Allow previously tagged tracks into the measurement and preview."),
        ),
        default="On. Start with untagged tracks to preserve existing loudness work.",
        interactions="The selected tracks, album, folder or Library still define the scope.",
        example="Level new imports without including the albums you measured last month.",
        when_to_change="Turn it off to include previously tagged tracks when changing the target.",
        safety=_LEVELING_SAFETY,
        row_only=True,
    ),
    "audio_leveling_allow_lossy_reencode": SettingDetails(
        decides="Whether Re-encode audio starts with permission to re-encode lossy files.",
        options=(
            on("Include supported lossy sources. Another encode can permanently reduce quality."),
            off("Allow supported lossless sources to use the re-encoding method."),
        ),
        default="Off. Another lossy encode can discard audio detail even at the same bitrate.",
        interactions="Tags only and lossless MP3 and AAC gain do not need this option.",
        example="A playback device may need gain applied directly to its audio files.",
        when_to_change="Turn it on when the device needs changes that playback tags cannot supply.",
        safety=_LEVELING_SAFETY,
        row_only=True,
    ),
    "audio_leveling_physical_both": SettingDetails(
        decides="How Both mode works with the Audio leveling methods that change audio gain.",
        options=(
            choice(
                "album_and_tags",
                "Album gain and playback tags",
                "Apply a shared album gain, then measure and tag the adjusted tracks and album.",
            ),
            choice(
                "tags_only",
                "Both available for tags only",
                "Choose Track or Album when changing audio gain. Both stays available for tags.",
            ),
        ),
        default="Album gain and playback tags. Keep album dynamics and record playback values.",
        interactions="Tags only can write track and album values under either choice.",
        example="Play a leveled album as a whole or use its newly measured track tags on shuffle.",
        when_to_change="Choose tags only to keep audio gain and playback tag changes separate.",
        safety=_LEVELING_SAFETY,
        row_only=True,
    ),
    "audio_leveling_aac_gain": SettingDetails(
        decides=(
            "What the Lossless gain for MP3 and AAC method does to AAC files (M4A and MP4) in "
            "Audio leveling, in every leveling mode: Track, Album and Both. The other methods "
            "are not affected, and other audio in an M4A, such as ALAC, is left unchanged."
        ),
        options=(
            choice(
                "lossless_gain",
                "Lossless gain",
                "AAC-LC audio takes the gain in whole 1.5 dB steps, as MP3 does: the step at or "
                "below the gain the target needs, within the peak limit. In the audio only each "
                "frame's global gain changes, so the audio keeps its size; the playback tags "
                "change as the mode asks. HE-AAC, AAC that declares a program reference level, "
                "files over 256 MiB and any file that can't be checked frame by frame get "
                "playback tags only, with the reason on its row.",
            ),
            choice(
                "tags_only",
                "Tags only",
                "Every AAC file gets ReplayGain playback tags instead, as the Tags only method "
                "writes them, and its audio stays exactly as it is.",
            ),
        ),
        default=(
            "Lossless gain. A gain in whole steps is as lossless for AAC-LC as it is for MP3, "
            "and each change is proved by decoding before it replaces the file."
        ),
        example=(
            "An AAC album measured at -15.2 LUFS gets -3.01 dB (two steps) toward -18 LUFS. In "
            "Both mode its tracks then get fresh track and album tags for the adjusted audio."
        ),
        interactions=(
            "It applies only when Leveling method is Lossless gain for MP3 and AAC. In Album and "
            "Both modes an album's tracks share one gain, so an album with any track that gets "
            "tags only gets tags only as a whole, its MP3 tracks too, and keeps its balance. "
            "Leveling Both with audio gain still decides whether Both can change audio at all. "
            "Changed to Tags only after measuring, it applies at the next preview; changed to "
            "Lossless gain, it needs a new measurement. iTunes Sound Check values (iTunNORM) are "
            "not changed, so an Apple player that uses Sound Check still applies its old value."
        ),
        when_to_change=(
            "Choose Tags only when a player or device that reads ReplayGain should do all the "
            "leveling of your AAC files, or to keep AAC audio byte for byte as it was ripped."
        ),
        safety=(
            "Measurement and preview only read files. A confirmed write keeps a verified backup, "
            "decodes the staged file to prove every sample is the original times the gain, and "
            "holds any file whose true peak would pass -1 dBTP. Undo restores the exact "
            "original bytes."
        ),
    ),
}
