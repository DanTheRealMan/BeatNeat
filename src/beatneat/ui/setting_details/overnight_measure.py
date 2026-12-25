"""Informationals for measuring mood, tempo and key overnight (0.8.64)."""

from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_SAFETY = (
    "The measurement only reads the files and saves the results in the database. BPM, key and "
    "mood tags change only after you preview them and confirm."
)

DETAILS = {
    "overnight_measure": SettingDetails(
        decides=(
            "Whether the Library's tracks are measured for mood, tempo and key in a nightly "
            "window. Each night continues where the last paused. Interrupted reads stay open. "
            "A complete attempt that cannot measure a track waits for a file or rule change. "
            "You can start a measurement yourself to try again."
        ),
        options=(
            choice("off", "Off", "Measure only when you start a measurement yourself."),
            choice(
                "nightly",
                "Every night",
                "Continue or start the measurement at the start time, pause it at the end time.",
            ),
        ),
        default=(
            "Off. A first pass reads every file over several nights and keeps the processor "
            "busy, so it starts only when you choose it."
        ),
        example=(
            "With 02:00 to 06:30, a Library of 150,000 tracks is measured a few nights at a time; "
            "Home shows how many are measured and when the next night starts."
        ),
        interactions=(
            "Whichever program writes to the database runs it: the desktop or the background "
            "server. A night the computer is asleep or the program is closed is not made up in "
            "the day: the next night continues. Activity lists the measurement with Pause, "
            "Continue and Cancel. A measurement you pause waits for your Continue: no night "
            "continues it."
        ),
        when_to_change=(
            "Choose Every night to measure the whole Library without starting it yourself."
        ),
        safety=_SAFETY,
    ),
    "overnight_measure_start": SettingDetails(
        decides="When the nightly window starts, in local time, on the hour or half hour.",
        options=(
            level("00:00-05:30", "Start at night or in the early morning (02:00 is the default)."),
            level("06:00-23:30", "Start in the day or evening: the reads may slow the share."),
        ),
        default="02:00, so the measurement starts in the early morning.",
        example="At 02:00 the paused measurement continues, or a new one starts.",
        interactions=(
            "An end time at or before the start time ends the next morning. If the computer "
            "wakes or the program opens inside the window, the measurement starts at once."
        ),
        when_to_change="Choose a time when nobody uses the computer or the network share.",
        safety=_SAFETY,
    ),
    "overnight_measure_end": SettingDetails(
        decides=(
            "When the nightly window ends: the measurement pauses after the track it is "
            "measuring and keeps its progress for the next night."
        ),
        options=(
            level("00:00-08:00", "Pause in the early morning (06:30 is the default)."),
            level("08:30-23:30", "Pause later: a start in the evening measures until then."),
        ),
        default="06:30: four and a half hours a night with the default start.",
        example="At 06:30 the measurement pauses; at 02:00 the next night it continues.",
        interactions=(
            "If you continue the measurement yourself during the day, it is left running. "
            "The same start and end times measure nothing."
        ),
        when_to_change="Choose a time before the computer or the network share gets busy.",
        safety=_SAFETY,
    ),
    "overnight_measure_tempo_key": SettingDetails(
        decides="Whether the window measures each track's tempo and key, beside mood.",
        options=(
            on("Measure tempo and key."),
            off("Leave tempo and key to a measurement you start yourself."),
        ),
        default="On: tempo and key are measured first each night.",
        example=(
            "A track without BPM and key tags gets a measured tempo and key; the Genre "
            "explorer and the playlist rules use them, marked as measured."
        ),
        interactions=(
            "The window measures supported tracks even when their existing tags are protected. "
            "An earlier BPM or key stays unconfirmed until replaced. Only new estimates can "
            "be proposed for tags under the BPM and key field policies. "
            "When a night finishes with suggestions, Home says how many are ready to review."
        ),
        when_to_change=(
            "Turn it off to measure only mood overnight. Turned off during the night, "
            "tonight's tempo and key measurement pauses and mood goes on."
        ),
        safety=_SAFETY,
    ),
    "overnight_measure_mood": SettingDetails(
        decides="Whether the window measures each track's mood, beside tempo and key.",
        options=(
            on("Measure mood with the optional mood add-on."),
            off("Leave mood to a measurement you start yourself."),
        ),
        default="On. Without the mood add-on the row says so and mood is not measured.",
        example=(
            "A measured mood fills the Genre explorer's mood board and the mood playlist rules."
        ),
        interactions=(
            "Mood needs the optional mood add-on: add it with Add or remove add-ons in Settings. "
            "It measures as many tracks at once as memory allows, up to eight, each with its own "
            "copy of the models (about 1.5 GB each), and leaves 8 GB free."
        ),
        when_to_change=(
            "Turn it off to measure only tempo and key overnight. Turned off during the "
            "night, tonight's mood measurement pauses and tempo and key go on."
        ),
        safety=_SAFETY,
    ),
}
