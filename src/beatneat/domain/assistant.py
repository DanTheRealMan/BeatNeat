"""The AI Assistant's choices and its provider-neutral conversation (the Assistant side panel).

The Assistant answers questions about the Library with an AI model the user chose: Claude through
the Anthropic Messages API, any OpenAI-compatible endpoint, or a local model through Ollama. It
reads through an allow-list of read-only catalogue operations and may only *propose* changes, as
normal Review proposals (``application/assistant_tools``); it never writes files, tags, Plex or
settings.

This module holds what every layer shares and nothing that does I/O:

* the settings' closed choices (providers, Claude models, privacy levels) and their labels;
* the endpoint and model-name rules the settings model and the Settings rows share;
* the conversation as plain data (``ChatMessage``, ``ToolCall``, ``ToolResult``), which each
  provider client turns into its own wire format; an assistant message keeps the provider's own
  content (``native``) so it is sent back exactly as received (Claude's thinking blocks must
  return unchanged);
* the reply, token usage and ``AssistantError``, whose message is a plain sentence for a banner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Any, Final, Literal
from urllib.parse import urlsplit

type AssistantProviderId = Literal[
    "none", "claude", "openai_compatible", "ollama", "openai", "xai", "gemini", "lm_studio"
]
type ClaudeModelId = Literal["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
type AssistantPrivacy = Literal["tags", "tags_and_paths", "tags_and_full_paths"]

PROVIDER_LABELS: Final[dict[str, str]] = {
    "none": "Not chosen",
    "claude": "Claude (Anthropic)",
    "openai_compatible": "OpenAI-compatible endpoint",
    "ollama": "Ollama (a model on this computer)",
    "openai": "OpenAI",
    "xai": "Grok (xAI)",
    "gemini": "Gemini (Google)",
    "lm_studio": "LM Studio (a model on this computer)",
}
# Claude Sonnet 5.5 is the default: fast and capable for a chat that reads the Library; Opus 5.5
# is the most capable and Haiku 5.5 the fastest and cheapest.
CLAUDE_MODELS: Final[tuple[tuple[str, str], ...]] = (
    ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("claude-opus-5-5", "Claude Opus 5.5"),
    ("claude-haiku-5-5", "Claude Haiku 5.5"),
)
CLAUDE_MODEL_LABELS: Final[dict[str, str]] = dict(CLAUDE_MODELS)
DEFAULT_CLAUDE_MODEL: Final = "claude-sonnet-5-5"
PRIVACY_LABELS: Final[dict[str, str]] = {
    "tags": "Titles, artists and albums; folder paths hidden",
    "tags_and_paths": "Titles, artists, albums, and file and folder names",
    "tags_and_full_paths": "Titles, artists, albums, file names, and full folder paths",
}
# Ollama's own address on this computer when no endpoint is set.
DEFAULT_OLLAMA_URL: Final = "http://127.0.0.1:11434"
CLAUDE_HOST: Final = "api.anthropic.com"
MAXIMUM_ENDPOINT_LENGTH: Final = 300
MAXIMUM_MODEL_NAME_LENGTH: Final = 128
_MODEL_NAME_CHARACTERS: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/@+-"
)
_LOOPBACK_NAMES: Final = frozenset({"localhost"})


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider, PROVIDER_LABELS["none"])


def model_label(provider: str, claude_model: str, model: str) -> str:
    """The model a provider uses, as the panel names it."""

    if provider == "claude":
        return CLAUDE_MODEL_LABELS.get(claude_model, claude_model)
    return model.strip() or "no model chosen"


def _is_loopback(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def endpoint_problem(url: str) -> str | None:
    """Why ``url`` cannot be an Assistant endpoint (``None``: it can; empty is allowed).

    An endpoint is one absolute ``https://`` URL, or ``http://`` for this computer only
    (localhost, 127.0.0.1, ::1); it carries no user name, password, query or fragment. The same
    rule as a MusicBrainz mirror's address: plain HTTP never leaves this computer.
    """

    text = url.strip()
    if not text:
        return None
    if len(text) > MAXIMUM_ENDPOINT_LENGTH or any(ord(character) < 33 for character in text):
        return "An endpoint is one web address without spaces, at most 300 characters."
    parsed = urlsplit(text)
    scheme = parsed.scheme.casefold()
    host = (parsed.hostname or "").casefold()
    if scheme not in {"https", "http"} or not host:
        return "An endpoint starts with https:// (or http:// for this computer)."
    if parsed.username is not None or parsed.password is not None:
        return "An endpoint must not contain a user name or password; store the key instead."
    if parsed.query or parsed.fragment:
        return "An endpoint must not contain a query (?…) or a fragment (#…)."
    try:
        _ = parsed.port
    except ValueError:
        return "The endpoint's port is invalid."
    if scheme == "http" and not _is_loopback(host):
        return (
            "Plain http:// is accepted only for this computer (localhost, 127.0.0.1, ::1); use "
            "https:// for a server elsewhere."
        )
    if host == CLAUDE_HOST:
        return "Choose Claude (Anthropic) as the provider to use api.anthropic.com."
    return None


def model_name_problem(name: str) -> str | None:
    """Why ``name`` cannot be a model name (``None``: it can; empty is allowed)."""

    text = name.strip()
    if not text:
        return None
    if len(text) > MAXIMUM_MODEL_NAME_LENGTH or not set(text) <= _MODEL_NAME_CHARACTERS:
        return (
            "A model name is at most 128 letters, digits and . _ : / @ + - (for example "
            "llama3.1:8b or gpt-4.1-mini)."
        )
    return None


def local_endpoint_problem(url: str) -> str | None:
    """A local model address is a loopback literal or HTTP localhost."""

    problem = endpoint_problem(url)
    if problem is not None or not url.strip():
        return problem
    address = urlsplit(url.strip())
    host = (address.hostname or "").casefold()
    if not _is_loopback(host) or (address.scheme == "https" and host == "localhost"):
        return "LM Studio must use an address on this computer."
    return None


# ---- the conversation -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool the model may call: its name, what it does and its JSON Schema arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    """The model asked to run one tool."""

    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What one tool call returned (JSON text), or why it was refused (``is_error``)."""

    call_id: str
    name: str
    content: str
    is_error: bool = False


