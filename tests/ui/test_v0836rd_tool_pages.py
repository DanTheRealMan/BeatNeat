"""0.8.36 part RD, stage 1: Artist names, Release IDs and Credits on the
five-step tool page with every option their retired windows had.

Each window's functions, now on the page: the filters (an audit reads them, or a live one narrows
the list), Load more, the options ("Include review variants", "Sync Plex and merge artists",
"Include unverified files"), a typed spelling, the More actions (Remove my choice, Show my
choices, Show the journal), the Selected row tab (the row in full), the Results tab (what a write
did file by file), Undo, and the Library entries that fill the filters from the selection. The
artist-name and release-ID flows run against the synthetic libraries of the automation tests; the
credits flow against the recorded fake service of the credits window's tests. Nothing touches a
real file.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPushButton
from tests.ui.test_v0755_credits_dialog import (
    LATER,
    LOST,
    LOST_TOO,
    UNDO_ID,
    FakeCreditsService,
)
from tests.unit.automation.test_v0746_artist_names import BTO, _library
from tests.unit.automation.test_v0748_artist_unify_isolation import (
    LOOKALIKE,
    POISON,
    _acdc,
    _add_acdc,
    _failing_writes,
)
from tests.unit.automation.test_v0750_release_identity import (
    RELEASE,
    _picard_seed,
    _written_library,
)

from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import ArtistNamesTool, CreditsTool, ReleaseIdsTool
from beatneat.ui.tool_details import (
    canonical_choices,
    identity_details_text,
    release_changes_text,
    release_file_details_text,
)
from beatneat.ui.tool_run import STEP_PREVIEW, ToolRow, ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

__all__ = ["_picard_seed"]  # the autouse fixture that tags every seeded release file like Picard

_WAIT = 30_000


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0,))


def _page(
    qtbot: Any,
    service: Any,
    adapter: Any,
    *,
    confirm: Callable[[Any, WriteConfirmationSpec], bool] | None = None,
    typed: str | None = None,
) -> tuple[ToolRunPage, list[WriteConfirmationSpec]]:
    specs: list[WriteConfirmationSpec] = []

    def confirmed(_parent: Any, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return True if confirm is None else confirm(_parent, spec)

    page = ToolRunPage(
        lambda: service,
        confirm=confirmed,
        ask=lambda *_args: True,
        ask_text=lambda *_args: typed,
    )
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(adapter, last_audit=None)
    return page, specs


def _idle(qtbot: Any, page: ToolRunPage, check: Callable[[], bool] = lambda: True) -> None:
    qtbot.waitUntil(lambda: not page.busy and check(), timeout=_WAIT)


def _named(page: ToolRunPage, name: str) -> ToolRow:
    return next(row for row in page.rows if dict(row.payload or {}).get("name") == name)


def _log(page: ToolRunPage) -> str:
    return page.log.toPlainText()


def _write(qtbot: Any, page: ToolRunPage, keys: list[str]) -> None:
    """Check exactly ``keys``, preview, then Apply… (the confirmation is the test's)."""

    page.set_checked(keys)
    page.preview_button.click()
    _idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW
    page.apply_button.click()


# -- Artist names -------------------------------------------------------------------------------


def test_artist_names_page_has_every_option_of_the_retired_window(
    qtbot: Any, tmp_path: Path
) -> None:
    service, library, plex = _library(tmp_path, plex_enabled=True)
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}  # type: ignore[method-assign,assignment,misc]
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}  # type: ignore[method-assign,assignment,misc]
    page, specs = _page(qtbot, service, ArtistNamesTool(), typed="The Kingsmen")
    # The window's filters and options, on the page; no window of its own.
    assert not page.full_tool_button.isVisibleTo(page)
    assert isinstance(page.findChild(QLineEdit, "toolRunFilter_query"), QLineEdit)
    classes = page.findChild(QComboBox, "toolRunFilter_artist_class")
    # 0.9.8 added "Written in another alphabet".
    assert isinstance(classes, QComboBox) and classes.count() == 7
    assert not page.option("include_review") and page.option("plex")
    assert page.more_button.isVisibleTo(page) and page.choose_button.isVisibleTo(page)
    # Before the audit the empty results explain it and the footer offers the action.
    assert page.empty_state.showing()
    assert page.audit_button.isVisibleTo(page)
    assert page.audit_button.property("kind") == "primary"

    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 5)
    assert not page.empty_state.showing()
    assert "artists to look at" in _log(page)
    kingsmen = _named(page, "Kingsmen")
    assert "Needs a decision" in kingsmen.why
    assert page.select_key(kingsmen.key)
    assert "plex:248507" in page.details.toPlainText()
    assert "The Kingsmen" in kingsmen.choices

    # A typed spelling (Use another value… > Type another spelling…) is a decision.
    page.choose_typed()
    _idle(qtbot, page, lambda: "Saved" in page.message_label.text())
    _idle(qtbot, page)
    chosen = _named(page, "The Kingsmen")
    assert chosen.why.startswith("Your choice")
    # More > Show my choices lists it; More > Remove my choice applies to that row only.
    page.run_action("choices")
    _idle(qtbot, page, lambda: "'The Kingsmen'" in _log(page))
    assert page.select_key(chosen.key)
    page._refresh_more_menu()
    remove = next(
        a for a in page.more_menu.actions() if a.objectName() == "toolRunAction_remove_choice"
    )
    assert remove.isEnabled()
    page.run_action("remove_choice")
    _idle(qtbot, page, lambda: "Removed your choice" in page.message_label.text())
    _idle(qtbot, page)
    removed = next(row for row in page.rows if row.key == chosen.key)
    assert not removed.why.startswith("Your choice") and "Needs a decision" in removed.why
    page.choose(_named(page, "Kingsmen"), "The Kingsmen")
    _idle(qtbot, page, lambda: "Saved" in page.message_label.text())
    _idle(qtbot, page)

    acdc = _named(page, "AC/DC")
    assert page.select_key(acdc.key)
    assert "look-alike stand-in" in page.details.toPlainText()
    _write(qtbot, page, [acdc.key])
    _idle(qtbot, page, lambda: page.undo_button.isVisible())
    assert specs and specs[0].title == "Unify 2 files"
    assert any("Synchronize Plex" in step for step in specs[0].steps)
    log = _log(page)
    assert "renamed:" in log and "AC_DC - Back in Black.mp3" in log
    assert "Plex artist 272586 merged into 31967" in log
    assert (library / "AC/AC_DC - Hells Bells.mp3").exists()
    assert "272586" not in plex.artists
    assert page.lower_tabs.currentWidget() is page.log

    page.undo_button.click()
    _idle(qtbot, page, lambda: "Undo restored 2 files" in page.message_label.text())
    _idle(qtbot, page)
    assert "Undo restored 2 files" in _log(page)
    assert (library / "AC/AC\u2044DC - Hells Bells.mp3").exists()

    page.run_action("journal")
    _idle(qtbot, page, lambda: "journal" in _log(page))
    journal = _log(page)
    assert "unify_undo" in journal and "plex_artist_merge" in journal and "override" in journal
    service.close()


