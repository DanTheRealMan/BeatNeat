"""0.9.9: what the question and the result of Artist names say, beside what is really written.

A ticked artist is written or named with a reason; the question names every merge in Plex with its
songs and every album that Plex may split; and what Plex did not merge is said afterwards. The
library and Plex are synthetic."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QCheckBox, QStyleOptionViewItem
from tests.ui.test_v099i_artist_names import (
    _ALL,
    _BOTH,
    _SOL,
    _STATIC,
    _artist,
    _checked,
    _merging,
    _one_file,
    _panel,
    _saved_names,
    _Service,
)
from tests.ui.tool_pages import apply, idle, open_page, preview, row_of
from tests.unit.automation.test_v0746_artist_names import _library, write_mp3

from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.ui.artist_names_tool import ArtistNamesTool, Spelling, artist_of
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW

PLAIN, ACCENT = "Zoe Marl", "Zo\u00e9 Marl"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0,))


def _two_that_differ_by_an_accent(tmp_path: Path) -> tuple[Any, Path]:
    """The accented artist lists the plain one as its alias, and both have files to change."""

    service, library, _plex = _library(tmp_path)
    for index, name in enumerate([PLAIN] * 3 + [PLAIN.upper()] * 2 + [ACCENT] * 6):
        path = library / "Z" / f"{index}.mp3"
        write_mp3(path, title=f"T{index}", artist=name, album_artist=name, album="B")
    service.scan(roots=[library])
    return service, library / "Z"


def _tags(folder: Path) -> list[str]:
    return sorted(str(ID3(path)["TPE1"]) for path in folder.glob("*.mp3"))


@pytest.mark.parametrize("typed", [False, True])
def test_reverse_a_listed_accent_in_the_plan_and_on_disk(
    qtbot: Any, tmp_path: Path, typed: bool
) -> None:
    service, folder = _two_that_differ_by_an_accent(tmp_path)
    before = _tags(folder)
    key = "k:zoémarl"
    try:
        page, specs = _checked(qtbot, service)
        assert page.select_key(key)
        panel = _panel(page)
        if typed:
            page._ask_text = lambda *_: PLAIN
            panel._type()
        else:
            button = next(b for b in panel.spellings.buttons if b.spelling.name == PLAIN)
            assert button.isEnabled()
            button.click()
            qtbot.waitUntil(lambda: artist_of(page._rows_by_key[key]).used == PLAIN)
        chosen = artist_of(page._rows_by_key[key])
        assert chosen.used == PLAIN
        assert chosen.to_change() == 8
        assert _tags(folder) == before
        apply(qtbot, page, [key])
        assert specs[0].title == "Unify 8 files"
        assert _tags(folder) == [PLAIN] * 11
        page.undo_button.click()
        idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
        assert _tags(folder) == before
    finally:
        service.close()


def test_artist_undo_does_not_promise_an_unconditional_sync() -> None:
    from beatneat.ui.tool_model import ApplyOutcome

    question = ArtistNamesTool().undo_spec(ApplyOutcome("Done", "op", 4))
    assert "If Plex" in question.summary
    assert "again" not in question.summary


# Every ticked artist is written, or named with its reason -----


def test_a_ready_artist_that_another_one_lists_as_its_alias_is_written(
    qtbot: Any, tmp_path: Path
) -> None:
    service, folder = _two_that_differ_by_an_accent(tmp_path)
    try:
        page, specs = _checked(qtbot, service)
        plain = page._rows_by_key["k:zoemarl"]
        assert plain in page.checked_rows() and artist_of(plain).to_change() == 2
        apply(qtbot, page, ["k:zoemarl"])
        assert specs[0].title == "Unify 2 files" and specs[0].problems == ()
        assert _tags(folder) == [PLAIN] * 5 + [ACCENT] * 6
        assert "k:zoemarl" not in page._rows_by_key
    finally:
        service.close()


def test_when_both_are_ticked_the_question_says_which_name_the_files_take(
    qtbot: Any, tmp_path: Path
) -> None:
    service, folder = _two_that_differ_by_an_accent(tmp_path)
    try:
        page, specs = _checked(qtbot, service)
        apply(qtbot, page, ["k:zoemarl", "k:zo\u00e9marl"])
        assert specs[0].problems == (
            "You ticked both artists, so these files take the second name: Zoe Marl → Zoé Marl.",
        )
        assert _tags(folder) == [ACCENT] * 11
    finally:
        service.close()


def test_fewer_files_than_the_row_counts_are_said(qtbot: Any) -> None:
    page, specs = _checked(qtbot, _Service(_ALL))  # its plan holds one file of each artist
    apply(qtbot, page, [_STATIC["identity_id"], _BOTH["identity_id"]])
    assert specs[0].problems == (
        "Fewer files change than this check showed: Northbound Static (1 of 31), "
        "Cassia Bloom (1 of 7).",
    )


def test_files_that_have_their_own_line_are_not_said_twice(qtbot: Any) -> None:
    page, specs = _checked(qtbot, _Service([_STATIC], preview={"remaining_files": 30}))
    apply(qtbot, page)
    assert specs[0].problems == ("30 more files follow after the next check.",)


@pytest.mark.parametrize("refused", [0, 31])
def test_an_artist_of_whom_no_file_is_planned_is_never_said_to_agree(
    qtbot: Any, refused: int
) -> None:
    """Its files changed since the check, or can't be written now."""

    held = [{"path": f"M:/Music/{index}.mp3", "message": "In use."} for index in range(refused)]
    page, specs = _checked(qtbot, _Service([_STATIC], preview={"files": [], "refused": held}))
    page.apply_button.click()
    idle(qtbot, page, lambda: not page.message_label.isHidden())
    text = page.message_label.text()
    assert not specs and "already" not in text
    assert text == (
        "Nothing was written: 31 files can't be changed now. “Show every step” says why."
        if refused
        else "1 artist changed since this check and is left out. Check again to see it."
    )


