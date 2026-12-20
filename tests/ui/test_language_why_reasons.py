"""Review reasons use one full sentence in the reader's language or keep the original."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from beatneat.application.why_builder import RECORD_SCHEMA, WhyCandidate, why_from_record
from beatneat.application.why_rules import RULES
from beatneat.automation.serialization import jsonable
from beatneat.domain.why import WhyDocument, WhyReviewReason, WhyRuleRef
from beatneat.messages import LANGUAGES, Catalog, load_catalog, using_catalog

_FILE_RULE = "identity.fingerprint_over_file_name"


def _recorded(rule_id: str, file_name: str | None = None) -> WhyDocument:
    record: dict[str, object] = {"v": RECORD_SCHEMA, "rules": [rule_id]}
    if file_name is not None:
        record["file"] = {"path": "M:\\Music\\Album\\" + file_name}
    candidate = WhyCandidate("test", "", "Title", "Artist")
    document = why_from_record(json.dumps(record), candidate)
    assert document is not None and len(document.review.reasons) == 1
    return document


@pytest.mark.parametrize("language", LANGUAGES)
def test_each_registered_reason_renders_without_changing_the_record(language: str) -> None:
    from beatneat.ui.why_reasons import display_reason

    for spec in RULES:
        if spec.review is None:
            continue
        document = _recorded(spec.id)
        original = document.to_json()
        (reason,) = document.review.reasons
        assert display_reason(reason) == reason
        with using_catalog(load_catalog(language)):
            shown = display_reason(reason)
            assert shown.text and shown.text != reason.text, spec.id
            assert replace(shown, text=reason.text) == reason
            assert document.to_json() == original
        assert display_reason(reason) == reason


@pytest.mark.parametrize(
    ("language", "expected", "missing"),
    [
        (
            "en",
            "The file name says “{name}”, which disagrees with the fingerprint and the tags.",
            "The file name says something else, which disagrees with the fingerprint and the tags.",
        ),
        (
            "de",
            "Der Dateiname „{name}“ widerspricht dem Fingerabdruck und den Tags.",
            "Der Dateiname widerspricht dem Fingerabdruck und den Tags.",
        ),
        (
            "fr",
            "Le nom du fichier «\u00a0{name}\u00a0» contredit l\u2019empreinte acoustique "
            "et les tags.",
            "Le nom du fichier contredit l\u2019empreinte acoustique et les tags.",
        ),
        (
            "es",
            "El nombre de archivo «{name}» contradice la huella acústica y las etiquetas.",
            "El nombre del archivo contradice la huella acústica y las etiquetas.",
        ),
    ],
)
def test_file_name_is_one_literal_value_and_never_an_english_fragment(
    language: str, expected: str, missing: str
) -> None:
    from beatneat.ui.why_reasons import display_reason

    name = "01 Á & {file_name} “{n}” <i>.mp3"
    document = _recorded(_FILE_RULE, name)
    (reason,) = document.review.reasons
    (unnamed,) = _recorded(_FILE_RULE).review.reasons
    original = document.to_json()
    assert reason.text == (
        f"The file name says “{name}”, which disagrees with the fingerprint and the tags."
    )
    assert reason.rule is not None
    stored = {
        "text": reason.text,
        "rule": {"id": reason.rule.id, "name": reason.rule.name, "group": reason.rule.group},
        "listen": reason.listen,
    }
    assert jsonable(reason) == stored
    assert document.to_dict()["review"]["reasons"] == [stored]
    with using_catalog(load_catalog(language)):
        assert display_reason(reason).text == expected.format(name=name)
        assert display_reason(unnamed).text == missing
        assert document.to_json() == original
        # An older full document has no separate file name. Never extract it from prose.
        (legacy,) = WhyDocument.from_json(original).review.reasons
        assert reason == legacy and repr(reason) == repr(legacy)
        assert display_reason(legacy) == legacy
    with using_catalog(Catalog("de")):
        assert display_reason(reason) == reason
        assert display_reason(unnamed) == unnamed


def test_unknown_and_custom_reasons_keep_their_complete_original_text() -> None:
    from beatneat.ui.why_reasons import display_reason

    (reason,) = _recorded("identity.fingerprint_conflict").review.reasons
    (named,) = _recorded(_FILE_RULE, "Song.mp3").review.reasons
    assert reason.rule is not None
    with using_catalog(load_catalog("de")):
        assert display_reason(reason).text != reason.text
        for original in (
            WhyReviewReason(reason.text),
            replace(reason, rule=WhyRuleRef("future.rule", reason.rule.name)),
            replace(reason, rule=replace(reason.rule, name="Older wording")),
            replace(reason, text=reason.text + " Another sentence."),
            replace(named, text=named.text.replace("Song.mp3", "Custom.mp3")),
            replace(named, text=named.text + " {file_name}"),
        ):
            assert display_reason(original) == original