def test_artist_names_filters_options_and_load_more_reach_the_service(qtbot: Any) -> None:
    calls: list[dict[str, Any]] = []

    def item(index: int) -> dict[str, Any]:
        return {
            "identity_id": f"k:{index}",
            "name": f"Act {index}",
            "canonical": f"Act {index}",
            "canonical_source": "majority",
            "status": "ok",
            "classes": ["auto"],
            "spellings": [{"value": f"Act {index}"}, {"value": f"act {index}"}],
            "files_to_change": 1,
        }

    class Service:
        def audit_artist_names(self, **kwargs: Any) -> dict[str, Any]:
            calls.append({"call": "audit", **kwargs})
            first = kwargs["offset"] == 0
            return {
                "items": [item(0), item(1)] if first else [item(2)],
                "summary": {"reportable_identities": 3, "class_identity_counts": {"auto": 3}},
                "sources": {"plex": {"status": "error", "message": "Plex is offline."}},
                "total": 3,
                "next_offset": 2 if first else None,
            }

        def preview_artist_name_unify(self, **kwargs: Any) -> dict[str, Any]:
            calls.append({"call": "preview", **kwargs})
            return {"files": [], "refused": [], "skipped_count": 0}

    page, _specs = _page(qtbot, Service(), ArtistNamesTool())
    page.set_filter_values({"query": "Act", "artist_class": "auto"})
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 2)
    audit = calls[0]
    assert audit["query"] == "Act" and audit["classes"] == ["auto"]
    assert audit["offset"] == 0 and audit["limit"] == 200 and audit["refresh"] is True
    assert "Plex could not be read: Plex is offline." in _log(page)
    assert page.load_more_button.isVisible() and "Read more results" in page.note_label.text()
    page.load_more_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 3)
    assert calls[-1]["offset"] == 2 and calls[-1]["refresh"] is False
    assert not page.load_more_button.isVisible()

    # Both options reach the preview: review variants included, Plex left alone.
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
    page.findChild(QCheckBox, "toolRunOption_include_review").setChecked(True)
    page.preview_button.click()
    _idle(qtbot, page, lambda: any(call["call"] == "preview" for call in calls))
    preview = next(call for call in calls if call["call"] == "preview")
    assert preview["classes"] == ["auto", "featured", "review"]
    assert preview["synchronize_plex"] is False and preview["merge_plex_artists"] is False


