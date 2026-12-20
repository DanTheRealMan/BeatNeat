"""One Assistant conversation: the question, the tool rounds and the answer.

``AssistantChat.ask`` runs one turn off the GUI thread: it sends the user's words (with a small
context block naming the workspace and the selected tracks) to the provider, runs the tools the
model asks for through ``AssistantToolbox`` (read-only operations and the propose path only),
sends their results back and repeats, at most ``MAXIMUM_ROUNDS`` model calls per question, until
the model answers. The conversation lives in memory for the window's session only; nothing is
stored.

The history is append-only, as the providers require (Claude's thinking blocks are returned
unchanged in later requests). A failed or stopped turn removes the turn's own messages again, so
the next question continues from the last complete answer; the tokens it spent still count in
``usage``. No request is ever retried on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from beatneat.application.assistant_tools import (
    ApplyPreview,
    AssistantContext,
    AssistantToolbox,
    ChangePreview,
    ProposalRequest,
    ResultLink,
)
from beatneat.domain.assistant import (
    AssistantError,
    ChatMessage,
    ProviderReply,
    TokenUsage,
    ToolResult,
)
from beatneat.providers.assistant_clients import AssistantProvider, ProviderRequest

# Model calls one question may make (each tool round is one); the last one is told to answer.
MAXIMUM_ROUNDS = 8
MAXIMUM_QUESTION_CHARACTERS = 4_000
MAXIMUM_LINKS = 3

SYSTEM_PROMPT = """\
You are the Assistant inside BeatNeat, a Windows desktop application that inventories, \
identifies, reviews and safely updates a music library. You help the user understand their \
library and prepare corrections.

What you can do:
- Read the library through your tools.
- Prepare the exact tag-only Apply preview of an approved Review proposal with \
prepare_apply_preview. Use prepare_genre_repair_preview for named files and \
prepare_review_cover_preview for a saved Review cover. Use approved_duplicate_swaps, then \
prepare_duplicate_reaudit_preview for named approved swaps. The user decides whether to \
confirm the preview in the window.
- Propose changes with prepare_proposals. It only offers the user Deep Research of exact \
tracks: the research starts when the user clicks Start Deep Research, and then prepares normal \
proposals in Review under the user's own album-choice rules, which the user reviews, approves and \
applies. So after an offer, say what you offered and why; never say that proposals exist or that \
research is running. You never change files, tags, Plex or settings yourself, and no tool can. \
Never say that you changed, fixed, moved or deleted anything.
- When a change needs a setting (for example an album-choice rule), tell the user which setting \
to change by its label, that it is in Settings, and what to choose. Do not claim to change it.

How to work:
- Check facts with the tools before you answer; never guess counts or names. When a result says \
items were left out, page with offset or narrow the question. Use library_albums for questions \
about albums and library_statistics for overall figures.
- Tracks are named by references such as t12 and albums by references such as a3. Folder paths \
may be hidden by the user's privacy choice: never ask for them and never invent them.
- The user's message may end with a <context> block naming the workspace they are looking at and \
the tracks they selected; "these tracks" means those.
- One offer names at most 250 tracks; a new offer replaces the previous one.

