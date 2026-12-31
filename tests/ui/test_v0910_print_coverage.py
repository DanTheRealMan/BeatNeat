"""People can see missing fingerprints and how long the next run is likely to take."""

from tests.ui.test_language_duplicates import _page
from tests.ui.test_language_duplicates import factory as factory
from tests.ui.test_v099l_research import Run, _scope

from beatneat.ui.research_page import SELECTED


def test_duplicates_offer_the_missing_songs(qtbot, factory):
    page = _page(qtbot, factory)
    page.show()
    page.set_missing_prints(95, 2.0)
    assert page.print_note.isVisible()
    assert "95 songs" in page.print_note.text()
    assert "no fingerprint" in page.print_note.text()
    assert "about" in page.print_note.text()
    assert "Make" in page.print_button.text()
    page.set_missing_prints(0, None)
    assert not page.print_note.isVisible()


def test_research_estimates_the_missing_part(qtbot):
    page = Run(qtbot).page
    page.set_scope(SELECTED, _scope(0, 95), print_seconds=2.0)
    assert "95" in page.research_button.text()
    assert "about" in page.summary.note_label.text()
