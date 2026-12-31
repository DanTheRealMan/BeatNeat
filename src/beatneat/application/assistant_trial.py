"""Try the Assistant with one fixed question before its settings are saved (0.8.67).

The first start uses it. The question holds nothing about the library. One small tool goes along,
because a model that refuses tools couldn't look anything up later.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Final, Literal

from beatneat.application.assistant_setup import build_provider
from beatneat.config import UserSettings
from beatneat.domain.assistant import AssistantError, ChatMessage, ToolSpec
from beatneat.providers.assistant_clients import AssistantProvider, ProviderRequest
from beatneat.providers.outgoing import open_transport

# no_answer: nothing came back. problem: the service said why, for example no credit.
type TrialState = Literal["works", "refused", "no_answer", "problem", "stopped"]

QUESTION: Final = ProviderRequest(
    system="This is a connection test. Answer with the one word: ready",
    messages=(ChatMessage("user", "Are you ready?"),),
    tools=(
        ToolSpec(
            "connection_test",
            "Part of a connection test. Don't call it.",
            {"type": "object", "properties": {}, "additionalProperties": False},
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class AssistantChoice:
    """Who answers. ``key`` is empty for a program on this computer and for a stored key."""

    provider: str
    model: str = ""
    key: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class Trial:
    state: TrialState
    message: str = ""


def choice_updates(choice: AssistantChoice) -> dict[str, object]:
    """The settings ``choice`` needs. A cloud service starts with its documented model."""

    return {
        "assistant_enabled": True,
        "assistant_provider": choice.provider,
        "assistant_model": choice.model,
        # Each service has its own fixed address.
        "assistant_endpoint_url": "",
    }


def _pressed(settings: UserSettings, key: str | None) -> AssistantProvider:
    """A person pressed Try it: the fixed question may go out before the choice is saved."""

    return build_provider(settings, key, connect=partial(open_transport, "key_test", None))


def try_assistant(
    settings: UserSettings,
    choice: AssistantChoice,
    *,
    stored_key: Callable[[str], str | None],
    is_cancelled: Callable[[], bool] | None = None,
    build: Callable[[UserSettings, str | None], AssistantProvider] = _pressed,
) -> Trial:
    """Ask the fixed question (on a worker). Nothing is saved."""

    try:
        candidate = UserSettings.model_validate({**settings.model_dump(), **choice_updates(choice)})
        key = choice.key.strip() or stored_key(choice.provider)
        build(candidate, key).send(QUESTION, is_cancelled=is_cancelled)
    except AssistantError as error:
        if error.kind == "cancelled":
            return Trial("stopped")
        if error.kind == "key_refused":
            return Trial("refused")
        if error.kind in {"network", "timeout"}:
            return Trial("no_answer")
        # A provider's wording can quote the request or even its credential. Only use
        # the known error category when explaining how to retry.
        if error.kind in {"rate_limited", "busy"}:
            message = "The service is busy or has reached its limit. Wait a moment and try again."
        elif error.kind in {"model", "too_long"}:
            message = "The model couldn't run this test. Check the model and try again."
        elif error.kind in {"not_configured", "endpoint", "no_key"}:
            message = "The connection isn't set up. Check the service and key, then try again."
        else:
            message = "The service couldn't answer the test. Check the service and try again."
        return Trial("problem", message)
    return Trial("works")


__all__ = ["QUESTION", "AssistantChoice", "Trial", "choice_updates", "try_assistant"]
