"""English texts of listening before and after in the Sound workshop (0.9.11).

``review_messages.py`` offers them with the other tool texts. Render only at display time.
"""

from collections.abc import Mapping
from typing import Final, Literal

from beatneat.messages import Message

LISTEN_NAME = Message(
    "tools.listen.name", "Listen before and after", "Screen reader, the part of a page that plays."
)
LISTEN_WHICH = Message(
    "tools.listen.which",
    "What you hear",
    "Screen reader, the switch between before, after and the difference.",
)
_WHICH = "Listening, one of three large buttons. The number is the key that does the same."
LISTEN_BEFORE = Message("tools.listen.before", "Before", _WHICH)
LISTEN_AFTER = Message("tools.listen.after", "After", _WHICH)
LISTEN_DIFFERENCE = Message("tools.listen.difference", "Only the difference", _WHICH)
LISTEN_WITH_KEY = Message(
    "tools.listen.with_key",
    "{name}  {key}",
    "Listening, a large button with the number of its key.",
    fields={"name": "text", "key": "text"},
)
LISTEN_KEY = Message(
    "tools.listen.key",
    "Key {key}. The song goes on at the same moment.",
    "Listening, tip on one of the three buttons.",
    fields={"key": "text"},
)
LISTEN_PLAY = Message("tools.listen.play", "Play", "Listening, button.")
LISTEN_PAUSE = Message("tools.listen.pause", "Pause", "Listening, button.")
LISTEN_SPACE = Message("tools.listen.space", "Key: Space", "Listening, tip on Play and Pause.")
LISTEN_WHERE = Message(
    "tools.listen.where",
    "{here} of {whole}",
    "Listening, the place in the song and its length, as 1:12 of 4:36.",
    fields={"here": "text", "whole": "text"},
)
LISTEN_EQUAL = Message(
    "tools.listen.equal", "Play both equally loud", "Listening, check box, on at the start."
)
LISTEN_EQUAL_TIP = Message(
    "tools.listen.equal_tip",
    "The louder one sounds better to nearly everybody. So the louder one is turned down here.",
    "Listening, tip on the check box Play both equally loud.",
)
_NUMBER: Final[Mapping[str, Literal["text", "number", "date"]]] = {"number": "text"}
LISTEN_AFTER_DOWN = Message(
    "tools.listen.after_down",
    "After is {number} dB louder than before. Here it is turned down by that much.",
    "Listening, both play equally loud.",
    fields=_NUMBER,
)
LISTEN_BEFORE_DOWN = Message(
    "tools.listen.before_down",
    "After is {number} dB quieter than before. Here before is turned down by that much.",
    "Listening, both play equally loud.",
    fields=_NUMBER,
)
LISTEN_AFTER_LOUDER = Message(
    "tools.listen.after_louder",
    "After plays {number} dB louder than before, as its file is.",
    "Listening, both play as they are.",
    fields=_NUMBER,
)
LISTEN_AFTER_QUIETER = Message(
    "tools.listen.after_quieter",
    "After plays {number} dB quieter than before, as its file is.",
    "Listening, both play as they are.",
    fields=_NUMBER,
)
LISTEN_AS_LOUD = Message(
    "tools.listen.as_loud", "Both are equally loud as they are.", "Listening, a fact."
)
LISTEN_NO_MATCH = Message(
    "tools.listen.no_match",
    "These parts can't be matched in loudness. Both play as they are.",
    "Listening, why the check box Play both equally loud is off.",
)
LISTEN_NO_LEVEL = Message(
    "tools.listen.no_level",
    "This part is too quiet or too short to compare how loud it is. Both play as they are.",
    "Listening, why the check box Play both equally loud is off.",
)
LISTEN_QUIET_UP = Message(
    "tools.listen.quiet_up", "Quiet parts {number} dB louder", "Listening, a fact.", fields=_NUMBER
)
LISTEN_QUIET_DOWN = Message(
    "tools.listen.quiet_down",
    "Quiet parts {number} dB quieter",
    "Listening, a fact.",
    fields=_NUMBER,
)
LISTEN_LOUD_UP = Message(
    "tools.listen.loud_up", "Loud parts {number} dB louder", "Listening, a fact.", fields=_NUMBER
)
LISTEN_LOUD_DOWN = Message(
    "tools.listen.loud_down", "Loud parts {number} dB quieter", "Listening, a fact.", fields=_NUMBER
)
LISTEN_PEAK = Message(
    "tools.listen.peak",
    "Highest peak {before} dB before, {after} dB after",
    "Listening, a fact.",
    fields={"before": "text", "after": "text"},
)
LISTEN_NO_PEAK = Message("tools.listen.no_peak", "This part is silent", "Listening, a fact.")
LISTEN_ONLY_CHANGES = Message(
    "tools.listen.only_changes",
    "You hear only what changes, with both equally loud. Its highest peak is {number} dB.",
    "Listening, while only the difference plays.",
    fields=_NUMBER,
)
LISTEN_NOTHING_CHANGES = Message(
    "tools.listen.nothing_changes",
    "Nothing to hear: before and after are the same in this part.",
    "Listening, while only the difference plays.",
)
LISTEN_ONLY_LEVEL = Message(
    "tools.listen.only_level",
    "Nothing to hear: in this part, only how loud it is changes.",
    "Listening, while only the difference plays.",
)
LISTEN_TOO_QUIET = Message(
    "tools.listen.too_quiet",
    "Hardly anything to hear: what changes in this part has its highest peak at {number} dB.",
    "Listening, while only the difference plays.",
    fields=_NUMBER,
)
LISTEN_PICTURE = Message(
    "tools.listen.picture",
    "Place in the song. Grey is before, colour is after.",
    "Screen reader, the picture of the sound; the arrow keys move in it.",
)
LISTEN_PICTURE_TIP = Message(
    "tools.listen.picture_tip",
    "Click to go there. The arrow keys move by one second, Page Up and Page Down by five.",
    "Listening, tip on the picture of the sound.",
)
LISTEN_EMPTY = Message(
    "tools.listen.empty", "Choose a song to hear it before and after.", "Listening, no song yet."
)
LISTEN_MAKING = Message(
    "tools.listen.making",
    "Making {seconds} seconds of this song. Nothing is written beside your music.",
    "Listening, while the sample is made.",
    fields={"seconds": "number"},
)
LISTEN_FIRST_CHECK = Message(
    "tools.listen.first_check",
    "After the check you can hear a song before and after.",
    "Listening, the songs were not checked yet.",
)
LISTEN_NOT_MADE = Message(
    "tools.listen.not_made",
    "Hear this song before and after. BeatNeat makes a short part of it first.",
    "Listening, a song is selected and no sample was made yet.",
)
LISTEN_NOTHING_DONE = Message(
    "tools.listen.nothing_done",
    "This song stays as it is, so there is nothing to compare.",
    "Listening, the selected song is not changed.",
)
LISTEN_SAVED = Message(
    "tools.listen.saved",
    "This song is saved. You can play the new file itself.",
    "Listening, the selected song was written.",
)
LISTEN_MAKE = Message(
    "tools.listen.make",
    "Listen to {seconds} seconds",
    "Listening, button that makes a sample of the selected song.",
    fields={"seconds": "number"},
)
LISTEN_OTHER_PART = Message(
    "tools.listen.other_part", "Another part", "Listening, button: a sample of another place."
)
LISTEN_TYPICAL = Message(
    "tools.listen.typical", "Typical songs", "Listening, button with a list of up to five songs."
)
LISTEN_TYPICAL_TIP = Message(
    "tools.listen.typical_tip",
    "Songs that show the most of what these steps do",
    "Listening, tip on “Typical songs”.",
)
LISTEN_TYPICAL_SONG = Message(
    "tools.listen.typical_song",
    "{why}: {title}",
    "Listening, one line in the list of typical songs. {why} is such as “Loudest”.",
    fields={"why": "text", "title": "text"},
)
LISTEN_STATUS = Message(
    "tools.listen.status",
    "Listening to {title}",
    "Status bar, while a sample of the Sound workshop plays.",
    fields={"title": "text"},
)
LISTEN_STATUS_PAUSED = Message(
    "tools.listen.status_paused",
    "Paused {title}",
    "Status bar, a sample of the Sound workshop is paused.",
    fields={"title": "text"},
)
LISTEN_STATUS_DONE = Message(
    "tools.listen.status_done",
    "Listening to {title} ended",
    "Status bar, a sample of the Sound workshop was played to its end or stopped.",
    fields={"title": "text"},
)

