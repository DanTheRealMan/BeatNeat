"""The Help panel's topics, built from the in-app documentation (0.8.4).

Every section of the full guide (``ui/documentation_workspace.DOCUMENTATION_SECTIONS``) is a Help
topic: its title, a short intro (``HELP_INTROS`` where the section's summary is not one), the
section's settings links and the section itself for "Open the full guide". Nothing here repeats
the guide's text; the search reads the guide's own words.

Two topics have no section of their own: ``help`` (Help and the tour) and ``state-badges`` (the
Legend: every state word, generated from ``design_system.STATE_VOCABULARY``).

A topic is chosen for what the user is looking at: the focused control's nearest ancestor named in
``CONTROL_TOPICS``, else the current workspace page (``WORKSPACE_TOPICS``). Both maps name their
widgets by ``objectName``; ``tests/ui/test_v084d_help_panel.py`` fails when one is missing from the
main window.

The key hints list only keys the application really handles. Text rules: sentence case, plain
words, no internal rule codes.

0.8.59: a topic is cheap to build; its search text (every word of its guide section) is built
for all topics at once on the first search, off the GUI thread. ``search_help_groups`` returns
the topics, settings and keys that hold a query's words, each group ranked, optionally limited to
a page's or a focused control's scope (``page_scope``, ``setting_scope``).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from functools import cache
from typing import Literal

from beatneat.messages import current_catalog
from beatneat.ui import messages_help_routes as routes
from beatneat.ui import messages_pages as msg
from beatneat.ui.design_system import STATE_VOCABULARY
from beatneat.ui.documentation_business_logic import SETTINGS_REFERENCE, SettingReference
from beatneat.ui.documentation_model import (
    DocBlock,
    DocCallout,
    DocCode,
    DocCollapsible,
    DocDiagram,
    DocHeading,
    DocItem,
    DocList,
    DocSettingsLinks,
    DocTable,
    DocText,
    DocumentationSection,
    SettingsLink,
)
from beatneat.ui.documentation_related import (
    HELP_TOPIC_ID,
    RELATED_TOPICS,
    STATE_BADGES_TOPIC_ID,
    RelatedTopics,
)
from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS
from beatneat.ui.duplicate_step_keys import STEP_KEYS
from beatneat.ui.guide_tasks import TASK_TOPICS
from beatneat.ui.help_directions import Directions, directions
from beatneat.ui.look_alikes_keys import LOOK_ALIKE_KEYS
from beatneat.ui.messages_tools_plex import PLEX_PLAYLISTS_UNDO_NEW
from beatneat.ui.navigation_history import BACK_KEYS, FORWARD_KEYS
from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace, workspace_shortcuts
from beatneat.ui.related_settings import setting_for_link, setting_references_by_control
from beatneat.ui.review_keys import REVIEW_KEYS


@dataclass(frozen=True, slots=True)
class KeyHintSpec:
    """One keyboard shortcut: the keys pressed together, and what they do."""

    keys: tuple[str, ...]
    action: str
    # 0.8.65: a heading Help shows above the first key of each group ("Decide").
    group: str = ""

    @property
    def text(self) -> str:
        return "+".join(self.keys)


@dataclass(frozen=True, slots=True)
class HelpTopic:
    """One Help panel topic."""

    topic_id: str
    title: str
    intro: str
    # The full-guide section "Open the full guide" opens.
    section_id: str
    keys: tuple[KeyHintSpec, ...] = ()
    related: RelatedTopics = ()
    settings: tuple[SettingsLink, ...] = ()
    # 0.8.x (unreleased, part X): words a search for which ranks this topic first, as a title
    # holding the word would ("ai", "mcp", "command line").
    keywords: tuple[str, ...] = ()
    # The packaged icon of the topic's guide section (documentation_rendering.navigation_icon).
    icon_name: str = "documentation"
    # The rail row of the workspace the topic explains (navigation_map.Workspace), if any.
    workspace_row: int | None = None

    def directions(self) -> Directions:
        return directions(self.topic_id)

    @property
    def search_text(self) -> str:
        """Casefolded plain text of the topic, its card and its guide section, for the search.

        0.8.59: built for every topic at once on the first search (about 90 ms), never to show
        a topic; the Help panel searches off the GUI thread (``search_help_groups``)."""

        return _search_texts(current_catalog().language).get(self.topic_id, "")


# Short intros for the topics whose guide summary is a reference line rather than an introduction.
HELP_INTROS: dict[str, str] = {
    "overview": (
        "BeatNeat suggests corrections. You approve and apply them. Full file backup (the "
        "default) keeps the originals for Undo."
    ),
    "library": (
        "Choose the folders that hold your music, then press Scan now; scanning only reads "
        "files. Each count above the table lists its tracks, the State column says how far a "
        "track has come, and the bar above the table acts on the tracks you select."
    ),
    "albums": (
        "Albums shows the library as covers, opened on the albums whose covers need attention. "
        "Each tile has at most one badge; Details says why in one sentence. Choose a cover… "
        "opens Write a cover for the album's files; for a Mixed covers album, Use the album's "
        "main cover… writes the picture most of its tracks carry to the odd ones, after you look "
        "at every cover. Nothing changes until you confirm."
    ),
    "review": (
        "Approve the proposals you agree with (A), then apply them together from the amber bar. "
        "By default, Apply asks before writing. Activity can undo changes when the backups are "
        "kept. Why this proposal explains the choices."
    ),
    "apply": (
        "Apply writes the changes you approved. BeatNeat backs up and checks each file. Activity "
        "offers Undo when the backup is kept."
    ),
    "duplicates": (
        "Copies of one recording, side by side: the kept copy first, then each copy to remove. "
        "Remove asks once; the copies go to the Recycle Bin or the recovery folder, and their Plex "
        "ratings, plays and playlist entries go to the kept copy. Files with a video track are "
        "left out; Show in Library lists them."
    ),
    "history": (
        "Every decision and every transaction step, in Activity's All journal entries. Times "
        "are local; the journal never authorizes a write. Check and resolve shows an interrupted "
        "change's files as they are now and records your decision without changing a file."
    ),
    "activity": (
        "One row per thing you did, newest first, times local. Undo restores files from kept "
        "backups. Revoke withdraws approvals not applied yet."
    ),
    "tools": routes.TOOLS.text,
    "settings": (
        "Settings come in groups, essentials first and the rest under Advanced. Sub-groups gather "
        "the settings that work together; a setting that depends on another sits under it. F1 "
        "explains the setting you are on, and the round i button opens more where the row cannot "
        "say it all; nothing is saved until you press Save."
    ),
    "fingerprinting": (
        "A fingerprint identifies a recording by its sound, whatever its tags say. BeatNeat "
        "computes it on this PC with Chromaprint's fpcalc."
    ),
    "providers": (
        "Online lookups send a fingerprint and tags, never the audio, to AcoustID and "
        "MusicBrainz. They are off until you allow them."
    ),
    "plex": (
        "BeatNeat can tell your Plex server about the files it changed, so Plex shows the new "
        "tags and covers. The files stay the authority. In Plex playlists, choose As listed, "
        "Randomize, or a field and a direction for a new playlist. Pick Randomize again to "
        "reshuffle. Existing playlists show both orders. Preview and confirm each write. "
        "Choose From M3U file to create a new playlist in file order. Preview lists any "
        "songs left out. " + PLEX_PLAYLISTS_UNDO_NEW.text + " "
        "If creation stops, check Plex and choose Undo or Keep the list and close this change."
    ),
    "analytics": (
        "Your library in charts. Every bar opens the tracks it counts in Library; Ctrl+click "
        "(Cmd+click on a Mac) selects several to open together. Every chart has a table view, "
        "and nothing here changes files."
    ),
    "review-in-a-browser": (
        "Open Review in a browser on this computer. It signs in through BeatNeat and never "
        "receives the API token. You can allow decisions and Apply separately."
    ),
    "assistant": (
        "Ask about your library in plain words. The Assistant reads and proposes; research "
        "starts only when you click, and it never changes files. You choose who answers and what "
        "may be sent."
    ),
    "ai-and-cli-examples": (
        "Connect an AI assistant such as Claude, or a script, to BeatNeat: what to ask for "
        "each goal, the operations it calls, and command-line recipes. Looking changes nothing. "
        "Preview file changes first. File Undo needs the kept backups."
    ),
}

# 0.8.x (unreleased, part X): a search for one of these words ranks the topic first.
SEARCH_KEYWORDS: dict[str, tuple[str, ...]] = {
    "review-in-a-browser": ("browser", "web", "second screen", "review in a browser", "sign in"),
    # 0.8.63: the Other media servers topic.
    "media-servers": (
        "jriver",
        "media center",
        "mcws",
        "media network",
        "kodi",
        "json-rpc",
        "libreelec",
        "coreelec",
        "jellyfin",
        "emby",
        "navidrome",
        "lidarr",
        # 0.8.64: JRiver phase 2.
        "smartlist",
        "own jriver fields",
    ),
    "ai-and-cli-examples": (
        "ai",
        "claude",
        "mcp",
        "command line",
        "cli",
        "script",
        "terminal",
        "powershell",
        "http api",
        "examples",
    ),
}

_HELP_TOPIC_INTRO = (
    "Help shows the topic for what you are looking at. Press F1 or ? anywhere, search every "
    "topic, take the tour again or open the full guide (Ctrl+F1)."
)
_STATE_BADGES_INTRO = (
    "Every state is a word with a glyph and a tone, so colour is never the only signal. Amber "
    "is kept for controls that change files."
)

# Each rail row's label by workspace.
NAV_ENTRY_LABELS = {entry.workspace: entry.label for entry in NAV_ENTRIES}

# 0.9.10: works in the whole window (it was the Tools list's own).
FIND_TOOL_KEYS: tuple[str, ...] = ("Ctrl", "K")

# 0.8.58: the full guide at the page Help shows (with Help closed: at what you are looking at).
FULL_GUIDE_KEY = KeyHintSpec(("Ctrl", "F1"), "The full guide for what you are looking at")

# The keys every workspace shares. Ctrl+1 onwards follow the navigation rail's order (the
# workspace map: Home, Library, Review, Duplicates, Tools, Activity, Analytics, Settings and,
# 0.8.61, Documentation), so they come from it.
EVERYWHERE_KEYS: tuple[KeyHintSpec, ...] = (
    KeyHintSpec(("F1",), "Help for what you are looking at"),
    FULL_GUIDE_KEY,
    KeyHintSpec(("?",), "Help, outside a text field"),
    KeyHintSpec(("Esc",), "Close Help or the tour"),
    *(
        KeyHintSpec(tuple(sequence.split("+")), NAV_ENTRY_LABELS[workspace])
        for sequence, workspace in workspace_shortcuts()
    ),
    KeyHintSpec(FIND_TOOL_KEYS, "Find a tool by its name or a task"),
    # 0.8.61: the top bar's Back and Forward (the mouse's back and forward buttons too).
    KeyHintSpec(BACK_KEYS, "Back to the place you were before (the mouse's back button too)"),
    KeyHintSpec(FORWARD_KEYS, "Forward again after Back (the mouse's forward button too)"),
)

_TABLE_KEYS: tuple[KeyHintSpec, ...] = (
    KeyHintSpec(("Space",), "Check or clear the focused row"),
    KeyHintSpec(("Enter",), "Open the focused file name in the Windows default player"),
)

TOPIC_KEYS: dict[str, tuple[KeyHintSpec, ...]] = {
    # 0.8.10: the Library's table (its rows have no checkboxes).
    "library": (
        KeyHintSpec(("/",), "Focus the track search"),
        KeyHintSpec(("Up",), "Select the track above"),
        KeyHintSpec(("Down",), "Select the track below"),
        KeyHintSpec(("Shift", "Down"), "Add the next track to the selection"),
        KeyHintSpec(("Ctrl", "A"), "Select every listed track"),
        KeyHintSpec(("Space",), "Play the selected track, or stop it"),
        KeyHintSpec(("Enter",), "Show and focus the track details"),
        KeyHintSpec(("F2",), "Open Edit tags for the selection"),
        KeyHintSpec(("Tab",), msg.LIBRARY_EDIT_HELP_TAB.text),
        KeyHintSpec(("Ctrl", "Enter"), msg.LIBRARY_EDIT_HELP_WRITE.text),
        KeyHintSpec(("Esc",), msg.LIBRARY_EDIT_HELP_ESCAPE.text),
        # 0.8.21: the right-click menu (ui/track_context_menu.py); the Menu key does the same.
        KeyHintSpec(("Shift", "F10"), "Every action for the selected tracks (or the Menu key)"),
    ),
    # The Albums view's grid and list.
    "albums": (
        KeyHintSpec(("Right",), "The next album (Left: the one before)"),
        KeyHintSpec(("Down",), "The album below (Up: above)"),
        KeyHintSpec(("Space",), "Add the focused album to the selection, or take it out"),
        KeyHintSpec(("Shift", "Right"), "Extend the selection"),
        KeyHintSpec(("Ctrl", "A"), "Select every album shown"),
        KeyHintSpec(("Enter",), "Show the album's details"),
        KeyHintSpec(("Esc",), "Clear the selection, then close the details"),
        KeyHintSpec(("Shift", "F10"), "Every action for the selected albums (or the Menu key)"),
    ),
    # 0.8.5: exactly Review's own keys (ui/review_keys.py); 0.8.65: grouped by task.
    "review": tuple(KeyHintSpec(key.keys, key.action, key.group) for key in REVIEW_KEYS),
    # 0.8.10: the groups list and the copies.
    "duplicates": (
        KeyHintSpec(("Up",), "In the groups: the group above"),
        KeyHintSpec(("Down",), "In the groups: the group below"),
        KeyHintSpec(("Tab",), "Move to the copies and their actions"),
        KeyHintSpec(("Space",), "On Remove this copy: keep or remove that copy"),
        KeyHintSpec(("Shift", "F10"), "The group's or the file's actions (or the Menu key)"),
        # 0.8.59: Step through's keys, the same as Review's for the same action.
        *(KeyHintSpec(key.keys, key.action) for key in STEP_KEYS),
        # 0.9.10: Fingerprint look-alikes' keys (ui/look_alikes_keys.py).
        *(KeyHintSpec(key.keys, key.words.text) for key in LOOK_ALIKE_KEYS),
    ),
    # 0.8.9: Activity's and Tools' own keys.
    "activity": (
        KeyHintSpec(("Tab",), "Move between the filters, the search and the rows"),
        KeyHintSpec(("Space",), "On a row's arrow: show or hide its tracks and journal"),
        KeyHintSpec(("Shift", "F10"), "On a row: its tracks' actions and Undo (or the Menu key)"),
    ),
    "tools": (
        KeyHintSpec(("Space",), "In the results: check or clear the focused row"),
        KeyHintSpec(("Tab",), "Move to Preview, then Apply"),
    ),
    # 0.8.6: a chart takes the focus; its marks are read and opened from the keyboard.
    "analytics": (
        KeyHintSpec(("Tab",), "Move to the next chart, tile or control"),
        KeyHintSpec(("Left",), "On a chart: the previous bar or point, with its value"),
        KeyHintSpec(("Right",), "On a chart: the next bar or point, with its value"),
        KeyHintSpec(("Enter",), "On a chart or tile: open its tracks (or the selected marks)"),
        # 0.8.61: several marks of a chart at once.
        KeyHintSpec(("Space",), "On a chart: select the focused mark, or take it out"),
        KeyHintSpec(("Ctrl", "Click"), "Select a mark too (Cmd+click on a Mac)"),
        KeyHintSpec(("Shift", "F10"), "On a chart: its menu (also the Menu key or a long press)"),
        KeyHintSpec(("Esc",), "On a chart: clear the selection, else hide the value"),
    ),
    "settings": (
        # 0.8.x (unreleased): a narrow window shows the Group choice box instead of the list.
        KeyHintSpec(
            ("Up",),
            "In the group list, or the Group box when narrow: the group above (Down: below)",
        ),
        KeyHintSpec(("Tab",), "Move to a setting's i button, then to the setting"),
        KeyHintSpec(("Space",), "On an i button: explain the setting here"),
        KeyHintSpec(("Shift", "F1"), "Explain the focused setting in a tooltip"),
        KeyHintSpec(("Enter",), "In the search: open the first result"),
        KeyHintSpec(("Ctrl", "Enter"), "Save the unsaved changes"),
        # 0.8.58: the divider between the names and the controls.
        KeyHintSpec(
            ("Right",),
            "On the column divider: wider descriptions (Left: narrower; Home: fit the widest)",
        ),
    ),
    HELP_TOPIC_ID: (
        KeyHintSpec(("F1",), "Open Help on the focused control"),
        KeyHintSpec(("Esc",), "Close Help and return to where you were"),
    ),
    "assistant": (
        KeyHintSpec(("Ctrl", "Shift", "A"), "Open or close the Assistant"),
        KeyHintSpec(("Enter",), "Send the question"),
        KeyHintSpec(("Shift", "Enter"), "Start a new line in the question"),
        KeyHintSpec(("Esc",), "Close the Assistant and return to where you were"),
    ),
}

# Workspace page objectName -> topic: every page of the workspace stack (navigation_map.Workspace).
# Home opens the overview until it has a topic of its own.
WORKSPACE_TOPICS: dict[str, str] = {
    "homeWorkspace": "overview",
    "libraryPage": "library",
    "reviewPage": "review",
    "duplicatesPage": "duplicates",
    "toolsPage": "tools",
    "activityPage": "activity",
    "researchRoutePlaceholder": "deep-research",
    "analyticsWorkspace": "analytics",
    "settingsPage": "settings",
    "documentationPage": "documentation",
}

# A focused control inside one of these widgets opens its topic (the nearest ancestor wins).
CONTROL_TOPICS: dict[str, str] = {
    "fullAutoProcessButton": "full-auto",
    "fullAutoDecisionPanel": "full-auto",
    "reviewIntakeInbox": "inbox",
    "activityChip_inbox": "inbox",
    "topBar": HELP_TOPIC_ID,
    "helpButton": HELP_TOPIC_ID,
    "assistantButton": "assistant",
    "assistantPanel": "assistant",
    "navigationRail": "overview",
    # 0.8.62: the Needs you button in a title row and its list (the desktop's overview).
    "needsYouButton": "overview",
    "needsYouPanel": "overview",
    "auditSelectedButton": "audio-integrity",
    "repairTruncatedFramesButton": "audio-integrity",
    "repairDurationHeaderButton": "audio-integrity",
    "repairFlacButton": "audio-integrity",
    "replaceFromBackupButton": "audio-integrity",
    "convertLosslessButton": "lossless-conversion",
    "contentMismatchButton": "audio-integrity",
    "fingerprintSelectedButton": "fingerprinting",
    "identifySelectedButton": "providers",
    "researchSelectedButton": "deep-research",
    "syncPlexButton": "plex",
    "syncPlexFolderButton": "plex",
    "reviewDamagedSourcesPanel": "damaged-sources",
    # 0.8.x (unreleased; part Y): Library health's fingerprint lines and the Unreadable files list.
    "homeFingerprintRetryLine": "fingerprinting",
    "homeUnreadableLine": "damaged-sources",
    # 0.8.37 (part LE): Library health's recovery folder line opens the recovery space topic.
    "homeRecoveryLine": "apply",
    # 0.8.59: the same checks folded into Library quality's All good chips.
    "homeFingerprintsChip": "fingerprinting",
    "homeReadableFilesChip": "damaged-sources",
    "homeRecoveryChip": "apply",
    "reviewDecisionsPanel": "reviewer-decisions",
    "reviewerDecisionPanel": "reviewer-decisions",
    "reviewApplyBar": "apply",
    "applySelectedChangesButton": "apply",
    "approveAndApplyChangesButton": "apply",
    "renameSelectedFilesButton": "apply",
    # 0.8.11: sections of the Settings groups.
    "identificationFingerprintsSettings": "fingerprinting",
    "identificationFingerprintsAdvancedSettings": "fingerprinting",
    "identificationSourcesSettings": "providers",
    "identificationRatesAdvancedSettings": "providers",
    "plexSettingsGroup": "plex",
    "historyTabs": "history",
    # 0.8.6: Home's library health opens the Analytics topic.
    "homeHealthPanel": "analytics",
    # 0.8.9: Activity's journal (the former History) and a tool's five steps.
    "historyPage": "history",
    "activityInterruptedBanner": "activity",
    # 0.8.61: the recovery list's Check and resolve.
    "checkRecoveryEntriesButton": "history",
    "toolRunPage": "tools",
    # The Albums view (Library's Tracks | Albums switch).
    "libraryAlbumsView": "albums",
    "libraryViewSwitch": "albums",
    # 0.8.17: Use the album's main cover.
    "albumDetailsMainCoverButton": "albums",
    "albumsMainCoverButton": "albums",
    # 0.8.x (unreleased, part X): Settings > Automation > Automation access, where the
    # tokens assistants and scripts use are set.
    "automationAutomationAdvancedSettings": "ai-and-cli-examples",
}

_TAG = re.compile(r"<[^>]+>")
_ICON = re.compile(r"\{icon:[a-z0-9_-]+\}")


def plain_text(markup: str) -> str:
    """Documentation rich text as plain words (tags and icon tokens removed)."""

    return " ".join(html.unescape(_TAG.sub(" ", _ICON.sub(" ", markup))).split())


def _items_text(items: tuple[DocItem, ...]) -> list[str]:
    texts: list[str] = []
    for item in items:
        texts.append(item.text)
        texts.extend(_items_text(item.children))
    return texts


def _block_texts(block: DocBlock) -> list[str]:
    if isinstance(block, DocHeading):
        return [block.text]
    if isinstance(block, DocText):
        return [block.text]
    if isinstance(block, DocList):
        return _items_text(block.items)
    if isinstance(block, DocTable):
        return [*block.headers, *(cell for row in block.rows for cell in row), block.caption]
    if isinstance(block, DocCallout):
        return [block.title, block.text]
    if isinstance(block, DocCode):
        # Plain text: escaped so the markup stripping keeps "<run id>" and "a < b" as words.
        return [block.language_label, html.escape(block.text, quote=False)]
    if isinstance(block, DocDiagram):
        return [block.title, block.description]
    if isinstance(block, DocCollapsible):
        return [text for inner in block.blocks for text in _block_texts(inner)]
    if isinstance(block, DocSettingsLinks):
        return [block.title, *(link.display for link in block.links)]
    return []  # Related cards are searchable in their own destination topic.


def _section_text(section: DocumentationSection) -> str:
    parts = [section.title, section.summary, *section.details]
    for block in section.blocks:
        parts.extend(_block_texts(block))
    parts.extend(link.display for link in section.settings_links)
    return plain_text(" ".join(part for part in parts if part)).casefold()


@cache
def _tool_keywords(language: str) -> dict[str, tuple[str, ...]]:
    """Search the active names alongside English, without switching catalogs."""
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY
    from beatneat.ui.tool_places import TOOL_PLACES
    from beatneat.ui.tool_words import tool_name

    result: dict[str, set[str]] = {}
    for key, entry in TOOLS_BY_KEY.items():
        names = result.setdefault(TASK_TOPICS.get(key, entry.help_topic), set())
        names.add(entry.name.casefold())
        if language != "en":
            names.add(tool_name(key, entry.name).casefold())
        names.update(alias.casefold() for alias in entry.search_aliases)
        if part := TOOL_PLACES[key].part:
            names.update((part.text.casefold(), part().casefold()))
        if entry.shortcut:
            names.update(
                (entry.shortcut.phrase.text.casefold(), entry.shortcut.phrase().casefold())
            )
    return {topic: tuple(sorted(names)) for topic, names in result.items()}


def _topic_for_section(section: DocumentationSection) -> HelpTopic:
    return HelpTopic(
        topic_id=section.section_id,
        title=section.title,
        intro=HELP_INTROS.get(section.section_id, section.summary),
        section_id=section.section_id,
        keys=TOPIC_KEYS.get(section.section_id, ()),
        related=RELATED_TOPICS.get(section.section_id, ()),
        settings=section.settings_links,
        keywords=SEARCH_KEYWORDS.get(section.section_id, ()),
        icon_name=section.icon_name,
        workspace_row=section.workspace_row,
    )


_HELP_TOPIC_WORDS = (
    "help and the tour f1 question mark search guided tour take the tour again first-run setup "
    "open the full guide documentation keys keyboard shortcuts"
)
_STATE_BADGES_WORDS = "what each state badge means legend colours colors tones"


def _help_topic() -> HelpTopic:
    return HelpTopic(
        topic_id=HELP_TOPIC_ID,
        title="Help and the tour",
        intro=_HELP_TOPIC_INTRO,
        section_id="overview",
        keys=TOPIC_KEYS[HELP_TOPIC_ID],
        related=RELATED_TOPICS[HELP_TOPIC_ID],
    )


def _state_badges_topic() -> HelpTopic:
    return HelpTopic(
        topic_id=STATE_BADGES_TOPIC_ID,
        title="What each state badge means",
        intro=_STATE_BADGES_INTRO,
        section_id="overview",
        related=RELATED_TOPICS[STATE_BADGES_TOPIC_ID],
        icon_name="attention",
    )


@cache
def help_topics() -> tuple[HelpTopic, ...]:
    """Every topic: the guide's sections in reading order, then Help and the state badges."""

    return (
        *(_topic_for_section(section) for section in DOCUMENTATION_SECTIONS),
        _help_topic(),
        _state_badges_topic(),
    )


