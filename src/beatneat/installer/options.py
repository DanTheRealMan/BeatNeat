"""What the user chose: the install options, and the answers file of a scripted install.

An answers file is JSON with the fields of :class:`InstallOptions`. It never holds a secret: a
credential for a scripted install is named by the environment variable that holds it
(``"credentials_from_env": {"acoustid": "MY_ACOUSTID_KEY"}``), and a file that carries a
credential's value is refused.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Final

from beatneat.installer.ai_apps import APP
from beatneat.installer.programs import PROGRAM_ROUTES
from beatneat.installer.tools import SPEECH_MODELS, TOOLS_BY_NAME
from beatneat.optional_addons import addon_keys
from beatneat.ui import review_messages as words

TOOL_ACTIONS: Final = ("auto", "use_found", "install", "archive", "path", "skip")
DEFAULT_SERVER_PORT: Final = 8765
FILE_UNDO_NOTE: Final = "Full file backup (the default) keeps the originals for Undo."
SERVER_USE: Final = words.INSTALLER_SERVER_USE.text
SERVER_DETAIL: Final = words.INSTALLER_SERVER_DETAIL.text
SHOW_ICON: Final = words.INSTALLER_SHOW_ICON.text
START_SERVER: Final = words.INSTALLER_START_SERVER.text
SHORTCUT_SETTINGS: Final = (
    "start_menu_shortcut",
    "desktop_shortcut",
    "add_to_path",
    "use_server",
    "show_icon_at_sign_in",
    "start_server_at_sign_in",
    "server_port",
)


@dataclass(frozen=True, slots=True)
class CredentialSpec:
    name: str
    title: str
    reference: str
    setting: str
    purpose: str


CREDENTIALS: Final = (
    CredentialSpec(
        "acoustid",
        "AcoustID application API key",
        "keyring:beatneat/acoustid",
        "acoustid_credential_ref",
        "Lets fingerprints identify tracks online: the API key of the application you register "
        "at https://acoustid.org/new-application (not the key on the API key page).",
    ),
    CredentialSpec(
        "discogs",
        "Discogs personal access token",
        "keyring:beatneat/discogs",
        "discogs_credential_ref",
        "Adds Discogs release details to research (optional).",
    ),
    CredentialSpec(
        "plex",
        "Plex token",
        "keyring:beatneat/plex",
        "plex_credential_ref",
        "Lets BeatNeat keep your Plex library in step (optional).",
    ),
)
CREDENTIALS_BY_NAME: Final = {spec.name: spec for spec in CREDENTIALS}


class AnswersError(ValueError):
    """An answers file or a flag that cannot be used."""


@dataclass(slots=True)
class ToolChoice:
    """``auto``: use the copy found, else install it; ``use_found``; ``install`` with the
    package manager; ``archive`` (the exact archive listed by setup); ``path`` (a copy the
    user names); ``skip``."""

    action: str = "auto"
    path: str | None = None

    def __post_init__(self) -> None:
        if self.action not in TOOL_ACTIONS:
            raise AnswersError(f"tool action must be one of {', '.join(TOOL_ACTIONS)}")
        if self.action == "path" and not self.path:
            raise AnswersError("a tool action 'path' needs a path")


def _default_tools() -> dict[str, ToolChoice]:
    return {name: ToolChoice() for name in TOOLS_BY_NAME}


@dataclass(slots=True)
class InstallOptions:
    install_root: str = ""
    desktop: bool = True
    cli: bool = True
    add_to_path: bool = True
    speech: bool = False
    addons: list[str] | None = None
    speech_model: str = "large-v3"
    speech_model_download: bool = False
    tools: dict[str, ToolChoice] = field(default_factory=_default_tools)
    program_route: str = "auto"
    start_menu_shortcut: bool = True
    desktop_shortcut: bool = True
    use_server: bool = False
    show_icon_at_sign_in: bool = False
    start_server_at_sign_in: bool = False
    server_port: int = DEFAULT_SERVER_PORT
    # 0.8.67: the AI apps to connect; None leaves every app as it is. And whether connected apps
    # may apply changes; None leaves that choice as it is.
    ai_apps: list[str] | None = None
    ai_apps_may_apply: bool | None = None
    # An answer from before 0.8.67: connect Claude Code and leave every other app as it is.
    register_mcp: bool = False
    library_folders: list[str] = field(default_factory=list)
    recovery_folder: str | None = None
    online_lookups: bool = False
    musicbrainz_mirror_url: str | None = None
    plex_server_url: str | None = None
    credentials_from_env: dict[str, str] = field(default_factory=dict)
    # Update and uninstall choices.
    update_tools: bool = False
    remove_user_data: bool = False
    remove_tools: bool = False

    @property
    def has_sign_in(self) -> bool:
        return self.show_icon_at_sign_in or self.start_server_at_sign_in

    def set_sign_in(self, *, icon: bool, server: bool) -> None:
        self.show_icon_at_sign_in = self.use_server and icon
        self.start_server_at_sign_in = self.use_server and server

    def to_json(self) -> dict[str, Any]:
        """The options as JSON (the manifest and the summary). Holds no secret."""

        data = asdict(self)
        data["use_server"] = self.use_server or self.has_sign_in
        data["addons"] = self.extras()
        data["speech"] = "speech" in data["addons"]
        data["tools"] = {name: asdict(choice) for name, choice in self.tools.items()}
        return data

    def extras(self) -> list[str]:
        if self.addons is None:
            return ["speech"] if self.speech else []
        return self.addons.copy()

    def set_extras(self, names: list[str]) -> None:
        try:
            self.addons = addon_keys(names)
        except ValueError as exc:
            raise AnswersError(str(exc)) from exc
        self.speech = "speech" in self.addons

    def validate(self) -> None:
        if not isinstance(self.program_route, str) or self.program_route not in PROGRAM_ROUTES:
            raise AnswersError(f"program_route must be one of {', '.join(PROGRAM_ROUTES)}")
        if self.addons is not None:
            self.set_extras(self.addons)
        if self.speech_model not in SPEECH_MODELS and "/" not in self.speech_model:
            raise AnswersError(
                f"speech_model must be one of {', '.join(SPEECH_MODELS)} or a Hugging Face id"
            )
        for key in self.ai_apps or ():
            if key not in APP:
                raise AnswersError(f"ai_apps names an unknown app: {key} (use {', '.join(APP)})")
        if not 1024 <= self.server_port <= 65535:
            raise AnswersError("server_port must be between 1024 and 65535")
        for name in self.tools:
            if name not in TOOLS_BY_NAME:
                raise AnswersError(f"unknown tool: {name}")
        for name, variable in self.credentials_from_env.items():
            if name not in CREDENTIALS_BY_NAME:
                raise AnswersError(f"unknown credential: {name}")
            if not variable or not variable.replace("_", "").isalnum():
                raise AnswersError(f"credentials_from_env.{name} must name an environment variable")
        for url in (self.musicbrainz_mirror_url, self.plex_server_url):
            if url and not url.startswith(("http://", "https://")):
                raise AnswersError(f"{url} is not an http:// or https:// address")


_BOOL_FIELDS: Final = {f.name for f in fields(InstallOptions) if f.type in {"bool", bool}}
_SECRET_HINTS: Final = ("key", "token", "password", "secret", "value")


def _refuse_secrets(value: object, path: str) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            lowered = str(key).casefold()
            if path.endswith("credentials_from_env"):
                continue
            if (
                any(hint in lowered for hint in _SECRET_HINTS)
                and isinstance(nested, str)
                and nested
            ):
                raise AnswersError(
                    f"{path}.{key}: an answers file never holds a credential; name the "
                    "environment variable that holds it in credentials_from_env, or type it "
                    "when the installer asks"
                )
            _refuse_secrets(nested, f"{path}.{key}")


def options_from_answers(
    data: Mapping[str, Any], base: InstallOptions | None = None
) -> InstallOptions:
    """Options from an answers document (unknown fields and credential values are refused)."""

    if not isinstance(data, Mapping):
        raise AnswersError("the answers file must hold a JSON object")
    if "credentials" in data:
        raise AnswersError(
            "credentials are never read from an answers file; use credentials_from_env"
        )
    _refuse_secrets(data, "answers")
    options = base or InstallOptions()
    known = {f.name for f in fields(InstallOptions)}
    for key, value in data.items():
        if key.startswith("_"):
            continue  # comments
        if key == "register_mcp":
            if value is not None and not isinstance(value, bool):
                raise AnswersError("register_mcp must be true, false or null")
            options.register_mcp = bool(value) and data.get("ai_apps") is None
            continue
        if key not in known:
            raise AnswersError(f"unknown answer: {key}")
        if key == "tools":
            if not isinstance(value, Mapping):
                raise AnswersError("tools must be an object")
            tools = dict(options.tools)
            for name, choice in value.items():
                if isinstance(choice, str):
                    tools[str(name)] = ToolChoice(choice)
                elif isinstance(choice, Mapping):
                    tools[str(name)] = ToolChoice(
                        str(choice.get("action", "auto")),
                        None if choice.get("path") is None else str(choice.get("path")),
                    )
                else:
                    raise AnswersError(f"tools.{name} must be an action or an object")
            options.tools = tools
            continue
        if key == "addons" and (
            not isinstance(value, list) or not all(isinstance(item, str) for item in value)
        ):
            raise AnswersError("addons must be a list of optional extra names")
        if key in _BOOL_FIELDS and not isinstance(value, bool):
            raise AnswersError(f"{key} must be true or false")
        if key == "ai_apps" and not (
            value is None
            or (isinstance(value, list) and all(isinstance(item, str) for item in value))
        ):
            raise AnswersError("ai_apps must be a list of app names or null")
        if key == "ai_apps_may_apply" and value is not None and not isinstance(value, bool):
            raise AnswersError("ai_apps_may_apply must be true, false or null")
        if key == "library_folders" and not (
            isinstance(value, list) and all(isinstance(item, str) for item in value)
        ):
            raise AnswersError("library_folders must be a list of folder paths")
        if key == "credentials_from_env" and not (
            isinstance(value, Mapping) and all(isinstance(v, str) for v in value.values())
        ):
            raise AnswersError("credentials_from_env must map a credential to a variable name")
        if key == "server_port" and (isinstance(value, bool) or not isinstance(value, int)):
            raise AnswersError("server_port must be a number")
        setattr(options, key, dict(value) if isinstance(value, Mapping) else value)
    if data.get("use_server") is False:
        if data.get("show_icon_at_sign_in") or data.get("start_server_at_sign_in"):
            raise AnswersError("Select use_server before choosing a sign-in start.")
        options.set_sign_in(icon=False, server=False)
    elif options.has_sign_in:
        # A direct start from an older answers file never implies a new icon.
        options.use_server = True
    if "speech" in data and "addons" not in data and options.addons is not None:
        others = [name for name in options.addons if name != "speech"]
        options.set_extras([*others, "speech"] if options.speech else others)
    options.validate()
    return options


def load_answers(path: Path, base: InstallOptions | None = None) -> InstallOptions:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise AnswersError(f"the answers file cannot be read: {exc.strerror or exc}") from exc
    except ValueError as exc:
        raise AnswersError(f"the answers file is not valid JSON: {exc}") from exc
    return options_from_answers(data, base)


__all__ = [
    "CREDENTIALS",
    "CREDENTIALS_BY_NAME",
    "DEFAULT_SERVER_PORT",
    "TOOL_ACTIONS",
    "AnswersError",
    "CredentialSpec",
    "InstallOptions",
    "ToolChoice",
    "load_answers",
    "options_from_answers",
]