def test_a_declined_unification_writes_nothing(qtbot: Any, tmp_path: Path) -> None:
    service, library, plex = _library(tmp_path)
    page, _specs = _page(qtbot, service, ArtistNamesTool(), confirm=lambda *_args: False)
    before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) > 0)
    page.preview_button.click()
    _idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW
    page.apply_button.click()
    _idle(qtbot, page, lambda: "cancelled" in page.message_label.text())
    assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
    assert plex.writes() == []
    service.close()


def test_a_partial_unification_names_the_failed_file_and_can_be_undone(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    _add_acdc(service, library, (POISON,))
    poison = _acdc(library, POISON)
    original = poison.read_bytes()
    page, _specs = _page(qtbot, service, ArtistNamesTool())
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) > 0)
    acdc = _named(page, "AC/DC")
    with _failing_writes(monkeypatch, {POISON}):
        _write(qtbot, page, [acdc.key])
        _idle(qtbot, page, lambda: page.undo_button.isVisible())
    _idle(qtbot, page)
    log = _log(page)
    # 0.9.8: the status in words (it said "status partial").
    assert "partly done · 1 failed" in log and "status partial" not in log
    assert f"failed, left unchanged: {poison}" in log
    assert "not a verified MPEG Layer III stream" in log
    assert poison.read_bytes() == original
    assert (library / "AC" / "AC_DC - Back in Black.mp3").exists()
    assert LOOKALIKE in poison.name
    service.close()


def test_texts_explain_an_identity() -> None:
    item = {
        "identity_id": "k:bachmanturneroverdrive",
        "name": BTO,
        "canonical": BTO,
        "canonical_source": "user_override",
        "status": "ok",
        "alternatives": {"plex": BTO, "majority": "Bachman Turner Overdrive"},
        "spellings": [
            {"value": BTO, "artist_files": 26, "album_artist_files": 26, "canonical": True},
            {
                "value": "Bachman Turner Overdrive",
                "artist_files": 4,
                "album_artist_files": 4,
                "lookalike": False,
            },
            {"value": "B\u2024T\u2024O\u2024", "artist_files": 2, "lookalike": True},
        ],
        "variants": [
            {
                "class": "auto",
                "field": "artist",
                "value": "Bachman Turner Overdrive",
                "files": 4,
                "target": BTO,
                "kinds": ["punctuation"],
            }
        ],
        "plex_artists": [
            {"rating_key": "35856", "title": BTO, "role": "canonical", "guid": "plex://artist/x"}
        ],
    }
    text = identity_details_text(item)
    assert "chosen by: Your choice" in text and "Auto (spelling only)" in text
    assert "punctuation" in text and "(4 files)" in text
    # 0.9.8: plain words, no internal ids, keys or quotes.
    for internal in ("35856", "plex://", "k:", "'", "status:", "proof:"):
        assert internal not in text
    assert canonical_choices(item) == [BTO, "Bachman Turner Overdrive"]


# -- Release IDs --------------------------------------------------------------------------------


