"""What the Help card says first (0.8.59): an answer, three things to know, and setting facts.

The Help panel (``ui/help_panel.py``) opens every page answer first:

* a topic: one sentence that answers "what is this and what do I do?", three things to know and a
  short line its card shows where another page links it (``TOPIC_CARDS``). Each is written from
  the topic's own Help intro and its section of the full guide, in plain words, with no
  operation names; ``tests/ui/test_v0859_help_card.py`` keeps one for every topic;
* a setting: the first sentence of its informational's "What it decides" (``setting_answer``),
  its value now, its default and its starting profile's value (``setting_values``), its choices
  with the current one marked (``choice_parts``) and the settings it works with
  (``works_with``).

``plain_prose`` reads an informational without the names scripts use (setting keys and
operations between backticks): a parenthesis that only names them goes, a setting key in the
running text becomes the setting's name. The names stay one fold away, under For scripts.
Nothing here reads a database or a file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import Any

from beatneat.application.settings_presets import PROFILE_FIELDS, preset, preset_value
from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS
from beatneat.config import UserSettings
from beatneat.ui import messages_activity, messages_write_safety
from beatneat.ui import messages_help_routes as routes
from beatneat.ui import messages_settings_overviews as overview_words
from beatneat.ui import review_messages as words
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SettingReference
from beatneat.ui.guide_tasks import TASKS
from beatneat.ui.setting_details.model import SettingDetails, SettingOption


@dataclass(frozen=True, slots=True)
class TopicCard:
    """The start of a topic's Help page."""

    # One sentence: what this is and what to do.
    answer: str
    # Three things to know, one short sentence each.
    points: tuple[str, str, str]
    # The line under the topic's title where another page links it.
    blurb: str


def _card(answer: str, points: tuple[str, str, str], blurb: str) -> TopicCard:
    return TopicCard(answer, points, blurb)


