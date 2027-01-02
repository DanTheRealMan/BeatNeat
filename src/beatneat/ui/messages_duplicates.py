"""English texts of the Duplicates page's "Why this copy is kept" (0.9.10). ``review_messages.py``
offers them too.

Short sentences for a person who has never heard of bit rates: no "tie", "class" or "verdict".
``{format}`` is the kept copy's format as its name shows it (MP3, FLAC, AAC). Each sentence stands
on its own: up to three of them follow each other, with a space between them.
"""

from __future__ import annotations

from beatneat.messages import Message

DUP_CHOICES_STAY = Message(
    "duplicates.choices.stay",
    "{n} group stays as it is because of your choices.",
    "Duplicates, groups left out of a pattern removal, including whole albums.",
    plural="{n} groups stay as they are because of your choices.",
    fields={"n": "number"},
)
DUP_CHOICES_LEFT = Message(
    "duplicates.choices.left",
    "{n} file changed since the comparison and stays as it is.",
    "Duplicates, the removal question: named files whose group is not in this removal any more.",
    plural="{n} files changed since the comparison and stay as they are.",
    fields={"n": "number"},
)
DUP_CHOICES_RESUME = Message(
    "duplicates.choices.resume",
    "You changed a group in this run. Cancel the run and preview the pattern again.",
    "Duplicates, Continue would remove a copy the person has since chosen to keep.",
)

DUP_RELEASE_CHOICE = Message(
    "duplicates.release_choice",
    "To take back your choice, open Keep a different copy and choose "
    "Keep the copy the ranking chose.",
    "Duplicates, below a group with a personal choice.",
)
DUP_KEEP_BLOCKED = Message(
    "duplicates.keep_blocked",
    "Check Keep a different copy in Duplicates. BeatNeat stopped this removal to protect "
    "your choice.",
    "Duplicates, a saved choice conflicts with a removal or cannot be read.",
)

_PANEL = "Duplicates, Why this copy is kept."

DUP_REVIEW_BEFORE = Message(
    "duplicates.review.before",
    "{n} proposal will leave Review with its song.",
    "Duplicates, confirmation before removing songs.",
    plural="{n} proposals will leave Review with their songs.",
    fields={"n": "number"},
)
DUP_REVIEW_AFTER = Message(
    "duplicates.review.after",
    "{n} proposal left Review with its song.",
    "Duplicates, result after removing songs.",
    plural="{n} proposals left Review with their songs.",
    fields={"n": "number"},
)

DUP_RECOVERY_FOR_UNDO = Message(
    "duplicates.recovery_for_undo",
    "Choose a folder for Undo in Settings → Backups and recovery → Backups and Undo → "
    "Recovery folder.",
    "Duplicates, a backup or a recoverable removal needs a destination.",
)
_LOST = (
    "Duplicates, why a copy is removed. {format} is the kept copy's format, such as MP3 or FLAC."
)
_AHEAD = (
    "Duplicates, what is better about the kept copy. It can follow the sentence: "
    "BeatNeat would keep this one."
)
_STEP = "Duplicates, one step of the comparison. The copies' values stand beside it."
_VALUE = "Duplicates, a copy's value in the table of steps. Keep it very short."

# The panel --------------------------------------------------------------------------------------

DUP_WHY_TITLE_MANY = Message(
    "duplicates.why.title_many",
    "Why these {n} copies are kept",
    "Duplicates, the panel's title. Two or more copies.",
    fields={"n": "number"},
)
DUP_WHY_KEEP = Message(
    "duplicates.why.keep", "Keep", f"{_PANEL} Heading over the copies that stay, before Remove."
)
DUP_WHY_LEAD_FORMATS = Message(
    "duplicates.why.lead_formats",
    "Your settings keep the best lossless and the best lossy copy of a song.",
    f"{_PANEL} Under the title.",
)
DUP_WHY_LEAD_ALBUMS = Message(
    "duplicates.why.lead_albums", "Your settings keep whole albums together.", f"{_PANEL}"
)
DUP_WHY_BEST = Message("duplicates.why.best", "Best copy", f"{_PANEL} Badge beside a copy's name.")
DUP_WHY_BEST_FORMAT = Message(
    "duplicates.why.best_format",
    "Best {format}",
    f"{_PANEL} Badge beside a copy's name, such as Best MP3.",
    fields={"format": "text"},
)
DUP_WHY_BEST_LOSSY = Message(
    "duplicates.why.best_lossy", "Best lossy copy", f"{_PANEL} Badge beside a copy's name."
)
DUP_WHY_YOURS = Message(
    "duplicates.why.yours", "Your choice", f"{_PANEL} Badge beside a copy's name."
)
DUP_WHY_ALBUM = Message(
    "duplicates.why.album", "Whole album", f"{_PANEL} Badge beside a copy's name."
)
DUP_WHY_MORE = Message(
    "duplicates.why.more",
    "Show {n} more copy",
    f"{_PANEL} Button under the first five copies.",
    plural="Show {n} more copies",
    fields={"n": "number"},
)
DUP_WHY_THIS = Message(
    "duplicates.why.this", "This copy", f"{_PANEL} Beside the removed copy's value. Keep it short."
)
DUP_WHY_OTHER = Message(
    "duplicates.why.other", "You keep", f"{_PANEL} Beside the kept copy's value. Keep it short."
)
DUP_WHY_STEPS = Message("duplicates.why.steps", "Show every step", f"{_PANEL} Opens the table.")
DUP_WHY_STEPS_HIDE = Message("duplicates.why.steps_hide", "Hide the steps", f"{_PANEL}")
DUP_WHY_SETTINGS = Message(
    "duplicates.why.settings", "Change the order in Settings", f"{_PANEL} Opens Settings."
)
DUP_WHY_COPY_NAME = Message(
    "duplicates.why.copy_name",
    "{group}: {title}",
    "Duplicates, a copy as a screen reader says it. Example: Remove: MP3, 128 kbps.",
    fields={"group": "text", "title": "text"},
)
DUP_WHY_NOTE_NAME = Message(
    "duplicates.why.note_name", "Matches your naming", f"{_PANEL} Under the kept copy's file name."
)
DUP_WHY_NOTE_FOLDER = Message(
    "duplicates.why.note_folder", "Fits the tags", f"{_PANEL} Under the kept copy's folder."
)
DUP_WHY_NOTE_PREFERRED = Message(
    "duplicates.why.note_preferred", "Preferred folder", f"{_PANEL} Under the kept copy's folder."
)

# What a copy is ---------------------------------------------------------------------------------

DUP_WHY_CD = Message(
    "duplicates.why.cd", "CD quality", "Duplicates, after a format, as in FLAC, CD quality."
)
DUP_WHY_LOSSLESS = Message(
    "duplicates.why.lossless", "lossless", "Duplicates, after a format, as in FLAC, lossless."
)
DUP_WHY_BITS = Message(
    "duplicates.why.bits",
    "{bits}-bit",
    "Duplicates, after a format, as in FLAC, 24-bit, 96 kHz.",
    fields={"bits": "number"},
)

