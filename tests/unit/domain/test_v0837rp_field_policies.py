"""0.8.37 part RP: the field write policies' rules (``domain/field_policies``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from beatneat.domain.field_policies import (
    FIELD_LABELS,
    FIELDS,
    KEPT_TEXT,
    POLICIES,
    POLICY_LABELS,
    Evidence,
    FieldPolicies,
    decide,
    kept_values,
    setting_key,
)

CURRENT = {
    "title": "If You Leave Me Now",
    "artist": "Chicago",
    "album": "Greatest Hits",
    "date": "1989",
    "genre": "Soft Rock",
    "composer": None,
    "producer": None,
    "publisher": None,
}
PROPOSED = {
    **CURRENT,
    "album": "Chicago X",
    "date": "1976-06-14",
    "genre": "Rock",
    "composer": "Peter Cetera",
}
STRONG = Evidence(recording_score=0.97, release_score=0.49)
WEAK = Evidence(recording_score=0.97, release_score=0.40)


def _policies(**values: str) -> FieldPolicies:
    return FieldPolicies({name: values.get(name, "propose") for name in FIELDS})


def test_propose_changes_keeps_nothing() -> None:
    decision = decide(_policies(), CURRENT, PROPOSED, WEAK)
    assert decision.kept == () and decision.hold is None
    assert not FieldPolicies().active


def test_never_change_keeps_the_files_value() -> None:
    decision = decide(_policies(genre="never_change"), CURRENT, PROPOSED, STRONG)
    assert decision.kept_fields == {"genre"}
    kept = decision.kept[0]
    assert (kept.current, kept.proposed) == ("Soft Rock", "Rock")
    assert kept.text == f"Genre {KEPT_TEXT} (Never change)"
    assert kept_values(decision, PROPOSED)["genre"] == "Soft Rock"


def test_fill_only_if_empty_fills_an_empty_or_junk_value() -> None:
    policies = _policies(genre="fill_if_empty", composer="fill_if_empty")
    decision = decide(policies, CURRENT, PROPOSED, WEAK)
    # The composer was empty: filled. The genre had a value: kept.
    assert decision.kept_fields == {"genre"}
    junk = {**CURRENT, "genre": "BadMusic"}
    decision = decide(
        policies, junk, PROPOSED, WEAK, is_junk_genre=lambda value: value == "BadMusic"
    )
    assert decision.kept_fields == set()


def test_strong_evidence_only_needs_a_certain_match() -> None:
    policies = _policies(composer="strong_evidence_only", genre="strong_evidence_only")
    assert decide(policies, CURRENT, PROPOSED, STRONG).kept == ()
    # A release field needs a certain release match too; an identity field only the recording.
    assert decide(policies, CURRENT, PROPOSED, WEAK).kept_fields == {"genre"}
    weak_recording = Evidence(recording_score=0.90, release_score=0.49)
    assert decide(policies, CURRENT, PROPOSED, weak_recording).kept_fields == {"genre", "composer"}
    assert decide(policies, CURRENT, PROPOSED, Evidence(reviewer=True)).kept == ()


def test_a_kept_album_keeps_its_date() -> None:
    decision = decide(_policies(album="never_change"), CURRENT, PROPOSED, STRONG)
    assert decision.kept_fields == {"album", "date"}
    date = next(item for item in decision.kept if item.name == "date")
    assert date.because == "album" and "kept with the album" in date.text
    assert decision.hold is None
    # An Apply checks each written field on its own: no companion there.
    assert decide(
        _policies(album="never_change"), CURRENT, PROPOSED, STRONG, companions=False
    ).kept_fields == {"album"}


def test_an_album_change_whose_date_is_kept_is_held() -> None:
    decision = decide(_policies(date="never_change"), CURRENT, PROPOSED, STRONG)
    assert decision.kept_fields == {"date"}
    assert decision.hold is not None and "half-written album" in decision.hold
    # The same album with a corrected date is a plain kept date, never a hold.
    same_album = {**PROPOSED, "album": CURRENT["album"]}
    decision = decide(_policies(date="never_change"), CURRENT, same_album, STRONG)
    assert decision.kept_fields == {"date"} and decision.hold is None
    # Both kept: no album change, no hold.
    both = decide(_policies(date="never_change", album="never_change"), CURRENT, PROPOSED, STRONG)
    assert both.kept_fields == {"album", "date"} and both.hold is None


def test_reviewer_values_are_exempt_unless_covered() -> None:
    exempt = FieldPolicies({"genre": "never_change"})
    reviewer = Evidence(reviewer=True)
    assert decide(exempt, CURRENT, PROPOSED, reviewer).kept == ()
    covered = FieldPolicies({"genre": "never_change"}, reviewer_values="apply")
    assert decide(covered, CURRENT, PROPOSED, reviewer).kept_fields == {"genre"}


def test_the_same_value_written_differently_is_no_change() -> None:
    decision = decide(
        _policies(title="never_change"),
        CURRENT,
        {**CURRENT, "title": "if you leave me  now"},
        STRONG,
    )
    assert decision.kept == ()


def test_the_settings_read_and_labels() -> None:
    settings = SimpleNamespace(
        field_policy_date="never_change",
        field_policy_genre="nonsense",
        field_policy_reviewer_values="apply",
    )
    policies = FieldPolicies.from_settings(settings)
    assert policies.policy("date") == "never_change"
    assert policies.policy("genre") == "propose"  # an unknown value is today's behaviour
    assert policies.reviewer_values == "apply" and policies.active
    assert setting_key("date") == "field_policy_date"
    assert set(FIELD_LABELS) == set(FIELDS)
    assert set(POLICY_LABELS) == set(POLICIES)


@pytest.mark.parametrize("policy", POLICIES)
def test_a_proposal_that_changes_nothing_is_never_kept(policy: str) -> None:
    assert decide(_policies(album=policy, date=policy), CURRENT, CURRENT, WEAK).kept == ()