# Every topic's card, written from its Help intro and its section of the full guide.
TOPIC_CARDS: dict[str, TopicCard] = {
    "overview": _card(
        "BeatNeat finds what is wrong with your music files and proposes corrections.",
        (
            "Nothing changes until you approve and apply.",
            "Full file backup (the default) keeps originals for Undo.",
            "Scanning, fingerprinting and lookups never change audio files.",
        ),
        "From scan to Undo: what BeatNeat does.",
    ),
    "library": _card(
        "Choose the folders that hold your music, then press Scan now.",
        (
            "Scanning only reads files.",
            "The State column says how far each track has come.",
            "The bar above the table acts on the tracks you select.",
        ),
        "Your folders and tracks; scanning only reads.",
    ),
    "fingerprinting": _card(
        "A fingerprint identifies a recording by its sound, whatever its tags say.",
        (
            "It is computed on this PC with Chromaprint's fpcalc.",
            "No audio is uploaded by this step.",
            "It is acoustic evidence, not proof that two files are identical.",
        ),
        "Identify a recording by its sound.",
    ),
    "audio-integrity": _card(
        "The audit checks each file's structure, parser facts and duration without changing it.",
        (
            "Tools > Integrity check takes a selection, a folder or the whole library.",
            "Pass, Attention and Fail hold only until the file changes.",
            "Findings never authorize a repair or a deletion by themselves.",
        ),
        "Read-only checks of each file's structure.",
    ),
    "damaged-sources": _card(
        "A file with damage a tag write cannot fix is kept for manual review and never written "
        "automatically.",
        (
            "Review > Damaged sources lists each one with what its audit found.",
            "Approved, a file is repaired first when a repair can fix it, else skipped.",
            "Attention notes alone never make a source damaged.",
        ),
        "Files kept aside for manual review.",
    ),
    "lossless-conversion": _card(
        "WAV and SHN files can become FLAC files whose decoded audio is proven identical.",
        (
            "WAV files can be tagged in place instead. SHN files need the conversion.",
            "The FLAC is kept only when it decodes to exactly the same samples.",
            "The original moves to the recovery folder, never deleted, and Undo restores it.",
        ),
        "WAV and SHN to FLAC, proven identical.",
    ),
    "providers": _card(
        "Online lookups send a fingerprint and tags, never the audio, to AcoustID and MusicBrainz.",
        (
            "They are off until you allow them.",
            "Requests are bounded and rate-limited.",
            "Credentials and audio are never stored in the cache.",
        ),
        "AcoustID and MusicBrainz, off until you allow them.",
    ),
    "review": _card(
        words.HELP_ANSWER.text,
        (
            words.HELP_RECORDING.text,
            words.HELP_KEEP.text,
            words.HELP_SAFE.text,
        ),
        words.HELP_BLURB.text,
    ),
    "reviewer-decisions": _card(
        "A reviewer decision records what you decided about a track so that it holds.",
        (
            "It follows the track through renames and survives new research.",
            "It leads Full Auto.",
            "Nothing is written to the files.",
        ),
        "What Approve, Keep as is and Skip record.",
    ),
    "plex": _card(
        "BeatNeat can tell your Plex server about the files it changed.",
        (
            "Plex then shows the new tags and covers.",
            "The files stay the authority.",
            "Plex's library-wide metadata agent settings stay as they are.",
        ),
        "Tell Plex about the files that changed.",
    ),
    # 0.8.63: the design's answer-first card for the Other media servers topic.
    "media-servers": _card(
        "BeatNeat keeps JRiver and Kodi up to date when it renames, moves or rewrites files.",
        (
            "JRiver's entries and Kodi's songs keep their ratings and plays.",
            routes.CHECK_UNDO.text,
            "Jellyfin, Emby and Navidrome are told which files changed.",
        ),
        "Keep JRiver, Kodi and other media servers up to date.",
    ),
    "deep-research": _card(
        "Deep Research works out tracks that ordinary fingerprint identification left "
        "unresolved, from their file names and tags.",
        (
            "Select up to 256 Library rows and choose Deep research.",
            "Online lookup and MusicBrainz must be on; no AcoustID API key is needed.",
            "Results are Review proposals; nothing is written.",
        ),
        "When a proposal needs a harder look.",
    ),
    "apply": _card(
        "Apply writes the changes you approved.",
        (
            "Each file is backed up and checked before and after the write.",
            "By default, Apply asks before writing. Show every change opens the full list.",
            "Activity can undo a stopped batch when all its backups are kept.",
        ),
        "Check the changes and follow Apply in Activity.",
    ),
    "albums": _card(
        "Albums shows your library as covers, opened on the albums whose covers need attention.",
        (
            "Each tile has at most one badge; Details says why in one sentence.",
            "Choose a cover… opens Write a cover for the album's files.",
            "Nothing changes until you confirm.",
        ),
        "Find the albums whose covers need attention.",
    ),
    "cover-only": _card(
        "Write a cover compares and writes front covers for the tracks and albums you select.",
        (
            "Choose an image file, a URL, a saved picture or a cover found by searching.",
            "Preview shows the sizes and the files that will change.",
            "Write… asks first and shows which files you can undo.",
        ),
        "Compare and write front covers.",
    ),
    "cover-facts": _card(
        "Read cover facts reads what each track's embedded picture is, so Albums can show small "
        "and mixed covers.",
        (
            "Only the tags are read; no file changes.",
            "A track whose file changed is read again; the others are skipped.",
            "Pause and Continue keep what was read; Cancel asks first.",
        ),
        "Read each embedded picture's size and type.",
    ),
    "trim-songs": _card(
        "Trim song starts and ends finds long silence, and parts of other songs on radio "
        "recordings, and cuts them off when you say so.",
        (
            "Looking changes no file. Select a song to see and hear where it would be cut.",
            "Trim selected… shows every cut and asks first; Undo puts the originals back.",
            "When the library has another copy, compare the two or keep the clean one first.",
        ),
        "Cut silence and other songs off a song's start and end.",
    ),
    "split-albums": _card(
        "Split albums into songs makes one FLAC file for each song of an album that is one long "
        "file with a cue sheet.",
        (
            "Looking changes no file. You see every song, and can change its title and file name.",
            "Split asks first. Then all songs are written, or none, without any loss.",
            "The big file stays unless you tick to move it. Undo takes the songs away again.",
        ),
        "Get the songs out of an album in one file.",
    ),
    "duplicates": _card(
        "Duplicates shows the copies of one recording side by side, the kept copy first.",
        (
            "Copies are grouped only with proof that they hold one recording.",
            "Remove asks once; copies go to the Recycle Bin or the recovery folder, never deleted.",
            "Plex ratings, plays and playlist entries go to the kept copy.",
        ),
        "Copies of one recording, side by side.",
    ),
    "activity": _card(
        "Activity lists one row per thing you did, newest first, in your local time.",
        (
            "Full file backup (the default) keeps the originals for Undo.",
            "Revoke withdraws approvals not applied yet.",
            messages_activity.UNDO_HELP.text,
        ),
        "Every change, newest first, with Undo when available.",
    ),
    "tools": _card(
        routes.TOOLS.text.partition(".")[0] + ".",
        (routes.FINDINGS.text, routes.MOVED.text, routes.WORKSHOP.text),
        "Maintenance tools that audit first.",
    ),
    "tool-artist-names": _card(
        "Artist names gives each artist one spelling across your files and Plex.",
        (
            "Check finds artists spelled more than one way and marks the spelling to use.",
            "Click another spelling to use that one. Aliases and typos wait for your tick.",
            "Undo restores files with kept backups. A Plex artist merge stays.",
        ),
        "One spelling per artist.",
    ),
    "tool-release-ids": _card(
        "Release IDs repairs MusicBrainz identifiers left from an album a file was on before.",
        (
            "Left alone, they can make Plex group a file with the wrong album.",
            "A repair fills in missing identifiers and replaces old ones if the release changes.",
            "Undo restores the files when the backups are kept.",
        ),
        "Old album identifiers, repaired.",
    ),
    "tool-credits": _card(
        "Credits writes back, exactly, the credits an older write dropped or joined.",
        (
            "Older writes could drop people or join several names into one value.",
            "A repair needs evidence of the original credits.",
            "Undo restores the files when the backups are kept.",
        ),
        "Dropped or joined credits, written back.",
    ),
    "tool-genres": _card(
        "Genres repairs junk, missing and misspelled genres with the real genre.",
        (
            "Tick the kinds of fixes to repair, or look at a group and choose its tracks' genres.",
            "The real genre comes from MusicBrainz first, then the earliest backup, then a "
            "mirror copy.",
            "Activity offers Undo for a batch when its backups are kept.",
        ),
        "Junk and missing genres, repaired.",
    ),
    "tool-backup-compare": _card(
        "Compare with backup copies shows whether any music is missing from the Library.",
        (
            "It looks in the Library for every file of each backup copy; the check only reads.",
            "Missing files show by album, with what can come back.",
            "Restore brings files back from the recovery folder after one confirmation. "
            "It has an Undo.",
        ),
        "Is any music missing from the Library?",
    ),
    "tool-comment-frames": _card(
        "Copied comments removes second comments an older write copied from the old-style one.",
        (
            "Only copies a write is proven to have added are removed.",
            "The old-style (ID3v1) comment stays.",
            "Undo restores the files when the backups are kept.",
        ),
        "Copied comments, removed.",
    ),
    "history": _card(
        "All journal entries holds every decision and every transaction step.",
        (
            "Times are local.",
            "The journal never authorizes a write.",
            "Opening or refreshing it never retries a write.",
        ),
        "Every decision and step, in the journal.",
    ),
    "analytics": _card(
        "Analytics shows your library in charts.",
        (
            "Every bar opens the tracks it counts in Library.",
            "Ctrl+click (Cmd+click on a Mac) selects several bars. Every chart has a table.",
            "In Genre explorer, choose Owned & played and Played in to compare each year's "
            "plays with the tracks you own. You can pause and continue a full Plex plays read.",
        ),
        "Your library in charts.",
    ),
    "review-in-a-browser": _card(
        "Review in a browser lets a browser on this computer read Review, and decide it if you "
        "allow that.",
        (
            "It signs in through BeatNeat and never receives the API token.",
            "You can allow decisions and Apply separately. Apply needs a backup for each file.",
            "A proposal that changed meanwhile records nothing until you read it again.",
        ),
        "Read and decide Review in a browser.",
    ),
    "assistant": _card(
        "Ask the Assistant about your library in plain words.",
        (
            "It reads and proposes; it never changes files, tags, Plex or settings.",
            "Research starts only when you click.",
            "Nothing is sent until you choose a provider and confirm what may be sent.",
        ),
        "Ask about your library in plain words.",
    ),
    "plugins": _card(
        "Plugins are reviewed programs that add evidence, checks and reports and propose "
        "changes into Review.",
        (
            "Install… shows every permission first; network hosts start unticked.",
            "Their proposals carry a plugin badge and are never approved automatically.",
            "Run… runs one with Pause, Continue and Cancel; Plugins allowed is off by default.",
        ),
        "Reviewed plugins that only propose.",
    ),
    "plugin-authoring": _card(
        "Write a plugin from a template, check it, pack it and have it reviewed.",
        (
            "Start from an example in examples/plugins, on the SDK.",
            "plugin check runs it once on synthetic tracks, with no network.",
            "Only the project's designated reviewer signs the reviewed list.",
        ),
        "Templates, check, pack and the reviewer step.",
    ),
    "business-logic": _card(
        "How it works lists the rules BeatNeat uses to identify, research, decide, write and "
        "synchronize.",
        (
            "Each rule names the setting that governs it, one click away.",
            "Evidence stages never change media.",
            "Every write needs explicit authority, a verified backup and a journal.",
        ),
        "The rules, with the setting behind each.",
    ),
    "settings-details": _card(
        "Settings in detail explains every setting in full.",
        (
            "Each choice and its concrete effect, the default and why.",
            "The settings it works with and when to change it.",
            "What never changes, whatever the value.",
        ),
        "Every setting in full.",
    ),
    "settings": _card(
        words.HELP_SETTINGS_OVERVIEW.text,
        (
            words.TRY_HELP.text + " " + overview_words.SAVE_PROFILE.text,
            overview_words.OVERVIEW_HELP.text,
            messages_write_safety.WRITES_HELP.text
            + " "
            + messages_write_safety.RESPONSE.text
            + " · "
            + messages_write_safety.SPACE_HELP.text
            + " "
            + messages_write_safety.QUESTIONS.text
            + " · "
            + messages_write_safety.QUESTIONS_HELP.text
            + " "
            + messages_write_safety.FILE_RULE.text
            + " "
            + messages_write_safety.FILE_SAFETY.text,
        ),
        words.HELP_SETTINGS_SHORT.text,
    ),
    "settings-profiles": _card(
        "A portable settings profile moves your preferences to another installation.",
        (
            "Secrets and this computer's paths are never copied.",
            "Machine-local values are kept on import.",
            "Every value is validated.",
        ),
        "Move preferences between installations.",
    ),
    "maintenance": _card(
        "Keep the application, fpcalc, backups, the database and diagnostics healthy.",
        (
            "Close active jobs before upgrading.",
            "Keys and tokens belong in the Windows Credential Manager, never in ordinary settings.",
            "Safe Mode turns off network, settings saving and media writes for the session.",
        ),
        "Keep BeatNeat healthy.",
    ),
    "your-data": _card(
        "BeatNeat keeps what it learns about your music in its own database on this computer.",
        (
            "Keys stay in your system's secure credential store.",
            "File Undo needs the backup of the original.",
            "The database holds your file paths, so keep it private.",
        ),
        "Where your data is kept and how it moves.",
    ),
    "ai-and-cli-examples": _card(
        "Connect an AI assistant such as Claude, or a script, and describe what you want.",
        (
            "Looking changes nothing.",
            "Every change is previewed before it is written.",
            "You can undo file changes when their backups are kept.",
        ),
        "Use BeatNeat from an assistant or a script.",
    ),
    "glossary": _card(
        "The glossary explains the words BeatNeat uses.",
        (
            "Words are in alphabetical order.",
            "A word in italics has its own entry.",
            "A link opens the section that explains it.",
        ),
        "What each word means.",
    ),
    "help": _card(
        "Help shows the topic for what you are looking at.",
        (
            "Press F1 or ? anywhere.",
            "Search every topic, setting and key.",
            "Open the full guide with Ctrl+F1.",
        ),
        "F1, search, the tour and the full guide.",
    ),
    "state-badges": _card(
        "Every state is a word with a glyph and a tone.",
        (
            "Colour is never the only signal.",
            "Amber is kept for controls that change files.",
            "The states run from Read to Applied.",
        ),
        "Every state word, from Read to Applied.",
    ),
    "tool-missing-albums": _card(
        "Missing albums lists the albums MusicBrainz knows for an artist that your library lacks.",
        (
            "Start it from an artist in Library, or type the artist in Tools.",
            "Filters choose release types, years and official releases only.",
            "It only reads: nothing is downloaded and no file changes.",
        ),
        "An artist's albums you don't have yet.",
    ),
    "tool-rolled-back-approvals": _card(
        "Give back lost approvals returns the approvals a failed Apply used up although it put "
        "the files back.",
        (
            "Each file listed still holds exactly its bytes from before the write.",
            "A file in doubt is left out with its reason; a removed file has no action.",
            "Only BeatNeat's records change, no file is written, and Undo reverses it.",
        ),
        "Approvals a failed Apply lost.",
    ),
    "musicbrainz-recheck": _card(
        "Check matched tracks against MusicBrainz brings later MusicBrainz corrections to Review.",
        (
            "Only matches older than the match age you choose are checked.",
            "Pause, Continue and Cancel work, and closing the window leaves it running.",
            "Each difference waits in Review; nothing is written until you apply it.",
        ),
        "MusicBrainz corrections since a match.",
    ),
}

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "No.", "approx.", "cf.")