# Why a copy stays -------------------------------------------------------------------------------

DUP_WHY_ONLY_LOSSLESS = Message(
    "duplicates.why.only_lossless", "The only lossless one.", f"{_PANEL} Under a kept copy."
)
DUP_WHY_ONLY = Message(
    "duplicates.why.only",
    "The only {format}.",
    f"{_PANEL} Under a kept copy, as in The only MP3.",
    fields={"format": "text"},
)
DUP_WHY_STAYS = Message(
    "duplicates.why.stays",
    "You cleared \u201cRemove this copy\u201d, so it stays.",
    f"{_PANEL} Under a kept copy. The checkbox is on the copy's card.",
)
DUP_WHY_IN_ALBUM = Message(
    "duplicates.why.in_album",
    "Part of a complete album. Its {n} song stays.",
    f"{_PANEL} Under a kept copy.",
    plural="Part of a complete album. All {n} songs stay together.",
    fields={"n": "number"},
)
DUP_WHY_IN_ALBUM_PLAIN = Message(
    "duplicates.why.in_album_plain",
    "Part of a complete album, which stays together.",
    f"{_PANEL} Under a kept copy.",
)
DUP_WHY_BOTH = Message(
    "duplicates.why.both",
    "Better than the {format} on the album, so both stay.",
    f"{_PANEL} Under a kept copy that is not on the album.",
    fields={"format": "text"},
)
DUP_WHY_REPAIR = Message(
    "duplicates.why.repair",
    "BeatNeat repairs a small fault in this file when it removes the others. "
    "The sound stays the same.",
    f"{_PANEL} Under a kept copy.",
)

# The person's own choice ------------------------------------------------------------------------

DUP_WHY_WOULD_KEEP = Message(
    "duplicates.why.would_keep",
    "BeatNeat would keep this one.",
    f"{_PANEL} Under a removed copy, after the person chose another one. The reason follows.",
)
DUP_WHY_NOT_CHOSEN = Message(
    "duplicates.why.not_chosen", "You chose another copy.", f"{_PANEL} Under a removed copy."
)

# Whole albums -----------------------------------------------------------------------------------

DUP_WHY_SINGLE = Message(
    "duplicates.why.single",
    "A single song outside an album. Whole albums come first in your settings.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_SINGLE_BETTER = Message(
    "duplicates.why.single_better",
    "Better quality, but a single song outside an album. Whole albums come first in your settings.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_ALBUM_GOES = Message(
    "duplicates.why.album_goes",
    "Its whole album goes. The other copy of the album is better.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_ALBUM_SECOND = Message(
    "duplicates.why.album_second",
    "A second copy in the album's folder. The album keeps one.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_ALBUMS_FIRST = Message(
    "duplicates.why.albums_first",
    "Whole albums come first in your settings.",
    f"{_PANEL} Under a removed copy.",
)

# Why a copy goes: its sound ---------------------------------------------------------------------

DUP_WHY_SAME = Message(
    "duplicates.why.same", "Same quality.", f"{_PANEL} What decided follows: The folder decides."
)
DUP_WHY_SAME_AS = Message(
    "duplicates.why.same_as",
    "Same quality as the {format} you keep.",
    f"{_LOST} What decided follows: The folder decides.",
    fields={"format": "text"},
)
DUP_WHY_ABOUT = Message(
    "duplicates.why.about",
    "About the same quality.",
    f"{_PANEL} What decided follows: The folder decides.",
)
DUP_WHY_ABOUT_AS = Message(
    "duplicates.why.about_as",
    "About the same quality as the {format} you keep.",
    f"{_LOST} What decided follows: The folder decides.",
    fields={"format": "text"},
)
DUP_WHY_NOT_KNOWN = Message(
    "duplicates.why.not_known",
    "No difference in quality found yet.",
    f"{_PANEL} The audio is not fully analysed. What decided follows: The folder decides.",
)
DUP_WHY_MADE = Message(
    "duplicates.why.made",
    "Made from {source}, so it counts as one.",
    "Duplicates, a lossless file made from a lossy one. Example: Made from an MP3 file, so it "
    "counts as one.",
    fields={"source": "text"},
)
DUP_WHY_LOWER = Message(
    "duplicates.why.lower",
    "Lower quality than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_DRM = Message(
    "duplicates.why.drm",
    "Copy-protected, unlike the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_LOSSY = Message(
    "duplicates.why.lossy",
    "Leaves out some of the sound. The {format} you keep has all of it.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_DAMAGE = Message(
    "duplicates.why.damage",
    "More damage than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_DAMAGED_ONLY = Message(
    "duplicates.why.damaged_only",
    "Damaged, unlike the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_CHECK_FAILED = Message(
    "duplicates.why.check_failed",
    "Failed the damage check, unlike the {format} you keep.",
    f"{_LOST} The file could not be judged.",
    fields={"format": "text"},
)
DUP_WHY_UNUSUAL = Message(
    "duplicates.why.unusual",
    "The damage check found something unusual in this file.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_FAULT = Message(
    "duplicates.why.fault",
    "Has a small fault that the {format} you keep doesn't have.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_ERRORS = Message(
    "duplicates.why.errors",
    "More playback errors than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_WARNINGS = Message(
    "duplicates.why.warnings",
    "More irregular spots than the {format} you keep.",
    f"{_LOST} The file breaks the rules of its format in these places.",
    fields={"format": "text"},
)
DUP_WHY_SUM_WRONG = Message(
    "duplicates.why.sum_wrong",
    "Fails its built-in damage check, unlike the {format} you keep.",
    f"{_LOST} The check is the MD5 signature of a FLAC file.",
    fields={"format": "text"},
)
DUP_WHY_FAULTS_FIRST = Message(
    "duplicates.why.faults_first",
    "Faults count before the bit rate in your settings.",
    f"{_PANEL} Under a removed copy with the higher bit rate, after its fault.",
)
DUP_WHY_RATE_FIRST = Message(
    "duplicates.why.rate_first",
    "The bit rate counts before faults in your settings.",
    f"{_PANEL} Under a removed copy with fewer faults, after its lower bit rate.",
)
DUP_WHY_RATE_FAR = Message(
    "duplicates.why.rate_far",
    "Its bit rate is too far below the highest one here, {rate} kbps.",
    f"{_PANEL} Under a removed copy. The highest bit rate belongs to a third copy.",
    fields={"rate": "number"},
)
DUP_WHY_OTHER_BETTER = Message(
    "duplicates.why.other_better",
    "Another copy here is better at this step: {step}.",
    f"{_PANEL} Under a removed copy. Not the kept copy, but a third one was better. {{step}} is "
    "a step's name, such as Damage or Loudness.",
    fields={"step": "text"},
)
DUP_WHY_MISSING = Message(
    "duplicates.why.missing",
    "About {n} second of the song is missing.",
    f"{_PANEL} Under a removed copy.",
    plural="About {n} seconds of the song are missing.",
    fields={"n": "number"},
)
DUP_WHY_INCOMPLETE = Message(
    "duplicates.why.incomplete", "Parts of the song are missing.", f"{_PANEL} Under a removed copy."
)
DUP_WHY_CUT_END = Message(
    "duplicates.why.cut_end", "The end of the song is cut off.", f"{_PANEL} Under a removed copy."
)
DUP_WHY_CUT_START = Message(
    "duplicates.why.cut_start",
    "The start of the song is cut off.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_DROPOUTS = Message(
    "duplicates.why.dropouts",
    "More short breaks in the sound than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_GAPS = Message(
    "duplicates.why.gaps",
    "More silent gaps in the song than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_TONES = Message(
    "duplicates.why.tones",
    "Fewer high tones than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_TRULY = Message(
    "duplicates.why.truly",
    "The {format} you keep is truly lossless.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_FROM_KEPT = Message(
    "duplicates.why.from_kept",
    "This file was made from the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_ORIGINAL = Message(
    "duplicates.why.original",
    "As good as the {format} you keep, which is an original file.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_MONO = Message(
    "duplicates.why.mono",
    "Mono. The {format} you keep is stereo.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_DETAIL = Message(
    "duplicates.why.detail",
    "Less detail than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_PADDING = Message(
    "duplicates.why.padding",
    "Takes more space than its sound needs.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_RATE = Message(
    "duplicates.why.rate",
    "Lower bit rate than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_SOUNDS_LIKE = Message(
    "duplicates.why.sounds_like",
    "Says {said} kbps, but sounds like about {real}.",
    f"{_PANEL} Under a removed copy. Example: Says 320 kbps, but sounds like about 128.",
    fields={"said": "number", "real": "number"},
)
DUP_WHY_SAME_RATE = Message(
    "duplicates.why.same_rate",
    "At the same bit rate, the {format} you keep sounds better.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_LESS_RATE = Message(
    "duplicates.why.less_rate",
    "The {format} you keep sounds better, even at its lower bit rate.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_LOW_LOSSLESS = Message(
    "duplicates.why.low_lossless",
    "Unusually low bit rate for a lossless file.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_VARIABLE = Message(
    "duplicates.why.variable",
    "The {format} you keep makes better use of its size.",
    f"{_LOST} It has a variable bit rate.",
    fields={"format": "text"},
)
DUP_WHY_ENCODER = Message(
    "duplicates.why.encoder",
    "Made with a less trusted program than the {format} you keep.",
    f"{_LOST} The program is the encoder.",
    fields={"format": "text"},
)
DUP_WHY_REMADE = Message(
    "duplicates.why.remade",
    "Looks like it was made from a file of lower quality.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_CHECKSUM = Message(
    "duplicates.why.checksum",
    "Has no built-in damage check, unlike the {format} you keep.",
    f"{_LOST} The check is the MD5 signature of a FLAC file.",
    fields={"format": "text"},
)
DUP_WHY_QUIET = Message(
    "duplicates.why.quiet",
    "Much quieter than the other copies.",
    f"{_PANEL} Under a removed copy.",
)
DUP_WHY_CLIPPED = Message(
    "duplicates.why.clipped",
    "Distorted in loud parts, unlike the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_DYNAMIC = Message(
    "duplicates.why.dynamic",
    "Less difference between quiet and loud than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_OFFSET = Message(
    "duplicates.why.offset",
    "Has a recording fault that the {format} you keep doesn't have.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_LEVEL = Message(
    "duplicates.why.level",
    "The {format} you keep has the better loudness.",
    _LOST,
    fields={"format": "text"},
)
DUP_WHY_UNLIKE = Message(
    "duplicates.why.unlike",
    "Matches the other copies less closely than the {format} you keep.",
    _LOST,
    fields={"format": "text"},
)

