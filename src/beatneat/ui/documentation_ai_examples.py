"""Using BeatNeat with AI: the full guide's chapter of AI and command-line examples (0.8.x).

Many examples of how BeatNeat can be used with an AI assistant to clean, update, synchronize,
improve and check a library, real-world scenarios that show what it can do, and command-line
examples. The same examples are on GitHub in
``docs/ai-and-cli-examples.md``; ``tests/unit/test_ai_examples_contract.py`` keeps the two in step,
checks that every operation named here is in the catalog and that every command parses.

The examples are data (``EXAMPLE_GOALS``, ``MORE_PROMPTS``, ``COMMAND_RECIPES``) and the chapter
(``AI_EXAMPLES_SECTION``) is built from them: one heading per goal, one collapsed card per
scenario that shows its prompt, and the operations as chips coloured like the app's own tones
(green: looks only; amber: changes files or Plex after a preview; indigo: goes to Review).
Generic paths and names only: ``D:\\Apps\\BeatNeat``, ``D:\\Music``, "Your Song".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.documentation_model import (
    DocBlock,
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocText,
    DocumentationSection,
    bullets,
)

OperationTone = Literal["read", "write", "review"]

SECTION_ID: Final = "ai-and-cli-examples"
# An operation chip's name: dotted lowercase words.
OPERATION_CHIP: Final = re.compile(r'<code tone="[a-z]+">([a-z0-9_]+(?:\.[a-z0-9_]+)+)</code>')
SECTION_TITLE: Final = "Using BeatNeat with AI"

# What each chip colour means, in the legend's words.
TONE_MEANINGS: Final[dict[OperationTone, tuple[str, str]]] = {
    "read": ("looks only", "never changes a file, Plex or a setting"),
    "write": ("changes", "files, Plex, settings or the server, always after a preview or your yes"),
    "review": ("to Review", "records proposals or decisions; nothing is written until you apply"),
}


@dataclass(frozen=True, slots=True)
class ExampleStep:
    """One thing the assistant does: a sentence and the operations it calls, in order."""

    text: str
    operations: tuple[tuple[str, OperationTone], ...]
    # The word between two operations: "then" (one after the other), "and" or "or".
    joiner: str = "then"


@dataclass(frozen=True, slots=True)
class ExampleScenario:
    """What you say, what happens and what you get."""

    title: str
    prompt: str
    steps: tuple[ExampleStep, ...]
    results: tuple[str, ...]
    # How to take it back: the operations ("or": either one; "then": a preview and its execute)
    # and a few words after them.
    undo: tuple[str, ...] = ()
    undo_note: str = ""
    undo_joiner: str = "or"


@dataclass(frozen=True, slots=True)
class ExampleGoal:
    key: str
    title: str
    icon_name: str
    summary: str
    scenarios: tuple[ExampleScenario, ...]

    @property
    def anchor(self) -> str:
        return f"{SECTION_ID}/{self.key}"


@dataclass(frozen=True, slots=True)
class CommandRecipe:
    """A command-line recipe: what it is for and the commands, exactly."""

    title: str
    summary: str
    code: str
    language_label: str = "PowerShell"


def operation_chip(name: str, tone: OperationTone) -> str:
    """An operation's name as a chip in the tone's colours (``render_rich_text`` paints it)."""

    return f'<code tone="{tone}">{name}</code>'


def _read(*names: str) -> tuple[tuple[str, OperationTone], ...]:
    return tuple((name, "read") for name in names)


def _write(*names: str) -> tuple[tuple[str, OperationTone], ...]:
    return tuple((name, "write") for name in names)


def _review(*names: str) -> tuple[tuple[str, OperationTone], ...]:
    return tuple((name, "review") for name in names)


# -- the scenarios, by goal ----------------------------------------------------------------------

EXAMPLE_GOALS: Final[tuple[ExampleGoal, ...]] = (
    ExampleGoal(
        "clean",
        "Clean",
        "duplicates",
        "Remove clutter safely: duplicate copies, junk genres, messy names and files hiding in "
        "the wrong format.",
        (
            ExampleScenario(
                "Remove duplicate copies, keeping the best audio",
                "Find songs I have more than once and keep only the best copy of each. Don't "
                "break up any albums.",
                (
                    ExampleStep(
                        "Finds proven copies (the same audio, not just the same name) and the "
                        "copy each group keeps",
                        _read("library.duplicates.audit"),
                    ),
                    ExampleStep(
                        "Plans album-aware batches and shows which copy stays and why (lossless "
                        "first, then the effective bit rate)",
                        _write("library.duplicates.remove.batches.preview"),
                    ),
                    ExampleStep(
                        "After you say yes, moves the other copies to the Recycle Bin or the "
                        "recovery folder",
                        _write("library.duplicates.remove.batches.execute"),
                    ),
                ),
                (
                    "The best copy of each song stays; by default the best lossless and the best "
                    "lossy copy both stay, and whole albums stay together.",
                    "Playlist entries, Plex stars and play counts move to the copy that stays.",
                ),
                ("library.duplicates.restore",),
                "with the run's id",
            ),
            ExampleScenario(
                "Fix junk genres across the whole library",
                "Some of my songs have the genre “Other” or “Unknown”. Put the real genres back.",
                (
                    ExampleStep(
                        "Sorts every genre value into real, junk, misspelled and the rest",
                        _read("library.genres.classify"),
                    ),
                    ExampleStep(
                        "Finds each file's genre in MusicBrainz, its earliest backup or your "
                        "backup copies",
                        _read("library.genres.repair.plan"),
                    ),
                    ExampleStep(
                        "Shows the counts per source with examples",
                        _write("library.genres.repair.preview"),
                    ),
                    ExampleStep(
                        "Writes in batches as a run you can pause, and refreshes each batch in "
                        "Plex",
                        _write("library.genres.repair.execute"),
                    ),
                ),
                (
                    "Only the genre changes; every other value stays the file's own.",
                    "Damaged or changed files are left out and listed with the reason.",
                ),
                ("library.genres.repair.undo",),
                "for a batch whose backups were kept",
            ),
            ExampleScenario(
                "Give every file a clean name",
                "Rename my files to “Artist - Title” and fix any names too long for Windows.",
                (
                    ExampleStep(
                        "Reads your naming template, and changes it only if you agree",
                        (("settings.get", "read"), ("settings.update", "write")),
                    ),
                    ExampleStep(
                        "Lists the paths a write could not keep (too long, unsafe characters)",
                        _read("library.paths.check"),
                    ),
                    ExampleStep(
                        "Plans each new name and skips names another file already has",
                        _write("library.rename.preview"),
                    ),
                    ExampleStep(
                        "Renames them; playlist entries, Plex stars and plays follow each file",
                        _write("library.rename.execute"),
                    ),
                ),
                (
                    "Readable names everywhere; over-long names are shortened at a word break.",
                    "Tags and audio stay as they are: only the names change.",
                ),
                ("library.rename.undo",),
            ),
            ExampleScenario(
                "Find files that are another format than their name says",
                "Are any of my “MP3s” really something else? Give them the right extension.",
                (
                    ExampleStep(
                        "Reads the first bytes of every file",
                        _read("library.content_mismatch.audit"),
                    ),
                    ExampleStep(
                        "Renames AAC, FLAC, Ogg, WMA or APE audio to the extension it needs, "
                        "never over another file",
                        _write(
                            "library.content_mismatch.rename.preview",
                            "library.content_mismatch.rename.execute",
                        ),
                    ),
                    ExampleStep(
                        "Converts MPEG Layer II audio under an .mp3 name to a real MP3",
                        _write("library.mp2_in_mp3.preview", "library.mp2_in_mp3.execute"),
                    ),
                ),
                (
                    "Every file named for what it really holds, so every writer can tag it.",
                    "Plex stars, plays and playlist entries follow the renamed files.",
                ),
                ("library.content_mismatch.rename.undo", "library.mp2_in_mp3.undo"),
            ),
        ),
    ),
    ExampleGoal(
        "identify",
        "Identify & update",
        "research",
        "Turn unknown files into correctly tagged songs, by audio fingerprint, MusicBrainz, "
        "Discogs and deep research of the original album.",
        (
            ExampleScenario(
                "Process a folder of new music",
                "I dropped some songs in my Incoming folder. Identify them and put the confident "
                "ones through.",
                (
                    ExampleStep("Scans the folder", _read("library.scan")),
                    ExampleStep(
                        "Checks the audio, fingerprints, identifies, researches the original "
                        "album and finds covers",
                        _read("library.process"),
                    ),
                    ExampleStep(
                        "Plans what strong evidence allows and holds the rest (Full Auto must be "
                        "on in Settings)",
                        _write("library.full_auto.preview"),
                    ),
                    ExampleStep(
                        "Writes the confident ones as a run and leaves the rest in Review",
                        _write("library.full_auto.execute"),
                    ),
                ),
                (
                    "Tagged, named and filed songs, with Plex refreshed.",
                    "Anything uncertain waits in Review with its evidence.",
                ),
                ("library.full_auto.item_undo.preview", "library.full_auto.item_undo.execute"),
                "for one song whose backup was kept",
                undo_joiner="then",
            ),
            ExampleScenario(
                "Ask why a proposal is what it is",
                "Why does BeatNeat want to put “Your Song” on the 1976 album and not on my "
                "greatest-hits CD?",
                (
                    ExampleStep(
                        "Reads the structured reasons in order of precedence (song, album, date)",
                        _read("review.why.get"),
                    ),
                    ExampleStep(
                        "Opens the full evidence when you want the details",
                        _read("review.dossier.get"),
                    ),
                ),
                ("A plain answer: which rule decided, what it beat and which checks passed.",),
            ),
            ExampleScenario(
                "Move compilation tracks to their original albums",
                "Find songs that only sit on Various Artists compilations and propose the album "
                "they first came out on.",
                (
                    ExampleStep(
                        "Researches the proposals again under your album-choice rules",
                        _review("review.original_albums.recheck"),
                    ),
                    ExampleStep(
                        "Lists what waits for your decision",
                        _read("review.queue.list"),
                    ),
                    ExampleStep(
                        "Records your choice, or values you type yourself",
                        _review("review.approve", "review.approve_values"),
                        joiner="or",
                    ),
                    ExampleStep(
                        "Writes the approved files after one preview",
                        _write("review.apply.bulk_preview", "review.apply.bulk_execute"),
                    ),
                ),
                ("Albums under the right artist in Plex, not under “Various Artists”.",),
                ("review.bulk_undo",),
                "while the backups are available",
            ),
            ExampleScenario(
                "Catch approvals that wrote the wrong album",
                "Did an earlier approval write a compilation album instead of the album it "
                "approved? Send those back to me.",
                (
                    ExampleStep(
                        "Compares each file's newest approval with what was written, and sorts "
                        "the differences (punctuation only, right by your rules, or genuine)",
                        _read("review.approval_divergence.audit"),
                    ),
                    ExampleStep(
                        "Sends the genuine ones back to Review as proposals of the approved "
                        "album, with the reason in Why this proposal",
                        _review(
                            "review.approval_divergence.reopen.preview",
                            "review.approval_divergence.reopen.execute",
                        ),
                    ),
                ),
                (
                    "Nothing is written to a file: you decide again in Review.",
                    "Values you typed yourself are never touched.",
                ),
                ("review.approval_divergence.reopen.undo",),
            ),
            ExampleScenario(
                "Change a rule safely",
                "If a song came out as a single and reached an album only years later, keep it "
                "as the single. Change that, if it doesn't clash with my other rules.",
                (
                    ExampleStep(
                        "Shows the setting that decides it (Single later on an album) and what "
                        "each choice means",
                        _read("settings.get"),
                    ),
                    ExampleStep(
                        "Checks the change against your other rules before saving it",
                        _read("settings.conflicts"),
                    ),
                    ExampleStep("Saves it only after you agree", _write("settings.update")),
                ),
                ("Your rules stay consistent, and every later proposal follows the new choice.",),
            ),
        ),
    ),
    ExampleGoal(
        "plex",
        "Sync with Plex",
        "sync",
        "Keep Plex showing exactly what your files say, and keep your stars, plays and "
        "playlists when files change.",
        (
            ExampleScenario(
                "Make Plex match the files",
                "Plex shows old album names for some of my songs. Fix whatever doesn't match.",
                (
                    ExampleStep(
                        "Compares each file's tags with what Plex shows",
                        _read("plex.check"),
                    ),
                    ExampleStep(
                        "Plans a paced re-sync of only the different ones",
                        _write("plex.check.resync.preview"),
                    ),
                    ExampleStep(
                        "Updates Plex batch by batch, then checks again",
                        _write("plex.check.resync.execute"),
                    ),
                ),
                ("Plex and your files agree. Your media files are never touched by this.",),
            ),
            ExampleScenario(
                "Find songs filed under the wrong artist",
                "Some songs show up under an artist they have nothing to do with. Find and fix "
                "them.",
                (
                    ExampleStep(
                        "Lists the tracks Plex files under an artist their tags don't name",
                        _read("plex.misfiled.audit"),
                    ),
                    ExampleStep(
                        "Re-syncs those tracks so Plex reads their tags again",
                        _write("plex.check.resync.preview", "plex.check.resync.execute"),
                    ),
                    ExampleStep(
                        "Finds Various Artists albums Plex split under their track artists",
                        _read("plex.various_artists_splits.audit"),
                    ),
                    ExampleStep(
                        "Joins them again, whole folder by whole folder",
                        _write(
                            "plex.various_artists_splits.repair.preview",
                            "plex.various_artists_splits.repair.execute",
                        ),
                    ),
                ),
                ("Each album appears once, under the right artist.",),
            ),
            ExampleScenario(
                "Keep ratings and plays after renames",
                "I renamed a lot of files last month. Did my star ratings survive?",
                (
                    ExampleStep(
                        "Lists the renamed files and whether their Plex data came along",
                        _read("plex.renames.user_data.list"),
                    ),
                    ExampleStep(
                        "Carries stars, plays, collections and labels to the new Plex items",
                        _write(
                            "plex.renames.user_data.carry.preview",
                            "plex.renames.user_data.carry.execute",
                        ),
                    ),
                ),
                ("Your listening history stays with your music.",),
                ("plex.renames.user_data.undo",),
            ),
            ExampleScenario(
                "Protect your playlists",
                "Before the clean-up, save my playlists so nothing gets lost.",
                (
                    ExampleStep(
                        "Saves every playlist's entries to a report file",
                        _read("plex.playlists.snapshot"),
                    ),
                    ExampleStep(
                        "Later, finds entries that still point to a removed copy",
                        _read("plex.playlists.duplicate_removals.audit"),
                    ),
                    ExampleStep(
                        "Puts the kept copies in their place",
                        _write(
                            "plex.playlists.duplicate_removals.repair.preview",
                            "plex.playlists.duplicate_removals.repair.execute",
                        ),
                    ),
                ),
                ("Playlists come through every clean-up complete and in their order.",),
                ("plex.playlists.duplicate_removals.repair.undo",),
            ),
        ),
    ),
    ExampleGoal(
        "improve",
        "Improve",
        "tuning",
        "Make good files better: sharper covers, lossless formats, repaired audio and "
        "consistent artist names.",
        (
            ExampleScenario(
                "Upgrade small or mismatched covers",
                "Which albums have tiny covers, or different covers on different tracks? Fix them.",
                (
                    ExampleStep(
                        "Lists the files whose cover is a stand-in or smaller than your "
                        "preferred size, which a later run may replace",
                        _read("artwork.cover_upgrades.list"),
                    ),
                    ExampleStep(
                        "Finds albums whose tracks carry different covers, and the picture most "
                        "of them carry",
                        _read("library.albums.mixed_covers.plan"),
                    ),
                    ExampleStep(
                        "Shows the chosen cover for your approval, then writes it to the odd "
                        "tracks",
                        _write(
                            "library.albums.mixed_covers.preview",
                            "library.albums.mixed_covers.execute",
                        ),
                    ),
                    ExampleStep(
                        "Checks that Plex shows a poster for every album",
                        _read("plex.posters.audit"),
                    ),
                ),
                ("One correct cover per album, in your files and in Plex.",),
                ("artwork.undo",),
                "while the backups are available",
            ),
            ExampleScenario(
                "Convert old WAV and SHN rips to FLAC",
                "Turn my WAV files into FLAC so they can be tagged.",
                (
                    ExampleStep(
                        "Lists WAV and SHN files and the FLAC name each would get",
                        _read("library.convert_lossless.candidates"),
                    ),
                    ExampleStep(
                        "Checks the audio and the names",
                        _write("library.convert_lossless.preview"),
                    ),
                    ExampleStep(
                        "Converts losslessly and verifies the audio is identical",
                        _write("library.convert_lossless.execute"),
                    ),
                ),
                ("Smaller, taggable files with the very same sound.",),
                ("library.convert_lossless.undo",),
            ),
            ExampleScenario(
                "Repair MP3s with a cut-off ending",
                "Some songs end with a click. Can you fix those?",
                (
                    ExampleStep(
                        "Finds files whose last MPEG frame is cut short",
                        _write("audio.repair_truncated_frames.preview"),
                    ),
                    ExampleStep(
                        "Trims only that broken frame and audits the file again",
                        _write("audio.repair_truncated_frames.execute"),
                    ),
                ),
                ("Clean endings. The rest of the audio is unchanged.",),
                ("audio.repair.undo",),
            ),
            ExampleScenario(
                "Repair damaged audio without losing quality",
                "Some songs show the wrong length, and a few FLACs won't play cleanly. Repair "
                "what can be repaired without losing quality.",
                (
                    ExampleStep(
                        "Lists the damaged files and what is wrong with each",
                        _read("review.damaged_sources.list"),
                    ),
                    ExampleStep(
                        "Gives an MP3 with a wrong length header a correct one; the audio stays "
                        "the same, bit for bit",
                        _write(
                            "audio.repair_duration_header.preview",
                            "audio.repair_duration_header.execute",
                        ),
                    ),
                    ExampleStep(
                        "Rebuilds a FLAC whose frames don't verify, with the same rate, depth "
                        "and channels",
                        _write("audio.rebuild_flac.preview", "audio.rebuild_flac.execute"),
                    ),
                    ExampleStep(
                        "Takes the audio from a backup copy that decodes cleaner, keeping your "
                        "tags (from the mirror folders your settings name)",
                        _write(
                            "audio.replace_from_backup.preview", "audio.replace_from_backup.execute"
                        ),
                    ),
                ),
                (
                    "Files that play and report their real length, with every tag and cover kept.",
                    "Each original waits in the recovery folder; the repair journal lists every "
                    "change.",
                ),
                ("audio.lossless_repairs.undo",),
                f"(the journal: {operation_chip('audio.lossless_repairs.journal', 'read')})",
            ),
            ExampleScenario(
                "Use one spelling per artist",
                "I have “Example Band”, “The Example Band” and “Example Band, The”. Make them one "
                "artist.",
                (
                    ExampleStep(
                        "Groups every spelling into artists and picks each one's canonical "
                        "spelling",
                        _read("library.artist_names.audit"),
                    ),
                    ExampleStep(
                        "Plans the rewrite of the artist and album-artist tags",
                        _write("library.artist_names.unify.preview"),
                    ),
                    ExampleStep(
                        "Rewrites the tags and merges the emptied Plex artists into one",
                        _write("library.artist_names.unify.execute"),
                    ),
                    ExampleStep(
                        "Afterwards, checks that no file differs from Plex only by spelling",
                        _read("library.spelling_splits.audit"),
                    ),
                ),
                ("One artist page in Plex instead of three.",),
                ("library.artist_names.unify.undo",),
                "(Plex artist merges stay)",
            ),
        ),
    ),
    ExampleGoal(
        "check",
        "Check & report",
        "integrity",
        "Ask questions about your library and get answers with numbers. Nothing here changes a "
        "file.",
        (
            ExampleScenario(
                "A health report for the whole library",
                "How healthy is my library? Give me a one-page report.",
                (
                    ExampleStep("Server, database and provider health", _read("system.status")),
                    ExampleStep(
                        "How many files are identified, waiting or unresolved",
                        _read("library.pipeline.summary"),
                    ),
                    ExampleStep(
                        "Files on disk the library hasn't scanned yet, and rows whose files are "
                        "gone",
                        _read("library.coverage.audit"),
                    ),
                    ExampleStep(
                        "Library figures and their trend over time",
                        _read("analytics.metrics", "library.statistics.trend"),
                        joiner="and",
                    ),
                ),
                ("A short report with the numbers and the next best step.",),
            ),
            ExampleScenario(
                "Find damaged files",
                "Which of my files are damaged, and what's wrong with each?",
                (
                    ExampleStep(
                        "Audits each file's audio structure",
                        _read("library.integrity_audit"),
                    ),
                    ExampleStep(
                        "Lists damaged sources with the reason and what to do",
                        _read("review.damaged_sources.list"),
                    ),
                ),
                ("A clear list: repairable, replace from a backup, or find a new source.",),
            ),
            ExampleScenario(
                "Find files BeatNeat can't read and remove the ones I have another copy of",
                "Find the files BeatNeat can't read, tell me why, and remove the ones I have "
                "another copy of.",
                (
                    ExampleStep(
                        "Retries the files whose fingerprint failed on an older version first",
                        _write("library.fingerprint.missing"),
                    ),
                    ExampleStep(
                        "Lists the files it still can't read, why (copy-protected, all zeros, not "
                        "audio, mostly unreadable), each one's readable copy and whether a backup "
                        "decodes better",
                        _read("library.unreadable.list"),
                    ),
                    ExampleStep(
                        "Removes the files that have a readable copy, carrying their Plex ratings, "
                        "plays and playlist entries to it",
                        _write(
                            "library.unreadable.recycle.preview",
                            "library.unreadable.recycle.execute",
                        ),
                    ),
                    ExampleStep(
                        "Takes the audio of the others from a backup copy that decodes better",
                        _write(
                            "audio.replace_from_backup.preview",
                            "audio.replace_from_backup.execute",
                        ),
                    ),
                ),
                (
                    "Only files you can play are left, and nothing you rated or put in a playlist "
                    "is lost.",
                    "A file whose name names another song than its tags is never removed for the "
                    "tagged song's copy.",
                ),
                ("library.recovery.restore.preview", "library.recovery.restore.execute"),
            ),
            ExampleScenario(
                "See what changed, and when",
                "What did BeatNeat change last night?",
                (
                    ExampleStep(
                        "Recent changes, one row per batch",
                        _read("history.recent_changes"),
                    ),
                    ExampleStep(
                        "Each row's tracks and the verified steps of its journal",
                        _read("history.activity", "history.activity.detail"),
                        joiner="and",
                    ),
                ),
                ("A plain account of every change, ready to keep or undo.",),
            ),
            ExampleScenario(
                "Check credits and approved values",
                "Did any approved song end up with an empty or placeholder album, or a date like "
                "1970-01-01? Did an earlier write drop any credits?",
                (
                    ExampleStep(
                        "Finds approved values that look like placeholders",
                        _read("library.approved_placeholders.audit"),
                    ),
                    ExampleStep(
                        "Finds approved copies that the same recording's chosen copy contradicts",
                        _read("library.approved_contradictions.audit"),
                    ),
                    ExampleStep(
                        "Finds credits an earlier write dropped or merged",
                        _read("library.credits.audit"),
                    ),
                ),
                ("A shortlist of values worth a second look.",),
            ),
        ),
    ),
    ExampleGoal(
        "protect",
        "Protect & undo",
        "safety",
        "Back up before big jobs, pause safely for updates, and bring back anything you change "
        "your mind about.",
        (
            ExampleScenario(
                "Back up before a big job",
                "Back up the database before we start the genre clean-up.",
                (
                    ExampleStep(
                        "Writes a verified copy of the database while everything keeps running",
                        _write("maintenance.database.backup"),
                    ),
                    ExampleStep(
                        "Checks the recovery folder has room for the job's file backups",
                        _read("maintenance.backups.status"),
                    ),
                ),
                ("A restore point with a name and a date.",),
            ),
            ExampleScenario(
                "Undo yesterday's batch",
                "I don't like what yesterday's Full Auto run did to my holiday albums. Put them "
                "back.",
                (
                    ExampleStep(
                        "Finds the run and the files it wrote",
                        _read("history.activity", "history.activity.detail"),
                        joiner="and",
                    ),
                    ExampleStep(
                        "Restores each file from its verified backups",
                        _write(
                            "library.full_auto.item_undo.preview",
                            "library.full_auto.item_undo.execute",
                        ),
                    ),
                ),
                ("The files exactly as they were; the rest of the batch stays as it is.",),
            ),
            ExampleScenario(
                "Pause everything for an update",
                "I'm installing the new version. Stop safely and pick up where you left off "
                "afterwards.",
                (
                    ExampleStep(
                        "Checks what is running",
                        _read("system.activity", "operations.runs.list"),
                        joiner="and",
                    ),
                    ExampleStep(
                        "Pauses the runs at their next safe point, refuses new writes and stops "
                        "the server once nothing is in flight (with <code>stop_runs</code>)",
                        _write("system.drain"),
                    ),
                    ExampleStep(
                        "After the update, continues the paused runs (a restarted API server "
                        "does that by itself)",
                        _write("operations.runs.resume"),
                    ),
                ),
                ("No half-written files, and no lost progress.",),
            ),
            ExampleScenario(
                "Bring back a removed file",
                "I need the copy of “Your Song” you removed last week.",
                (
                    ExampleStep("Finds the run that removed it", _read("history.activity")),
                    ExampleStep(
                        "Restores it to its folder, never over another file",
                        _write(
                            "library.recovery.restore.preview",
                            "library.recovery.restore.execute",
                        ),
                    ),
                ),
                ("The file is back exactly as it was, and Plex lists it again.",),
            ),
        ),
    ),
)

# More things to ask: the prompt and the operation that answers it.
MORE_PROMPTS: Final[tuple[tuple[str, str], ...]] = (
    ("Play the copy you plan to keep.", "library.play"),
    ("Export my library to a spreadsheet.", "library.export"),
    (
        "Find tracks still numbered like the compilation they came from.",
        "library.track_totals.audit",
    ),
    ("Do any of my settings contradict each other?", "settings.conflicts"),
    ("Is my NAS share fast enough for a big batch?", "maintenance.smb_check"),
)


# -- connecting an assistant ---------------------------------------------------------------------

CLAUDE_CODE_SETUP: Final = (
    "claude mcp add --scope user beatneat -- uv --directory D:\\Apps\\BeatNeat run "
    "beatneat automation mcp"
)

CLAUDE_DESKTOP_SETUP: Final = """{
  "mcpServers": {
    "beatneat": {
      "command": "uv",
      "args": ["--directory", "D:\\\\Apps\\\\BeatNeat", "run",
               "beatneat", "automation", "mcp"]
    }
  }
}"""


# -- command-line recipes ------------------------------------------------------------------------

COMMAND_RECIPES: Final[tuple[CommandRecipe, ...]] = (
    CommandRecipe(
        "Check health",
        "A quick look before any batch. doctor never changes anything.",
        "beatneat doctor\n"
        "beatneat automation status --json\n"
        "beatneat automation status --integrity   # also SQLite's quick check",
    ),
    CommandRecipe(
        "Find the right operation",
        "List every operation with its safety class, then filter by name.",
        "beatneat automation capabilities --json |\n"
        "  ConvertFrom-Json | ForEach-Object operations |\n"
        "  Where-Object name -like 'plex.*' | Format-Table name, mutates_media, summary",
    ),
    CommandRecipe(
        "Read anything",
        'Reads work even while the server is busy writing. inventory-list.json holds {"limit": 5}.',
        "beatneat automation call library.pipeline.summary\n"
        "beatneat automation call plex.misfiled.audit\n"
        "beatneat automation call library.inventory.list --input-file inventory-list.json",
    ),
    CommandRecipe(
        "Preview, then change",
        "A write takes the confirmation identifier its preview returned. The execute goes to "
        "the running server as a run; with no server or desktop running, a direct call of "
        "the same execute does the same.",
        '# rename.json: {"paths": ["D:\\\\Music\\\\Incoming\\\\track01.mp3"]}\n'
        "$in = Get-Content rename.json -Raw -Encoding UTF8 | ConvertFrom-Json\n"
        "$p  = beatneat automation call library.rename.preview --input-file rename.json |\n"
        "        ConvertFrom-Json\n"
        "$p.changes | Format-Table source, target     # look first\n"
        "$execute = @{ paths = $in.paths; confirmation_id = $p.confirmation_id } | ConvertTo-Json\n"
        '[IO.File]::WriteAllText("$PWD\\execute.json", $execute)   # UTF-8, no byte-order mark\n'
        "beatneat automation runs submit library.rename.execute --input-file execute.json",
    ),
    CommandRecipe(
        "Run long jobs on the server and follow them",
        "Runs live on the API server, survive restarts, and pause or stop at safe points. Close "
        'the terminal whenever you like. fingerprint.json holds {"skip_folders": ["Audio '
        'Books"]}.',
        "# fingerprint every file that was never fingerprinted, leaving out audio books\n"
        "beatneat automation runs submit library.fingerprint.missing --input-file "
        "fingerprint.json\n"
        "beatneat automation runs list                # newest first\n"
        "beatneat automation runs wait <run id>       # progress on stderr until it ends\n"
        "beatneat automation runs pause <run id>      # or: resume, cancel",
    ),
    CommandRecipe(
        "A nightly report",
        "Save it as nightly-report.ps1 and schedule it with Task Scheduler. It only reads.",
        "$day = Get-Date -Format yyyy-MM-dd\n"
        '$out = "D:\\Reports\\beatneat-$day"\n'
        "New-Item -ItemType Directory -Force $out | Out-Null\n"
        'beatneat automation status --json > "$out\\status.json"\n'
        'beatneat automation call library.coverage.audit > "$out\\coverage.json"\n'
        'beatneat automation call history.recent_changes > "$out\\changes.json"',
        "nightly-report.ps1",
    ),
    CommandRecipe(
        "Back up, update, resume",
        "The safe way to install a new version while runs are in progress.",
        "beatneat automation drain --stop-runs     # runs pause, the server exits\n"
        "beatneat database-backup --output D:\\Backups\\beatneat.sqlite3\n"
        "# ...install the new version...\n"
        "beatneat automation api                   # the paused runs continue",
    ),
    CommandRecipe(
        "Check a network share",
        "Measure a NAS folder before pointing a big batch at it. It creates no files.",
        "beatneat smb-check --root \\\\nas\\music --timeout 30",
    ),
    CommandRecipe(
        "Try it on a practice library",
        "A sandbox with a synthetic song and a ready proposal; your real library is never "
        "touched. The folder must not exist yet, and its name starts with beatneat-uat-.",
        "beatneat seed-uat   --root D:\\Sandbox\\beatneat-uat-practice\n"
        "beatneat launch-uat --root D:\\Sandbox\\beatneat-uat-practice",
    ),
    CommandRecipe(
        "Use the HTTP API from any language",
        "The same operations over a local, token-protected API; its interactive documentation "
        "is at http://127.0.0.1:8765/docs. If your library still uses its old folder, "
        "replace BeatNeat in the path with that folder name.",
        '$token = Get-Content "$env:LOCALAPPDATA\\DanTheRealMan\\BeatNeat\\'
        'automation-api-token.txt"\n'
        "Invoke-RestMethod -Method Post `\n"
        "  http://127.0.0.1:8765/v1/operations/library.pipeline.summary `\n"
        '  -Headers @{ Authorization = "Bearer $token" } `\n'
        "  -ContentType application/json -Body '{\"arguments\": {}}'",
    ),
)

GOOD_HABITS: Final = (
    "Read first; show every preview's effects and its exact confirmation identifier before an "
    "execute; never invent or reuse a confirmation identifier; send long work as a run. "
    "BeatNeat's MCP server tells assistants the same."
)


# -- building the chapter ------------------------------------------------------------------------


def _step_markup(step: ExampleStep) -> str:
    chips = f" {step.joiner} ".join(operation_chip(name, tone) for name, tone in step.operations)
    return f"{step.text}: {chips}"


def _undo_markup(scenario: ExampleScenario) -> str:
    chips = f" {scenario.undo_joiner} ".join(
        operation_chip(name, "write") for name in scenario.undo
    )
    note = f" {scenario.undo_note}" if scenario.undo_note else ""
    # 0.8.62: an unboxed arrow (the History menu icon's box was too heavy in a line of text).
    return f"{{icon:kind-restart}} <b>Undo:</b> {chips}{note}."


def scenario_blocks(scenario: ExampleScenario) -> tuple[DocText | DocList, ...]:
    """A scenario card's body: what happens, what you get, and how to undo it."""

    blocks: list[DocText | DocList] = [
        DocText("<b>What happens</b>"),
        DocList(tuple(DocItem(_step_markup(step)) for step in scenario.steps), ordered=True),
        DocText("<b>What you get</b>"),
        bullets(*scenario.results),
    ]
    if scenario.undo:
        blocks.append(DocText(_undo_markup(scenario)))
    return tuple(blocks)


