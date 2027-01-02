"""The guided tour's stops, as data (0.8.4).

Each stop names its target by ``objectName``; the tour (``ui/tour.py``) opens the workspace or tab
that holds the target, rings it in the accent colour and anchors the step beside it. A stop whose
target is missing or hidden when the tour reaches it is skipped. Later releases add stops by
appending to ``TOUR_STEPS`` (keep each ``key`` stable: the tour's progress stores it).
``tests/ui/test_v084d_tour.py`` fails when a stop's target is missing from the main window.

A stop whose target only shows on demand (the completion messages, ``toastHost``) sets
``sample_message``: while that stop is active the tour shows ``SAMPLE_MESSAGE``, an example
message whose View and Undo are shown disabled and connected to nothing, and removes it when the
stop ends or the tour closes (``ui/guidance.py``). It never writes, undoes or reads a journal.

Text rules: one or two sentences, sentence case, plain words, no internal rule codes.
"""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.ui import messages_help_routes, messages_pages


@dataclass(frozen=True, slots=True)
class TourStep:
    """One stop of the guided tour."""

    key: str
    target: str
    title: str
    body: str
    # Show the example completion message while this stop is active (its target is hidden
    # whenever no message shows).
    sample_message: bool = False
    # 0.8.5: another example shown while this stop is active, by the name the window
    # registers (``GuidanceController.register_sample``): "review-apply-bar" (the apply bar
    # with an example count) or "write-confirmation" (an example confirmation); 0.8.9 adds
    # "activity-row" (an example Activity row with Undo) and "tool-run" (the five steps of a
    # tool, before its audit); 0.8.59 "review-bulk-bar" (Review's bulk bar with an example
    # count). Its buttons are disabled and connected to nothing.
    sample: str = ""
    # 0.8.x (unreleased, part U): the stop's target when ``target`` is hidden (the Settings
    # group list gives way to the Group choice box in a narrow window).
    fallback: str = ""

    def displayed_body(self) -> str:
        if self.key == "tools-list":
            return messages_help_routes.FINDINGS()
        if self.key == "analytics":
            return messages_pages.ANALYTICS_TOUR()
        return self.body


# The example completion message of the "completion-messages" stop: clearly an example, with
# View and Undo shown but disabled.
SAMPLE_MESSAGE_TITLE = "Example: 3 changes applied"
SAMPLE_MESSAGE_DETAIL = "A real message names what changed. View and Undo work there, not here."


