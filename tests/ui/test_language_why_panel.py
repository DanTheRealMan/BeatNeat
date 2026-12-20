"""Check the recorded Why display as a whole, including the spoken text and support copy."""

from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.test_language_why_reasons import _recorded
from tests.ui.test_language_why_verdict import _candidate

from beatneat.application.why_builder import why_from_record, why_record, why_text
from beatneat.domain.why import WhyRuleGroup
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown


@pytest.mark.parametrize("language", ("de", "fr", "es", "pseudo"))
def test_whole_panel_uses_the_readers_language(qtbot: Any, language: str) -> None:
    from beatneat.ui.why_evidence import display_edition
    from beatneat.ui.why_reasons import display_reason
    from beatneat.ui.why_rule_labels import display_step

    candidate = replace(_candidate(), edition="US · Official")
    doc = why_from_record(why_record(candidate, None), candidate)
    assert doc is not None
    (reason,) = _recorded("identity.fingerprint_over_file_name", "Me & <You>.mp3").review.reasons
    rule = doc.steps[0].decided_by
    group = WhyRuleGroup(rule.group, (rule,))
    doc = replace(doc, review=replace(doc.review, reasons=(reason,)), rules_checked=(group,))
    original = doc.to_json()
    support = why_text(doc, "Diagnostics")
    with using_catalog(load_catalog(language)):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        panel.show_why(WhyShown(doc, technical="Diagnostics"))
        label = display_step(doc.steps[0]).decided_by.name
        assert label != rule.name
        assert panel.step_rows[0].decided_by.text() == label
        assert label in panel.step_rows[0].accessibleName()
        assert panel.findChild(QLabel, "reviewWhyRuleChip").text() == label
        assert display_reason(reason).text in panel.check_box.accessibleName()
        assert "Me & <You>.mp3" in panel.check_box.accessibleName()
        edition = display_edition("US · Official")
        assert edition != "US · Official"
        assert edition in panel.step_rows[1].findChild(QLabel, "reviewWhyStepDetail").text()
        assert doc.to_json() == original
        assert panel.text_for_copy() == support
        for other in (
            doc.with_origin("mapped"),
            replace(
                doc, steps=(replace(doc.steps[0], decided_by=replace(rule, id="old.unknown")),)
            ),
        ):
            panel.show_why(WhyShown(other, technical="Diagnostics"))
            assert panel.step_rows[0].decided_by.text() == rule.name
