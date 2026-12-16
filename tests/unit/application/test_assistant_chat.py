"""One Assistant conversation with a scripted fake provider (no real model call)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from beatneat.application.assistant_chat import SYSTEM_PROMPT, AssistantChat
from beatneat.application.assistant_tools import (
    PROPOSE_TOOL,
    AssistantContext,
    AssistantToolbox,
    ContextTrack,
    ProposalCheck,
    ProposalRequest,
)
from beatneat.domain.assistant import (
    AssistantError,
    ProviderReply,
    TokenUsage,
    ToolCall,
)
from beatneat.providers.assistant_clients import ProviderRequest


class ScriptedProvider:
    provider_id = "claude"
    model = "claude-sonnet-5-5"

    def __init__(self, *replies: ProviderReply | AssistantError) -> None:
        self.replies = list(replies)
        self.requests: list[ProviderRequest] = []

    def send(
        self, request: ProviderRequest, *, is_cancelled: Callable[[], bool] | None = None
    ) -> ProviderReply:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, AssistantError):
            raise reply
        return reply


def library(items: int = 3) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    def invoke(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert operation == "library.inventory.list"
        return {
            "items": [
                {"path": f"C:\\Music\\{index}.mp3", "title": f"Live {index}", "album": "Live!"}
                for index in range(items)
            ],
            "total": items,
        }

    return invoke


def usage(tokens: int) -> TokenUsage:
    return TokenUsage(input_tokens=tokens, output_tokens=tokens // 10)


def tool_reply(*calls: ToolCall, text: str = "") -> ProviderReply:
    return ProviderReply(
        text=text, tool_calls=calls, stop="tool_use", usage=usage(100), native=[{"type": "x"}]
    )


def answer(text: str, *, stop: str = "end") -> ProviderReply:
    return ProviderReply(text=text, stop=stop, usage=usage(200))  # type: ignore[arg-type]


class Proposals:
    def __init__(self) -> None:
        self.requests: list[ProposalRequest] = []

    def check(self, request: ProposalRequest) -> ProposalCheck:
        self.requests.append(request)
        return ProposalCheck(True, "", len(request.paths))


def test_a_question_with_a_tool_round_answers_reads_and_counts_tokens() -> None:
    provider = ScriptedProvider(
        tool_reply(ToolCall("c1", "library_search", {"text": "live"})),
        answer("3 tracks are on live albums."),
    )
    chat = AssistantChat(provider, AssistantToolbox(library()))
    progress: list[str] = []

    result = chat.ask(
        "Which tracks are live?",
        AssistantContext("Library", (ContextTrack("C:\\Music\\0.mp3", title="Live 0"),)),
        progress=progress.append,
    )

    assert result.text == "3 tracks are on live albums."
    assert result.reads == ("library search",)
    assert result.activity_line == "Read: library search"
    assert result.links[0].label == "Show the 3 tracks in Library"
    assert result.usage.total == 100 + 10 + 200 + 20
    assert chat.usage == result.usage
    assert progress == ["Reading library search…"]
    first = provider.requests[0]
    assert first.system == SYSTEM_PROMPT
    assert "<context>" in first.messages[0].text
    assert "Music" not in first.messages[0].text
    # The second request carries the assistant's native content and the tool's result.
    second = provider.requests[1].messages
    assert [message.role for message in second] == ["user", "assistant", "tool"]
    assert second[1].native == [{"type": "x"}] and second[1].native_provider == "claude"
    assert second[2].tool_results[0].call_id == "c1"
    assert len(chat.messages) == 4


def test_the_history_carries_on_to_the_next_question() -> None:
    provider = ScriptedProvider(answer("Hello."), answer("Again."))
    chat = AssistantChat(provider, AssistantToolbox(library()))
    chat.ask("Hi")
    chat.ask("And again")
    assert [message.role for message in provider.requests[1].messages] == [
        "user",
        "assistant",
        "user",
    ]
    assert chat.questions == 2


def test_a_failed_turn_is_removed_and_its_tokens_still_count() -> None:
    provider = ScriptedProvider(
        tool_reply(ToolCall("c1", "library_search", {})),
        AssistantError("busy", "Claude is busy."),
        answer("Fine now."),
    )
    chat = AssistantChat(provider, AssistantToolbox(library()))
    with pytest.raises(AssistantError) as caught:
        chat.ask("Which tracks?")
    assert caught.value.kind == "busy"
    assert chat.messages == ()
    assert chat.usage.total == 110
    chat.ask("Try again")
    assert len(provider.requests[-1].messages) == 1


def test_cancelling_stops_before_the_next_call() -> None:
    provider = ScriptedProvider(tool_reply(ToolCall("c1", "library_search", {})))
    chat = AssistantChat(provider, AssistantToolbox(library()))
    calls = iter([False, False, True])
    with pytest.raises(AssistantError) as caught:
        chat.ask("Q", is_cancelled=lambda: next(calls, True))
    assert caught.value.kind == "cancelled"
    assert chat.messages == ()


def test_the_step_limit_asks_for_an_answer_and_keeps_the_history_valid() -> None:
    provider = ScriptedProvider(
        *(tool_reply(ToolCall(f"c{index}", "library_search", {})) for index in range(3))
    )
    chat = AssistantChat(provider, AssistantToolbox(library()), maximum_rounds=3)

    result = chat.ask("Q")

    assert "stopped after 3 steps" in result.note
    # The second round's results tell the model to answer.
    assert "Step limit reached" in provider.requests[2].messages[-1].tool_results[-1].content
    roles = [message.role for message in chat.messages]
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "assistant", "tool"]
    assert chat.messages[-1].tool_results[0].is_error


def test_an_offer_appears_in_the_activity_line_and_is_never_called_started() -> None:
    proposals = Proposals()
    provider = ScriptedProvider(
        tool_reply(ToolCall("c1", "library_search", {"text": "live"})),
        tool_reply(
            ToolCall("c2", PROPOSE_TOOL, {"tracks": ["t1", "t2", "t3"], "reason": "Studio album."})
        ),
        answer("I offered Deep Research of 3 tracks."),
    )
    chat = AssistantChat(provider, AssistantToolbox(library(), proposals=proposals))

    result = chat.ask("Put the live tracks back on their studio albums")

    assert len(proposals.requests) == 1
    assert result.proposal is not None and len(result.proposal.paths) == 3
    assert result.activity_line == (
        "Read: library search · Offered Deep Research of 3 tracks (not started)"
    )
    # The model was told the offer has not started.
    told = provider.requests[2].messages[-1].tool_results[0].content
    assert "not started yet" in told
    assert [link.label for link in result.links] == ["Show the 3 tracks in Library"]


def test_a_newer_offer_replaces_the_earlier_one_in_the_turn() -> None:
    provider = ScriptedProvider(
        tool_reply(ToolCall("c1", "library_search", {})),
        tool_reply(ToolCall("c2", PROPOSE_TOOL, {"tracks": ["t1"], "reason": "First."})),
        tool_reply(ToolCall("c3", PROPOSE_TOOL, {"tracks": ["t2", "t3"], "reason": "Second."})),
        answer("Offered."),
    )
    chat = AssistantChat(provider, AssistantToolbox(library(), proposals=Proposals()))
    result = chat.ask("Q")
    assert result.proposal is not None and result.proposal.reason == "Second."


def test_length_refusal_and_empty_answers_carry_a_note() -> None:
    provider = ScriptedProvider(
        answer("Partial", stop="max_tokens"), answer("", stop="refusal"), answer("")
    )
    chat = AssistantChat(provider, AssistantToolbox(library()))
    assert "cut short" in chat.ask("a").note
    assert "declined" in chat.ask("b").note
    assert "no answer" in chat.ask("c").note


def test_empty_and_overlong_questions_are_refused_without_a_request() -> None:
    provider = ScriptedProvider()
    chat = AssistantChat(provider, AssistantToolbox(library()))
    with pytest.raises(AssistantError):
        chat.ask("   ")
    with pytest.raises(AssistantError):
        chat.ask("x" * 5_000)
    assert provider.requests == []


def test_an_unexpected_defect_leaves_no_half_turn() -> None:
    def broken(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("defect")

    provider = ScriptedProvider(tool_reply(ToolCall("c1", "library_search", {})))
    chat = AssistantChat(provider, AssistantToolbox(broken))
    with pytest.raises(AssistantError) as caught:
        chat.ask("Q")
    assert caught.value.kind == "invalid_response"
    assert chat.messages == ()


def test_the_system_prompt_states_the_authority_and_the_language_rules() -> None:
    text = SYSTEM_PROMPT
    assert "never change files, tags, Plex or settings" in text
    assert "prepare_proposals" in text
    assert "Recycle Bin" in text
    assert "rule codes" in text
