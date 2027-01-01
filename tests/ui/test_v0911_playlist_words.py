from beatneat.application.playlist_contract import blocked
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.playlist_arrange_model import notice_words
from beatneat.ui.playlist_arrange_questions import _said


def test_risks_and_stops_reach_the_reader():
    for language in ("de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            for message in (
                "BeatNeat makes a copy in Plex, empties the playlist and fills it in the new "
                "order. Don't add songs to it in Plex meanwhile. The first time, BeatNeat "
                "tries this on a small playlist of its own. Undo of older changes to this "
                "playlist won't work after that.",
                "BeatNeat takes 1 repeat out. BeatNeat moves 2 songs one by one.",
                "The playlist changed after the preview. Nothing was written.",
                "The change stopped with 4 songs in the playlist.",
            ):
                assert _said({"message": message}) != message
            assert _said({"message": "Other detail"}) == "Other detail"


def test_notices_localise_counts_and_programs():
    with using_catalog(load_catalog("de")):
        for code, fields, avoid in [
            ("not_yet", {"what": "Plex playlists"}, "Plex playlists"),
            ("too_long", {"songs": "12,345"}, "12,345"),
            ("unreadable", {"detail": "Plex did not give every song a number."}, "did not"),
        ]:
            notice = blocked(code, **fields)
            reason, _ = notice_words(notice.document())
            assert avoid not in reason


def test_buttons_and_recipes_are_called_by_their_names():
    assert "Cancel" in words.LISTS_WRITING_NOTE()
    assert "recipe" in words.LISTS_BLOCK_RULE.text
    assert "recipe" in words.LISTS_HELP_RULE.text
    with using_catalog(load_catalog("fr")):
        assert words.LISTS_SHOW_ALL() != words.LISTS_SHOW_ALL_PLAYLISTS()


def test_narrow_controls_leave_room_for_translations(qtbot):
    from beatneat.ui.playlist_arrange_history import _STATES, ArrangeHistory
    from beatneat.ui.playlist_switches import SwitchPanel

    panel = SwitchPanel()
    qtbot.addWidget(panel)
    assert panel.repeats_count.wordWrap()
    with using_catalog(load_catalog("de")):
        history = ArrangeHistory()
        qtbot.addWidget(history)
        assert (
            history.table.columnWidth(3)
            >= max(history.table.fontMetrics().horizontalAdvance(m()) for m in _STATES.values())
            + 16
        )