# Why a copy goes: the sound is the same, something else decided ---------------------------------

DUP_WHY_BY_REPAIR = Message(
    "duplicates.why.by_repair",
    "This one needs a small repair.",
    f"{_PANEL} After Same quality.",
)
DUP_WHY_BY_REMASTER = Message(
    "duplicates.why.by_remaster", "The remastered version stays.", f"{_PANEL} After Same quality."
)
DUP_WHY_BY_FOLDER = Message(
    "duplicates.why.by_folder", "The folder decides.", f"{_PANEL} After Same quality."
)
DUP_WHY_BY_TAGS = Message(
    "duplicates.why.by_tags", "The reviewed tags decide.", f"{_PANEL} After Same quality."
)
DUP_WHY_BY_NAME = Message(
    "duplicates.why.by_name", "The file name decides.", f"{_PANEL} After Same quality."
)
DUP_WHY_BY_PATH = Message(
    "duplicates.why.by_path", "The shorter path decides.", f"{_PANEL} After Same quality."
)
DUP_WHY_BY_ORDER = Message(
    "duplicates.why.by_order",
    "The order from A to Z decides.",
    f"{_PANEL} After Same quality. Nothing else differs.",
)

# What is better about the kept copy -------------------------------------------------------------

DUP_WHY_IT_FREE = Message("duplicates.why.it_free", "It has no copy protection.", _AHEAD)
DUP_WHY_IT_LOSSLESS = Message(
    "duplicates.why.it_lossless", "It's lossless: all of the sound is there.", _AHEAD
)
DUP_WHY_IT_SOUND = Message("duplicates.why.it_sound", "It has fewer faults.", _AHEAD)
DUP_WHY_IT_COMPLETE = Message("duplicates.why.it_complete", "It's more complete.", _AHEAD)
DUP_WHY_IT_TONES = Message("duplicates.why.it_tones", "It has more high tones.", _AHEAD)
DUP_WHY_IT_TRULY = Message("duplicates.why.it_truly", "It's truly lossless.", _AHEAD)
DUP_WHY_IT_ORIGINAL = Message("duplicates.why.it_original", "It's an original file.", _AHEAD)
DUP_WHY_IT_STEREO = Message("duplicates.why.it_stereo", "It's in stereo.", _AHEAD)
DUP_WHY_IT_DETAIL = Message("duplicates.why.it_detail", "It has more detail.", _AHEAD)
DUP_WHY_IT_COMPACT = Message(
    "duplicates.why.it_compact", "It takes no more space than its sound needs.", _AHEAD
)
DUP_WHY_IT_RATE = Message("duplicates.why.it_rate", "It has the higher bit rate.", _AHEAD)
DUP_WHY_IT_BETTER = Message("duplicates.why.it_better", "It sounds better.", _AHEAD)
DUP_WHY_IT_VARIABLE = Message(
    "duplicates.why.it_variable", "It makes better use of its size.", _AHEAD
)
DUP_WHY_IT_ENCODER = Message(
    "duplicates.why.it_encoder", "It was made with a more trusted program.", _AHEAD
)
DUP_WHY_IT_CHECKSUM = Message(
    "duplicates.why.it_checksum", "It has a built-in damage check.", _AHEAD
)
DUP_WHY_IT_LOUDNESS = Message("duplicates.why.it_loudness", "It has the better loudness.", _AHEAD)
DUP_WHY_IT_CLOSEST = Message(
    "duplicates.why.it_closest", "It matches the other copies most closely.", _AHEAD
)
DUP_WHY_IT_READY = Message("duplicates.why.it_ready", "It needs no repair.", _AHEAD)
DUP_WHY_IT_REMASTER = Message("duplicates.why.it_remaster", "It's a remastered version.", _AHEAD)
DUP_WHY_IT_PREFERRED = Message(
    "duplicates.why.it_preferred", "It's in the folder you prefer.", _AHEAD
)
DUP_WHY_IT_ALBUM_FOLDER = Message(
    "duplicates.why.it_album_folder", "It's in the folder of its own album.", _AHEAD
)
DUP_WHY_IT_ARTIST_FOLDER = Message(
    "duplicates.why.it_artist_folder", "It's in the folder of its own artist.", _AHEAD
)
DUP_WHY_IT_FOLDER = Message("duplicates.why.it_folder", "It's in the better folder.", _AHEAD)
DUP_WHY_IT_TAGS = Message("duplicates.why.it_tags", "Its tags are reviewed.", _AHEAD)
DUP_WHY_IT_NAMED = Message("duplicates.why.it_named", "Its file name matches your naming.", _AHEAD)
DUP_WHY_IT_NAME = Message("duplicates.why.it_name", "It has the better file name.", _AHEAD)
DUP_WHY_IT_PATH = Message("duplicates.why.it_path", "It has the shorter path.", _AHEAD)
DUP_WHY_IT_ORDER = Message("duplicates.why.it_order", "It comes first from A to Z.", _AHEAD)
DUP_WHY_IT_ALBUM = Message("duplicates.why.it_album", "It's part of a complete album.", _AHEAD)
DUP_WHY_IT_KIND = Message("duplicates.why.it_kind", "It's the best copy of its kind.", _AHEAD)

