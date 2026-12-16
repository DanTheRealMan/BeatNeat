"""Plain explanations travel with structured duplicate and Review results."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.automation.test_v0836dq_reaudit import (  # noqa: F401 - the fixture
    _greenfields,
    _remove,
    _today,
    library,
)

from beatneat.application.duplicate_copies import REASON_MESSAGES, STATUS_MESSAGES
from beatneat.application.marker_names import plain_summary
from beatneat.application.rule_conflicts import RULE_CONFLICT_MARKER
from beatneat.automation.duplicate_reaudit import (
    NEEDS_RESEARCH_NOTE,
    ORIGINAL_RESEARCH_NOTE,
    UNDO_NOTE,
    VERDICT_MESSAGES,
)
from beatneat.automation.service import AutomationService, capability_effects
from beatneat.db.duplicate_swap_repository import SwapProposal, SwapProposalStore
from beatneat.domain import duplicate_copies
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

_PARENTHESIZED_NAME = re.compile(r"\((?:[a-z0-9]+_)+[a-z0-9]+\)")
_NAME = re.compile(r"\b[a-z][a-z_0-9]*(?:\.[a-z][a-z_0-9]*)*\b")
_RULE_CODE = re.compile(r"(?<!\w)\((?:rule |ruling )?[a-d]?[a-z]\)|\b(?:ID|RP)-\d+\b")


def assert_plain(text: str) -> None:
    # A one-word name such as "theme" can also be an ordinary word in a sentence.
    identifiers = {
        field for field in SETTINGS_BY_FIELD if "_" in field
    } | capability_effects().keys()
    leaked = identifiers.intersection(_NAME.findall(text))
    assert not leaked, (leaked, text)
    assert not _PARENTHESIZED_NAME.search(text), text
    assert not _RULE_CODE.search(text), text


@pytest.mark.parametrize("reason", (*STATUS_MESSAGES.values(), *REASON_MESSAGES.values()))
def test_duplicate_comparison_messages_use_plain_words(reason: str) -> None:
    assert_plain(reason)


@pytest.mark.parametrize(
    "field", [field for field, ref in SETTINGS_BY_FIELD.items() if ref.details is not None]
)
def test_setting_explanations_use_plain_words(field: str) -> None:
    details = SETTINGS_BY_FIELD[field].details
    assert details is not None
    for text in details.texts():
        assert_plain(text)


@pytest.mark.parametrize("verdict", VERDICT_MESSAGES)
def test_reaudit_verdict_messages_use_plain_words(verdict: str) -> None:
    assert_plain(VERDICT_MESSAGES[verdict])


@pytest.mark.parametrize("note", (NEEDS_RESEARCH_NOTE, UNDO_NOTE, ORIGINAL_RESEARCH_NOTE))
def test_reaudit_notes_use_plain_words(note: str) -> None:
    assert_plain(note)


def test_format_class_explanations_use_the_settings_label() -> None:
    copies = duplicate_copies.rank_copies(
        [
            duplicate_copies.CopyFacts(
                path=r"M:\Music\Album\Song.flac",
                lossless=True,
                bitrate=800_000,
                integrity="pass",
                tag_status="none",
            ),
            duplicate_copies.CopyFacts(
                path=r"M:\Music\Album\Song.mp3",
                lossless=False,
                bitrate=192_000,
                integrity="pass",
                tag_status="none",
            ),
        ],
        per_format_class=True,
    )
    label = SETTINGS_BY_FIELD["duplicate_copies_keep_per_format_class"].label
    assert [copy.decided_by for copy in copies] == ["lossless", "format_class"]
    reason = duplicate_copies.kept_because(copies)
    assert_plain(reason)
    assert label in reason
    for copy in copies:
        for text in copy.reasons:
            assert_plain(text)


def test_saved_swap_reason_reads_in_plain_words_without_rewriting_the_receipt() -> None:
    old_reason = (
        "Kept Song.mp3 (the best copy of its format class, duplicate_copies_keep_per_format_class)."
    )
    proposal = SwapProposal(
        key="one",
        verdict="restore_keep_both",
        state="approved",
        authority_digest="existing-digest",
        document={"reason": old_reason, "pattern": "format_classes", "keep": []},
        proposed_at="2026-01-01",
        note="My own note (some_name).",
    )

    summary = proposal.summary()

    assert_plain(summary["reason"])
    assert SETTINGS_BY_FIELD["duplicate_copies_keep_per_format_class"].label in summary["reason"]
    assert summary["verdict"] == "restore_keep_both"
    assert summary["state"] == "approved"
    assert summary["pattern"] == "format_classes"
    assert summary["note"] == proposal.note
    assert proposal.document["reason"] == old_reason
    assert proposal.authority_digest == "existing-digest"


@pytest.mark.parametrize(
    "old_reason, label",
    [
        (
            "Research followed the tags "
            "(album_choice_machine_renamed_file_name = tags_and_folder).",
            "Machine-renamed file name",
        ),
        (
            "The track waits for a listen (identity_fingerprint_conflict = hold_for_listen).",
            "Fingerprint names another act",
        ),
        ("The match identifies another song (identity_conflict_fingerprint).", ""),
        ("The file contains joined recordings (duration_mismatch).", ""),
        (RULE_CONFLICT_MARKER, "the rule order decided which one applied"),
    ],
)
def test_saved_review_reason_uses_plain_words(old_reason: str, label: str) -> None:
    shown = plain_summary(old_reason)
    assert isinstance(shown, str)
    assert_plain(shown)
    assert label in shown


def test_reaudit_refusals_and_next_steps_use_plain_words(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    """Representative producers: the re-audit's refusal with nothing approved and the next steps
    of propose, decide and the approved preview (the desktop shows them as they are)."""

    service, music = library
    with pytest.raises(ValueError) as refused:
        service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    assert_plain(str(refused.value))
    better, worse = _greenfields(service, music)
    _remove(service, [better, worse])
    _today(service)
    proposed = service.propose_duplicates_reaudit(require_analysis=False)
    assert_plain(proposed["next_step"])
    (key,) = SwapProposalStore(service.session_factory).active_keys()
    decided = service.decide_duplicates_reaudit(keys=[key], decision="approve")
    assert_plain(decided["next_step"])
    preview = service.preview_duplicates_reaudit(approved=True, require_analysis=False)
    assert preview["confirmation_id"]
    assert_plain(preview["next_step"])


def test_works_with_finds_the_settings_its_plain_prose_names() -> None:
    """0.8.61: the informationals name related settings by their labels, so the Help card's
    "Works with" rows read the labels (they read only setting keys until then)."""

    from beatneat.ui.help_cards import works_with

    reference = SETTINGS_BY_FIELD["plex_sync_mode"]
    assert reference.details is not None
    labels = [item.label for item in works_with(reference.details, reference.field)]
    assert labels[:2] == ["Plex integration", "Reconciliation"]
    # "a pending Full Auto confirmation ID" is not the Full Auto confirmation setting.
    assert "Full Auto confirmation ID" in reference.details.interactions
    assert "Full Auto confirmation" not in labels
    linked = sum(
        bool(works_with(item.details, field))
        for field, item in SETTINGS_BY_FIELD.items()
        if item.details is not None and item.details.interactions
    )
    assert linked >= 300


# Fields of the Help model that are identifiers, never shown as text.
_HELP_ID_FIELDS = frozenset(
    {"anchor", "section_id", "icon_name", "tab", "control", "field", "target", "href", "key"}
)
_CODE_SPAN = re.compile(r"<code[^>]*>.*?</code>", re.DOTALL)


def _help_texts(value: object, where: str) -> Iterator[tuple[str, str]]:
    from beatneat.ui.documentation_model import DocCode

    if isinstance(value, DocCode):
        return  # command lines are the interface itself
    if isinstance(value, str):
        yield where, value
    elif isinstance(value, (tuple, list)):
        for index, item in enumerate(value):
            yield from _help_texts(item, f"{where}[{index}]")
    elif dataclasses.is_dataclass(value):
        for item in dataclasses.fields(value):
            if item.name not in _HELP_ID_FIELDS:
                yield from _help_texts(getattr(value, item.name), f"{where}.{item.name}")


def test_help_names_operations_and_settings_in_plain_words() -> None:
    """0.8.61: Help names an automation operation by what it does ("Automation: audit credits,
    then preview, carry out or undo a repair"), never by its id; ids stay in the interface and
    its generated reference. The chapter on using BeatNeat with AI may show the operations an
    assistant calls, in code spans, and command lines are the interface itself."""

    from beatneat.ui.documentation_workspace import DOCUMENTATION_SECTIONS

    leaks: list[str] = []
    for section in DOCUMENTATION_SECTIONS:
        for where, text in _help_texts(section, section.section_id):
            shown = (
                _CODE_SPAN.sub("", text) if section.section_id == "ai-and-cli-examples" else text
            )
            # "Process selected (n)": a button's count, not a rule code.
            shown = shown.replace("(n)", "")
            try:
                assert_plain(shown)
            except AssertionError:
                leaks.append(f"{where}: {text[:120]}")
    assert leaks == []


def test_the_help_guard_catches_an_operation_id_and_a_setting_key() -> None:
    for planted in (
        "Automation: <code>library.credits.audit</code>.",
        "Set duplicate_copies_keep_per_format_class first.",
    ):
        with pytest.raises(AssertionError):
            assert_plain(planted)
