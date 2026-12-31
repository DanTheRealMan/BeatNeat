"""Separate artists stay ordered in every preview, confirmation and receipt."""

import json
from contextlib import closing
from dataclasses import replace
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from tests.unit.application.test_metadata_mutation import _managed_values, _write_source
from tests.unit.application.test_song_artist_plan import IDS, duet_seed

from beatneat.application.activity_feed import TAG_BEFORE_STATE_KEY, field_changes
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import build_mutation_manifest, serialize_mutation_manifest
from beatneat.application.uat_seed import _RECORDING_ID, _RELEASE_ID
from beatneat.audio.media import inspect_media
from beatneat.automation.browser_review.apply_preview import PreviewPaths, _project
from beatneat.automation.full_auto_optional_tags import full_auto_tag_notes
from beatneat.config import UserSettings
from beatneat.domain.song_artists import SongArtistPlan
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.release_fill_dialog import ReleaseFillDialog
from beatneat.ui.review_album_dialog import _confirmation
from beatneat.ui.review_items import apply_change_rows, managed_field_pairs
from beatneat.ui.review_messages import APPLY_HISTORY_UNDO
from beatneat.ui.server_review_apply import _review_confirmation

NAMES = ("Lark & Lantern", "Æther {Name}")
PREVIOUS = ("Æther {Name}", "The Old Band")
DISPLAY = " feat. ".join(NAMES)


def _manifest(tmp_path, action):
    root = tmp_path / "songs"
    root.mkdir()
    path = root / "Signal.mp3"
    _write_source(path)
    replaces = action in ("replace", "clear", "clear_v23")
    writes = action in ("add", "replace", "switch", "untagged")
    older = action in {"id3v23", "clear_v23", "switch", "untagged"}
    plan = SongArtistPlan(
        "ready" if writes else "cleared" if replaces else action,
        "id3v23" if older else "id3v24",
        DISPLAY if writes else NAMES[0],
        IDS if writes else IDS[:1],
        values=NAMES if writes else (),
        existing=PREVIOUS if action in {"protected", "kept_artist", "secondary"} else (),
        recording_id=_RECORDING_ID,
        release_id=_RELEASE_ID,
        previous=PREVIOUS if replaces else (),
        previous_ids=IDS[::-1] if replaces else (),
        previous_decision="earlier" if replaces else None,
        main_names=("Other", NAMES[1]) if writes else (),
        switch_from={"switch": "id3v23", "untagged": "untagged"}.get(action),
    )
    return build_mutation_manifest(
        decision_id="approved",
        source=capture_source_identity(path),
        library_root=root,
        target_relative_path=PureWindowsPath(path.name),
        backup_root=tmp_path / "backup",
        managed_values=replace(_managed_values(), artist=plan.display, song_artists=plan),
    )


@pytest.mark.parametrize("language", ("en", "de", "fr", "es"))
@pytest.mark.parametrize(
    "status",
    [
        "guest_title",
        "missing_id",
        "changed",
        "invalid",
        "kept_artist",
        "secondary",
        "id3v23",
    ],
)
def test_apply_and_fill_explain_why_the_artist_list_stays(language, status):
    from beatneat.ui.song_artists import artist_reason, fill_artist_note

    plan = SongArtistPlan(status, "id3v23" if status == "id3v23" else "unsupported")
    with using_catalog(load_catalog(language)):
        reason = artist_reason(plan)
        assert reason and (reason == plan.reason) == (language == "en")
        assert fill_artist_note(plan.reason) == reason
        if status == "id3v23":
            assert "MP3" not in reason
            if language == "en":
                assert reason == (
                    "This file's tag version can't hold a list that servers read. "
                    "Nothing was added."
                )