# Every step -------------------------------------------------------------------------------------

DUP_WHY_COMPARED = Message(
    "duplicates.why.compared",
    "How the {n} {format} files were compared, from the top",
    "Duplicates, over the table of steps. Two or more files. Example: the 3 MP3 files.",
    fields={"n": "number", "format": "text"},
)
DUP_WHY_COMPARED_MIXED = Message(
    "duplicates.why.compared_mixed",
    "How the {n} copies were compared, from the top",
    "Duplicates, over the table of steps. Two or more copies of different formats.",
    fields={"n": "number"},
)
DUP_WHY_ALONE_LOSSLESS = Message(
    "duplicates.why.alone_lossless",
    "The {format} wasn't compared with them: it's the only lossless copy.",
    "Duplicates, under the table of steps.",
    fields={"format": "text"},
)
DUP_WHY_ALONE_LOSSY = Message(
    "duplicates.why.alone_lossy",
    "The {format} wasn't compared with them: it's the only lossy copy.",
    "Duplicates, under the table of steps.",
    fields={"format": "text"},
)
DUP_WHY_STEPS_CHOSEN = Message(
    "duplicates.why.steps_chosen",
    "You chose another copy. The steps show which one BeatNeat would keep.",
    "Duplicates, over the table of steps.",
)
DUP_WHY_STEPS_ALBUM = Message(
    "duplicates.why.steps_album",
    "Whole albums came first. The steps show how the copies compare on their own.",
    "Duplicates, over the table of steps.",
)
DUP_WHY_COLUMN_STEP = Message(
    "duplicates.why.column_step", "Step", "Duplicates, first column of the table of steps."
)
DUP_WHY_PICK = Message(
    "duplicates.why.pick",
    "BeatNeat's pick",
    "Duplicates, under a copy's name in the table of steps. The person chose another copy.",
)
DUP_WHY_LEFT = Message(
    "duplicates.why.left",
    "{n} copy out",
    "Duplicates, a step's result: so many copies left the comparison here. Keep it short.",
    plural="{n} copies out",
    fields={"n": "number"},
)
DUP_WHY_ALIKE = Message(
    "duplicates.why.alike", "Same", "Duplicates, a step's result. Keep it short."
)
DUP_WHY_ABOUT_ALIKE = Message(
    "duplicates.why.about_alike", "About the same", "Duplicates, a step's result. Keep it short."
)
DUP_WHY_NOTHING_FOUND = Message(
    "duplicates.why.nothing_found",
    "No difference found",
    "Duplicates, a step's result: not every copy is measured. Keep it short.",
)
DUP_WHY_DIFFERS = Message(
    "duplicates.why.differs", "Different", "Duplicates, a step's result. Keep it short."
)
DUP_WHY_LOST = Message(
    "duplicates.why.lost",
    "{value} (out)",
    "Duplicates, a copy's value where it left the comparison, for a screen reader.",
    fields={"value": "text"},
)

DUP_WHY_STEP_DRM = Message("duplicates.why.step_drm", "Copy protection", _STEP)
DUP_WHY_STEP_LOSSLESS = Message("duplicates.why.step_lossless", "Lossless", _STEP)
DUP_WHY_STEP_TRULY = Message(
    "duplicates.why.step_truly",
    "Truly lossless",
    f"{_STEP} No for a FLAC file that was made from an MP3 file.",
)
DUP_WHY_STEP_DAMAGE = Message("duplicates.why.step_damage", "Damage", _STEP)
DUP_WHY_STEP_MISSING = Message("duplicates.why.step_missing", "Missing parts", _STEP)
DUP_WHY_STEP_TONES = Message("duplicates.why.step_tones", "High tones up to", _STEP)
DUP_WHY_STEP_DETAIL = Message("duplicates.why.step_detail", "Detail", _STEP)
DUP_WHY_STEP_ENCODER = Message("duplicates.why.step_encoder", "Encoder", _STEP)
DUP_WHY_STEP_LOUDNESS = Message("duplicates.why.step_loudness", "Loudness", _STEP)
DUP_WHY_STEP_MATCH = Message("duplicates.why.step_match", "Match with the others", _STEP)
DUP_WHY_STEP_REPAIR = Message("duplicates.why.step_repair", "Needs a repair", _STEP)
DUP_WHY_STEP_PREFERRED = Message("duplicates.why.step_preferred", "Preferred folder", _STEP)
DUP_WHY_STEP_FOLDER = Message("duplicates.why.step_folder", "Folder fits the tags", _STEP)
DUP_WHY_STEP_TAGS = Message("duplicates.why.step_tags", "Tags", _STEP)
DUP_WHY_STEP_NAME = Message("duplicates.why.step_name", "File name", _STEP)
DUP_WHY_STEP_PATH = Message("duplicates.why.step_path", "Shorter path", _STEP)
DUP_WHY_STEP_ORDER = Message("duplicates.why.step_order", "Path from A to Z", _STEP)
DUP_WHY_STEP_KIND = Message(
    "duplicates.why.step_kind",
    "Best of its kind",
    "Duplicates list, what decided a group: the best lossless and the best lossy copy both stay.",
)