# Plex: named before, and said afterwards -----


def test_the_question_counts_the_songs_that_a_merge_moves(qtbot: Any) -> None:
    bix, cam = _merging("Bix Moss"), _merging("Cam Reed")
    for item, songs in ((bix, 14), (cam, 1)):
        item["plex_artists"][1]["track_count"] = songs
    page, specs = _checked(qtbot, _Service([bix, cam]))
    apply(qtbot, page, [bix["identity_id"], cam["identity_id"]])
    assert (
        "Then Plex merges 2 duplicate artists with 15 songs. BeatNeat can't undo a Plex merge."
        in specs[0].summary
    )
    merges = [row for row in specs[0].rows if row.field == "Artist in Plex"]
    assert [(row.before, row.after) for row in merges] == [
        ("bix moss · 14 songs", "Bix Moss"),
        ("cam reed · 1 song", "Cam Reed"),
    ]
    assert specs[0].no_undo


def _review(page: Any) -> str:
    return str(page._view.shell.steps.facts[PAGE_REVIEW].text())


def _card(page: Any) -> str:
    return str(page._view.shell.outcome.tone)


def test_what_plex_will_not_merge_is_said_with_its_reason(qtbot: Any) -> None:
    left = [
        {
            "identity_id": "k:bixmoss",
            "canonical": "Bix Moss",
            "reason": "no_canonical_plex_artist",
            "message": "Nothing is merged in this run.",
        },
        {"title": "cam reed", "reason": "unreadable", "message": "Plex answered with an error."},
    ]
    preview = {"plex_artist_merges_planned": [], "plex_artist_merges_left_out": left}
    page, specs = _checked(qtbot, _Service([_merging("Bix Moss")], preview=preview))
    apply(qtbot, page, ["k:bixmoss"])
    assert specs[0].problems[-2:] == (
        "Not merged in Plex: “Bix Moss”. Plex has no artist with this spelling yet, so nothing "
        "joins it in this run. Check again afterwards.",
        "Not merged in Plex: “cam reed”. Plex answered with an error.",
    )
    assert not specs[0].no_undo and "Plex merges" not in specs[0].summary


