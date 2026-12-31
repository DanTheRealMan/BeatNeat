"""The full guide's Glossary section (0.8.36, part DOC).

The same terms as ``docs/glossary.md`` (``tests/unit/test_documentation_links.py`` keeps the two
lists equal), each with a short meaning and, where one exists, a link to the section that explains
it. The state words come from ``design_system.STATE_VOCABULARY``, so the table always matches the
badges the app paints.
"""

from __future__ import annotations

from beatneat.ui.design_system import STATE_VOCABULARY
from beatneat.ui.documentation_model import (
    DocCallout,
    DocHeading,
    DocTable,
    DocText,
    DocumentationSection,
)

# (term, meaning) in alphabetical order, grouped as the GitHub glossary groups them. A meaning is
# rich text: <b> for UI names, <i> for another glossary term, doc: links to the guide.
GLOSSARY_GROUPS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    (
        "A\u2013F",
        "glossary/a-f",
        (
            (
                "Album artist",
                "The artist an album is filed under, as distinct from each track's artist: "
                "Various Artists for a compilation, the band for its own album. Settings decide "
                'how it is chosen (<a href="doc:business-logic/release">original release '
                "policy</a>).",
            ),
            (
                "Apply",
                "The action that writes approved changes to files: a verified, journaled "
                "transaction with a <i>backup</i> and <i>Undo</i>. Approving alone writes "
                'nothing (<a href="doc:apply">Apply, artwork, backups, and Undo</a>).',
            ),
            (
                "Approve",
                "Record your decision that a <i>proposal</i> is right. It writes nothing: the "
                "change waits in the apply bar until you <i>Apply</i> it, or <i>Full Auto</i> "
                "writes it. Key: <code>A</code>.",
            ),
            (
                "Audit (integrity check)",
                "A read-only check of a file's structure: frames, tag boundaries, a length that "
                "agrees with the header. It reports <b>Pass</b>, <b>Attention</b> or "
                '<b>Fail</b> (<a href="doc:audio-integrity">Audio integrity check</a>).',
            ),
            (
                "Backup",
                "The copy of a file taken before a write, verified before the write starts; "
                "<i>Undo</i> restores it. The backup strategy (<b>Settings &gt; Backups and "
                "recovery &gt; Backups and Undo</b>) decides whether it is kept after the write.",
            ),
            (
                "Confirmation id",
                "The identifier a <i>preview</i> returns. A write must quote it, so nothing is "
                "written that was not shown first.",
            ),
            (
                "Deep Research",
                "The research step that works out a recording's original album and date, keeping "
                "every piece of evidence it used. It runs only for weak or incomplete results "
                '(<a href="doc:deep-research">Deep Research</a>).',
            ),
            (
                "Duplicate copy",
                "Another file holding the same recording, proved by its audio, not its name. "
                "Removed copies go to the Recycle Bin or the <i>recovery folder</i>, never deleted "
                '(<a href="doc:duplicates">Duplicates</a>).',
            ),
            (
                "Evidence",
                "What a <i>proposal</i> rests on: the fingerprint match, provider statements, "
                "release dates, covers and earlier decisions. Review's evidence drawer "
                "(<code>E</code>) shows it.",
            ),
            (
                "Fingerprint",
                "A Chromaprint summary of a file's audio, computed on your computer by "
                "<code>fpcalc</code>. For a lookup, AcoustID receives the fingerprint, duration "
                "and both keys, never audio "
                '(<a href="doc:fingerprinting">Fingerprinting</a>).',
            ),
            (
                "Full Auto",
                "The opt-in mode that writes what the evidence proves without waiting for "
                "Review: <b>Full Auto Process</b> in <b>Settings &gt; Automation &gt; Full "
                "Auto</b>, off by default. Everything else waits for Review "
                '(<a href="doc:business-logic/full-auto">Full Auto decisions</a>).',
            ),
        ),
    ),
    (
        "G\u2013M",
        "glossary/g-m",
        (
            (
                "Help and the full guide",
                "<b>Help</b> is the side panel <code>F1</code> or <code>?</code> opens beside "
                "any workspace. <b>The full guide</b> is this page, opened from Help's "
                "<b>Open the full guide</b>.",
            ),
            (
                "Journal",
                "The durable record of every write: what was intended, each step and the result. "
                'It makes <i>Undo</i> and crash recovery possible (<a href="doc:history">All '
                "journal entries</a>).",
            ),
            (
                "Keep as is",
                "The Review decision that keeps a track's current tags: its candidates are set "
                "aside and the track stays <i>Unresolved</i>.",
            ),
            (
                "Manifest",
                "The exact, versioned list of changes a write may make, bound to the file it was "
                "previewed for. If the file changes after the preview, the write refuses.",
            ),
            (
                "MusicBrainz mirror",
                "Your own copy of the MusicBrainz database, faster than the public service's one "
                'request per second (<a href="doc:providers">Identification providers and '
                "cache</a>).",
            ),
        ),
    ),
    (
        "N\u2013R",
        "glossary/n-r",
        (
            (
                "Operation",
                "One function of the CLI, the HTTP API and the MCP server, such as the "
                "duplicates audit, with its safety class "
                '(<a href="doc:ai-and-cli-examples">Using BeatNeat with AI</a>).',
            ),
            (
                "Operation run",
                "A long operation running on the background server as a resumable job, with "
                "progress, pause, resume and stop.",
            ),
            (
                "Preview",
                "The read-only first half of every write: exactly what would change and why, "
                "with a <i>confirmation id</i>.",
            ),
            (
                "Profile (settings profile)",
                "A file of your settings to move between computers. It never holds credentials "
                'or this computer\'s paths (<a href="doc:settings-profiles">Portable settings '
                "profiles</a>).",
            ),
            (
                "Proposal",
                "BeatNeat's suggested change to a track's tags, cover or file name, shown in "
                "Review beside the current values and the <i>evidence</i>. It changes nothing "
                "until it is approved and applied.",
            ),
            (
                "Provider",
                "An online service BeatNeat asks: AcoustID, MusicBrainz, Wikidata, Apple, "
                "Deezer, Discogs, the Cover Art Archive and others. Online lookup is off until "
                'you enable it (<a href="doc:providers">Identification providers and '
                "cache</a>).",
            ),
            (
                "Recording and release",
                "A <i>recording</i> is one performance (the audio a fingerprint names); a "
                "<i>release</i> is an album, single or compilation edition that carries it. "
                "BeatNeat looks for the release it first appeared on.",
            ),
            (
                "Recording confidence and release confidence",
                "Two separate scores on every proposal: how sure the match of the audio is, and "
                "how sure the chosen album is.",
            ),
            (
                "Recovery folder",
                "The folder BeatNeat manages for originals it replaced and copies it removed. "
                "Nothing in it is deleted without your choice, and <i>Undo</i> restores from it "
                "(<b>Settings &gt; Backups and recovery &gt; Backups and Undo</b>).",
            ),
            (
                "Research lane",
                "A parallel line of identification or <i>Deep Research</i> work. More lanes help "
                "only with a <i>MusicBrainz mirror</i>.",
            ),
            (
                "Review",
                "The workspace where you decide on proposals: <b>Approve</b>, <b>Keep as is</b>, "
                "<b>Skip</b>, or correct the values "
                '(<a href="doc:review">Review proposals and evidence</a>).',
            ),
            (
                "Rule conflict",
                "Two album or credit rules your settings let disagree on one track. BeatNeat "
                "follows a fixed precedence and records which rule won "
                "(<b>Settings &gt; Albums and releases &gt; Rule conflicts</b>).",
            ),
        ),
    ),
    (
        "S\u2013Z",
        "glossary/s-z",
        (
            (
                "Safe Mode",
                "A session-only start that turns off network access, settings saves and media "
                'writes, for troubleshooting (<a href="doc:maintenance">Maintenance and '
                "support</a>).",
            ),
            (
                "Scan",
                "Reading your library folders into the inventory: tags and technical facts only. "
                'A scan never changes a file (<a href="doc:library">Library</a>).',
            ),
            (
                "Skip",
                "Leave a proposal for later and select the next one that still needs a "
                "decision; it waits under Skipped for this session. Key: <code>S</code>. An "
                "approved proposal stays in the next Apply: Undo the decision (<code>U</code>) "
                "takes it out, and Skip asks whether to do that.",
            ),
            (
                "Tranche job",
                "A reviewed decisions document written end to end by the background server, with "
                "hash checks and its state kept in the database.",
            ),
            (
                "Undo",
                "Reverse a write from <b>Activity</b>, restoring the <i>backup</i> or the copy in "
                'the <i>recovery folder</i> (<a href="doc:activity">Activity</a>).',
            ),
            (
                "Unresolved",
                "A track whose candidates were not good enough to propose. BeatNeat leaves it "
                "rather than guess.",
            ),
            (
                "Write",
                "What happens to a file when a change is applied: its tags, cover or name change "
                "through the verified transaction. Only amber controls start a write.",
            ),
            (
                "Writer lease",
                "The single claim on the database that lets one BeatNeat process write at a "
                "time: the desktop or the background server. The other is read-only until it "
                "takes over.",
            ),
        ),
    ),
)

