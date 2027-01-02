"""Resolve addresses, risks and Undo at display time, without opening a tool or a library."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from beatneat.ui import messages_help_routes as words
from beatneat.ui import review_messages as msg
from beatneat.ui.guide_tasks import TASK_TOPICS
from beatneat.ui.messages_earlier_changes import REPAIR_EARLIER
from beatneat.ui.messages_inbox import INBOX_HEADING
from beatneat.ui.messages_joined_tools import READ_REST
from beatneat.ui.navigation_map import Workspace, workspace_label
from beatneat.ui.tool_places import GROUP_NAMES, TOOL_PLACES
from beatneat.ui.tool_words import tool_name


@dataclass(frozen=True)
class Directions:
    workspace: Workspace
    where: str
    changes: str
    undo: str
    tool: str = ""


@cache
def _tool_topics() -> dict[str, str]:
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    return {TASK_TOPICS.get(key, entry.help_topic): key for key, entry in TOOLS_BY_KEY.items()}


def _tool_path(key: str) -> tuple[Workspace, tuple[str, ...]]:
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY

    def name(tool: str) -> str:
        return tool_name(tool, TOOLS_BY_KEY[tool].name)

    place = TOOL_PLACES[key]
    if place.page == "activity":
        return Workspace.ACTIVITY, (REPAIR_EARLIER(), name(key))
    if place.page == "review":
        return Workspace.REVIEW, (msg.QUEUE_OTHER(), name(key))
    if place.page == "album_menu":
        return Workspace.LIBRARY, (msg.LIBRARY_ALBUMS(), msg.LIBRARY_MORE(), name(key))
    if place.row == "duplicates":
        return Workspace.DUPLICATES, (place.part(),) if place.part else ()
    path: tuple[str, ...] = (GROUP_NAMES[place.group](), name(place.row))
    if key == "cover_facts":
        path += (READ_REST(),)
    elif place.part:
        path += (place.part(),)
    return Workspace.TOOLS, path


def _tool_undo(key: str) -> str:
    from beatneat.ui.repair_files_tool import RepairFilesTool
    from beatneat.ui.tool_catalog import ADAPTERS, TOOLS_BY_KEY
    from beatneat.ui.tool_header import MEASUREMENT_TOUCHES, PAGE_TOUCHES, UNDO_KINDS, touch_words
    from beatneat.ui.tool_page_view import tool_touches

    if not TOOLS_BY_KEY[key].writes:
        return words.HELP_ROUTE_NONE()
    # A page can combine jobs with different guarantees. A general topic must never
    # extend one task's promise to a remote update or to a file without a backup.
    if key in {
        "cover_only",
        "artist_names",
        "folder_art",
        "media_servers",
        "lossless",
        "audio_leveling",
        "sound_workshop",
        "playlists",
    }:
        return words.CHECK_UNDO()
    adapter = ADAPTERS.get(key)
    touches = tool_touches(adapter) if adapter else PAGE_TOUCHES.get(key, ())
    if key == "repair_files":
        touches = tool_touches(RepairFilesTool)
    elif key in {"mood", "tempo_key"}:
        touches = MEASUREMENT_TOUCHES
    for touch in touches:
        if touch in UNDO_KINDS:
            if touch == "undo_here":
                return words.TOOL_UNDO()
            if touch in {"can_undo", "undo"}:
                return words.AVAILABLE()
            return touch_words(touch)[1]
    return words.CHECK_UNDO()


def directions(topic: str) -> Directions:
    from beatneat.ui.documentation_workspace import section_title
    from beatneat.ui.tool_catalog import TOOLS_BY_KEY
    from beatneat.ui.tool_directory import impact_words

    def result(
        workspace: Workspace,
        path: tuple[str, ...] = (),
        changes: str = "",
        undo: str = "",
        tool: str = "",
    ) -> Directions:
        where = " → ".join((workspace_label(workspace), *path))
        return Directions(
            workspace,
            where,
            changes or words.HELP_ROUTE_READ(),
            undo or words.HELP_ROUTE_NONE(),
            tool,
        )

    if key := _tool_topics().get(topic):
        workspace, path = _tool_path(key)
        return result(
            workspace, path, impact_words(TOOLS_BY_KEY[key], plex=True), _tool_undo(key), key
        )
    if topic == "full-auto":
        return result(
            Workspace.LIBRARY,
            (msg.LIBRARY_MORE(), msg.LIBRARY_FIND_GROUP(), msg.LIBRARY_AUTO()),
            words.HELP_ROUTE_FILES(),
            words.AVAILABLE(),
        )
    if topic == "inbox":
        return result(Workspace.REVIEW, (INBOX_HEADING(),), words.ARRIVALS(), words.FIND_RUN())
    if topic in {"library", "albums", "fingerprinting"}:
        part = (msg.LIBRARY_ALBUMS(),) if topic == "albums" else ()
        return result(Workspace.LIBRARY, part, words.HELP_ROUTE_SONGS(), words.NO_FILES())
    if topic in {"review", "reviewer-decisions", "damaged-sources", "apply"}:
        part = (msg.QUEUE_OTHER(),) if topic in {"reviewer-decisions", "damaged-sources"} else ()
        if topic == "apply":
            return result(Workspace.REVIEW, part, words.HELP_ROUTE_FILES(), words.AVAILABLE())
        return result(Workspace.REVIEW, part, words.HELP_ROUTE_DECISIONS(), words.REVISE())
    if topic == "duplicates":
        return result(Workspace.DUPLICATES, (), words.COPIES(), words.AVAILABLE())
    if topic in {"activity", "history"}:
        part = (msg.ACTIVITY_FEED_JOURNAL(),) if topic == "history" else ()
        return result(Workspace.ACTIVITY, part)
    if topic in {"settings", "settings-profiles", "providers"}:
        return result(Workspace.SETTINGS, (), words.PREFS(), words.HELP_ROUTE_RESET())
    if topic == "tools":
        return result(Workspace.TOOLS)
    if topic == "analytics":
        return result(Workspace.ANALYTICS)
    if topic in {"help", "state-badges"}:
        return result(Workspace.HOME, ("F1",))
    if topic == "overview":
        return result(Workspace.HOME)
    if topic == "documentation":
        return result(Workspace.DOCUMENTATION)
    from beatneat.ui.documentation_contents import DOCUMENTATION_CHAPTERS, _chapter_label

    chapter = next(title for title, ids in DOCUMENTATION_CHAPTERS if topic in ids)
    return result(Workspace.DOCUMENTATION, (_chapter_label(chapter), section_title(topic)))
