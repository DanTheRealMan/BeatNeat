"""Follow the same song through Compare and back to the waiting list."""

import os
from pathlib import Path
from threading import current_thread, main_thread

import pytest
from tests.ui import test_inbox_look as look
from tests.unit.automation import test_v0913_inbox_answer as cases

from beatneat.config import UserSettings
from beatneat.ui.inbox_choices import MenuContext
from beatneat.ui.inbox_page import Compare, InboxPage

world, shelf, pages = cases.world, cases.shelf, look.pages


@pytest.mark.parametrize("reason", ["failures", "person"])
def test_compare_explains_why_the_folder_stopped_once(qtbot, shelf, reason):
    from beatneat.automation import inbox_run as run
    from beatneat.ui import messages_inbox_run as m

    old, song = cases.waiting(shelf)
    run._clock(shelf.service, shelf.world.inbox, paused=reason == "person", reason=reason)
    shown = cases.preview(shelf, song)
    assert shown["status"] == "blocked" and shown["effects"] == m.REASONS[reason]()
    item = dict(run.arrivals_list(shelf.service)["items"][0], library_path=str(old))
    page = Compare(item, shelf.world.rules.choices(shelf.world.inbox), MenuContext(UserSettings()))
    qtbot.addWidget(page)
    page.picks.cards["new"].button.click()
    page._shown("new", shown)
    assert not page.confirm.isEnabled()
    assert page.detail.itemAt(0).widget().said == shown["effects"]
    assert shown["effects"] not in page.promise.words.said
    assert "Continue" in page.promise.words.said


def test_several_matches_explain_why_only_keep_both_is_available(qtbot):
    from tests.ui.inbox_pages import COPY, FOLDERS

    row = dict(COPY, copies=[COPY["library_path"], "Second.mp3"])
    page = Compare(row, FOLDERS[0].choices, MenuContext(UserSettings()))
    qtbot.addWidget(page)
    page.show()
    for key in ("new", "old"):
        card = page.picks.cards[key]
        assert not card.button.isEnabled() and card.choice.off
        assert card.choice.off in card.button.accessibleDescription()
    assert page.picks.cards["both"].button.isEnabled()
    assert not page.tags.isVisible()


def test_refusal_in_the_card_and_bottom_bar_match(qtbot):
    from tests.ui.inbox_pages import COPY, FOLDERS

    from beatneat.ui import messages_inbox_run as m

    page = Compare(COPY, FOLDERS[0].choices, MenuContext(UserSettings()))
    qtbot.addWidget(page)
    page.picks.cards["new"].button.click()
    page._shown("new", {"status": "blocked", "effects": m.ANSWER_LOCKED()})
    assert page.promise.words.said == page.detail.itemAt(0).widget().said == m.ANSWER_LOCKED()
    assert not page.confirm.isEnabled()
    page._sent("new", {"status": "stale", "message": m.ANSWER_STALE()})
    assert page.promise.words.said == page.detail.itemAt(0).widget().said == m.ANSWER_STALE()


def test_click_from_waits_to_filed(qtbot, shelf, monkeypatch):
    old, song = cases.waiting(shelf)
    api = shelf.service
    calls = []
    invoke = api.invoke

    def background(operation, values):
        if operation.startswith(cases.OP):
            assert current_thread() != main_thread()
            calls.append(operation)
        return invoke(operation, values)

    monkeypatch.setattr(api, "invoke", background)
    page = InboxPage(shelf.world.rules, MenuContext(UserSettings()), lambda: api)
    qtbot.addWidget(page)
    page.show()
    page.reload()
    qtbot.waitUntil(lambda: page.waiting.rowCount() == 1)
    page.waiting._button(0, 2).click()
    compare = page._page
    assert isinstance(compare, Compare)
    compare.picks.cards["new"].button.click()
    qtbot.waitUntil(compare.confirm.isEnabled, timeout=10000)
    compare.confirm.click()
    compare.confirm.click()
    qtbot.waitUntil(lambda: page.filed.rowCount() == 1, timeout=20000)
    assert not old.exists() and not song.exists() and page.waiting.rowCount() == 0
    assert calls.count(cases.OP + "execute") == 1