@pytest.mark.parametrize("language", ("en", "de", "fr", "es"))
@pytest.mark.parametrize(
    "action",
    ("add", "replace", "clear", "clear_v23", "protected", "id3v23", "kept_artist", "secondary"),
)
def test_review_server_and_album_show_exact_artists_and_reason(tmp_path, language, action):
    manifest = _manifest(tmp_path, action)
    plan = manifest.managed_values.song_artists
    before = inspect_media(manifest.source.path).metadata
    payload = {
        "plan": {"members": [{"manifest": json.loads(serialize_mutation_manifest(manifest))}]},
        "path_change_holds": [],
        "skipped_occupied_destinations": [],
        "recovery_capacity": {"planned_bytes": 1234, "low_disk_warning": False, "allowed": True},
        "backup_retained": bool(plan.previous),
    }
    with using_catalog(load_catalog(language)):
        rows = apply_change_rows("Signal", before, manifest)
        changes = [
            r
            for r in rows
            if (r.before and PREVIOUS[0] in r.before)
            or (r.after and NAMES[1] in r.after and r.after != DISPLAY)
        ]
        assert len(changes) == int(bool(plan.changes()))
        if changes:
            row = changes[0]
            assert (row.field == "Separate artists") == (language == "en")
            if plan.values:
                assert row.after.index(NAMES[0]) < row.after.index(NAMES[1])
            if plan.previous:
                assert row.before.index(PREVIOUS[0]) < row.before.index(PREVIOUS[1])
            if action in {"clear", "clear_v23"}:
                assert row.after and row.field not in {
                    f for f, *_ in managed_field_pairs(before, manifest)
                }
        album = _confirmation(payload)
        server = _review_confirmation(payload, [manifest], {}, keeping_current_cover=False)
        for spec in (album, server):
            text = " ".join((spec.summary, *spec.steps))
            assert (plan.reason in text) == (language == "en")
            if action == "clear_v23" and language == "en":
                assert (
                    "The old list was removed. This file's tag version can't hold a new one."
                    in text
                )
            for value in (*plan.existing, *plan.previous, *plan.values):
                assert value in text
            if plan.values:
                assert all(i in text for i in IDS)
                assert "Other" in text
            if changes:
                assert any(r.field == row.field for r in spec.rows)
        assert not any("cannot be undone" in s for s in server.problems)
        if language == "en" and not plan.previous:
            assert server.reversibility == APPLY_HISTORY_UNDO.text
        assert not any("ID3v2.4" in problem for problem in server.problems)
        assert all(row.field != "Tag version" for row in rows)


@pytest.mark.parametrize("action, previous", [("switch", "ID3v2.3"), ("untagged", None)])
def test_a_new_tag_version_has_its_own_row_and_a_counted_warning(tmp_path, action, previous):
    manifest = _manifest(tmp_path, action)
    before = inspect_media(manifest.source.path).metadata
    (row,) = [r for r in apply_change_rows("Signal", before, manifest) if r.field == "Tag version"]
    assert (row.before, row.after) == (previous, "ID3v2.4")
    assert "car stereos" in row.tooltip
    payload = {
        "plan": {"members": [{"manifest": json.loads(serialize_mutation_manifest(manifest))}]},
        "path_change_holds": [],
        "skipped_occupied_destinations": [],
        "recovery_capacity": {"planned_bytes": 1234, "low_disk_warning": False, "allowed": True},
        # Even with Database history only, the original of this file is kept.
        "backup_retained": False,
    }
    warning = (
        "1 file changes to ID3v2.4 for the separate artists. "
        "Some old car stereos and older Windows versions show such files without title or artist."
    )
    for spec in (
        _confirmation(payload),
        _review_confirmation(payload, [manifest], {}, keeping_current_cover=False),
    ):
        assert any(r.field == "Tag version" for r in spec.rows)
        assert warning in spec.problems
        assert not any("cannot be undone" in problem for problem in spec.problems)
        assert "The tag becomes ID3v2.4." in " ".join((spec.summary, *spec.steps))


def test_a_selection_names_how_many_files_change_version():
    from beatneat.ui.song_artists import tag_version_warning

    assert tag_version_warning(0) == ""
    assert tag_version_warning(1200).startswith("1,200 files change to ID3v2.4")