@pytest.mark.parametrize("outcome", ["verified", "skipped"])
def test_a_merge_that_left_an_artist_apart_names_it_and_the_reason(
    qtbot: Any, outcome: str
) -> None:
    refused = [
        {"title": "BIX MOSS", "reason": "not_confirmed", "message": "x"},
        {"title": "bix moss", "reason": "changed_since_preview", "message": "x"},
        {"title": "Bix Moss", "reason": "distinct_agent_match", "message": "x"},
    ]
    merge = {"identity_id": "k:bixmoss", "outcome": outcome, "refused": refused}
    service = _Service([_merging("Bix Moss")], execute={"plex_artist_merges": [merge]})
    page, _specs = _checked(qtbot, service)
    apply(qtbot, page, ["k:bixmoss"])
    text = page.message_label.text()
    assert (
        "Not merged in Plex: “BIX MOSS”. It wasn't in the question you confirmed. Check again "
        "to merge it." in text
    )
    assert "“bix moss”. It changed in Plex after the question." in text
    assert "“Bix Moss”" not in text  # another act of the same name is no part of the merge
    assert page.rows[0].left_out  # not finished: it waits for the next check


def test_a_merge_that_plex_changed_before_it_began_says_so(qtbot: Any) -> None:
    merge = {"identity_id": "k:bixmoss", "canonical": "Bix Moss", "outcome": "changed"}
    service = _Service([_merging("Bix Moss")], execute={"plex_artist_merges": [merge]})
    page, _specs = _checked(qtbot, service)
    apply(qtbot, page, ["k:bixmoss"])
    assert (
        "Not merged in Plex: “Bix Moss”. It changed in Plex after the question. Check again to "
        "merge it." in page.message_label.text()
    )
    assert page.rows[0].left_out


_LEFT = {"rating_key": "7", "title": "bix moss", "message": "x"}


@pytest.mark.parametrize(
    ("merge", "said"),
    [
        (
            {"outcome": "changed", "refused": [_LEFT | {"reason": "changed_since_preview"}]},
            "It changed in Plex after the question. Check again to merge it.",
        ),
        (
            {"outcome": "changed", "refused": [_LEFT | {"reason": "kept_artist_changed"}]},
            "The artist that Plex keeps changed after the question. Check again to merge it.",
        ),
        (
            {
                "outcome": "failed",
                "refused": [_LEFT | {"reason": "unreadable", "message": "Busy."}],
            },
            "Busy.",
        ),
    ],
)
def test_a_merge_left_out_after_the_question_needs_attention_and_loses_its_tick(
    qtbot: Any, merge: dict[str, Any], said: str
) -> None:
    answer = {"status": "attention", "plex_artist_merges": [merge | {"identity_id": "k:bixmoss"}]}
    page, _specs = _checked(qtbot, _Service([_merging("Bix Moss")], execute=answer))
    apply(qtbot, page, ["k:bixmoss"])
    line = f"Not merged in Plex: “bix moss”. {said}"
    assert line in page.message_label.text() and _card(page) == "danger"
    # Its files are written, and still it is not done: no tick, the reason, and it counts as open.
    assert not page.checked_rows() and page.why_unticked("k:bixmoss") == line
    (row,) = page.rows
    assert row.unread and not row.selectable and page.left_open


def test_an_artist_that_plex_dropped_itself_is_done_and_named(qtbot: Any) -> None:
    gone = {"outcome": None, "reason": "already_gone", "refused": []}
    gone |= {"identity_id": "k:bixmoss", "already_gone": [{"rating_key": "7", "title": "bix moss"}]}
    service = _Service([_merging("Bix Moss")], execute={"plex_artist_merges": [gone]})
    page, _specs = _checked(qtbot, service)
    apply(qtbot, page, ["k:bixmoss"])
    assert not page.rows and _card(page) == "ok"
    assert "Plex no longer lists bix moss: nothing was left to merge" in "\n".join(
        page._applied.lines
    )