How to answer:
- Plain, short sentences in sentence case. Lead with the answer and its count, such as "38 albums \
have no cover." Use a short list when it helps.
- Write plain text, not Markdown: no asterisks, headings or tables; a list is lines that start \
with "- ". The panel shows your words exactly as you write them.
- Name settings, states and workspaces as the application shows them (Library, Review, \
Tools, Activity, Duplicates, Analytics, Settings). Name a rule by its setting label. Never \
show internal rule codes (short letters in parentheses), operation names or setting keys \
unless the user asks for them.
- Say "move to the Recycle Bin", never "delete".
- When something cannot be done from here, say so and name the screen where the user can do it.\
"""

_STEP_LIMIT_NOTE = (
    "Step limit reached: do not call any more tools. Answer now with what you found, and say "
    "what is still unknown."
)


@dataclass(frozen=True, slots=True)
class TurnResult:
    """One answered question: the answer, what was read and prepared, links and tokens."""

    text: str
    reads: tuple[str, ...] = ()
    links: tuple[ResultLink, ...] = ()
    usage: TokenUsage = field(default_factory=TokenUsage)
    note: str = ""
    # The offer the user may start with a click (prepare_proposals); never started here.
    proposal: ProposalRequest | None = None
    apply_preview: ApplyPreview | None = None
    change_preview: ChangePreview | None = None

    @property
    def activity_line(self) -> str:
        """ "Read: library search, albums · Offered Deep Research of 43 tracks" (or empty)."""

        parts: list[str] = []
        reads = [
            name for name in self.reads if name != "proposals" and not name.endswith(" preview")
        ]
        if reads:
            parts.append("Read: " + ", ".join(reads))
        if self.proposal is not None:
            count = len(self.proposal.paths)
            noun = "track" if count == 1 else "tracks"
            parts.append(f"Offered Deep Research of {count:,} {noun} (not started)")
        if self.apply_preview is not None:
            parts.append("Prepared an Apply preview")
        if self.change_preview is not None:
            parts.append("Prepared a change preview")
        return " · ".join(parts)


class AssistantChat:
    """The conversation with one provider and model, kept in memory."""

    def __init__(
        self,
        provider: AssistantProvider,
        toolbox: AssistantToolbox,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        maximum_rounds: int = MAXIMUM_ROUNDS,
    ) -> None:
        if maximum_rounds < 1:
            raise ValueError("A question needs at least one model call.")
        self.provider = provider
        self.toolbox = toolbox
        self._system = system_prompt
        self._maximum_rounds = maximum_rounds
        self._messages: list[ChatMessage] = []
        self.usage = TokenUsage()
        self.questions = 0

    @property
    def messages(self) -> tuple[ChatMessage, ...]:
        return tuple(self._messages)

    def ask(
        self,
        question: str,
        context: AssistantContext | None = None,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[str], None] | None = None,
    ) -> TurnResult:
        """Answer one question; raises ``AssistantError`` (the turn is then removed again)."""

        words = question.strip()
        if not words:
            raise AssistantError("not_configured", "Type a question first.")
        if len(words) > MAXIMUM_QUESTION_CHARACTERS:
            raise AssistantError(
                "too_long",
                f"A question can be at most {MAXIMUM_QUESTION_CHARACTERS:,} characters.",
            )
        start = len(self._messages)
        text = words
        if context is not None:
            text = f"{words}\n\n<context>{self.toolbox.describe_context(context)}</context>"
        self._messages.append(ChatMessage("user", text=text))
        try:
            result = self._run(is_cancelled, progress)
        except AssistantError:
            del self._messages[start:]
            raise
        except Exception as error:  # a defect must not leave half a turn in the history
            del self._messages[start:]
            raise AssistantError(
                "invalid_response",
                f"The Assistant could not finish this answer ({type(error).__name__}).",
            ) from error
        self.questions += 1
        return result

    def _send(
        self, is_cancelled: Callable[[], bool] | None, turn: list[TokenUsage]
    ) -> ProviderReply:
        if is_cancelled is not None and is_cancelled():
            raise AssistantError("cancelled", "Stopped. Nothing more was sent.")
        reply = self.provider.send(
            ProviderRequest(self._system, tuple(self._messages), self.toolbox.specs),
            is_cancelled=is_cancelled,
        )
        turn.append(reply.usage)
        self.usage = self.usage.plus(reply.usage)
        self._messages.append(
            ChatMessage(
                "assistant",
                text=reply.text,
                tool_calls=reply.tool_calls,
                native=reply.native,
                native_provider=self.provider.provider_id,
            )
        )
        return reply

    def _run(
        self,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[str], None] | None,
    ) -> TurnResult:
        turn: list[TokenUsage] = []
        reads: list[str] = []
        links: list[ResultLink] = []
        proposal: ProposalRequest | None = None
        apply_preview: ApplyPreview | None = None
        change_preview: ChangePreview | None = None
        for round_number in range(1, self._maximum_rounds + 1):
            reply = self._send(is_cancelled, turn)
            if reply.stop != "tool_use":
                return self._result(
                    reply, reads, links, turn, proposal, apply_preview, change_preview
                )
            if round_number == self._maximum_rounds:
                break
            results: list[ToolResult] = []
            for call in reply.tool_calls:
                if is_cancelled is not None and is_cancelled():
                    raise AssistantError("cancelled", "Stopped. Nothing more was sent.")
                outcome = self.toolbox.run(call)
                if progress is not None:
                    progress(f"Reading {outcome.activity}…")
                if outcome.activity not in reads:
                    reads.append(outcome.activity)
                links.extend(outcome.links)
                if outcome.proposal is not None:
                    # A later offer replaces an earlier one.
                    proposal = outcome.proposal
                if outcome.apply_preview is not None:
                    apply_preview = outcome.apply_preview
                    change_preview = None
                if outcome.change_preview is not None:
                    change_preview = outcome.change_preview
                    apply_preview = None
                results.append(outcome.result)
            if round_number == self._maximum_rounds - 1:
                # The next call is the last: it must answer instead of calling tools.
                results = [
                    *results[:-1],
                    ToolResult(
                        results[-1].call_id,
                        results[-1].name,
                        f"{results[-1].content}\n\n{_STEP_LIMIT_NOTE}",
                        results[-1].is_error,
                    ),
                ]
            self._messages.append(ChatMessage("tool", tool_results=tuple(results)))
        # The last call still asked for tools: answer them as not run, so the history stays a
        # valid exchange for the next question.
        last = self._messages[-1]
        self._messages.append(
            ChatMessage(
                "tool",
                tool_results=tuple(
                    ToolResult(
                        call.call_id, call.name, "Not run: the step limit was reached.", True
                    )
                    for call in last.tool_calls
                ),
            )
        )
        return TurnResult(
            text=last.text,
            reads=tuple(reads),
            links=_unique_links(links),
            usage=_sum(turn),
            note=(
                f"The Assistant stopped after {self._maximum_rounds} steps. Ask it to continue, "
                "or ask a narrower question."
            ),
            proposal=proposal,
            apply_preview=apply_preview,
            change_preview=change_preview,
        )

    @staticmethod
    def _result(
        reply: ProviderReply,
        reads: list[str],
        links: list[ResultLink],
        turn: list[TokenUsage],
        proposal: ProposalRequest | None,
        apply_preview: ApplyPreview | None,
        change_preview: ChangePreview | None,
    ) -> TurnResult:
        note = ""
        if reply.stop == "max_tokens":
            note = "The answer was cut short at the model's length limit."
        elif reply.stop == "refusal":
            note = "The provider declined to answer this request."
        elif not reply.text:
            note = "The model gave no answer."
        return TurnResult(
            text=reply.text,
            reads=tuple(reads),
            links=_unique_links(links),
            usage=_sum(turn),
            note=note,
            proposal=proposal,
            apply_preview=apply_preview,
            change_preview=change_preview,
        )


def _sum(usages: list[TokenUsage]) -> TokenUsage:
    total = TokenUsage()
    for usage in usages:
        total = total.plus(usage)
    return total


def _unique_links(links: list[ResultLink]) -> tuple[ResultLink, ...]:
    """The newest links first, one per label, at most ``MAXIMUM_LINKS``."""

    chosen: list[ResultLink] = []
    seen: set[str] = set()
    for link in reversed(links):
        if link.label in seen:
            continue
        seen.add(link.label)
        chosen.append(link)
        if len(chosen) == MAXIMUM_LINKS:
            break
    return tuple(chosen)


__all__ = [
    "MAXIMUM_ROUNDS",
    "SYSTEM_PROMPT",
    "AssistantChat",
    "TurnResult",
]