def sentences(text: str) -> list[str]:
    """``text`` cut at its sentence ends ("e.g." and the like do not end one)."""

    parts: list[str] = []
    for piece in _SENTENCE.split(" ".join(text.split())):
        if parts and parts[-1].endswith(_ABBREVIATIONS):
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return [part for part in parts if part]


for _key, _task in TASKS.items():
    _one, _two, _three = _task.points
    TOPIC_CARDS[_key] = _card(
        sentences(_task.summary.text)[0], (_one.text, _two.text, _three.text), _task.title.text
    )


def topic_card(topic_id: str, intro: str, *, display: bool = False) -> TopicCard:
    """The topic's card; a topic without one (a section added later) reads its intro: the
    first sentence answers and the next ones are the things to know."""

    # Never cache a viewer's draft translation in the shared English search index.
    if display and topic_id in TASKS:
        task = TASKS[topic_id]
        one, two, three = task.points
        return TopicCard(task.summary(), (one(), two(), three()), task.title())
    if display and topic_id == "tools":
        return TopicCard(
            routes.TOOLS(), (routes.FINDINGS(), routes.MOVED(), routes.WORKSHOP()), routes.TOOLS()
        )
    if display and topic_id == "settings":
        return TopicCard(
            words.HELP_SETTINGS_OVERVIEW(),
            (
                words.TRY_HELP() + " " + overview_words.SAVE_PROFILE(),
                overview_words.OVERVIEW_HELP(),
                messages_write_safety.WRITES_HELP()
                + " "
                + messages_write_safety.RESPONSE()
                + " · "
                + messages_write_safety.SPACE_HELP()
                + " "
                + messages_write_safety.QUESTIONS()
                + " · "
                + messages_write_safety.QUESTIONS_HELP()
                + " "
                + messages_write_safety.FILE_RULE()
                + " "
                + messages_write_safety.FILE_SAFETY(),
            ),
            words.HELP_SETTINGS_SHORT(),
        )
    if display and topic_id == "review":
        return TopicCard(
            words.HELP_ANSWER(),
            (words.HELP_RECORDING(), words.HELP_KEEP(), words.HELP_SAFE()),
            words.HELP_BLURB(),
        )
    card = TOPIC_CARDS.get(topic_id)
    if display and topic_id == "activity" and card is not None:
        return TopicCard(
            card.answer,
            (card.points[0], card.points[1], messages_activity.UNDO_HELP()),
            card.blurb,
        )
    if card is not None:
        return card
    first, *rest = sentences(intro) or [intro]
    points = (*rest, "", "", "")[:3]
    return TopicCard(first, (points[0], points[1], points[2]), first)


