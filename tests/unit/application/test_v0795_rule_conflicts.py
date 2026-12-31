"""0.7.95: the rule-conflict detector (application/rule_conflicts.py).

The goal: conflicting rules are identified, so the logic cannot be configured to
conflict. The precedence table in docs/album-choice-rules.md equals the code; the
pairs the task named ((ce)/(v), (al)/(bj), (p)/(bx), (bo)/(l), (cg)/Plex name, (af)/(bn)) and the
rulings of 0.7.95 ((cm), (cj), (ck), (cl)) are detected with the winner the settings give; an
unresolvable configuration is refused by the update check and by ``settings.update``; the
decision-time evidence names both rules and the winner.

0.8.36: the codes are internal identifiers; every document and text names the rules by name.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application import rule_conflicts
from beatneat.application.rule_conflicts import (
    PRECEDENCE,
    RULES,
    check_update,
    conflict_report,
    detect,
    rule_conflict_document,
    rule_conflict_evidence,
    summary_text,
    unresolvable,
)
from beatneat.config import UserSettings

_DOCS = Path(__file__).resolve().parents[3] / "docs" / "album-choice-rules.md"


def _ids(settings: UserSettings) -> dict[str, rule_conflicts.RuleConflict]:
    return {conflict.id: conflict for conflict in detect(settings)}


def test_the_documented_precedence_is_the_codes() -> None:
    # 0.8.36: the table names each tier's rules by name (the tier's rules), as the document of
    # settings.conflicts does.
    text = _DOCS.read_text(encoding="utf-8")
    section = text.split('<a id="rule-precedence"></a>', 1)[1].split("\n## Limits", 1)[0]
    rows = re.findall(r"^\| `(\w+)` \| (\d+)\. ([^|]+) \| ([^|]+) \| ([^|]+) \|$", section, re.M)
    documented = [
        (decision, int(rank), name.strip(), rules.strip())
        for decision, rank, name, rules, _ in rows
    ]
    expected = [
        (decision, rank, tier.name, ", ".join(tier.rules))
        for decision, tiers in PRECEDENCE.items()
        for rank, tier in enumerate(tiers, start=1)
    ]
    assert documented == expected


def test_every_rule_names_an_existing_setting() -> None:
    fields = set(UserSettings.model_fields)
    assert {rule.setting for rule in RULES.values()} <= fields
    for tiers in PRECEDENCE.values():
        assert [tier.name for tier in tiers] == list(dict.fromkeys(tier.name for tier in tiers))


def test_the_named_pairs_are_detected_with_their_winners() -> None:
    defaults = _ids(UserSettings())
    # (ce)/(v): the recording rule wins through ruling ch.
    assert defaults["recording_over_foreign_edition"].winner == "(ch)"
    # (al)/(bj): the narrower compilation ruling wins.
    assert defaults["compilation_single_over_soundtrack_rule"].winner == "(bj)"
    # (bo)/(l): title songs stay Various Artists over the composer.
    assert defaults["title_song_over_composer"].winner == "(bo)"
    # (cg)/Plex name: the release's billing over the Plex name.
    assert defaults["release_billing_over_plex_name"].winner == "(cg)"
    # (af)/(bn): the preferred spelling spells the plain name.
    assert defaults["preferred_spelling_over_plain_name"].winner == "(af)"
    # 0.7.95's rulings.
    assert defaults["radio_edit_recording_over_collection"].winner == "(cm)"
    assert defaults["joint_album_over_plain_name"].winner == "(cj)"
    assert defaults["tie_in_cover_after_kind_order"].winner == "(ck)"
    assert defaults["va_album_keeps_compilation_frames"].winner == "VA originals"
    for conflict in defaults.values():
        assert conflict.kind == "precedence" and conflict.example and conflict.resolution
    # (p)/(bx): with (p) set to review the bonus-disc edition waits for Review too.
    review = _ids(UserSettings(album_choice_edition_only_release="review"))
    assert review["edition_only_review_over_bonus_disc"].winner == "(p)"
    assert "edition_only_review_over_bonus_disc" not in defaults


def test_the_winner_follows_the_settings() -> None:
    changed = _ids(
        UserSettings(
            album_choice_edition_recording="ruled_edition",
            artist_name_release_billing="plex_name",
            album_choice_radio_edit_recording="collection_any_take",
        )
    )
    assert changed["recording_over_foreign_edition"].winner == "(ce)"
    assert changed["release_billing_over_plex_name"].winner == "Plex name"
    assert changed["radio_edit_recording_over_collection"].winner == "(cd)"
    off = _ids(
        UserSettings(
            album_artist_joint_album="track_act",
            representative_cover_tie_in="nearest_first",
            album_write_original_frames="preserve",
            artist_name_canonical_source="musicbrainz",
        )
    )
    for gone in (
        "joint_album_over_plain_name",
        "tie_in_cover_after_kind_order",
        "va_album_keeps_compilation_frames",
        "release_billing_over_plex_name",
    ):
        assert gone not in off


def test_inert_settings_are_listed() -> None:
    inert = _ids(
        UserSettings(
            album_choice_va_original_later_album="keep_va_original",
            album_choice_same_day_single_soundtrack="artist_single",
            album_choice_lead_single_before_soundtrack="soundtrack",
        )
    )
    assert inert["foreign_edition_inert_while_va_originals_kept"].kind == "inert"
    assert inert["same_day_needs_lead_single"].winner == "(d)"


@pytest.mark.parametrize(
    ("spellings", "kind"),
    [
        ("98 Degrees = 98°\n98° = 98 Degrees", "preferred_spelling_cycle"),
        ("98 Degrees = 98°\n98° = Ninety-Eight", "preferred_spelling_chain"),
    ],
)
def test_unresolvable_spellings_are_refused_by_the_update_check(spellings: str, kind: str) -> None:
    previous = UserSettings()
    updated = UserSettings(artist_name_preferred_spellings=spellings)

    check = check_update(previous, updated)
    assert [conflict.id for conflict in check.refused] == [kind]
    assert "Rule conflicts" in check.refusal_message()
    assert unresolvable(detect(updated))
    # warn_only saves and lists it.
    lenient = check_update(
        previous, updated.model_copy(update={"rule_conflict_updates": "warn_only"})
    )
    assert lenient.refused == () and [item.id for item in lenient.introduced] == [kind]
    # A conflict stored before the change is not held against an unrelated change.
    unrelated = check_update(
        updated, updated.model_copy(update={"album_choice_remix_album": "single"})
    )
    assert unrelated.refused == ()


def test_one_variant_with_two_spellings_is_refused_when_saved() -> None:
    # The settings model refuses it itself; the detector's two-target check guards older data.
    with pytest.raises(ValueError, match="named twice"):
        UserSettings(artist_name_preferred_spellings="98 Degrees = 98°\n98 degrees = 98 Degrees")


def test_a_preferred_spelling_naming_a_billing_form_wins_over_cg() -> None:
    found = _ids(UserSettings(artist_name_preferred_spellings="Nilsson = Harry Nilsson"))
    conflict = found["preferred_spelling_over_release_billing"]
    assert conflict.winner == "(af)" and conflict.kind == "precedence"


def test_the_report_and_its_summary() -> None:
    report = conflict_report(UserSettings())
    assert set(report["precedence"]) == set(PRECEDENCE)
    assert report["counts"]["unresolvable"] == 0
    assert report["counts"]["precedence"] == len(report["conflicts"])
    assert "rule pair" in summary_text(detect(UserSettings()))
    bad = detect(
        UserSettings(artist_name_preferred_spellings="A Band = The Band\nThe Band = A Band")
    )
    assert "without a winner" in summary_text(bad) or unresolvable(bad)


def test_the_decision_time_evidence_names_both_rules_and_the_winner() -> None:
    item = rule_conflict_evidence(
        rules=("(ce)", "(v)", "(ch)"),
        winner="(ch)",
        summary="Shine On's US edition carries the re-recording",
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    assert item.kind == "rule_conflict" and item.weight == 0.0
    # 0.8.36: by name, never by code.
    assert item.summary == (
        "Rules Song only on a foreign edition, Longer take and Ruled edition with another "
        "recording disagreed; Ruled edition with another recording won by precedence: Shine On's "
        "US edition carries the re-recording"
    )
    assert rule_conflict_document(rules=("(cg)", "Plex name"), winner="(cg)", summary="x") == {
        "kind": "rule_conflict",
        "rules": ["Act billed shorter than Plex", "Artist name spelling"],
        "winner": "Act billed shorter than Plex",
        "summary": "x",
    }


def test_the_documents_name_rules_and_settings_never_codes() -> None:
    report = conflict_report(UserSettings())
    conflict = next(
        item for item in report["conflicts"] if item["id"] == "recording_over_foreign_edition"
    )
    assert conflict["winner"] == "Ruled edition with another recording"
    assert conflict["rules"] == [
        {
            "rule": "Song only on a foreign edition",
            "setting": "album_choice_foreign_edition_album",
            "value": "foreign_edition",
        },
        {
            "rule": "Longer take",
            "setting": "album_choice_longer_take",
            "value": "own_first_release",
        },
        {
            "rule": "Ruled edition with another recording",
            "setting": "album_choice_edition_recording",
            "value": "recording_first_release",
        },
    ]
    assert conflict["precedence"] == (
        "recording (Longer take, Ruled edition with another recording) > edition (Song only on "
        "a foreign edition)"
    )
    spelling = report["precedence"]["artist_spelling"]
    # 0.9.10: your own pick, the band's preferred spelling, then the name in your alphabet.
    assert [tier["name"] for tier in spelling[:3]] == [
        "user override",
        "preferred spelling",
        "your alphabet",
    ]
    assert spelling[0] == {
        "name": "user override",
        "rules": ["override"],
        "reason": "your own pick in Artist names",
    }
    assert spelling[4]["rules"] == ["Artist name spelling"]
    assert all("rulings" not in tier for tiers in report["precedence"].values() for tier in tiers)
    assert all("ruling" not in rule for item in report["conflicts"] for rule in item["rules"])
