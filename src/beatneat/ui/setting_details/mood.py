"""Informationals for the optional Mood add-on and its local Review queue."""

from beatneat.audio.mood_signal import ADDON_REQUIRED
from beatneat.ui.setting_details.model import SettingDetails, choice, off, on

DETAILS = {
    "mood_playlist_include_low_confidence": SettingDetails(
        decides=(
            "When on, current model scores below 80% confidence still qualify, so a mid-energy "
            "track can stay in the measured part of an ordered playlist; off waits until you "
            "confirm the band in Review."
        ),
        options=(
            on("Use current model scores, including scores below 80% confidence."),
            off("Use a score only after you confirm its band in Review."),
        ),
        default="On. A current score can qualify for ranges or ordering without a confirmed band.",
        example="A mid-energy track can stay in the measured part of an ordered playlist.",
        interactions=(
            "Ranges and ordering use current model scores. Named rules use bands from Review."
        ),
        when_to_change=(
            "Turn this off to use only scores for Energy or Valence bands you confirmed in Review."
        ),
        safety=(
            "The preview binds this policy and shows the exact playlist order before you confirm."
        ),
    ),
    "mood_review_low_confidence": SettingDetails(
        decides="Whether Review shows tracks with unresolved low-confidence axes.",
        options=(
            on("Show the Mood to confirm filter in the Review list's Mood measurements."),
            off("Hide the Mood to confirm filter."),
        ),
        default="Off. Mood suggestions and manual confirmations are available in the normal queue.",
        example="Listen to a track with Unknown Valence and confirm Positive or Negative.",
        interactions="The filter includes an axis below 80% until you confirm its band.",
        when_to_change="Turn it on when you want to listen to tracks the model found uncertain.",
        safety="Review updates playlist facts. Mood tags use a separate exact preview.",
    ),
    "mood_analysis_enabled": SettingDetails(
        decides="Retains this computer's saved value from the former experimental Mood switch.",
        options=(
            on("Accept the older on value."),
            off("Accept the older off value."),
        ),
        default="Off in fresh settings. Mood availability comes from the optional add-on.",
        example="If older settings saved On, loading them retains that value on this computer.",
        interactions=ADDON_REQUIRED,
        when_to_change="Use the guided installer to add or remove Mood.",
        safety="Audio stays on this computer. A mood tag still needs a confirmed preview.",
    ),
    "mood_model_directory": SettingDetails(
        decides=(
            "Empty loads the add-on installation's verified copy; a folder given here must hold "
            "the same eight files, whose SHA-256 Mood checks before loading the model, and "
            "Essentia's files still come from the add-on."
        ),
        options=(
            choice("empty", "Empty", "Use the verified copy from the add-on installation."),
            choice(
                "path", "Local folder", "Use an absolute path to the same verified model files."
            ),
        ),
        default="Empty. The guided installer downloads and verifies the default CLAP checkpoint.",
        example="Choose a different local copy of the eight files from the pinned CLAP revision.",
        interactions=f"{ADDON_REQUIRED} The Essentia files still come from the add-on.",
        when_to_change="Set this only if you keep a separate local copy of the pinned CLAP model.",
        safety="Mood verifies the expected files and SHA-256 before loading the model locally.",
    ),
}
