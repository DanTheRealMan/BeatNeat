"""The Why panel presents complete recorded rule labels in the reader's language."""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.application.why_builder import (
    _CUE_SONG,
    ParsedSummary,
    RuleHit,
    WhyCandidate,
    render_why,
)
from beatneat.application.why_rules import RULES, RULES_BY_TEXT, rule
from beatneat.domain.why import WhyPrecedence, WhyRuleGroup, WhyStep
from beatneat.messages import LANGUAGES, Message, load_catalog, using_catalog
from beatneat.ui import review_messages as words


def test_every_marker_has_a_plain_rule_name_and_every_precedence_label_has_a_message() -> None:
    names = {
        msg.context.removeprefix("why.rule.name."): msg.text
        for msg in vars(words).values()
        if isinstance(msg, Message) and msg.context.startswith("why.rule.name.")
    }
    assert names == {spec.id: spec.name for _, spec in RULES_BY_TEXT}
    assert names == {spec.id: spec.name for spec in RULES}
    chips = {
        msg.text
        for msg in vars(words).values()
        if isinstance(msg, Message) and msg.context.startswith("why.rule.chip.")
    }
    assert chips == {label for spec in RULES for label, _ in spec.precedence}


@pytest.mark.parametrize("language", LANGUAGES)
def test_rule_names_follow_the_reader_for_decisions_checks_and_groups(language: str) -> None:
    from beatneat.ui.why_rule_labels import display_group, display_step

    with using_catalog(load_catalog(language)):
        for spec in RULES:
            original = spec.ref
            chips = tuple(WhyPrecedence(*pair) for pair in spec.precedence)
            step = WhyStep(
                "song", "Fingerprint", original, "Tags", precedence=chips, checks=(original,)
            )
            group = WhyRuleGroup(original.group, (original,))
            translated = display_step(step)
            assert translated.decided_by.name != original.name, spec.id
            assert translated.decided_by == replace(original, name=translated.decided_by.name)
            assert translated.checks == display_group(group).rules == (translated.decided_by,)
            assert tuple(c.kept for c in translated.precedence) == tuple(c.kept for c in chips)
            assert (translated.value, translated.detail) == ("Fingerprint", "Tags")
            assert original.name == spec.name and step.precedence == chips
            with using_catalog(load_catalog("en")):
                assert display_step(step) == step
                assert display_group(group) == group


@pytest.mark.parametrize(
    ("language", "fingerprint", "filename"),
    [
        ("de", "Fingerabdruck", "Dateiname"),
        ("fr", "Empreinte", "Nom du fichier"),
        ("es", "Huella", "Nombre del archivo"),
    ],
)
def test_old_or_unknown_rule_keeps_its_whole_statement(
    language: str, fingerprint: str, filename: str
) -> None:
    from beatneat.ui.why_rule_labels import display_group, display_step

    spec = rule("identity.fingerprint_over_file_name")
    chips = tuple(WhyPrecedence(*pair) for pair in spec.precedence)
    custom = WhyPrecedence("Fingerprint <custom> {value}", False)
    step = WhyStep("song", "Song", spec.ref, precedence=(*chips, custom))
    with using_catalog(load_catalog(language)):
        translated = display_step(step)
        assert translated.precedence[0] == WhyPrecedence(fingerprint, True)
        assert translated.precedence[2] == WhyPrecedence(filename, False)
        assert translated.precedence[3] == custom
        for old in (
            replace(spec.ref, id="retired"),
            replace(spec.ref, name=spec.name + " in an old record"),
            replace(spec.ref, name=rule("identity.length_and_fingerprint").name),
        ):
            stale = replace(step, decided_by=old, checks=(old,))
            assert display_step(stale) == stale
            group = WhyRuleGroup(old.group, (old,))
            assert display_group(group) == group


@pytest.mark.parametrize("language", LANGUAGES)
def test_base_rules_and_date_precision_variants_follow_the_reader(language: str) -> None:
    from beatneat.ui.why_rule_labels import display_step

    candidate = WhyCandidate("other", "", "Title", "Artist", album="Album", date="2001")
    cases = [
        (provider, ParsedSummary())
        for provider in (
            "other",
            "acoustid+musicbrainz",
            "filename only",
            "filename + duration",
            "library-copy",
            "library-twin",
            "written-twin",
            "catalog-original-album",
            "discogs-release-proof",
            "independent-original-album",
        )
    ]
    cases.extend(
        ("other", ParsedSummary(base={"research_used.cue": cue})) for cue, _, _, _ in _CUE_SONG
    )
    cases += [
        ("other", ParsedSummary(base={"no_artist_album": "1"})),
        ("written-twin", ParsedSummary(base={"written_twin.approved": "in Review"})),
        ("manual-values", ParsedSummary(reviewer_fields=("title",))),
        ("manual-values", ParsedSummary(base={"frames_only": "1"}, reviewer_fields=("album",))),
    ]
    with using_catalog(load_catalog(language)):
        for provider, parsed in cases:
            proposal = replace(candidate, provider=provider)
            document = render_why(parsed, proposal, None, origin="recorded")
            assert document.steps
            for step in document.steps:
                assert display_step(step).decided_by.name != step.decided_by.name
        parsed = ParsedSummary(hits=[RuleHit(rule("date.precision_reduced"), 0)])
        names = set()
        for date in ("2001", "2001-03", "2001-03-14"):
            document = render_why(parsed, replace(candidate, date=date), None, origin="recorded")
            step = next(s for s in document.steps if s.field == "date")
            check = display_step(step).checks[0]
            assert check.name != step.checks[0].name
            names.add(check.name)
        assert len(names) == 3