def scenario_card(scenario: ExampleScenario) -> DocCollapsible:
    return DocCollapsible(
        scenario.title,
        scenario_blocks(scenario),
        summary=f"“{scenario.prompt}”",
        style="card",
    )


def recipe_card(recipe: CommandRecipe) -> DocCollapsible:
    return DocCollapsible(
        recipe.title,
        (DocCode(recipe.code, recipe.language_label),),
        summary=recipe.summary,
        style="card",
    )


def _legend() -> DocList:
    return DocList(
        tuple(
            DocItem(f"{operation_chip(label, tone)} {meaning[0].upper()}{meaning[1:]}.")
            for tone, (label, meaning) in TONE_MEANINGS.items()
        )
    )


def _goal_blocks(goal: ExampleGoal) -> tuple[DocBlock, ...]:
    return (
        DocHeading(goal.title, goal.icon_name, goal.anchor),
        DocText(goal.summary),
        *(scenario_card(scenario) for scenario in goal.scenarios),
    )


def _blocks() -> tuple[DocBlock, ...]:
    blocks: list[DocBlock] = [
        DocDiagram(
            "ai-loop",
            "Ask, preview, approve, write",
            "You ask in plain words. The assistant reads with BeatNeat's operations and "
            "prepares a preview of every change. Nothing is written until you approve. "
            "BeatNeat then verifies and records each file change.",
        ),
        DocCallout(
            "info",
            "Looking is free",
            "Reads, audits and reports never change a file. Ask as many questions as you like.",
            icon_name="research",
        ),
        DocCallout(
            "safety",
            "Every change is previewed",
            "A write needs the confirmation identifier of its own preview, so the assistant "
            "must show you the effects first; nothing is written without your approval or a "
            "setting you chose, such as Full Auto.",
        ),
        DocCallout(
            "tip",
            "Check Activity for Undo",
            "Full file backup (the default) keeps the originals for Undo. Database history "
            "only keeps the old tags of an Apply for Undo and releases the backup. Removed "
            "copies go to the recovery folder or the Recycle Bin.",
            icon_name="history",
        ),
        DocHeading("Connect an assistant", "automation", f"{SECTION_ID}/setup"),
        DocText(
            "Open <b>Settings &gt; AI providers &gt; AI apps</b> and tick Claude Code, the Claude "
            "app, Codex and the ChatGPT app, Grok Build or Antigravity. No key is needed. Clear "
            "the tick to remove the connection. Setup shows the same list."
        ),
        DocText(
            "A connected app can look at your library and prepare changes. <b>Let them apply "
            "changes too</b>, below the list, also lets it apply them, each after its preview and "
            "confirmation. No app can turn that on by itself."
        ),
        DocText(
            "<b>By hand, for a copy you run from the source code.</b> In Claude Code, one command "
            "registers BeatNeat's MCP server for every project. "
            "<code>D:\\Apps\\BeatNeat</code> stands for the folder BeatNeat is in."
        ),
        DocCode(CLAUDE_CODE_SETUP, "PowerShell"),
        DocText(
            "<b>The Claude app or another MCP client.</b> Add the server to the client's MCP "
            "configuration; for the Claude app that is <code>claude_desktop_config.json</code>. "
            "Stdio keeps everything on this computer."
        ),
        DocCode(CLAUDE_DESKTOP_SETUP, "claude_desktop_config.json"),
        DocText(
            "Any other MCP client starts the same command with the same arguments, or connects "
            "to <code>beatneat automation mcp --transport streamable-http</code> on this "
            "computer. Scripts and programs that don't speak MCP reach the same operations "
            "through the command line (CLI) or the local HTTP API; see "
            f'<a href="doc:{SECTION_ID}/cli">Command line</a> below.'
        ),
        DocCallout(
            "info",
            "One writer at a time",
            "The MCP server your assistant starts takes BeatNeat's writer lease. While this "
            "window or an automation API server holds it, the assistant can read everything but "
            "its changes are refused; once that one stops, the MCP server takes over and "
            "recovers first. Close this window, or send long jobs to the API server as runs.",
        ),
        DocHeading("What to ask, goal by goal", "documentation", f"{SECTION_ID}/goals"),
        DocText(
            "Each card shows what you say. Open it for what happens (the operations the "
            "assistant calls, in order) and what you get. The chips' colours:"
        ),
        _legend(),
    ]
    for goal in EXAMPLE_GOALS:
        blocks.extend(_goal_blocks(goal))
    blocks.extend(
        (
            DocHeading("More things to ask", "documentation", f"{SECTION_ID}/more"),
            bullets(
                *(f"“{prompt}” {operation_chip(name, 'read')}" for prompt, name in MORE_PROMPTS)
            ),
            DocHeading("Command line", "tools", f"{SECTION_ID}/cli"),
            DocText(
                "Everything the assistant can do, you can script too. Each operation has the "
                "same name in the command line (CLI), the HTTP API and MCP, where its tool name "
                "has underscores for the dots (<code>library_scan</code>). The recipes write "
                "<code>beatneat</code>; from the folder BeatNeat is in, put "
                "<code>uv run</code> in front."
            ),
            DocCallout(
                "tip",
                "JSON on PowerShell",
                "Windows PowerShell 5.1 takes the double quotes out of JSON typed on the command "
                "line, so the recipes put JSON in a file and pass <code>--input-file</code>. "
                "Save it as UTF-8 without a byte-order mark.",
            ),
            *(recipe_card(recipe) for recipe in COMMAND_RECIPES),
            DocCallout("tip", "Good habits for assistants", GOOD_HABITS),
            DocText(
                'See also <a href="doc:assistant">The Assistant</a>, which answers questions '
                'about your library inside this window, <a href="doc:maintenance">Maintenance '
                "and support</a> for the automation server, drains and runs, and "
                '<a href="doc:apply">Apply, artwork, backups, and Undo</a>. On GitHub, the '
                "Automation guide lists every operation with its arguments and its safety class, "
                "and the AI and command-line examples page holds these examples."
            ),
        )
    )
    return tuple(blocks)


