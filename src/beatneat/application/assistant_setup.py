"""What the Assistant needs before it may send anything, its keys and its provider.

* ``readiness``: the one step the panel shows until the Assistant is ready, in order: switched
  off, Safe Mode, no provider chosen, no model or endpoint, no key, the privacy choice not yet
  confirmed for this provider and privacy level. Nothing is sent before ``ready``.
* Keys: one per provider that needs one, only in the Windows Credential Manager behind a fixed
  keyring reference (``keyring:beatneat/assistant-claude``, ``...-openai-compatible``).
  ``key_store_factory`` builds the store the desktop uses; tests replace it with a memory store,
  so no test ever reads the real credential store. A key is read only on the background thread
  that sends a question, and never shown, logged, exported or kept in settings.
* ``build_provider``: the configured client (``providers/assistant_clients``).
* ``Consent``: the confirmed provider, address and privacy level; a different one of them asks
  again (0.9.10: the address too; a consent kept before it holds for the address of that time).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Final, Literal, Protocol
from urllib.parse import urlsplit

from beatneat.application.lookup_consent import saved_consent
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.domain.ai_evidence import MODEL_PRICES
from beatneat.domain.ai_models import (
    CLOUD_BASES,
    CLOUD_PROVIDERS,
    DEFAULT_MODELS,
    LM_STUDIO_BASE,
)
from beatneat.domain.assistant import (
    DEFAULT_OLLAMA_URL,
    PRIVACY_LABELS,
    AssistantError,
    AssistantPrivacy,
    model_label,
    provider_label,
)
from beatneat.providers.assistant_clients import (
    AssistantProvider,
    ClaudeProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
)
from beatneat.providers.credentials import (
    CredentialResolutionError,
    CredentialStorageError,
    SecureCredentialResolver,
    delete_keyring_secret,
    store_keyring_secret,
)
from beatneat.providers.outgoing import NOT_CONNECTED, Connect, open_transport

ASSISTANT_KEY_REFERENCES: Final[dict[str, str]] = {
    "claude": "keyring:beatneat/assistant-claude",
    "openai_compatible": "keyring:beatneat/assistant-openai-compatible",
    "openai": "keyring:beatneat/assistant-openai",
    "xai": "keyring:beatneat/assistant-xai",
    "gemini": "keyring:beatneat/assistant-gemini",
}
# Providers whose requests need a key (an OpenAI-compatible endpoint may run without one).
_KEY_REQUIRED: Final = CLOUD_PROVIDERS | {"claude"}
_KEY_MINIMUM: Final = 8
_KEY_MAXIMUM: Final = 512

type ReadinessState = Literal[
    "off",
    "safe_mode",
    "no_provider",
    "no_model",
    "no_endpoint",
    "no_key",
    "confirm",
    "ready",
    "unknown_price",
]
type ReadinessAction = Literal["", "settings", "store_key", "confirm"]


class AssistantKeyStore(Protocol):
    """Where the Assistant's keys live (the Windows Credential Manager, or a test's memory)."""

    def has_key(self, provider: str) -> bool: ...

    def key(self, provider: str) -> str | None: ...

    def store(self, provider: str, secret: str) -> None: ...

    def remove(self, provider: str) -> bool: ...


def _reference(provider: str) -> str:
    reference = ASSISTANT_KEY_REFERENCES.get(provider)
    if reference is None:
        raise ValueError("This provider takes no key.")
    return reference


def key_problem(secret: str) -> str | None:
    """Why ``secret`` cannot be a key (``None``: it can). The secret is never echoed."""

    value = secret.strip()
    if not _KEY_MINIMUM <= len(value) <= _KEY_MAXIMUM:
        return f"A key is {_KEY_MINIMUM} to {_KEY_MAXIMUM} characters."
    if any(character.isspace() or ord(character) < 33 for character in value):
        return "A key has no spaces or line breaks."
    return None


class KeyringAssistantKeys:
    """The Assistant's keys in the OS credential store (Windows Credential Manager)."""

    def __init__(self) -> None:
        self._resolver = SecureCredentialResolver()

    def key(self, provider: str) -> str | None:
        reference = ASSISTANT_KEY_REFERENCES.get(provider)
        if reference is None:
            return None
        try:
            return self._resolver.resolve(reference)
        except CredentialResolutionError as error:
            raise AssistantError(
                "no_key", "The Windows Credential Manager could not be read."
            ) from error

    def has_key(self, provider: str) -> bool:
        try:
            return self.key(provider) is not None
        except AssistantError:
            return False

    def store(self, provider: str, secret: str) -> None:
        problem = key_problem(secret)
        if problem is not None:
            raise ValueError(problem)
        try:
            store_keyring_secret(_reference(provider), secret.strip())
        except CredentialStorageError as error:
            raise ValueError("The Windows Credential Manager is unavailable.") from error

    def remove(self, provider: str) -> bool:
        try:
            return delete_keyring_secret(_reference(provider))
        except CredentialStorageError as error:
            raise ValueError("The Windows Credential Manager is unavailable.") from error