def test_release_ids_page_audits_previews_repairs_and_undoes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _seeded, files = _written_library(tmp_path, monkeypatch, "page")
    original = files["set"].read_bytes()
    try:
        page, specs = _page(qtbot, service, ReleaseIdsTool())
        assert not page.full_tool_button.isVisibleTo(page)
        page.audit_button.click()
        _idle(qtbot, page, lambda: len(page.rows) == 3)
        assert "1 to write the chosen release" in _log(page)
        chosen = next(row for row in page.rows if row.why.startswith("Write the chosen release"))
        assert "another album uses this release" in chosen.why
        assert page.select_key(chosen.key)
        details = page.details.toPlainText()
        assert RELEASE in details and "After the repair:" in details
        unverified = [row for row in page.rows if row.needs_choice]
        assert unverified and not any(row.selectable for row in unverified)

        repairable = [row.key for row in page.rows if row.selectable]
        _write(qtbot, page, repairable)
        _idle(qtbot, page, lambda: page.undo_button.isVisible())
        assert specs[0].title == "Repair 2 files"
        assert "Repaired 2 files" in page.message_label.text()
        identifiers = read_musicbrainz_identifiers(files["set"])
        assert identifiers is not None and identifiers.album_id == (RELEASE,)
        assert "Repaired 2 files" in _log(page)

        page.undo_button.click()
        _idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
        _idle(qtbot, page)
        assert "Undo restored 2 files" in page.message_label.text()
        assert files["set"].read_bytes() == original
    finally:
        service.close()


def test_release_ids_filters_and_unverified_option_reach_the_service(qtbot: Any) -> None:
    calls: list[dict[str, Any]] = []

    def item(path: str, status: str) -> dict[str, Any]:
        return {"path": path, "album": "Album", "status": status, "planned": None}

    class Service:
        def audit_release_ids(self, **kwargs: Any) -> dict[str, Any]:
            calls.append({"call": "audit", **kwargs})
            return {
                "items": [item("M:/A/1.mp3", "set_release"), item("M:/A/2.mp3", "unverified")],
                "offset": 0,
                "scanned": 2,
                "limit": 200,
                "written_files_total": 2,
                "next_offset": None,
                "summary": {"by_status": {"set_release": 1, "unverified": 1}},
            }

        def preview_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
            calls.append({"call": "preview", **kwargs})
            return {"files": [], "refused": [], "skipped_count": 0}

    page, _specs = _page(qtbot, Service(), ReleaseIdsTool())
    page.set_filter_values({"folder": "M:/A", "statuses": ("set_release",)})
    page.findChild(QLineEdit, "toolRunFilter_folder").returnPressed.emit()  # Enter audits
    _idle(qtbot, page, lambda: len(page.rows) == 2)
    assert calls[0]["folder"] == Path("M:/A") and calls[0]["offset"] == 0
    unverified = next(row for row in page.rows if row.needs_choice)
    assert not unverified.selectable
    page.findChild(QCheckBox, "toolRunOption_include_unverified").setChecked(True)
    assert next(row for row in page.rows if row.key == unverified.key).selectable
    page.set_checked([row.key for row in page.rows])
    page.preview_button.click()
    _idle(qtbot, page, lambda: any(call["call"] == "preview" for call in calls))
    preview = next(call for call in calls if call["call"] == "preview")
    assert preview["include_unverified"] is True and len(preview["paths"]) == 2


def test_an_option_changed_after_the_preview_turns_apply_off(qtbot: Any) -> None:
    class Service:
        def audit_release_ids(self, **_kwargs: Any) -> dict[str, Any]:
            return {
                "items": [{"path": "M:/A/1.mp3", "album": "Album", "status": "set_release"}],
                "offset": 0,
                "scanned": 1,
                "limit": 200,
                "written_files_total": 1,
            }

        def preview_release_id_repair(self, **kwargs: Any) -> dict[str, Any]:
            path = str(kwargs["paths"][0])
            return {
                "confirmation_id": "c" * 64,
                "files": [{"path": path, "changes": [{"field": "album_id", "after": "x"}]}],
                "refused": [],
            }

    page, _specs = _page(qtbot, Service(), ReleaseIdsTool())
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 1)
    page.preview_button.click()
    _idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW
    assert page.apply_button.isEnabled()
    page.findChild(QCheckBox, "toolRunOption_include_unverified").setChecked(True)
    assert not page.apply_button.isEnabled()
    assert "the options changed: preview again" in page.selection_label.text()