@pytest.mark.parametrize("status", ["id3v23_kept", "id3v23_backup"])
def test_a_list_left_out_with_the_choice_on_names_the_reason(status):
    from beatneat.ui.song_artists import artist_reason, fill_artist_note

    plan = SongArtistPlan(status, "id3v23")
    assert artist_reason(plan) == plan.reason == fill_artist_note(plan.reason)
    assert "ID3v2.4" in plan.reason and plan.reason.casefold().endswith("nothing was added.")


@pytest.mark.parametrize(
    "action", ("add", "replace", "clear", "protected", "id3v23", "kept_artist", "secondary")
)
def test_browser_shows_the_exact_list_and_discloses_why(tmp_path, action):
    manifest = _manifest(tmp_path, action)
    plan = manifest.managed_values.song_artists
    row = _project(manifest, PreviewPaths((manifest.source.path.parent,), full_paths=False), "ref")
    changes = [c for c in row["tags"] if c["field"] == "Separate artists"]
    assert len(changes) == int(bool(plan.changes()))
    if changes:
        assert changes[0]["before"] == (list(plan.previous) or None)
        assert changes[0]["after"] == (list(plan.values) or None)
    assert plan.reason in row["song_artists_note"]
    for value in (*plan.existing, *plan.artist_ids):
        assert value in row["song_artists_note"]


@pytest.mark.parametrize("action", ("add", "replace", "clear", "protected", "fill"))
def test_activity_does_not_lose_the_second_name_or_report_a_skipped_write(tmp_path, action):
    if action == "fill":
        managed = {"tag_patch": {"release_fill": {"song_artists": list(NAMES)}}}
    else:
        managed = json.loads(serialize_mutation_manifest(_manifest(tmp_path, action)))[
            "managed_values"
        ]
    payload = json.dumps(
        {
            TAG_BEFORE_STATE_KEY: {"items": []},
            "manifest_document": json.dumps({"managed_values": managed}),
        }
    )
    changes = [c for c in field_changes(payload) if c.field == "song_artists"]
    if action == "protected":
        assert not changes
        return
    (change,) = changes
    assert change.label == "Separate artists"
    if action in ("replace", "clear"):
        assert change.before.index(PREVIOUS[0]) < change.before.index(PREVIOUS[1])
    if action == "clear":
        assert change.after is None
    else:
        assert change.after.index(NAMES[0]) < change.after.index(NAMES[1])


def test_artist_lists_alone_enable_fill_and_show_every_artist(qtbot):
    shown = []
    dialog = ReleaseFillDialog(
        lambda: None,
        track_source=lambda: (),
        selected_count=0,
        disc=False,
        sorts=False,
        artists=True,
        confirm=lambda parent, spec: shown.append(spec),
    )
    qtbot.addWidget(dialog)
    assert dialog.preview.isEnabled()
    assert "artist lists" in dialog.windowTitle()
    assert "Separate artists" in dialog.intro.text()
    assert "Disc title" not in dialog.intro.text()
    change = {"field": "song_artists", "after": list(NAMES)}
    item = {
        "path": "Signal.mp3",
        "changes": [change],
        "notes": {"song_artists": "From the approved MusicBrainz recording."},
    }
    dialog._report = {
        "items": [item],
        "confirmation_id": "opaque",
        "backup_retained": False,
        "write_count": 1,
    }
    dialog._show_page({"items": [item], "kind": "changes", "total": 1, "offset": 0})
    model = dialog.table.model()
    row = [model.index(0, i).data() for i in range(model.columnCount())]
    assert any(all(name in cell for name in NAMES) for cell in row)
    assert all(name in dialog.artist_info.toPlainText() for name in NAMES)
    assert "MusicBrainz" in dialog.detail.text()
    dialog.write.click()
    assert all(name in shown[0].rows[0].after for name in NAMES)


def test_the_browser_shows_the_new_tag_version_as_its_own_change(tmp_path):
    manifest = _manifest(tmp_path, "switch")
    row = _project(manifest, PreviewPaths((manifest.source.path.parent,), full_paths=False), "ref")
    assert {"field": "Tag version", "before": ["ID3v2.3"], "after": ["ID3v2.4"]} in row["tags"]
    assert "The tag becomes ID3v2.4." in row["song_artists_note"]