AI_EXAMPLES_SECTION: Final = DocumentationSection(
    SECTION_ID,
    SECTION_TITLE,
    "automation",
    (
        "Connect an AI assistant such as Claude, or a script, and run your library by describing "
        "what you want: BeatNeat reads first, shows every change before it happens and writes "
        "nothing until you approve."
    ),
    (
        "This chapter shows what you can ask for each goal, which of BeatNeat's operations "
        "the assistant calls for it, and what you get, then the same work as command-line "
        "recipes. The assistant chooses from more than 300 operations, the same ones the "
        "desktop, the command line and the local HTTP API use.",
    ),
    blocks=_blocks(),
    settings_links=tuple(
        SETTINGS_BY_FIELD[field].link
        for field in (
            "automation_token_file_enabled",
            "automation_playback_token_enabled",
            "automation_client_retry_seconds",
            "desktop_takeover_idle_seconds",
        )
    ),
)


def chapter_operations() -> tuple[str, ...]:
    """Every operation the chapter names as a chip, in reading order (each once)."""

    texts: list[str] = []
    for goal in EXAMPLE_GOALS:
        for scenario in goal.scenarios:
            texts.extend(_step_markup(step) for step in scenario.steps)
            if scenario.undo:
                texts.append(_undo_markup(scenario))
    texts.extend(operation_chip(name, "read") for _prompt, name in MORE_PROMPTS)
    names = (name for text in texts for name in OPERATION_CHIP.findall(text))
    return tuple(dict.fromkeys(names))


__all__ = [
    "AI_EXAMPLES_SECTION",
    "CLAUDE_CODE_SETUP",
    "CLAUDE_DESKTOP_SETUP",
    "COMMAND_RECIPES",
    "EXAMPLE_GOALS",
    "MORE_PROMPTS",
    "OPERATION_CHIP",
    "SECTION_ID",
    "SECTION_TITLE",
    "TONE_MEANINGS",
    "CommandRecipe",
    "ExampleGoal",
    "ExampleScenario",
    "ExampleStep",
    "chapter_operations",
    "operation_chip",
    "recipe_card",
    "scenario_blocks",
    "scenario_card",
]