# -- reading an informational without the names scripts use -----------------------------------

_CODE = re.compile(r"`([^`]+)`")
_PARENTHESIS = re.compile(r"\s*\(([^()]*)\)")
# What is left of a parenthesis whose names were taken out: joiners and punctuation only.
_LEFTOVER = re.compile(r"^(?:[\s,;:/.+]|\band\b|\bor\b|\bthen\b|\bvia\b|\balso\b)*$", re.I)
# A list item of a parenthesis that is names only: "`a`", "`a` / `b`", "and `c`".
_NAME_ITEM = re.compile(
    r"(?:(?<=^)|(?<=[,;]))\s*(?:(?:and|or|then)\s+)?`[^`]+`(?:\s*(?:/|or|and)\s*`[^`]+`)*"
    r"\s*(?=[,;]|$)"
)


def plain_prose(text: str, owner: SettingReference | None = None) -> str:
    """``text`` without the names scripts use.

    A parenthesis holding only names goes ("(`plex_enabled`)"); a name that is a whole item of a
    parenthesis's list goes ("(Sync Plex, `plex.sync.preview`)" is "(Sync Plex)"). Elsewhere a
    setting key becomes the setting's name, a stored value of ``owner`` or of the setting named
    just before becomes its choice's name, and any other name stays between backticks (shown as
    code): leaving it out would break the sentence.
    """

    recent: list[SettingReference | None] = [owner]

    def note(name: str) -> SettingReference | None:
        reference = SETTINGS_BY_FIELD.get(name)
        if reference is not None:
            recent[0] = reference
        return reference

    def option_name(value: str) -> str | None:
        for reference in (recent[0], owner):
            details = reference.details if reference is not None else None
            for option in details.options if details is not None else ():
                if option.value == value:
                    return choice_parts(option)[0]
        return None

    def name(match: re.Match[str]) -> str:
        code = match.group(1)
        reference = note(code)
        if reference is not None:
            return reference.topic
        return option_name(code) or match.group(0)

    def parenthesis(match: re.Match[str]) -> str:
        inner = match.group(1)
        if "`" not in inner:
            return match.group(0)
        for code in _CODE.findall(inner):
            note(code)
        if _LEFTOVER.match(_CODE.sub("", inner)):
            return ""
        words = _NAME_ITEM.sub("", inner)
        words = re.sub(r"\s*,\s*(?:,\s*)+", ", ", words)
        words = re.sub(r"^[\s,;:]+|[\s,;:]+$", "", words)
        words = re.sub(r"^(?:and|or)\s+|\s+(?:and|or)$", "", words)
        if _LEFTOVER.match(words):
            return ""
        return f" ({_CODE.sub(name, ' '.join(words.split()))})"

    pieces: list[str] = []
    position = 0
    for match in _PARENTHESIS.finditer(text):
        pieces.append(_CODE.sub(name, text[position : match.start()]))
        pieces.append(parenthesis(match))
        position = match.end()
    pieces.append(_CODE.sub(name, text[position:]))
    joined = re.sub(r"\s+([,.;:])", r"\1", " ".join("".join(pieces).split()))
    return joined.strip()