type MessageRole = Literal["user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One message of the conversation, in no provider's format.

    ``user``: the user's words (``text``). ``assistant``: the model's words and tool calls, and
    ``native``, the provider's own message content to send back unchanged (``native_provider``
    names whose). ``tool``: the results of the previous message's tool calls.
    """

    role: MessageRole
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()
    native: Any = None
    native_provider: str = ""


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Tokens one request (or a whole chat) used, as the provider reported them."""

    input_tokens: int = 0
    output_tokens: int = 0
    # False when a provider reported no usage for some request (an OpenAI-compatible server may
    # not): the total is then a lower bound.
    reported: bool = True
    cost_microusd: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def plus(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reported=self.reported and other.reported,
            cost_microusd=self.cost_microusd + other.cost_microusd,
        )


type StopReason = Literal["end", "tool_use", "max_tokens", "refusal"]


@dataclass(frozen=True, slots=True)
class ProviderReply:
    """One model answer: its words, the tools it asks for, why it stopped and its usage."""

    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    stop: StopReason = "end"
    usage: TokenUsage = field(default_factory=TokenUsage)
    native: Any = None
    model: str = ""


type AssistantErrorKind = Literal[
    "not_configured",
    "no_key",
    "key_refused",
    "rate_limited",
    "busy",
    "timeout",
    "network",
    "endpoint",
    "model",
    "too_long",
    "cancelled",
    "provider",
    "invalid_response",
    # 0.9.10: its switch in Settings is off, or names another provider or address now.
    "switched_off",
]


class AssistantError(RuntimeError):
    """A failed Assistant request: ``kind`` and a plain sentence for the panel's banner.

    The message never contains a key, a response body or a full error document; a provider's own
    short error text appears only after key-like values were removed from it.
    """

    def __init__(self, kind: AssistantErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind: AssistantErrorKind = kind
        self.message = message


__all__ = [
    "CLAUDE_HOST",
    "CLAUDE_MODELS",
    "CLAUDE_MODEL_LABELS",
    "DEFAULT_CLAUDE_MODEL",
    "DEFAULT_OLLAMA_URL",
    "PRIVACY_LABELS",
    "PROVIDER_LABELS",
    "AssistantError",
    "AssistantErrorKind",
    "AssistantPrivacy",
    "AssistantProviderId",
    "ChatMessage",
    "ClaudeModelId",
    "ProviderReply",
    "StopReason",
    "TokenUsage",
    "ToolCall",
    "ToolResult",
    "ToolSpec",
    "endpoint_problem",
    "model_label",
    "model_name_problem",
    "provider_label",
]