DUP_WHY_NONE = Message("duplicates.why.none", "None", _VALUE)
DUP_WHY_SMALL_FAULT = Message("duplicates.why.small_fault", "Small fault", _VALUE)
DUP_WHY_DAMAGED = Message("duplicates.why.damaged", "Damaged", _VALUE)
DUP_WHY_FAILED = Message(
    "duplicates.why.failed", "Check failed", f"{_VALUE} The damage check failed."
)
DUP_WHY_ODD = Message(
    "duplicates.why.odd", "Unusual", f"{_VALUE} The damage check found something unusual."
)
DUP_WHY_AS_REPAIRED = Message(
    "duplicates.why.as_repaired",
    "Small fault, counts as repaired",
    f"{_VALUE} BeatNeat can repair the fault without touching the sound.",
)
DUP_WHY_UNCHECKED = Message("duplicates.why.unchecked", "Not checked", _VALUE)
DUP_WHY_PLAY_ERRORS = Message(
    "duplicates.why.play_errors",
    "{n} error while playing",
    _VALUE,
    plural="{n} errors while playing",
    fields={"n": "number"},
)
DUP_WHY_PLAY_CLEAN = Message("duplicates.why.play_clean", "no errors while playing", _VALUE)
DUP_WHY_PLAY_EMPTY = Message("duplicates.why.play_empty", "no sound could be read", _VALUE)
DUP_WHY_PLAY_MISSING = Message(
    "duplicates.why.play_missing",
    "{seconds} seconds of sound missing",
    _VALUE,
    fields={"seconds": "number"},
)
DUP_WHY_SHORT_FRAME = Message("duplicates.why.short_frame", "last frame cut short", _VALUE)
DUP_WHY_WRONG_LENGTH = Message("duplicates.why.wrong_length", "wrong length in the header", _VALUE)
DUP_WHY_PLAY_REPAIR = Message(
    "duplicates.why.play_repair",
    "{fault}, a repair fixes it without changing the sound",
    _VALUE,
    fields={"fault": "text"},
)
DUP_WHY_PLAY_PAIR = Message(
    "duplicates.why.play_pair",
    "This copy ({here}) ranks below the copy you keep ({there}).",
    _LOST,
    fields={"here": "text", "there": "text"},
)
DUP_WHY_PLAY_WIN = Message(
    "duplicates.why.play_win",
    "This copy ({here}) ranks above the other copy ({there}).",
    _AHEAD,
    fields={"here": "text", "there": "text"},
)
DUP_WHY_PLAY_ALBUM = Message(
    "duplicates.why.play_album",
    "Playback check ({fault}).",
    _PANEL,
    fields={"fault": "text"},
)
DUP_WHY_ERROR_COUNT = Message(
    "duplicates.why.error_count",
    "{n} error",
    _VALUE,
    plural="{n} errors",
    fields={"n": "number"},
)
DUP_WHY_WARNING_COUNT = Message(
    "duplicates.why.warning_count",
    "{n} irregular spot",
    f"{_VALUE} Places where the file breaks the rules of its format.",
    plural="{n} irregular spots",
    fields={"n": "number"},
)
DUP_WHY_SUM_FAILED = Message(
    "duplicates.why.sum_failed",
    "Built-in check failed",
    f"{_VALUE} The MD5 signature of a FLAC file doesn't match its sound.",
)
DUP_WHY_BREAK_COUNT = Message(
    "duplicates.why.break_count",
    "{n} break",
    f"{_VALUE} Short breaks in the sound.",
    plural="{n} breaks",
    fields={"n": "number"},
)
DUP_WHY_GAP_COUNT = Message(
    "duplicates.why.gap_count",
    "{n} gap",
    f"{_VALUE} Silent gaps in the song.",
    plural="{n} gaps",
    fields={"n": "number"},
)
DUP_WHY_SECOND_COUNT = Message(
    "duplicates.why.second_count",
    "{n} second",
    f"{_VALUE} Missing from the song.",
    plural="{n} seconds",
    fields={"n": "number"},
)
DUP_WHY_END = Message("duplicates.why.end", "The end", f"{_VALUE} The end of the song is missing.")
DUP_WHY_START = Message(
    "duplicates.why.start", "The start", f"{_VALUE} The start of the song is missing."
)
DUP_WHY_IN_MONO = Message("duplicates.why.in_mono", "mono", f"{_VALUE} After 44.1 kHz.")
DUP_WHY_INSIDE = Message(
    "duplicates.why.inside",
    "{sound} in a {file} file",
    f"{_VALUE} The file claims more than it holds. Example: 16-bit, 44.1 kHz in a 24-bit, "
    "96 kHz file.",
    fields={"sound": "text", "file": "text"},
)
DUP_WHY_DISTORTED = Message(
    "duplicates.why.distorted",
    "{n} distorted spot a minute",
    f"{_VALUE} Clipping: the sound is cut off in loud parts.",
    plural="{n} distorted spots a minute",
    fields={"n": "number"},
)
DUP_WHY_DC_OFFSET = Message(
    "duplicates.why.dc_offset",
    "DC offset {value}",
    f"{_VALUE} A recording fault: the sound wave is not centred. Example: DC offset 0.05.",
    fields={"value": "text"},
)
DUP_WHY_LIKE_RATE = Message(
    "duplicates.why.like_rate",
    "sounds like {real} kbps",
    f"{_VALUE} After the encoder's name and a comma.",
    fields={"real": "number"},
)
DUP_WHY_NO_CHECKSUM = Message(
    "duplicates.why.no_checksum",
    "no built-in damage check",
    f"{_VALUE} After the encoder's name and a comma. The MD5 signature of a FLAC file is missing.",
)
DUP_WHY_COUNTS_AS = Message(
    "duplicates.why.counts_as",
    "{rate} kbps, counts as {real}",
    f"{_VALUE} A bit rate and what it is worth beside an MP3.",
    fields={"rate": "number", "real": "number"},
)
DUP_WHY_ON_ALBUM = Message("duplicates.why.on_album", "Album only", _VALUE)
DUP_WHY_ON_ARTIST = Message("duplicates.why.on_artist", "Artist only", _VALUE)
DUP_WHY_ELSEWHERE = Message(
    "duplicates.why.elsewhere", "Another album", f"{_VALUE} The folder of another album or artist."
)
DUP_WHY_IPOD = Message(
    "duplicates.why.ipod", "iPod folder", f"{_VALUE} A folder with scrambled names."
)
DUP_WHY_BACKUP = Message("duplicates.why.backup", "Backup folder", _VALUE)
DUP_WHY_STANDARD = Message("duplicates.why.standard", "Standard", _VALUE)
DUP_WHY_NEAR_STANDARD = Message(
    "duplicates.why.near_standard",
    "Nearly standard",
    f"{_VALUE} The file name holds the standard name and more.",
)
DUP_WHY_NOT_STANDARD = Message("duplicates.why.not_standard", "Not standard", _VALUE)
DUP_WHY_SPECIAL_SIGNS = Message(
    "duplicates.why.special_signs",
    "Special characters",
    f"{_VALUE} The file name has typographic characters.",
)
DUP_WHY_COPY_MARK = Message(
    "duplicates.why.copy_mark", "Marked as a copy", f"{_VALUE} The file name ends in (2) or Copy."
)
DUP_WHY_UNKNOWN = Message("duplicates.why.unknown", "Unknown", _VALUE)