TOUR_STEPS: tuple[TourStep, ...] = (
    TourStep(
        "navigation",
        "navigationRail",
        "Move between workspaces",
        "The rail on the left opens each workspace. Ctrl+1 onwards open them in this order from "
        "anywhere.",
    ),
    TourStep(
        "home",
        "homeWorkspace",
        "Home shows where you stand",
        "The window opens here. Home shows library figures and changes, your decision queues, "
        "system health, and what's running.",
    ),
    # 0.8.59: Your decisions (its path To review, Approved, Written); skipped when the card is
    # not on Home (the Waiting for you strip it fell back to is gone).
    TourStep(
        "home-next-step",
        "homeDecisions",
        "See what's waiting for you",
        "Your decisions shows the proposals to review, the approved changes ready to write and "
        "the other queues below them. Each button opens the place where you can see the details "
        "and decide.",
    ),
    # 0.8.10: the refreshed Library: its folders, the counts and the selection bar.
    TourStep(
        "library-basics",
        "libraryFolderButton",
        "Start in Library",
        "Choose the folders that hold your music here, then press Scan now. Scanning only reads "
        "files; nothing on disk changes.",
    ),
    TourStep(
        "library-counts",
        "libraryPipelineCounts",
        "How far your tracks have come",
        "Scanned, fingerprinted, identified, to review: click a count to list those tracks. To "
        "review opens Review.",
    ),
    TourStep(
        "library-selection",
        "librarySelectionBar",
        "Act on the tracks you select",
        "Select tracks, then Identify them, research their album, play one or choose More. "
        "The separate Remove from Library… button asks first.",
    ),
    # The Albums view: the switch, and the filters with their badges.
    TourStep(
        "library-albums",
        "libraryViewSwitch",
        "Albums: your covers at a glance",
        "Albums shows the library as covers, opened on the albums whose covers need attention. "
        "Tracks brings the track list back; your choice is remembered.",
    ),
    TourStep(
        "albums-filters",
        "albumsCoverFilter",
        "One badge, and why",
        "Needs attention, No cover and Some missing find the albums to fix; each tile has one "
        "badge, and Details says why in a sentence. Choose a cover… asks before writing.",
    ),
    TourStep(
        "review-decide",
        "approveProposalButton",
        "Approve what you agree with",
        "Use A to approve, K to keep the file as it is or S to skip. "
        "Approve saves your choices without changing files.",
        fallback="reviewPromptTitle",
    ),
    # 0.8.25 (part W): the proposal's own Why area (it replaced the one-line "Why:").
    TourStep(
        "review-why",
        "reviewWhyPanel",
        "Why this proposal",
        "Open Why this proposal under the card header to see the match confidence, what to "
        "check and which evidence decided each value.",
        fallback="reviewPromptTitle",
    ),
    # 0.8.59: Review's redesigned parts (option D, 0.8.58): the filters rail and the bulk bar.
    TourStep(
        "review-filters",
        "reviewFiltersRail",
        "Narrow the list with filters",
        "The rail lists saved queues, issues, what changes and evidence, each with its count. "
        "Choose one to narrow the list; its chip above the list removes it again.",
    ),
    TourStep(
        "review-bulk",
        "reviewBulkBar",
        "Decide several at once",
        "Select two or more proposals and this bar approves, keeps or skips them together. "
        "Approving saves your decisions without writing the files.",
        sample="review-bulk-bar",
    ),
    TourStep(
        "review-apply-bar",
        "reviewApplyBar",
        "Amber means this changes files",
        "Ctrl+Enter applies approved changes and can write without asking if immediate Apply "
        "is on. Follow the write here or in Activity.",
        sample="review-apply-bar",
    ),
    TourStep(
        "review-confirmation",
        "reviewConfirmationSample",
        "Check the changes before writing",
        "Apply asks by default and always asks before removing a field. Choose Show every "
        "change to compare values.",
        sample="write-confirmation",
    ),
    # 0.8.10: Duplicates compares a group's copies and removes the others.
    TourStep(
        "duplicates-compare",
        "duplicatesCompareAgainButton",
        "Compare the copies when you choose",
        "After Compare copies runs, open a group to see its proof and ranking. "
        "Decides marks the fact that set the copies apart.",
    ),
    TourStep(
        "duplicates-remove",
        "duplicatesRemoveButton",
        "Remove copies, keep what they hold",
        "After comparing copies, open a group and choose Remove copies to preview the files "
        "going to recovery. Check which Plex ratings, plays and playlists will move to the "
        "copy you keep.",
        fallback="duplicatesMoreButton",
    ),
    TourStep(
        "completion-messages",
        "toastHost",
        "Messages say what happened",
        "Messages say what changed and offer Undo when available. This message is an example.",
        sample_message=True,
    ),
    # 0.8.9 (Activity and Tools): Tools gathers the maintenance tools; Activity replaced
    # History (the rail's order).
    TourStep(
        "tools-list",
        "toolsCheckupHeader",
        "Library check-up",
        messages_help_routes.FINDINGS.text,
    ),
    TourStep(
        "tools-steps",
        "toolRunSteps",
        "Five steps for a change",
        "For tools that write, audit, review the findings, preview and apply. To undo a "
        "file change, you need its backup.",
        sample="tool-run",
        # 0.9.9: a tool on the redesigned page shows its own step line.
        fallback="toolRunPageSteps",
    ),
    TourStep(
        "activity-undo",
        "activityRowSample",
        "Undo from Activity",
        "By default, Full file backup keeps originals for Undo. A stopped batch can offer Undo "
        "everything this batch wrote…",
        sample="activity-row",
    ),
    TourStep(
        "activity-filters",
        "activityFilters",
        "Find what happened",
        "Filter Activity by kind, or search by track, artist, album or folder. All journal "
        "entries opens every step.",
    ),
    # 0.8.6: Analytics, after Activity and before Settings (the rail's order).
    TourStep(
        "analytics",
        "analyticsTabBar",
        "Analytics shows the whole library",
        messages_pages.ANALYTICS_TOUR.text,
    ),
    TourStep(
        "settings",
        "settingsSearchEdit",
        "Settings explain themselves",
        "Search finds a setting by its name or what it does. The round i button beside each "
        "setting explains every choice and its default.",
    ),
    TourStep(
        "settings-groups",
        "settingsGroupIndex",
        "Settings by category",
        "Choose a category to see its essential settings and open each section's Advanced fold "
        "for more. Always show advanced keeps every section open.",
        fallback="settingsGroupChoice",
    ),
    TourStep(
        "settings-profile",
        "settingsStartingProfileComboBox",
        "Changes from your profile",
        "Settings start from a profile, Recommended by default. A setting you change is marked "
        "Changed from profile, and its Reset puts the profile's value back.",
    ),
    TourStep(
        "settings-save-bar",
        "settingsSaveBar",
        "Review pending changes",
        "Compare the old and new values, then choose Save to keep pending changes or Discard "
        "to put the old values back. If you leave with unsaved changes, BeatNeat asks first.",
        sample="settings-save-bar",
        fallback="settingsSaveBarSample",
    ),
    TourStep(
        "help",
        "helpButton",
        "Help is one key away",
        "Press F1 or ? for help with what you are looking at. Help also takes this tour again "
        "and opens the full guide.",
    ),
    TourStep(
        "assistant",
        "assistantButton",
        "Ask the Assistant",
        "The Assistant answers questions about your library and offers to prepare proposals, "
        "which starts only when you click. You choose who answers and what it may send.",
    ),
)

TOUR_STEP_KEYS: frozenset[str] = frozenset(step.key for step in TOUR_STEPS)

__all__ = [
    "SAMPLE_MESSAGE_DETAIL",
    "SAMPLE_MESSAGE_TITLE",
    "TOUR_STEPS",
    "TOUR_STEP_KEYS",
    "TourStep",
]