class MemoryAssistantKeys:
    """Keys kept in memory (tests; never the real credential store)."""

    def __init__(self, keys: dict[str, str] | None = None) -> None:
        self.keys = dict(keys or {})

    def key(self, provider: str) -> str | None:
        return self.keys.get(provider)

    def has_key(self, provider: str) -> bool:
        return provider in self.keys

    def store(self, provider: str, secret: str) -> None:
        problem = key_problem(secret)
        if problem is not None:
            raise ValueError(problem)
        _reference(provider)
        self.keys[provider] = secret.strip()

    def remove(self, provider: str) -> bool:
        return self.keys.pop(provider, None) is not None


def key_store_factory() -> AssistantKeyStore:
    """The key store the desktop uses (replaced in tests)."""

    return KeyringAssistantKeys()


def takes_key(provider: str) -> bool:
    return provider in ASSISTANT_KEY_REFERENCES


@dataclass(frozen=True, slots=True)
class Consent:
    """The provider, the privacy level and the address the user confirmed once."""

    provider: str
    privacy: str
    # "https://api.example.com:443"; empty: not bound to an address.
    address: str = ""


@dataclass(frozen=True, slots=True)
class Readiness:
    """The Assistant's next setup step, or ``ready``."""

    state: ReadinessState
    title: str
    body: str
    action: ReadinessAction = ""
    action_label: str = ""

    @property
    def ready(self) -> bool:
        return self.state == "ready"


def destination(settings: UserSettings) -> str:
    """Where questions go, in words ("api.anthropic.com", "http://127.0.0.1:11434")."""

    if settings.assistant_provider == "claude":
        return "api.anthropic.com"
    if settings.assistant_provider == "ollama":
        return settings.assistant_endpoint_url or DEFAULT_OLLAMA_URL
    if settings.assistant_provider == "lm_studio":
        return settings.assistant_endpoint_url or LM_STUDIO_BASE
    if settings.assistant_provider in CLOUD_PROVIDERS:
        return CLOUD_BASES[settings.assistant_provider]
    return settings.assistant_endpoint_url or "the endpoint"


def destination_address(settings: UserSettings) -> str:
    """The scheme, host and port questions go to: what a consent holds for."""

    place = destination(settings)
    parts = urlsplit(place if "://" in place else f"https://{place}")
    port = parts.port or {"http": 80}.get(parts.scheme, 443)
    return f"{parts.scheme}://{(parts.hostname or '').rstrip('.')}:{port}"


def consent_for(settings: UserSettings) -> Consent:
    """What the user confirms now."""

    return Consent(
        settings.assistant_provider, effective_privacy(settings), destination_address(settings)
    )


def configured_model(settings: UserSettings) -> str:
    provider = settings.assistant_provider
    if provider == "claude":
        return settings.assistant_claude_model
    return settings.assistant_model or DEFAULT_MODELS.get(provider, "")


def effective_privacy(settings: UserSettings) -> AssistantPrivacy:
    """Keep the legacy names choice and require a separate opt-in for full paths."""

    if settings.assistant_privacy == "tags_and_paths" and settings.assistant_send_full_folder_paths:
        return "tags_and_full_paths"
    return settings.assistant_privacy


def privacy_line(settings: UserSettings) -> str:
    """What is sent, as the line under the input says it."""

    label = PRIVACY_LABELS[effective_privacy(settings)]
    return f"Sends {label[0].lower()}{label[1:]}"