# Why nothing is removed -------------------------------------------------------------------------

DUP_REFUSAL_KEPT_COPY_FLAWED = Message(
    "duplicates.refusal.kept_copy_flawed",
    "The copy that would stay has more damage. Choose which copy to keep before removing any.",
    "Duplicates. This built-in reason explains a comparison or refusal. Preserve technical keys.",
)
DUP_REFUSAL_KEPT_COPY_UNMEASURED = Message(
    "duplicates.refusal.kept_copy_unmeasured",
    "The sound of one or more copies has not been measured. Choose Analyse the audio "
    "before removing any copies.",
    "Duplicates. This built-in reason explains a comparison or refusal. Analyse the audio is "
    "the button duplicates.card.analyse.",
)


DUP_LAST_REMOVAL = Message(
    "duplicates.last_removal",
    "Last removal · {n} copy · {age}",
    "Duplicates, past removals.",
    plural="Last removal · {n} copies · {age}",
    fields={"n": "number", "age": "text"},
)
DUP_HISTORY_UNDO = Message(
    "duplicates.history_undo",
    "Undo…",
    "Duplicates, past removals.",
)
DUP_HISTORY_TIME = Message(
    "duplicates.history_time",
    "When",
    "Duplicates, past removals.",
)
DUP_HISTORY_SONGS = Message(
    "duplicates.history_songs",
    "Songs",
    "Duplicates, past removals.",
)
DUP_HISTORY_COUNT = Message(
    "duplicates.history_count",
    "Copies",
    "Duplicates, past removals.",
)
DUP_HISTORY_STATE = Message(
    "duplicates.history_state",
    "What happened",
    "Duplicates, past removals.",
)
DUP_HISTORY_HERE = Message(
    "duplicates.history_here",
    "No copies removed yet. Each removal will show the songs, date and whether you can Undo it.",
    "Duplicates, past removals.",
)
DUP_HISTORY_RESTORED = Message(
    "duplicates.history_restored",
    "Restored",
    "Duplicates, past removals.",
)
DUP_HISTORY_BIN = Message(
    "duplicates.history_bin",
    "Restore from the {trash}",
    "Duplicates, past removals.",
    fields={"trash": "text"},
)
DUP_HISTORY_UNKNOWN = Message(
    "duplicates.history_unknown",
    "No recovery copy recorded",
    "Duplicates, past removals.",
)
DUP_HISTORY_OLDER = Message(
    "duplicates.history_older",
    "Older removals",
    "Duplicates, past removals.",
)
DUP_HISTORY_NEWER = Message(
    "duplicates.history_newer",
    "Newer removals",
    "Duplicates, past removals.",
)
DUP_HISTORY_FAILED = Message(
    "duplicates.history_failed",
    "Could not read past removals. Open Past removals to try again.",
    "Duplicates, past removals.",
)
DUP_HISTORY_RECHECK = Message(
    "duplicates.history_recheck",
    "What would BeatNeat keep today?",
    "Duplicates, past removals.",
)
DUP_HISTORY_BACK = Message(
    "duplicates.history_back",
    "Show past removals",
    "Duplicates, past removals.",
)
DUP_HISTORY_FOLDER = Message(
    "duplicates.history_folder",
    "Recovery folder",
    "Duplicates, past removals.",
)

DUP_PAST_NONE = Message(
    "duplicates.past.none",
    "No suggested changes yet. Compare again to check earlier removals.",
    "Duplicates, review copies and past removals.",
)

DUP_PAST_PENDING_EMPTY = Message(
    "duplicates.past.pending_empty",
    "No suggested changes are waiting for review. Compare again to check earlier removals.",
    "Duplicates, review copies and past removals.",
)

DUP_PAST_ALL_EMPTY = Message(
    "duplicates.past.all_empty",
    "Compare again to see which copies BeatNeat would keep today.",
    "Duplicates, review copies and past removals.",
)