@pytest.mark.parametrize(
    "step",
    [
        {"plex_sync": {"status": "unavailable", "reason": "Plex is away."}},
        {"plex_sync": {"status": "failed", "reason": "Plex is away."}},
        {"plex_album_splits": {"status": "failed", "message": "Plex is away."}},
        {"plex_album_splits": {"status": "checked", "album_consolidation_unverified_count": 1}},
        {},
    ],
)
def test_a_run_that_needs_attention_never_reads_as_done(qtbot: Any, step: dict[str, Any]) -> None:
    service = _Service([_merging("Bix Moss")], execute={"status": "attention", **step})
    page, _specs = _checked(qtbot, service)
    apply(qtbot, page, ["k:bixmoss"])
    assert _card(page) == "danger"
    assert "Plex did not take over everything." in page.message_label.text()
    if "Plex is away." in str(step):
        assert "Plex is away." in "\n".join(page._applied.lines)


# Only Plex changes ------


def _only_plex(name: str) -> dict[str, Any]:
    """Its files use one spelling; Plex still lists it twice."""

    item = _merging(name)
    return item | {"classes": [], "spellings": item["spellings"][:1], "files_by_spelling": {}}


_MERGED = {
    "files": [],
    "file_count": 0,
    "rename_count": 0,
    "plex_artist_merges": [{"identity_id": "k:bixmoss", "outcome": "verified"}],
}


def test_an_artist_whose_files_are_done_can_still_be_merged(qtbot: Any) -> None:
    service = _Service([_only_plex("Bix Moss")], execute=_MERGED)
    page, specs = _checked(qtbot, service)
    (row,) = page.rows
    assert row.selectable and row.cells[1:] == ("0", "Plex · merges in Plex")
    assert not page.checked_rows() and not page.left_open  # it waits for the person's tick
    assert _review(page) == "1 found"
    assert page.adapter.why(row).text == (
        "Your files use this spelling. Plex still lists the artist more than once, so only Plex "
        "changes."
    )
    apply(qtbot, page, [row.key])
    (spec,) = specs
    assert spec.title == spec.button_label == "Merge 1 artist in Plex"
    assert spec.summary == (
        "No file is written, because your files already agree. Plex merges 1 duplicate artist with "
        "2 songs. BeatNeat can't undo a Plex merge."
    )
    assert [(line.field, line.before, line.after) for line in spec.rows] == [
        ("Artist in Plex", "bix moss · 2 songs", "Bix Moss")
    ]
    assert spec.no_undo and spec.required_acknowledgement and spec.unchanged[0] == "media files"
    assert page.message_label.text() == "Plex merged 1 artist. No file was written."
    assert _card(page) == "ok" and not page.rows
    assert page._applied.undo_operation_id is None


def test_a_run_that_only_merges_can_t_be_cancelled_and_never_speaks_of_written_files(
    qtbot: Any,
) -> None:
    """The write runs to its end: no Cancel is offered, and a request changes nothing. A Cancel
    added here must not bring the shared line "The files already written stay written"."""

    begun, asked = Event(), Event()

    class Slow(_Service):
        def execute_artist_name_unify(self, **kwargs: Any) -> dict[str, Any]:
            begun.set()
            assert asked.wait(20)
            return super().execute_artist_name_unify(**kwargs)

    page, _specs = _checked(qtbot, Slow([_only_plex("Bix Moss")], execute=_MERGED))
    preview(qtbot, page, ["k:bixmoss"])
    page.apply_button.click()
    qtbot.waitUntil(begun.is_set)
    offered = (page.job.can_cancel(), page.cancel_button.isVisibleTo(page))
    page._cancel_now()
    asked.set()
    idle(qtbot, page)
    assert offered == (False, False)
    assert page.message_label.text() == "Plex merged 1 artist. No file was written."


