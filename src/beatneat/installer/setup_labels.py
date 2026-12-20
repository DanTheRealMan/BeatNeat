"""Render installer captions without changing the records or command choices behind them."""

from __future__ import annotations

from beatneat.installer.progress import InstallProgress
from beatneat.installer.tools import TOOLS_BY_NAME
from beatneat.optional_addons import ADDONS_BY_KEY
from beatneat.ui import review_messages as words

_ADDONS = {
    "audio-analysis": words.INSTALLER_TEMPO,
    "speech": words.INSTALLER_SPEECH,
    "mood": words.INSTALLER_MOOD,
}
_TOOLS = {
    "fpcalc": words.INSTALLER_FPCALC,
    "ffmpeg": words.INSTALLER_FFMPEG,
}
_CHECKS = {
    "version": words.INSTALLER_VERSION,
    "launchers": words.INSTALLER_LAUNCHERS,
    "doctor": words.INSTALLER_DOCTOR,
    "database": words.HOME_DATABASE,
    "settings": words.HOME_SETTINGS,
    "qt": words.INSTALLER_QT,
    **{f"tool:{key}": title for key, title in _TOOLS.items()},
    "speech": words.INSTALLER_SPEECH_ADDON,
    "server": words.HOME_AUTOMATION_SERVER,
    "shortcuts": words.INSTALLER_SHORTCUTS,
    "path": words.INSTALLER_COMMAND_PATH,
    "recovery": words.HOME_RECOVERY,
}


def check_title(key: str, source: str) -> str:
    """Show known checklist labels. Leave unrelated rows with the same ID unchanged."""
    message = _CHECKS.get(key)
    return message() if message is not None and message.text == source else source


def addon_title(key: str) -> str:
    title = _ADDONS.get(key)
    return title() if title is not None else ADDONS_BY_KEY[key].title


def tool_title(name: str) -> str:
    title = _TOOLS.get(name)
    return title() if title is not None else TOOLS_BY_NAME[name].title


def pause_label(progress: InstallProgress) -> str:
    resume = progress.state in {"paused", "pause-requested"}
    if progress.downloading:
        return words.INSTALLER_CONTINUE_DOWNLOAD() if resume else words.INSTALLER_PAUSE_DOWNLOAD()
    return words.HOME_CONTINUE() if resume else words.HOME_PAUSE()
