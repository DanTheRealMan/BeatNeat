from pathlib import Path

import pytest

import beatneat.ui

UI = Path(beatneat.ui.__file__).parent


@pytest.mark.parametrize(
    "page",
    [
        "documentation_workspace",
        "full_auto_controller",
        "library_processing_controller",
        "review_messages",
    ],
)
def test_overlapping_jobs_use_everyday_words(page):
    assert "disjoint " not in (UI / (page + ".py")).read_text(encoding="utf8")


def test_rename_says_where_to_find_help():
    text = (UI.parent / "application/filename_rename.py").read_text(encoding="utf8")
    assert "Transaction evidence was preserved." not in text


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_guide_titles_and_rename_recovery_follow_the_reader(lang):
    from beatneat.application.filename_rename import RENAME_RECOVERY
    from beatneat.application.move_folders import AWAY
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui import documentation_workspace as guide
    from beatneat.ui.album_notes import rename_failure

    with using_catalog(load_catalog(lang)):
        titles = {section.section_id: section.title for section in guide._reader_sections()}
        assert set(titles) == guide.SECTION_IDS
        assert titles["library"] != "Library"
        assert titles["review"] != "Review proposals and evidence"
        assert rename_failure(AWAY) not in {AWAY, rename_failure(RENAME_RECOVERY)}
        assert rename_failure(RENAME_RECOVERY) != RENAME_RECOVERY
        detail = RENAME_RECOVERY + " detail 123"
        localized = rename_failure(detail)
        assert localized.endswith(" detail 123") and localized != detail