def _card_text(topic_id: str, intro: str) -> str:
    from beatneat.ui.help_cards import topic_card

    card = topic_card(topic_id, intro)
    return " ".join((card.answer, *card.points, card.blurb))


@cache
def _search_texts(language: str) -> dict[str, str]:
    """Every topic's search text (see ``HelpTopic.search_text``)."""

    sections = {section.section_id: section for section in DOCUMENTATION_SECTIONS}
    texts: dict[str, str] = {}
    for topic in help_topics():
        section = sections.get(topic.topic_id)
        parts = [plain_text(topic.intro).casefold(), _card_text(topic.topic_id, topic.intro)]
        if section is not None:
            parts.append(_section_text(section))
        elif topic.topic_id == HELP_TOPIC_ID:
            parts.append(_HELP_TOPIC_WORDS)
        elif topic.topic_id == STATE_BADGES_TOPIC_ID:
            parts.append(_STATE_BADGES_WORDS)
            parts.extend(f"{state.word} {state.meaning}" for state in STATE_VOCABULARY)
        parts.extend(topic.keywords)
        parts.extend(_tool_keywords(language).get(topic.topic_id, ()))
        texts[topic.topic_id] = " ".join(parts).casefold()
    return texts


@cache
def _topics_by_id() -> dict[str, HelpTopic]:
    return {topic.topic_id: topic for topic in help_topics()}