def readiness(
    settings: UserSettings,
    *,
    safe_mode: bool,
    has_key: Callable[[str], bool],
    consent: Consent | None,
) -> Readiness:
    """The first missing step before the Assistant may send anything."""

    provider = settings.assistant_provider
    if not settings.assistant_enabled:
        return Readiness(
            "off",
            "The Assistant is off",
            "Turn it on in Settings > AI providers > Assistant.",
            "settings",
            "Open Assistant settings",
        )
    if safe_mode:
        return Readiness(
            "safe_mode",
            "Not available in Safe Mode",
            "Safe Mode sends nothing over the network, so the Assistant cannot answer. Restart "
            "BeatNeat normally to use it.",
        )
    if provider == "none":
        return Readiness(
            "no_provider",
            "Choose who answers",
            "The Assistant answers questions about your library and prepares changes for you to "
            "review; it never changes files itself. Nothing is sent until "
            "you have chosen one and confirmed what may be sent.",
            "settings",
            "Choose a provider…",
        )
    if provider in {"openai_compatible", "ollama"} and not settings.assistant_model:
        return Readiness(
            "no_model",
            "Enter the model's name",
            f"{provider_label(provider)} needs the name of the model to use, such as "
            "llama3.1:8b. Enter it in Settings > AI providers > Assistant > Assistant model.",
            "settings",
            "Open Assistant settings",
        )
    if provider == "openai_compatible" and not settings.assistant_endpoint_url:
        return Readiness(
            "no_endpoint",
            "Enter the endpoint's address",
            "An OpenAI-compatible endpoint needs its base address, usually ending in /v1 (for "
            "example https://api.openai.com/v1 or http://localhost:1234/v1).",
            "settings",
            "Open Assistant settings",
        )
    if provider in MODEL_PRICES and configured_model(settings) not in MODEL_PRICES[provider]:
        return Readiness(
            "unknown_price",
            "Choose a priced model",
            f"BeatNeat has no price for this {provider_label(provider)} model. "
            "Choose the documented model in Assistant settings.",
            "settings",
            "Open Assistant settings",
        )
    if provider in _KEY_REQUIRED and not has_key(provider):
        return Readiness(
            "no_key",
            "Store your API key",
            f"{provider_label(provider)} needs its API key. Store key… keeps it in the Windows "
            f"Credential Manager and sends it only to {destination(settings)}.",
            "store_key",
            "Store key…",
        )
    privacy = effective_privacy(settings)
    asked = consent_for(settings)
    if consent not in {asked, replace(asked, address="")}:
        sent = PRIVACY_LABELS[privacy].casefold()
        return Readiness(
            "confirm",
            "Confirm what is sent",
            f"With each question, {provider_label(provider)} at {destination(settings)} "
            f"receives what you type, the workspace you look at and the tracks you selected, "
            f"and the results of what the Assistant reads: {sent}. Credentials and audio are "
            "never sent. The Assistant reads and proposes: research starts only when you click, "
            "and it never writes files, tags, Plex or settings.",
            "confirm",
            "Confirm and start",
        )
    return Readiness(
        "ready",
        "Ready",
        f"{provider_label(provider)} · "
        f"{model_label(provider, settings.assistant_claude_model, configured_model(settings))}",
    )


def saved_connect(session_factory: SessionFactory, settings: UserSettings) -> Connect:
    """The Assistant's way out: open while the saved settings keep it on, with this provider at
    this address."""

    def unchanged(now: UserSettings) -> bool:
        return (now.assistant_provider, destination(now)) == (
            settings.assistant_provider,
            destination(settings),
        )

    return partial(
        open_transport,
        "assistant",
        saved_consent(session_factory, settings),
        only_while=unchanged,
    )


def build_provider(
    settings: UserSettings, key: str | None, *, connect: Connect = NOT_CONNECTED
) -> AssistantProvider:
    """The configured provider client (raises ``AssistantError`` when it is not configured)."""

    provider = settings.assistant_provider
    model = configured_model(settings)
    if provider in MODEL_PRICES and model not in MODEL_PRICES[provider]:
        raise AssistantError(
            "model", f"BeatNeat has no price for this {provider_label(provider)} model."
        )
    if provider == "claude":
        if not key:
            raise AssistantError("no_key", "No Claude API key is stored. Use Store key… first.")
        return ClaudeProvider(api_key=key, model=settings.assistant_claude_model, connect=connect)
    if provider == "openai_compatible":
        return OpenAICompatibleProvider(
            endpoint=settings.assistant_endpoint_url,
            model=settings.assistant_model,
            api_key=key,
            connect=connect,
        )
    if provider == "ollama":
        return OllamaProvider(
            model=settings.assistant_model,
            endpoint=settings.assistant_endpoint_url,
            connect=connect,
        )
    if provider in CLOUD_PROVIDERS:
        if not key:
            raise AssistantError(
                "no_key", f"Store your {provider_label(provider)} API key in Settings first."
            )
        if provider == "xai":
            from beatneat.providers.additional_ai_clients import GrokAssistantProvider

            return GrokAssistantProvider(model, key, connect=connect)
        return OpenAICompatibleProvider(
            endpoint="", model=model, api_key=key, provider=provider, connect=connect
        )
    if provider == "lm_studio":
        return OpenAICompatibleProvider(
            endpoint=destination(settings), model=model, provider=provider, connect=connect
        )
    raise AssistantError("not_configured", "Choose the Assistant's provider in Settings first.")


def chat_identity(settings: UserSettings) -> tuple[str, str, str, str]:
    """What a chat is bound to: changing any of it starts a new chat."""

    return (
        settings.assistant_provider,
        settings.assistant_claude_model,
        settings.assistant_model,
        settings.assistant_endpoint_url,
    )


__all__ = [
    "ASSISTANT_KEY_REFERENCES",
    "AssistantKeyStore",
    "Consent",
    "KeyringAssistantKeys",
    "MemoryAssistantKeys",
    "Readiness",
    "build_provider",
    "chat_identity",
    "destination",
    "key_problem",
    "key_store_factory",
    "privacy_line",
    "readiness",
    "saved_connect",
    "takes_key",
]