# Why a song was chosen. The first text is for the first one of its kind, the second for the next.
_WHY = "Listening, why a song is one of the five."
LISTEN_WHY_LOUDEST = Message("tools.listen.why_loudest", "Loudest", _WHY)
LISTEN_WHY_LOUD = Message("tools.listen.why_loud", "One of the loudest", _WHY)
LISTEN_WHY_QUIETEST = Message("tools.listen.why_quietest", "Quietest", _WHY)
LISTEN_WHY_QUIET = Message("tools.listen.why_quiet", "One of the quietest", _WHY)
LISTEN_WHY_WIDEST = Message("tools.listen.why_widest", "Widest range", _WHY)
LISTEN_WHY_WIDE = Message("tools.listen.why_wide", "Wide range", _WHY)
LISTEN_WHY_HIGHEST = Message("tools.listen.why_highest", "Highest peaks", _WHY)
LISTEN_WHY_HIGH = Message("tools.listen.why_high", "High peaks", _WHY)
LISTEN_WHY_LONGEST = Message("tools.listen.why_longest", "Longest silence", _WHY)
LISTEN_WHY_LONG = Message("tools.listen.why_long", "Long silence", _WHY)
LISTEN_WHY_STEREO = Message("tools.listen.why_stereo", "Widest stereo", _WHY)
LISTEN_WHY_WIDE_STEREO = Message("tools.listen.why_wide_stereo", "Wide stereo", _WHY)
LISTEN_WHY_BEST = Message("tools.listen.why_best", "Best source", _WHY)
LISTEN_WHY_GOOD = Message("tools.listen.why_good", "Good source", _WHY)
LISTEN_WHY_MOST = Message("tools.listen.why_most", "Changes the most", _WHY)
LISTEN_WHY_MUCH = Message("tools.listen.why_much", "Changes a lot", _WHY)
LISTEN_WHY_WORST = Message("tools.listen.why_worst", "Worst source", _WHY)
LISTEN_WHY_BAD = Message("tools.listen.why_bad", "Poor source", _WHY)
LISTEN_WHY_ORDINARY = Message("tools.listen.why_ordinary", "Ordinary", _WHY)
LISTEN_WHY_LIST = Message("tools.listen.why_list", "From your songs", _WHY)