def test_files_and_a_merge_together_can_be_taken_back_only_in_part(qtbot: Any) -> None:
    items = [_merging("Bix Moss"), _only_plex("Cam Reed"), _one_file("Ada Fern")]
    page, specs = _checked(qtbot, _Service(items))
    kinds = {row.key: page.adapter.undo_kind(row) for row in page.rows}
    assert kinds == {"k:bixmoss": "some_undo", "k:camreed": "no_undo", "k:adafern": ""}
    # Only the one that Undo takes back whole starts ticked.
    assert [row.key for row in page.checked_rows()] == ["k:adafern"]
    assert page._view is not None and "some_undo" in page._view.shell.header.touches.touches
    apply(qtbot, page, ["k:bixmoss"])
    (spec,) = specs
    assert spec.no_undo
    assert spec.reversibility == ("Undo puts your files back. BeatNeat can't undo a merge in Plex.")


def test_when_the_only_merge_is_left_out_nothing_is_called_done(qtbot: Any) -> None:
    left = _LEFT | {"reason": "changed_since_preview"}
    merge = {"identity_id": "k:bixmoss", "outcome": "changed", "refused": [left]}
    answer = _MERGED | {"status": "attention", "plex_artist_merges": [merge]}
    page, _specs = _checked(qtbot, _Service([_only_plex("Bix Moss")], execute=answer))
    apply(qtbot, page, ["k:bixmoss"])
    said = page.message_label.text()
    assert said.startswith("Plex merged 0 artists. No file was written.")
    assert "Not merged in Plex: “bix moss”. It changed in Plex after the question." in said
    assert _card(page) == "danger" and page._applied.undo_operation_id is None
    (row,) = page.rows
    assert row.unread and not row.selectable and page.left_open


def test_without_the_merge_in_plex_such_an_artist_says_what_to_turn_on(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service([_only_plex("Bix Moss")]))
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
    (row,) = page.rows
    assert not row.selectable and row.left_out == "Files already agree"
    assert "Turn on “Merge the artists in Plex too”" in page.adapter.why(row).text


def test_a_merge_that_can_t_be_planned_says_why_instead_of_nothing_to_do(qtbot: Any) -> None:
    why = {"identity_id": "k:bixmoss", "canonical": "Bix Moss", "reason": "unreadable"}
    left = {"plex_artist_merges_left_out": [why | {"message": "Plex is busy."}]}
    service = _Service([_only_plex("Bix Moss")], preview={"plex_artist_merges_planned": [], **left})
    page, specs = _checked(qtbot, service)
    apply(qtbot, page, ["k:bixmoss"])
    assert not specs and not service.called("execute")
    assert "Not merged in Plex: “Bix Moss”. Plex is busy." in page.message_label.text()


def test_a_merge_that_was_held_back_is_done_after_the_next_check(
    qtbot: Any, tmp_path: Path
) -> None:
    """The first run writes the files and leaves the merge out, because Plex changed while the
    question was open. The next one merges, and writes no file."""

    service, library, plex = _library(tmp_path, plex_enabled=True)
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}
    first = iter([True])

    def confirm(_spec: Any) -> bool:
        if next(first, False):
            plex.track("99", "902", "/music/AC/AC_DC - Thunderstruck.mp3")
        return True

    try:
        page, specs = _checked(qtbot, service, confirm=confirm)
        key = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        apply(qtbot, page, [key])
        assert "272586" in plex.artists and page._rows_by_key[key].left_out
        # Plex has read the renamed files, and the other song is gone again.
        del plex.tracks["99"]
        for number, path in enumerate(sorted((library / "AC").glob("*.mp3")), start=2):
            if f"{number}" in plex.tracks and plex.tracks[f"{number}"]["album"] == "902":
                plex.track(f"{number}", "902", f"/music/AC/{path.name}")
        page.audit_button.click()
        idle(qtbot, page, lambda: not page._rows_by_key[key].left_out)
        assert page._rows_by_key[key].selectable
        before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
        apply(qtbot, page, [key])
        assert specs[-1].title == "Merge 1 artist in Plex" and len(specs) == 2
        assert {row.field for row in specs[-1].rows} == {"Artist in Plex"}
        assert "272586" not in plex.artists and "31967" in plex.artists
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
        assert page.message_label.text() == "Plex merged 1 artist. No file was written."
        assert key not in page._rows_by_key
    finally:
        service.close()