def help_topic(topic_id: str) -> HelpTopic:
    """The topic ``topic_id``; an unknown id opens the overview."""

    topics = _topics_by_id()
    return topics.get(topic_id, topics["overview"])


def has_help_topic(topic_id: str) -> bool:
    return topic_id in _topics_by_id()


SearchKind = Literal["topic", "setting", "key"]


@dataclass(frozen=True, slots=True)
class HelpSearchResult:
    """One search hit: a topic, a setting whose explanation opens in Help, or a key (it opens
    the topic that lists it)."""

    title: str
    detail: str
    topic_id: str = ""
    setting: SettingReference | None = None
    kind: SearchKind = "topic"
    # A key's caps ("Ctrl", "Enter").
    keys: tuple[str, ...] = ()


def _holds_word(text: str, words: str) -> bool:
    """Whether ``words`` stand in ``text`` as whole words (not inside a longer word)."""

    return re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text) is not None


def search_help(query: str, *, limit: int = 40) -> tuple[HelpSearchResult, ...]:
    """Topics, then settings, whose words hold every term of ``query``.

    A topic whose title holds the whole query ranks first: as whole words (0.8.x, unreleased:
    "AI" finds Using BeatNeat with AI before Maintenance, which holds "ai" inside a word),
    or one of its search keywords, then anywhere in the title.
    """

    normalized = " ".join(query.casefold().split())
    if not normalized:
        return ()
    terms = normalized.split()
    topic_hits = [
        topic for topic in help_topics() if all(term in topic.search_text for term in terms)
    ]
    topic_hits.sort(
        key=lambda topic: (
            normalized not in _tool_keywords(current_catalog().language).get(topic.topic_id, ()),
            not (normalized in topic.keywords or _holds_word(topic.title.casefold(), normalized)),
            normalized not in topic.title.casefold(),
            not all(term in topic.title.casefold() for term in terms),
        )
    )
    results = [
        HelpSearchResult(topic.title, topic.intro, topic_id=topic.topic_id) for topic in topic_hits
    ]
    for reference in SETTINGS_REFERENCE:
        words = f"{reference.topic} {reference.label} {reference.governs}".casefold()
        if all(term in words for term in terms):
            results.append(
                HelpSearchResult(
                    f"Setting: {reference.topic}",
                    " ".join(reference.governs.split()),
                    setting=reference,
                    kind="setting",
                )
            )
    return tuple(results[:limit])