@pytest.mark.parametrize("fill", [False, True])
def test_activity_records_the_new_tag_version(tmp_path, fill):
    from beatneat.ui.activity_labels import field_words

    manifest = _manifest(tmp_path, "switch")
    managed = json.loads(serialize_mutation_manifest(manifest))["managed_values"]
    if fill:
        managed["tag_patch"] = {"release_fill": {"song_artists": list(NAMES)}}
    payload = {"manifest_document": json.dumps({"managed_values": managed})}
    changes = [c for c in field_changes(json.dumps(payload)) if c.field == "tag_version"]
    assert [field_words(change) for change in changes] == ["Tag version: “ID3v2.3” → “ID3v2.4”"]


def test_fill_shows_and_confirms_the_tag_version_with_its_note(qtbot):
    shown = []
    dialog = ReleaseFillDialog(
        lambda: None,
        track_source=lambda: (),
        selected_count=0,
        disc=False,
        sorts=False,
        artists=True,
        confirm=lambda parent, spec: shown.append(spec),
    )
    qtbot.addWidget(dialog)
    assert "Tag version" not in dialog.intro.text()
    item = {
        "path": "Signal.mp3",
        "changes": [
            {"field": "song_artists", "before": [], "after": list(NAMES)},
            {"field": "tag_version", "before": ["ID3v2.3"], "after": ["ID3v2.4"]},
        ],
        "notes": {},
    }
    dialog._show_report(
        {
            "items": [item],
            "confirmation_id": "opaque",
            "backup_retained": True,
            "backup_bytes": 1000,
            "backup_drive": "E:",
            "selection_count": 1,
            "write_count": 1,
            "left_out_count": 0,
            "needs_research_count": 0,
            "tag_version_count": 1,
        }
    )
    assert "1 file changes to ID3v2.4" in dialog.conductor_counts.text()
    assert "car stereos" in dialog.conductor_counts.text()
    dialog._show_page({"items": [item], "kind": "changes", "total": 1, "offset": 0})
    model = dialog.table.model()
    headers = [model.headerData(i, Qt.Orientation.Horizontal) for i in range(model.columnCount())]
    assert model.index(0, headers.index("Tag version")).data() == "ID3v2.4"
    dialog._confirmed = {}
    dialog.write.setEnabled(True)
    dialog.write.click()
    (spec,) = shown
    assert [(row.field, row.before) for row in spec.rows] == [
        ("Separate artists", None),
        ("Tag version", "ID3v2.3"),
    ]
    assert any("1 file changes to ID3v2.4" in problem for problem in spec.problems)


def test_full_auto_names_the_tag_version_only_with_the_choice(tmp_path):
    song = tmp_path / "Signal.mp3"
    _write_source(song)
    for chosen in (False, True):
        settings = UserSettings(
            backup_directory=str(tmp_path / "backup"),
            fill_missing_song_artists=True,
            song_artists_id3v24=chosen,
        )
        controller = SimpleNamespace(_window=SimpleNamespace(_user_settings=settings))
        spec = FullAutoController._confirmation(controller, (song,))
        assert ("ID3v2.4" in spec.summary) == ("car stereos" in spec.summary) == chosen
        # The server's note is the same sentence, so the desktop can show it translated.
        notes = full_auto_tag_notes(settings, {"settings": {}, "sources": []}, ())
        assert notes.get("tag_version_note", "") == (
            f"{words.FULL_AUTO_TAG_VERSION.text} {words.TAG_VERSION_NOTE.text}" if chosen else ""
        )


@pytest.mark.parametrize("retained", [True, False])
def test_full_auto_names_the_option_and_backup(tmp_path, retained):
    song = tmp_path / "Signal.mp3"
    _write_source(song)
    settings = UserSettings(
        backup_directory=str(tmp_path / "backup"),
        backup_strategy="full_file" if retained else "database_history",
        fill_missing_song_artists=True,
    )
    controller = SimpleNamespace(_window=SimpleNamespace(_user_settings=settings))
    spec = FullAutoController._confirmation(controller, (song,))
    assert "separate artists" in spec.summary.lower()
    assert ("Activity can restore" in spec.summary) == retained
    # 0.9.10: Undo works with either backup setting.
    assert not any("cannot be undone" in p for p in spec.problems)
    assert "Undo" in str(spec.reversibility)