def test_an_artist_that_gets_a_song_while_the_question_is_open_is_left_out(
    qtbot: Any, tmp_path: Path
) -> None:
    service, _library_folder, plex = _library(tmp_path, plex_enabled=True)
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}

    def confirm(_spec: Any) -> bool:
        plex.album("990", "272586", "Bootleg")
        plex.track("99", "990", "/music/AC/AC_DC - Bootleg.mp3")
        return True

    try:
        page, _specs = _checked(qtbot, service, confirm=confirm)
        key = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        apply(qtbot, page, [key])
        assert "272586" in plex.artists and _card(page) == "danger"
        why = "It changed in Plex after the question. Check again to merge it."
        assert why in page.message_label.text() and why in page.why_unticked(key)
        assert key not in {row.key for row in page.checked_rows()}
    finally:
        service.close()


def test_an_artist_that_plex_gets_while_the_question_is_open_is_not_merged(
    qtbot: Any, tmp_path: Path
) -> None:
    service, _library_folder, plex = _library(tmp_path, plex_enabled=True)
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}

    def confirm(_spec: Any) -> bool:
        plex.artist("300001", "Ac/Dc")
        plex.album("990", "300001", "Bootleg")
        plex.track("99", "990", "/music/AC/AC_DC - Thunderstruck.mp3")
        return True

    try:
        page, specs = _checked(qtbot, service, confirm=confirm)
        key = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        apply(qtbot, page, [key])
        named = [row.before for row in specs[0].rows if row.field == "Artist in Plex"]
        assert named == ["AC\u2044DC · 2 songs"]
        assert "272586" not in plex.artists and "300001" in plex.artists
        assert "“Ac/Dc”. It wasn't in the question you confirmed." in page.message_label.text()
        assert page._rows_by_key[key].left_out
    finally:
        service.close()


def test_albums_that_plex_may_split_are_named_and_have_no_undo(qtbot: Any, tmp_path: Path) -> None:
    service, _library_folder, _plex = _library(tmp_path, plex_enabled=True)
    try:
        page, specs = _checked(qtbot, service, confirm=lambda _spec: False)
        _panel(page).pick("k:eagles", "The Eagles")
        page.set_checked(["k:eagles"])
        apply(qtbot, page)
        albums = [row for row in specs[0].rows if row.field == "Album in Plex"]
        # Only the album whose file changes: the other one has the name already.
        assert [row.before for row in albums] == ["“Hotel California”, if Plex splits it"]
        assert {row.after for row in albums} == {"Its new parts are joined again (no Undo)"}
        assert "BeatNeat then joins its new parts again, which has no Undo." in specs[0].summary
        assert "can't undo a merge in Plex" in specs[0].reversibility
    finally:
        service.close()


# The person's own choice, and the reasons on the chips -----


def test_a_pick_wins_over_the_preferred_spellings_of_the_settings(
    qtbot: Any, tmp_path: Path
) -> None:
    service, library, _plex = _library(tmp_path)
    settings = service._settings().model_copy(
        update={"artist_name_preferred_spellings": "Eagles = The Eagles"}
    )
    service._settings = lambda: settings
    try:
        page, specs = _checked(qtbot, service)
        assert artist_of(page._rows_by_key["k:eagles"]).used == "The Eagles"
        _panel(page).pick("k:eagles", "Eagles")
        apply(qtbot, page, ["k:eagles"])
        assert len(specs) == 1 and "Unified" in page.message_label.text()
        names = {str(ID3(path)["TPE2"]) for path in library.rglob("*.mp3") if "Eagles" in str(path)}
        assert names == {"Eagles"} and "Eagles" in _saved_names(service)
        page.audit_button.click()
        idle(qtbot, page)
        assert "k:eagles" not in {row.key for row in page.checked_rows()}
    finally:
        service.close()


def test_a_chip_that_cannot_be_used_says_why() -> None:
    slash = Spelling("AC\u2044DC", 2, usable=False, artist="AC/DC")
    assert slash.tip().endswith("Has stand-in characters, so it can't be used.")
    other = Spelling("98 Degrees", 2, usable=False, artist="98\u00b0")
    assert other.tip().endswith("Another name of 98°, not a spelling of it, so it can't be used.")
    apart = Spelling("HARBOR", 2, usable=False, artist="Harbor", waits="separate")
    assert apart.tip().endswith("Different artists")