# -- 0.8.59: the grouped search (All, Topics, Settings, Keys) ---------------------------------

# Where a topic lives, for the Help header and the keys' search rows.
_HELP_PLACE = "Help"
_GUIDE_PLACE = "Guide"
EVERYWHERE_PLACE = "Everywhere"


def topic_place(topic: HelpTopic) -> str:
    """The part of the app a topic explains: its workspace ("Review"), Help, else the guide."""

    if topic.topic_id in (HELP_TOPIC_ID, STATE_BADGES_TOPIC_ID):
        return _HELP_PLACE
    if topic.workspace_row is not None:
        try:
            return NAV_ENTRY_LABELS[Workspace(topic.workspace_row)]
        except (KeyError, ValueError):
            return _GUIDE_PLACE
    return _GUIDE_PLACE


def is_workspace_topic(topic_id: str) -> bool:
    """Whether the topic is a workspace page's own (Help opens it for that page)."""

    return topic_id in _WORKSPACE_TOPIC_IDS


_WORKSPACE_TOPIC_IDS = frozenset(WORKSPACE_TOPICS.values())


@dataclass(frozen=True, slots=True)
class HelpScope:
    """What a search is limited to: one page's or one control's topics, settings and keys."""

    name: str
    topic_ids: frozenset[str]
    fields: frozenset[str]
    key_topics: frozenset[str]