def without_code(text: str) -> str:
    """``text`` with its backticks taken off (plain places: a search row, a tooltip)."""

    return text.replace("`", "")


def setting_answer(reference: SettingReference) -> str:
    """One sentence for a setting's page: its "What it decides" up to the first colon or the
    first sentence's end; its one-line summary when that is shorter than a long sentence or
    reads without a script name where the sentence needs one."""

    details = reference.details
    summary = plain_prose(" ".join(reference.governs.split()), reference)
    if details is None:
        return summary
    first = (sentences(plain_prose(details.decides, reference)) or [summary])[0]
    head, colon, _rest = first.partition(": ")
    if colon and len(head) >= 24:
        first = f"{head}."
    if len(first) > 160 and len(summary) < len(first):
        return summary
    if "`" in first and "`" not in summary:
        return summary
    return first


# -- values ---------------------------------------------------------------------------------

_TAG_SEPARATOR = " · "


def choice_parts(option: SettingOption) -> tuple[str, str]:
    """A choice's name and its tag: "Manual · Recommended while testing" is ("Manual",
    "Recommended while testing")."""

    name, separator, tag = option.name.partition(_TAG_SEPARATOR)
    return (name, tag) if separator else (option.name, "")


@cache
def default_settings() -> UserSettings:
    """Today's defaults (a Help panel without a window reads these)."""

    return UserSettings()