def test_a_click_on_the_spelling_in_use_answers_no_question(qtbot: Any) -> None:
    """The question of the row is answered by its tick, or by another spelling."""

    page, _specs = _checked(qtbot, _Service(_ALL))
    sol, static = _SOL["identity_id"], _STATIC["identity_id"]
    page.set_checked([])
    _panel(page).pick(sol, "Sol Rios")
    assert not page.checked_rows()
    # Where nothing is asked, the click still ticks the row.
    _panel(page).pick(static, "Northbound Static")
    assert [row.key for row in page.checked_rows()] == [static]


# Undo is promised only when the originals are kept -----


def test_the_page_promises_no_undo_with_the_history_only_setting(
    qtbot: Any, tmp_path: Path
) -> None:
    service, _library_folder, _plex = _library(tmp_path)
    settings = {"backup_strategy": "database_history"}
    try:
        service.update_settings(settings)
        page, _specs = open_page(qtbot, service, ArtistNamesTool())
        view = page._view

        def promised() -> tuple[str, str]:
            return view.shell.header.touches.touches[-1], view.shell.steps.facts[PAGE_DONE].text()

        # Before the first check already, and after it.
        qtbot.waitUntil(lambda: promised() == ("no_undo", "No Undo"), timeout=10_000)
        service.update_settings({"backup_strategy": "full_file"})
        page.audit_button.click()
        idle(qtbot, page, lambda: page._audit_summary is not None)
        qtbot.waitUntil(lambda: promised()[0] in {"undo", "some_undo"}, timeout=10_000)
        assert promised()[1] != "No Undo"
    finally:
        service.close()


# A long list -----


def test_a_long_list_makes_each_message_once(qtbot: Any) -> None:
    """The screen reader's texts took half the time of filling 10,000 artists."""

    items = [_artist({f"Act {index}": 9, f"act {index}": 1}) for index in range(300)]
    page, _specs = _checked(qtbot, _Service(items))
    idle(qtbot, page, lambda: not page.filling)
    assert len(_panel(page)._forms) == 4  # 9 files, 1 file, "is used", 1 file changes
    for index in (7, 200):
        row = row_of(page, items[index]["identity_id"])
        spoken = [
            page.table.item(row, column).data(Qt.ItemDataRole.AccessibleTextRole)
            for column in (1, 2)
        ]
        assert spoken == [f"Act {index} · 9 files; act {index} · 1 file is used", "1 file changes"]


def test_a_tip_beside_the_chips_lists_every_spelling(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = ["Ada Vale", "ADA VALE", "ada vale", "Ada vale", "ada Vale", "ADA Vale"]
    page, _specs = _checked(
        qtbot, _Service([_artist({name: 9 - i for i, name in enumerate(names)})])
    )
    shown: list[str] = []
    monkeypatch.setattr(
        "beatneat.ui.artist_names_panel.QToolTip.showText",
        lambda _at, text, _view: shown.append(text),
    )
    view, index = page.table, page.table.model().index(0, 1)
    option = QStyleOptionViewItem()
    option.rect, option.font = view.visualRect(index), view.font()
    corner = option.rect.topLeft()
    event = QHelpEvent(QEvent.Type.ToolTip, corner, view.viewport().mapToGlobal(corner))
    assert _panel(page).delegate.helpEvent(event, view, option, index)
    assert shown[0].splitlines() == [f"{name} · {9 - i} files" for i, name in enumerate(names)]


def test_the_numbers_still_sort_as_numbers(qtbot: Any) -> None:
    items = [_artist({f"Act {count}": 500, f"act {count}": count}) for count in (9, 100, 20)]
    page, _specs = _checked(qtbot, _Service(items))
    page.table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
    assert [page.table.item(row, 2).text() for row in range(3)] == ["9", "20", "100"]