@pytest.mark.parametrize(
    "pages",
    [(theme, lang, "medium") for theme in ("light", "dark") for lang in ("en", "de")],
    indirect=True,
    ids=["light-en", "light-de", "dark-en", "dark-de"],
)
def test_answer_views(pages, request):
    from tests.ui.inbox_pages import Service

    from beatneat.automation.inbox_answer import _places
    from beatneat.ui import messages_inbox_run as m

    window = pages.window
    inbox = pages.inbox()
    sample = inbox._items[1]
    new = str(Path(sample["path"]).with_name("Northbound.flac"))
    target = str(Path(sample["library_path"]).with_suffix(".flac"))
    directory = os.environ.get("BEATNEAT_ANSWER_PICTURES")
    pair_pictures = os.environ.get("BEATNEAT_PAIR_PICTURES")

    class Answers(Service):
        refused = False

        def invoke(self, operation, params):
            if operation != cases.OP + "preview":
                return super().invoke(operation, params)
            if self.refused:
                return {"status": "blocked", "effects": m.ANSWER_LOCKED()}
            steps, hints = _places(params["keep"], Path(new), Path(old), target, old == target)
            texts = {
                "new": [m.ANSWER_OLD_TAGS(), m.ANSWER_OLD_ART(), m.ANSWER_CARRY()],
                "old": [m.ANSWER_CARRY()],
                "both": [],
            }
            details = "\n".join([*steps, *texts[params["keep"]], m.ANSWER_BACKUP()])
            return {
                "status": "ready",
                "effects": details,
                "confirmation_id": "one",
                "path_hints": hints,
            }

    for width, height in ((1440, 900), (1080, 800)):
        window.resize(width, height)
        for keep in ("new", "old", "both", "refused", "several", "same-name"):

            def picture(name, width=width):
                look.settle()
                if directory:
                    path = Path(directory) / f"{request.node.callspec.id}-{width}-{name}.png"
                    assert window.grab().save(str(path))
                if (
                    pair_pictures
                    and request.node.callspec.id == "light-en"
                    and width == 1440
                    and name in {"same-name", "several", "refused"}
                ):
                    assert window.grab().save(str(Path(pair_pictures) / f"{name}.png"))

            key = {"several": "both", "refused": "new", "same-name": "new"}.get(keep, keep)
            old = target if keep == "same-name" else sample["library_path"]
            row = dict(sample, path=new, library_path=old, compare_path=old, copies_waiting=4)
            if keep == "same-name":
                row["old"] = {**row["old"], "Format": "FLAC, lossless", "Size": "25.9 MB"}
            if keep == "several":
                row["copies"] = [old, str(Path(old).parent / "Second.mp3")]
            service = Answers()
            service.refused = keep == "refused"
            page = Compare(
                row,
                inbox._folder.choices,
                inbox.ctx,
                service=lambda service=service: service,
                always=lambda: None,
                proposal=lambda: None,
            )
            inbox.show_page(page)
            page.tags.setCurrentIndex(page.tags.findData("old"))
            pages.qtbot.waitUntil(lambda page=page: not page._reader.busy)
            if keep in {"new", "old", "both"}:
                picture("before-" + keep)
            page.picks.cards[key].button.click()
            pages.qtbot.waitUntil(lambda page=page: not page._preview.busy)
            assert page.confirm.isEnabled() == (keep != "refused")
            if keep == "several":
                assert not page.tags.isVisible()
            if keep == "refused":
                assert page.promise.words.said == page.detail.itemAt(0).widget().said
            if keep == "new":
                first = page.detail.itemAt(0).widget()
                second = page.detail.itemAt(1).widget()
                assert target in first.toolTip() and new in first.toolTip()
                assert old in second.toolTip()
                assert str(Path(new).parent) not in first.words.said
                assert Path(old).name in second.words.said
            if keep == "same-name":
                assert page.detail.itemAt(0).widget().toolTip() == old
                assert new in page.detail.itemAt(1).widget().toolTip()
            look.settle()
            scroll = page.view.verticalScrollBar()
            scroll.setValue(scroll.maximum())
            picture(keep)
            page.reject()


def test_wav_waiting_for_conversion(pages):
    from tests.ui.inbox_pages import INBOX

    from beatneat.ui import messages_inbox_run as m

    pages.window.resize(1440, 900)
    pages.service.songs = (
        dict(
            path=str(INBOX / "High Water.wav"),
            folder=str(INBOX),
            title="High Water",
            artist="The Alders",
            state="waits",
            reason="review",
            question="lossless_conversion",
            message=m.INBOX_RUN_CONVERT(),
        ),
        *pages.service.songs[1:],
    )
    inbox = pages.inbox()
    assert inbox._items[0]["message"] == "Convert this song to FLAC first."
    if directory := os.environ.get("BEATNEAT_PAIR_PICTURES"):
        assert pages.window.grab().save(str(Path(directory) / "wav.png"))