@pytest.mark.parametrize("bulk", [False, True])
def test_immediate_apply_still_shows_the_list_or_reason(qtbot, tmp_path, monkeypatch, bulk):
    from tests.ui.test_uat_workflow import _select_and_approve
    from tests.ui.test_v0863_bulk_apply_hardening_ui import _approved, _idle, _window
    from tests.ui.test_v0864_kodi_notes_ui import _confirmations

    from beatneat.automation.service import AutomationService
    from beatneat.ui import review_apply_controller

    seeded = duet_seed(tmp_path, monkeypatch)
    shown = _confirmations(monkeypatch, review_apply_controller, False)
    if bulk:
        with closing(AutomationService.open(seeded.app_paths)) as service:
            first = _approved(service, seeded, "One.mp3", "One Title", "Same album")
            second = _approved(service, seeded, "Two.mp3", "Two Title", "Same album")
    window = _window(
        qtbot,
        seeded,
        path_update_mode="standardized",
        naming_template="{artist} - {title}.mp3",
        apply_changes_immediately=True,
        fill_missing_song_artists=True,
        featured_artist_policy="include_featured",
    )
    if bulk:
        window.review_apply_controller.start_bulk_apply((first, second), scope="selected")
    else:
        _select_and_approve(window)
        window.review_apply_controller.apply_review_selection()
    _idle(qtbot, window)
    assert len(shown) == 1
    assert "Separate artists" in " ".join([shown[0].summary, *shown[0].steps])
    if not bulk:
        assert any(r.field == "Separate artists" and "Guest Act" in r.after for r in shown[0].rows)
    assert (first if bulk else seeded.source_path).is_file()


@pytest.mark.parametrize("action", ("replace", "clear", "protected"))
def test_full_auto_result_names_the_list_without_adding_a_hold(tmp_path, qtbot, action):
    from beatneat.ui.full_auto_panel import FullAutoDecisionPanel

    manifest = _manifest(tmp_path, action)
    plan = manifest.managed_values.song_artists
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    path = manifest.source.path
    panel.begin((path,))
    artists = {
        **plan.document(),
        "before": list(plan.previous or plan.existing),
        "after": list(plan.values or plan.existing),
        "reason": plan.reason,
    }
    item = {"path": str(path), "outcome": "applied", "song_artists": [artists]}
    panel.set_finished({"count": 1, "applied_count": 1, "items": [item]})
    assert panel.state_badge.text() != "Attention"
    text = panel.song_artists.toPlainText()
    assert all(name in text for name in PREVIOUS)
    if action == "protected":
        assert "Separate artists stay as they are" in text
    elif action == "replace":
        assert all(name in text for name in NAMES)
    else:
        assert "Remove" in text
    panel.begin((path,))
    assert panel.song_artists.isHidden() and not panel.song_artists.toPlainText()


def test_album_addition_never_says_that_undo_is_impossible(tmp_path):
    manifest = _manifest(tmp_path, "add")
    payload = {
        "plan": {"members": [{"manifest": json.loads(serialize_mutation_manifest(manifest))}]},
        "path_change_holds": [],
        "skipped_occupied_destinations": [],
        "recovery_capacity": {"planned_bytes": 1234, "low_disk_warning": False, "allowed": True},
        "backup_retained": False,
    }
    spec = _confirmation(payload)
    assert not any("cannot be undone" in p for p in spec.problems)
    assert "undo" in spec.reversibility.lower()