def _gibibytes(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value / 1024**3:,.0f} GiB"
    return str(value)


_UNITS = {
    "_requests_per_second": " per second",
    "_seconds": " s",
    "_minutes": " min",
    "_hours": " h",
    "_days": " days",
    "_pixels": " px",
    "_dimension": " px",
    "_percent": "%",
    "_mb": " MB",
    "duplicate_copies_max_hashed_gb": " GiB",
    "scan_batch_size": " files",
    "fingerprint_run_chunk_size": " files",
    "plex_scan_parent_min_siblings": " sibling folders",
    "plex_scan_parent_max_subfolders": " subfolders",
    "_bytes": " bytes",
    "_characters": " characters",
}

_CLOCK_FIELDS = {
    "library_manifest_check_time",
    "accuracy_report_time",
    "intake_check_time",
    "overnight_measure_start",
    "overnight_measure_end",
}


def _number_words(field: str, value: int | float) -> str:
    if field == "browser_review_port":
        return str(value)
    if not value and field == "conversion_cover_max_dimension":
        return "Keep original size"
    if not value and field in {"library_coverage_check_days", "plex_scan_parent_min_siblings"}:
        return "Off"
    if field == "media_server_request_pace":
        return f"{value:,} per second"
    unit = next((unit for suffix, unit in _UNITS.items() if field.endswith(suffix)), "")
    if value == 1 and unit in {
        " days",
        " bytes",
        " characters",
        " files",
        " sibling folders",
        " subfolders",
    }:
        unit = unit[:-1]
    return f"{value:,}{unit}"