def test_release_texts_explain_a_file() -> None:
    item = {
        "path": "M:/Music/Song.mp3",
        "album": "Universal Mother",
        "album_artist": "Sinéad O'Connor",
        "status": "set_release",
        "reason": "The write chose a MusicBrainz release.",
        "write": {"operation_id": "a" * 32, "decision_provider": "musicbrainz-deep-research"},
        "release_context": {"release_id": RELEASE, "release_group_id": None, "recording_id": None},
        "release_group_conflict": True,
        "conflict_group": "cc0dbeca-5555-4666-8777-888888888888",
        "current": {"album_id": ["cc0dbeca-5555-4666-8777-888888888888"]},
        "planned": {
            "changes": [
                {"field": "album_id", "action": "set"},
                {"field": "barcode", "action": "remove"},
            ],
            "written": {"album_id": [RELEASE]},
        },
    }
    assert release_changes_text(item) == "set album_id; remove barcode"
    text = release_file_details_text(item)
    assert "Universal Mother" in text and RELEASE in text and "another release group" in text
    assert release_changes_text({"planned": None}) == "none"


# -- Credits ------------------------------------------------------------------------------------


def test_credits_page_audits_pages_narrows_repairs_and_undoes(qtbot: Any) -> None:
    service = FakeCreditsService()
    page, specs = _page(qtbot, service, CreditsTool())
    assert not page.full_tool_button.isVisibleTo(page)
    statuses = page.findChild(QComboBox, "toolRunFilter_statuses")
    assert isinstance(statuses, QComboBox) and statuses.currentText() == "Credits lost"
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 3)
    name, audit = service.calls[0]
    assert name == "audit" and audit["statuses"] == ["lost"] and audit["offset"] == 0
    log = _log(page)
    assert "2 with credits lost (2 repairable)" in log and "1 unverifiable" in log
    assert "joined frame not representable 2" in log
    lost = next(row for row in page.rows if row.key == LOST)
    assert lost.cells[2] == "Retained backup"
    assert lost.cells[3] == "joined frame not representable"
    unverifiable = next(row for row in page.rows if not row.selectable)
    assert unverifiable.cells[2] == "none"
    assert unverifiable.cells[3] == "joined credit without evidence"
    assert page.select_key(LOST)
    details = page.details.toPlainText()
    assert "Planned changes:" in details and 'after:  "Ann", "Bob"' in details

    # Load more reads the next page of written files.
    assert page.load_more_button.isVisible()
    page.load_more_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 4)
    assert service.calls[-1][1]["offset"] == 200
    assert not page.load_more_button.isVisible()

    # The folder narrows the listed files at once; a preview names only the listed ones.
    folder = page.findChild(QLineEdit, "toolRunFilter_folder")
    folder.setText("c:\\music\\a")
    assert page.table.rowCount() == 2 and "2 shown" in page.selection_label.text()
    page.preview_button.click()
    _idle(qtbot, page, lambda: page.message_label.isVisible())
    preview = [arguments for call, arguments in service.calls if call == "preview"][-1]
    assert [Path(path) for path in preview["paths"]] == [Path(LOST)]
    folder.setText("c:\\music\\nowhere")
    assert page.table.rowCount() == 0 and page.empty_state.showing()
    assert page.empty_state.state.action.text() == "Clear the filter"
    page.empty_state.state.action.click()
    assert page.table.rowCount() == 4

    page.preview_button.click()
    _idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW
    page.apply_button.click()
    _idle(qtbot, page, lambda: page.undo_button.isVisible())
    assert specs[0].title == "Repair 2 files"
    assert any("not writable staging (predicted, TSRC)" in line for line in specs[0].problems)
    assert "Wrote the credits of 1 file." in page.message_label.text()
    log = _log(page)
    assert f"failed: {LATER} · write failed" in log
    assert "isolated failure (round 1)" in log
    assert f"refused: {LOST_TOO} · not writable staging (predicted)" in log

    page.undo_button.click()
    _idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
    _idle(qtbot, page)
    assert ("undo", {"operation_id": UNDO_ID}) in service.calls
    assert f"restored: {LOST}" in _log(page)


def test_credits_status_filter_and_undo_not_available(qtbot: Any) -> None:
    service = FakeCreditsService(undo_available=False)
    page, _specs = _page(qtbot, service, CreditsTool())
    statuses = page.findChild(QComboBox, "toolRunFilter_statuses")
    statuses.setCurrentIndex(statuses.findText("Needs attention"))
    page.audit_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 3)
    assert service.calls[0][1]["statuses"] is None
    page.preview_button.click()
    _idle(qtbot, page, page.apply_button.isEnabled)
    assert page.current_step() == STEP_PREVIEW
    page.apply_button.click()
    _idle(qtbot, page, lambda: "Wrote the credits" in page.message_label.text())
    _idle(qtbot, page)
    assert not page.undo_button.isVisible()
    assert "Undo is not available. Database history only" in _log(page)