GLOSSARY_TERMS: tuple[str, ...] = tuple(
    term for _letters, _anchor, entries in GLOSSARY_GROUPS for term, _meaning in entries
)

_COLOURS = {"neutral": "neutral", "accent": "indigo", "ok": "green", "danger": "red"}


def _state_rows() -> tuple[tuple[str, str, str, str], ...]:
    rows = []
    for state in STATE_VOCABULARY:
        colour = _COLOURS.get(state.tone, state.tone)
        if state.emphasis == "outline" and state.tone != "neutral":
            colour += " outline"
        rows.append((f"<b>{state.word}</b>", state.glyph, colour, state.meaning))
    return tuple(rows)


def _blocks() -> tuple[DocHeading | DocText | DocTable | DocCallout, ...]:
    blocks: list[DocHeading | DocText | DocTable | DocCallout] = [
        DocText(
            "In alphabetical order. A word in <i>italics</i> has its own entry; a link opens the "
            "section that explains it."
        ),
    ]
    for letters, anchor, entries in GLOSSARY_GROUPS:
        blocks.append(DocHeading(letters, anchor=anchor))
        blocks.append(
            DocTable(
                ("Term", "Meaning"),
                tuple((f"<b>{term}</b>", meaning) for term, meaning in entries),
                stretch=(2, 5),
            )
        )
    blocks.append(DocHeading("State words", anchor="glossary/state-words"))
    blocks.append(
        DocText(
            "Every track shows one state word. The colour is a second signal; the word and its "
            "symbol carry the meaning."
        )
    )
    blocks.append(
        DocTable(("Word", "Symbol", "Colour", "Means"), _state_rows(), stretch=(2, 1, 2, 5))
    )
    blocks.append(
        DocCallout(
            "info",
            "On GitHub too",
            "The same glossary is <code>docs/glossary.md</code> in the repository, with links "
            "into the user guide.",
        )
    )
    return tuple(blocks)


GLOSSARY_SECTION = DocumentationSection(
    "glossary",
    "Glossary",
    "documentation",
    "The words BeatNeat uses, what each means, and where to read more.",
    (),
    blocks=_blocks(),
)