def value_words(reference: SettingReference, value: Any) -> str:
    """A setting's value as Settings says it: its choice's name, On or Off, a number."""

    field = reference.field
    if field == "settings_starting_profile" and isinstance(value, str):
        return preset(value).label
    if field == "recovery_max_bytes" and isinstance(value, int):
        return _gibibytes(value)
    details = reference.details
    if details is not None and isinstance(value, str):
        for option in details.options:
            if option.value and option.value == value:
                return choice_parts(option)[0]
    if isinstance(value, bool):
        return "On" if value else "Off"
    if value is None:
        return "Not set"
    if isinstance(value, int | float):
        return _number_words(field, value)
    if (
        field in _CLOCK_FIELDS
        and isinstance(value, str)
        and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value)
    ):
        return value
    # Only known choice labels and scalar controls above are safe to display. Free text,
    # lists and connection records can contain private paths, addresses or account names.
    if hasattr(value, "url"):
        return "Set" if value.url else "Not set"
    return "Set" if value else "Not set"


def current_value(settings: UserSettings, reference: SettingReference) -> Any:
    return getattr(settings, reference.field, None)


def is_current_choice(option: SettingOption, reference: SettingReference, value: Any) -> bool:
    """Whether ``option`` is the value now (a list's entry, or a switch's On or Off)."""

    if option.value:
        return bool(option.value == value)
    if isinstance(value, bool):
        return choice_parts(option)[0] == ("On" if value else "Off")
    return False