def page_scope(topic_id: str, name: str = "") -> HelpScope:
    """A topic and the topics it links, the settings that govern it, and its keys."""

    topic = help_topic(topic_id)
    related = {related_id for _relation, ids in topic.related for related_id in ids}
    fields = {
        reference.field
        for link in topic.settings
        if (reference := setting_for_link(link)) is not None
    }
    return HelpScope(
        name or topic.title,
        frozenset({topic.topic_id, *related}),
        frozenset(fields),
        frozenset({topic.topic_id}),
    )


def setting_scope(references: tuple[SettingReference, ...], name: str = "") -> HelpScope:
    """Settings, the settings they work with, and the topics that link them."""

    from beatneat.ui.help_cards import works_with

    fields = {reference.field for reference in references}
    for reference in references:
        if reference.details is not None:
            fields.update(item.field for item in works_with(reference.details, reference.field))
    controls = {reference.control for reference in references}
    topics = {
        topic.topic_id
        for topic in help_topics()
        if any(link.control in controls for link in topic.settings)
    }
    return HelpScope(
        name or (references[0].topic if references else ""),
        frozenset(topics),
        frozenset(fields),
        frozenset(),
    )


@dataclass(frozen=True, slots=True)
class HelpSearchGroups:
    """A search's results in its groups, each ranked."""

    query: str
    terms: tuple[str, ...]
    topics: tuple[HelpSearchResult, ...] = ()
    settings: tuple[HelpSearchResult, ...] = ()
    keys: tuple[HelpSearchResult, ...] = ()

    @property
    def total(self) -> int:
        return len(self.topics) + len(self.settings) + len(self.keys)


