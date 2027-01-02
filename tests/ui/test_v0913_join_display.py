"""Exercise the current reader after the English guide was imported."""

import pytest

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import messages_pages, messages_settings
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.documentation_workspace import _reader_sections
from beatneat.ui.settings_captions import choice_caption, field_caption


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_main_menu_choices_read_in_the_current_language(language):
    field = "main_menu_form"
    reference = SETTINGS_BY_FIELD[field]
    original = reference.details
    with using_catalog(load_catalog(language)):
        assert field_caption(field, reference.label) != reference.label
        for option in original.options:
            assert choice_caption(field, option.value, option.name) != option.name
        assert reference.details.decides != original.decides
        assert [o.value for o in reference.details.options] == [o.value for o in original.options]
    assert reference.details == original


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_new_guide_paragraphs_follow_the_reader(language):
    with using_catalog(load_catalog(language)):
        sections = {s.section_id: s for s in _reader_sections()}
        for line in (
            messages_pages.ANALYTICS_HELP,
            messages_pages.ANALYTICS_FILTER_HELP,
            messages_pages.ANALYTICS_READ_HELP,
        ):
            assert line() in sections["analytics"].details
        assert messages_settings.PROFILE_HELP() in str(sections["settings-profiles"].blocks)
        assert messages_settings.BACKUP_HELP() in str(sections["maintenance"].blocks)
        assert messages_settings.RECOVERY_PANEL_HELP() in str(sections["maintenance"].blocks)
        assert "The profile row names" not in str(sections["settings"].details)
        assert "The cue sheet lies" not in str(sections["split-albums"].blocks)
        assert "Files that go" not in str(sections["duplicates"].blocks)


def test_german_guide_and_settings_explain_the_same_menu_and_later_choices():
    from beatneat.ui.documentation_model import DocCollapsible, DocText

    with using_catalog(load_catalog("de")):
        page = next(s for s in _reader_sections() if s.section_id == "settings-details")
        notes = {
            block.anchor.rsplit("/", 1)[-1]: block.text
            for group in page.blocks
            if isinstance(group, DocCollapsible)
            for block in group.blocks
            if isinstance(block, DocText) and block.anchor
        }
        assert "Hauptmenü" in notes["main_menu_form"]
        assert messages_settings.MENU_DECIDES() in notes["main_menu_form"]
        for field, english in (
            ("duplicate_copies_compact_threshold", "A narrow window always shows"),
            ("cover_facts_at_scan", "After a scan, BeatNeat reads the rest"),
            ("tag_editor_enabled", "Edit tags groups fields"),
            ("settings_starting_profile", "The profile menu above"),
            ("accuracy_report_schedule", "Accuracy uses Review decisions"),
        ):
            assert english not in notes[field]
            assert english not in str(SETTINGS_BY_FIELD[field].details)