def test_saved_credit_and_ids_are_readable_in_a_real_fill_preview(qtbot, tmp_path, monkeypatch):
    from tests.unit.application.test_song_artist_plan import DUET
    from tests.unit.application.test_song_artist_plan import NAMES as APPROVED
    from tests.unit.automation.test_song_artists_fill import _finish

    from beatneat.automation.service import AutomationService

    seed = duet_seed(tmp_path, monkeypatch)
    path = seed.source_path
    shown = []
    with closing(AutomationService.open(seed.app_paths)) as service:
        _finish(service, seed)
        original = path.read_bytes()
        inventory_id = service.get_inventory(path)["id"]
        dialog = ReleaseFillDialog(
            lambda: service,
            track_source=lambda: ((inventory_id, path),),
            selected_count=1,
            disc=False,
            sorts=False,
            artists=True,
            confirm=lambda parent, spec: shown.append(spec),
        )
        qtbot.addWidget(dialog)
        dialog.show()
        dialog.preview.click()
        qtbot.waitUntil(dialog.write.isEnabled, timeout=20000)
        text = dialog.artist_info.toPlainText()
        assert DUET in text and all(tag in text for tag in (*APPROVED, *IDS))
        dialog.write.click()
        assert len(shown) == 1 and len(shown[0].rows) == 1
        row = shown[0].rows[0]
        assert row.field == "Separate artists"
        assert all(name in row.after for name in APPROVED)
        assert all(identifier in row.tooltip for identifier in IDS)
        assert "Undo" in shown[0].reversibility
        assert path.read_bytes() == original
        dialog.close()


def test_activity_preserves_the_last_artist_when_the_first_name_is_long():
    from beatneat.ui.activity_labels import field_words

    names = ["A very long band name " * 4 + "and friends", "Final singer"]
    patch = {"release_fill": {"song_artists": names}}
    payload = {"manifest_document": json.dumps({"managed_values": {"tag_patch": patch}})}
    (change,) = field_changes(json.dumps(payload))
    for language in ("en", "de", "fr", "es"):
        with using_catalog(load_catalog(language)):
            assert all(name in field_words(change) for name in names)


def test_artist_option_off_leaves_the_browser_and_desktop_preview_alone(tmp_path):
    root = tmp_path / "Music"
    root.mkdir()
    path = root / "Signal.mp3"
    _write_source(path)
    manifest = build_mutation_manifest(
        decision_id="approved",
        source=capture_source_identity(path),
        library_root=root,
        target_relative_path=PureWindowsPath(path.name),
        backup_root=tmp_path / "backups",
        managed_values=_managed_values(),
    )
    preview = _project(manifest, PreviewPaths((root,), full_paths=False), "ref")
    assert "song_artists_note" not in preview
    assert all(t["field"] != "Separate artists" for t in preview["tags"])
    rows = apply_change_rows("Signal", inspect_media(path).metadata, manifest)
    assert all(r.field != "Separate artists" for r in rows)


@pytest.mark.parametrize("companion", [False, True])
def test_full_auto_artist_notice_follows_existing_questions_only(
    qtbot, tmp_path, monkeypatch, companion
):
    from PySide6.QtWidgets import QWidget

    from beatneat.ui import full_auto_controller
    from beatneat.ui.background_workers import FullAutoWorker, ScanCancellationToken

    source = tmp_path / "Song.mp3"
    target = tmp_path / "Album" / source.name
    note = "A proved earlier artist list may be replaced."
    version = "Older tags move to ID3v2.4."
    groups = (
        [
            {
                "path": str(source),
                "target_path": str(target),
                "retains_album_companions": True,
                "companions": [],
            }
        ]
        if companion
        else []
    )
    service = SimpleNamespace(
        preview_full_auto=lambda _paths: {
            "confirmation_id": "approved",
            "preview": {"companion_moves": groups},
            "song_artists_note": note,
            "tag_version_note": version,
        },
        execute_full_auto=lambda paths, **options: {"applied_count": 1},
    )
    window = QWidget()
    qtbot.addWidget(window)
    controller = FullAutoController(window)
    worker = FullAutoWorker(service, (source,), ScanCancellationToken())
    controller.job.worker = worker
    worker.companion_preview.connect(controller._on_companion_preview)
    seen = []
    monkeypatch.setattr(
        full_auto_controller, "confirm_write", lambda parent, spec: seen.append(spec) or True
    )
    worker.run()
    assert len(seen) == int(companion)
    if companion:
        assert f"{note} {version}" in seen[0].summary
