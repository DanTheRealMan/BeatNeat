"""What setup and Settings say about the AI apps (0.8.67): one place for every sentence."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from beatneat.ai_app_choice import AiAppAccess

from .ai_apps import APP, State
from .options import FILE_UNDO_NOTE

LATER: Final = "Settings > AI providers > AI apps"
TITLE: Final = "Use BeatNeat from your AI app"
INTRO: Final = (
    "Tick the apps to connect. Then ask them about your library in your own words. "
    "No key is needed."
)
INTRO_NONE: Final = (
    "An AI app such as Claude or Codex can answer questions about your library and prepare changes."
)
LIST_TITLE: Final = "AI apps on this computer"
SETTINGS_INTRO: Final = (
    "A tick connects an app, so you can ask it about your library. No key is needed."
)
LOOKING: Final = "Looking for AI apps…"
NONE_FOUND: Final = "No AI app was found."
LOOKED_FOR: Final = (
    "BeatNeat looked for Claude Code, the Claude app, Codex, the ChatGPT app, Grok Build and "
    "Antigravity."
)
WITHOUT: Final = f"BeatNeat works without one. If you install one later, connect it in {LATER}."
READS: Final = (
    "What an app reads here, such as titles and file names, goes to that app's AI service."
)
SWITCH_TITLE: Final = "What connected apps may do"
SWITCH_INTRO: Final = "They can look at your library and prepare changes for you to approve."
SWITCH: Final = "Let them apply changes too"
SWITCH_WAITS: Final = "Tick an app first."
SWITCH_NOTE: Final = (
    f"Each change still needs its preview and confirmation. {FILE_UNDO_NOTE} Find Undo in Activity."
)
# The same switch as a question, for setup in a terminal (one short line each).
MAY_PREPARE: Final = ("Look and prepare changes", "You apply the changes in BeatNeat.")
MAY_APPLY: Final = ("Apply changes too", "Each still needs its preview and confirmation.")
TRY_IT: Final = 'To try it, ask the app: "Which albums in my BeatNeat library have no cover?"'


def subject(key: str) -> str:
    """An app's name at the start of a sentence."""

    return "The Claude app" if key == "claude_app" else APP[key].name


def in_sentence(key: str) -> str:
    return "the Claude app" if key == "claude_app" else APP[key].name


def disconnected(key: str) -> str:
    words = f"{subject(key)} {'are' if key == 'codex' else 'is'} no longer connected."
    if key == "grok_build":
        # It can also read another app's list, which is that app's tick.
        words += " If it still finds BeatNeat, it reads Claude Code's list too."
    return words


def still_lists(key: str) -> str:
    return f"{subject(key)} still {'list' if key == 'codex' else 'lists'} BeatNeat."


def row_state(state: State, ticked: bool) -> str:
    if state == "blocked":
        return "Can't be connected now"
    if state == "connected":
        return "Connected" if ticked else "Will be disconnected"
    return "Will be connected" if ticked else "Found"


def row_note(key: str, state: State, ticked: bool, *, in_settings: bool = False) -> str:
    if state == "blocked":
        later = "" if in_settings else f" You can connect it later in {LATER}."
        return (
            "BeatNeat can't verify the settings file or the server command, "
            "so it leaves the file alone." + later
        )
    if state == "connected":
        return (
            "Clear the tick to remove the connection."
            if ticked
            else "BeatNeat is removed from its list of tools."
        )
    return APP[key].after


def switch_note(states: Mapping[str, State], ticked: Collection[str], access: AiAppAccess) -> str:
    """Why the switch is as it is. ``access``: what was stored before."""

    if not ticked:
        return SWITCH_WAITS
    if before := before_update(states, ticked, access):
        names = " and ".join(in_sentence(key) for key in before[:2])
        return f"On, because {names} could already apply changes. Clear it if you don't want that."
    return SWITCH_NOTE


def before_update(
    states: Mapping[str, State], ticked: Collection[str], access: AiAppAccess
) -> list[str]:
    """The ticked apps that could already apply changes before this version asked about it."""

    if not access.may_apply or access.why not in {"undecided", "connected_before"}:
        return []
    return [key for key in ticked if states.get(key) == "connected"]


def _changes(
    states: Mapping[str, State], chosen: Collection[str]
) -> tuple[list[str], list[str], list[str]]:
    """Connect, keep, disconnect, in the fixed order."""

    linked = [key for key in APP if states.get(key) == "connected"]
    return (
        [key for key in APP if key in chosen and key not in linked],
        [key for key in linked if key in chosen],
        [key for key in linked if key not in chosen],
    )


def review_rows(
    states: Mapping[str, State], chosen: Collection[str] | None, access: AiAppAccess
) -> list[str]:
    """The lines of setup's review."""

    if chosen is None:
        return []
    connect, keep, disconnect = _changes(states, chosen)
    rows = [f"Connect {APP[key].name}" for key in connect]
    rows += [f"Disconnect {APP[key].name}" for key in disconnect]
    if (connect or keep) and access.why == "undecided":
        rows.append(f"Keep the library's permission. Check it after the update in {LATER}.")
    elif connect or keep:
        rows.append(
            "Connected AI apps may also apply changes, each after its preview and confirmation"
            if access.may_apply
            else "Connected AI apps may look and prepare changes, not apply them"
        )
    elif not disconnect:
        rows.append("Connect no AI app")
    return rows


def result_rows(
    states: Mapping[str, State],
    chosen: Collection[str] | None,
    access: AiAppAccess,
    warnings: Mapping[str, str],
) -> list[str]:
    """The lines of setup's last page."""

    if chosen is None:
        return []
    connect, keep, disconnect = _changes(states, chosen)
    rows = [warnings.get(key, APP[key].done) for key in connect]
    rows += [
        warnings.get(key, f"{subject(key)} {'stay' if key == 'codex' else 'stays'} connected.")
        for key in keep
    ]
    rows += [warnings.get(key, disconnected(key)) for key in disconnect]
    rows += [
        f"{subject(key)}: BeatNeat couldn't verify the settings file or the server command. "
        "It left the file alone and can't say whether it is connected. "
        f"Look again later in {LATER}."
        for key, state in states.items()
        if state == "blocked" and key not in connect
    ]
    if any(key not in warnings for key in keep + connect):
        rows.append(
            f"Setup kept the library's permission. Check it in {LATER}."
            if access.why == "undecided"
            else "Connected apps may also apply changes, each after its preview and confirmation."
            if access.may_apply
            else "Connected apps may look and prepare changes. You apply the changes in BeatNeat."
        )
        rows.append(TRY_IT)
    elif not disconnect and not warnings and "blocked" not in states.values():
        rows.append(f"No AI app is connected. You can do this later in {LATER}.")
    return rows
