"""Short task pages alongside the existing detailed chapters and their stable links."""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.messages import Message
from beatneat.ui import messages_full_auto, messages_inbox
from beatneat.ui import messages_help_routes as words
from beatneat.ui import review_messages as msg
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_words import guide_labels


@dataclass(frozen=True)
class Task:
    title: Message
    summary: Message
    more: str
    workspace: Workspace
    points: tuple[Message, Message, Message]
    tool: str = ""


# Each of these entries previously shared the longer explanation with several other tools.
_SEPARATE = {
    "folder_art": "plex",
    "changed_files": "audio-integrity",
    "decode_verify": "audio-integrity",
    "repair_files": "audio-integrity",
    "content_mismatch": "audio-integrity",
    "sound_workshop": "audio-integrity",
    "audio_leveling": "audio-integrity",
    "tempo_key": "audio-integrity",
    "mood": "audio-integrity",
    "look_alikes": "duplicates",
    "plex_artists": "plex",
    "album_duplicates": "plex",
    "plex_sidecars": "plex",
    "playlists": "plex",
}
TASK_TOPICS = {key: "tool-" + key.replace("_", "-") for key in _SEPARATE}
_STEPS = (words.HELP_ROUTE_SCOPE, words.HELP_ROUTE_PREVIEW, words.RESULT)


def _task(key: str, more: str) -> Task:
    workspace = {"plex_sidecars": Workspace.LIBRARY, "look_alikes": Workspace.DUPLICATES}.get(
        key, Workspace.TOOLS
    )
    title, summary = guide_labels(key)
    return Task(title, summary, more, workspace, _STEPS, key)


TASKS = {
    **{TASK_TOPICS[key]: _task(key, more) for key, more in _SEPARATE.items()},
    "full-auto": Task(
        msg.LIBRARY_AUTO,
        words.AUTO,
        "library",
        Workspace.LIBRARY,
        (messages_full_auto.SETUP_HELP, words.HELP_ROUTE_PREVIEW, words.RESULT),
    ),
    "inbox": Task(
        messages_inbox.INBOX_HEADING,
        messages_inbox.INBOX_INTRO,
        "review",
        Workspace.REVIEW,
        (words.INBOX, words.HELP_ROUTE_CHECK, words.RESULT),
    ),
    "documentation": Task(
        msg.NAV_DOCUMENTATION,
        words.GUIDE,
        "overview",
        Workspace.DOCUMENTATION,
        (words.BOXES, words.GUIDE_KEYS, words.GUIDE_WIDTH),
    ),
}