def _group_label(reference: SettingReference) -> str:
    from beatneat.ui.settings_layout import GROUPS_BY_KEY

    try:
        return GROUPS_BY_KEY[reference.group].label
    except (KeyError, ValueError):
        return "Settings"


def _key_rows() -> tuple[tuple[str, KeyHintSpec, str], ...]:
    """(topic, key, place) for every key Help lists: each topic's, then the keys everywhere."""

    rows: list[tuple[str, KeyHintSpec, str]] = []
    for topic_id, specs in TOPIC_KEYS.items():
        place = topic_place(help_topic(topic_id))
        rows.extend((topic_id, spec, place) for spec in specs)
    rows.extend((HELP_TOPIC_ID, spec, EVERYWHERE_PLACE) for spec in EVERYWHERE_KEYS)
    return tuple(rows)


def search_help_groups(query: str, *, scope: HelpScope | None = None) -> HelpSearchGroups:
    """Every topic, setting and key that holds every word of ``query``, by group (0.8.59).

    Topics rank as in ``search_help``; a setting or key whose name holds the whole query comes
    before one that holds its words elsewhere. ``scope`` limits each group (a page's or a
    focused control's). It reads only built-in text: the Help panel runs it off the GUI thread.
    """

    from beatneat.ui.help_cards import topic_card, without_code

    normalized = " ".join(query.casefold().split())
    if not normalized:
        return HelpSearchGroups("", ())
    terms = tuple(normalized.split())

    topics = [
        topic
        for topic in help_topics()
        if (scope is None or topic.topic_id in scope.topic_ids)
        and all(term in topic.search_text for term in terms)
    ]
    topics.sort(
        key=lambda topic: (
            normalized not in _tool_keywords(current_catalog().language).get(topic.topic_id, ()),
            not (normalized in topic.keywords or _holds_word(topic.title.casefold(), normalized)),
            normalized not in topic.title.casefold(),
            not all(term in topic.title.casefold() for term in terms),
        )
    )
    topic_results = tuple(
        HelpSearchResult(
            topic.title,
            topic_card(topic.topic_id, topic.intro).blurb,
            topic_id=topic.topic_id,
        )
        for topic in topics
    )

    settings: list[tuple[bool, HelpSearchResult]] = []
    for reference in SETTINGS_REFERENCE:
        if scope is not None and reference.field not in scope.fields:
            continue
        group = _group_label(reference)
        name = f"{reference.topic} {reference.label}".casefold()
        words = f"{name} {reference.governs} {group}".casefold()
        if all(term in words for term in terms):
            summary = without_code(" ".join(reference.governs.split()))
            settings.append(
                (
                    normalized not in name,
                    HelpSearchResult(
                        reference.topic, f"{group} · {summary}", setting=reference, kind="setting"
                    ),
                )
            )
    settings.sort(key=lambda item: item[0])

    keys: list[tuple[bool, HelpSearchResult]] = []
    for topic_id, spec, place in _key_rows():
        if scope is not None and topic_id not in scope.key_topics:
            continue
        words = f"{spec.action} {spec.text} {' '.join(spec.keys)} {place}".casefold()
        if all(term in words for term in terms):
            keys.append(
                (
                    normalized not in spec.action.casefold(),
                    HelpSearchResult(
                        spec.action, place, topic_id=topic_id, kind="key", keys=spec.keys
                    ),
                )
            )
    keys.sort(key=lambda item: item[0])
    return HelpSearchGroups(
        normalized,
        terms,
        topic_results,
        tuple(result for _rank, result in settings),
        tuple(result for _rank, result in keys),
    )


def warm_search_index() -> None:
    """Build the search text once (off the GUI thread, when Help first opens)."""

    _search_texts(current_catalog().language)


__all__ = [
    "CONTROL_TOPICS",
    "EVERYWHERE_KEYS",
    "EVERYWHERE_PLACE",
    "FIND_TOOL_KEYS",
    "FULL_GUIDE_KEY",
    "HELP_INTROS",
    "HELP_TOPIC_ID",
    "RELATED_TOPICS",
    "SEARCH_KEYWORDS",
    "STATE_BADGES_TOPIC_ID",
    "TOPIC_KEYS",
    "WORKSPACE_TOPICS",
    "HelpScope",
    "HelpSearchGroups",
    "HelpSearchResult",
    "HelpTopic",
    "KeyHintSpec",
    "SearchKind",
    "has_help_topic",
    "help_topic",
    "help_topics",
    "is_workspace_topic",
    "page_scope",
    "plain_text",
    "search_help",
    "search_help_groups",
    "setting_for_link",
    "setting_references_by_control",
    "setting_scope",
    "topic_place",
    "warm_search_index",
]