DUP_PAST_EMPTY = Message(
    "duplicates.past.empty",
    "No suggested changes match this filter.",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_FILTER = Message(
    "duplicates.swaps.filter",
    "Which suggested changes to show",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_PROPOSALS = Message(
    "duplicates.swaps.proposals",
    "Suggested changes",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_READ = Message(
    "duplicates.swaps.read",
    "Reading suggested changes…",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_FIND = Message(
    "duplicates.swaps.find",
    "Compare again",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_FIND_TIP = Message(
    "duplicates.swaps.find_tip",
    "Check earlier removals without changing files. A large library can take several minutes.",
    "Duplicates, review copies and past removals.",
)

DUP_SWAPS_INTRO = Message(
    "duplicates.swaps.intro",
    "Check which copies BeatNeat would keep today. Review any changes before applying them.",
    "Duplicates, review copies and past removals.",
)


DUP_KEPT_FILTER = Message(
    "duplicates.kept_filter",
    "Nothing to remove",
    "Duplicates, group filters and comparison.",
)
DUP_NO_ACTIONS = Message(
    "duplicates.no_actions",
    "No copies to remove in this view. Choose Nothing to remove to see which copies stay and why.",
    "Duplicates, group filters and comparison.",
)
DUP_CHECK_FIRST = Message(
    "duplicates.check_first",
    "{n} possible group. Compare to see which copies you can remove.",
    "Duplicates, group filters and comparison.",
    plural="{n} possible groups. Compare to see which copies you can remove.",
    fields={"n": "number"},
)
DUP_ALBUM_HINT = Message(
    "duplicates.album_hint",
    "To compare two formats as one album, review Keep one copy in Settings, then compare "
    "again. This setting affects the whole library.",
    "Duplicates, group filters and comparison.",
)

DUP_PAGE_INTRO = Message(
    "duplicates.page.intro",
    "Compare copies without changing files. The first comparison can take several minutes "
    "on a large library. Comparing again is faster when files are unchanged.",
    "Duplicates, review copies and past removals.",
)

DUP_PAGE_NOT_YET = Message(
    "duplicates.page.not_yet",
    "Compare to check for copies.",
    "Duplicates, review copies and past removals.",
)

DUP_FILTER_NO_FACTS = Message(
    "duplicates.filter.no_facts",
    "Plex not read yet",
    "Duplicates, review copies and past removals.",
)


DUP_FORMAT_SETTINGS = Message(
    "duplicates.format_settings",
    "Review format settings…",
    "Duplicates, a group kept whole.",
)


DUP_PREP_READ = Message(
    "duplicates.prep_read",
    "Reading the library",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_FILES = Message(
    "duplicates.prep_files",
    "Checking file details",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_MATCH = Message(
    "duplicates.prep_match",
    "Finding possible copies",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_COUNT = Message(
    "duplicates.prep_count",
    "Counting groups",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_HOLD = Message(
    "duplicates.prep_hold",
    "Paused while preparing the comparison. Choose Continue to resume.",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_PLEX = Message(
    "duplicates.prep_plex",
    "Updating Plex",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_DONE = Message(
    "duplicates.prep_done",
    "Finishing the removal",
    "Duplicates, progress during comparison and removal.",
)
DUP_PREP_PROGRESS = Message(
    "duplicates.prep_progress",
    "{stage} · {line}",
    "Duplicates, progress during comparison and removal.",
    fields={"stage": "text", "line": "text"},
)


DUP_LISTEN_BADGE = Message(
    "duplicates.listen_badge",
    "Check by ear",
    "A group has both lossless and lossy copies. The ranking cannot prove sound quality.",
)
DUP_BY_EAR = Message(
    "duplicates.by_ear",
    "Check by ear before removing copies. A lossless file can come from a lossy one. The "
    "format alone does not prove it sounds better.",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
)
DUP_PLEX_UNKNOWN = Message(
    "duplicates.plex_unknown",
    "Plex not read",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
)
DUP_PLEX_SAVED = Message(
    "duplicates.plex_saved",
    "Saved in Plex · {facts}",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
    fields={"facts": "text"},
)
DUP_PRINT_GAP = Message(
    "duplicates.print_gap",
    "{n} song couldn't be compared because it has no fingerprint.",
    "Songs excluded from comparison for lack of a fingerprint.",
    plural="{n} songs couldn't be compared because they have no fingerprint.",
    fields={"n": "number"},
)
DUP_PRINT_TIME = Message(
    "duplicates.print_time",
    "Making fingerprints takes {time}.",
    "Time based on earlier runs.",
    fields={"time": "text"},
)
DUP_MISSING_PRINTS = Message(
    "duplicates.missing_prints",
    "Make the missing fingerprint ({n})",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
    plural="Make the {n} missing fingerprints",
    fields={"n": "number"},
)
DUP_MISSING_ACTION = Message(
    "duplicates.missing_action",
    "fingerprint the selected tracks",
    "Action in the question about sending a fingerprint request to the library server.",
)
DUP_MISSING_RETRY = Message(
    "duplicates.missing_retry", "Fingerprint", "Retry the fingerprint request."
)
DUP_MISSING_WAIT = Message(
    "duplicates.missing_wait",
    "Checking which songs still need fingerprints…",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
)
DUP_MISSING_FAILED = Message(
    "duplicates.missing_failed",
    "Could not check the missing fingerprints. Check the library again.",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
)
DUP_MISSING_CHANGED = Message(
    "duplicates.missing_changed",
    "The songs have changed. Check again before making fingerprints.",
    "Duplicates and fingerprint look-alikes, comparison evidence.",
)
DUP_FILTER_MATCHING = Message(
    "duplicates.filter.matching",
    "{matching} of {total}",
    "Groups matching the search and filters out of all groups in this entry.",
    fields={"matching": "number", "total": "number"},
)
DUP_FILTER_SKIPPED_MATCHING = Message(
    "duplicates.filter.skipped_matching",
    "Skipped ({counts})",
    "Skipped groups matching the current filters out of all skipped groups.",
    fields={"counts": "text"},
)
DUP_FILTER_HIDDEN = Message(
    "duplicates.filter_hidden",
    "These filters hide {groups} ({filters}).",
    "Duplicates, filter and past removals.",
    fields={"groups": "text", "filters": "text"},
)
DUP_HISTORY_PART = Message(
    "duplicates.history_part",
    "Restored {done} · Available for Undo {left}",
    "Duplicates, filter and past removals.",
    fields={"done": "number", "left": "number"},
)
DUP_HISTORY_UNDO_COUNT = Message(
    "duplicates.history_undo_count",
    "Undo ({count})…",
    "Duplicates, past removals.",
    fields={"count": "number"},
)


DUP_FIND_REMOVAL = Message(
    "duplicates.find_removal",
    "Find a removed song",
    "duplicates. Local picker label.",
)
DUP_FIND_PAIR = Message(
    "duplicates.find_pair",
    "Find a saved pair by file name or path",
    "duplicates. Local picker label.",
)

DUP_APART_FILES = Message(
    "duplicates.apart_files",
    "Choose 2 to 30 different copies from one group.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEEP_FILES = Message(
    "duplicates.keep_files",
    "Choose up to 30 different copies to keep in each selected group.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEPT_HERE = Message(
    "duplicates.kept_here",
    "You chose to keep these copies.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEPT_GROUP = Message(
    "duplicates.kept_group",
    "You changed this group. Review it on its own.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEPT_ALL = Message(
    "duplicates.kept_all",
    "All copies stay.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEPT_ALBUM = Message(
    "duplicates.kept_album",
    "The whole album stays together.",
    "Duplicates, copies you choose to keep.",
)

DUP_KEEP_AGAIN = Message(
    "duplicates.keep_again",
    "The saved copies changed. Check them again.",
    "Duplicates, copies you choose to keep.",
)

DUP_TICK_HINT = Message(
    "duplicates.tick.hint",
    "Untick a file to keep it.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_ON = Message(
    "duplicates.tick.on",
    "Remove, ticked, {file}",
    "Duplicates, files to keep or remove.",
    fields={"file": "text"},
)
DUP_TICK_OFF = Message(
    "duplicates.tick.off",
    "Remove, unticked, {file}",
    "Duplicates, files to keep or remove.",
    fields={"file": "text"},
)
DUP_TICK_COUNTS = Message(
    "duplicates.tick.counts",
    "Keep {keep} · Remove {remove} · Frees {size}",
    "Duplicates, files to keep or remove.",
    fields={"keep": "number", "remove": "number", "size": "text"},
)
DUP_TICK_ZERO = Message(
    "duplicates.tick.zero",
    "Keep {keep} · nothing to remove",
    "Duplicates, files to keep or remove.",
    fields={"keep": "number"},
)
DUP_TICK_BOTH = Message(
    "duplicates.tick.both",
    "Keep both files",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_ALL = Message(
    "duplicates.tick.all",
    "Keep all {n} files",
    "Duplicates, files to keep or remove.",
    fields={"n": "number"},
)
DUP_TICK_AGAIN = Message(
    "duplicates.tick.again",
    "Don\u2019t suggest copy {number} again",
    "Duplicates, files to keep or remove.",
    fields={"number": "number"},
)
DUP_TICK_THESE = Message(
    "duplicates.tick.these",
    "Don\u2019t suggest these {n} files again",
    "Duplicates, files to keep or remove.",
    fields={"n": "number"},
)
DUP_TICK_SAVE = Message(
    "duplicates.tick.save",
    "Saved when you remove the other copies. Clear this to keep them only this time.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_ONCE = Message(
    "duplicates.tick.once",
    "Clear this to skip them only this time.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_TOTAL = Message(
    "duplicates.tick.total",
    "Remove · {count} of {total} ticked",
    "Duplicates, files to keep or remove.",
    fields={"count": "number", "total": "number"},
)
DUP_TICK_NONE = Message(
    "duplicates.tick.none",
    "Remove · none ticked",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_STAYS = Message(
    "duplicates.tick.stays",
    "You keep it. Its places in playlists stay.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_FOLLOWS = Message(
    "duplicates.tick.follows",
    "What follows",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_READING = Message(
    "duplicates.tick.reading",
    "Checking playlists, stars and plays…",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_CHANGED = Message(
    "duplicates.tick.changed",
    "You changed the list. BeatNeat shows the new list before it removes anything.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_BADGE = Message(
    "duplicates.tick.badge",
    "Changed",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_CHANGE = Message(
    "duplicates.tick.change",
    "Change the list",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_ALBUM = Message(
    "duplicates.tick.album",
    "An album stays or goes as a whole. Untick one song and all stay.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_STEP = Message(
    "duplicates.tick.step",
    "T ticks or unticks the selected copy. Space plays it.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_FORGET = Message(
    "duplicates.tick.forget",
    "Forget this entry",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_PAIRS = Message(
    "duplicates.tick.pairs",
    "Saved pairs",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_SAVED = Message(
    "duplicates.tick.saved",
    "Forget an entry to let the next comparison suggest it again.",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_SHOW = Message(
    "duplicates.tick.show",
    "Show these groups",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_LIST = Message(
    "duplicates.tick.list",
    "Files that stay",
    "Duplicates, files to keep or remove.",
)
DUP_TICK_FILES = Message(
    "duplicates.tick.files",
    "{n} file kept",
    "Duplicates, files to keep or remove.",
    plural="{n} files kept",
    fields={"n": "number"},
)
DUP_TICK_FAILED = Message(
    "duplicates.tick.failed",
    "The files have been moved, but BeatNeat couldn\u2019t save your choice. Check Saved pairs.",
    "Duplicates, files to keep or remove.",
)

DUP_BACK_CHECK = Message(
    "duplicates.back.check",
    "Checking recovery copies",
    "Duplicates, Past removals.",
)

DUP_BACK_RESTORED = Message(
    "duplicates.back.restored",
    "{count} restored",
    "Duplicates, Past removals.",
    fields={"count": "number"},
)

DUP_BACK_READY = Message(
    "duplicates.back.ready",
    "{count} can come back",
    "Duplicates, Past removals.",
    fields={"count": "number"},
)

DUP_BACK_BIN = Message(
    "duplicates.back.bin",
    "{count} in the {trash}",
    "Duplicates, Past removals.",
    fields={"count": "number", "trash": "text"},
)

DUP_BACK_MISSING = Message(
    "duplicates.back.missing",
    "{count} unavailable",
    "Duplicates, Past removals.",
    fields={"count": "number"},
)

DUP_BACK_FOLDER = Message(
    "duplicates.back.folder",
    "In the recovery folder",
    "Duplicates, Past removals.",
)

DUP_BACK_OTHER = Message(
    "duplicates.back.other",
    "Undo the other {count}…",
    "Duplicates, Past removals.",
    fields={"count": "number"},
)

DUP_BACK_UNDO = Message(
    "duplicates.back.undo",
    "Undo {count}…",
    "Duplicates, Past removals.",
    fields={"count": "number"},
)

DUP_BACK_FILES = Message(
    "duplicates.back.files",
    "Show files",
    "Duplicates, Past removals.",
)

DUP_GRID_KEEP = Message(
    "duplicates.grid.keep",
    "You keep",
    "Duplicates, comparing copies.",
)

DUP_GRID_CHOOSE = Message(
    "duplicates.grid.choose",
    "Choose a kept copy to compare",
    "Duplicates, comparing copies.",
)

DUP_GRID_PREV = Message(
    "duplicates.grid.prev",
    "Previous copy",
    "Duplicates, comparing copies.",
)

DUP_GRID_NEXT = Message(
    "duplicates.grid.next",
    "Next copy",
    "Duplicates, comparing copies.",
)

DUP_GRID_POSITION = Message(
    "duplicates.grid.position",
    "{proof} · Copy {index} of {total}",
    "Duplicates, comparing copies.",
    fields={"proof": "text", "index": "number", "total": "number"},
)

DUP_GRID_SOUND = Message(
    "duplicates.grid.sound",
    "Sound",
    "Duplicates, comparing copies.",
)

DUP_GRID_COMMON = Message(
    "duplicates.grid.common",
    "The same in both",
    "Duplicates, comparing copies.",
)

DUP_GRID_ALBUM = Message(
    "duplicates.grid.album",
    "This {n} file goes",
    "Duplicates, comparing copies.",
    plural="These {n} files go",
    fields={"n": "number"},
)

DUP_GRID_NUMBER = Message(
    "duplicates.grid.number",
    "No.",
    "Duplicates, comparing copies.",
)

DUP_GRID_CHANGED = Message(
    "duplicates.grid.changed",
    "You changed the list.",
    "Duplicates, comparing copies.",
)

DUP_GRID_AFTER = Message(
    "duplicates.grid.after",
    "BeatNeat shows the new list before it removes anything.",
    "Duplicates, comparing copies.",
)

DUP_ASK_GO = Message(
    "duplicates.ask.go",
    "Files that go",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_GROUPS = Message(
    "duplicates.ask.groups",
    "groups",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_FREED = Message(
    "duplicates.ask.freed",
    "freed",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_RANGE = Message(
    "duplicates.ask.range",
    "1 to {count} of {total}",
    "Duplicates, review before removing copies and saved pairs.",
    fields={"count": "number", "total": "number"},
)

DUP_ASK_FILES = Message(
    "duplicates.ask.files",
    "Files",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_SAVED = Message(
    "duplicates.ask.saved",
    "Saved",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_INTRO = Message(
    "duplicates.ask.intro",
    "Files you keep although BeatNeat sees them as copies. "
    "It does not suggest them again while the music in them stays the same.",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_FIND = Message(
    "duplicates.ask.find",
    "Find by file name or folder",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_ONE = Message(
    "duplicates.ask.one",
    "file goes",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_SEVERAL = Message(
    "duplicates.ask.several",
    "files go",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_EMPTY = Message(
    "duplicates.ask.empty",
    "No saved pairs.",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_ASK_READING = Message(
    "duplicates.ask.reading",
    "Reading saved pairs…",
    "Duplicates, review before removing copies and saved pairs.",
)

DUP_BACK_CANCELLED = Message(
    "duplicates.back.cancelled",
    "Check cancelled. Open Past removals again to check the copies.",
    "Duplicates, Past removals.",
)