def test_an_audit_with_nothing_to_list_says_so(qtbot: Any) -> None:
    class Service:
        def audit_release_ids(self, **_kwargs: Any) -> dict[str, Any]:
            return {"items": [], "offset": 0, "scanned": 5, "limit": 200, "written_files_total": 5}

    page, _specs = _page(qtbot, Service(), ReleaseIdsTool())
    page.audit_button.click()
    _idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.empty_state.showing()
    assert page.empty_state.state.message() == "Nothing to repair. 5 of 5 written files read."
    assert page.empty_state.state.action.isHidden()


# -- The Library's entries ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("button", "key"),
    [
        ("artistNamesButton", "artist_names"),
        ("releaseIdsButton", "release_ids"),
        ("creditsButton", "credits"),
    ],
)
def test_library_opens_each_tool_on_its_page_without_a_window(
    qtbot: Any, tmp_path: Path, button: str, key: str
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    found = window.findChild(QPushButton, button)
    assert found is not None and found.accessibleName()
    found.click()
    assert window.navigation.currentRow() == Workspace.TOOLS
    page = window.tools_workspace.run_page
    assert page.adapter is not None and page.adapter.key == key
    assert not page.full_tool_button.isVisibleTo(page)
    assert page.filters_row.isVisibleTo(page)
    window.close()


def test_library_selection_fills_the_artist_and_folder_filters(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    record = SimpleNamespace(
        album_artist="The Kingsmen; Others", artist="Kingsmen", path=Path("M:/Music/K/a.mp3")
    )
    monkeypatch.setattr(
        window.library_actions_controller, "first_selected_inventory_record", lambda: record
    )
    window.tools_wiring.open_tool("artist_names")
    page = window.tools_workspace.run_page
    assert page.filter_value("query") == "The Kingsmen"
    window.tools_wiring.open_tool("release_ids")
    assert page.filter_value("folder") == str(Path("M:/Music/K"))
    window.tools_wiring.open_tool("credits")
    assert page.filter_value("folder") == ""
    window.close()


def test_tool_pages_browse_loaded_results_without_extending_the_audit(
    qtbot: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    offsets: list[int] = []

    class Service:
        def audit_artist_names(self, **kwargs: Any) -> dict[str, Any]:
            offset = kwargs["offset"]
            offsets.append(offset)
            rows = [
                {
                    "identity_id": f"k:{index}",
                    "name": f"Act {index:03}",
                    "canonical": f"Act {index:03}",
                    "classes": ["auto"],
                    "status": "ok",
                    "spellings": [{"value": f"Act {index:03}"}],
                    "files_to_change": 1,
                }
                for index in range(offset, min(offset + 26, 52))
            ]
            return {
                "items": rows,
                "summary": {"reportable_identities": 52},
                "total": 52,
                "next_offset": 26 if not offset else None,
            }

    def open_page() -> ToolRunPage:
        page = ToolRunPage(Service, session_factory=factory)
        qtbot.addWidget(page)
        page.show()
        page.open_tool(ArtistNamesTool(), last_audit=None)
        page.audit_button.click()
        _idle(qtbot, page, lambda: len(page.rows) == 26)
        return page

    page = open_page()
    pager = page.results_pager
    last = pager.findChild(QToolButton, "pageControlsLast")
    label = pager.findChild(QLabel, "pageControlsStatus")
    picker = pager.findChild(QComboBox)
    assert not last.isEnabled() and "counted" in last.toolTip()
    picker.setCurrentIndex(picker.findData(25))
    pager.findChild(QToolButton, "pageControlsNext").click()
    assert label.text() == "Page 2"
    assert page.table.rowCount() == 1 and offsets == [0]
    assert len(page.checked_rows()) == 26

    page.load_more_button.click()
    _idle(qtbot, page, lambda: len(page.rows) == 52)
    last.click()
    assert label.text() == "Page 3 of 3"
    assert page.table.rowCount() == 2 and offsets == [0, 26]
    page.close()
    reopened = open_page()
    assert reopened.results_pager.findChild(QComboBox).currentData() == 25