@dataclass(frozen=True, slots=True)
class SettingValues:
    """Now, Default and Profile for one setting, in words."""

    now: str
    default: str
    profile: str
    # Whether the value now is the default.
    is_default: bool


def setting_values(settings: UserSettings, reference: SettingReference) -> SettingValues:
    value = current_value(settings, reference)
    default_value = getattr(default_settings(), reference.field, None)
    field = reference.field
    if field in PROFILE_FIELDS:
        chosen = preset(settings.settings_starting_profile)
        profile_value = preset_value(chosen.key, field)
        profile = (
            f"Same as {chosen.label}"
            if profile_value == value
            else f"{chosen.label}: {value_words(reference, profile_value)}"
        )
    elif field in _MACHINE_LOCAL_FIELDS:
        profile = "This computer only"
    else:
        profile = "Profiles never set it"
    return SettingValues(
        now=value_words(reference, value),
        default=reference.default,
        profile=profile,
        is_default=value == default_value,
    )


@cache
def _labelled_settings() -> tuple[tuple[re.Pattern[str], tuple[SettingReference, ...]], ...]:
    """0.8.61: each Settings label (longest first) and the settings that carry it (never a
    label inside a longer name, such as "Full Auto confirmation ID")."""

    by_label: dict[str, list[SettingReference]] = {}
    for reference in SETTINGS_BY_FIELD.values():
        label = reference.label.strip()
        if len(label) >= 6:
            by_label.setdefault(label, []).append(reference)
    return tuple(
        (re.compile(rf"(?<![\w-]){re.escape(label)}(?![\w-]|\s+ID\b)"), tuple(references))
        for label, references in sorted(by_label.items(), key=lambda pair: -len(pair[0]))
    )


def works_with(details: SettingDetails, field: str) -> tuple[SettingReference, ...]:
    """The settings an informational's "Works with other settings" names, in its order.

    0.8.61 (T0965): the prose names settings by their Settings labels, not their keys. A label
    two settings share counts only when one of them is on this setting's tab; a shorter label
    inside a longer one already found is not counted again."""

    text = details.interactions
    own = SETTINGS_BY_FIELD.get(field)
    hits: list[tuple[int, SettingReference]] = []
    taken: list[tuple[int, int]] = []
    for match in _CODE.finditer(text):
        reference = SETTINGS_BY_FIELD.get(match.group(1))
        if reference is not None:
            hits.append((match.start(), reference))
            taken.append(match.span())
    for pattern, references in _labelled_settings():
        chosen = references
        if len(references) > 1:
            chosen = tuple(item for item in references if own is not None and item.tab == own.tab)
        if len(chosen) != 1:
            continue
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < right and left < end for left, right in taken):
                continue
            hits.append((start, chosen[0]))
            taken.append((start, end))
    found: list[SettingReference] = []
    for _start, reference in sorted(hits, key=lambda hit: hit[0]):
        if reference.field != field and reference not in found:
            found.append(reference)
    return tuple(found)


def portability_words(field: str) -> str:
    """The caption under a setting's title."""

    if field in _MACHINE_LOCAL_FIELDS:
        return "Setting · this computer only"
    return "Setting · saved with settings profiles"


__all__ = [
    "TOPIC_CARDS",
    "SettingValues",
    "TopicCard",
    "choice_parts",
    "current_value",
    "default_settings",
    "is_current_choice",
    "plain_prose",
    "portability_words",
    "sentences",
    "setting_answer",
    "setting_values",
    "topic_card",
    "value_words",
    "works_with",
]
